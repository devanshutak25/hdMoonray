"""Renders ramps in husk as Houdini writes them, one interpolation token for all points, and checks the pixels and the lists
MoonRay gets, with fewer and more points than the shaders' defaults:

  python tests/husk_ramps.py CORE HOUDINI OUT_DIR

The arguments are husk_checks.py's."""
import re
import subprocess
import sys
from pathlib import Path

import numpy as np

import husk_checks
from husk_checks import HUSK, Rdla, check, near, numbers
from husk_compare import environment, read
from husk_geometry import finished

WIDTH, STRIP = 128, 8  # pixels
RED, GREEN, BLUE, WHITE = (1, 0, 0), (0, 1, 0), (0, 0, 1), (1, 1, 1)
SEVEN = [0, 0.1, 0.3, 0.45, 0.6, 0.8, 1], [RED, GREEN, BLUE, WHITE, RED, BLUE, GREEN]
THREE = [0, 0.4, 1], [RED, GREEN, BLUE]
# A strip of the image each: positions (None: not in the scene, so RampMap's own four grey points), colours, interpolation
# (a token, numbers or None).
RAMPS = {
    'twoLinear': ([0, 1], [RED, GREEN], 'linear'),
    'twoConstant': ([0, 0.5], [RED, GREEN], 'constant'),
    'sevenLinear': (*SEVEN, 'linear'),
    'sevenConstant': (*SEVEN, 'constant'),
    'defaultPoints': (None, None, 'linear'),
    'noInterpolation': (*SEVEN, None),
    'numbers': (*THREE, [1, 0, 1]),
    'tooFewNumbers': (*THREE, [1]),
    **{f'{name}{twin}': (*THREE, [number] * 3 if twin else name.replace('Rom', '-rom'))
       for name, number in (('hermite', 4), ('bezier', 4), ('bspline', 4), ('catmullRom', 5)) for twin in ('', 'Numbers')},
}
CONSTANT, LINEAR = 0, 1
EXPECTED = {  # interpolation of each point
    'twoLinear': [LINEAR] * 2, 'twoConstant': [CONSTANT] * 2, 'sevenLinear': [LINEAR] * 7, 'sevenConstant': [CONSTANT] * 7,
    'defaultPoints': [LINEAR] * 4, 'noInterpolation': [CONSTANT] * 7, 'numbers': [LINEAR, CONSTANT, LINEAR],
    'tooFewNumbers': [LINEAR] * 3}
DEFAULT = [0, 0.25, 0.75, 1], [(v, v, v) for v in (0, 0.25, 0.75, 1)]
MANY = [i / 11 for i in range(12)]  # MoonRay's ramps hold 10


def usd(kind, name, value):
    return '' if value is None else f'{kind} inputs:{name} = {str(value) if kind != "token" else chr(34) + value + chr(34)}\n'


def interpolation(value, name='interpolations'):
    return usd('int[]' if isinstance(value, list) else 'token', name, value)


def shader(name, shader_class, inputs):
    return f'def Shader "{name}" {{\nuniform token info:id = "{shader_class}"\ntoken outputs:out\n{inputs}}}\n'


def quad(name, bottom, top):
    return (f'def Mesh "{name}" (prepend apiSchemas = ["MaterialBindingAPI"]) {{\nint[] faceVertexCounts = [4]\n'
            'int[] faceVertexIndices = [0, 1, 2, 3]\nuniform token subdivisionScheme = "none"\n'
            f'point3f[] points = [(-1, {bottom}, -1), (1, {bottom}, -1), (1, {top}, -1), (-1, {top}, -1)]\n'
            'texCoord2f[] primvars:st = [(0, 0), (1, 0), (1, 1), (0, 1)] (interpolation = "vertex")\n'
            f'rel material:binding = </materials/{name}>\n}}\n')


def material(name, terminal, *shaders):
    return (f'def Material "{name}" {{\ntoken outputs:moonray:{terminal}.connect = </materials/{name}/root.outputs:out>\n'
            + ''.join(shaders) + '}\n')


