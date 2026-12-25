# MoonRay for Blender: registers the hdMoonray Hydra delegate and exposes it as a render engine.
import ctypes
import functools
import json
import math
import os
import re
from pathlib import Path

import bpy

from . import bake, camera, export, host, motion, nodes, objects, panels, partial, passes, settings, world

DELEGATE_ID = 'HdMoonrayRendererPlugin'


def _setup_runtime():
    if not ctypes.windll.kernel32.IsProcessorFeaturePresent(40):  # PF_AVX2_INSTRUCTIONS_AVAILABLE
        raise RuntimeError("MoonRay needs a processor with AVX2, which this computer doesn't have")
    # paths.json is written by the CMake install (dcc/blender/paths.json.in) with this build's absolute paths.
    # scripts/package.py writes relative paths instead, resolved against this folder.
    here = Path(__file__).parent
    paths = json.loads((here / 'paths.json').read_text())
    absp = lambda p: str((here / p).resolve())
    # USD loads the delegate with LoadLibraryEx(LOAD_WITH_ALTERED_SEARCH_PATH), so its MoonRay/vcpkg dependencies
    # resolve through PATH.
    dirs = [absp(p) for p in paths['dll_dirs']]
    others = [p for p in os.environ.get('PATH', '').split(os.pathsep) if p not in dirs]  # enabled again
    os.environ['PATH'] = os.pathsep.join(dirs + others)
    os.environ.setdefault('RDL2_DSO_PATH', absp(paths['rdl2_dso_path']))
    os.environ.setdefault('MOONRAY_CLASS_PATH', absp(paths['class_path']))

    from pxr import Plug
    Plug.Registry().RegisterPlugins([absp(paths['plugin_dir'])])


@functools.cache
def _last_render_error():
    from pxr import Plug
    delegate = ctypes.CDLL(Plug.Registry().GetPluginWithName('hd_moonray_debug').path)
    return getattr(delegate, 'hdMoonray_lastRenderError', None)  # an older delegate has none


def _render_error(kind=0):
    """Why the last frame of a render (kind 0), viewport (1) or preview (2) didn't start, or '': Blender shows no error of a
    delegate (RndrRenderer.cc)."""
    text, read = ctypes.create_string_buffer(1000), _last_render_error()
    return text.value.decode('utf-8', 'replace') if read and read(kind, text, len(text)) else ''


def _frame_path(path, frame):
    path = re.sub('#+', lambda m: f'{frame:0{len(m.group())}d}', path)
    return bpy.path.abspath(path).replace('\\', '/')


