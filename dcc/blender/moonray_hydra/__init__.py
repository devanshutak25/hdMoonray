# MoonRay for Blender: registers the hdMoonray Hydra delegate and exposes it as a render engine.
import json
import os
from pathlib import Path

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty

DELEGATE_ID = 'HdMoonrayRendererPlugin'


def _setup_runtime():
    # paths.json is written by the CMake install (dcc/blender/paths.json.in) with this build's absolute paths.
    paths = json.loads((Path(__file__).parent / 'paths.json').read_text())
    # USD loads the delegate with LoadLibraryEx(LOAD_WITH_ALTERED_SEARCH_PATH), so its MoonRay/vcpkg dependencies
    # resolve through PATH.
    os.environ['PATH'] = os.pathsep.join(paths['dll_dirs'] + [os.environ.get('PATH', '')])
    os.environ.setdefault('RDL2_DSO_PATH', paths['rdl2_dso_path'])
    os.environ.setdefault('MOONRAY_CLASS_PATH', paths['class_path'])

    from pxr import Plug
    Plug.Registry().RegisterPlugins([paths['plugin_dir']])


# MoonRay SceneVariables shown in the Render tab, grouped into panels. Generated from MoonRay's class metadata by
# scripts/gen_blender_settings.py, so names, defaults, enums and tooltips match MoonRay.
SCENE_VARIABLES = json.loads((Path(__file__).parent / 'scene_variables.json').read_text())
# Greyed out unless another setting has a given value.
ACTIVE_IF = {'pixel_samples': ('sampling_mode', 'uniform'),
             **{k: ('sampling_mode', 'adaptive')
                for k in ('min_adaptive_samples', 'max_adaptive_samples', 'target_adaptive_error')},
             'max_geometry_resolution': ('enable_max_geometry_resolution', True)}


def _prop(a):
    kw = dict(name=a['label'].title(), description=a['comment'])
    if 'enum' in a:
        default = next(k for k, v in a['enum'] if v == a['default'])
        return EnumProperty(items=[(k, k.title(), "") for k, _ in a['enum']], default=default, **kw)
    if a['type'] == 'Bool':
        return BoolProperty(default=bool(a['default']), **kw)
    prop = IntProperty if a['type'] == 'Int' else FloatProperty
    return prop(default=a['default'], soft_min=0, **kw)


def _settings_annotations():
    ann = {a['name']: _prop(a) for g in SCENE_VARIABLES for a in g['attrs']}
    # hdMoonray's own setting (not a scene variable): how MoonRay runs its integrator.
    ann['execution_mode'] = EnumProperty(name="Execution Mode", default='auto', items=[
        ('auto', "Auto", "Vectorized where supported"), ('vectorized', "Vectorized", "SIMD (ISPC) integrator"),
        ('scalar', "Scalar", "Scalar integrator")])
    return ann


MoonRaySettings = type('MoonRaySettings', (bpy.types.PropertyGroup,), {'__annotations__': _settings_annotations()})


class MoonRayHydraRenderEngine(bpy.types.HydraRenderEngine):
    bl_idname = 'HYDRA_MOONRAY'
    bl_label = "MoonRay"
    bl_info = "MoonRay path tracer"

    bl_use_preview = False
    bl_use_gpu_context = False
    # hdMoonray reads UsdPreviewSurface networks; Blender's MaterialX export would need MaterialX shader support.
    bl_use_materialx = False

    bl_delegate_id = DELEGATE_ID

    def get_render_settings(self, engine_type):
        scene = bpy.context.scene
        s = scene.moonray
        # All values every time: Hydra keeps settings it was given, so a value reset to default must be sent too.
        result = {f'moonray:sceneVariable:{a["name"]}': getattr(s, a['name'])
                  for g in SCENE_VARIABLES for a in g['attrs']}
        result['executionMode'] = s.execution_mode
        # Shows the world (a dome light) as background, like Cycles; Film > Transparent hides it.
        result['moonray:sceneVariable:lights_visible_in_camera'] = not scene.render.film_transparent
        # Meters per Blender unit; MoonRay uses it for camera depth of field (mm focal length, f-stop).
        result['moonray:sceneVariable:scene_scale'] = scene.unit_settings.scale_length
        if engine_type != 'VIEWPORT':
            # cameraDepth is linear Z like Blender's Z pass; hdMoonray's "depth" is remapped to GL clip space.
            result |= {'aovToken:Combined': "color", 'aovToken:Depth': "cameraDepth"}
        return result

    def update_render_passes(self, scene, render_layer):
        if render_layer.use_pass_combined:
            self.register_pass(scene, render_layer, 'Combined', 4, 'RGBA', 'COLOR')
        if render_layer.use_pass_z:
            self.register_pass(scene, render_layer, 'Depth', 1, 'Z', 'VALUE')


