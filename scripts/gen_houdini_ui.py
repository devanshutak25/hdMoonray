"""Generate MoonRay's parameters in Houdini, into dcc/houdini:
  soho/parameters/HdMoonrayRendererPlugin_*.ds: the MoonRay tab of Solaris' own LOPs (Global: Render Settings, Aov: Render
  Var, Light, Camera, Geometry: Render Geometry Settings) and of the viewport's display options.
  otls/*.hda: MoonRay Render Settings and MoonRay Light Filter, as folders of text that Houdini loads like any HDA. Their
  code is in python3.13libs/moonray_lops.py. An HDA saved by Houdini would carry the licence of whoever saved it.

Types, defaults, menus and most help come from MoonRay's class metadata (install/core/coredata). Names, groups, limits and
the LOP's defaults follow the Blender extension (dcc/blender/moonray_hydra/settings.py, objects.py). Rerun after a change
here or in MoonRay's classes, then scripts/stage_houdini.py:

  hython scripts/gen_houdini_ui.py        (any licence: hou only encodes parameter names)
"""
import json
import re
import shutil
import sys
from pathlib import Path

import hou

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'dcc/houdini'
COREDATA = ROOT / 'install/core/coredata'
RENDERER = 'HdMoonrayRendererPlugin'
sys.path.insert(0, str(OUT / 'python3.13libs'))
import moonray_lops

USD_TYPES = {'Bool': 'bool', 'Int': 'int', 'Float': 'float', 'String': 'string', 'Rgb': 'color3f', 'Vec2f': 'float2',
             'Vec3f': 'vector3f'}


# --- parameters ----------------------------------------------------------------------------------------------

class Parm:
    """A parameter. attr: the USD attribute it writes ('' for one that only the LOP's code reads). off, hide: when it is
    disabled or hidden, as clauses (any of them) of terms (all of them): [[('mode', '==', 'uniform')]]. lop: its default in
    MoonRay Render Settings, where that isn't MoonRay's. In the tabs a name in a term means "and that one is set"."""

    def __init__(self, name, label, attr, usd, default, help, menu=None, range=None, off=(), hide=(), lop=None, look=None,
                 tags=None):
        self.name, self.label, self.attr, self.usd, self.default, self.help = name, label, attr, usd, default, help
        self.menu, self.range, self.off, self.hide, self.lop = menu, range, list(off), list(hide), lop
        self.look, self.tags = look, tags or {}


class Folder:
    def __init__(self, name, label, *items, open=False, hide=(), style='groupcollapsible', tags=None):
        self.name, self.label, self.items, self.open, self.hide = name, label, items, open, list(hide)
        self.style, self.tags = style, tags or {}


_classes = {}


def attribute(cls, name):
    if cls not in _classes:
        found = json.loads((COREDATA / f'{cls}.json').read_text(encoding='utf8'))
        _classes[cls] = found['scene_classes'][cls]['attributes']
    return _classes[cls][name]


def nice(token):
    return token.replace('_', ' ').title()


def of_class(cls, name, label, prefix, help=None, menu=None, parm=None, **kw):
    """The parameter of a MoonRay attribute. menu: {token: label}, only for the tokens to rename or keep."""
    a = attribute(cls, name)
    usd, default = USD_TYPES[a['attrType']], a['default']
    if 'enum' in a:
        usd = 'token'
        default = next(k for k, v in a['enum'].items() if v == default)
        labels = menu or {}
        menu = [(k, labels.get(k, nice(k))) for k in sorted(a['enum'], key=a['enum'].get)]
    elif usd == 'float':
        default = float(f'{default:.6g}')
    text = help or re.sub(r'\s+', ' ', a['metadata'].get('comment', '')).strip()
    return Parm(parm or name, label, prefix + name, kw.pop('usd', usd), default, text, menu=menu, **kw)


def sv(name, label, **kw):
    return of_class('SceneVariables', name, label, 'moonray:sceneVariable:', **kw)


UNIFORM = [[('sampling_mode', '==', 'uniform')]]
SAMPLES = (0, 8)
BOUNCES = (0, 32)
FACTOR = (0, 1, True)
MODES = [('auto', 'CPU (Automatic)'), ('vectorized', 'CPU (Vectorized)'), ('xpu', 'GPU + CPU (XPU)'),
         ('scalar', 'CPU (Scalar)')]
DENOISERS = [('oidn', 'OpenImageDenoise'), ('optix', 'OptiX')]
MODE_HELP = ('What renders. Automatic uses vectorized CPU code where MoonRay supports it. XPU finds ray hits on an NVIDIA GPU '
             'and shades on the CPU; without such a GPU it falls back to the CPU. Scalar is slower, for comparing.')
DENOISER_HELP = ('Removes the noise that is left in the beauty image. OpenImageDenoise runs on the GPU or CPU; OptiX needs an '
                 'NVIDIA GPU. AOVs are not denoised.')


def flag(name, label, default, help, **kw):
    return Parm(name, label, kw.pop('attr', name), 'bool', default, help, **kw)


def device():
    return Parm('execution_mode', 'Device', 'executionMode', 'token', 'auto', MODE_HELP, menu=MODES)


def sampling_mode():
    return sv('sampling_mode', 'Sampling', help='Uniform gives every pixel the same number of samples. Adaptive stops where '
              'the noise is below the Target Error and spends the time on noisy pixels.')