class MoonRayHydraRenderEngine(bpy.types.HydraRenderEngine):
    bl_idname = 'HYDRA_MOONRAY'
    bl_label = "MoonRay"
    bl_info = "MoonRay path tracer"

    # Material previews render through this engine too (tests/blender_preview.py: about 1 s each, 128 px).
    bl_use_preview = True
    bl_use_eevee_viewport = True  # Material Preview shading, as with Cycles: MoonRay would show nothing there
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
        self._motion = None  # a motion.Motion: final renders with motion blur
        self._crypto_meta = {}
        self._checkpoint_path = None  # of the render in progress
        self._share = None  # metadata of one machine's share of a frame

    # Blender calls get_render_settings() from these, after syncing the depsgraph; material networks need it.
    def update(self, data, depsgraph):
        self._depsgraph, self._context, self._updated, self._motion = depsgraph, None, None, None
        if not (self.is_preview or bake.active()):
            if self.engine_ptr and motion.shutter(depsgraph.scene_eval):
                # Persistent Data: sampling moves the depsgraph, which then forgets what was edited since the last render.
                import _bpy_hydra
                _bpy_hydra.engine_update(self.engine_ptr, depsgraph, None)
            self._motion = motion.sample(self, depsgraph)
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
                 # Baking renders through a camera of its own.
                 {} if bake.active() else camera.camera_overrides(depsgraph, engine_type, self._context, materials),
                 motion.overrides(self._motion),
                 materials,
                 world.world_overrides(depsgraph),
                 passes.lightgroup_labels(depsgraph),
                 objects.object_overrides(depsgraph, self._store, reads, self._motion, self._updated),
                 bake.bake_overrides(depsgraph, materials)]
        if engine_type != 'VIEWPORT':
            aovs, self._crypto_meta = passes.pass_overrides(depsgraph)
            parts += [aovs, self._partial_overrides(depsgraph, aovs)]
        return self._host.settings(depsgraph, *parts)

    def _frame(self, scene):
        # With motion blur the depsgraph is at shutter open, maybe in the frame before.
        return math.floor(self._motion.time.frame) if self._motion else scene.frame_current

    def _partial_overrides(self, depsgraph, aovs):
        """Checkpoints, or one machine's share of the frame. The variables are always sent: "" doesn't reset them."""
        scene = depsgraph.scene_eval
        s, final = scene.moonray, not self.is_preview and not bake.active()
        split = final and s.use_split
        self._checkpoint_path = None
        self._share = f'{s.split_machine}/{s.split_machines}' if split else None
        variables = {'num_machines': s.split_machines if split else -1,
                     'machine_id': s.split_machine - 1 if split else -1,
                     'checkpoint_interval': s.checkpoint_interval, 'checkpoint_time_cap': s.checkpoint_time_cap}
        render = {}
        if split:
            if s.split_machine > s.split_machines:
                self.report({'ERROR'}, f"Machine {self._share} doesn't exist: its image can't be merged")
            variables.update(partial.share_sampling(s.split_machines, s.pixel_samples, s.min_adaptive_samples,
                                                    s.max_adaptive_samples, s.target_adaptive_error))
            render['denoise'] = None  # the merged image is the one to denoise
            aovs = {'aov': {partial.SAMPLES_PASS: 'weight'}}
        elif final and s.use_checkpoint:
            render = self._checkpoint(depsgraph, scene, aovs['aov'].values())
        return {'variable': variables, 'render': render, 'aov': aovs['aov']}

    def _checkpoint(self, depsgraph, scene, aovs):
        s, r = scene.moonray, scene.render
        layer = depsgraph.view_layer_eval.name if sum(v.use for v in scene.view_layers) > 1 else None
        path = _frame_path(partial.checkpoint_path(s.checkpoint_path, layer), self._frame(scene))
        size = [n * r.resolution_percentage // 100 for n in (r.resolution_x, r.resolution_y)]
        if r.use_border:
            size = [int(size[0] * (r.border_max_x - r.border_min_x)), int(size[1] * (r.border_max_y - r.border_min_y))]
        guides = ('denoise_albedo', 'denoise_normal') if s.denoise else ()  # RndrRenderer::setDenoise
        try:
            resume, problem = partial.start_checkpoint(path, s.use_resume, size, s.sampling_mode == 'adaptive',
                                                       (*aovs, *guides))
        except OSError as e:
            self.report({'ERROR'}, f"Rendering without checkpoints: {e}")
            return {}
        if problem:
            self.report({'WARNING'}, f"Rendering from the start, can't go on from {path}: {problem}. "
                                     "It is kept with the ending .bak")
        # A resumed render has no deep data of the samples before.
        self._checkpoint_path = path
        return {'checkpointFile': path, 'resumeRender': resume, 'deepOutput': None}

    def _scene_overrides(self, engine_type, scene):
        s, viewport = scene.moonray, engine_type == 'VIEWPORT'
        final = not viewport and not self.is_preview
        files = final and not bake.active()
        frame = self._frame(scene)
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
                  'preview': self.is_preview,
                  'reloadTextures': panels.texture_reloads,
                  'deepOutput': _frame_path(s.deep_path, frame) if files and s.use_deep else None,
                  # Alpha 1 where the camera sees the world, as Cycles does (MoonRay leaves it 0 where it sees lights).
                  'opaqueBackground': not scene.render.film_transparent,
                  'noDefaultLight': True}  # a scene without lights and world is black
        if files and s.use_rdla:
            render['rdlOutput'] = _frame_path(s.rdla_path, frame)
        return {'variable': variables, 'render': render}

    def render(self, depsgraph):
        try:
            super().render(depsgraph)
        finally:
            if self._motion:  # the depsgraph is at shutter open
                motion.frame_set(self, self._motion.time.frame)
        if self.engine_ptr and (error := _render_error(2 if self.is_preview else 0)):
            self.report({'ERROR'}, f"MoonRay couldn't render the frame: {error}")
        if self._checkpoint_path and os.path.exists(self._checkpoint_path + partial.PART):
            self.report({'ERROR'}, f"The last checkpoint is incomplete or couldn't replace {self._checkpoint_path}, "
                                   f"which another program may have open: it is {partial.PART} next to it")
        # The compositor's Cryptomatte node finds layers and names through these.
        stamp = {**self._crypto_meta, **({partial.SHARE: self._share} if self._share else {})}
        if stamp:
            result = self.get_result()
            for key, value in stamp.items():
                result.stamp_data_add_field(key, value)

    def view_draw(self, context, depsgraph):
        super().view_draw(context, depsgraph)
        if self.engine_ptr and (error := _render_error(1)):
            self.update_stats("MoonRay couldn't render", error)  # Blender drops the reports of a viewport

    def update_render_passes(self, scene, render_layer):
        for name, _, channels, chan_id, kind in passes.enabled_passes(render_layer, scene):
            self.register_pass(scene, render_layer, name, channels, chan_id, kind)
        if scene.moonray.use_split and not (self.is_preview or bake.active()):
            self.register_pass(scene, render_layer, partial.SAMPLES_PASS, 1, 'X', 'VALUE')


