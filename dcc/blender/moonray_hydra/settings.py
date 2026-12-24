# The Render tab's MoonRay settings: Scene.moonray and its panels. Names, enums and tooltips come from MoonRay's class
# metadata (scene_variables.json, scripts/gen_blender_settings.py); this file adds better defaults for Blender, clearer
# labels, limits and the panel layout, which follows Cycles'.
import json
from pathlib import Path

import bpy
from bpy.props import BoolProperty, CollectionProperty, EnumProperty, FloatProperty, IntProperty, StringProperty

from . import bake, partial
from .catalogue import nice
from .objects import tagged
from .panels import ENGINE_ID, Panel

SCENE_VARIABLES = {a['name']: a for g in json.loads((Path(__file__).parent / 'scene_variables.json').read_text())
                   for a in g['attrs']}

# Where MoonRay's own default doesn't suit Blender (enums by MoonRay key).
DEFAULTS = {
    # MoonRay's bounces (5 in all, 2 diffuse, 2 glossy, 3 mirror) darken glass behind glass and interiors.
    'max_depth': 8,
    'max_diffuse_depth': 3,
    'max_glossy_depth': 3,
    'max_mirror_depth': 6,
    'enable_presence_shadows': True,  # otherwise alpha cut-outs (leaves, decals) cast solid shadows
    'max_geometry_resolution': 64,  # MoonRay's is INT_MAX: turning the limit on would do nothing
}
LABELS = {
    'sampling_mode': "Mode", 'pixel_samples': "Pixel Samples", 'min_adaptive_samples': "Min Samples",
    'max_adaptive_samples': "Max Samples", 'target_adaptive_error': "Target Error",
    'light_sampling_mode': "Light Selection", 'light_sampling_quality': "Selection Quality",
    'light_samples': "Light", 'bsdf_samples': "Material", 'bssrdf_samples': "Subsurface",
    'disable_optimized_hair_sampling': "Separate Hair Lobes", 'lock_frame_noise': "Same Noise Every Frame",
    'max_depth': "Total", 'max_diffuse_depth': "Diffuse", 'max_glossy_depth': "Glossy", 'max_mirror_depth': "Mirror",
    'max_hair_depth': "Hair", 'max_volume_depth': "Volume", 'max_subsurface_per_path': "Subsurface",
    'max_presence_depth': "Transparent", 'russian_roulette_threshold': "Russian Roulette",
    'transparency_threshold': "Transparency", 'presence_threshold': "Presence",
    'sample_clamping_value': "Max Sample Value", 'sample_clamping_depth': "From Bounce",
    'roughness_clamping_factor': "Roughen Indirect",
    'volume_quality': "Quality", 'volume_shadow_quality': "Shadow Quality",
    'volume_illumination_samples': "Light Samples",
    'volume_indirect_samples': "Indirect Samples", 'volume_opacity_threshold': "Opacity Threshold",
    'volume_overlap_mode': "Overlap", 'volume_attenuation_factor': "Attenuation",
    'volume_contribution_factor': "Scattering",
    'volume_phase_attenuation_factor': "Anisotropy",
    'pixel_filter': "Filter", 'pixel_filter_width': "Filter Width", 'texture_blur': "Blur",
    'texture_cache_size': "Cache Size (MB)", 'texture_file_handles': "Open Files",
    'fast_geometry_update': "Keep Subdivision Data", 'slerp_xforms': "Curved Rotation",
    'enable_dof': "Depth of Field", 'enable_displacement': "Displacement",
    'enable_subsurface_scattering': "Subsurface Scattering", 'enable_shadowing': "Shadows",
    'enable_presence_shadows': "Transparent Shadows", 'shadow_terminator_fix': "Shadow Terminator",
    'enable_max_geometry_resolution': "Limit Subdivision", 'max_geometry_resolution': "Max Resolution",
    'deep_format': "Format", 'deep_curvature_tolerance': "Curvature Tolerance", 'deep_z_tolerance': "Depth Tolerance",
    'deep_vol_compression_res': "Volume Steps",
    'propagate_visibility_bounce_type': "Inherit Ray Visibility", 'cryptomatte_multi_presence': "Through Transparency",
}
HELP = {
    'max_presence_depth': "How many transparent surfaces (Alpha or Presence below 1) a ray passes through; the next "
                          "one is treated as opaque",
    'enable_presence_shadows': "Surfaces with Alpha or Presence below 1 cast lighter shadows. Faster when off, but "
                               "they then cast solid ones",
    'slerp_xforms': "Blur rotating objects along an arc instead of a straight line between the shutter's ends",
    'propagate_visibility_bounce_type': "Rays keep the type of every bounce so far, not only the last one: an object "
                                        "is visible if its Ray Visibility allows any of them",
}
# min/max are hard limits, soft_* the sliders'; everything else starts at 0.
LIMITS = {
    'pixel_samples': dict(min=1, soft_max=32), 'min_adaptive_samples': dict(min=1, soft_max=256),
    'max_adaptive_samples': dict(min=1, soft_max=16384), 'target_adaptive_error': dict(min=0.0, soft_max=50.0),
    **{k: dict(min=0, soft_max=8) for k in ('light_samples', 'bsdf_samples', 'bssrdf_samples')},
    **{k: dict(min=0, soft_max=32) for k in ('max_depth', 'max_diffuse_depth', 'max_glossy_depth', 'max_mirror_depth',
                                           'max_hair_depth', 'max_volume_depth', 'max_presence_depth')},
    'deep_curvature_tolerance': dict(min=0.0, soft_max=180.0), 'deep_vol_compression_res': dict(min=1, soft_max=64),
    'max_geometry_resolution': dict(min=1, soft_max=256), 'texture_cache_size': dict(min=64, soft_max=64000),
    **{k: dict(min=0.0, max=1.0, subtype='FACTOR') for k in (
        'light_sampling_quality', 'presence_quality', 'transparency_threshold', 'presence_threshold',
        'roughness_clamping_factor', 'volume_opacity_threshold', 'volume_attenuation_factor',
        'volume_contribution_factor', 'volume_phase_attenuation_factor')},
}
ENUM_NAMES = {'openexr2.0': "OpenEXR", 'opendcx2.0': "OpenDCX (Subpixel Masks)", 'rnd': "Random",
              'On (Sine Compensation Alternative)': "On (Sine)",
              'On (GGX Compensation Alternative)': "On (GGX)", 'On (Cosine Compensation Alternative': "On (Cosine)"}