def settings(lop):
    """The render settings: those of the LOP, or of the MoonRay tab of Render Settings."""
    def only(where, *items):
        return items if where == lop else ()

    hidden = 'hide' if lop else 'off'  # the tab can't know a mode that comes from the input
    adaptive, uniform = {hidden: UNIFORM}, {hidden: [[('sampling_mode', '==', 'adaptive')]]}
    checkpoints = {'off': [[('use_checkpoint', '==', 0)]]} if lop else {}
    return [
        *only(False, device()),
        Folder('sampling', 'Sampling', sampling_mode(),
               sv('pixel_samples', 'Pixel Samples', range=(1, 32), **uniform,
                  help='Square root of the samples per pixel: 8 gives 64. Doubling it takes four times as long and halves '
                       'the noise.'),
               sv('target_adaptive_error', 'Target Error', range=(0, 50), **adaptive,
                  help='Noise at which a pixel is finished. Lower is cleaner and slower; 10 suits most frames.'),
               sv('min_adaptive_samples', 'Min Samples', range=(1, 256), **adaptive,
                  help='Samples every pixel gets before MoonRay judges its noise. Raise it if small details are missed.'),
               sv('max_adaptive_samples', 'Max Samples', range=(1, 16384), **adaptive,
                  help='Samples at which a pixel stops even if it is still noisy.'), open=True),
        Folder('denoising', 'Denoising',
               *only(True,
                     flag('use_denoiser', 'Denoise', True, 'Remove the noise that is left in the beauty image. AOVs are not '
                          'denoised.', attr=''),
                     Parm('denoiser', 'Denoiser', 'moonray:denoise', 'string', 'oidn', DENOISER_HELP, menu=DENOISERS,
                          off=[[('use_denoiser', '==', 0)]])),
               *only(False, Parm('denoiser', 'Denoiser', 'moonray:denoise', 'string', '', DENOISER_HELP,
                                 menu=[('', 'Off'), *DENOISERS])), open=True),
        Folder('samples_per_hit', 'Samples per Hit',
               sv('light_samples', 'Light', range=SAMPLES,
                  help='Square root of the rays to each light from every surface hit. Raise it for noisy soft shadows.'),
               sv('bsdf_samples', 'Material', range=SAMPLES,
                  help='Square root of the rays each material lobe sends from the first hit. Raise it for noisy reflections '
                       'and indirect light.'),
               sv('bssrdf_samples', 'Subsurface', range=SAMPLES,
                  help='Square root of the rays for subsurface scattering. Raise it for noisy skin or wax.'),
               sv('light_sampling_mode', 'Light Selection', help='Uniform sends rays to every light. Adaptive picks the lights '
                  'that matter most for each point: faster with many lights.'),
               sv('light_sampling_quality', 'Selection Quality', range=FACTOR,
                  off=[[('light_sampling_mode', '==', 'uniform')]],
                  help='With adaptive Light Selection: 0 is fastest, 1 has the least noise.')),
        Folder('light_paths', 'Light Paths',
               sv('max_depth', 'Total Bounces', range=BOUNCES, lop=8,
                  help='Bounces after which a light path ends, whatever they were. Low values darken interiors and glass '
                       'behind glass.'),
               sv('max_diffuse_depth', 'Diffuse Bounces', range=BOUNCES, lop=3, help='Bounces between diffuse surfaces.'),
               sv('max_glossy_depth', 'Glossy Bounces', range=BOUNCES, lop=3, help='Bounces between rough reflective or '
                  'refractive surfaces.'),
               sv('max_mirror_depth', 'Mirror Bounces', range=BOUNCES, lop=6, help='Bounces between mirrors and clear glass.'),
               sv('max_hair_depth', 'Hair Bounces', range=BOUNCES, help='Bounces between hairs. Blond hair needs more.'),
               sv('max_volume_depth', 'Volume Bounces', range=BOUNCES, help='Scattering events inside volumes. 1 is light '
                  'that comes straight from the lights; clouds need more.'),
               sv('max_subsurface_per_path', 'Subsurface Bounces', range=BOUNCES, help='How often a path may scatter below a '
                  'surface. Later hits are plain diffuse.'),
               sv('max_presence_depth', 'Transparent Layers', range=BOUNCES, help='How many cut-out surfaces (Presence or '
                  'opacity below 1) a ray passes through. The next one is opaque.')),
        Folder('fireflies', 'Fireflies',
               sv('sample_clamping_value', 'Max Sample Value', range=(0, 100), help='Limits the brightness of single '
                  'samples, which removes fireflies and some light. 0 is no limit.'),
               sv('sample_clamping_depth', 'From Bounce', range=(0, 16), off=[[('sample_clamping_value', '==', 0)]],
                  help='The limit counts after this many non-mirror bounces: 0 also limits what the camera sees directly.'),
               sv('roughness_clamping_factor', 'Roughen Indirect', range=FACTOR, help='Makes surfaces rougher after the first '
                  'bounce: fewer fireflies from caustics, blurrier reflections in reflections.')),
        Folder('volumes', 'Volumes',
               sv('volume_quality', 'Quality', range=(0, 2), help='Steps through volumes. Higher is finer and slower.'),
               sv('volume_shadow_quality', 'Shadow Quality', range=(0, 2),
                  help='Steps through volumes for the shadows they cast.'),
               sv('volume_illumination_samples', 'Light Samples', range=(0, 16),
                  help='Samples of the lights along a ray in a volume. 0 turns direct light in volumes off.'),
               sv('volume_indirect_samples', 'Indirect Samples', range=(0, 16), help='Samples of indirect light along a ray '
                  'in a volume. 0 turns it off.'),
               Folder('volumes_advanced', 'Advanced',
                      sv('volume_overlap_mode', 'Overlap', menu={'sum': 'Sum', 'max': 'Max', 'rnd': 'Random'},
                         help='What counts where volumes overlap: all of them, the densest, or one at random.'),
                      sv('volume_opacity_threshold', 'Opacity Threshold', range=FACTOR,
                         help='Opacity at which a ray stops inside a volume.')),
               Folder('volumes_falloff', 'Multiple Scattering Falloff',
                      *(sv(n, label, range=FACTOR, help=text, off=[[('max_volume_depth', '<', 2)]]) for n, label, text in (
                          ('volume_attenuation_factor', 'Attenuation',
                           'How much the density counts less with every Volume Bounce after the first. 1 is exact, lower is '
                           'less noisy.'),
                          ('volume_contribution_factor', 'Scattering',
                           'How much light every Volume Bounce after the first adds.'),
                          ('volume_phase_attenuation_factor', 'Anisotropy',
                           'How much of the volume\'s anisotropy every Volume Bounce after the first keeps.'))))),
        Folder('camera_effects', 'Motion Blur and Depth of Field',
               *only(True, flag('motion_blur', 'Motion Blur', True, "Blur what moves while the camera's shutter is open "
                                "(Sampling tab of the Camera LOP).", attr='')),
               sv('slerp_xforms', 'Curved Rotation', off=[[('motion_blur', '==', 0)]] if lop else (),
                  help='Blur rotating objects along an arc instead of a straight line.'),
               *only(True, flag('depth_of_field', 'Depth of Field', True, "Blur what is out of focus, if the camera has an "
                                "F-Stop above 0.", attr='')),
               sv('scene_scale', 'Scene Scale', range=(0.001, 1), off=[[('depth_of_field', '==', 0)]] if lop else (),
                  help='Only for the strength of depth of field. 0.01 is right for cameras made in Houdini '
                       'or by USD, whose lenses are in tenths of a unit, and looks like Karma. Ten times more blurs ten '
                       'times less.')),
        Folder('features', 'Features',
               sv('enable_displacement', 'Displacement', help='Turn off to render without displacement.'),
               sv('enable_subsurface_scattering', 'Subsurface Scattering', help='Turn off to shade it as plain diffuse.'),
               sv('enable_shadowing', 'Shadows', help='Turn off to let all lights shine through objects.'),
               sv('enable_presence_shadows', 'Transparent Shadows', lop=True, off=[[('enable_shadowing', '==', 0)]],
                  help='Cut-out surfaces (Presence or opacity below 1) cast lighter shadows. Faster when off, but leaves and '
                       'decals then cast solid ones.'),
               sv('shadow_terminator_fix', 'Shadow Terminator', off=[[('enable_shadowing', '==', 0)]],
                  menu={'Off': 'Off', 'On': 'On', 'On (Sine Compensation Alternative)': 'On (Sine)',
                        'On (GGX Compensation Alternative)': 'On (GGX)',
                        'On (Cosine Compensation Alternative': 'On (Cosine)'},
                  help='Softens the dark facets at the edge of shadows on coarse smooth meshes.'),
               sv('enable_max_geometry_resolution', 'Limit Subdivision', help='Keep subdivision surfaces below Max '
                  'Resolution, for quick or low-memory renders.'),
               sv('max_geometry_resolution', 'Max Resolution', range=(1, 256), lop=64,
                  off=[[('enable_max_geometry_resolution', '==', 0)]], help='Most segments per edge of a face.'),
               sv('propagate_visibility_bounce_type', 'Inherit Ray Visibility', help='Rays keep the type of every bounce so '
                  'far, not only the last: an object is visible if its Ray Visibility allows any of them.')),
        Folder('film', 'Film',
               sv('lights_visible_in_camera', 'Lights Visible in Camera', help='Show the shapes of lights, and dome lights as '
                  'the background, to the camera. A light\'s own Visible in Camera comes first.'),
               sv('pixel_filter', 'Pixel Filter', help='How samples blend into pixels. Box is the sharpest, B-splines are '
                  'smoother.'),
               sv('pixel_filter_width', 'Filter Width', range=(1, 6), help='Size of the filter in pixels. Wider is softer.')),
        Folder('performance', 'Performance',
               sv('texture_cache_size', 'Texture Cache', range=(64, 64000), help='Memory for textures, in MB. Raise it if a '
                  'scene with many large textures renders slowly.'),
               sv('texture_file_handles', 'Open Textures', range=(100, 100000), help='Texture files kept open at once.'),
               sv('texture_blur', 'Texture Blur', range=(0, 1), help='Extra blur of all textures.'),
               sv('fast_geometry_update', 'Keep Subdivision Data', help='Faster updates of subdivision surfaces while you '
                  'edit, for more memory.')),
        Folder('checkpoints', 'Checkpoints',
               *only(True, flag('use_checkpoint', 'Write Checkpoints', False, 'Save the unfinished image of a render now and '
                                'then, to go on from later. No deep image is written with checkpoints. Only for final '
                                'renders: turn it off while you work in the viewport.', attr='')),
               Parm('checkpoint_file', 'Checkpoint File', 'moonray:checkpointFile', 'string',
                    '$HIP/render/$HIPNAME.$OS.checkpoint.$F4.exr' if lop else '',
                    'EXR for the unfinished image, one per frame.', look='file', **checkpoints),
               flag('checkpoint_resume', 'Resume', False, "Go on from the frame's checkpoint if there is one. Only the "
                    'number of samples may differ: other changes to the scene get mixed with the old image.',
                    attr='moonray:resumeRender', **checkpoints),
               sv('checkpoint_interval', 'Interval', range=(0.1, 120), help='Minutes between checkpoints.',
                  **checkpoints),
               sv('checkpoint_time_cap', 'Time Limit', range=(0, 600), **checkpoints, help='The frame ends at the '
                  'first checkpoint after this many minutes, with the samples it has. 0 is unlimited.')),
        Folder('advanced', 'Advanced',
               sv('presence_quality', 'Presence Quality', range=FACTOR, help='How exactly rays through many transparent '
                  'surfaces are followed. Lower is faster and noisier.'),
               sv('russian_roulette_threshold', 'Russian Roulette', range=FACTOR, help='Paths that carry less light than this '
                  'may end early, at random: faster, but noisier when raised. 0 never ends them.'),
               sv('transparency_threshold', 'Opacity Cutoff', range=FACTOR, help='Opacity at which shadow rays stop.'),
               sv('presence_threshold', 'Presence Cutoff', range=FACTOR, help='Presence at which a surface counts as solid.'),
               sv('lock_frame_noise', 'Same Noise Every Frame', help='The noise pattern stays still in an animation instead '
                  'of flickering.'),
               sv('disable_optimized_hair_sampling', 'Separate Hair Lobes', help='Sample each lobe of hair on its own: slower, '
                  'for lobe AOVs.'),
               *only(False, sv('cryptomatte_multi_presence', 'Cryptomatte Through Transparency',
                               help='Cryptomatte also counts what is seen through cut-out surfaces.')),
               flag('force_polygon', 'Render Subdivision as Polygons', False, 'Skip all subdivision. Displaced and '
                    'subdivided objects look faceted.', attr='forcePolygon'),
               flag('double_sided', 'Force Double-Sided', False, 'Show the back faces of all geometry, also of prims that are '
                    'single-sided. A Side Type set on a prim comes first.', attr='doubleSided'),
               flag('decode_normals', 'Decode Normal Maps', False, 'Scale normal maps from 0..1 to -1..1. Only for textures '
                    'that look wrong without it: it breaks correct ones.', attr='decodeNormals'),
               flag('disable_lighting', 'Disable Lights', False, "Turn off all of the scene's lights and light it evenly.",
                    attr='disableLighting')),
        Folder('diagnostics', 'Diagnostics',
               *only(True, flag('use_scene_file', 'Export Scene File', False, "Write the scene as MoonRay's own file, to "
                                'render with moonray.exe or to report a problem. The viewport may write it too.', attr='')),
               Parm('scene_file', 'Scene File', 'rdlOutput', 'string', '$HIP/render/$HIPNAME.$OS.$F4.rdla' if lop else '',
                    'Ending .rdla for text, .rdlb for binary.', look='file',
                    off=[[('use_scene_file', '==', 0)]] if lop else ()),
               flag('info', 'Info Messages', False, "Print MoonRay's log, with render times and memory.", attr='info'),
               flag('debug', 'Debug Messages', False, 'Print much more, for reporting a problem. Slow.', attr='debug')),
    ]


