# MoonRay for Blender: registers the hdMoonray Hydra delegate and exposes it as a render engine.
import json
import os
import re
from itertools import groupby
from pathlib import Path

import bpy
from bpy.props import EnumProperty

from . import bake, camera, export, host, nodes, objects, panels, passes, settings, world
from .panels import Panel
from .passes import BUILTIN_PASSES

DELEGATE_ID = 'HdMoonrayRendererPlugin'


def _setup_runtime():
    # paths.json is written by the CMake install (dcc/blender/paths.json.in) with this build's absolute paths.
    # scripts/package.py writes relative paths instead, resolved against this folder.
    here = Path(__file__).parent
    paths = json.loads((here / 'paths.json').read_text())
    absp = lambda p: str((here / p).resolve())
    # USD loads the delegate with LoadLibraryEx(LOAD_WITH_ALTERED_SEARCH_PATH), so its MoonRay/vcpkg dependencies
    # resolve through PATH.
    os.environ['PATH'] = os.pathsep.join([absp(p) for p in paths['dll_dirs']] + [os.environ.get('PATH', '')])
    os.environ.setdefault('RDL2_DSO_PATH', absp(paths['rdl2_dso_path']))
    os.environ.setdefault('MOONRAY_CLASS_PATH', absp(paths['class_path']))

    from pxr import Plug
    Plug.Registry().RegisterPlugins([absp(paths['plugin_dir'])])


def _frame_path(path, scene):
    path = re.sub('#+', lambda m: f'{scene.frame_current:0{len(m.group())}d}', path)
    return bpy.path.abspath(path).replace('\\', '/')


class MoonRayHydraRenderEngine(bpy.types.HydraRenderEngine):
    bl_idname = 'HYDRA_MOONRAY'
    bl_label = "MoonRay"
    bl_info = "MoonRay path tracer"

    # Material previews render through this engine too (tests/blender_preview.py: about 1 s each, 128 px).
    bl_use_preview = True
    bl_use_gpu_context = False
    # Blender exports node trees as MaterialX (open_pbr_surface plus pattern nodes). hdMoonray maps the surface onto
    # DwaBaseMaterial and runs the pattern nodes with MoonRay's materialx_shaders.
    bl_use_materialx = True

    bl_delegate_id = DELEGATE_ID

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._host = host.Host()
        self._store = objects.Store()
        self._depsgraph = self._context = None  # of the update in progress: get_render_settings() doesn't get them
        self._updated = None  # viewport: original IDs whose geometry settings are out of date
        self._motion = None  # an objects.Motion: final renders with motion blur
        self._crypto_meta = {}

    # Blender calls get_render_settings() from these, after syncing the depsgraph; material networks need it.
    def update(self, data, depsgraph):
        self._depsgraph, self._context, self._updated, self._motion = depsgraph, None, None, None
        if not (self.is_preview or bake.active()):
            self._motion = objects.sample_motion(self, depsgraph)
        super().update(data, depsgraph)

    def view_update(self, context, depsgraph):
        self._depsgraph, self._context = depsgraph, context
        self._updated = {u.id.original for u in depsgraph.updates if u.is_updated_geometry}
        super().view_update(context, depsgraph)

    def get_render_settings(self, engine_type):
        depsgraph = self._depsgraph
        # A material preview renders Blender's preview scene: its camera, not the user's (DOF, panoramas).
        scene = depsgraph.scene if self.is_preview else bpy.context.scene
        materials, reads = export.material_overrides(depsgraph)
        parts = [self._scene_overrides(engine_type, scene),
                 camera.camera_overrides(scene, engine_type, self._context),
                 objects.motion_overrides(self._motion),
                 materials,
                 world.world_overrides(depsgraph),
                 passes.lightgroup_labels(depsgraph),
                 objects.object_overrides(depsgraph, self._store, reads, self._motion, self._updated),
                 bake.bake_overrides(depsgraph)]
        if engine_type != 'VIEWPORT':
            aovs, self._crypto_meta = passes.pass_overrides(depsgraph)
            parts.append(aovs)
        return self._host.settings(depsgraph, *parts)

    def _scene_overrides(self, engine_type, scene):
        s, viewport = scene.moonray, engine_type == 'VIEWPORT'
        final = not viewport and not self.is_preview
        files = final and not bake.active()
        variables = {name: getattr(s, name) for name in settings.SCENE_VARIABLES}
        if self.is_preview:  # cheap, whatever the scene asks for: ~1 s for a 128 px preview
            variables.update(sampling_mode='uniform', pixel_samples=8)
        if viewport and s.viewport_samples:
            variables.update(sampling_mode='uniform', pixel_samples=s.viewport_samples)
        # Shows the world (a dome light) as background, like Cycles; Film > Transparent hides it.
        variables['lights_visible_in_camera'] = not scene.render.film_transparent
        # Meters per Blender unit; MoonRay uses it for camera depth of field (mm focal length, f-stop).
        variables['scene_scale'] = scene.unit_settings.scale_length
        render = {'executionMode': s.execution_mode,
                  'denoise': s.denoiser if (s.viewport_denoise if viewport else final and s.denoise) else None,
                  'denoiseProgressive': viewport,
                  'reloadTextures': panels.texture_reloads,
                  'deepOutput': _frame_path(s.deep_path, scene) if files and s.use_deep else None,
                  # Alpha 1 where the camera sees the world, as Cycles does (MoonRay leaves it 0 where it sees lights).
                  'opaqueBackground': not scene.render.film_transparent}
        if files and s.use_rdla:
            render['rdlOutput'] = _frame_path(s.rdla_path, scene)
        return {'variable': variables, 'render': render}

    def render(self, depsgraph):
        try:
            super().render(depsgraph)
        finally:
            if self._motion:  # the depsgraph is at shutter open
                objects.frame_set(self, self._motion.frame)
        if self._crypto_meta:  # the compositor's Cryptomatte node finds layers and names through these
            result = self.get_result()
            for key, value in self._crypto_meta.items():
                result.stamp_data_add_field(key, value)

    def update_render_passes(self, scene, render_layer):
        for name, _, channels, chan_id, kind in passes.enabled_passes(render_layer):
            self.register_pass(scene, render_layer, name, channels, chan_id, kind)


