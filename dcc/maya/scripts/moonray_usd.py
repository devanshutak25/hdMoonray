# SPDX-License-Identifier: Apache-2.0
"""What mayaUSDExport leaves out or gets wrong for MoonRay: materials, lights, and how objects render.

Lights and objects are fixed in the exported stage. Materials become moonray:material:<path> render settings, networks
of MoonRay shaders as JSON (Material.cc), because USD drops shaders that aren't in its registry.

- Materials: MayaUSD skips Maya's default shaders (what every new object has), reduces standardSurface and openPBR to
  UsdPreviewSurface, and changes the color of some shaders but not of others. They become DwaBaseMaterial here. Shaders
  this module doesn't know keep MayaUSD's UsdPreviewSurface.
- The camera gets the frustum Maya gives it for the image: film fit and its offset, film offset, scales, pan and zoom.
- Textures become tiled, mip-mapped files in Maya's rendering space, in a cache folder. MoonRay reads no others.
- Objects: smooth mesh preview, render stats, templates, hidden display layers, materials of instances.
- Lights: MayaUSD writes no Arnold lights, exposure, penumbra or area light size. Intensities follow Arnold.

Colors in Maya's attributes are in the rendering space (ACEScg by default) and stay as they are, so the image is in it.
"""

import array
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor

import maya.api.OpenMaya as om
import maya.cmds as cmds
from pxr import Sdf, UsdGeom, UsdLux, UsdShade, Vt

# MoonRay's fuzz covers far more than a sheen of the same weight, openPBR's emission is in nits (Arnold: 1000 for 1).
SHEEN_GAIN = 0.2
LUMINANCE_GAIN = 0.001
TYPES = {bool: Sdf.ValueTypeNames.Bool, int: Sdf.ValueTypeNames.Int, float: Sdf.ValueTypeNames.Float,
         Sdf.AssetPath: Sdf.ValueTypeNames.Asset, str: Sdf.ValueTypeNames.Token}


def warn(message):
    om.MGlobal.displayWarning('MoonRay: ' + message)


def usd_name(name):
    """A Maya node name or DAG path as mayaUSDExport writes it."""
    return name.replace('|', '/').replace(':', '_')


def _get(node, attribute, default=None):
    """An attribute's value: a tuple for colors and vectors."""
    if not cmds.attributeQuery(attribute, node=node, exists=True):
        return default
    value = cmds.getAttr(f'{node}.{attribute}')
    return tuple(value[0]) if isinstance(value, list) else value


def _source(plug):
    """(node, attribute) that drives a plug, or None."""
    found = cmds.listConnections(plug, source=True, destination=False, plugs=True, skipConversionNodes=True)
    return tuple(found[0].split('.', 1)) if found else None


def _prim(stage, shape):
    """The prim of a shape's DAG path, which mayaUSDExport merges into its transform where it can. For an instanced
    shape, the prim of the instance: those below it can't be edited."""
    prim = stage.GetPrimAtPath(usd_name(shape)) or stage.GetPrimAtPath(usd_name(shape.rpartition('|')[0]))
    while prim and prim.IsInstanceProxy():
        prim = prim.GetParent()
    return prim


def _set(prim, name, usd_type, value):
    attribute = prim.CreateAttribute(name, usd_type)
    attribute.Clear()  # the time samples of an animated attribute would win over the value
    attribute.Set(value)


# Textures