# Greyed out unless the condition holds.
ACTIVE_IF = {
    'light_sampling_quality': lambda s: s.light_sampling_mode == 'adaptive',
    'max_geometry_resolution': lambda s: s.enable_max_geometry_resolution,
    'sample_clamping_depth': lambda s: s.sample_clamping_value > 0,
    'enable_presence_shadows': lambda s: s.enable_shadowing,
    'shadow_terminator_fix': lambda s: s.enable_shadowing,
    **{k: lambda s: s.max_volume_depth > 1 for k in (
        'volume_attenuation_factor', 'volume_contribution_factor', 'volume_phase_attenuation_factor')},
}


def _prop(a):
    n = a['name']
    default = DEFAULTS.get(n, a['default'])
    kw = dict(name=LABELS.get(n) or nice(a['label']), description=HELP.get(n, a['comment']))
    if 'enum' in a:
        default = next((k for k, v in a['enum'] if v == default), default)
        return EnumProperty(items=[(k, ENUM_NAMES.get(k) or nice(k), "") for k, _ in a['enum']], default=default, **kw)
    if a['type'] == 'Bool':
        return BoolProperty(default=bool(default), **kw)
    prop = IntProperty if a['type'] == 'Int' else FloatProperty
    if a['type'] == 'Float':
        kw['precision'] = 3
    return prop(default=default, **kw, **LIMITS.get(n, dict(min=0)))