class Panel(bpy.types.Panel):
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = 'render'
    COMPAT_ENGINES = {MoonRayHydraRenderEngine.bl_idname}

    @classmethod
    def poll(cls, context):
        return context.engine in cls.COMPAT_ENGINES

    def setup(self):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        return layout


def _settings_panel(index, group):
    names = [a['name'] for a in group['attrs']]

    def draw(self, context):
        layout, s = self.setup(), context.scene.moonray
        for n in names:
            row = layout.row()
            if n in ACTIVE_IF:
                other, value = ACTIVE_IF[n]
                row.active = getattr(s, other) == value
            row.prop(s, n)

    slug = group['group'].lower().replace(' ', '_')
    return type(f'MOONRAY_RENDER_PT_{slug}', (Panel,), {
        'bl_label': group['group'], 'bl_order': index, 'draw': draw,
        # Sampling and Light Paths open; the rest closed, like Cycles.
        'bl_options': set() if index < 2 else {'DEFAULT_CLOSED'}})


class MOONRAY_RENDER_PT_performance(Panel):
    bl_label = "Performance"
    bl_options = {'DEFAULT_CLOSED'}
    bl_order = 90  # before the built-in Color Management (100)

    def draw(self, context):
        self.setup().prop(context.scene.moonray, 'execution_mode')


class MOONRAY_RENDER_PT_film(Panel):
    bl_label = "Film"
    bl_options = {'DEFAULT_CLOSED'}
    bl_order = 50

    def draw(self, context):
        self.setup().prop(context.scene.render, 'film_transparent', text="Transparent Background")


class MOONRAY_RENDER_PT_passes(Panel):
    bl_label = "Passes"
    bl_context = 'view_layer'

    def draw(self, context):
        col = self.setup().column(heading="Include", align=True)
        col.prop(context.view_layer, 'use_pass_combined')
        col.prop(context.view_layer, 'use_pass_z')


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


# Built-in panels: everything engine-agnostic ('BLENDER_RENDER'), minus what Hydra ignores or our own panels replace,
# plus EEVEE's node-based material and world panels (Blender exports those node trees to Hydra).
_EXCLUDE = {'RENDER_PT_stamp', 'DATA_PT_light', 'DATA_PT_spot', 'NODE_DATA_PT_light', 'DATA_PT_falloff_curve',
            'RENDER_PT_post_processing', 'RENDER_PT_simplify', 'SCENE_PT_audio', 'RENDER_PT_freestyle'}
_INCLUDE_EEVEE = {'EEVEE_MATERIAL_PT_context_material', 'EEVEE_MATERIAL_PT_surface', 'EEVEE_WORLD_PT_surface'}


def _builtin_panels():
    for p in bpy.types.Panel.__subclasses__():
        ce = getattr(p, 'COMPAT_ENGINES', None)
        if ce is not None and (('BLENDER_RENDER' in ce and p.__name__ not in _EXCLUDE) or
                               ('BLENDER_EEVEE' in ce and p.__name__ in _INCLUDE_EEVEE)):
            yield p


_classes = (MoonRaySettings, MoonRayHydraRenderEngine,
            *(_settings_panel(i, g) for i, g in enumerate(SCENE_VARIABLES)),
            MOONRAY_RENDER_PT_film, MOONRAY_RENDER_PT_performance, MOONRAY_RENDER_PT_passes, MOONRAY_LIGHT_PT_light)


def register():
    _setup_runtime()
    for c in _classes:
        bpy.utils.register_class(c)
    bpy.types.Scene.moonray = bpy.props.PointerProperty(type=MoonRaySettings)
    for p in _builtin_panels():
        p.COMPAT_ENGINES.add(MoonRayHydraRenderEngine.bl_idname)


def unregister():
    for p in _builtin_panels():
        p.COMPAT_ENGINES.discard(MoonRayHydraRenderEngine.bl_idname)
    del bpy.types.Scene.moonray
    for c in reversed(_classes):
        bpy.utils.unregister_class(c)
