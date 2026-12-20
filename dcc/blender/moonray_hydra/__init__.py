# MoonRay for Blender: registers the hdMoonray Hydra delegate and exposes it as a render engine.
import json
import os
import re
import struct
from pathlib import Path

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, StringProperty

from . import bake, camera, export, nodes, objects, panels, world
from .panels import Panel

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
        ('scalar', "Scalar", "Scalar integrator"),
        ('xpu', "XPU", "GPU (OptiX) ray intersection, vectorized CPU shading; falls back to vectorized without a GPU")])
    ann['viewport_samples'] = IntProperty(
        name="Viewport Pixel Samples", default=0, min=0, soft_max=64,
        description="Square root of the samples per pixel in the viewport; 0 uses the render's sampling")
    ann['denoise'] = BoolProperty(name="Render", description="Denoise the final image (Combined pass)")
    ann['viewport_denoise'] = BoolProperty(name="Viewport", description="Denoise the viewport while it refines")
    ann['denoiser'] = EnumProperty(name="Denoiser", default='oidn', items=[
        ('oidn', "OpenImageDenoise", "Intel's denoiser, on the GPU or CPU"),
        ('optix', "OptiX", "NVIDIA's denoiser; needs an NVIDIA GPU")])
    ann['use_deep'] = BoolProperty(name="Deep EXR", description="Also write a deep EXR of the beauty in final renders")
    ann['deep_path'] = StringProperty(name="Deep File", subtype='FILE_PATH', default='//deep_####.exr',
                                      description="#### is the frame number")
    ann['use_rdla'] = BoolProperty(name="Export RDLA",
                                   description="Write the scene of each final render as a MoonRay scene file")
    ann['rdla_path'] = StringProperty(name="RDLA File", subtype='FILE_PATH', default='//scene_####.rdla',
                                      description="#### is the frame number")
    ann['bake_type'] = EnumProperty(name="Bake Type", items=[(k, v[0], "") for k, v in bake.TYPES.items()])
    ann['bake_margin'] = IntProperty(name="Margin", default=16, min=0, soft_max=64, subtype='PIXEL',
                                     description="Extend the result past the UV islands")
    return ann


def _frame_path(path, scene):
    path = re.sub('#+', lambda m: f'{scene.frame_current:0{len(m.group())}d}', path)
    return bpy.path.abspath(path).replace('\\', '/')


MoonRaySettings = type('MoonRaySettings', (bpy.types.PropertyGroup,), {'__annotations__': _settings_annotations()})