# --- writing dialog scripts ----------------------------------------------------------------------------------

def quote(text):
    # Backticks would run as an expression
    text = str(text).replace('\\', '\\\\').replace('"', '\\"').replace('`', "'").replace('\n', '\\n')
    return f'"{text}"'


def number(value):
    return str(int(value)) if isinstance(value, bool) else str(value)


KINDS = {'bool': ('toggle', 1), 'int': ('integer', 1), 'float': ('float', 1), 'float2': ('vector2', 2), 'color3f': ('color', 3),
         'vector3f': ('vector', 3), 'token': ('string', 1), 'string': ('string', 1), 'asset': ('file', 1), '': ('string', 1)}
CONTROL = '''    parm {{
        name    "{name}"
        label   {label}
        type    string
        default {{ {default} }}
        menujoin {{
            [ "import loputils" ]
            [ "return loputils.createEditPropertiesControlMenu(kwargs, '{usd}')" ]
            language python
        }}
        parmtag {{ "sidefx::look" "icon" }}{extra}
    }}
'''


class Writer:
    """names: how the parameters are called. 'lop': by their plain names. 'tab': by their attribute as Houdini's LOPs want
    it, each with a menu of what to do, which starts at Do Nothing. 'viewport': by their attribute."""

    def __init__(self, names):
        self.names, self.out, self.seen = names, [], set()

    def name(self, parm):
        return parm.name if self.names == 'lop' or not parm.attr else hou.text.encodeParm(parm.attr)

    def control(self, parm):
        return hou.text.encodeParm(parm.attr + '_control')

    def condition(self, clauses):
        out = []
        for clause in clauses:
            terms = []
            for name, op, value in clause:
                parm = self.parms.get(name)
                if parm and self.names == 'tab':
                    terms.append(f'{self.control(parm)} != none')
                value = quote(value) if ' ' in str(value) or value == '' else value
                terms.append(f'{self.name(parm) if parm else name} {op} {value}')
            out.append('{ ' + ' '.join(terms) + ' }')
        return ' '.join(out)

    def write(self, items):
        self.parms = {p.name: p for p in parms_of(items)}
        for item in items:
            self.item(item)
        return ''.join(self.out)

    def item(self, item):
        if isinstance(item, str):
            self.out.append(item)
        elif isinstance(item, Folder):
            self.folder(item)
        else:
            self.parm(item)

    def folder(self, f):
        self.out.append(f'    {f.style} {{\n        name    "moonray_{f.name}"\n        label   {quote(f.label)}\n')
        if f.open:
            self.out.append('        grouptag { "group_default" "1" }\n')
        if self.names == 'viewport':
            self.out.append('        parmtag { "uiscope" "viewport" }\n')
        if f.hide:
            self.out.append(f'        hidewhen {quote(self.condition(f.hide))}\n')
        for item in f.items:
            self.item(item)
        self.out.append('    }\n')

    def parm(self, p):
        name, hide = self.name(p), self.condition(p.hide)
        assert name not in self.seen, f'{name} twice'
        self.seen.add(name)
        off, tags = self.condition(p.off), dict(p.tags)
        default = p.lop if self.names == 'lop' and p.lop is not None else p.default
        if self.names == 'tab':
            control = self.control(p)
            extra = f'\n        hidewhen {quote(hide)}' if hide else ''
            self.out.append(CONTROL.format(name=control, label=quote(p.label), usd=p.usd, default='"none"', extra=extra))
            off = f'{{ {control} == block }} {{ {control} == none }} {off}'.strip()
        kind, size = KINDS[p.usd]
        if p.look and not (p.menu and p.look == 'file'):
            kind = p.look
        values = default if isinstance(default, (list, tuple)) else [default]
        lines = [f'name    "{name}"', f'label   {quote(p.label)}', f'type    {kind}', *([f'size    {size}'] if size > 1 else []),
                 'default { ' + ' '.join(quote(number(v)) for v in values) + ' }', f'help    {quote(p.help)}']
        if p.range:
            low, high, *hard = p.range  # a third value: the upper end is hard too
            lines.append(f'range   {{ {low}! {high}{"!" if hard else ""} }}')
        if p.menu:
            lines += ['menu {', *(f'    {quote(k)} {quote(v)}' for k, v in p.menu), '}']
        if off:
            lines.append(f'disablewhen {quote(off)}')
        if hide:
            lines.append(f'hidewhen {quote(hide)}')
        if self.names == 'lop':
            if p.attr:
                tags['moonray::attribute'] = p.attr
        elif self.names == 'viewport':
            tags.setdefault('uiscope', 'viewport')
        if p.usd and (p.attr or self.names != 'lop'):
            tags['usdvaluetype'] = p.usd
        if kind == 'file' and p.usd != 'asset':
            tags.setdefault('filechooser_mode', 'write')
        lines += [f'parmtag {{ "{k}" {quote(v)} }}' for k, v in tags.items()]
        self.out.append('    parm {\n' + ''.join(f'        {line}\n' for line in lines) + '    }\n')


def parms_of(items):
    for item in items:
        if isinstance(item, Folder):
            yield from parms_of(item.items)
        elif isinstance(item, Parm):
            yield item


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf8', newline='\n')


def write_tab(group, items, names='tab'):
    body = Writer(names).write(items)
    tags = '' if names == 'tab' else ('    parmtag { spare_opfilter  "!!SHOP/PROPERTIES!!" }\n'
                                      '    parmtag { spare_classtags "render" }\n\n')
    write(OUT / f'soho/parameters/{RENDERER}_{group}.ds',
          f'// Generated by scripts/gen_houdini_ui.py: change that\n'
          f'#include "$HFS/houdini/soho/parameters/CommonMacros.ds"\n{{\n    name    {"parameters" if names == "tab" else "moonray"}\n'
          f'    label   "MoonRay"\n{tags}{body}}}\n')


# --- tabs of Solaris' LOPs -----------------------------------------------------------------------------------

VISIBILITY = (('visible_diffuse_reflection', 'Diffuse Reflections'), ('visible_diffuse_transmission', 'Diffuse Transmission'),
              ('visible_glossy_reflection', 'Glossy Reflections'), ('visible_glossy_transmission', 'Glossy Refraction'),
              ('visible_mirror_reflection', 'Mirror Reflections'), ('visible_mirror_transmission', 'Clear Refraction'))
CAMERA_VISIBLE = {'force off': 'Off', 'force on': 'On', 'use default': 'As in the Render Settings'}
# Houdini's light LOPs have a primtype. While they edit lights instead of making them it says nothing. Only the Geometry
# Light LOP has none, but an apischema: a condition on a parameter that isn't there doesn't hold.
LIGHT_TYPES = ('Rect', 'Disk', 'Sphere', 'Cylinder', 'Distant', 'Dome', 'Dome_1')
# What the light LOPs author as moonray:class, from their Type menu. The dedicated ones give None, which hdMoonray ignores.
LIGHT_CLASS = r'''
        parm = hou.parm("lighttype")
        if parm:
            value = parm.eval()
            label = parm.menuLabels()[value]
            if label == "Geometry":
                label = "Mesh"
            elif label == "Point":
                label = "Sphere"
            elif label == "Rectangle":
                label = "Rect"
            return label + "Light"
        else:
            parm = hou.parm("primtype")
            value = parm.eval() if parm else ""
            if value == "UsdLuxDomeLight":
                return "EnvLight"
        '''


