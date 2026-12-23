"""Renders tests/scene_delegate.usda in husk and checks the delegate where it once failed silently: light sets that were
mixed up, formats of render vars, integer primvars, a broken surface shader and a frame that can't start.

  python tests/husk_delegate.py CORE HOUDINI OUT_DIR

The arguments are husk_checks.py's."""
import re
import subprocess
import sys
from pathlib import Path

import numpy as np

import husk_checks
from husk_checks import HERE, HUSK, Rdla, check, near, numbers
from husk_compare import environment, read


def render(core, houdini, out, settings):
    """husk's exit code, and whether it wrote the image"""
    for old in out, out.with_suffix('.rdla'):
        old.unlink(missing_ok=True)
    env = {**environment(houdini, core), 'HDMOONRAY_RDLA_OUTPUT': out.with_suffix('.rdla').as_posix()}
    with open(out.with_suffix('.log'), 'wb') as log:
        code = subprocess.run([HUSK, '-R', 'HdMoonrayRendererPlugin', '-s', f'/Render/{settings}', '-f', '1', '-n', '1',
                               '--threads', '4', '-o', str(out), str(HERE / 'scene_delegate.usda')],
                              env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                              timeout=200).returncode
    return code, out.is_file()


def main():
    core, houdini, out = (Path(p).resolve() for p in sys.argv[1:4])
    out.mkdir(parents=True, exist_ok=True)

    image = out / 'delegate.exr'
    result = render(core, houdini, image, 'settings')
    check('renders', result == (0, True), result)
    s = Rdla(image.with_suffix('.rdla'))
    lights = {tuple(sorted(re.findall(r'/lights/(\w+)', v['']))) for (c, n), v in s.objects.items() if c == 'LightSet'}
    check('each mesh has its own lights', {('M1', 'M4'), ('M2', 'M3')} <= lights, lights)
    ids = s.objects.get(('UserData', '/a.primvars:ids'), {})
    check('integer primvars keep their values', near(numbers(ids.get('float_values_0', '')), [7]), ids)
    layer = s.get('Layer', 'defaultLayer').get('', '')
    broken = [line for line in layer.splitlines() if '"/broken"' in line]
    check('a broken surface shader shows', len(broken) == 1 and 'errorMaterial' in broken[0], broken)

    if result[1]:
        pixels = read(image)
        largest = {'half': 65504, 'byte': 1}
        for name, whole, channels, error in (('beauty_half.', '', 'RGBA', 1e-3), ('beauty_byte.', '', 'RGB', 1 / 255),
                                             ('N_half.', 'N_float.', 'xyz', 1e-3), ('Z_half.', 'Z_float.', 'Z', 1e-3)):
            limit, off = largest[name[-5:-1]], []
            for c in channels:
                a, b = pixels[name + c], pixels[whole + c]
                a, b = a[np.abs(b) <= limit], b[np.abs(b) <= limit]
                off.append(float((np.abs(a - b) / np.maximum(1, np.abs(b))).max()) if b.any() else 'black')
            check(f'{name}{channels} holds what the whole floats do', all(o != 'black' and o <= error for o in off), off)

    code, written = render(core, houdini, out / 'fails.exr', 'tooManyIds')
    check('husk fails when the frame does', code != 0 and not written, (code, written))
    print('MOONRAY_TEST_OK' if not husk_checks.failed else f'{husk_checks.failed} failures')
    return not husk_checks.failed


if __name__ == '__main__':
    sys.exit(not main())