class Textures:
    """Converts image files for MoonRay. path() gives where a file will be; write() makes the missing ones."""

    def __init__(self, oiiotool, env):
        self.oiiotool, self.env = oiiotool, env
        self.jobs = {}
        self.baked = {}
        self.arguments = {}
        self.managed = cmds.colorManagementPrefs(query=True, cmEnabled=True)
        self.space = cmds.colorManagementPrefs(query=True, renderingSpaceName=True)
        self.folder = os.environ.get('MOONRAY_TX_CACHE') or os.path.join(tempfile.gettempdir(), 'moonray_tx')

    def path(self, path, space, tiles=None):
        """tiles is a regular expression with the UDIM in group 1, for a path with <UDIM>."""
        arguments = self._color(space)
        files = {None: path}
        folder = os.path.dirname(path)
        if tiles:
            found = (re.fullmatch(tiles, name) for name in (os.listdir(folder) if os.path.isdir(folder) else ()))
            files = {m[1]: os.path.join(folder, m[0]) for m in found if m}
        if not files or not all(os.path.isfile(f) for f in files.values()):
            warn(f'texture not found: {path}')
            return None
        stamps = [(f, os.path.getmtime(f), os.path.getsize(f)) for _, f in sorted(files.items(), key=str)]
        key = hashlib.sha1(repr((stamps, arguments)).encode()).hexdigest()[:16]
        stem = re.sub(r'[^\w-]', '_', os.path.splitext(os.path.basename(path))[0], flags=re.ASCII)
        target = os.path.join(self.folder, f'{stem}_{key}')
        for tile, f in files.items():
            tx = f'{target}.{tile}.tx' if tile else target + '.tx'
            if not os.path.exists(tx):
                self.jobs[tx] = [f, *arguments]
        # Native separators: MoonRay finds no tiles with a / before the file name on Windows.
        return os.path.normpath(target) + ('.<UDIM>.tx' if tiles else '.tx')

    def _color(self, space):
        """oiiotool arguments from a color space to the rendering space, found by sampling Maya's OCIO config."""
        if not self.managed or space is None:
            return []
        if space not in self.arguments:
            self.arguments[space] = []
            try:
                import PyOpenColorIO as ocio
                config = ocio.Config.CreateFromFile(os.path.expandvars(cmds.colorManagementPrefs(
                    query=True, configFilePath=True).replace('<MAYA_RESOURCES>', '$MAYA_LOCATION/resources')))
                if not config.getColorSpace(space).isData():
                    convert = config.getProcessor(space, self.space).getDefaultCPUProcessor().applyRGB
                    self.arguments[space] = self._sampled(convert, space)
            except Exception as e:
                warn(f'textures in "{space}" are used without color conversion: {e}')
        return self.arguments[space]

    @staticmethod
    def _sampled(convert, space):
        """A color space is a curve per channel, then a matrix. 0 and 1 are the same on every curve but a log one."""
        white, grey = convert([1.0] * 3), convert([0.5] * 3)
        if max(map(abs, convert([0.0] * 3))) > 1e-4:
            raise ValueError('only sRGB, gamma and linear encodings are supported')
        middle = grey[1] / white[1]
        columns = [convert([float(i == j) for j in range(3)]) for i in range(3)]
        arguments = []
        if abs(middle - 0.21404) < 1e-3:
            arguments += ['--colorconvert', 'sRGB', 'linear']
        elif abs(middle - 0.5) > 1e-3:
            arguments += ['--powc', '{0},{0},{0},1'.format(round(math.log(middle, 0.5), 4))]
        if any(abs(columns[i][j] - (i == j)) > 1e-3 for i in range(3) for j in range(3)):
            arguments += ['--ccmatrix', ','.join(f'{columns[i][j]:.7f}' for i in range(3) for j in range(3))]
        return arguments and arguments + ['-d', 'half']  # linear values need more than 8 bits

    def generated(self, name, pixels):
        """The .tx of an image as rows from the top, of linear (r, g, b) values."""
        data = array.array('f', (x for row in reversed(pixels) for color in row for x in color)).tobytes()
        return self._stored(name + '.pfm', b'PF\n%d %d\n-1.0\n' % (len(pixels[0]), len(pixels)) + data)

    def _stored(self, name, data):
        """A file's bytes, kept by content: the .tx is made from its path and date."""
        stem, extension = os.path.splitext(name)
        path = os.path.join(self.folder, f'{stem}_{hashlib.sha1(data).hexdigest()[:16]}{extension}')
        if not os.path.exists(path):
            os.makedirs(self.folder, exist_ok=True)
            partial = f'{path}.{os.getpid()}.partial'
            with open(partial, 'wb') as f:
                f.write(data)
            os.replace(partial, path)
        return self.path(path, None)

    def bake(self, plug):
        """The .tx of what a plug gives over the UV square, in the rendering space, or None if that isn't an image."""
        if plug not in self.baked:
            self.baked[plug] = self._bake(plug) if self._can_bake(plug.split('.')[0]) else None
        return self.baked[plug]

    def _can_bake(self, node):
        nodes = {node, *(cmds.listHistory(node) or ())}
        if any({'texture3d', 'samplerInfo', 'projection'} & {cmds.nodeType(n), *cmds.nodeType(n, inherited=True)}
               for n in nodes):
            return False
        # Maya bakes file textures without color management: colors would come out wrong.
        return not any(cmds.nodeType(n) == 'file' and self._color(_get(n, 'colorSpace')) for n in nodes)

    def _bake(self, plug):
        modified, selected = cmds.file(query=True, modified=True), cmds.ls(selection=True, long=True)
        undo = cmds.undoInfo(query=True, state=True)
        cmds.undoInfo(stateWithoutFlush=False)
        before = set(cmds.ls(long=True))
        folder = tempfile.mkdtemp(prefix='moonray_bake_')
        try:
            path = os.path.join(folder, 'baked.tif')
            plane = cmds.polyPlane(width=1, height=1, subdivisionsX=1, subdivisionsY=1)[0]
            cmds.convertSolidTx(plug, plane, fileImageName=path.replace('\\', '/'), fileFormat='tif', force=True,
                                resolutionX=1024, resolutionY=1024)
            with open(path, 'rb') as f:
                return self._stored(re.sub(r'\W', '_', plug, flags=re.ASCII) + '.tif', f.read())
        except (RuntimeError, OSError) as e:
            warn(f"can't bake {plug}: {e}")
            return None
        finally:
            shutil.rmtree(folder, ignore_errors=True)
            new = [n for n in cmds.ls(long=True) if n not in before]
            if new:
                cmds.delete(new)
            cmds.select(selected, replace=True) if selected else cmds.select(clear=True)
            cmds.undoInfo(stateWithoutFlush=undo)
            cmds.file(modified=modified)

    def write(self):
        if not self.jobs:
            return
        os.makedirs(self.folder, exist_ok=True)

        def convert(item):
            target, (source, *arguments) = item
            # Written under another name: a second render must not read half a file. Colors stay as the file has them,
            # like in Maya, not multiplied by alpha.
            partial = f'{target[:-3]}.{os.getpid()}.partial.tx'
            run = subprocess.run([self.oiiotool, '--iconfig', 'oiio:UnassociatedAlpha', '1', source, *arguments,
                                  '-otex', partial], env=self.env, capture_output=True, text=True, errors='replace',
                                 creationflags=subprocess.CREATE_NO_WINDOW)
            if run.returncode or not os.path.exists(partial):
                return f"can't convert texture {source}: {(run.stderr or run.stdout).strip()[:300]}"
            os.replace(partial, target)

        with ThreadPoolExecutor(4) as pool:
            for error in pool.map(convert, self.jobs.items()):
                if error:
                    warn(error)