def _world_json(depsgraph):
    try:
        return world.world_setting(depsgraph.scene.world)
    except Exception as e:  # never lose the render over the world: fall back to Blender's export
        print(f"MoonRay: the world couldn't be translated ({e!r}); using Blender's export")
        return ''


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

    # Blender calls get_render_settings() from these, after syncing the depsgraph; material networks need it.
    def update(self, data, depsgraph):
        self._depsgraph, self._context, self._world = depsgraph, None, None
        self._updated, self._closed, self._camera_closed = None, {}, None
        self._motion = None if self.is_preview or bake.active() else objects.shutter(depsgraph.scene)
        self._frame = depsgraph.scene.frame_current_final
        if self._motion:
            objects.sample_motion(self, depsgraph, self._motion)
        super().update(data, depsgraph)

    def view_update(self, context, depsgraph):
        self._depsgraph, self._context = depsgraph, context
        self._world = _world_json(depsgraph)
        # Objects whose geometry settings are out of date; all of them the first time.
        self._updated = {u.id.original for u in depsgraph.updates if u.is_updated_geometry} \
            if hasattr(self, '_updated') else None
        super().view_update(context, depsgraph)

    def get_render_settings(self, engine_type):
        depsgraph = getattr(self, '_depsgraph', None)
        # A material preview renders Blender's preview scene: its camera, not the user's (DOF, panoramas).
        scene = depsgraph.scene if self.is_preview and depsgraph is not None else bpy.context.scene
        s = scene.moonray
        # All values every time: Hydra keeps settings it was given, so a value reset to default must be sent too.
        result = {f'moonray:sceneVariable:{a["name"]}': getattr(s, a['name'])
                  for g in SCENE_VARIABLES for a in g['attrs']}
        if self.is_preview:  # cheap, whatever the scene asks for: ~1 s for a 128 px preview
            result.update({'moonray:sceneVariable:sampling_mode': 'uniform', 'moonray:sceneVariable:pixel_samples': 8})
        viewport = engine_type == 'VIEWPORT'
        if viewport and s.viewport_samples:
            result.update({'moonray:sceneVariable:sampling_mode': 'uniform',
                           'moonray:sceneVariable:pixel_samples': s.viewport_samples})
        result['executionMode'] = s.execution_mode
        final = not viewport and not self.is_preview
        result['moonray:denoise'] = s.denoiser if (s.viewport_denoise if viewport else final and s.denoise) else ''
        result['moonray:denoiseProgressive'] = viewport
        result['moonray:reloadTextures'] = panels.texture_reloads
        files = final and not bake.active()
        result['moonray:deepOutput'] = _frame_path(s.deep_path, scene) if files and s.use_deep else ''
        if files and s.use_rdla:
            result['rdlOutput'] = _frame_path(s.rdla_path, scene)
        # Shows the world (a dome light) as background, like Cycles; Film > Transparent hides it.
        result['moonray:sceneVariable:lights_visible_in_camera'] = not scene.render.film_transparent
        # ... and with alpha 1, as Cycles does (MoonRay leaves alpha 0 where the camera sees lights).
        result['moonray:opaqueBackground'] = not scene.render.film_transparent
        # Meters per Blender unit; MoonRay uses it for camera depth of field (mm focal length, f-stop).
        result['moonray:sceneVariable:scene_scale'] = scene.unit_settings.scale_length
        result.update(camera.camera_settings(scene, engine_type, getattr(self, '_context', None)))
        motion, closed = getattr(self, '_motion', None), getattr(self, '_camera_closed', None)
        result['moonray:motionSteps'] = f'{motion[0]} {motion[1]}' if motion else ''
        result['moonray:camera:xform1'] = ' '.join(map(repr, closed)) if closed else ''
        if motion:
            result.update({'moonray:camera:mb_shutter_open': motion[0], 'moonray:camera:mb_shutter_close': motion[1]})
        if depsgraph is not None:
            if not hasattr(self, '_material_keys'):
                self._material_keys = set()
            result.update(export.material_settings(depsgraph, self._material_keys))
            w = getattr(self, '_world', None)
            result['moonray:light:/scene/World'] = _world_json(depsgraph) if w is None else w
            _lightgroup_labels(depsgraph, result)
            result.update(objects.object_settings(self, depsgraph, getattr(self, '_updated', None)))
            result.update(bake.camera_settings(depsgraph))
        if engine_type != 'VIEWPORT':
            if depsgraph is not None:
                self._crypto_meta = _cryptomatte_settings(depsgraph, result)
            # Blender looks up each registered pass by name here to find the Hydra AOV that fills it. It also builds
            # prim paths from AOV names, so expressions ("lpe:C<RD>L") go through a plain alias that hdMoonray
            # resolves with the "moonray:aov:<alias>" setting.
            for layer in scene.view_layers:
                for name, aov, *_ in _passes(layer):
                    if not re.fullmatch(r'\w+', aov):
                        alias = 'mr_' + re.sub(r'\W', '_', name)
                        result[f'moonray:aov:{alias}'] = aov
                        aov = alias
                    result[f'aovToken:{name}'] = aov
        return result

    def render(self, depsgraph):
        try:
            super().render(depsgraph)
        finally:
            if self._motion:  # the depsgraph is at shutter open
                objects.frame_set(self, self._frame)
        meta = getattr(self, '_crypto_meta', None)
        if meta:  # the compositor's Cryptomatte node finds layers and names through these
            result = self.get_result()
            for key, value in meta.items():
                result.stamp_data_add_field(key, value)

    def update_render_passes(self, scene, render_layer):
        for name, _, channels, chan_id, kind in _passes(render_layer):
            self.register_pass(scene, render_layer, name, channels, chan_id, kind)


