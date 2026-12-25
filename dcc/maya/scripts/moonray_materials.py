# SPDX-License-Identifier: Apache-2.0
"""Maya's shaders as networks of MoonRay shaders, without Maya or USD: moonray_usd.py's Scene reads the nodes, or the
dictionaries of tests/plain_maya.py."""

import math
import operator
import os
import re

# MoonRay's fuzz covers far more than a sheen of the same weight, openPBR's emission is in nits (Arnold: 1000 for 1).
SHEEN_GAIN = 0.2
LUMINANCE_GAIN = 0.001


class Ref:
    """A shader of a Network, connected to an input."""

    def __init__(self, path):
        self.path = path


class Network:
    """The shaders of one material."""

    def __init__(self, scene, textures, uv_sets, path):
        self.scene, self.textures, self.uv_sets, self.path = scene, textures, uv_sets, path
        self.nodes, self.connections, self.images = [], [], {}
        self.count = 0

    def node(self, class_name, **inputs):
        self.count += 1
        ref = Ref(f'{self.path}/n{self.count}_{class_name}')
        for name, value in inputs.items():
            if isinstance(value, Ref):
                self.connections.append((value.path, 'out', ref.path, name))
        self.nodes.append({'path': ref.path, 'type': class_name, 'params': {
            name: value for name, value in inputs.items() if value is not None and not isinstance(value, Ref)}})
        return ref

    def terminal(self):
        """The network so far as a terminal's; what follows is another's."""
        network = {'nodes': self.nodes, 'connections': self.connections}
        self.nodes, self.connections, self.images = [], [], {}
        return network

    def mul(self, a, b):
        """Product of colors, floats or nodes."""
        if not isinstance(a, Ref) and not isinstance(b, Ref):
            if isinstance(a, tuple) or isinstance(b, tuple):
                return tuple(x * y for x, y in zip(_color(a), _color(b)))
            return a * b
        for x, y in ((a, b), (b, a)):
            if not isinstance(x, Ref) and _color(x) == (1.0, 1.0, 1.0):
                return y
        return self.node('ND_multiply_color3', in1=_color(a), in2=_color(b))

    def math(self, op, a, b):
        """'max', 'min' or 'divide' of floats or nodes."""
        if isinstance(a, Ref) or isinstance(b, Ref):
            return self.node(f'ND_{op}_color3', in1=_color(a), in2=_color(b))
        return {'max': max, 'min': min, 'divide': operator.truediv}[op](a, b)

    def one_minus(self, a):
        if isinstance(a, Ref):
            return self.node('ND_subtract_color3', in1=(1.0, 1.0, 1.0), in2=a)
        return tuple(1 - x for x in a) if isinstance(a, tuple) else 1 - a

    def scalar(self, a, mode=5):
        """A color as a float: its average, or a channel (0 to 2)."""
        if isinstance(a, Ref):
            return self.node('RgbToFloatMap', input=a, mode=mode)
        return sum(a) / 3 if isinstance(a, tuple) else a

    def value(self, node, attribute, default=None):
        """What an attribute gives: its value, or the texture connected to it."""
        source = self._source(node, attribute)
        if source:
            texture = self.texture(*source)
            if texture is not None:
                return texture
            if self.scene.kind(source[0]) == 'particleSamplerInfo':  # on a new nParticle's shader; black without them
                self.scene.warn(f'{node}.{attribute}: attributes of particles are not supported, using one value')
                return (1.0,) * 3 if source[1] == 'outColor' else (0.0,) * 3
            if self.scene.kind(source[0]) not in FILES:
                self.scene.warn(f"{node}.{attribute}: {source[0]} can't be baked to an image, using one value")
        return self.scene.get(node, attribute, default)

    def _source(self, node, attribute):
        """What drives an attribute, or its three channels alike (a file's alpha on an opacity color)."""
        source = self.scene.source(node, attribute)
        if source:
            return source
        channels = [self.scene.source(node, attribute + c) for c in 'RGB']
        if not any(channels):
            return None
        if channels[0] and channels.count(channels[0]) == 3:
            return channels[0]
        if all(channels) and [(n, a[-1]) for n, a in channels] == [(channels[0][0], c) for c in 'RGB']:
            return channels[0][0], channels[0][1][:-1]
        self.scene.warn(f'{node}.{attribute}: different textures on its channels are not supported, using one value')
        return None

    def texture(self, node, output):
        """A texture node's output, or None."""
        if self.scene.kind(node) in FILES:
            return self.file(node, output)
        path = self.textures.bake(f'{node}.{output}')
        return path and self.node('ImageMap', texture={'asset': path}, gamma=0)

    def file(self, node, output, raw=False):
        """A file texture's output, or None without an image."""
        alpha = output in ('outAlpha', 'outTransparency') or output.startswith('outTransparency')
        file = file_attributes(self.scene, node)
        use_alpha = alpha and file['fileHasAlpha'] and not file['alphaIsLuminance']
        key = node, use_alpha, raw
        if key not in self.images:
            self.images[key] = self._image(node, file, use_alpha, raw)
        image = self.images[key]
        if image is None:
            return None
        if alpha:
            image = image if use_alpha else self.scalar(image, 7)
            image = self._gain(image, file['alphaGain'], file['alphaOffset'])
            return image if output == 'outAlpha' else self.one_minus(image)
        gain = self.mul(file['colorGain'], 2.0 ** file['exposure'])
        image = self._gain(image, gain, file['colorOffset'])
        if output[-1] in 'RGB':
            image = self.scalar(image, 'RGB'.index(output[-1]))
        return image

    def _gain(self, image, gain, offset):
        image = self.mul(image, gain)
        if any(_color(offset)):
            image = self.node('ND_add_color3', in1=image, in2=_color(offset))
        return image

    def _image(self, node, file, alpha, raw):
        path, tiles = file_path(self.scene, node, file)
        path = path and self.textures.path(path, 'Raw' if raw else file['colorSpace'], tiles)
        if not path:
            return None
        inputs = dict(texture={'asset': path}, gamma=0, alpha_only=alpha)
        inputs.update(self._placement(node, file))
        image = self.node('ImageMap', **inputs)
        return self.one_minus(image) if file['invert'] else image

    def _placement(self, node, file):
        """ImageMap's placement (rotate around the middle, scale, offset) from Maya's: rotate the frame, move, scale
        and repeat, then rotate the UVs around the middle."""
        for name in ('mirrorU', 'mirrorV', 'stagger'):
            if file[name]:
                self.scene.warn(f'{node}: {name} is not supported')
        if file['coverage'] != (1.0, 1.0):
            self.scene.warn(f'{node}: outside its coverage the image repeats, instead of showing the default color')
        repeat, coverage, offset, move = (file[a] for a in ('repeatUV', 'coverage', 'offset', 'translateFrame'))
        scale = [r / (c or 1.0) for r, c in zip(repeat, coverage)]
        offset = [o - m * s for o, m, s in zip(offset, move, scale)]
        angle, turn = file['rotateFrame'], file['rotateUV']  # degrees
        if turn:
            if abs(scale[0] - scale[1]) > 1e-5:
                self.scene.warn(f'{node}: Rotate UV with a different repeat in U and V is approximated')
            # turn(p * s + o) around the middle is a rotation, a scale and another offset.
            c, s = math.cos(math.radians(turn)), math.sin(math.radians(turn))
            x, y = (offset[i] + 0.5 * scale[i] - 0.5 for i in (0, 1))
            x, y = c * x - s * y + 0.5, s * x + c * y + 0.5
            offset = [x - 0.5 * scale[0], y - 0.5 * scale[1]]
            angle += turn
        out = {}
        if angle:
            out['rotation_angle'] = float(-angle)
        if scale != [1.0, 1.0]:
            out['scale'] = tuple(scale)
        if any(offset):
            out['offset'] = tuple(offset)
        uv_set = self.uv_sets.get(node)
        if uv_set:
            out['texture_coordinates'] = 2
            out['input_texture_coordinates'] = self.node('UsdPrimvarReader_float2', varname=uv_set)
        return out

    def normal(self, node, attribute='normalCamera'):
        """The normal map object of a shader, from bump2d and Arnold's bump and normal nodes."""
        source = self.scene.source(node, attribute)
        if not source:
            return None
        bump, kind = source[0], self.scene.kind(source[0])
        inputs = {'bump2d': 'bumpValue', 'aiBump2d': 'bumpMap', 'aiNormalMap': 'input'}
        texture = kind in inputs and self.scene.source(bump, inputs[kind])
        if not texture:
            self.scene.warn(f'{node}.{attribute}: only bump2d, aiBump2d and aiNormalMap with a texture are supported')
            return None
        interpretation = self.scene.get(bump, 'bumpInterp', 0)
        if kind == 'aiNormalMap' or interpretation == 1:
            # A normal map is data whatever color space its file has, and uses all channels, though Maya connects alpha.
            image = self.file(texture[0], 'outColor', raw=True) if self.scene.kind(texture[0]) in FILES else \
                self.texture(*texture)
            vector = image and self.node('ND_normalmap_float', **{'in': image},
                                         scale=float(self.scene.get(bump, 'strength', 1.0)))
        elif interpretation == 2:
            self.scene.warn(f'{bump}: object space normals are not supported')
            return None
        else:
            height = self.texture(*texture)
            depth = self.scene.get(bump, 'bumpHeight' if kind == 'aiBump2d' else 'bumpDepth')
            vector = height and self.node('ND_bump_vector3', height=height, scale=float(depth))
        return vector and self.node('RgbToNormalMap', input=vector)


