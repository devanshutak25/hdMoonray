# The render settings that carry the extension's overrides to hdMoonray (HostOverride.h, Camera.cc, RenderSettings.cc):
# prim addresses, setting names, encoding, and putting back what is no longer asked for. No bpy here:
# tests/test_host.py runs in plain Python.
#
# Feature modules return parts, {kind: {target: value}}, where None means "not set":
#   'render'      {name: value}                  a switch of the delegate
#   'variable'    {name: value}                  a MoonRay scene variable
#   'camera'      {attribute: value}             the render camera
#   'material'    {material: networks}           see networkFromJson in Material.cc
#   'light'       {light object or WORLD: override}                  see Light.cc
#   'object'      {object: {None: override, submesh index: override}}  see GeometryMixin.cc
#   'label'       {material or WORLD: label}     for light path expressions; goes into the target's override
#   'cryptomatte' {object or material: id}
#   'aov'         {render pass: hdMoonray AOV}
# Objects and materials are evaluated IDs of the depsgraph.
import json
import re
import zlib

KINDS = ('render', 'variable', 'camera', 'material', 'light', 'object', 'label', 'cryptomatte', 'aov')
WORLD = '/scene/World'

_HYDRA_NAMES = {'rdlOutput', 'executionMode'}  # 'render' settings without the "moonray:" prefix (RenderSettings.cc)

# Always sent: Camera.cc goes back to an attribute's default only when it is given it.
_CAMERA = {'class': None, 'bokeh': False, 'bokeh_sides': 0, 'bokeh_angle': 0.0,
           'min_latitude': -90.0, 'max_latitude': 90.0, 'min_longitude': -180.0, 'max_longitude': 180.0,
           'mapping': 'equidistant', 'format': 'circular', 'fov': 180.0, 'zoom': 1.0, 'xform1': None,
           'bokeh_image': '', 'pixel_sample_map': '', 'stereo_view': 'center view',
           'stereo_interocular_distance': 0.065, 'stereo_convergence_distance': 1.95}

# What puts a setting back when it is no longer asked for. "" for all others: hdMoonray's readers take it as not set
# (the Cryptomatte ids' and depth's readers skip anything but a number), but a camera's float attribute logs an error.
_RESETS = {'moonray:camera:dof_aperture': 8.0, 'moonray:camera:mb_shutter_open': -0.25,
           'moonray:camera:mb_shutter_close': 0.25}

# Never put back, "" would be misread: as an AOV's name, as the name of an id channel, as a mesh that is missing or a number (while
# the camera is still a BakeCamera). Left behind they do nothing: only what is sent with them uses them.
_KEPT = ('moonray:aov:', 'aovToken:', 'moonray:sceneVariable:deep_id_attribute_names', 'moonray:camera:bakeGeometry',
         'moonray:camera:bias', 'moonray:camera:use_relative_bias')


def address(block, submesh=None, instanced=False):
    """Path of the prim Blender's Hydra export makes of an ID or WORLD. submesh: the prim of one of a mesh's materials.
    instanced: the prototype its instances share."""
    if block is WORLD:
        return WORLD
    path = (f"/scene/{'Instancer/' if instanced else ''}{'M' if block.id_type == 'MATERIAL' else 'O'}"
            f'_{block.as_pointer():016X}')
    return path if submesh is None else f'{path}/SM_{submesh:04d}'


def _instances(depsgraph):
    """{instanced object: its instances are its own data (not geometry nodes instances)}"""
    found = {}
    for inst in depsgraph.object_instances:
        if inst.is_instance:
            source = inst.instance_object
            found[source] = found.get(source, True) and inst.object.data == source.data
    return found


def _plain(value):
    if value is None:
        return ''
    return ' '.join(map(repr, value)) if isinstance(value, (tuple, list)) else value


def _json(override, path):
    if override is None:
        return ''
    try:
        return json.dumps(override)
    except (TypeError, ValueError) as e:  # never lose the render over one prim: fall back to Blender's export
        print(f"MoonRay: the settings of {path} couldn't be sent ({e!r})")
        return ''


def _add_labels(wanted):
    for block, label in wanted['label'].items():
        if block is WORLD:
            world = wanted['light'].get(WORLD) or {}
            wanted['light'][WORLD] = {**world, 'params': {**world.get('params', {}), 'label': label}}
        else:
            surface = (wanted['material'].get(block) or {}).get('surface', {}).get('nodes')
            if surface:
                surface[-1].setdefault('params', {})['label'] = label  # the root is last


class Host:
    """What one render engine has told its render delegate."""

    def __init__(self):
        self._sent = set()  # keys that hold something to put back

    def settings(self, depsgraph, *parts):
        """The render settings for a frame. Later parts win over earlier ones; the parts are used up."""
        wanted = {kind: {} for kind in KINDS}
        for part in parts:
            for kind, values in part.items():
                wanted[kind].update(values)
        _add_labels(wanted)
        instances = _instances(depsgraph)
        addresses = lambda block: [address(block, instanced=i) for i in (False, True) if not i or block in instances]

        result = {name if name in _HYDRA_NAMES else f'moonray:{name}': _plain(v)
                  for name, v in wanted['render'].items()}
        result.update({f'moonray:sceneVariable:{name}': _plain(v) for name, v in wanted['variable'].items()})
        result.update({f'moonray:camera:{name}': _plain(v) for name, v in {**_CAMERA, **wanted['camera']}.items()})
        for kind in ('material', 'light'):
            for block, override in wanted[kind].items():
                path = address(block)
                result[f'moonray:{kind}:{path}'] = _json(override, path)
                if block in instances:
                    # The source's transform at shutter close would drag every instance of a light to the source.
                    override = {k: v for k, v in (override or {}).items() if k != 'xform1'} or None
                    result[f'moonray:{kind}:{address(block, instanced=True)}'] = _json(override, path)
        for ob, overrides in wanted['object'].items():
            for submesh, override in overrides.items():
                path = address(ob, submesh)
                result[f'moonray:object:{path}'] = _json(override, path)
                if ob in instances and (submesh is None or instances[ob]):
                    # Hydra's transform of an instanced prototype is the identity: no second sample for it.
                    override = {k: v for k, v in override.items() if k != 'xform1'}
                    result[f'moonray:object:{address(ob, submesh, instanced=True)}'] = _json(override, path)
        for block, value in wanted['cryptomatte'].items():
            result.update({f'moonray:cryptomatte:{path}': value for path in addresses(block)})
        # Blender looks up each registered pass by name here to find the Hydra AOV that fills it. It also builds prim
        # paths from AOV names, so expressions ("lpe:C<RD>L") go through a plain alias that hdMoonray resolves.
        # hdMoonray keeps an alias's first expression for as long as the engine lives (all view layers; every render
        # with Persistent Data), so the alias names the expression, not only the pass.
        for name, aov in wanted['aov'].items():
            if not re.fullmatch(r'\w+', aov):
                alias = 'mr_' + re.sub(r'\W', '_', name) + f'_{zlib.crc32(aov.encode()):08x}'
                result[f'moonray:aov:{alias}'] = aov
                aov = alias
            result[f'aovToken:{name}'] = aov

        for key in self._sent - result.keys():
            result[key] = _RESETS.get(key, '')  # Hydra keeps settings it was given
        self._sent = {k for k, v in result.items() if v != _RESETS.get(k, '') and not k.startswith(_KEPT)}
        return result
