# Maya's shaders and textures (dcc/maya/scripts/moonray_materials.py) without Maya:
#   python tests/test_maya_materials.py
import json
import math
import re

from plain_maya import CLASSES, WHITE, Plug, Scene, Textures, warned

import moonray_materials

RED = Plug('red', 'outColor')


def close(a, b):
    if isinstance(a, dict) and isinstance(b, dict):
        assert a.keys() == b.keys(), (a, b)
        for key in a:
            close(a[key], b[key])
    elif isinstance(a, (tuple, list)) and isinstance(b, (tuple, list)):
        assert len(a) == len(b), (a, b)
        for x, y in zip(a, b):
            close(x, y)
    elif isinstance(a, float) or isinstance(b, float):
        assert abs(a - b) < 1e-6, (a, b)
    else:
        assert a == b, (a, b)


def tree(network):
    """The last node with its inputs, connected nodes in place: (class, inputs). MoonRay must have each of them."""
    nodes = {n['path']: (n['type'], dict(n['params'])) for n in network['nodes']}
    assert len(nodes) == len(network['nodes'])
    for source, output, target, name in network['connections']:
        assert output == 'out' and name not in nodes[target][1]
        nodes[target][1][name] = nodes[source]
    for kind, inputs in nodes.values():
        assert not inputs.keys() - CLASSES[kind], (kind, inputs.keys() - CLASSES[kind])
    return nodes[network['nodes'][-1]['path']]


def translate(kind, textures=None, uv_sets={}, displacement=None, nodes={}, warnings=(), **attributes):
    """The networks of a shader, as trees by terminal. Texture nodes: red, a file, and those given."""
    scene = Scene(shader=dict(kind=kind, **attributes), red=dict(kind='file', fileTextureName='red.png'),
                  group=dict(kind='shadingEngine', displacementShader=displacement), **nodes)
    terminals = moonray_materials.material(scene, textures or Textures(), uv_sets, '/mtl', 'shader', 'group')
    json.dumps(terminals)  # how they get to Hydra
    warned(scene, *warnings)
    return terminals and {name: tree(network) for name, network in terminals.items()}


def surface(kind, **kw):
    name, inputs = translate(kind, **kw)['surface']
    assert name == 'DwaBaseMaterial'
    return inputs


def image(path='red.png', **inputs):
    return 'ImageMap', dict(texture={'asset': path + '.tx'}, gamma=0, alpha_only=False, **inputs)


def has(inputs, **expected):
    close({k: inputs.get(k) for k in expected}, expected)


# --- standardSurface, aiStandardSurface, openPBR ---
plain = dict(albedo=(0.8,) * 3, metallic=0.0, metallic_color=(0.8,) * 3, metallic_edge_color=WHITE, specular=1.0,
             roughness=0.2, refractive_index=1.5, anisotropy=0.0, diffuse_roughness=0.0, presence=1.0,
             thin_geometry=False)
lobes = dict(
    transmission=(dict(transmission=0.5, transmissionColor=(1.0, 0.5, 0.2)),
                  dict(transmission=0.5, transmission_color=(1.0, 0.5, 0.2))),
    coat=(dict(coat=0.5), dict(show_clearcoat=True, clearcoat=0.5, clearcoat_roughness=0.1,
                               clearcoat_refractive_index=1.5)),
    sheen=(dict(sheen=0.5, sheenColor=(1.0, 0.0, 0.0)),
           dict(show_fuzz=True, fuzz=0.1, fuzz_albedo=(1.0, 0.0, 0.0), fuzz_roughness=0.3)),
    emission=(dict(emission=2.0, emissionColor=(1.0, 0.5, 0.0)), dict(show_emission=True, emission=(2.0, 1.0, 0.0))))