def ramp_material(name, positions, colors, kind):
    return material(name, 'surface', shader('root', 'DwaBaseMaterial', (
        'color3f inputs:albedo = (0, 0, 0)\nfloat inputs:specular = 0\nbool inputs:show_emission = 1\n'
        f'color3f inputs:emission.connect = </materials/{name}/ramp.outputs:out>\n')), shader('ramp', 'RampMap', (
            'token inputs:ramp_type = "u"\ntoken inputs:space = "texture"\n' + usd('float[]', 'positions', positions)
            + usd('color3f[]', 'colors', colors) + interpolation(kind))))


# What only the lists tell: the other shaders with ramps, some of floats
OTHERS = {
    # As Houdini writes a new Base Material: the ramp at its default
    'base': material('base', 'surface', shader('root', 'DwaBaseMaterial', (
        'color3f[] inputs:iridescence_colors = [(1, 0, 0), (1, 1, 0), (0, 1, 0), (0, 1, 1), (0, 0, 1), (1, 0, 1), (1, 0, 0)]\n'
        'float[] inputs:iridescence_positions = [0, 0.167, 0.333, 0.5, 0.667, 0.833, 1]\n'
        'int inputs:iridescence_ramp = 7\n') + interpolation('hermite', 'iridescence_interpolations'))),
    'many': material('many', 'surface', shader('root', 'DwaBaseMaterial', (
        usd('color3f[]', 'iridescence_colors', [RED, GREEN] * 6) + usd('float[]', 'iridescence_positions', MANY)
        + 'float inputs:iridescence = 1\n' + interpolation('linear', 'iridescence_interpolations')))),
    'toon': material('toon', 'surface', shader('root', 'DwaToonMaterial', (
        usd('color3f[]', 'colors', [RED, GREEN]) + usd('float[]', 'positions', [0, 0.5]) + interpolation('constant')
        + usd('float[]', 'toon_specular_positions', [0, 0.1, 0.2, 0.3, 1])
        + usd('float[]', 'toon_specular_values', [1, 0.5, 0.4, 0.2, 0])
        + interpolation('linear', 'toon_specular_interpolations')))),
    'fog': material('fog', 'volume', shader('root', 'BaseVolume', (
        usd('float[]', 'densities', [0, 1, 0]) + usd('float[]', 'density_distances', [0, 0.5, 1])
        + interpolation('catmull-rom', 'density_interpolations')))),
}


def scene(path):
    height = 2 * STRIP * len(RAMPS) / WIDTH  # the camera sees two units in width
    step = height / len(RAMPS)
    path.write_text(f'''#usda 1.0
(
upAxis = "Y"
)
def Camera "camera" {{
float focalLength = 10
float horizontalAperture = 20
float verticalAperture = {10 * height}
float2 clippingRange = (0.1, 100)
}}
''' + ''.join(quad(name, height / 2 - (i + 1) * step, height / 2 - i * step) for i, name in enumerate(RAMPS))
                    # Out of the camera's sight
                    + ''.join(quad(name, 10 + i, 10.5 + i) for i, name in enumerate(OTHERS))
                    + 'def Scope "materials" {\n' + ''.join(ramp_material(n, *r) for n, r in RAMPS.items())
                    + ''.join(OTHERS.values()) + '}\n')


def render(core, houdini, out):
    """(exit code, whether the image is whole, log)"""
    scene(out.with_suffix('.usda'))
    env = {**environment(houdini, core), 'HDMOONRAY_RDLA_OUTPUT': out.with_suffix('.rdla').as_posix()}
    for _ in range(3):
        for old in out, out.with_suffix('.rdla'):
            old.unlink(missing_ok=True)
        with open(out.with_suffix('.log'), 'wb') as log:
            code = subprocess.run([HUSK, '-R', 'HdMoonrayRendererPlugin', '-c', '/camera', '-r', str(WIDTH),
                                   str(STRIP * len(RAMPS)), '-f', '1', '-n', '1', '--threads', '4', '--headlight', 'none',
                                   '-o', str(out), str(out.with_suffix('.usda'))], env=env, stdin=subprocess.DEVNULL,
                                  stdout=log, stderr=subprocess.STDOUT, timeout=300).returncode
        text = out.with_suffix('.log').read_bytes().replace(b'\0', b'').decode('utf-8', 'replace')
        # As in husk_geometry.py: now and then husk aborts when it ends, after the image.
        if code != 0xC0000409 or not finished(out) or 'Fatal' in text:
            break
        print('note: husk aborted at exit, with its image finished', flush=True)
    return code, finished(out), text