# Materials

class Ref:
    """A shader of a Network, connected to an input."""

    def __init__(self, path):
        self.path = path


class Network:
    """The shaders of one material."""

    def __init__(self, path, textures, uv_sets):
        self.path, self.textures, self.uv_sets = path, textures, uv_sets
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
            if cmds.nodeType(source[0]) != 'file':
                warn(f"{node}.{attribute}: {source[0]} can't be baked to an image, using one value")
        return _get(node, attribute, default)

    @staticmethod
    def _source(node, attribute):
        """What drives an attribute, or its three channels alike (a file's alpha on an opacity color)."""
        if not cmds.attributeQuery(attribute, node=node, exists=True):
            return None
        source = _source(f'{node}.{attribute}')
        if source or not cmds.attributeQuery(attribute + 'R', node=node, exists=True):
            return source
        channels = [_source(f'{node}.{attribute}{c}') for c in 'RGB']
        if not any(channels):
            return None
        if channels[0] and channels.count(channels[0]) == 3:
            return channels[0]
        if all(channels) and [(n, a[-1]) for n, a in channels] == [(channels[0][0], c) for c in 'RGB']:
            return channels[0][0], channels[0][1][:-1]
        warn(f'{node}.{attribute}: different textures on its channels are not supported, using one value')
        return None

    def texture(self, node, output):
        """A texture node's output, or None."""
        if cmds.nodeType(node) == 'file':
            return self.file(node, output)
        path = self.textures.bake(f'{node}.{output}')
        return path and self.node('ImageMap', texture={'asset': path}, gamma=0)

    def file(self, node, output, raw=False):
        """A file texture's output, or None without an image."""
        alpha = output in ('outAlpha', 'outTransparency') or output.startswith('outTransparency')
        use_alpha = alpha and cmds.getAttr(node + '.fileHasAlpha') and not cmds.getAttr(node + '.alphaIsLuminance')
        key = node, use_alpha, raw
        if key not in self.images:
            self.images[key] = self._image(node, use_alpha, raw)
        image = self.images[key]
        if image is None:
            return None
        if alpha:
            image = image if use_alpha else self.scalar(image, 7)
            image = self._gain(image, _get(node, 'alphaGain'), _get(node, 'alphaOffset'))
            return image if output == 'outAlpha' else self.one_minus(image)
        gain = self.mul(_get(node, 'colorGain'), 2.0 ** _get(node, 'exposure', 0.0))
        image = self._gain(image, gain, _get(node, 'colorOffset'))
        if output[-1] in 'RGB':
            image = self.scalar(image, 'RGB'.index(output[-1]))
        return image

    def _gain(self, image, gain, offset):
        image = self.mul(image, gain)
        if any(_color(offset)):
            image = self.node('ND_add_color3', in1=image, in2=_color(offset))
        return image

    def _image(self, node, alpha, raw):
        path, tiles = _file_path(node)
        path = path and self.textures.path(path, 'Raw' if raw else _get(node, 'colorSpace'), tiles)
        if not path:
            return None
        inputs = dict(texture={'asset': path}, gamma=0, alpha_only=alpha)
        inputs.update(self._placement(node))
        image = self.node('ImageMap', **inputs)
        return self.one_minus(image) if _get(node, 'invert') else image

    def _placement(self, node):
        """ImageMap's placement (rotate around the middle, scale, offset) from Maya's: rotate the frame, move, scale
        and repeat, then rotate the UVs around the middle."""
        for name in ('mirrorU', 'mirrorV', 'stagger'):
            if _get(node, name):
                warn(f'{node}: {name} is not supported')
        if _get(node, 'coverage') != (1.0, 1.0):
            warn(f'{node}: outside its coverage the image repeats, instead of showing the default color')
        repeat, coverage, offset, move = (_get(node, a) for a in ('repeatUV', 'coverage', 'offset', 'translateFrame'))
        scale = [r / (c or 1.0) for r, c in zip(repeat, coverage)]
        offset = [o - m * s for o, m, s in zip(offset, move, scale)]
        angle = _get(node, 'rotateFrame')
        turn = _get(node, 'rotateUV')
        if turn:
            if abs(scale[0] - scale[1]) > 1e-5:
                warn(f'{node}: Rotate UV with a different repeat in U and V is approximated')
            # turn(p * s + o) around the middle is a rotation, a scale and another offset.
            c, s = math.cos(turn), math.sin(turn)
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
        source = _source(f'{node}.{attribute}') if cmds.attributeQuery(attribute, node=node, exists=True) else None
        if not source:
            return None
        bump, kind = source[0], cmds.nodeType(source[0])
        inputs = {'bump2d': 'bumpValue', 'aiBump2d': 'bumpMap', 'aiNormalMap': 'input'}
        texture = kind in inputs and _source(f'{bump}.{inputs[kind]}')
        if not texture:
            warn(f'{node}.{attribute}: only bump2d, aiBump2d and aiNormalMap with a texture are supported')
            return None
        interpretation = _get(bump, 'bumpInterp', 0)
        if kind == 'aiNormalMap' or interpretation == 1:
            # A normal map is data whatever color space its file has, and uses all channels, though Maya connects alpha.
            image = self.file(texture[0], 'outColor', raw=True) if cmds.nodeType(texture[0]) == 'file' else \
                self.texture(*texture)
            vector = image and self.node('ND_normalmap_float', **{'in': image},
                                         scale=float(_get(bump, 'strength', 1.0)))
        elif interpretation == 2:
            warn(f'{bump}: object space normals are not supported')
            return None
        else:
            height = self.texture(*texture)
            vector = height and self.node('ND_bump_vector3', height=height,
                                          scale=float(_get(bump, 'bumpHeight' if kind == 'aiBump2d' else 'bumpDepth')))
        return vector and self.node('RgbToNormalMap', input=vector)