for kind in ('standardSurface', 'aiStandardSurface'):
    close(surface(kind), plain)
    for attributes, expected in lobes.values():
        close(surface(kind, **attributes), {**plain, **expected})
    has(surface(kind, base=0.5, baseColor=(1.0, 0.5, 0.0), opacity=(0.0, 0.5, 1.0), thinWalled=True, metalness=1.0,
                specularIOR=1.3, specularAnisotropy=0.4, diffuseRoughness=0.6),
        albedo=(0.5, 0.25, 0.0), metallic_color=(0.5, 0.25, 0.0), presence=0.5, thin_geometry=True, metallic=1.0,
        refractive_index=1.3, anisotropy=0.4, diffuse_roughness=0.6)
    has(surface(kind, coat=1.0, coatColor=(1.0, 0.5, 0.5)), clearcoat_attenuation_color=(1.0, 0.5, 0.5),
        clearcoat_thickness=0.5)
    has(surface(kind, subsurface=0.5, subsurfaceColor=(1.0, 0.0, 0.0), subsurfaceRadius=(2.0, 1.0, 0.0),
                subsurfaceScale=0.1),
        albedo=('ND_mix_color3', dict(bg=(0.8,) * 3, fg=(1.0, 0.0, 0.0), mix=0.5)), bssrdf=2,
        scattering_color=(1.0, 0.5, 0.0), scattering_radius=0.1)

close(surface('openPBRSurface'), {**plain, 'roughness': 0.3})
has(surface('openPBRSurface', subsurfaceWeight=0.5, subsurfaceRadius=0.1), scattering_color=(1.0, 0.5, 0.25),
    scattering_radius=0.05)  # the radius is the number and its scale the color, the other way around
has(surface('openPBRSurface', coatWeight=1.0, fuzzWeight=0.5, emissionLuminance=1000.0, transmissionWeight=0.5,
            geometryOpacity=0.5, geometryThinWalled=True, baseMetalness=0.7),
    clearcoat=1.0, clearcoat_refractive_index=1.6, fuzz=0.1, emission=WHITE, transmission=0.5, presence=0.5,
    thin_geometry=True, metallic=0.7)

# Metal has all its weight whatever the specular is: MoonRay's is specular * metallic. Not in openPBR
for kind in ('standardSurface', 'aiStandardSurface'):
    has(surface(kind, metalness=1.0, specular=0.0), specular=1.0, metallic=1.0, metallic_edge_color=(0.0,) * 3)
    has(surface(kind, metalness=0.5, specular=0.8), specular=0.8, metallic=0.625, metallic_edge_color=(0.8,) * 3)
    has(surface(kind, metalness=0.5, specular=0.2), specular=0.5, metallic=0.9999)  # 1 would have no diffuse part
    has(surface(kind, metalness=0.0, specular=0.2), specular=0.2, metallic=0.0)
    inputs = surface(kind, metalness=RED, specular=0.2)
    weight = 'ND_max_color3', dict(in1=(0.2,) * 3, in2=image())
    has(inputs, specular=weight, metallic=('ND_divide_color3', dict(in1=image(), in2=('ND_max_color3', dict(
        in1=('ND_min_color3', dict(in1=weight, in2=WHITE)), in2=(1e-6,) * 3)))))
has(surface('openPBRSurface', baseMetalness=1.0, specularWeight=0.5), specular=0.5, metallic=1.0,
    metallic_edge_color=WHITE)

# A texture on every input that takes one: MoonRay has all the attributes (in tree()).
for kind, names in (('standardSurface', moonray_materials.STANDARD), ('openPBRSurface', moonray_materials.OPENPBR)):
    constant = 'ior', 'coat_ior', 'thin', 'radius', 'radius_scale'
    inputs = surface(kind, **{maya: RED for key, maya in names.items() if key not in constant})
    assert all(isinstance(inputs[k], tuple) and inputs[k][0] in CLASSES for k in (
        'albedo', 'metallic', 'specular', 'roughness', 'transmission', 'clearcoat', 'clearcoat_attenuation_color',
        'fuzz', 'emission', 'presence', 'scattering_radius')), inputs