def for_lights(*types):
    """A hide condition for all other types of lights, also for meshes."""
    def usd(t):
        return f'UsdLux{t}Light' if t != 'Dome_1' else 'UsdLuxDomeLight_1'
    assert set(types) <= set(LIGHT_TYPES)
    mesh = [[('apischema', '==', schema)] for schema in ('LightAPI', 'MeshLightAPI')]
    return [[('createprims', '==', 'on'), *(('primtype', '!=', usd(t)) for t in types)], *mesh]


def light():
    def of(name, label, cls='SphereLight', **kw):
        return of_class(cls, name, label, 'moonray:', **kw)
    attr, control = hou.text.encodeParm('moonray:class'), hou.text.encodeParm('moonray:class_control')
    hidden_class = CONTROL.format(name=control, label='"moonray:class"', usd='token', default='"set"',
                                  extra='\n        invisible') + f'''    parm {{
        name    "{attr}"
        label   "class"
        type    string
        invisible
        default {{ [ {quote(LIGHT_CLASS)} python ] }}
        disablewhen "{{ {control} == block }} {{ {control} == none }}"
        parmtag {{ "usdvaluetype" "token" }}
    }}
'''
    solid = for_lights('Rect', 'Disk', 'Sphere', 'Cylinder')
    not_far = solid[:1]  # meshes too
    falloff = [[('clear_radius_falloff_distance', '==', 0)]]
    return [
        hidden_class,
        of('label', 'Light Group', help='Name for the light\'s own AOV: lights and emissive materials with one name share an '
           "image (Light Groups in MoonRay Render Settings, or the light path expression C.*<L.'name'>). Karma's LPE Tag is "
           'used if this is not set.'),
        of('visible_in_camera', 'Visible in Camera', menu=CAMERA_VISIBLE,
           help='Show the light\'s shape, or a dome light as the background, to the camera. By default Lights Visible in '
                'Camera of the render settings decides, which is off.'),
        Folder('light_shape', 'Shape',
               of('spread', 'Spread', cls='RectLight', range=FACTOR, hide=for_lights('Rect', 'Disk'),
                  help='1 shines in all directions in front of the light, lower values focus it like a grid or egg crate.'),
               of('sidedness', 'Side', menu={'regular': 'Front', 'reverse': 'Back'}, hide=solid,
                  help='The side that gives light. Back is the inside of a sphere or cylinder.'),
               hide=solid),
        Folder('light_cone', 'Spot Cone',
               of('angle_falloff_type', 'Edge Falloff', cls='SpotLight', help='How the light fades between the inner and the '
                  'outer cone. For lights with a Cone Angle below 90 degrees (Shaping).'),
               of('aspect_ratio', 'Lens Aspect Ratio', cls='SpotLight', range=(0.1, 4), help='Height of the lens divided by '
                  'its width.'),
               of('focal_plane_distance', 'Focus Distance', cls='SpotLight', range=(0, 100), help='Distance at which a texture '
                  'on the light is sharp. The default is infinity.'),
               hide=for_lights('Disk', 'Sphere')),
        Folder('light_shadows', 'Shadows',
               of('presence_shadows', 'Presence Shadows', menu=CAMERA_VISIBLE, help='Cut-out surfaces (Presence or opacity '
                  'below 1) cast lighter shadows from this light.'),
               of('min_shadow_distance', 'Min Distance', range=(0, 100), help='Objects closer than this to the shaded '
                  'point cast no shadow.'),
               of('max_shadow_distance', 'Max Distance', range=(0, 1000), help='Objects further than this from the '
                  'shaded point cast no shadow. 0 is unlimited.'),
               of('clear_radius', 'Clear Radius', range=(0, 10), hide=not_far, help='Objects closer than this to the light, '
                  'like its own fixture, cast no shadow.'),
               of('clear_radius_falloff_distance', 'Clear Falloff', range=(0, 10), hide=not_far, help='Shadows fade in over '
                  'this distance from the Clear Radius on. Set Presence Shadows to Off with it: they have no falloff.'),
               of('clear_radius_interpolation_type', 'Falloff Shape', hide=not_far, off=falloff, help='Curve of the falloff.',
                  menu={'linear': 'Linear', 'exponential_up': 'Slow Start', 'exponential_down': 'Fast Start',
                        'smoothstep': 'Smooth'})),
        Folder('light_visibility', 'Ray Visibility',
               *(of(n, label, help=f'The light contributes to {label.lower()}.') for n, label in VISIBILITY)),
        Folder('light_texture', 'Texture',
               of('texture', 'Texture', usd='asset', look='image', help='Image on the light. Rectangle and dome lights have a '
                  'texture of their own (Base Properties), which this one replaces.'),
               of('texture_filter', 'Filter', help='Bilinear is smoother up close, nearest neighbor is faster.'),
               of('texture_rotation', 'Rotation', range=(-180, 180), help='In degrees, clockwise.'),
               of('texture_translation', 'Offset', help='In parts of the texture: 0.5 is half of it.'),
               of('texture_coverage', 'Scale', help='Size of the texture on the light. Outside is the Border Color.'),
               of('texture_reps_u', 'Repeat U', range=(1, 10), help='How often the texture repeats across.'),
               of('texture_reps_v', 'Repeat V', range=(1, 10), help='How often the texture repeats up.'),
               of('texture_mirror_u', 'Mirror U', help='Every other repeat across is mirrored.'),
               of('texture_mirror_v', 'Mirror V', help='Every other repeat up is mirrored.'),
               of('texture_border_color', 'Border Color', help='Color outside the texture.'),
               of('sample_upper_hemisphere_only', 'Upper Half Only', cls='EnvLight', hide=for_lights('Dome', 'Dome_1'),
                  help='Only the half of the dome above the horizon gives light.')),
        Folder('light_color', 'Texture Color Correction',
               of('saturation', 'Saturation', help='Per channel. 1 changes nothing.'),
               of('contrast', 'Contrast', help='Per channel. 1 changes nothing.'),
               of('gamma', 'Gamma', help='Per channel. 1 changes nothing.'),
               of('gain', 'Gain', help='Multiplies the texture.'),
               of('offset', 'Offset', help='Added to the texture after the gain.'),
               of('temperature', 'Temp, Mag, Int', help="Temperature, magenta and intensity: warmer or cooler, magenta or green, brighter or "
                  "darker, like Nuke's TMI sliders. 0 changes nothing.")),
        Folder('light_advanced', 'Advanced',
               of('mb', 'Motion Blur', help='Blur the light\'s own motion. MoonRay does so for lights that move unless this '
                  'is set.'),
               of('ray_termination', 'Stop Rays', help='Paths that hit the light\'s shape end there with its color. For '
                  'filling dark areas where paths run out of bounces.'),
               of('black_level', 'Lens Black Level', cls='SpotLight', range=(0, 1), hide=for_lights('Disk', 'Sphere'),
                  help='Least brightness of a spot light\'s lens as the camera sees it.'),
               of('apply_scene_scale', 'Legacy Intensity', hide=not_far, help='MoonRay\'s old units for normalized lights. '
                  'Leave it unset: it makes them thousands of times brighter than other renderers.')),
    ]


PROJECTIONS = [('PerspectiveCamera', 'Perspective'), ('OrthographicCamera', 'Orthographic'), ('SphericalCamera', 'Panorama'),
               ('FisheyeCamera', 'Fisheye'), ('DomeMaster3DCamera', 'Stereo Panorama')]


