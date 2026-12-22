# Maya's and Arnold's lights (dcc/maya/scripts/moonray_lights.py) without Maya or USD:
#   python tests/test_maya_lights.py
import math
import sys
from types import SimpleNamespace as NS

from plain_maya import CLASSES, WHITE, Plug, Scene, Textures, warned

import moonray_lights

sys.modules['pxr'] = NS(UsdLux=NS(BlackbodyTemperatureAsRgb=lambda kelvin: (2.0, 1.0, -0.5)))
FILE = dict(kind='file', fileTextureName='sky.exr', colorSpace='ACEScg')


def light(kind, warnings=(), texture=None, textures=None, color_value=WHITE, **attributes):
    """(schema, attributes) of a light, with a file node of these attributes on its color. color_value: what Maya then
    gives for the light's color."""
    nodes = dict(lamp=dict(kind=kind, **attributes))
    if texture is not None:
        nodes = dict(lamp=dict(nodes['lamp'], color=Plug('map', 'outColor')), map={**FILE, **texture})
    scene = Scene(**nodes)
    if texture is not None:
        get = scene.get
        scene.get = lambda node, name, default=None: color_value if (node, name) == ('lamp', 'color') else get(
            node, name, default)
    schema, values = moonray_lights.light(scene, textures or Textures(), 'lamp')
    warned(scene, *warnings)
    for name in values:  # the lights share these; the rest is UsdLux
        prefix, _, attribute = name.partition(':')
        assert prefix == 'inputs' or prefix == 'moonray' and attribute in {'class', *CLASSES['EnvLight']}, name
    return schema, values


def close(a, b):
    a, b = (v if isinstance(v, tuple) else (v,) for v in (a, b))
    return len(a) == len(b) and all(x == y or abs(x - y) < 1e-6 for x, y in zip(a, b))


def has(values, **expected):
    for name, value in expected.items():
        assert close(values['inputs:' + name], value), (name, values['inputs:' + name], value)


# --- every type, new: schema, inputs, and whether the camera sees it ---
for kind, schema, intensity, visible, inputs in (
        ('directionalLight', 'DistantLight', 1.0, 0, {'angle': 0.0}),
        ('pointLight', 'SphereLight', 4.0, 0, {'radius': 0.0}),
        ('spotLight', 'SphereLight', 4.0, 0, {'radius': 0.0, 'shaping:cone:angle': 20.0, 'shaping:cone:softness': 0.0}),
        ('areaLight', 'RectLight', 1.0, 0, {'width': 2.0, 'height': 2.0}),
        ('aiAreaLight', 'RectLight', 1.0, 0, {'width': 2.0, 'height': 2.0}),
        ('aiSkyDomeLight', 'DomeLight', 1.0, 1, {}),
        ('aiMeshLight', 'RectLight', 1.0, 0, {})):
    got, values = light(kind)
    inputs = dict(inputs, intensity=intensity, normalize=True, color=WHITE)
    more = {'spotLight': ['moonray:texture', 'moonray:texture_filter'], 'aiMeshLight': ['moonray:class']}.get(kind, ())
    assert got == schema and values.keys() == {'moonray:visible_in_camera', *more, *('inputs:' + n for n in inputs)}
    has(values, **inputs)
    assert values['moonray:visible_in_camera'] == visible
    has(light(kind, intensity=2.0, aiExposure=3.0, color=(1.0, 0.5, 0.0))[1], intensity=16 * intensity,
        color=(1.0, 0.5, 0.0))
    has(light(kind, aiUseColorTemperature=True)[1], color=(1.0, 0.5, 0.0))  # instead of the color
    assert light(kind, aiAov='key 1')[1]['moonray:label'] == 'key_1'  # Arnold's light group
assert moonray_lights.LIGHTS.keys() == {'directionalLight', 'pointLight', 'spotLight', 'areaLight', 'aiAreaLight',
                                        'aiSkyDomeLight', 'aiMeshLight'}
