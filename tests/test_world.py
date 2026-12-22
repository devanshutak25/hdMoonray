# Worlds (dcc/blender/moonray_hydra/world.py) and computed skies (sky.py) without Blender: numpy and stand-ins.
#   python tests/test_world.py
import json
import math
import sys
import tempfile
import types
from pathlib import Path
from types import SimpleNamespace as NS

import numpy as np

from plain import load

ROOT = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / 'dcc/blender')
bpy, bpy.app = types.ModuleType('bpy'), types.ModuleType('bpy.app')
bpy.types = types.ModuleType('bpy.types')
bpy.types.__getattr__ = lambda name: type(name, (), {})  # nodes.py only derives from them
bpy.app.handlers = types.ModuleType('bpy.app.handlers')
bpy.app.handlers.persistent = lambda fn: fn

REC709 = np.array([[3.2404542, -1.5371385, -0.4985314], [-0.9692660, 1.8760108, 0.0415560],
                   [0.0556434, -0.2040259, 1.0572252]])  # XYZ (D65) to linear Rec.709


class Vector(tuple):
    x, y, z = (property(lambda self, i=i: self[i]) for i in range(3))

    def normalized(self):
        return Vector(c / math.hypot(*self) for c in self)


class Color(tuple):
    def from_xyz_d65_to_scene_linear(self):
        return Color(map(float, REC709 @ self))


mathutils = types.ModuleType('mathutils')
mathutils.Vector, mathutils.Color = Vector, Color
sys.modules.update({'bpy': bpy, 'bpy.app': bpy.app, 'bpy.app.handlers': bpy.app.handlers, 'mathutils': mathutils})
sky, world, host = load('sky', 'world', 'host', addon_parent=ROOT)
TO_RGB = tuple(map(tuple, REC709.tolist()))
UP = 0.6  # a sun elevation, radians
SKIES = (  # (multiple scattering, degrees of the sun, colours at four heights)
    (False, 0, ((0.2076, 0.2689, 0.3382), (0.5997, 0.6869, 0.6792),
              (1.07, 0.6408, 0.1765), (0.01108, 0.002273, 0))),
    (False, 20, ((0.6558, 1.072, 1.846), (2.111, 3.32, 5.025),
               (5.893, 7.452, 7.181), (1.868, 1.807, 1.284))),
    (False, 80, ((1.344, 1.959, 3.394), (1.643, 2.538, 4.144),
               (3.897, 4.999, 5.459), (1.41, 1.405, 1.178))),
    (True, 0, ((0.247, 0.3014, 0.5034), (0.7571, 0.7713, 0.9683),
             (1.719, 0.9526, 0.6681), (0.00728, 0.0117, 0.04074))),
    (True, 20, ((0.8103, 1.682, 3.513), (2.525, 4.849, 8.572),
              (8.407, 12.06, 13.97), (0.2312, 0.3867, 0.6844))),
    (True, 80, ((1.736, 3.379, 6.689), (2.972, 5.62, 10.2),
              (8.959, 13.09, 16.63), (0.4025, 0.6064, 1.057))))


# --- the sky image ------------------------------------------------------------------------------------------
def render(elevation=UP, rotation=0.0, altitude=0.0, density=(1.0, 1.0, 1.0), disc=None, multiple=False, hosek=None):
    sun = (math.sin(rotation) * math.cos(elevation), math.cos(rotation) * math.cos(elevation), math.sin(elevation))
    image = sky.render(sun, TO_RGB, altitude, density, disc, multiple, hosek)
    assert image.shape == (512, 1024, 3) and image.dtype == np.float32 and np.isfinite(image).all()
    assert (image >= 0).all()
    return image


def brightest(image):
    row, col = np.unravel_index(np.argmax(image.sum(2)), image.shape[:2])
    return math.pi / 2 - (row + 0.5) * math.pi / 512, math.pi - (col + 0.5) * math.pi / 512  # elevation, atan2(y, x)


def irradiance(image):
    rows = np.cos(math.pi / 2 - (np.arange(512) + 0.5) * math.pi / 512)
    return (image * rows[:, None, None]).sum((0, 1)) * (math.pi / 512) ** 2


assert 1.7 < sky.SUN.max() < 1.9 and 1.2e-5 < np.interp(550, sky.NM, sky.RAYLEIGH) < 1.3e-5
plain = render()
r, g, b = plain[40, 0]  # far from the sun, high up
assert b > g > r > 0, (r, g, b)
assert 0 < plain[270].max() < 0.5 * plain[255].max() and plain[340:].max() == 0  # fades out below the horizon