def camera():
    def of(name, label, cls='PerspectiveCamera', **kw):
        return of_class(cls, name, label, 'moonray:', **kw)
    mode, control = hou.text.encodeParm('moonray:class'), hou.text.encodeParm('moonray:class_control')

    def unless(*classes):  # hidden unless the projection is set here
        return [[(control, '==', 'none')], [(mode, '!=', c) for c in classes]]
    flat = [[(control, '!=', 'none'), (mode, '!=', 'PerspectiveCamera'), (mode, '!=', 'OrthographicCamera')]]
    pano, fish, dome = 'SphericalCamera', 'FisheyeCamera', 'DomeMaster3DCamera'
    no_bokeh = [[('bokeh', '==', 0)]]
    stereo = [[('stereo_view', '==', 'center view')]]
    return [
        Parm('class', 'Projection', 'moonray:class', 'token', 'PerspectiveCamera', 'Panorama is a latitude-longitude image, '
             'Fisheye a circular one. Unless this is set, the Projection of the View tab counts.', menu=PROJECTIONS),
        Folder('camera_panorama', 'Panorama',
               *(of(n, label, cls=pano, range=limits, help=text) for n, label, limits, text in (
                   ('min_longitude', 'Longitude Min', (-360, 360), 'Angle at the left of the image, in degrees.'),
                   ('max_longitude', 'Longitude Max', (-360, 360), 'Angle at the right of the image, in degrees. With the full '
                    'range (-180 to 180 and -90 to 90) MoonRay turns the view by 90 degrees, as it always did: 180.001 '
                    'keeps the camera\'s direction in the middle.'),
                   ('min_latitude', 'Latitude Min', (-90, 90), 'Angle at the bottom of the image, in degrees.'),
                   ('max_latitude', 'Latitude Max', (-90, 90), 'Angle at the top of the image, in degrees.'))),
               of('inside_out', 'Inside Out', cls=pano, help='For images on the outside of a sphere.'),
               of('offset_radius', 'Sphere Radius', cls=pano, range=(0, 1000), off=[[('inside_out', '==', 0)]],
                  help='With Inside Out: a radius that holds all geometry.'), open=True, hide=unless(pano)),
        Folder('camera_fisheye', 'Fisheye',
               of('fov', 'Field of View', cls=fish, range=(1, 360), help='Angle the image circle covers, in degrees.'),
               of('mapping', 'Mapping', cls=fish, help='How angles map to distance from the center.'),
               of('format', 'Fit', cls=fish, help='Circular fits the circle into the image, Cropped fills its longer side, '
                  'Diagonal fills all of it.'),
               of('zoom', 'Zoom', cls=fish, range=(0.1, 4), help='Scales the circle.'), open=True, hide=unless(fish)),
        Folder('camera_dome', 'Stereo Panorama',
               of('FOV_horizontal_angle', 'Horizontal Angle', cls=dome, range=(1, 360), help='Width of the view, in degrees.'),
               of('FOV_vertical_angle', 'Vertical Angle', cls=dome, range=(1, 180), help='Height of the view, in degrees.'),
               open=True, hide=unless(dome)),
        Folder('camera_aperture', 'Aperture',
               of('bokeh', 'Shaped Bokeh', help='Use the settings below for the shape of blurred highlights. Needs depth of '
                  'field: an F-Stop above 0.'),
               of('bokeh_sides', 'Blades', range=(0, 12), off=no_bokeh, help='Sides of the aperture. Less than 3 is round.'),
               of('bokeh_angle', 'Rotation', range=(0, 360), off=no_bokeh, help='Rotation of the aperture, in degrees.'),
               of('bokeh_weight_location', 'Ring Position', range=FACTOR, off=no_bokeh, help='Where highlights are '
                  'brightest, from the center (0) to the edge (1).'),
               of('bokeh_weight_strength', 'Ring Strength', range=(0, 1), off=no_bokeh, help='How much brighter. 0 is even.'),
               of('bokeh_image', 'Bokeh Image', usd='asset', look='image', off=no_bokeh, help='Image of the aperture, instead '
                  'of blades.'), hide=flat),
        Folder('camera_motion', 'Shutter',
               of('mb_shutter_bias', 'Shutter Bias', range=(-1, 1, True), help='Moves the motion blur towards the start (-1) '
                  'or the end (1) of the shutter. 0 is even. The shutter\'s times are in the Sampling tab.')),
        Folder('camera_stereo', 'Stereo',
               of('stereo_view', 'Eye', menu={'center view': 'Center (No Stereo)', 'left view': 'Left', 'right view': 'Right'},
                  help='The eye to render from. Render each on its own.'),
               of('stereo_interocular_distance', 'Eye Distance', range=(0, 10), off=stereo, help='In scene units: about 0.065 '
                  'for a scene in meters.'),
               of('stereo_convergence_distance', 'Convergence', range=(0, 100), off=stereo, help='Distance, in scene '
                  'units, at which both eyes see the same.'),
               hide=[[(control, '!=', 'none'), (mode, '!=', 'PerspectiveCamera'), (mode, '!=', dome)]]),
        Folder('camera_advanced', 'Advanced',
               of('pixel_sample_map', 'Sample Map', look='file', tags={'filechooser_mode': 'read'}, help='Image that '
                  'multiplies the Pixel Samples: brighter pixels get more. Only with uniform sampling.'),
               of('near', 'Near Clip', range=(0, 10), hide=unless(pano, fish, dome), help='Nearer geometry is invisible. '
                  'Panoramas and fisheyes do not use the camera\'s Clipping Range.'),
               of('far', 'Far Clip', range=(1, 100000), hide=unless(pano, fish, dome), help='Farther geometry is '
                  'invisible.')),
    ]


def geometry():
    def of(name, label, cls='RdlMeshGeometry', **kw):
        return of_class(cls, name, label, 'primvars:moonray:', **kw)
    no_regions = [[('use_local_motion_blur', '==', 0)]]
    return [
        Folder('ray_visibility', 'Ray Visibility',
               of('visible_in_camera', 'Camera', help='The camera sees the object.'),
               of('visible_shadow', 'Shadows', help='The object casts shadows.'),
               *(of(n, label, help=f'The object is seen in {label.lower()}.') for n, label in VISIBILITY),
               of('visible_volume', 'Volume Scatter', help='The object is seen by light that scatters in volumes.'), open=True),
        Folder('subdivision', 'Subdivision',
               of('mesh_resolution', 'Resolution', range=(1, 64), help='Segments each edge of a face is split into, for meshes '
                  "with a subdivision scheme. With an Adaptive Error it is the most. Unless set, the viewport's Level of "
                  "Detail or husk's Complexity decides."),
               of('adaptive_error', 'Adaptive Error', range=(0, 10), help='Longest edge to aim for, in pixels as the camera sees '
                  'it. 0 always uses the full Resolution. Not for instances.'),
               of('smooth_normal', 'Smooth Normals', help='Smooth shading for polygon meshes that have no normals.'),
               open=True),
        Folder('curves', 'Curves',
               of('curves_subtype', 'Shape', cls='RdlCurveGeometry', menu={
                   'ray_facing': 'Ribbons Facing the Camera', 'round': 'Tubes', 'normal_oriented': 'Ribbons Along Normals'},
                  help='Ribbons are fast, for hair. Tubes are for curves seen up close.'),
               of('tessellation_rate', 'Segments per Span', cls='RdlCurveGeometry', range=(1, 16), help='Raise it if tight '
                  'curves look angular.')),
        Folder('volume', 'Volume',
               of('interpolation', 'Interpolation', cls='VdbGeometry', help='Between voxels. Quadratic is smoother and '
                  'slower.'),
               of('emission_sample_rate', 'Emission Detail', cls='VdbGeometry', range=(0, 1), help='Detail of the light '
                  'the volume gives off. Lower takes less memory and is faster.')),
        Folder('object_motion', 'Motion Blur',
               of('motion_blur_type', 'Type', menu={'best': 'Automatic', 'static': 'Off (Points Stand Still)',
                                                    'velocity': 'Velocity', 'frame delta': 'Between Two Frames',
                                                    'acceleration': 'Velocity and Acceleration', 'hermite': 'Curved'},
                  help='What the blur of the points comes from. Automatic takes the best of what the geometry has. The '
                       'object\'s own transform always blurs.'),
               of('velocity_scale', 'Velocity Scale', range=(0, 4), help='Multiplies the velocity and so the blur.'),
               of('use_rotation_motion_blur', 'Curved Rotation', help='Blur a turning object along an arc. Adaptive '
                  'subdivision is off for it.'),
               of('curved_motion_blur_sample_count', 'Curve Samples', range=(3, 16), help='Points along a curved path.')),
        Folder('object_shadows', 'Shadow Receiving',
               of('shadow_receiver_label', 'Receiver Label', help='Names this object for the Ignore Receivers of others.'),
               of('shadow_exclusion_mappings', 'Ignore Receivers', help='Objects this one casts no shadow on: *:a,b for the '
                  'Receiver Labels a and b. *:* is all of them.'),
               of('ray_epsilon', 'Ray Offset', range=(0, 0.1), help='Distance from the surface at which rays that leave it '
                  'start. 0 is automatic.'),
               of('shadow_ray_epsilon', 'Shadow Offset', range=(0, 0.1), help='The same for shadow rays. Raise it against '
                  'dark spots on coarse meshes.')),
        Folder('object_advanced', 'Advanced',
               of('label', 'AOV Label', help="Name of the object in material AOVs: 'name'...albedo is the albedo of "
                  'this object only (three dots).'),
               of('side_type', 'Sides', menu={'force two-sided': 'Both', 'force single-sided': 'Front Only',
                                              'use mesh sidedness': 'As the Mesh Says'},
                  help='Which side of a surface is visible. Unless set, Double Sided of the prim decides.'),
               of('density_grid', 'Density Grid', cls='VdbGeometry', help='Grid of the volume\'s file that is its density. '
                  'Unless set, it is the field named density. A name that is not in the file makes the volume empty.'),
               of('emission_grid', 'Emission Grid', cls='VdbGeometry', help='Grid of the volume\'s file that gives light.'),
               of('velocity_grid', 'Velocity Grid', cls='VdbGeometry', help='Grid with the motion. MoonRay does not blur '
                  'volumes in viewports.'),
               of('velocity_sample_rate', 'Velocity Detail', cls='VdbGeometry', range=(0, 1), help='Detail of the motion '
                  'grid.'),
               of('use_local_motion_blur', 'Motion Blur Regions', help='Experimental: less blur near points with the '
                  'attributes MoonRay reads for it. Object space shaders change to world space.'),
               of('local_motion_blur_strength_multiplier', 'Region Strength', range=(0, 2), off=no_regions,
                  help='Multiplies the strength of all regions.'),
               of('local_motion_blur_radius_multiplier', 'Region Radius', range=(0, 4), off=no_regions,
                  help='Multiplies the radius of all regions.')),
    ]