def _color(value):
    return value if isinstance(value, (tuple, Ref)) else (float(value),) * 3


def _file_path(node):
    """(path, tiles) of a file texture for Textures.path."""
    mode = _get(node, 'uvTilingMode')
    path = cmds.getAttr(node + ('.computedFileTextureNamePattern' if mode else '.fileTextureName'))
    if not path:
        return None, None
    if not mode:
        if _get(node, 'useFrameExtension'):
            number = r'(\d+)(?=\.\w+$)'
            path = re.sub(number, lambda m: str(int(_get(node, 'frameExtension'))).zfill(len(m[1])), path)
    elif mode != 3:
        warn(f'{node}: only UDIM tiles are supported, not this UV tiling mode')
        return cmds.getAttr(node + '.fileTextureName'), None
    path = cmds.workspace(expandName=os.path.expandvars(path))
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

    base = n.mul(value('base'), value('color'))
    subsurface = value('subsurface')
    out = {}
    if on('subsurface'):
        base = n.node('ND_mix_color3', bg=_color(base), fg=_color(value('subsurface_color')), mix=subsurface)
        radius, scale = _get(node, names['radius']), _get(node, names['radius_scale'])
        if isinstance(radius, tuple):
            radius, scale = scale, radius
        largest = max(max(scale), 1e-6)
        out.update(scattering_color=tuple(x / largest for x in scale), bssrdf=2,
                   scattering_radius=n.scalar(n.mul(subsurface, radius * largest)))
    out.update(albedo=base, metallic=value('metalness'), metallic_color=base,
               metallic_edge_color=value('specular_color'), specular=value('specular'), roughness=value('roughness'),
               refractive_index=float(_get(node, names['ior'])), anisotropy=value('anisotropy'),
               diffuse_roughness=value('diffuse_roughness'), presence=n.scalar(value('opacity', 1.0)),
               thin_geometry=bool(_get(node, names['thin'])))
    if on('transmission'):
        out.update(transmission=value('transmission'), transmission_color=value('transmission_color'))
    if on('coat'):
        out.update(show_clearcoat=True, clearcoat=value('coat'), clearcoat_roughness=value('coat_roughness'),
                   clearcoat_refractive_index=float(_get(node, names['coat_ior'])))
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
    kind = cmds.nodeType(node)
    diffuse = n.mul(n.value(node, 'color'), n.value(node, 'diffuse'))
    out = dict(albedo=diffuse, specular=0.0, presence=n.scalar(n.one_minus(n.value(node, 'transparency'))))
    if kind != 'lambert':
        roughness = {'blinn': lambda: _get(node, 'eccentricity'), 'phongE': lambda: _get(node, 'roughness'),
                     'phong': lambda: math.sqrt(2 / (_get(node, 'cosinePower') + 2))}[kind]()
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
    source = _source(group + '.displacementShader')
    if not source:
        return None
    node, scale = source[0], 1.0
    if cmds.nodeType(node) == 'displacementShader':
        if _source(node + '.vectorDisplacement'):
            warn(f'{node}: vector displacement is not supported')
        height, scale = n.value(node, 'displacement'), _get(node, 'scale')
    else:
        height = n.texture(*source)
    if not height:
        return None
    return n.node('NormalDisplacement', height=height, height_multiplier=float(scale))