class MoonRayAOV(bpy.types.PropertyGroup):
    name: bpy.props.StringProperty(name="Name", default="AOV", description="Render pass name")
    kind: EnumProperty(name="Type", default='lpe', items=[
        ('lpe', "Light Path", "Light path expression (OSL syntax), e.g. C<RD>L or CG[<L.>O]"),
        ('shader', "Material", "Material AOV, e.g. albedo, D.color, R.albedo, emission"),
        ('primvars', "Primvar", "Primitive attribute (geometry primvar) by name, as color"),
        ('state', "State Variable", "Shading state: position, normals, UVs, derivatives, depth, motion")])
    expression: bpy.props.StringProperty(name="Expression")
    state_variable: EnumProperty(name="Variable", items=[(k, k, f"{v} channel(s)")
                                                         for k, v in passes.STATE_VARIABLES.items()])


class MOONRAY_RENDER_PT_passes(Panel):
    bl_label = "Passes"
    bl_context = 'view_layer'

    def draw(self, context):
        layout, layer = self.setup(), context.view_layer
        for heading, group in groupby(BUILTIN_PASSES, key=lambda p: p[-1]):
            col = layout.column(heading=heading, align=True)
            for flag, *_ in group:
                col.prop(layer, flag)


class MOONRAY_RENDER_PT_cryptomatte(Panel):
    bl_label = "Cryptomatte"
    bl_parent_id = 'MOONRAY_RENDER_PT_passes'
    bl_context = 'view_layer'
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout, layer = self.setup(), context.view_layer
        col = layout.column(heading="Include", align=True)
        for flag, name in passes.CRYPTO_TYPES:
            col.prop(layer, flag, text=name.removeprefix('Crypto'))
        kind = passes.crypto_type(layer)
        if sum(getattr(layer, flag) for flag, _ in passes.CRYPTO_TYPES) > 1:
            layout.label(text=f"MoonRay renders one type: {kind.removeprefix('Crypto')}", icon='INFO')
        col = layout.column()
        col.active = kind is not None
        col.prop(layer, 'pass_cryptomatte_depth', text="Levels")
        col.prop(context.scene.moonray, 'cryptomatte_multi_presence')