def _color(value):
    return value if isinstance(value, (tuple, Ref)) else (float(value),) * 3


# The attributes of a file node that count, with their values on a new one.
FILE = dict(fileTextureName='', uvTilingMode=0, computedFileTextureNamePattern='', useFrameExtension=False,
            frameExtension=1, colorSpace=None, fileHasAlpha=False, alphaIsLuminance=False, alphaGain=1.0,
            alphaOffset=0.0, colorGain=(1.0,) * 3, colorOffset=(0.0,) * 3, exposure=0.0, invert=False, mirrorU=False,
            mirrorV=False, stagger=False, coverage=(1.0, 1.0), repeatUV=(1.0, 1.0), offset=(0.0, 0.0),
            translateFrame=(0.0, 0.0), rotateFrame=0.0, rotateUV=0.0)
FILES = 'file', 'aiImage'


def file_attributes(scene, node):
    """FILE's attributes of a file node, or of an aiImage as if it were one."""
    if scene.kind(node) == 'file':
        return {name: scene.get(node, name, default) for name, default in FILE.items()}
    path = scene.get(node, 'filename') or ''
    # Arnold moves the UVs, flips them, then scales.
    place = [(-scale, (1 - move) * scale) if flip else (scale, move * scale) for scale, move, flip in (
        [scene.get(node, axis + name) for name in ('scale', 'offset', 'flip')] for axis in 'st')]
    return {**FILE, 'fileTextureName': path, 'uvTilingMode': 3 if '<udim>' in path.lower() else 0,
            'computedFileTextureNamePattern': re.sub('<udim>', '<UDIM>', path, flags=re.I),
            'useFrameExtension': scene.get(node, 'useFrameExtension'), 'frameExtension': scene.get(node, 'frame'),
            'colorSpace': scene.get(node, 'colorSpace'), 'colorGain': scene.get(node, 'multiply'),
            'colorOffset': scene.get(node, 'offset'), 'fileHasAlpha': True,
            'repeatUV': tuple(p[0] for p in place), 'offset': tuple(p[1] for p in place)}