def _uv_sets(stage):
    """The primvar of each texture that isn't on its object's first UV set, by uvChooser."""
    # shortcut: the first object's name for the set serves all, and MoonRay gets no derivatives from it, so these
    # textures aren't filtered.
    sets = {}
    for chooser in cmds.ls(type='uvChooser') or ():
        plug = next(iter(cmds.listConnections(chooser + '.uvSets', plugs=True, shapes=True) or ()), None)
        prim = plug and _prim(stage, cmds.ls(plug.split('.')[0], long=True)[0])
        # MayaUSD renames UV sets, and keeps Maya's name as custom data.
        name = prim and next((p.GetPrimvarName() for p in UsdGeom.PrimvarsAPI(prim).GetPrimvars()
                              if p.GetAttr().GetCustomDataByKey('Maya:name') == cmds.getAttr(plug)), None)
        if not name or name == 'st':
            continue
        for place in cmds.listConnections(chooser, source=False, type='place2dTexture') or ():
            for node in cmds.listConnections(place, source=False, type='file') or ():
                sets[node] = name
    return sets


def materials(stage, textures):
    """The render settings of the stage's materials, and their paths by shading group."""
    settings, paths = {}, {}
    groups = {usd_name(g): g for g in cmds.ls(type='shadingEngine')}
    uv_sets = _uv_sets(stage)
    for prim in [p for p in stage.Traverse() if p.IsA(UsdShade.Material)]:
        group = groups.get(prim.GetName())
        if group:
            paths[group] = prim.GetPath()
        # Arnold's own slot of the shading group wins, as in Arnold.
        source = group and next((s for s in (_source(f'{group}.{a}') for a in ('aiSurfaceShader', 'surfaceShader')
                                             if cmds.attributeQuery(a, node=group, exists=True)) if s), None)
        if not source:
            continue
        shader = source[0]
        translate = SHADERS.get(cmds.nodeType(shader))
        if not translate:
            warn(f'{shader}: {cmds.nodeType(shader)} is not supported' +
                 (', using the UsdPreviewSurface MayaUSD makes of it' if prim.GetChildren() else ': rendered grey'))
            continue
        network = Network(str(prim.GetPath()), textures, uv_sets)
        inputs = translate(network, shader)
        # Last: the last node is the material.
        network.node('DwaBaseMaterial', input_normal=network.normal(shader), **inputs)
        terminals = {'surface': network.terminal()}
        if _displacement(network, group):
            terminals['displacement'] = network.terminal()
        settings[f'moonray:material:{prim.GetPath()}'] = json.dumps(terminals)
        material = UsdShade.Material(prim)
        if not material.GetSurfaceOutput().HasConnectedSource():
            # USD hands an empty material to no renderer, and the setting would have nothing to apply to.
            preview = UsdShade.Shader.Define(stage, prim.GetPath().AppendChild('preview'))
            preview.SetShaderId('UsdPreviewSurface')
            material.CreateSurfaceOutput().ConnectToSource(preview.ConnectableAPI(), 'surface')
    return settings, paths