# --- lambert, blinn, phong, phongE, surfaceShader ---
legacy = dict(albedo=(0.4,) * 3, specular=0.0, presence=1.0)
close(surface('lambert'), legacy)
close(surface('blinn'), {**legacy, 'specular': 0.5, 'roughness': 0.3})
close(surface('phong'), {**legacy, 'specular': 0.5, 'roughness': math.sqrt(2 / 22)})
close(surface('phongE'), {**legacy, 'specular': 0.5, 'roughness': 0.5})
has(surface('phong', cosinePower=0.0), roughness=1.0)
has(surface('blinn', color=(1.0, 0.5, 0.0), diffuse=0.5, transparency=(0.5,) * 3, specularColor=(0.9, 0.0, 0.0),
            incandescence=(0.1, 0.0, 0.0)),
    albedo=(0.5, 0.25, 0.0), presence=0.5, specular=0.3, show_emission=True, emission=(0.1, 0.0, 0.0))
close(surface('surfaceShader', outColor=(3.0, 0.0, 0.0)),
      dict(show_diffuse=False, show_specular=False, show_emission=True, emission=(3.0, 0.0, 0.0), presence=1.0))
assert translate('aiFlat') is None


# --- file textures ---
def textured(attribute='color', output='outColor', warnings=(), textures=None, uv_sets={}, **file):
    """What a file texture gives a surfaceShader's color (color) or transparency."""
    nodes = {'map': dict(kind='file', **{'fileTextureName': 'map.png', **file})}
    name = {'color': 'outColor', 'transparency': 'outTransparency'}[attribute]
    inputs = surface('surfaceShader', nodes=nodes, warnings=warnings, textures=textures, uv_sets=uv_sets,
                     **{name: Plug('map', output)})
    return inputs['emission' if attribute == 'color' else 'presence']


def multiply(a, b):
    return 'ND_multiply_color3', dict(in1=a, in2=b)


def subtract(a):
    return 'ND_subtract_color3', dict(in1=WHITE, in2=a)


textures = Textures()
close(textured(textures=textures, colorSpace='ACEScg'), image('map.png'))
assert textures.paths == [('map.png', 'ACEScg', None)]
close(textured(colorGain=(0.5, 1.0, 1.0), exposure=1.0), multiply(image('map.png'), (1.0, 2.0, 2.0)))
close(textured(colorOffset=(0.1, 0.0, 0.0)), ('ND_add_color3', dict(in1=image('map.png'), in2=(0.1, 0.0, 0.0))))
close(textured(invert=True), subtract(image('map.png')))
close(textured(output='outColorG'), ('RgbToFloatMap', dict(input=image('map.png'), mode=1)))
# Opacity from the alpha channel, or from the luminance of a file without one
alpha = image('map.png')[1]
alpha = 'ImageMap', dict(alpha, alpha_only=True)
close(textured('transparency', 'outTransparency', fileHasAlpha=True),
      ('RgbToFloatMap', dict(input=subtract(subtract(alpha)), mode=5)))
close(textured('transparency', 'outAlpha', alphaGain=0.5),
      ('RgbToFloatMap', dict(input=subtract(multiply(('RgbToFloatMap', dict(input=image('map.png'), mode=7)),
                                                     (0.5,) * 3)), mode=5)))
# UDIM tiles, the only ones; image sequences
textures = Textures()
textured(textures=textures, uvTilingMode=3, computedFileTextureNamePattern='C:/a.b/t.<UDIM>.png')
(path, _, tiles), = textures.paths
assert path == 'C:/a.b/t.<UDIM>.png' and re.fullmatch(tiles, 't.1012.png')[1] == '1012'
assert not re.fullmatch(tiles, 'tx1012.png')
textured(uvTilingMode=1, computedFileTextureNamePattern='t.u<U>_v<V>.png', warnings=['only UDIM'])
textures = Textures()
textured(textures=textures, fileTextureName='C:/v2/s.0001.png', useFrameExtension=True, frameExtension=12)
assert textures.paths[0][0] == 'C:/v2/s.0012.png'
# Without an image the shader keeps its own value; what can't be baked says so
close(textured(fileTextureName=''), (0.0,) * 3)
nodes = dict(ramp=dict(kind='ramp'), noise=dict(kind='ramp'))
close(surface('lambert', color=Plug('ramp', 'outColor'), diffuse=1.0, nodes=nodes)['albedo'],
      ('ImageMap', dict(texture={'asset': 'ramp.outColor.tx'}, gamma=0)))