# Cycles' values (5.3, altitude 100 m, no disc): 55, 20 and 5 degrees up, opposite the sun, and 5 below the horizon
for multiple, up, wanted in SKIES:
    image = render(math.radians(up), altitude=100.0, multiple=multiple)
    got = np.array([image[round((90 - e) / 180 * 512 - 0.5), 767] for e in (55, 20, 5, -5)])
    assert np.allclose(got, wanted, rtol=0.12, atol=0.01 * np.max(wanted)), (multiple, up, got, wanted)

# The sun: Cycles' direction, and all its light whatever the disc's size (the horizon doesn't cut it here).
light = []
for size in (0.0, 0.00951, 0.05, 0.3):
    image = render(disc=(size, 1.0))
    if size <= 0.05:
        elevation, phi = brightest(image)
        assert abs(elevation - UP) < 0.01 and abs(phi - math.pi / 2) < 0.01, (size, elevation, phi)  # rotation 0: +Y
    light.append(irradiance(image) - irradiance(plain))
assert np.allclose(light, light[1], rtol=0.05), light
assert np.allclose(irradiance(render(disc=(0.00951, 3.0))) - irradiance(plain), 3 * light[1], rtol=0.01)
elevation, phi = brightest(render(rotation=math.pi / 2, disc=(0.01, 1.0)))
assert abs(phi) < 0.01, phi  # turns to +X
low = irradiance(render(0.03, disc=(0.00951, 1.0))) - irradiance(render(0.03))
assert low[0] * light[1][2] > 2 * light[1][0] * low[2] and low.sum() < light[1].sum(), (low, light[1])  # red at dusk
below = render(-0.2, disc=(0.00951, 1.0))
assert np.array_equal(below, render(-0.2)) and below.max() < plain.max()  # under the horizon

# Density, altitude, and Hosek / Wilkie's horizon
assert render(density=(2.0, 1.0, 1.0))[40, 0, 2] > plain[40, 0, 2]
assert render(density=(0.0, 0.0, 0.0)).max() == 0
assert render(altitude=20000.0)[40].mean() < plain[40].mean()
hazy = render(density=(1.0, sky.haze(3.0), 1.0), multiple=True, hosek=0.3)
assert np.allclose(hazy[256:], hazy[256], rtol=0.02) and hazy[300].min() > 0
assert render(multiple=True, hosek=1.0)[40].mean() > render(multiple=True, hosek=0.0)[40].mean() > 0

with tempfile.TemporaryDirectory() as tmp:
    sky.images.CACHE = Path(tmp) / 'new'
    try:
        import OpenImageIO as oiio
    except ImportError:
        print("no OpenImageIO: sky files not checked")
    else:
        args = ((0.0, math.cos(UP), math.sin(UP)), TO_RGB)
        path = sky.image_file(*args, disc=(0.00951, 1.0))
        assert path == sky.image_file(*args, disc=(0.00951, 1.0)) != sky.image_file(*args)
        assert oiio.ImageBuf(path).get_pixels(oiio.FLOAT).max() > 65504  # more than half floats hold


# --- worlds -------------------------------------------------------------------------------------------------
class Sockets(list):
    def __getitem__(self, key):
        return next(s for s in self if s.name == key) if isinstance(key, str) else super().__getitem__(key)

    def __contains__(self, key):
        return any(s.name == key for s in self)


def node(idname, outputs=('Color',), props=None, **inputs):
    def socket(name, value):
        kind = 'SHADER' if value is None else 'RGBA' if isinstance(value, tuple) else 'VALUE'
        s = NS(name=name, identifier=name, type=kind, enabled=True, hide_value=False, is_linked=False, links=[])
        if value is not None:
            s.default_value = value
        return s
    return NS(bl_idname=idname, name=idname, mute=False, inputs=Sockets(socket(k, v) for k, v in inputs.items()),
              outputs=Sockets(socket(k, 0.0) for k in outputs), **(props or {}))


def link(source, target, name):
    s = target.inputs[name]
    s.is_linked, s.links = True, [NS(from_node=source, from_socket=source.outputs[0], is_valid=True, is_muted=False)]


def overrides(surface=None, volume=None):
    out = node('ShaderNodeOutputWorld', Surface=None, Volume=None)
    if surface:
        link(surface, out, 'Surface')
    if volume:
        link(volume, out, 'Volume')
    w = NS(name='W', use_nodes=True, node_tree=NS(get_output_node=lambda engine: out))
    result = world.world_overrides(NS(scene_eval=NS(world=w)))
    json.dumps(result)
    return result