# Objects

RENDER_STATS = {
    'primaryVisibility': ('visible_in_camera',),
    'castsShadows': ('visible_shadow',),
    'visibleInReflections': ('visible_glossy_reflection', 'visible_mirror_reflection'),
    'visibleInRefractions': ('visible_glossy_transmission', 'visible_mirror_transmission'),
}


def write_objects(stage, materials):
    """materials: shading group to material path."""
    for node in cmds.ls(dagObjects=True, allPaths=True, long=True):
        if cmds.getAttr(node + '.template') or cmds.getAttr(node + '.overrideEnabled') and (
                not cmds.getAttr(node + '.overrideVisibility') or cmds.getAttr(node + '.overrideDisplayType') == 1):
            prim = _prim(stage, node) if cmds.objectType(node, isAType='shape') else \
                stage.GetPrimAtPath(usd_name(node))
            if prim and prim.IsA(UsdGeom.Imageable):
                _set(prim, 'visibility', Sdf.ValueTypeNames.Token, 'invisible')
    for curve in cmds.ls(type='nurbsCurve', allPaths=True, long=True) or ():
        prim = _prim(stage, curve)
        if prim and _get(curve, 'aiRenderCurve'):
            UsdGeom.PrimvarsAPI(prim).CreatePrimvar('widths', Sdf.ValueTypeNames.FloatArray, 'constant').Set(
                Vt.FloatArray([_get(curve, 'aiCurveWidth', 0.01)]))
        elif prim and prim.IsA(UsdGeom.Curves):
            prim.SetTypeName('Xform')  # not hidden: geometry can be below it, as with rig controls
    for shape in cmds.ls(type=('mesh', 'nurbsSurface'), allPaths=True, long=True, noIntermediate=True) or ():
        prim = _prim(stage, shape)
        if not prim:
            continue
        if prim.IsInstance():
            # MayaUSD leaves an instance's material out. A material each, but none for single faces.
            group = next(iter(cmds.listSets(object=shape, type=1) or ()), None)
            if group in materials:
                UsdShade.MaterialBindingAPI.Apply(prim).Bind(UsdShade.Material.Get(stage, materials[group]))
            prim = next((p for spec in prim.GetPrimStack() for p in stage.GetPrimAtPath(spec.path).GetAllChildren()
                         if not spec.path.HasPrefix(prim.GetPath()) and p.IsA(UsdGeom.Gprim)), None)
            if not prim:
                continue
        primvars = UsdGeom.PrimvarsAPI(prim)
        for stat, names in RENDER_STATS.items():
            if not cmds.getAttr(f'{shape}.{stat}'):
                for name in names:
                    primvars.CreatePrimvar('moonray:' + name, Sdf.ValueTypeNames.Bool, 'constant').Set(False)
        if cmds.nodeType(shape) == 'mesh' and (cmds.getAttr(shape + '.displaySmoothMesh') or
                                               _get(shape, 'aiSubdivType') == 1):
            _smooth(prim, shape, primvars)