has(surface('lambert', color=Plug('noise', 'outColor'), nodes=nodes, warnings=["can't be baked"]), albedo=(0.4,) * 3)
# Three channels alike are one texture, other ones are not supported
channels = {f'color{c}': Plug('red', f'outColor{c}') for c in 'RGB'}
close(surface('lambert', diffuse=1.0, **channels)['albedo'], image())
channels['colorB'] = Plug('red', 'outAlpha')
has(surface('lambert', diffuse=1.0, warnings=['different textures'], **channels), albedo=(0.5,) * 3)

# --- place2dTexture: where MoonRay looks up the image (ImageMap.cc) is where Maya does ---
IDENTITY = dict(rotation_angle=0.0, scale=(1.0, 1.0), offset=(0.0, 0.0))


def turned(p, degrees):
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    x, y = p[0] - 0.5, p[1] - 0.5
    return c * x - s * y + 0.5, s * x + c * y + 0.5


def lookup(p, **place):
    node, inputs = textured(**place)
    assert node == 'ImageMap'
    inputs = {**IDENTITY, **inputs}
    x, y = turned(p, -inputs['rotation_angle'])  # its rotation is of a row vector
    return x * inputs['scale'][0] + inputs['offset'][0], y * inputs['scale'][1] + inputs['offset'][1]


for p in ((0.0, 0.0), (0.3, 0.8)):
    close(lookup(p), p)
    close(lookup(p, repeatUV=(2.0, 3.0), offset=(0.1, 0.2)), (2 * p[0] + 0.1, 3 * p[1] + 0.2))
    close(lookup(p, translateFrame=(0.25, 0.5), repeatUV=(2.0, 1.0)), (2 * (p[0] - 0.25), p[1] - 0.5))
    close(lookup(p, rotateFrame=30.0), turned(p, 30))
    close(lookup(p, coverage=(0.5, 1.0), warnings=['coverage']), (2 * p[0], p[1]))
    # Two rotations: the file's before it moves and repeats, the UVs' after. Values from Maya 2026's place2dTexture.
    close(lookup(p, rotateUV=30.0), turned(p, 30))
    close(lookup(p, rotateUV=30.0, repeatUV=(2.0, 2.0), offset=(0.1, 0.2)),
          turned((2 * p[0] + 0.1, 2 * p[1] + 0.2), 30))
for p, maya in (((0.3, 0.8), (-0.103688, 1.383483)), ((0.1, 0.2), (0.558439, 0.305672))):
    assert math.dist(lookup(p, repeatUV=(2.0, 2.0), rotateUV=30.0, rotateFrame=20.0, offset=(0.1, 0.2),
                            translateFrame=(0.05, 0.03)), maya) < 1e-4
lookup((0.0, 0.0), rotateUV=30.0, repeatUV=(2.0, 3.0), warnings=['approximated'])
textured(mirrorU=True, mirrorV=True, stagger=True, warnings=['mirrorU', 'mirrorV', 'stagger'])
close(textured(uv_sets={'map': 'st1'}), image('map.png', texture_coordinates=2, input_texture_coordinates=(
    'UsdPrimvarReader_float2', dict(varname='st1'))))


# --- aiImage: where Arnold 7.4 looks up the image ---
def ai_image(warnings=(), textures=None, output='outColor', **attributes):
    nodes = {'map': dict(kind='aiImage', **{'filename': 'map.png', **attributes})}
    return surface('surfaceShader', nodes=nodes, warnings=warnings, textures=textures,
                   outColor=Plug('map', output))['emission']


