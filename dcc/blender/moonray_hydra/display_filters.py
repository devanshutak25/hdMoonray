# MoonRay's display filters: 2D filters over finished passes, each delivered as a render pass of its own. Classes and
# attributes come from display_filters.json (scripts/gen_blender_settings.py). MoonRay checks little of what a filter is
# given: resolve() turns away what would read outside a buffer. No bpy here: tests/test_passes.py runs in plain Python.
import json
from pathlib import Path

from . import catalogue

FILTERS = {c['class']: {a['name']: a for a in c['attrs']}
           for c in json.loads((Path(__file__).parent / 'display_filters.json').read_text())}
LABELS = {cls: catalogue.nice(cls.removesuffix('DisplayFilter')) for cls in FILTERS}
LABELS.update(DofDisplayFilter="Depth of Field", OpDisplayFilter="Math", RgbToFloatDisplayFilter="RGB to Float",
              RgbToHsvDisplayFilter="RGB to HSV")

# Limits MoonRay leaves out: it would loop or read out of bounds beyond them.
_RANGES = {('ConvolutionDisplayFilter', 'kernel_size'): (1, 255), ('HalftoneDisplayFilter', 'size'): (3, 127),
           ('DiscretizeDisplayFilter', 'num_bins'): (1, 65536), ('ToonDisplayFilter', 'num_cels'): (1, 65536)}
_ENABLE_IF = {('ConvolutionDisplayFilter', 'custom_kernel'): {'kernel_type': 'custom'},
              **{('DofDisplayFilter', n): {'use_camera_attributes': 'false'}
                 for n in ('aperture', 'focal_length', 'focus_distance')}}
for (_cls, _n), (_low, _high) in _RANGES.items():
    FILTERS[_cls][_n].update(min=_low, max=_high)
for (_cls, _n), _conditions in _ENABLE_IF.items():
    FILTERS[_cls][_n]['enable_if'] = _conditions

# Inputs whose filter reads exactly this many channels; the others take any pass.
_CHANNELS = {('DofDisplayFilter', 'input'): 3, ('DofDisplayFilter', 'depth'): 1, ('HalftoneDisplayFilter', 'input'): 3,
             **{('ToonDisplayFilter', f'input_{n}'): 3 for n in ('diffuse', 'glossy', 'albedo', 'normal')},
             ('ToonDisplayFilter', 'input_depth'): 1}
# The passes a new filter starts with, by attribute.
INPUTS = {'input': 'Combined', 'input1': 'Combined', 'input_top': 'Combined', 'alpha': 'Alpha', 'depth': 'Depth',
          'N': 'Normal', 'input_diffuse': 'Diffuse Direct', 'input_glossy': 'Glossy Direct',
          'input_albedo': 'Diffuse Color', 'input_depth': 'Depth', 'input_normal': 'Normal'}
# OpDisplayFilter's isSingleOp()
_ONE_INPUT = {'invert', 'normalize', 'abs', 'ceil', 'floor', 'length', 'sine', 'cosine', 'round', 'acos', 'not'}


def prop(cls, attr):
    """The property of panels.MoonRayDisplayFilter that holds an attribute."""
    return f"{cls.removesuffix('DisplayFilter')}_{attr}"


def enabled(f, attr):
    """Whether the filter uses an attribute, given its others."""
    attrs = FILTERS[f.type]
    return all(catalogue.holds(attrs[n], '==', v, getattr(f, prop(f.type, n)))
               for n, v in attrs[attr].get('enable_if', {}).items())


def _optional(f, attr):
    if attr == 'input2':
        return f.type == 'OpDisplayFilter' and f.Op_operation in _ONE_INPUT
    if f.type == 'RampDisplayFilter' and attr == 'input':
        return f.Ramp_ramp_type != 'input_ramp'
    return attr == 'mask'


def _file(path):
    if path.startswith('//'):  # relative to the .blend file
        import bpy
        path = bpy.path.abspath(path)
    return path.replace('\\', '/')


def _spec(f, sources, camera):
    """(What RenderBuffer::filterOutput() takes, '') or (None, why the filter can't run)."""
    params, inputs = {}, {}
    for n, a in FILTERS[f.type].items():
        if not enabled(f, n):
            continue
        v, label = getattr(f, prop(f.type, n)), catalogue.nice(a['label'])
        if 'socket' in a:
            if v and v not in sources:
                return None, f"{label}: no pass or filter above is called '{v}'"
            if v:
                source, channels = sources[v]
                if channels != _CHANNELS.get((f.type, n), channels):
                    return None, f"{label}: '{v}' has {channels} channel(s), it takes {_CHANNELS[f.type, n]}"
                inputs[n] = source
            elif not _optional(f, n):
                return None, f"{label}: pick a pass"
        elif a['type'] in catalogue.ARRAY_TYPES:
            try:
                array = catalogue.read_array(a['type'], v)
            except ValueError:
                return None, f"{label}: can't read '{v}'"
            if array:
                params[n] = array
        elif a.get('filename'):
            if not v:
                return None, f"{label}: pick a file"
            params[n] = _file(v)
        else:
            params[n] = list(v) if a['type'] in catalogue.SIZES else v
    size = {n: len(p['v']) for n, p in params.items() if isinstance(p, dict)}
    if f.type == 'ConvolutionDisplayFilter' and params['kernel_type'] == 'custom':
        if size.get('custom_kernel') not in {n * n for n in range(1, 256, 2)}:
            return None, "Custom Kernel: needs 1, 9, 25, 49... values (the square of an odd number)"
    elif f.type == 'RampDisplayFilter':
        if len(size) < 3 or len(set(size.values())) > 1 or not 2 <= size['positions'] <= 20:
            return None, "Positions, Colors and Interpolations: need the same number of values, 2 to 20"
        if not (all(0 <= x <= 1 for x in params['positions']['v']) and all(len(c) == 3 for c in params['colors']['v'])
                and all(0 <= i <= 6 for i in params['interpolations']['v'])):
            return None, "Positions go from 0 to 1, Interpolations from 0 to 6, Colors have three values"
    elif f.type == 'DofDisplayFilter' and f.Dof_use_camera_attributes and (camera is None or camera.type != 'PERSP'):
        return None, "Use Camera Attributes: needs a perspective camera"
    return {'class': f.type, 'params': params, 'inputs': inputs}, ''


def resolve(filters, sources, camera):
    """[(filter, spec, problem)] for a view layer's filters in order: what the delegate runs, or None and the reason
    for the user. sources: {pass name: (hdMoonray AOV, channels)}, to which each filter adds itself. camera: the scene's
    camera data."""
    sources, out = dict(sources), []
    for f in filters:
        if not f.name or f.name in sources:
            spec, problem = None, "Name: another pass has it" if f.name else "Name: needs one"
        else:
            spec, problem = _spec(f, sources, camera)
        out.append((f, spec, problem))
        if spec:
            sources[f.name] = spec, 3
    return out