# Not normalized: a light without a size would give none
has(light('pointLight', aiNormalize=False)[1], normalize=True, intensity=4.0)
has(light('pointLight', aiNormalize=False, aiRadius=0.5)[1], normalize=False, intensity=1.0, radius=0.5)
has(light('directionalLight', aiNormalize=False)[1], normalize=True)
has(light('areaLight', aiNormalize=False)[1], normalize=False)
assert light('aiSkyDomeLight', camera=0.0)[1]['moonray:visible_in_camera'] == 0
assert light('areaLight', aiCamera=1.0)[1]['moonray:visible_in_camera'] == 1

assert light('aiMeshLight', lightVisible=True)[1]['moonray:visible_in_camera'] == 1

# --- spot cones: Maya's penumbra is outside the cone, or inside if negative ---
for penumbra, angle, softness in ((10.0, 30.0, 1 / 3), (-10.0, 20.0, 0.5), (80.0, 85.0, 1 - 40 / 170)):
    values = light('spotLight', penumbraAngle=penumbra)[1]
    has(values, **{'shaping:cone:angle': angle, 'shaping:cone:softness': softness})
textures = Textures()
assert light('spotLight', textures=textures, coneAngle=90.0)[1]['moonray:texture'] == 'spot.tx'
rows, = textures.images.values()
assert len(rows) == len(rows[0]) == 256
assert close(rows[127][127], (math.sqrt(1 + 2 / 256 ** 2),) * 3)  # 1 / cosine: 1 in the middle, more in the corners
assert close(rows[0][0], (math.sqrt(1 + 2 * (255 / 256) ** 2),) * 3)

# --- textures ---
for kind in ('areaLight', 'aiAreaLight', 'aiSkyDomeLight'):
    textures = Textures()
    values = light(kind, texture={}, textures=textures, intensity=2.0)[1]
    assert values['inputs:texture:file'] == 'sky.exr.tx' and textures.paths == [('sky.exr', 'ACEScg', None)]
    has(values, color=WHITE, intensity=2.0)
    # The file node's gain and exposure go into the color
    values = light(kind, texture=dict(colorGain=(0.5, 1.0, 2.0), exposure=2.0), intensity=2.0)[1]
    has(values, color=(2.0, 4.0, 8.0), intensity=2.0)
    has(light(kind, texture=dict(exposure=1.0), aiUseColorTemperature=True)[1], color=(2.0, 1.0, 0.0))
    # What the light can't do has a warning, which names it
    for name, value in dict(colorOffset=(0.1, 0.0, 0.0), invert=True, repeatUV=(2.0, 1.0), offset=(0.5, 0.0),
                            translateFrame=(0.1, 0.0), rotateFrame=90.0, rotateUV=90.0, coverage=(0.5, 1.0),
                            mirrorU=True, mirrorV=True, stagger=True).items():
        assert 'inputs:texture:file' in light(kind, texture={name: value}, warnings=[name])[1]
    light(kind, texture=dict(invert=True, offset=(0.5, 0.0)), warnings=['invert, offset'])
    # UDIM tiles: one color
    udim = dict(uvTilingMode=3, computedFileTextureNamePattern='sky.<UDIM>.exr')
    values = light(kind, texture=udim, warnings=['UDIM'], color_value=(0.0, 0.0, 0.0))[1]
    assert 'inputs:texture:file' not in values
    has(values, color=WHITE)
    values = light(kind, texture=dict(kind='aiImage', filename='sky.exr', multiply=(0.5, 1.0, 1.0), sflip=True),
                   warnings=['repeatUV, offset'])[1]
    assert values['inputs:texture:file'] == 'sky.exr.tx'
    has(values, color=(0.5, 1.0, 1.0))
for kind in ('directionalLight', 'pointLight', 'spotLight', 'aiMeshLight'):
    values = light(kind, texture={}, warnings=['textures are not supported'], color_value=(0.0, 0.0, 0.0))[1]
    assert 'inputs:texture:file' not in values
    has(values, color=WHITE)

# --- the sky's projection: MoonRay's is lat-long, Maya's 2 ---
for projection, name in ((0, 'mirrored ball'), (1, 'angular')):
    light('aiSkyDomeLight', texture={}, format=projection, warnings=[name])
    light('aiSkyDomeLight', format=projection)  # one color: nothing to project

print('MAYA_LIGHTS_OK')