def warn_ai_image(scene, node):
    """Warn about what an aiImage does that file_attributes can't say."""
    ignored = [name for name in ('swapSt', 'singleChannel', 'uvset') if scene.get(node, name)]
    ignored += [name for name in ('swrap', 'twrap') if scene.get(node, name) in (1, 2, 3)]  # black, clamp, mirror
    ignored += ['uvcoords'] * bool(scene.source(node, 'uvcoords'))
    if ignored:
        scene.warn(f"{node}: not supported: {', '.join(ignored)}")


def file_path(scene, node, file):
    """(path, tiles) for Textures.path of a file texture with these attributes."""
    if scene.kind(node) == 'aiImage':
        warn_ai_image(scene, node)
    mode = file['uvTilingMode']
    path = file['computedFileTextureNamePattern' if mode else 'fileTextureName']
    if not path:
        return None, None
    if not mode:
        if file['useFrameExtension']:
            number = r'(\d+)(?=\.\w+$)'
            path = re.sub(number, lambda m: str(int(file['frameExtension'])).zfill(len(m[1])), path)
    elif mode != 3:
        scene.warn(f'{node}: only UDIM tiles are supported, not this UV tiling mode')
        return file['fileTextureName'], None
    path = scene.expand(path)
    if mode:
        name = re.escape(os.path.basename(path)).replace('<UDIM>', r'(1\d{3})')
        return path, name
    return path, None