asked = []
sky.image_file = lambda sun, to_rgb, *args, **kw: asked.append((sun, args, kw)) or 'C:/sky.exr'


def sky_world(kind, strength=0.5):
    n = node('ShaderNodeTexSky', Vector=(0.0, 0.0, 0.0), props=dict(
        sky_type=kind, sun_direction=(0.0, 3.0, 4.0), turbidity=2.2, ground_albedo=0.3, sun_disc=True, sun_size=0.01,
        sun_intensity=2.0, sun_elevation=UP, sun_rotation=math.pi / 2, altitude=100.0, air_density=1.0,
        aerosol_density=2.0, ozone_density=3.0))
    n.inputs['Vector'].hide_value = True
    background = node('ShaderNodeBackground', Color=(0.0, 0.0, 0.0, 1.0), Strength=strength)
    link(n, background, 'Color')
    return n, background


for kind in ('SINGLE_SCATTERING', 'MULTIPLE_SCATTERING', 'HOSEK_WILKIE'):
    _, background = sky_world(kind)
    light = overrides(background)['light'][host.WORLD]
    assert light['params']['texture'] == {'asset': 'C:/sky.exr'} and light['params']['intensity'] == 0.5
    assert light['xform'] == world.BLENDER_DOME_XFORM and 'map' not in light
    sun, args, kw = asked.pop()
    if kind == 'HOSEK_WILKIE':
        assert np.allclose(sun, (0, 0.6, 0.8)) and kw['multiple'] and kw['hosek'] == 0.3, (sun, kw)
    else:
        assert np.allclose(sun, (math.cos(UP), 0, math.sin(UP))), sun
        assert args == (100.0, (1.0, 2.0, 3.0), (0.01, 2.0), kind == 'MULTIPLE_SCATTERING'), args
n, background = sky_world('SINGLE_SCATTERING')
n.sun_disc = False
overrides(background)
assert asked.pop()[1][2] is None
# With other nodes: an ImageMap of the same file on the procedural dome
n, background = sky_world('SINGLE_SCATTERING')
gain = node('ShaderNodeGamma', Color=(1.0, 1.0, 1.0, 1.0), Gamma=2.0)
link(n, gain, 'Color')
link(gain, background, 'Color')
light = overrides(background)['light'][host.WORLD]
image = next(x for x in light['map']['nodes'] if x['type'] == 'ImageMap')
assert image['params']['texture'] == {'asset': 'C:/sky.exr'} and light['params']['texture'] == ''


# Muted nodes: Cycles passes on their first input of the output's type. Without one there is no shader, or the socket
# they were linked to keeps its own value
def lit(surface):
    return overrides(surface)['light'][host.WORLD]


background = node('ShaderNodeBackground', Color=(0.1, 0.2, 0.3, 1.0), Strength=2.0)
assert lit(background)['params']['intensity'] == 2.0
behind = node('ShaderNodeMixShader', Fac=0.5, Shader=None, Shader_001=None)
link(background, behind, 'Shader')
behind.mute = True
assert lit(behind)['params']['color'] == [0.1, 0.2, 0.3] and lit(behind)['params']['intensity'] == 2.0
images_texture, world.images.texture = world.images.texture, lambda image, warn: {'asset': 'C:/hdri.exr'}
env = node('ShaderNodeTexEnvironment', Vector=(0.0, 0.0, 0.0), props=dict(projection='EQUIRECTANGULAR', image=None))
env.inputs['Vector'].hide_value, env.inputs['Vector'].type = True, 'VECTOR'
env.outputs[0].type = 'RGBA'
link(env, background, 'Color')
assert lit(background)['params']['texture'] == {'asset': 'C:/hdri.exr'}
env.mute = True
params = lit(background)['params']
assert params['texture'] == '' and np.allclose(params['color'], (0.2, 0.4, 0.6)) and params['intensity'] == 1, params
env.mute = False
turn = node('ShaderNodeMapping', Vector=(0.0, 0.0, 0.0), Location=(0.0,) * 3, Rotation=(0.0, 0.0, 1.0), Scale=(1.0,) * 3,
            props=dict(vector_type='POINT'))
