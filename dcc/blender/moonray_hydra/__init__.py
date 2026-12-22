# MoonRay for Blender: registers the hdMoonray Hydra delegate and exposes it as a render engine.
import json
import math
import os
import re
from pathlib import Path

import bpy

from . import bake, camera, export, host, nodes, objects, panels, passes, settings, world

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


def _frame_path(path, frame):
    path = re.sub('#+', lambda m: f'{frame:0{len(m.group())}d}', path)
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
        # The scene being rendered (not always the active one; Blender's own for a preview), with its animation.
        scene = depsgraph.scene_eval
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
        # With motion blur the depsgraph is at shutter open, maybe in the frame before.
        frame = math.floor(self._motion.frame) if self._motion else scene.frame_current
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
                  'deepOutput': _frame_path(s.deep_path, frame) if files and s.use_deep else None,
                  # Alpha 1 where the camera sees the world, as Cycles does (MoonRay leaves it 0 where it sees lights).
                  'opaqueBackground': not scene.render.film_transparent}
        if files and s.use_rdla:
            render['rdlOutput'] = _frame_path(s.rdla_path, frame)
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


_classes = (MoonRayHydraRenderEngine, *panels.CLASSES)


def register():
    _setup_runtime()
    objects.register()  # before the panels: they show its properties
    for c in _classes:
        bpy.utils.register_class(c)
    settings.register()
    nodes.register()
    bpy.types.ViewLayer.moonray_aovs = bpy.props.CollectionProperty(type=panels.MoonRayAOV)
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
