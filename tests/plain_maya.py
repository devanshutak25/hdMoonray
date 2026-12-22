# Shared by tests/test_maya_*.py: Maya nodes as dictionaries, for the translation (dcc/maya/scripts) in plain Python.
import json
import sys
import types
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'dcc/maya/scripts'))

# The attributes of MoonRay's classes. The ND_ ones aren't among the extension's nodes: from MoonRay's own metadata
# (install/core/coredata).
CLASSES = {c['class']: {a['name'] for a in c['attrs']} for c in
           json.loads((ROOT / 'dcc/blender/moonray_hydra/shader_nodes.json').read_text('utf-8'))}
CLASSES.update({name: {'in1', 'in2'} for name in (
    'ND_multiply_color3', 'ND_add_color3', 'ND_subtract_color3', 'ND_max_color3', 'ND_min_color3', 'ND_divide_color3')},
               ND_mix_color3={'bg', 'fg', 'mix'}, ND_normalmap_float={'in', 'scale'},
               ND_bump_vector3={'height', 'scale'})

# What Maya 2026 and MtoA give a new node.
BLACK, GREY, WHITE = (0.0,) * 3, (0.5,) * 3, (1.0,) * 3
LEGACY = dict(color=GREY, diffuse=0.8, transparency=BLACK, incandescence=BLACK, normalCamera=WHITE)
STANDARD = dict(
    base=1.0, baseColor=(0.8,) * 3, diffuseRoughness=0.0, metalness=0.0, specular=1.0, specularColor=WHITE,
    specularRoughness=0.2, specularIOR=1.5, specularAnisotropy=0.0, transmission=0.0, transmissionColor=WHITE,
    subsurface=0.0, subsurfaceColor=WHITE, subsurfaceRadius=WHITE, subsurfaceScale=1.0, coat=0.0, coatColor=WHITE,
    coatRoughness=0.1, coatIOR=1.5, sheen=0.0, sheenColor=WHITE, sheenRoughness=0.3, emission=0.0, emissionColor=WHITE,
    opacity=WHITE, thinWalled=False, normalCamera=WHITE)
LIGHT = dict(color=WHITE, intensity=1.0, aiExposure=0.0, aiNormalize=True, aiUseColorTemperature=False,
             aiColorTemperature=6500.0, aiAov='default')
DEFAULTS = {
    'standardSurface': STANDARD,
    'aiStandardSurface': STANDARD,
    'openPBRSurface': dict(
        baseWeight=1.0, baseColor=(0.8,) * 3, baseDiffuseRoughness=0.0, baseMetalness=0.0, specularWeight=1.0,
        specularColor=WHITE, specularRoughness=0.3, specularIOR=1.5, specularRoughnessAnisotropy=0.0,
        transmissionWeight=0.0, transmissionColor=WHITE, subsurfaceWeight=0.0, subsurfaceColor=(0.8,) * 3,
        subsurfaceRadius=1.0, subsurfaceRadiusScale=(1.0, 0.5, 0.25), coatWeight=0.0, coatColor=WHITE,
        coatRoughness=0.0, coatIOR=1.6, fuzzWeight=0.0, fuzzColor=WHITE, fuzzRoughness=0.5, emissionLuminance=0.0,
        emissionColor=WHITE, geometryOpacity=1.0, geometryThinWalled=False, normalCamera=WHITE),
    'lambert': LEGACY,
    'blinn': dict(LEGACY, specularColor=GREY, eccentricity=0.3),
    'phong': dict(LEGACY, specularColor=GREY, cosinePower=20.0),
    'phongE': dict(LEGACY, specularColor=GREY, roughness=0.5),
    'surfaceShader': dict(outColor=BLACK, outTransparency=BLACK),
    'file': dict(
        fileTextureName='', uvTilingMode=0, computedFileTextureNamePattern='', useFrameExtension=False,
        frameExtension=1, fileHasAlpha=False, alphaIsLuminance=False, alphaGain=1.0, alphaOffset=0.0, colorGain=WHITE,
        colorOffset=BLACK, exposure=0.0, invert=False, colorSpace='sRGB', mirrorU=False, mirrorV=False, stagger=False,
        coverage=(1.0, 1.0), repeatUV=(1.0, 1.0), offset=(0.0, 0.0), translateFrame=(0.0, 0.0), rotateFrame=0.0,
        rotateUV=0.0),
    'aiImage': dict(
        filename='', colorSpace='sRGB', multiply=WHITE, offset=BLACK, sscale=1.0, tscale=1.0, soffset=0.0, toffset=0.0,
        sflip=False, tflip=False, swapSt=False, swrap=0, twrap=0, uvset='', uvcoords=(0.0, 0.0), singleChannel=False,
        useFrameExtension=False, frame=0.0),
    'ramp': {},
    'bump2d': dict(bumpValue=0.0, bumpDepth=1.0, bumpInterp=0),
    'aiBump2d': dict(bumpMap=0.0, bumpHeight=0.01),
    'aiNormalMap': dict(input=BLACK, strength=1.0),
    'displacementShader': dict(displacement=0.0, scale=1.0, vectorDisplacement=BLACK),
    'shadingEngine': {},
    'aiFlat': {},
    'directionalLight': dict(LIGHT, aiAngle=0.0),
    'pointLight': dict(LIGHT, aiRadius=0.0, aiCamera=0.0),
    'spotLight': dict(LIGHT, aiRadius=0.0, coneAngle=40.0, penumbraAngle=0.0),
    'areaLight': dict(LIGHT, normalize=True, aiCamera=0.0),
    'aiAreaLight': dict(LIGHT, normalize=True, exposure=0.0, aiCamera=0.0),
    'aiSkyDomeLight': dict(LIGHT, camera=1.0, format=2),
    'aiMeshLight': dict(LIGHT, lightVisible=False),
}