link(turn, env, 'Vector')
assert 'map' not in lit(background)
turn.mute = True  # Blender's export would still turn the dome
world.images.image_map = lambda image, warn: {'texture': {'asset': 'C:/hdri.exr'}}
assert 'ND_rotate3d_vector3' not in str(lit(background)['map'])
world.images.texture = images_texture
background.mute = True
assert lit(background)['params'] == {'intensity': 0.0}


# --- fog ----------------------------------------------------------------------------------------------------
def fog(n):
    render = overrides(volume=n)['render']
    if not render:
        return None
    root, = json.loads(render['world:volume'])['volume']['nodes']
    assert root['type'] == 'BaseVolume'
    return root['params']


def near(params, extinction, albedo):
    got = np.multiply(params['attenuation_color'], params['attenuation_intensity'])
    return np.allclose(got, extinction) and np.allclose(params['diffuse_color'], albedo)


SHADER = ('Volume',)
grey = (0.5, 0.25, 0.0, 1.0)
assert fog(None) is None
p = fog(node('ShaderNodeVolumeScatter', SHADER, dict(phase='HENYEY_GREENSTEIN'), Color=grey, Density=0.1,
             Anisotropy=0.3))
assert near(p, (0.05, 0.025, 0), (1, 1, 0)) and abs(p['anisotropy'] - 0.3) < 1e-6, p
p = fog(node('ShaderNodeVolumeScatter', SHADER, dict(phase='RAYLEIGH'), Color=grey, Density=0.1, Anisotropy=0.3))
assert p['anisotropy'] == 0
p = fog(node('ShaderNodeVolumeAbsorption', SHADER, Color=grey, Density=0.1))
assert near(p, (0.05, 0.075, 0.1), (0, 0, 0)), p


def principled(**kw):
    return node('ShaderNodeVolumePrincipled', SHADER, **{
        'Color': grey, 'Density': 0.1, 'Anisotropy': 0.0, 'Absorption Color': (0.0, 0.0, 0.25, 1.0),
        'Emission Strength': 0.0, 'Emission Color': (1.0, 0.5, 0.0, 1.0), 'Blackbody Intensity': 0.0,
        'Blackbody Tint': (1.0, 1.0, 1.0, 1.0), 'Temperature': 1000.0, **kw})


p = fog(principled())
assert near(p, (0.1, 0.1, 0.05), (0.5, 0.25, 0)) and p['emission_color'] == [0, 0, 0], p
assert fog(principled(**{'Emission Strength': 2.0}))['emission_color'] == [2, 1, 0]
assert fog(principled(**{'Blackbody Intensity': 1.0}))['emission_color'][0] > 0
assert fog(principled(Density=0.0)) is None and fog(principled(Density=-1.0)) is None
p = fog(node('ShaderNodeVolumeCoefficients', SHADER, dict(phase='HENYEY_GREENSTEIN'), Anisotropy=0.0, **{
    'Scatter Coefficients': (1.0, 1.0, 1.0), 'Absorption Coefficients': (1.0, 0.0, 3.0),
    'Emission Coefficients': (0.0, 0.0, 0.0)}))
assert near(p, (2, 1, 4), (0.5, 1, 0.25)), p
muted = principled()
muted.mute = True
assert fog(muted) is None and fog(node('ShaderNodeEmission', SHADER)) is None
textured = principled()
link(n, textured, 'Density')  # any node that isn't a constant
assert fog(textured) is None
textured = node('ShaderNodeVolumeScatter', SHADER, dict(phase='HENYEY_GREENSTEIN'), Color=grey, Density=0.1,
                Anisotropy=0.3)
link(node('ShaderNodeRGBCurve'), textured, 'Anisotropy')
textured.inputs['Anisotropy'].links[0].from_node.bl_idname = 'ShaderNodeObjectInfo'  # Random: never a constant
textured.inputs['Anisotropy'].links[0].from_socket.identifier = 'Random'
p = fog(textured)
assert near(p, (0.05, 0.025, 0), (1, 1, 0)) and p['anisotropy'] == 0, p
glowing = node('ShaderNodeVolumeCoefficients', SHADER, dict(phase='HENYEY_GREENSTEIN'), Anisotropy=0.0, **{
    'Scatter Coefficients': (1e-7, 0.0, 0.0), 'Absorption Coefficients': (0.0, 0.0, 0.0),
    'Emission Coefficients': (1.0, 0.0, 0.0)})
assert near(fog(glowing), (1e-7, 0, 0), (1, 0, 0))  # however thin
glowing.inputs['Scatter Coefficients'].default_value = (0.0, 0.0, 0.0)
assert fog(glowing) is None
print('ok')