def aov():
    def of(name, label, **kw):
        return of_class('RenderOutput', name, label, 'parameters:moonray:', **kw)
    return [
        of('math_filter', 'Pixel Filter', menu={'closest': 'Closest', 'force_consistent_sampling': 'Same Samples per Pixel'},
           help='How samples combine in a pixel. Average for colors; Closest or Min for depth and ids, which have no '
                'meaning in between. Same Samples per Pixel is an average of the first samples only.'),
        of('material_aov_secondary_rays', 'Through Reflection and Refraction', help='Material AOVs (Source Name shader:...) '
           'also show what is seen in mirrors and through glass.'),
        Folder('aov_cryptomatte', 'Cryptomatte',
               of('cryptomatte_depth', 'Levels', range=(1, 16), help='Objects each pixel can hold. Every two take one render '
                  'var (CryptoObject00, 01, ...).'),
               of('cryptomatte_record_reflected', 'Reflected Objects', help='Also record what is seen in mirrors. Slower.'),
               of('cryptomatte_record_refracted', 'Refracted Objects', help='Also record what is seen through glass. '
                  'Slower.')),
    ]


def viewport():
    """The names are those saved in scenes and preferences: hdMoonray lets a render settings prim's values win over them."""
    def of(name, label, default=None, **kw):
        p = of_class('SceneVariables', name, label, 'sceneVariable_', **kw)
        if default is not None:
            p.default = default
        p.usd = {'token': 'int'}.get(p.usd, p.usd)
        return p
    mode = of('sampling_mode', 'Sampling', default=0, help='Uniform gives every pixel the same number of samples. Adaptive '
              'stops where the noise is below the Target Error.')
    mode.menu = [('0', 'Uniform'), ('1', 'Adaptive')]  # hdMoonray takes an integer as the position in MoonRay's menu
    uniform, adaptive = [[('sampling_mode', '==', 1)]], [[('sampling_mode', '==', 0)]]
    toolbar = {'uiscope': 'viewport toolbar'}
    return [
        Folder('view_sampling', 'Sampling',
               Parm('execution_mode', 'Device', 'executionMode', 'string', 'auto', MODE_HELP, menu=MODES),
               mode,
               of('pixel_samples', 'Pixel Samples', default=3, range=(1, 16), off=uniform,
                  help='Square root of the samples per pixel: 3 gives 9.'),
               of('target_adaptive_error', 'Target Error', range=(0, 50), off=adaptive, help='Noise at which a pixel is '
                  'finished. Lower is cleaner and slower.'),
               of('min_adaptive_samples', 'Min Samples', range=(1, 256), off=adaptive, help='Samples every pixel gets.'),
               of('max_adaptive_samples', 'Max Samples', range=(1, 16384), off=adaptive, help='Samples at which a pixel '
                  'stops.'),
               Parm('denoiser', 'Denoiser', 'moonray:denoise', 'string', '', 'Denoise the finished viewport image. '
                    'OpenImageDenoise runs on the GPU or CPU; OptiX needs an NVIDIA GPU.', menu=[('', 'Off'), *DENOISERS]),
               style='group'),
        Folder('view_light_paths', 'Light Paths',
               of('max_depth', 'Total Bounces', range=BOUNCES, help='Bounces after which a light path ends.'),
               of('max_diffuse_depth', 'Diffuse Bounces', default=1, range=BOUNCES, help='Between diffuse surfaces.'),
               of('max_glossy_depth', 'Glossy Bounces', default=5, range=BOUNCES, help='Between rough reflections.'),
               of('max_mirror_depth', 'Mirror Bounces', default=5, range=BOUNCES, help='Between mirrors and clear glass.'),
               of('max_hair_depth', 'Hair Bounces', range=BOUNCES, help='Between hairs.'),
               of('max_volume_depth', 'Volume Bounces', default=5, range=BOUNCES, help='Inside volumes.'),
               of('max_presence_depth', 'Transparent Layers', range=BOUNCES, help='Cut-out surfaces a ray passes through.'),
               of('sample_clamping_value', 'Max Sample Value', range=(0, 100), help='Removes fireflies. 0 is no limit.'),
               of('sample_clamping_depth', 'From Bounce', range=(0, 16), off=[[('sample_clamping_value', '==', 0)]],
                  help='The limit counts after this many non-mirror bounces.'),
               style='group'),
        Folder('view_display', 'Display',
               flag('disable_lighting', 'Disable Lights', False, "Turn off the scene's lights and light it evenly.",
                    attr='disableLighting', tags={**toolbar, 'uiicon': 'VIEW_lighting_none'}),
               flag('motion_blur', 'Motion Blur', True, 'Blur what moves while the shutter is open.', attr='enableMotionBlur'),
               of('enable_presence_shadows', 'Transparent Shadows', default=True, help='Cut-out surfaces cast lighter '
                  'shadows.'),
               flag('hide_volumes', 'Hide Volumes', False, 'Leave volumes out.', attr='pruneVolume'),
               flag('force_polygon', 'Subdivision as Polygons', False, 'Skip all subdivision.', attr='forcePolygon'),
               flag('double_sided', 'Force Double-Sided', True, 'Show the back faces of all geometry.', attr='doubleSided'),
               style='group'),
        Folder('view_advanced', 'Advanced',
               of('texture_cache_size', 'Texture Cache', range=(64, 64000), help='Memory for textures, in MB.'),
               flag('decode_normals', 'Decode Normal Maps', False, 'Scale normal maps from 0..1 to -1..1. Only for textures '
                    'that look wrong without it.', attr='decodeNormals'),
               Parm('scene_file', 'Export Scene File', 'rdlOutput', 'string', '', "Write the next render as MoonRay's own "
                    'scene file: .rdla for text, .rdlb for binary.', look='file'),
               flag('info', 'Info Messages', False, "Print MoonRay's log to the console.", attr='info'),
               flag('debug', 'Debug Messages', False, 'Print much more. Slow.', attr='debug'),
               style='group'),
    ]


# --- LOPs ----------------------------------------------------------------------------------------------------

def plain(name, label, default, help, **kw):
    """A parameter that only the LOP's code reads."""
    usd = {bool: 'bool', int: 'int', float: 'float'}.get(type(default), 'string')
    return Parm(name, label, '', kw.pop('usd', usd), default, help, **kw)


PRIM_PICKER = {'script_action': 'import loputils\nloputils.selectPrimsInParm(kwargs, %s)',
               'script_action_icon': 'BUTTONS_reselect',
               'script_action_help': 'Select primitives in the Scene Viewer or Scene Graph Tree pane.'}


def picker(many):
    return {**PRIM_PICKER, 'script_action': PRIM_PICKER['script_action'] % many,
            'sidefx::usdpathtype': 'primlist' if many else 'prim'}


SEPARATOR = '''    parm {{
        name    "separator{0}"
        label   ""
        type    separator
        default {{ "" }}
    }}
'''
RESOLUTION = '''    parm {
        name    "resolution"
        label   "Resolution"
        type    intvector2
        joinnext
        size    2
        default { "1920" "1080" }
        range   { 1! 4096 }
        help    "Width and height of the image in pixels."
    }
    parm {
        name    "resolutionMenu"
        label   "Choose Resolution"
        type    button
        nolabel
        default { "0" }
        help    "Common sizes."
        menumini {
            [ "echo `pythonexprs(\\"__import__('toolutils').parseDialogScriptMenu('FBres')\\")`" ]
        }
        parmtag { "script_callback" "opparm . resolution ( `arg(\\"$script_value\\", 0)` `arg(\\"$script_value\\", 1)` ) pixel_aspect ( `arg(\\"$script_value\\", 2)` )" }
    }
'''
OUTPUT_MENU = '''
        menureplace {
            [ "echo `pythonexprs(\\"__import__('toolutils').parseDialogScriptMenu('FBrender')\\")`" ]
        }'''
CAMERA_MENU = '''
        menureplace {
            [ "import moonray_lops" ]
            [ "return moonray_lops.camera_menu(kwargs['node'])" ]
            language python
        }'''


def with_menu(writer_text, name, menu):
    head, found, tail = writer_text.partition(f'        name    "{name}"\n')
    assert found
    return head + found + menu.lstrip('\n') + '\n' + tail


