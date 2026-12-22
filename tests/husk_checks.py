"""Renders tests/scene_checks.usda in husk and checks the scene MoonRay got (its RDLA dump):

  python tests/husk_checks.py CORE HOUDINI OUT_DIR

CORE and HOUDINI are the install folders of MoonRay core and of the Houdini delegate.
HDMOONRAY_HUSK: another husk.exe."""
import os
import re
import subprocess
import sys
from math import cos, pi
from pathlib import Path

from husk_compare import HERE, HUSK, ROOT, read

failed = 0


def check(what, ok, found=''):
    global failed
    failed += not ok
    print(f"{'ok  ' if ok else 'FAIL'} {what}{'' if ok else f': found {found}'}")


def numbers(text):
    return [float(n) for n in re.findall(r'-?\d+\.?\d*(?:e-?\d+)?', text)]


def near(a, b, error=1e-3):
    return len(a) == len(b) and all(abs(x - y) <= error for x, y in zip(a, b))


class Rdla:
    def __init__(self, path):
        self.objects = {}
        for cls, name, body in re.findall(r'^(\w+)(?:\("([^"]*)"\))? \{\n(.*?)^\}', path.read_text(), re.S | re.M):
            # A long value goes on in deeper lines.
            attrs = re.findall(r'^    \["([^"]+)"\] = (.*?),?\n(?=    \["|\Z)', body, re.S | re.M)
            self.objects[cls, name] = {k.replace(' ', '_'): v for k, v in attrs}
            self.objects[cls, name][''] = body

    def get(self, cls, part=''):
        """The attributes of the only object of a class with part in its name, {} if there is none"""
        found = [v for (c, n), v in self.objects.items() if c == cls and part in n]
        return found[0] if len(found) == 1 else {}


def render(core, houdini, out, *args):
    out.with_suffix('.rdla').unlink(missing_ok=True)
    env = dict(os.environ)
    folders = [houdini / 'bin', core / 'bin', ROOT / 'build/vcpkg_installed/x64-windows/bin', ROOT / 'tools/oidn/bin']
    env['PATH'] = os.pathsep.join(map(str, (*folders, env['PATH'])))
    env.update(PXR_PLUGINPATH_NAME=str(houdini / 'plugin/pxr'), RDL2_DSO_PATH=str(core / 'rdl2dso'),
               MOONRAY_CLASS_PATH=str(core / 'coredata'), HDMOONRAY_RDLA_OUTPUT=out.with_suffix('.rdla').as_posix())
    with open(out.with_suffix('.log'), 'wb') as log:
        code = subprocess.run([HUSK, '-R', 'HdMoonrayRendererPlugin', '-r', '64', '48', '-f', '10',
                               '-n', '1', '--threads', '4', *args, '-o', str(out), str(HERE / 'scene_checks.usda')],
                              env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                              timeout=200).returncode
    check(f'{out.stem} renders', code == 0 and out.is_file(), f'exit code {code}')
    return Rdla(out.with_suffix('.rdla'))


def x_of(matrices):
    """The x of each matrix's translation"""
    return numbers(re.sub(r'(Mat4|Vec3)', '', matrices))[12::16]