class MOONRAY_RENDER_PT_override(Panel):
    bl_label = "Override"
    bl_context = 'view_layer'
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        self.setup().prop(context.view_layer, 'material_override')


class MOONRAY_UL_aovs(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname):
        row = layout.row(align=True)
        row.prop(item, 'name', text="", emboss=False)
        row.label(text=item.bl_rna.properties['kind'].enum_items[item.kind].name)


class MOONRAY_OT_aov_add(bpy.types.Operator):
    bl_idname = 'moonray.aov_add'
    bl_label = "Add AOV"
    bl_options = {'UNDO'}

    def execute(self, context):
        layer = context.view_layer
        layer.moonray_aovs.add().name = f"AOV{len(layer.moonray_aovs)}"
        layer.moonray_aov_index = len(layer.moonray_aovs) - 1
        return {'FINISHED'}


class MOONRAY_OT_aov_remove(bpy.types.Operator):
    bl_idname = 'moonray.aov_remove'
    bl_label = "Remove AOV"
    bl_options = {'UNDO'}

    def execute(self, context):
        layer = context.view_layer
        if layer.moonray_aovs:
            layer.moonray_aovs.remove(layer.moonray_aov_index)
            layer.moonray_aov_index = max(0, min(layer.moonray_aov_index, len(layer.moonray_aovs) - 1))
        return {'FINISHED'}


class MOONRAY_RENDER_PT_aovs(Panel):
    bl_label = "MoonRay AOVs"
    bl_parent_id = 'MOONRAY_RENDER_PT_passes'
    bl_context = 'view_layer'
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout, layer = self.layout, context.view_layer
        row = layout.row()
        row.template_list('MOONRAY_UL_aovs', "", layer, 'moonray_aovs', layer, 'moonray_aov_index', rows=3)
        col = row.column(align=True)
        col.operator('moonray.aov_add', icon='ADD', text="")
        col.operator('moonray.aov_remove', icon='REMOVE', text="")
        col.operator_menu_enum('moonray.aov_preset', 'preset', icon='PRESET', text="")
        if 0 <= layer.moonray_aov_index < len(layer.moonray_aovs):
            aov = layer.moonray_aovs[layer.moonray_aov_index]
            col = self.setup().column()
            col.prop(aov, 'kind')
            col.prop(aov, 'state_variable' if aov.kind == 'state' else 'expression')


class MOONRAY_RENDER_PT_lightgroups(Panel):
    bl_label = "Light Groups"
    bl_parent_id = 'MOONRAY_RENDER_PT_passes'
    bl_context = 'view_layer'
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layer, row = context.view_layer, self.layout.row()
        row.template_list('UI_UL_list', 'lightgroups', layer, 'lightgroups', layer, 'active_lightgroup_index', rows=3)
        col = row.column(align=True)
        col.operator('scene.view_layer_add_lightgroup', icon='ADD', text="")
        col.operator('scene.view_layer_remove_lightgroup', icon='REMOVE', text="")
        self.layout.operator('moonray.lightgroup_per_light')


def _lightgroup_panel(context_name, data):
    def draw(self, context):
        self.setup().prop_search(getattr(context, data), 'lightgroup', context.view_layer, 'lightgroups',
                                 text="Light Group")

    return type(f'MOONRAY_{context_name.upper()}_PT_lightgroup', (Panel,), {
        'bl_label': "Light Group", 'bl_context': context_name, 'bl_options': {'DEFAULT_CLOSED'}, 'draw': draw,
        'poll': classmethod(lambda cls, context: Panel.poll.__func__(cls, context) and getattr(context, data))})