def _annotations():
    ann = {n: _prop(a) for n, a in SCENE_VARIABLES.items()}
    # hdMoonray's own setting (not a scene variable): how MoonRay runs its integrator.
    ann['execution_mode'] = EnumProperty(name="Device", default='auto', description="What MoonRay renders on", items=[
        ('auto', "CPU (Automatic)", "Vectorized where supported"),
        ('vectorized', "CPU (Vectorized)", "SIMD (ISPC) integrator"),
        ('scalar', "CPU (Scalar)", "Scalar integrator: slower, for comparing"),
        ('xpu', "GPU + CPU (XPU)",
         "GPU (OptiX) ray intersection, vectorized CPU shading; falls back to vectorized without a GPU")])
    ann['viewport_samples'] = IntProperty(
        name="Pixel Samples", default=8, min=0, soft_max=32,
        description="Square root of the samples per pixel in the viewport: 8 gives 64. 0 uses the render's sampling")
    ann['denoise'] = BoolProperty(name="Render", default=True, description="Denoise the final image (Combined pass)")
    ann['viewport_denoise'] = BoolProperty(name="Viewport", description="Denoise the viewport while it refines")
    ann['denoiser'] = EnumProperty(name="Denoiser", default='oidn', description="What removes the noise", items=[
        ('oidn', "OpenImageDenoise", "Intel's denoiser, on the GPU or CPU"),
        ('optix', "OptiX", "NVIDIA's denoiser; needs an NVIDIA GPU")])
    ann['use_deep'] = BoolProperty(name="Deep EXR", description="Also write a deep EXR of the beauty in final renders")
    ann['deep_path'] = StringProperty(name="Deep File", subtype='FILE_PATH', default='//deep_####.exr',
                                      description="#### is the frame number")
    ann['use_rdla'] = BoolProperty(name="Export RDLA",
                                   description="Write the scene of each final render as a MoonRay scene file")
    ann['rdla_path'] = StringProperty(name="RDLA File", subtype='FILE_PATH', default='//scene_####.rdla',
                                      description="#### is the frame number")
    ann['use_checkpoint'] = BoolProperty(
        name="Checkpoints", description="Save the unfinished image of final renders now and then, to go on from later. "
                                        "The first is written after a few seconds, the last when the render ends")
    ann['checkpoint_path'] = StringProperty(
        name="Checkpoint File", subtype='FILE_PATH', default='//checkpoints/####.exr',
        description="#### is the frame number (added if missing). The previous file is kept with the ending .bak")
    ann['checkpoint_interval'] = FloatProperty(
        name="Interval", default=15.0, min=0.1, soft_max=120.0, precision=1,
        description="Minutes between checkpoints. A cancelled render loses what came after the last one")
    ann['checkpoint_time_cap'] = FloatProperty(
        name="Time Limit", default=0.0, min=0.0, soft_max=600.0, precision=1,
        description="Minutes after which the frame ends with the samples it has, at its next checkpoint. "
                    "0 is unlimited")
    ann['use_resume'] = BoolProperty(
        name="Resume", description="Go on from the frame's checkpoint, if there is one. Only the number of samples (or "
                                   "the target error) may differ: other changes to the scene get mixed with the old "
                                   "image")
    ann['use_split'] = BoolProperty(
        name="Split Across Machines", description="Render this machine's share of the samples of every frame. Each "
                                                  "share is a complete, noisier image; merge them afterwards")
    ann['split_machines'] = IntProperty(name="Machines", default=2, min=2, soft_max=64,
                                        description="How many machines share the samples")
    ann['split_machine'] = IntProperty(name="This Machine", default=1, min=1, soft_max=64,
                                       description="From 1; another one on each machine")
    ann['bake_type'] = EnumProperty(name="Bake Type", description="What to bake",
                                    items=[(k, v[0], "") for k, v in bake.TYPES.items()])
    ann['bake_margin'] = IntProperty(name="Margin", default=16, min=0, soft_max=64, subtype='PIXEL',
                                     description="Extend the result past the UV islands")
    ann['bake_ao_distance'] = FloatProperty(name="Distance", default=1.0, min=0.0, subtype='DISTANCE',
                                            description="How far away geometry still occludes; 0 is unlimited")
    return ann


MoonRaySettings = tagged(type('MoonRaySettings', (bpy.types.PropertyGroup,), {'__annotations__': _annotations()}))


# --- panels --------------------------------------------------------------------------------------------------

def _draw(layout, s, names):
    """One property per row, in aligned blocks; None starts a new block."""
    col = layout.column(align=True)
    for n in names:
        if n is None:
            col = layout.column(align=True)
            continue
        row = col.row(align=True)
        row.active = n not in ACTIVE_IF or ACTIVE_IF[n](s)
        row.prop(s, n)


def _samples_label(layout, root):
    row = layout.row()
    row.alignment = 'RIGHT'
    row.label(text=f"{root * root} samples per pixel")


def _draw_viewport(layout, context):
    s = context.scene.moonray
    layout.prop(s, 'viewport_samples')
    if s.viewport_samples:
        _samples_label(layout, s.viewport_samples)
    else:
        layout.label(text="Same as the render", icon='INFO')