def _smooth(prim, shape, primvars):
    """The smooth mesh preview, or Arnold's Catclark subdivision, as a subdivision surface."""
    mesh = UsdGeom.Mesh(prim)
    mesh.CreateSubdivisionSchemeAttr().Set('catmullClark')
    if not cmds.getAttr(shape + '.displaySmoothMesh'):
        level = _get(shape, 'aiSubdivIterations')
    elif cmds.getAttr(shape + '.useSmoothPreviewForRender'):
        level = cmds.getAttr(shape + '.smoothLevel')
    else:
        level = cmds.getAttr(shape + '.renderSmoothLevel')
    level = min(level, 7)
    primvars.CreatePrimvar('moonray:mesh_resolution', Sdf.ValueTypeNames.Float, 'constant').Set(float(2 ** level))
    selection = om.MSelectionList()
    selection.add(shape)
    function = om.MFnMesh(selection.getDagPath(0))

    def values(read):
        try:
            return read()
        except RuntimeError:  # none on this mesh
            return (), ()

    edges, creases = values(function.getCreaseEdges)
    if len(edges):
        mesh.CreateCreaseIndicesAttr().Set(Vt.IntArray([v for e in edges for v in function.getEdgeVertices(e)]))
        mesh.CreateCreaseLengthsAttr().Set(Vt.IntArray([2] * len(edges)))
        mesh.CreateCreaseSharpnessesAttr().Set(Vt.FloatArray(list(creases)))
    vertices, corners = values(function.getCreaseVertices)
    if len(vertices):
        mesh.CreateCornerIndicesAttr().Set(Vt.IntArray(list(vertices)))
        mesh.CreateCornerSharpnessesAttr().Set(Vt.FloatArray(list(corners)))


# Lights

def write_lights(stage, textures):
    known = set(cmds.allNodeTypes())
    geometry = set(cmds.ls(geometry=True, allPaths=True, long=True, noIntermediate=True) or ())
    for shape in cmds.ls(type=[t for t in LIGHTS if t in known], long=True) or ():
        prim = _prim(stage, shape)
        if prim:
            _light(prim, shape, cmds.nodeType(shape), textures)
            light = UsdLux.LightAPI(prim)
            _link(stage, light.GetLightLinkCollectionAPI(), shape, geometry, shadow=False)
            _link(stage, light.GetShadowLinkCollectionAPI(), shape, geometry, shadow=True)


def _link(stage, collection, light, geometry, shadow):
    """Maya's light or shadow links, unless the light has all the geometry."""
    linked = cmds.lightlink(query=True, light=light, shadow=shadow) or ()
    linked = geometry.intersection(cmds.ls(linked, long=True, allPaths=True) if linked else ())
    if linked == geometry:
        return
    targets = {prim.GetPath() for prim in (_prim(stage, shape) for shape in linked) if prim}
    collection.CreateIncludeRootAttr(False)
    collection.CreateIncludesRel().SetTargets(sorted(targets))


def _light(prim, node, kind, textures):
    schema, describe = LIGHTS[kind]
    prim.SetTypeName(schema)
    inputs = describe(node)
    exposure = _get(node, 'aiExposure', _get(node, 'exposure', 0.0))
    normalize = bool(_get(node, 'aiNormalize', _get(node, 'normalize', True)))
    if 0.0 in (inputs.get('radius'), inputs.get('angle')):
        normalize = True  # no size to give off light otherwise
    gain = {'pointLight': 4.0, 'spotLight': 4.0}.get(kind, 1.0) if normalize else 1.0
    color = _get(node, 'color')
    source = _source(node + '.color')
    if source and cmds.nodeType(source[0]) == 'file' and schema in ('DomeLight', 'RectLight'):
        path, tiles = _file_path(source[0])
        path = path and not tiles and textures.path(path, _get(source[0], 'colorSpace'))
        if path:
            color = (1.0, 1.0, 1.0)
            inputs['texture:file'] = Sdf.AssetPath(path)
    elif source:
        warn(f'{node}.color: only file textures on dome and area lights are supported, using one color')
    if _get(node, 'aiUseColorTemperature'):  # instead of the color, like Arnold
        color = UsdLux.BlackbodyTemperatureAsRgb(_get(node, 'aiColorTemperature'))
        color = tuple(max(x, 0.0) / max(color) for x in color)
    inputs.update(intensity=_get(node, 'intensity') * 2.0 ** exposure * gain, normalize=normalize, color=color)
    if kind == 'spotLight':
        # MoonRay's spot light is a disk, darker off its axis by the cosine. Arnold's gives the same light all over the
        # cone, so an image over the cone takes the cosine out. Its rim is at the tangent of the outer angle.
        rim, size = math.tan(math.radians(inputs['shaping:cone:angle'])), 256
        axis = [((i + 0.5) / size * 2 - 1) * rim for i in range(size)]
        _set(prim, 'moonray:texture', Sdf.ValueTypeNames.String, textures.generated(
            'spot', [[(math.sqrt(1 + x * x + y * y),) * 3 for x in axis] for y in axis]))
        _set(prim, 'moonray:texture_filter', Sdf.ValueTypeNames.Int, 1)
    for name, value in inputs.items():
        usd_type = Sdf.ValueTypeNames.Color3f if isinstance(value, tuple) else TYPES[type(value)]
        _set(prim, 'inputs:' + name, usd_type, value)
    # Like Arnold: only sky domes show, unless their Camera is up.
    _set(prim, 'moonray:visible_in_camera', Sdf.ValueTypeNames.Int,
         int(_get(node, 'camera', _get(node, 'aiCamera', 0.0)) > 0))