def image_output():
    crypto_off = [[('cryptomatte', '==', '')]]
    groups = {}
    for a in moonray_lops.AOVS:
        groups.setdefault(a.group, []).append(plain(f'aov_{a.name}', a.label, False, f'{a.help} In the image: {a.name}.'))
    formats = [(k, label) for k, label, _ in moonray_lops.FORMATS]
    extra = Folder('extra', 'Extra AOVs', '''    multiparm {
        name    "extra_aovs"
        label   "Extra AOVs"
        parmtag { "multistartoffset" "1" }
''', plain('extra_name#', 'Name', 'aov#', 'Name of the channels in the image.'),
                   plain('extra_type#', 'Type', 'lpe', 'What the Source is.', menu=[
                       ('lpe', 'Light Path Expression'), ('shader', 'Material AOV'), ('primvars', 'Primvar'),
                       ('visibility', 'Light Visibility'), ('raw', 'Built-in')]),
                   plain('extra_source#', 'Source', "C.*<L.'key'>", "Light path expression: C.*<L.'key'> is all light of the "
                         "Light Group key. Material AOV: albedo, G.roughness, or 'name'...albedo for the objects with that "
                         'AOV Label. Primvar: its name. Light Visibility: the paths to measure as an expression. '
                         'Built-in: Ng, Peye, Neye, dPds, dPdt, weight, ...'),
                   plain('extra_format#', 'Format', 'color3h', 'Channels and precision.', menu=formats),
                   plain('extra_filter#', 'Pixel Filter', 'average', 'How samples combine in a pixel. Closest or Min suit '
                         'depth and ids.', menu=[(k, nice(k)) for k in ('average', 'closest', 'min', 'max', 'sum')]),
                   '    }\n')
    deep_off = [[('use_deep', '==', 0)]]
    return [
        plain('beauty_format', 'Beauty', 'color4h', 'Precision of the beauty image, which is always rendered, with its alpha.',
              menu=[('color4h', '16-bit Float'), ('color4f', '32-bit Float')]),
        *(Folder(f'aovs_{name.lower().replace(" ", "_")}', name, *items, open=name == 'Data')
          for name, items in groups.items()),
        Folder('light_groups', 'Light Groups',
               plain('light_groups', 'One AOV per Light Group', False, "An image of the light of each group, called "
                     'Combined_<group>: the Light Groups (or LPE Tags) of the lights in the scene.'),
               plain('light_group_names', 'More Groups', '', 'Names of groups that only emissive materials have, with spaces '
                     'between them.', off=[[('light_groups', '==', 0)]])),
        Folder('cryptomatte', 'Cryptomatte',
               plain('cryptomatte', 'Cryptomatte', '', 'Mattes by object, material or asset (the parent of each prim), with '
                     'names. MoonRay renders one kind at a time.', menu=[
                         ('', 'Off'), ('Object', 'Object'), ('Material', 'Material'), ('Asset', 'Asset')]),
               plain('cryptomatte_levels', 'Levels', 6, 'Objects each pixel can hold: raise it for hair and motion blur.',
                     range=(2, 16), off=crypto_off),
               sv('cryptomatte_multi_presence', 'Through Transparency', off=crypto_off, help='Also count what is seen '
                  'through cut-out surfaces.'), open=True),
        extra,
        Folder('deep', 'Deep Image',
               plain('use_deep', 'Write Deep Image', False, 'Also write the beauty as a deep EXR, with every surface along a '
                     'pixel. Not with checkpoints.'),
               plain('deep_file', 'Deep File', '$HIP/render/$HIPNAME.$OS.deep.$F4.exr', 'Where the deep image goes.',
                     look='file', off=deep_off),
               sv('deep_format', 'Format', menu={'openexr2.0': 'OpenEXR', 'opendcx2.0': 'OpenDCX (Subpixel Masks)'},
                  lop='openexr2.0', off=deep_off, help='OpenEXR is what compositing programs read. OpenDCX keeps the shape '
                  'inside a pixel, for programs that know it.'),
               sv('deep_curvature_tolerance', 'Curvature Tolerance', range=(0, 180), off=deep_off,
                  help='Surfaces that bend by more degrees within a pixel become several samples.'),
               sv('deep_z_tolerance', 'Depth Tolerance', range=(0, 10), off=deep_off, help='Surfaces that are further apart '
                  'than this within a pixel become several samples.'),
               sv('deep_vol_compression_res', 'Volume Steps', range=(1, 64), off=deep_off, help='Samples for volumes.')),
    ]


def render_settings():
    return [
        plain('primpath', 'Primitive Path', '/Render/$OS', 'The render settings prim. Choose it in the USD Render ROP.',
              tags=picker(False)),
        plain('picture', 'Output Picture', '$HIP/render/$HIPNAME.$OS.$F4.exr', 'Where the image goes. All AOVs are in it.',
              look='file'),
        plain('camera', 'Camera', '/cameras/camera1', 'The camera to render from.', tags=picker(False)),
        RESOLUTION,
        plain('pixel_aspect', 'Pixel Aspect Ratio', 1.0, 'Width of a pixel divided by its height.', range=(0.1, 4)),
        device(),
        SEPARATOR.format(1),
        Folder('rendering', 'Rendering', *settings(True), style='group'),
        Folder('image_output', 'Image Output', *image_output(), style='group'),
    ]


# Type, label, help, whether the filter has a place, its own parameters. Names and defaults follow Blender's.
def filters():
    def prefixed(prefix, cls, *rows, more=()):
        return [*(of_class(cls, n, label, 'moonray:', parm=f'{prefix}_{n}', **kw) for n, label, kw in rows), *more]
    density = dict(range=FACTOR, help='Strength of the filter. 0 does nothing.')
    invert = dict(help='Swap inside and outside.')
    box = [('radius', 'Corner Radius', dict(range=(0, 1), help='Rounds the corners.')),
           ('edge', 'Soft Edge', dict(range=(0, 1), help='Width over which the edge fades.'))]
    near = {'off': [[('decay_falloff_near', '==', 0)]], 'range': (0, 100)}
    far = {'off': [[('decay_falloff_far', '==', 0)]], 'range': (0, 100)}
    return [
        ('BarnDoorLightFilter', 'Barn Doors', prefixed(
            'barn', 'BarnDoorLightFilter',
            ('projector_width', 'Width', dict(range=(0, 4), help='Width of the opening at distance 1 from the light.')),
            ('projector_height', 'Height', dict(range=(0, 4), help='Height of the opening at distance 1 from the light.')),
            ('rotation', 'Rotation', dict(range=(-180, 180), help='Turns the doors, in degrees.')), *box,
            ('color', 'Color', dict(help='Tint of the light that gets through.')),
            ('density', 'Density', density), ('invert', 'Invert', invert))),
        ('CookieLightFilter_v2', 'Gobo', prefixed(
            'gobo', 'CookieLightFilter_v2',
            ('texture', 'Image', dict(usd='asset', look='image', help='Image to project. White lets the light through.')),
            more=[plain('gobo_angle', 'Angle', 45.0, 'Width of the projection in degrees. Match the cone of a spot light.',
                        range=(1, 175)),
                  plain('gobo_blur', 'Blur', 0.0, 'Softens the image. 0.1 is a tenth of its width.', range=(0, 0.1))]) +
         prefixed('gobo', 'CookieLightFilter_v2',
                  ('outside_projection', 'Outside', dict(menu={'black': 'Dark', 'white': 'Lit', 'default': 'Repeat the Image'},
                                                         help='What is around the image.')),
                  ('density', 'Density', density), ('invert', 'Invert', dict(help='Swap dark and bright.')))),
        ('RodLightFilter', 'Blocker', prefixed(
            'blocker', 'RodLightFilter',
            ('width', 'Width', dict(range=(0, 10), help='Size of the box along its X axis. The light is blocked for what is '
                                                   'inside the box, not behind it.')),
            ('height', 'Height', dict(range=(0, 10), help='Size of the box along its Y axis.')),
            ('depth', 'Depth', dict(range=(0, 10), help='Size of the box along its Z axis.')), *box,
            ('color', 'Color', dict(help='What the light is multiplied with inside the box: black blocks it.')),
            ('density', 'Density', density), ('invert', 'Invert', invert))),
        ('DecayLightFilter', 'Decay', [
            of_class('DecayLightFilter', 'falloff_near', 'Fade In', 'moonray:', parm='decay_falloff_near',
                     help='No light up to Near Start, all of it from Near End on.'),
            *prefixed('decay', 'DecayLightFilter',
                      ('near_start', 'Near Start', dict(near, lop=0.0, help='Distance from the light where it starts.')),
                      ('near_end', 'Near End', dict(near, lop=1.0, help='Distance from the light where it is at full power.'))),
            of_class('DecayLightFilter', 'falloff_far', 'Fade Out', 'moonray:', parm='decay_falloff_far', lop=True,
                     help='All of the light up to Far Start, none from Far End on.'),
            *prefixed('decay', 'DecayLightFilter',
                      ('far_start', 'Far Start', dict(far, lop=5.0, help='Distance from the light where it starts to fade.')),
                      ('far_end', 'Far End', dict(far, lop=10.0, help='Distance from the light where it ends.')))]),
        ('ColorRampLightFilter', 'Color by Distance', [
            of_class('ColorRampLightFilter', 'begin_distance', 'Near Distance', 'moonray:', parm='ramp_begin_distance',
                     range=(0, 100), help='Distance from the light up to which it has the Near Color.'),
            plain('ramp_near_color', 'Near Color', (1.0, 1.0, 1.0), 'Tint close to the light.', usd='color3f'),
            of_class('ColorRampLightFilter', 'end_distance', 'Far Distance', 'moonray:', parm='ramp_end_distance',
                     range=(0, 100), lop=10.0, help='Distance from the light from which on it has the Far Color.'),
            plain('ramp_far_color', 'Far Color', (1.0, 0.35, 0.1), 'Tint far from the light.', usd='color3f'),
            *prefixed('ramp', 'ColorRampLightFilter', ('density', 'Density', density))]),
        ('IntensityLightFilter', 'Intensity', prefixed(
            'intensity', 'IntensityLightFilter',
            ('intensity', 'Intensity', dict(range=(0, 10), help='Multiplies the light.')),
            ('exposure', 'Exposure', dict(range=(-10, 10), help='Doubles the light with each stop.')),
            ('color', 'Color', dict(help='Tint of the light.')),
            ('light_path_selection', 'Affects', dict(help='Change all light, or only what bounces.')),
            ('invert', 'Invert', dict(help='Divide by the values instead.')))),
        ('VdbLightFilter', 'Volume', prefixed(
            'volume', 'VdbLightFilter',
            ('vdb_map', 'OpenVDB File', dict(usd='asset', look='file', tags={'filechooser_mode': 'read'},
                                             help='Light gets through where its grid is dense.')),
            ('density_grid_name', 'Grid', dict(lop='density', help='Name of the grid in the file.')),
            more=[plain('volume_empty', 'Empty Below', 0.0, 'Grid values up to this one count as empty.', range=(0, 1)),
                  plain('volume_dense', 'Dense Above', 1.0, 'Grid values from this one on count as fully dense.',
                        range=(0, 1))]) +
         prefixed('volume', 'VdbLightFilter',
                  ('blur_value', 'Blur Radius', dict(range=(0, 10), help='Softens the grid, in its own units.')),
                  ('color_tint', 'Color', dict(help='What the light is multiplied with where the grid is empty.'))) +
         [plain('volume_density', 'Density', 1.0, 'Strength of the filter. 0 does nothing.', range=FACTOR),
          plain('volume_invert', 'Invert', False, 'Swap dense and empty.')]),
        ('CombineLightFilter', 'Combine', [
            plain('combine_filters', 'Filters', '', 'Light filters that work as one: make them with other nodes and leave their '
                  'Lights empty.', tags=picker(True)),
            *prefixed('combine', 'CombineLightFilter', ('mode', 'Mode', dict(help='How the filters combine. Several filters '
                                                                              'of one light multiply anyway.')))]),
    ]