# Built-in panels: everything engine-agnostic ('BLENDER_RENDER'), minus what Hydra ignores or our own panels replace,
# plus EEVEE's node-based material and world panels (Blender exports those node trees to Hydra) and depth of field.
_EXCLUDE = {'RENDER_PT_stamp', 'DATA_PT_light', 'DATA_PT_spot', 'NODE_DATA_PT_light', 'DATA_PT_falloff_curve',
            'RENDER_PT_post_processing', 'RENDER_PT_simplify', 'SCENE_PT_audio', 'RENDER_PT_freestyle',
            'DATA_PT_volume_render'}
_INCLUDE_EEVEE = {'EEVEE_MATERIAL_PT_context_material', 'EEVEE_MATERIAL_PT_surface', 'EEVEE_MATERIAL_PT_volume',
                  'EEVEE_MATERIAL_PT_displacement', 'MATERIAL_PT_preview', 'EEVEE_WORLD_PT_surface',
                  'EEVEE_WORLD_PT_volume', 'DATA_PT_camera_dof'}


def _builtin_panels():
    for p in bpy.types.Panel.__subclasses__():
        ce = getattr(p, 'COMPAT_ENGINES', None)
        if ce is not None and (('BLENDER_RENDER' in ce and p.__name__ not in _EXCLUDE) or
                               ('BLENDER_EEVEE' in ce and p.__name__ in _INCLUDE_EEVEE)):
            yield p


_classes = (MoonRayHydraRenderEngine, *panels.CLASSES)


def register():
    _setup_runtime()
    camera.register()
    objects.register()  # before the panels: they show its properties
    for c in _classes:
        bpy.utils.register_class(c)
    settings.register()
    nodes.register()
    for name, prop in panels.VIEW_LAYER.items():
        setattr(bpy.types.ViewLayer, name, prop)
    for p in _builtin_panels():
        p.COMPAT_ENGINES.add(MoonRayHydraRenderEngine.bl_idname)


def unregister():
    for p in _builtin_panels():
        p.COMPAT_ENGINES.discard(MoonRayHydraRenderEngine.bl_idname)
    for name in panels.VIEW_LAYER:
        delattr(bpy.types.ViewLayer, name)
    nodes.unregister()
    settings.unregister()
    for c in reversed(_classes):
        bpy.utils.unregister_class(c)
    objects.unregister()
    camera.unregister()