def _spot(node):
    cone, penumbra = _get(node, 'coneAngle'), _get(node, 'penumbraAngle')
    outer = max(min(cone + 2 * max(penumbra, 0.0), 170.0), 0.1)
    inner = max(cone + 2 * min(penumbra, 0.0), 0.0)
    return {'radius': _get(node, 'aiRadius', 0.0), 'shaping:cone:angle': outer / 2,
            'shaping:cone:softness': 1 - min(inner / outer, 1.0)}


def _area(node):
    return {'width': 2.0, 'height': 2.0}  # sized by its transform


# USD schema and inputs of the light types. Arnold's units for a normalized light: a distant light's intensity is its
# irradiance, a point light's is pi times the radiant intensity.
LIGHTS = {
    'directionalLight': ('DistantLight', lambda node: {'angle': _get(node, 'aiAngle', 0.0)}),
    'pointLight': ('SphereLight', lambda node: {'radius': _get(node, 'aiRadius', 0.0)}),
    'spotLight': ('SphereLight', _spot),
    'areaLight': ('RectLight', _area),
    'aiAreaLight': ('RectLight', _area),
    'aiSkyDomeLight': ('DomeLight', lambda node: {}),
}


# Camera

def write_camera(stage, camera, aspect, shutter):
    shape = next(c for c in [camera, *(cmds.listRelatives(camera, shapes=True, fullPath=True) or ())]
                 if cmds.nodeType(c) == 'camera')
    selection = om.MSelectionList()
    selection.add(shape)
    function = om.MFnCamera(selection.getDagPath(0))
    if any(cmds.getAttr(f'{shape}.{a}') != v for a, v in (
            ('preScale', 1), ('postScale', 1), ('filmTranslateH', 0), ('filmTranslateV', 0), ('filmRollValue', 0))):
        warn(f'{shape}: Pre Scale, Post Scale, Film Translate and Film Roll are not supported')
    pan_zoom = function.panZoomEnabled and function.renderPanZoom
    # Tenths of a scene unit, as USD has them, at the focal length.
    scale = 10.0
    if not function.isOrtho():
        scale = function.focalLength / function.nearClippingPlane
    left, right, bottom, top = (x * scale for x in function.getViewingFrustum(aspect, False, True, pan_zoom))
    prim = _prim(stage, shape)
    for name, value in (('horizontalAperture', right - left), ('horizontalApertureOffset', (left + right) / 2),
                        ('verticalAperture', top - bottom), ('verticalApertureOffset', (bottom + top) / 2)):
        _set(prim, name, Sdf.ValueTypeNames.Float, value)
    for name, value in (('shutter:open', -shutter), ('shutter:close', shutter)):
        _set(prim, name, Sdf.ValueTypeNames.Double, value)


def complete(stage, camera, aspect, shutter, oiiotool, env):
    """Fix a stage mayaUSDExport made of the current scene. Returns the render settings that belong to it."""
    textures = Textures(oiiotool, env)
    settings, paths = materials(stage, textures)
    write_objects(stage, paths)
    write_lights(stage, textures)
    write_camera(stage, camera, aspect, shutter)
    textures.write()
    return settings