def _surface(n, node, names):
    """standardSurface, aiStandardSurface and openPBRSurface: names gives the attributes of each."""
    def value(key, default=0.0):
        return n.value(node, names[key], default) if key in names else default

    def on(key):
        v = value(key)
        return isinstance(v, Ref) or v > 0

    specular, metalness = value('specular'), value('metalness')
    metallic, edge = metalness, value('specular_color')
    if names is STANDARD and (isinstance(specular, Ref) or specular < 1) and metalness != 0:
        # Its specular weight only darkens metal's edges, but MoonRay's metal has the weight specular * metallic.
        edge = n.mul(specular, edge)
        specular = n.math('max', specular, metalness)
        metallic = n.math('divide', metalness, n.math('max', n.math('min', specular, 1.0), 1e-6))
        if metallic == 1 and metalness < 1:
            metallic = 0.9999  # a constant 1 turns the diffuse part off
    base = n.mul(value('base'), value('color'))
    subsurface = value('subsurface')
    out = {}
    if on('subsurface'):
        base = n.node('ND_mix_color3', bg=_color(base), fg=_color(value('subsurface_color')), mix=subsurface)
        radius, scale = n.scene.get(node, names['radius']), n.scene.get(node, names['radius_scale'])
        if isinstance(radius, tuple):
            radius, scale = scale, radius
        largest = max(max(scale), 1e-6)
        out.update(scattering_color=tuple(x / largest for x in scale), bssrdf=2,
                   scattering_radius=n.scalar(n.mul(subsurface, radius * largest)))
    out.update(albedo=base, metallic=metallic, metallic_color=base,
               metallic_edge_color=edge, specular=specular, roughness=value('roughness'),
               refractive_index=float(n.scene.get(node, names['ior'])), anisotropy=value('anisotropy'),
               diffuse_roughness=value('diffuse_roughness'), presence=n.scalar(value('opacity', 1.0)),
               thin_geometry=bool(n.scene.get(node, names['thin'])))
    if on('transmission'):
        out.update(transmission=value('transmission'), transmission_color=value('transmission_color'))
    if on('coat'):
        out.update(show_clearcoat=True, clearcoat=value('coat'), clearcoat_roughness=value('coat_roughness'),
                   clearcoat_refractive_index=float(n.scene.get(node, names['coat_ior'])))
        tint = value('coat_color')
        if tint != (1.0, 1.0, 1.0):
            out.update(clearcoat_attenuation_color=tint, clearcoat_thickness=0.5)
    if on('sheen'):
        out.update(show_fuzz=True, fuzz=n.mul(value('sheen'), SHEEN_GAIN), fuzz_albedo=value('sheen_color'),
                   fuzz_roughness=value('sheen_roughness'))
    if on('emission'):
        out.update(show_emission=True, emission=n.mul(n.mul(value('emission'), value('emission_color')),
                                                     LUMINANCE_GAIN if names is OPENPBR else 1.0))
    return out