# Built-in Blender passes: (view layer flag, pass name, hdMoonray AOV, channels, channel ids, pass type).
# Channel counts must match the AOV's format exactly: Blender copies width*height*components floats per pass.
# Light passes are light path expressions (OSL syntax; [<L.>O] = any light or emissive surface); colour passes are
# material AOVs (lobe albedo).
_LPE_TO_LIGHTS = "[<L.>O]"
BUILTIN_PASSES = [
    ('use_pass_combined', 'Combined', 'color', 4, 'RGBA', 'COLOR'),
    # cameraDepth is linear Z like Blender's Z pass; hdMoonray's "depth" is remapped to GL clip space.
    ('use_pass_z', 'Depth', 'cameraDepth', 1, 'Z', 'VALUE'),
    ('use_pass_normal', 'Normal', 'normal', 3, 'XYZ', 'VECTOR'),
    ('use_pass_position', 'Position', 'P', 3, 'XYZ', 'VECTOR'),
    ('use_pass_uv', 'UV', 'St', 2, 'UV', 'VECTOR'),
    ('use_pass_diffuse_direct', 'Diffuse Direct', f'lpe:C<RD>{_LPE_TO_LIGHTS}', 3, 'RGB', 'COLOR'),
    ('use_pass_diffuse_indirect', 'Diffuse Indirect', f'lpe:C<RD>.+{_LPE_TO_LIGHTS}', 3, 'RGB', 'COLOR'),
    ('use_pass_diffuse_color', 'Diffuse Color', 'shader:D.albedo', 3, 'RGB', 'COLOR'),
    ('use_pass_glossy_direct', 'Glossy Direct', f'lpe:C<R[GS]>{_LPE_TO_LIGHTS}', 3, 'RGB', 'COLOR'),
    ('use_pass_glossy_indirect', 'Glossy Indirect', f'lpe:C<R[GS]>.+{_LPE_TO_LIGHTS}', 3, 'RGB', 'COLOR'),
    ('use_pass_glossy_color', 'Glossy Color', 'shader:G.albedo', 3, 'RGB', 'COLOR'),
    ('use_pass_transmission_direct', 'Transmission Direct', f'lpe:C<T.>{_LPE_TO_LIGHTS}', 3, 'RGB', 'COLOR'),
    ('use_pass_transmission_indirect', 'Transmission Indirect', f'lpe:C<T.>.+{_LPE_TO_LIGHTS}', 3, 'RGB', 'COLOR'),
    ('use_pass_transmission_color', 'Transmission Color', 'shader:T.albedo', 3, 'RGB', 'COLOR'),
    ('use_pass_emit', 'Emission', 'lpe:CO', 3, 'RGB', 'COLOR'),
    # Lights seen directly by the camera: the world and any visible light shapes.
    ('use_pass_environment', 'Environment', 'lpe:C<L.>', 3, 'RGB', 'COLOR'),
]
# MoonRay state variables a custom AOV can output, with their channel counts (hdMoonray RenderBuffer.cc).
STATE_VARIABLES = {'P': 3, 'N': 3, 'Ng': 3, 'St': 2, 'dPds': 3, 'dPdt': 3, 'dSdx': 1, 'dSdy': 1, 'dTdx': 1,
                   'dTdy': 1, 'Wp': 3, 'Z': 1, 'motionvec': 2}
_CHANNEL_IDS = {1: ('X', 'VALUE'), 2: ('XY', 'VECTOR'), 3: ('RGB', 'COLOR')}


def _lightgroup_labels(depsgraph, result):
    """Blender light groups become MoonRay labels, which light path expressions select: a light's "label"
    (objects.py), the world dome's, and the material label of emissive meshes. MoonRay labels emission per material, so
    a material gets its objects' group only when they all share one."""
    mat_groups = {}
    for ob in depsgraph.objects:
        group = getattr(ob, 'lightgroup', '')
        if not group:
            continue
        for slot in getattr(ob, 'material_slots', ()):
            if slot.material:
                mat_groups.setdefault(f'moonray:material:/scene/M_{slot.material.as_pointer():016X}', set()).add(group)
    for key, groups in mat_groups.items():
        if len(groups) == 1 and result.get(key):
            network = json.loads(result[key])
            surface = network.get('surface', {}).get('nodes')
            if surface:
                surface[-1].setdefault('params', {})['label'] = next(iter(groups))
                result[key] = json.dumps(network)
    world_group = getattr(depsgraph.scene.world, 'lightgroup', '')
    if world_group:
        w = result.get('moonray:light:/scene/World')
        w = json.loads(w) if w else {}
        w.setdefault('params', {})['label'] = world_group
        result['moonray:light:/scene/World'] = json.dumps(w)