def light_filter():
    types = filters()
    placed = [[('type', '!=', t) for t in moonray_lops.PLACED]]
    return [
        plain('lights', 'Lights', '', 'Lights that get the filter. Leave it empty for a filter that only a Combine filter uses.', tags=picker(True)),
        Parm('type', 'Type', 'moonray:class', 'token', 'BarnDoorLightFilter', 'What the filter does. The settings below change '
             'with it. A viewport that is rendering keeps the old type: restart its render after a change.', menu=[(t, label) for t, label, _ in types]),
        of_class('BarnDoorLightFilter', 'on', 'Enabled', 'moonray:', parm='enabled', help='Turn off to render without it.'),
        plain('placement', 'Placement', 'light', 'With Each Light puts a filter below every light, which moves with it. In '
              'the Scene makes one at the Primitive Path that stays where it is, as does a filter without Lights.',
              menu=[('light', 'With Each Light'), ('scene', 'In the Scene')], off=[[('type', '==', 'CombineLightFilter')]]),
        plain('primpath', 'Primitive Path', '/lights/filters/$OS', 'The filter, if it is placed in the scene. Below a light '
              'it has the last part of this as its name.', tags=picker(False)),
        *(Folder(f'filter_{label.lower().replace(" ", "_")}', label, *items, style='groupsimple',
                 hide=[[('type', '!=', t)]]) for t, label, items in types),
        Folder('filter_transform', 'Transform',
               plain('t', 'Translate', (0.0, 0.0, 0.0), 'Position of the filter: from its light, or in the scene.', usd='vector3f'),
               plain('r', 'Rotate', (0.0, 0.0, 0.0), 'Rotation around X, Y and Z, in degrees. A gobo looks along its -Z axis, '
                     'like a light.', usd='vector3f'),
               plain('s', 'Scale', (1.0, 1.0, 1.0), 'Size of the filter.', usd='vector3f',
                     hide=[[('type', '==', 'CookieLightFilter_v2')], [('type', '==', 'BarnDoorLightFilter')]]),
               hide=placed),
    ]


HELP = {
    'rendersettings': '''= MoonRay Render Settings =
#type: node
#context: lop
#icon: LOP/rendersettings

"""Sets up everything MoonRay needs to render: the settings, the image file and its AOVs."""

Wire it below the scene and render it with a [USD Render ROP|Node:lop/usdrender_rop] whose Render Delegate is MoonRay.
__MoonRay (Setup)__ in the Tab menu makes both.

The node writes every setting, so nothing from its input shows through. To change single settings of a render settings
prim, use the MoonRay tab of the [Render Settings LOP|Node:lop/rendersettings], where each one starts at Do Nothing.

The defaults are those of MoonRay in Blender: denoised, with more bounces than MoonRay's own.
''',
    'lightfilter': '''= MoonRay Light Filter =
#type: node
#context: lop
#icon: LOP/lightfilterlibrary

"""Shapes the light of one or more lights: barn doors, gobos, blockers, decay and more."""

Name the __Lights__ and choose a __Type__. A light can have several filters, which multiply: use a node for each.
'''}


def write_hda(name, label, icon, items, menus):
    op = f'moonray::Lop/{name}::1.0'
    folder = OUT / f'otls/moonray_{name}.hda'
    shutil.rmtree(folder, ignore_errors=True)
    inner = op.replace('_', '__').replace(':', '_8').replace('/', '_1')
    body = Writer('lop').write(items)
    for parm, menu in menus.items():
        body = with_menu(body, parm, menu)
    write(folder / 'houdini.hdalibrary', '')
    write(folder / 'Sections.list', f'""\nINDEX__SECTION\tINDEX_SECTION\nhoudini.hdalibrary\thoudini.hdalibrary\n{inner}\t{op}\n')
    write(folder / 'INDEX__SECTION', f'''Operator:     moonray::{name}::1.0
Label:        {label}
Path:         oplib:/{op}?{op}
Icon:         {icon}
Table:        Lop
License:      {''}
Extra:        {''}
User:         {''}
Inputs:       0 to 1
Subnet:       false
Python:       true
Empty:        false
Modified:     Wed Dec 23 00:00:00 2026

''')
    sections = {
        'DialogScript': f'''{{
    name        moonray::{name}::1.0
    script      moonray_{name}
    label       "{label}"

    help {{
        ""
    }}
    inputlabel  1       "Stage"

{body}}}
''',
        'PythonCook': f'import moonray_lops\nmoonray_lops.{name}(hou.pwd())\n',
        'TypePropertiesOptions': 'CheckExternal := 1;\nLockContents := 1;\nMakeDefault := 1;\nUnlockOnCreate := 0;\n',
        'Help': HELP[name],
        'Tools.shelf': '''<?xml version="1.0" encoding="UTF-8"?>
<shelfDocument>
  <tool name="$HDA_DEFAULT_TOOL" label="$HDA_LABEL" icon="$HDA_ICON">
    <toolMenuContext name="viewer">
      <contextNetType>LOP</contextNetType>
    </toolMenuContext>
    <toolMenuContext name="network">
      <contextOpType>$HDA_TABLE_AND_NAME</contextOpType>
    </toolMenuContext>
    <toolSubmenu>MoonRay</toolSubmenu>
    <script scriptType="python"><![CDATA[import loptoolutils

loptoolutils.genericTool(kwargs, '$HDA_NAME')]]></script>
  </tool>
</shelfDocument>
'''}
    write(folder / inner / 'Sections.list', '""\n' + ''.join(f'{s}\t{s}\n' for s in sections))
    for section, text in sections.items():
        write(folder / inner / section, text)


def main():
    write_tab('Global', settings(False))
    write_tab('Aov', aov())
    write_tab('Light', light())
    write_tab('Camera', camera())
    write_tab('Geometry', geometry())
    write_tab('Viewport', viewport(), names='viewport')
    write_hda('rendersettings', 'MoonRay Render Settings', 'LOP_rendersettings', render_settings(),
              {'picture': OUTPUT_MENU, 'camera': CAMERA_MENU})
    write_hda('lightfilter', 'MoonRay Light Filter', 'LOP_lightfilterlibrary', light_filter(), {})
    print(f'wrote {OUT}')


if __name__ == '__main__':
    main()