def _draw_render(layout, context):
    s = context.scene.moonray
    layout.row().prop(s, 'sampling_mode', expand=True)
    if s.sampling_mode == 'uniform':
        layout.prop(s, 'pixel_samples')
        _samples_label(layout, s.pixel_samples)
    else:
        _draw(layout, s, ('target_adaptive_error', None, 'min_adaptive_samples', 'max_adaptive_samples'))


def _draw_denoising(layout, context):
    s = context.scene.moonray
    col = layout.column(heading="Denoise", align=True)
    col.prop(s, 'denoise')
    col.prop(s, 'viewport_denoise')
    sub = layout.column()
    sub.active = s.denoise or s.viewport_denoise
    sub.prop(s, 'denoiser')


def _draw_film(layout, context):
    layout.prop(context.scene.render, 'film_transparent', text="Transparent Background")
    _draw(layout, context.scene.moonray, ('pixel_filter', 'pixel_filter_width'))


def _draw_motion_blur(layout, context):
    r = context.scene.render
    layout.active = r.use_motion_blur
    layout.prop(r, 'motion_blur_position', text="Position")
    layout.prop(r, 'motion_blur_shutter')
    layout.prop(context.scene.moonray, 'slerp_xforms')


def _draw_textures(layout, context):
    _draw(layout, context.scene.moonray, ('texture_cache_size', 'texture_file_handles', None, 'texture_blur'))
    layout.operator('moonray.reload_textures')


def _draw_memory(layout, context):
    _draw(layout, context.scene.moonray, ('fast_geometry_update',))
    layout.prop(context.scene.render, 'use_persistent_data', text="Persistent Data")


def _draw_bake(layout, context):
    s = context.scene.moonray
    layout.operator('moonray.bake', icon='RENDER_STILL')
    layout.prop(s, 'bake_type')
    if s.bake_type == 'AO':
        layout.prop(s, 'bake_ao_distance')
    layout.prop(s, 'bake_margin')


def _draw_files(layout, context):
    s = context.scene.moonray
    for toggle, path in (('use_deep', 'deep_path'), ('use_rdla', 'rdla_path')):
        layout.prop(s, toggle)
        sub = layout.column()
        sub.active = getattr(s, toggle)
        sub.prop(s, path, text="File")
        if toggle == 'use_deep':
            _draw(sub, s, ('deep_format', 'deep_curvature_tolerance', 'deep_z_tolerance', 'deep_vol_compression_res'))


def _draw_checkpoints(layout, context):
    s = context.scene.moonray
    layout.active = not s.use_split
    layout.prop(s, 'use_checkpoint')
    sub = layout.column()
    sub.active = s.use_checkpoint
    sub.prop(s, 'checkpoint_path', text="File")
    sub.prop(s, 'use_resume')
    sub.prop(s, 'checkpoint_interval', text="Interval (min)")
    sub.prop(s, 'checkpoint_time_cap', text="Time Limit (min)")
    if s.use_checkpoint and s.use_deep:
        sub.label(text="No deep EXR with checkpoints", icon='INFO')


def _draw_split(layout, context):
    s = context.scene.moonray
    layout.prop(s, 'use_split')
    sub = layout.column()
    sub.active = s.use_split
    sub.prop(s, 'split_machine')
    sub.prop(s, 'split_machines')
    if s.use_split:
        layout.label(text="Not denoised. Save as multilayer EXR, one file per machine", icon='INFO')
        if s.split_machine > s.split_machines:
            layout.label(text="This machine is not one of them", icon='ERROR')
    layout.operator('moonray.merge_shares')


class MOONRAY_OT_merge_shares(bpy.types.Operator):
    bl_idname = 'moonray.merge_shares'
    bl_label = "Merge Shares"
    bl_description = "Merge the EXRs that several machines rendered of the same frames, into <name>_merged.exr"

    files: CollectionProperty(type=bpy.types.OperatorFileListElement, options={'HIDDEN', 'SKIP_SAVE'})
    directory: StringProperty(subtype='DIR_PATH', options={'HIDDEN', 'SKIP_SAVE'})
    filter_glob: StringProperty(default='*.exr', options={'HIDDEN'})

    def invoke(self, context, event):
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        folder = Path(bpy.path.abspath(self.directory))
        try:
            for paths in partial.group_frames([str(folder / f.name) for f in self.files if f.name]):
                out = Path(paths[0]).with_suffix('')
                warning = partial.merge(paths, f'{out}_merged.exr')
                if warning:
                    self.report({'WARNING'}, warning)
                self.report({'INFO'}, f"Wrote {out}_merged.exr")
        except (ValueError, OSError) as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}
        return {'FINISHED'}