def _mmh3(name):
    """MurmurHash3_x86_32 (seed 0) of a name: Cryptomatte's id hash."""
    data, h, m = name.encode(), 0, 0xFFFFFFFF

    def mix(k):
        k = (k * 0xCC9E2D51) & m
        return (((k << 15) | (k >> 17)) & m) * 0x1B873593 & m

    n = len(data) // 4 * 4
    for i in range(0, n, 4):
        h ^= mix(int.from_bytes(data[i:i + 4], 'little'))
        h = ((((h << 13) | (h >> 19)) & m) * 5 + 0xE6546B64) & m
    if len(data) > n:
        h ^= mix(int.from_bytes(data[n:], 'little'))
    h ^= len(data)
    for shift, mul in ((16, 0x85EBCA6B), (13, 0xC2B2AE35)):
        h = ((h ^ (h >> shift)) * mul) & m
    return h ^ (h >> 16)


def _crypto_float(h):
    """Cryptomatte's uint32 -> float32 id: never a denormal, inf or NaN."""
    if (h >> 23) & 255 in (0, 255):
        h ^= 1 << 23
    return struct.unpack('<f', struct.pack('<I', h))[0]


assert _mmh3('hello') == 0x248BFA47 and _mmh3('') == 0


# Cryptomatte: MoonRay keeps one id per render (its first deep_id_attribute_names entry), so of Blender's Object,
# Material and Asset mattes the first one enabled is rendered.
CRYPTO_TYPES = (('use_pass_cryptomatte_object', 'CryptoObject'), ('use_pass_cryptomatte_material', 'CryptoMaterial'),
                ('use_pass_cryptomatte_asset', 'CryptoAsset'))


def _crypto_type(layer, warn=False):
    enabled = [name for flag, name in CRYPTO_TYPES if getattr(layer, flag)]
    if warn and len(enabled) > 1:
        print(f"MoonRay: view layer '{layer.name}': renders {enabled[0]} only; MoonRay has one cryptomatte per render")
    return enabled[0] if enabled else None


def _crypto_names(depsgraph, kind):
    """{prim path: name} whose hashes are the cryptomatte ids. hdMoonray matches a mesh by its own path, its parent's
    (Blender's per-material submeshes of an object) or its material's."""
    if kind == 'CryptoMaterial':
        return {f'/scene/M_{idb.as_pointer():016X}': idb.name for idb in depsgraph.ids
                if isinstance(idb, bpy.types.Material)}
    names = {}
    for ob in depsgraph.objects:
        top = ob
        while kind == 'CryptoAsset' and top.parent:  # Cycles' asset: the topmost parent
            top = top.parent
        names[f'/scene/O_{ob.as_pointer():016X}'] = top.name
    return names


def _cryptomatte_settings(depsgraph, result):
    """Render settings for the view layer's cryptomatte; returns the metadata Blender's compositor reads (Cycles')."""
    layer = depsgraph.view_layer
    kind = _crypto_type(layer, warn=True)
    if kind is None:
        return {}
    result['moonray:sceneVariable:deep_id_attribute_names'] = 'cryptomatte_id'
    result['moonray:cryptomatteDepth'] = min(16, layer.pass_cryptomatte_depth)
    names = _crypto_names(depsgraph, kind)
    for path, name in names.items():
        result[f'moonray:cryptomatte:{path}'] = _crypto_float(_mmh3(name))
    layer_name = f'{layer.name}.{kind}'
    prefix = f'cryptomatte/{_mmh3(layer_name):08x}'[:len('cryptomatte/') + 7]
    manifest = {n: f'{_mmh3(n):08x}' for n in sorted(set(names.values()))}
    return {f'{prefix}/name': layer_name, f'{prefix}/hash': 'MurmurHash3_32',
            f'{prefix}/conversion': 'uint32_to_float32', f'{prefix}/manifest': json.dumps(manifest)}


def _lpe_label(name):
    """Light path expression for everything a light group emits: its lights and its emissive materials."""
    return f"lpe:C.*[<L.'{name}'><O.'{name}'>]"