class Plug(NamedTuple):
    """A connection to an output, as an attribute's value."""
    node: str
    attribute: str


class Scene:
    """Stands in for moonray_usd.py's Scene. A node is a dictionary: its kind, and attributes that aren't default."""

    def __init__(self, **nodes):
        self.nodes, self.warnings = nodes, []

    def warn(self, message):
        self.warnings.append(message)

    def kind(self, node):
        return self.nodes[node]['kind']

    def get(self, node, attribute, default=None):
        defaults = DEFAULTS[self.kind(node)]
        value = self.nodes[node].get(attribute, defaults.get(attribute, default))
        return defaults.get(attribute, default) if isinstance(value, Plug) else value

    def source(self, node, attribute):
        value = self.nodes[node].get(attribute)
        return tuple(value) if isinstance(value, Plug) else None

    def expand(self, path):
        return path


class Textures:
    """Stands in for moonray_textures.py's: writes nothing."""

    def __init__(self):
        self.paths, self.images = [], {}

    def path(self, path, space, tiles=None):
        self.paths.append((path, space, tiles))
        return path + '.tx'

    def bake(self, plug):
        return None if plug.startswith('noise') else plug + '.tx'

    def generated(self, name, pixels):
        self.images[name] = pixels
        return name + '.tx'


def stub_maya():
    """Stands in for Maya's modules, for moonray_maya.py and moonray_textures.py. Returns the messages they show, as
    (display function, text)."""
    shown = []
    show = {name: staticmethod(lambda text, name=name: shown.append((name, text)))
            for name in ('displayInfo', 'displayWarning', 'displayError')}
    modules = {name: types.ModuleType(name) for name in (
        'maya', 'maya.api', 'maya.api.OpenMaya', 'maya.cmds', 'maya.mel')}
    sys.modules.update(modules)
    for name, module in modules.items():
        parent, _, child = name.rpartition('.')
        if parent:
            setattr(modules[parent], child, module)
    modules['maya.api.OpenMaya'].MGlobal = type('MGlobal', (), show)
    modules['maya.cmds'].colorManagementPrefs = lambda **kw: False
    return shown


def warned(scene, *words):
    """Takes the scene's warnings, which must be one for each of the words."""
    warnings, scene.warnings = scene.warnings, []
    assert len(warnings) == len(words) and all(w in m for w, m in zip(words, warnings)), (words, warnings)