# (id, title, starts open, contents: settings for _draw() or a draw function), subpanels as "parent.child". Panels
# without contents hold subpanels.
PANELS = [
    ('sampling', "Sampling", True, ()),
    ('sampling.viewport', "Viewport", True, _draw_viewport),
    ('sampling.render', "Render", True, _draw_render),
    ('sampling.denoising', "Denoising", True, _draw_denoising),
    ('sampling.lights', "Samples per Hit", False,
     ('light_samples', 'bsdf_samples', 'bssrdf_samples', None, 'light_sampling_mode', 'light_sampling_quality')),
    ('sampling.advanced', "Advanced", False,
     ('presence_quality', None, 'lock_frame_noise', 'disable_optimized_hair_sampling')),
    ('light_paths', "Light Paths", False, ()),
    ('light_paths.bounces', "Max Bounces", True,
     ('max_depth', None, 'max_diffuse_depth', 'max_glossy_depth', 'max_mirror_depth', 'max_hair_depth',
      'max_volume_depth', 'max_subsurface_per_path', None, 'max_presence_depth')),
    ('light_paths.fireflies', "Fireflies", True,
     ('sample_clamping_value', 'sample_clamping_depth', None, 'roughness_clamping_factor')),
    ('light_paths.thresholds', "Termination Thresholds", False,
     ('russian_roulette_threshold', 'transparency_threshold', 'presence_threshold')),
    ('volumes', "Volumes", False,
     ('volume_quality', 'volume_shadow_quality', None, 'volume_illumination_samples', 'volume_indirect_samples')),
    ('volumes.advanced', "Advanced", False, ('volume_overlap_mode', 'volume_opacity_threshold')),
    ('volumes.multiple', "Multiple Scattering Falloff", False,
     ('volume_attenuation_factor', 'volume_contribution_factor', 'volume_phase_attenuation_factor')),
    ('features', "Features", False,
     ('enable_dof', 'enable_displacement', 'enable_subsurface_scattering', None, 'enable_shadowing',
      'enable_presence_shadows', 'shadow_terminator_fix', None, 'enable_max_geometry_resolution',
      'max_geometry_resolution', None, 'propagate_visibility_bounce_type')),
    ('motion_blur', "Motion Blur", False, _draw_motion_blur),
    ('film', "Film", False, _draw_film),
    ('performance', "Performance", False, ()),
    ('performance.textures', "Textures", True, _draw_textures),
    ('performance.memory', "Memory", True, _draw_memory),
    ('partial', "Partial Renders", False, ()),
    ('partial.checkpoints', "Checkpoints", True, _draw_checkpoints),
    ('partial.split', "Split Across Machines", True, _draw_split),
    ('bake', "Bake", False, _draw_bake),
    ('files', "Extra Files", False, _draw_files),
]


def _panel(order, ident, title, opened, contents):
    def draw(self, context):
        layout = self.setup()
        if callable(contents):
            contents(layout, context)
        elif contents:
            _draw(layout, context.scene.moonray, contents)

    parent = ident.rpartition('.')[0]
    ns = {'bl_label': title, 'bl_order': order, 'draw': draw, 'bl_options': set() if opened else {'DEFAULT_CLOSED'}}
    if parent:
        ns['bl_parent_id'] = f'MOONRAY_RENDER_PT_{parent}'
    if ident == 'motion_blur':
        ns['draw_header'] = lambda self, context: self.layout.prop(context.scene.render, 'use_motion_blur', text="")
    return type(f"MOONRAY_RENDER_PT_{ident.replace('.', '_')}", (Panel,), ns)


CLASSES = (MoonRaySettings, MOONRAY_OT_merge_shares, *(_panel(i, *p) for i, p in enumerate(PANELS)))


def _draw_device(self, context):
    """Under the render engine menu, like Cycles' Device."""
    if context.engine == ENGINE_ID:
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        layout.prop(context.scene.moonray, 'execution_mode')


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)
    bpy.types.Scene.moonray = bpy.props.PointerProperty(type=MoonRaySettings)
    bpy.types.RENDER_PT_context.append(_draw_device)


def unregister():
    bpy.types.RENDER_PT_context.remove(_draw_device)
    del bpy.types.Scene.moonray
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