def values(positions, colors, kinds):
    """(the ramp at the pixels of a strip, which of them are away from its points)"""
    u = (np.arange(WIDTH) + 0.5) / WIDTH
    positions, colors = np.array(positions), np.array(colors, float)
    left = np.clip(np.searchsorted(positions, u, 'right') - 1, 0, len(positions) - 1)
    right = np.minimum(left + 1, len(positions) - 1)
    t = (u - positions[left]) / np.maximum(positions[right] - positions[left], 1e-6)
    t = np.where((np.array(kinds)[left] == LINEAR) & (right > left), t, 0)[:, None]
    # The pixel filter mixes the sides of a point, and what is beyond the image's ends.
    away = np.abs(u[:, None] - [0, *positions, 1]).min(1) > 3 / WIDTH
    return colors[left] * (1 - t) + colors[right] * t, away


def main():
    core, houdini, out = (Path(p).resolve() for p in sys.argv[1:4])
    out.mkdir(parents=True, exist_ok=True)
    image = out / 'ramps.exr'
    code, whole, log = render(core, houdini, image)
    check('renders', code == 0 and whole, f'exit code {code}, image {"" if whole else "not "}finished')
    wrong = [line for line in log.splitlines() if re.search(r'cannot convert|[Rr]amp.*(same size|failed|Unsupported)', line)]
    check('no error about a ramp', not wrong, wrong[:4])
    check('says that it leaves out points', 'iridescence_ramp has 12 points' in log)
    if not whole:
        return False

    pixels = read(image)
    channels = {n[-1]: p for n, p in pixels.items() if n.rpartition('.')[2] in ('R', 'G', 'B')}
    rgb = np.stack([channels[c] for c in 'RGB'], -1)
    strips = {name: rgb[i * STRIP + 3:(i + 1) * STRIP - 3].mean(0) for i, name in enumerate(RAMPS)}
    for name, kinds in EXPECTED.items():
        positions, colors = RAMPS[name][:2] if RAMPS[name][0] else DEFAULT
        expected, away = values(positions, colors, kinds)
        off = np.abs(strips[name] - expected)[away].max()
        check(f'{name}: the pixels are the ramp', off < 0.02, off)
    for name in ('hermite', 'bezier', 'bspline', 'catmullRom'):
        off = np.abs(strips[name] - strips[name + 'Numbers']).max()
        check(f'{name}: the pixels of its number', off < 0.02 and strips[name].max() > 0.5, off)
    linear = np.abs(strips['twoLinear'] - strips['twoConstant']).mean()
    check('the interpolation shows', linear > 0.1, linear)

    s = Rdla(image.with_suffix('.rdla'))
    default = s.get('DwaBaseMaterial', '/base/')
    # A dump leaves out what is at its default.
    check('a default Base Material keeps its ramp',
          default and near(numbers(default.get('iridescence_interpolations', '4 ' * 7)), [4] * 7), default)
    for what, cls, part, attr, expected in (
            ('points after the tenth are left out', 'DwaBaseMaterial', '/many/', 'iridescence_positions', MANY[:10]),
            ('with their colours', 'DwaBaseMaterial', '/many/', 'iridescence_colors', [1, 0, 0, 0, 1, 0] * 5),
            ('and interpolations', 'DwaBaseMaterial', '/many/', 'iridescence_interpolations', [1] * 10),
            ('two colours of a toon ramp', 'DwaToonMaterial', '/toon/', 'interpolations', [0, 0]),
            ('five floats of a toon ramp', 'DwaToonMaterial', '/toon/', 'toon_specular_interpolations', [1] * 5),
            ("three floats of a volume's ramp", 'BaseVolume', '/fog/', 'density_interpolations', [5] * 3)):
        text = re.sub(r'Rgb|Vec3f', '', s.get(cls, part).get(attr, ''))
        check(what, near(numbers(text), expected), text)
    print('MOONRAY_TEST_OK' if not husk_checks.failed else f'{husk_checks.failed} failures')
    return not husk_checks.failed


if __name__ == '__main__':
    sys.exit(not main())