def _passes(layer):
    """(pass name, hdMoonray AOV, channels, channel ids, pass type) for every pass enabled on a view layer."""
    out = [p[1:] for p in BUILTIN_PASSES if getattr(layer, p[0])]
    # Light groups, named like Cycles' passes.
    out += [(f'Combined_{g.name}', _lpe_label(g.name), 3, 'RGB', 'COLOR') for g in layer.lightgroups]
    # Cryptomatte layers like Cycles': <type>00, 01, ... each two (id, coverage) pairs.
    kind = _crypto_type(layer)
    if kind:
        out += [(f'{kind}{i:02d}', f'cryptomatte:{i}', 4, 'rgba', 'COLOR')
                for i in range((min(16, layer.pass_cryptomatte_depth) + 1) // 2)]
    for aov in layer.moonray_aovs:
        if not aov.name or (aov.kind != 'state' and not aov.expression):
            continue
        if aov.kind == 'state':
            channels, token = STATE_VARIABLES[aov.state_variable], aov.state_variable
        else:
            channels, token = 3, f'{aov.kind}:{aov.expression}'
        out.append((aov.name, token, channels, *_CHANNEL_IDS[channels]))
    return out


class MoonRayAOV(bpy.types.PropertyGroup):
    name: bpy.props.StringProperty(name="Name", default="AOV", description="Render pass name")
    kind: EnumProperty(name="Type", default='lpe', items=[
        ('lpe', "Light Path", "Light path expression (OSL syntax), e.g. C<RD>L or CG[<L.>O]"),
        ('shader', "Material", "Material AOV, e.g. albedo, D.color, R.albedo, emission"),
        ('primvars', "Primvar", "Primitive attribute (geometry primvar) by name, as color"),
        ('state', "State Variable", "Shading state: position, normals, UVs, derivatives, depth, motion")])
    expression: bpy.props.StringProperty(name="Expression")
    state_variable: EnumProperty(name="Variable", items=[(k, k, f"{v} channel(s)") for k, v in STATE_VARIABLES.items()])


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
        layout, s = self.setup(), context.scene.moonray
        layout.prop(s, 'execution_mode')
        layout.prop(s, 'viewport_samples')
        layout.operator('moonray.reload_textures')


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
        layout, layer = self.setup(), context.view_layer
        for heading, flags in (
                ("Data", ('use_pass_combined', 'use_pass_z', 'use_pass_normal', 'use_pass_position', 'use_pass_uv')),
                ("Diffuse", ('use_pass_diffuse_direct', 'use_pass_diffuse_indirect', 'use_pass_diffuse_color')),
                ("Glossy", ('use_pass_glossy_direct', 'use_pass_glossy_indirect', 'use_pass_glossy_color')),
                ("Transmission", ('use_pass_transmission_direct', 'use_pass_transmission_indirect',
                                  'use_pass_transmission_color')),
                ("Other", ('use_pass_emit', 'use_pass_environment'))):
            col = layout.column(heading=heading, align=True)
            for f in flags:
                col.prop(layer, f)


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
        if light.type != 'SUN':
            col.template_ID(light.moonray, 'texture', open='image.open', text="Texture")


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


_classes = (MoonRaySettings, MoonRayAOV, MoonRayHydraRenderEngine,
            *(_settings_panel(i, g) for i, g in enumerate(SCENE_VARIABLES)),
            MOONRAY_RENDER_PT_film, MOONRAY_RENDER_PT_performance, MOONRAY_RENDER_PT_passes, MOONRAY_UL_aovs,
            MOONRAY_OT_aov_add, MOONRAY_OT_aov_remove, MOONRAY_RENDER_PT_aovs, MOONRAY_RENDER_PT_lightgroups,
            _lightgroup_panel('object', 'object'), _lightgroup_panel('world', 'world'), MOONRAY_LIGHT_PT_light,
            *panels.CLASSES)


def register():
    _setup_runtime()
    objects.register()  # before the panels: they show its properties
    for c in _classes:
        bpy.utils.register_class(c)
    nodes.register()
    bpy.types.Scene.moonray = bpy.props.PointerProperty(type=MoonRaySettings)
    bpy.types.ViewLayer.moonray_aovs = bpy.props.CollectionProperty(type=MoonRayAOV)
    bpy.types.ViewLayer.moonray_aov_index = bpy.props.IntProperty()
    for p in _builtin_panels():
        p.COMPAT_ENGINES.add(MoonRayHydraRenderEngine.bl_idname)


def unregister():
    for p in _builtin_panels():
        p.COMPAT_ENGINES.discard(MoonRayHydraRenderEngine.bl_idname)
    del bpy.types.Scene.moonray
    del bpy.types.ViewLayer.moonray_aovs
    del bpy.types.ViewLayer.moonray_aov_index
    nodes.unregister()
    for c in reversed(_classes):
        bpy.utils.unregister_class(c)
    objects.unregister()