def _legacy(n, node):
    """lambert, blinn, phong and phongE."""
    kind = n.scene.kind(node)
    diffuse = n.mul(n.value(node, 'color'), n.value(node, 'diffuse'))
    out = dict(albedo=diffuse, specular=0.0, presence=n.scalar(n.one_minus(n.value(node, 'transparency'))))
    if kind != 'lambert':
        roughness = {'blinn': lambda: n.scene.get(node, 'eccentricity'),
                     'phongE': lambda: n.scene.get(node, 'roughness'),
                     'phong': lambda: math.sqrt(2 / (n.scene.get(node, 'cosinePower') + 2))}[kind]()
        out.update(specular=n.scalar(n.value(node, 'specularColor')), roughness=min(float(roughness), 1.0))
    glow = n.value(node, 'incandescence')
    if isinstance(glow, Ref) or any(glow):
        out.update(show_emission=True, emission=glow)
    return out


STANDARD = dict(base='base', color='baseColor', metalness='metalness', diffuse_roughness='diffuseRoughness',
                specular='specular', specular_color='specularColor', roughness='specularRoughness', ior='specularIOR',
                anisotropy='specularAnisotropy', transmission='transmission', transmission_color='transmissionColor',
                subsurface='subsurface', subsurface_color='subsurfaceColor', radius='subsurfaceScale',
                radius_scale='subsurfaceRadius', sheen='sheen', sheen_color='sheenColor',
                sheen_roughness='sheenRoughness', coat='coat', coat_color='coatColor', coat_roughness='coatRoughness',
                coat_ior='coatIOR', emission='emission', emission_color='emissionColor', opacity='opacity',
                thin='thinWalled')
OPENPBR = dict(base='baseWeight', color='baseColor', metalness='baseMetalness',
               diffuse_roughness='baseDiffuseRoughness', specular='specularWeight', specular_color='specularColor',
               roughness='specularRoughness', ior='specularIOR', anisotropy='specularRoughnessAnisotropy',
               transmission='transmissionWeight', transmission_color='transmissionColor',
               subsurface='subsurfaceWeight', subsurface_color='subsurfaceColor', radius='subsurfaceRadius',
               radius_scale='subsurfaceRadiusScale', sheen='fuzzWeight', sheen_color='fuzzColor',
               sheen_roughness='fuzzRoughness', coat='coatWeight', coat_color='coatColor',
               coat_roughness='coatRoughness', coat_ior='coatIOR', emission='emissionLuminance',
               emission_color='emissionColor', opacity='geometryOpacity', thin='geometryThinWalled')
SHADERS = {
    'standardSurface': lambda n, s: _surface(n, s, STANDARD),
    'aiStandardSurface': lambda n, s: _surface(n, s, STANDARD),
    'openPBRSurface': lambda n, s: _surface(n, s, OPENPBR),
    'lambert': _legacy, 'blinn': _legacy, 'phong': _legacy, 'phongE': _legacy,
    'surfaceShader': lambda n, s: dict(show_diffuse=False, show_specular=False, show_emission=True,
                                       emission=n.value(s, 'outColor'),
                                       presence=n.scalar(n.one_minus(n.value(s, 'outTransparency')))),
}


def _displacement(n, group):
    """The displacement of a shading group, from a displacementShader or straight from a texture."""
    source = n.scene.source(group, 'displacementShader')
    if not source:
        return None
    node, scale = source[0], 1.0
    if n.scene.kind(node) == 'displacementShader':
        if n.scene.source(node, 'vectorDisplacement'):
            n.scene.warn(f'{node}: vector displacement is not supported')
        height, scale = n.value(node, 'displacement'), n.scene.get(node, 'scale')
    else:
        height = n.texture(*source)
    if not height:
        return None
    return n.node('NormalDisplacement', height=height, height_multiplier=float(scale))


def material(scene, textures, uv_sets, path, shader, group):
    """The networks of a material by terminal, or None for a shader this module doesn't know. uv_sets: the primvar of
    each file node that isn't on the first UV set. path: where the shaders go. group: the shading group."""
    translate = SHADERS.get(scene.kind(shader))
    if not translate:
        return None
    network = Network(scene, textures, uv_sets, path)
    inputs = translate(network, shader)
    # Last: the last node is the material.
    network.node('DwaBaseMaterial', input_normal=network.normal(shader), **inputs)
    terminals = {'surface': network.terminal()}
    if _displacement(network, group):
        terminals['displacement'] = network.terminal()
    return terminals