close(ai_image(), image('map.png'))
for place, expected in ((dict(sscale=2.0, tscale=3.0), (0.65, 1.875)), (dict(soffset=0.1, toffset=0.2), (0.425, 0.825)),
                        (dict(sflip=True), (0.675, 0.625)), (dict(sscale=2.0, soffset=0.1), (0.85, 0.625)),
                        (dict(sscale=0.5, soffset=0.1, sflip=True), (0.2875, 0.625)),
                        (dict(tflip=True, tscale=0.5), (0.325, 0.1875))):
    inputs = {**IDENTITY, **ai_image(**place)[1]}
    close([p * s + o for p, s, o in zip((0.325, 0.625), inputs['scale'], inputs['offset'])], expected)
close(ai_image(multiply=(0.5, 1.0, 1.0), offset=(0.1, 0.0, 0.0)),
      ('ND_add_color3', dict(in1=multiply(image('map.png'), (0.5, 1.0, 1.0)), in2=(0.1, 0.0, 0.0))))
close(ai_image(output='outAlpha'), alpha)
textures = Textures()
ai_image(textures=textures, filename='t.<udim>.png')
(path, _, tiles), = textures.paths
assert path == 't.<UDIM>.png' and re.fullmatch(tiles, 't.1012.png')
textures = Textures()
ai_image(textures=textures, filename='s.0001.png', useFrameExtension=True, frame=12.0, colorSpace='Raw')
assert textures.paths == [('s.0012.png', 'Raw', None)]
ai_image(swapSt=True, uvset='map2', swrap=2, warnings=['swapSt, uvset, swrap'])
ai_image(filename='')


# --- bump and normal maps ---
def normal(kind, attribute, output='outAlpha', warnings=(), textures=None, **attributes):
    nodes = dict(bump=dict(kind=kind, **{attribute: Plug('red', output)}, **attributes))
    return surface('blinn', normalCamera=Plug('bump', 'outNormal'), nodes=nodes, warnings=warnings,
                   textures=textures).get('input_normal')


height = 'RgbToFloatMap', dict(input=image(), mode=7)
close(normal('bump2d', 'bumpValue', bumpDepth=0.5),
      ('RgbToNormalMap', dict(input=('ND_bump_vector3', dict(height=height, scale=0.5)))))
close(normal('aiBump2d', 'bumpMap', bumpHeight=0.2),
      ('RgbToNormalMap', dict(input=('ND_bump_vector3', dict(height=height, scale=0.2)))))
for kind, attribute, strength, kw in (('bump2d', 'bumpValue', 1.0, dict(bumpInterp=1)),
                                      ('aiNormalMap', 'input', 0.7, dict(strength=0.7))):
    textures = Textures()
    close(normal(kind, attribute, textures=textures, **kw),
          ('RgbToNormalMap', dict(input=('ND_normalmap_float', {'in': image(), 'scale': strength}))))
    assert textures.paths == [('red.png', 'Raw', None)]  # not sRGB, as the node has it
assert normal('bump2d', 'bumpValue', bumpInterp=2, warnings=['object space']) is None
assert normal('ramp', 'any', warnings=['only bump2d']) is None

# --- displacement ---
nodes = dict(move=dict(kind='displacementShader', displacement=Plug('red', 'outColorR'), scale=2.0))
for source, scale in ((Plug('move', 'displacement'), 2.0), (Plug('red', 'outColorR'), 1.0)):
    close(translate('lambert', displacement=source, nodes=nodes)['displacement'],
          ('NormalDisplacement', dict(height=('RgbToFloatMap', dict(input=image(), mode=0)), height_multiplier=scale)))
assert translate('lambert').keys() == {'surface'}
nodes['move']['vectorDisplacement'] = RED
translate('lambert', displacement=Plug('move', 'displacement'), nodes=nodes, warnings=['vector displacement'])

print('MAYA_MATERIALS_OK')
