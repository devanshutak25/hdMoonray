# Volume light filters, Clear Radius and Ignore Shadows From (dcc/blender/moonray_hydra/objects.py) without Blender;
# needs numpy:
#   python tests/test_lights.py
import math
import sys
import types
from types import SimpleNamespace as NS

from plain import Block, load

bpy, bpy.props, bpy.types = (types.ModuleType(n) for n in ('bpy', 'bpy.props', 'bpy.types'))
bpy.props.__getattr__ = lambda name: lambda **kw: NS(function=name, keywords=kw)
bpy.types.__getattr__ = lambda name: type(name, (), {})
bpy.path = NS(abspath=lambda path, library=None: path.replace('//', 'C:/scene/'))
bpy.app = types.ModuleType('bpy.app')
bpy.app.handlers = types.ModuleType('bpy.app.handlers')
bpy.app.handlers.persistent = lambda fn: fn
sys.modules.update({'bpy': bpy, 'bpy.app': bpy.app, 'bpy.app.handlers': bpy.app.handlers})
objects, = load('objects')


def with_defaults(group, **kw):
    defaults = {k: p.keywords.get('default') for k, p in group.__annotations__.items()}
    return NS(**{**defaults, **kw})


# --- Ignore Shadows From ---
def geometry(name, address, collection=None):
    ob = Block(name, address, type='MESH', moonray=NS(ignore_shadows_from=collection))
    ob.original = ob
    return ob


a, b, c = (geometry(n, i) for i, n in enumerate('abc', 1))
lamp = Block('lamp', 9, type='LIGHT')
lamp.original = lamp
one, two = NS(as_pointer=lambda: 0x10, all_objects=[a, b]), NS(as_pointer=lambda: 0x20, all_objects=[b])
none = {'shadow_receiver_label': '', 'shadow_exclusion_mappings': ''}
assert objects.shadow_exclusions([a, b, c, lamp]) == {1: none, 2: none, 3: none, 9: none}
c.moonray.ignore_shadows_from, a.moonray.ignore_shadows_from = one, two
L1, L2 = f'{0x10:016X}', f'{0x20:016X}'
out = objects.shadow_exclusions([a, b, c, lamp])
assert out[1] == {'shadow_receiver_label': L2, 'shadow_exclusion_mappings': f'*:{L1}'}, out
assert out[2] == {'shadow_receiver_label': '', 'shadow_exclusion_mappings': f'*:{L1},{L2}'}, out
assert out[3] == {'shadow_receiver_label': L1, 'shadow_exclusion_mappings': ''}, out


# --- volume filters ---
class Matrix:
    def __getitem__(self, r):
        return [float(r == c) for c in range(4)]


grids = NS(load=lambda: True, frame_filepath='//smoke_0007.vdb')
smoke = NS(type='VOLUME', data=NS(grids=grids, library=None), matrix_world=Matrix(), hide_render=False)
smoke.evaluated_get = lambda depsgraph: smoke
ob = NS(name='lamp', type='LIGHT', matrix_world=Matrix(), data=NS(library=None))
f = with_defaults(objects.MoonRayLightFilter, type='VOLUME', target=smoke, vdb_file='', color=(0, 0, 0))
got = objects._filter(ob, f, None)
assert got['type'] == 'VdbLightFilter' and got['params']['vdb_map'] == 'C:/scene/smoke_0007.vdb', got
ramp = lambda: [objects._filter(ob, f, None)['params'][f'density_remap_{k}']['v'] for k in ('inputs', 'outputs')]
assert ramp() == [[0.0, 1.0], [0.0, 1.0]]
f.invert, f.density, f.density_max = True, 0.75, 10.0
assert ramp() == [[0.0, 10.0], [1.0, 0.25]]
f.density_min = 20.0  # above the maximum: still increasing
assert ramp()[0][0] < ramp()[0][1]
grids.frame_filepath = ''  # a sequence without this frame, or a volume that only exists in memory
assert objects._filter(ob, f, None) is None
f.target, f.vdb_file = None, '//own.vdb'
assert objects._filter(ob, f, None)['params']['vdb_map'] == 'C:/scene/own.vdb'


# --- Clear Radius ---
def light_params(light_type, angle=0.0, **kw):
    s = with_defaults(objects.MoonRayLightSettings, texture=None, two_sided=False, ray_termination=False, **kw)
    visible = {f'visible_{k}': True for k in ('camera', 'diffuse', 'glossy', 'transmission')}
    return objects._light_params(NS(name='lamp', data=NS(type=light_type, moonray=s, diffuse_factor=1,
                                                         specular_factor=1, energy=2.0, angle=angle, normalize=True),
                                     **visible))


assert not any('clear' in k or 'presence' in k for k in light_params('POINT'))
p = light_params('POINT', clear_radius=2.0)
assert p['clear_radius'] == 2.0 and 'presence_shadows' not in p  # transparent shadows stay
assert light_params('POINT', clear_radius_falloff=1.0)['presence_shadows'] == 'force off'
assert 'clear_radius' not in light_params('SUN', clear_radius=2.0)  # DistantLight has none

# --- a sun: its strength is an irradiance, MoonRay's normalized lights give pi; the whole angle
p = light_params('SUN', angle=math.pi / 2)
assert abs(p['intensity'] * math.pi - 2) < 1e-6 and abs(p['angular_extent'] - 90) < 1e-6, p

print('LIGHTS_OK')