def main():
    core, houdini, out = (Path(p).resolve() for p in sys.argv[1:4])
    out.mkdir(parents=True, exist_ok=True)
    for camera, (a, b), points in (('/centered', (-0.25, 0.25), (-1.5, -0.5)), ('/forward', (0, 1), (-1, 5))):
        s = render(core, houdini, out / f'{camera[1:]}.exr', '-c', camera)
        variables = s.get('SceneVariables')
        # The other camera has another shutter: it must not count.
        check(f'{camera}: motion steps', near(numbers(variables.get('motion_steps', '-1, 0')), [a, b]),
              variables.get('motion_steps'))
        bend = s.get('RdlMeshGeometry', '/bend')
        ends = [numbers(re.sub('Vec3', '', bend.get(f'vertex_list_{i}', '')))[:1] for i in (0, 1)]
        check(f'{camera}: points at both ends of the shutter', near(sum(ends, []), points), ends)
        for name in 'keyed', 'velocity':
            i = s.get('RdlInstancerGeometry', name)
            ends = [x_of(i.get(key, '')) for key in ('xform_list', 'xform_list_1')]
            check(f'{camera}: {name} instances', near(sum(ends, []), [a, b]), ends)
        ends = x_of(s.get('RdlInstancerGeometry', 'carried').get('node_xform', ''))
        check(f'{camera}: moving instancer', near(ends, [a, b]), ends)
        cosines = [numbers(re.sub('Mat4', '', s.get('RdlInstancerGeometry', 'turning').get(key, '')))[:1]
                   for key in ('xform_list', 'xform_list_1')]  # 90 degrees per frame
        check(f'{camera}: turning instances', near(sum(cosines, []), [cos(a * pi / 2), cos(b * pi / 2)]), cosines)
        light = s.get('SphereLight', 'moving')
        check(f'{camera}: moving light',
              near(x_of(light.get('node_xform', '')), [a, b]) and light.get('mb') == 'true', light)

    check('frame and fps', variables.get('frame') == '10' and variables.get('fps') == '30', variables)
    sets = {n: v[''] for (c, n), v in s.objects.items() if c == 'LightSet' and 'MeshLight' not in n}
    check('light linking', sorted('/lights/moving' in v for v in sets.values()) == [False, True], sets)
    check('a light with a cone is a spot', bool(s.get('SpotLight', 'spot')))
    sun, wide = (s.get('DistantLight', n) for n in ('/sun', 'wideSun'))
    check("a normalized sun's intensity is its irradiance", sun.get('normalized') != 'false' and
          near(numbers(sun.get('intensity', '')), [3 / pi]), sun)
    check("a wide sun's is its radiance",
          wide.get('normalized') == 'false' and near(numbers(wide.get('intensity', '')), [3]), wide)
    check('UsdPreviewSurface displacement', near(numbers(s.get('NormalDisplacement').get('height', '')), [0.125]))
    check('adaptive tessellation at husk\'s complexity', numbers(bend.get('adaptive_error', '0')) == [1], bend)
    # 65536 quads for each of its faces otherwise
    ball = s.get('RdlMeshGeometry', '/carried')
    check('limited tessellation of instanced meshes', 8 <= numbers(ball.get('mesh_resolution', '256'))[0] <= 64, ball)
    cube = s.get('RdlMeshGeometry', '/keyed')
    check('a cube is no subdivision surface', cube.get('is_subd') == 'false', cube)

    s = render(core, houdini, out / 'noblur.exr', '-c', '/forward', '--disable-motionblur')
    check('--disable-motionblur', s.get('SceneVariables').get('enable_motion_blur') == 'false')

    s = render(core, houdini, out / 'aovs.exr', '-s', '/Render/settings')
    results = {n: v.get('result') for (c, n), v in s.objects.items() if c == 'RenderOutput'}
    check('AOVs hold the source of their render vars', results.get('/_outputs/N') == '"state variable"' and
          results.get('/_outputs/lpe:C<RD>L') == '"light aov"' and results.get('cryptomatte') == '"cryptomatte"' and
          results.get('/_outputs/primvars:displayColor') == '"primitive attribute"', results)
    check('Cryptomatte ids', ('UserData', '/bend.primvars:prim_id') in s.objects)
    check('render settings', s.get('SceneVariables').get('pixel_samples') == '3', s.get('SceneVariables'))
    pixels = read(out / 'aovs.exr')
    check('AOVs in the asked formats', all(abs(p).max() < 1e3 for n, p in pixels.items()
                                           if not n.startswith(('rendervar5', 'rendervar6'))),
          {n: float(abs(p).max()) for n, p in pixels.items()})
    check('"cryptomatte" is its first layer',
          'rendervar6.R' in pixels and
          all((pixels[f'rendervar5.{c}'] == pixels[f'rendervar6.{c}']).all() for c in 'RGBA'), sorted(pixels))
    print('MOONRAY_TEST_OK' if not failed else f'{failed} failures')
    return not failed


if __name__ == '__main__':
    sys.exit(not main())