class MOONRAY_LIGHT_PT_light(Panel):
    bl_label = "Light"
    bl_context = 'data'

    @classmethod
    def poll(cls, context):
        return super().poll(context) and context.light

    def draw(self, context):
        light = context.light
        self.layout.prop(light, 'type', expand=True)
        col = self.setup().column()
        row = col.row(align=True, heading="Temperature")
        row.prop(light, 'use_temperature', text="")
        sub = row.row()
        sub.active = light.use_temperature
        sub.prop(light, 'temperature', text="")
        col.prop(light, 'color', text="Tint" if light.use_temperature else "Color")
        col.prop(light, 'energy')
        col.prop(light, 'exposure')
        col.prop(light, 'normalize')
        if light.type != 'SUN':
            col.template_ID(light.moonray, 'texture', open='image.open', text="Texture")
        col.separator()
        if light.type == 'POINT':
            col.prop(light, 'shadow_soft_size', text="Radius")
        elif light.type == 'SPOT':
            col.prop(light, 'shadow_soft_size', text="Radius")
            sub = col.column(align=True)
            sub.prop(light, 'spot_size', text="Angle", slider=True)
            sub.prop(light, 'spot_blend', slider=True)
            col.prop(light, 'show_cone')
        elif light.type == 'SUN':
            col.prop(light, 'angle')
        elif light.type == 'AREA':
            col.prop(light, 'shape')
            sub = col.column(align=True)
            if light.shape in {'RECTANGLE', 'ELLIPSE'}:
                sub.prop(light, 'size', text="Size X")
                sub.prop(light, 'size_y', text="Y")
            else:
                sub.prop(light, 'size')
            if light.shape in {'SQUARE', 'RECTANGLE'}:
                col.prop(light, 'spread')
            col.prop(light.moonray, 'two_sided')


# Built-in panels: everything engine-agnostic ('BLENDER_RENDER'), minus what Hydra ignores or our own panels replace,
# plus EEVEE's node-based material and world panels (Blender exports those node trees to Hydra) and depth of field.
_EXCLUDE = {'RENDER_PT_stamp', 'DATA_PT_light', 'DATA_PT_spot', 'NODE_DATA_PT_light', 'DATA_PT_falloff_curve',
            'RENDER_PT_post_processing', 'RENDER_PT_simplify', 'SCENE_PT_audio', 'RENDER_PT_freestyle'}
_INCLUDE_EEVEE = {'EEVEE_MATERIAL_PT_context_material', 'EEVEE_MATERIAL_PT_surface', 'EEVEE_MATERIAL_PT_volume',
                  'EEVEE_MATERIAL_PT_displacement', 'MATERIAL_PT_preview', 'EEVEE_WORLD_PT_surface',
                  'DATA_PT_camera_dof'}


def _builtin_panels():
    for p in bpy.types.Panel.__subclasses__():
        ce = getattr(p, 'COMPAT_ENGINES', None)
        if ce is not None and (('BLENDER_RENDER' in ce and p.__name__ not in _EXCLUDE) or
                               ('BLENDER_EEVEE' in ce and p.__name__ in _INCLUDE_EEVEE)):
            yield p


_classes = (MoonRayAOV, MoonRayHydraRenderEngine, MOONRAY_RENDER_PT_passes, MOONRAY_UL_aovs,
            MOONRAY_OT_aov_add, MOONRAY_OT_aov_remove, MOONRAY_RENDER_PT_cryptomatte, MOONRAY_RENDER_PT_lightgroups,
            MOONRAY_RENDER_PT_aovs, MOONRAY_RENDER_PT_override, MOONRAY_LIGHT_PT_light, *panels.CLASSES,
            _lightgroup_panel('object', 'object'), _lightgroup_panel('world', 'world'))


def register():
    _setup_runtime()
    objects.register()  # before the panels: they show its properties
    for c in _classes:
        bpy.utils.register_class(c)
    settings.register()
    nodes.register()
    bpy.types.ViewLayer.moonray_aovs = bpy.props.CollectionProperty(type=MoonRayAOV)
    bpy.types.ViewLayer.moonray_aov_index = bpy.props.IntProperty()
    for p in _builtin_panels():
        p.COMPAT_ENGINES.add(MoonRayHydraRenderEngine.bl_idname)


def unregister():
    for p in _builtin_panels():
        p.COMPAT_ENGINES.discard(MoonRayHydraRenderEngine.bl_idname)
    del bpy.types.ViewLayer.moonray_aovs
    del bpy.types.ViewLayer.moonray_aov_index
    nodes.unregister()
    settings.unregister()
    for c in reversed(_classes):
        bpy.utils.unregister_class(c)
    objects.unregister()
