"""Renders tests/scene_geometry.usda in husk and checks the pixels: mesh lights, light filters and multipliers, curves,
primvar types, instances and geometry subsets.

  python tests/husk_geometry.py CORE HOUDINI OUT_DIR [room ...]

The arguments are husk_checks.py's. HDMOONRAY_RENDERER: another render delegate for the images (BRAY_HdKarma), to see
where MoonRay differs; it fails those checks that Karma does otherwise."""
import concurrent.futures
import os
import re
import subprocess
import sys
from pathlib import Path

import numpy as np

import husk_checks
from husk_checks import HERE, HUSK, Rdla, check, near, numbers
from husk_compare import environment, read

SIZE = 64
RENDERER = os.environ.get('HDMOONRAY_RENDERER', 'HdMoonrayRendererPlugin')
CURVES = ('catmullRom', 'catmullRomPinned', 'catmullRomPeriodic', 'bsplinePinned', 'bsplinePeriodic', 'bezierPeriodic',
          'linearPeriodic', 'varyingWidth')
ROOMS = ['lampAlone', 'lampSeen', 'lampGlow', 'lampLinked', 'geometryLight', 'unfiltered', 'filtered', 'multipliers',
         'diffuseOnly', 'specularOnly', 'mixed', *(c + e for c in CURVES for e in ('', 'Equal')), 'primvars',
         'linkedInstances', 'hiddenInstancer', 'tintedInstances', 'animatedSubset', 'loop']


def render(room, core, houdini, out):
    """RGB of the room, of both frames if it is animated"""
    frames = 2 if room == 'animatedSubset' else 1
    images = [out / f'{room}.{f}.exr' for f in range(1, frames + 1)]
    rdla = out / f'{room}.rdla'
    for old in *images, rdla:
        old.unlink(missing_ok=True)
    env = {**environment(houdini, core), 'HDMOONRAY_RDLA_OUTPUT': rdla.as_posix()}
    for _ in range(3):
        with open(out / f'{room}.log', 'wb') as log:
            code = subprocess.run([HUSK, '-R', RENDERER, '-c', f'/{room}/camera', '-r', str(SIZE), str(SIZE), '-f', '1',
                                   '-n', str(frames), '--threads', '4', '-o', str(out / f'{room}.$F.exr'),
                                   str(HERE / 'scene_geometry.usda')], env=env, stdin=subprocess.DEVNULL, stdout=log,
                                  stderr=subprocess.STDOUT, timeout=300).returncode
        # Now and then husk aborts when it ends, after the images: USD frees its cached stages with TBB, too late.
        if code != 0xC0000409 or not all(i.is_file() for i in images):
            break
    if code or not all(i.is_file() for i in images):
        return f'exit code {code}'
    result = []
    for image in images:
        pixels = read(image)
        colors = {n[-1]: p for n, p in pixels.items() if n.rpartition('.')[2] in ('R', 'G', 'B')}
        result.append(np.stack([colors[c] for c in 'RGB'], -1))
    return np.stack(result)


def at(image, x, y, size=0.5):
    """The mean colour around a point of the plane z = 0, 12 units wide in the image"""
    column, row, half = (6 + x) / 12 * SIZE, (6 - y) / 12 * SIZE, size / 12 * SIZE
    return image[round(row - half):round(row + half), round(column - half):round(column + half)].mean((0, 1))


def main():
    core, houdini, out = (Path(p).resolve() for p in sys.argv[1:4])
    out.mkdir(parents=True, exist_ok=True)
    rooms = sys.argv[4:] or ROOMS
    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        images = dict(zip(rooms, pool.map(lambda r: render(r, core, houdini, out), rooms)))
    for room, image in images.items():
        check(f'{room} renders', not isinstance(image, str), image)
    images = {room: image for room, image in images.items() if not isinstance(image, str)}

    def colors(what, room, points, expected, error, frame=0):
        """The colours at points of a room, or their ratio to those of another one if room is a pair"""
        pair = room if isinstance(room, tuple) else (room,)
        if any(r not in images for r in pair):
            return
        found = [[at(images[r][frame], *p) for p in points] for r in pair]
        found = np.array(found[0]) if len(pair) == 1 else np.array(found[0]) / np.maximum(found[1], 1e-6)
        check(what, np.abs(found - np.array(expected)).max() <= error, found.round(4).tolist())

    # What Karma CPU has there for the intensity 3 * (1, 0.5, 0.25)
    side, lamp = (-4.5, 0), (0, 0, 0.3)
    light = np.array([0.0116, 0.0058, 0.0029])
    for room in 'lampAlone', 'geometryLight', 'lampSeen':
        colors(f'{room}: the mesh lights the wall', room, [side], [light], 5e-4)
    colors("lampGlow: the light has the colour of the material's glow", 'lampGlow', [side], [light * (0.2, 0.6, 0.1)],
           2e-4)
    # MoonRay adds a light to what is behind it: the wall, 0.17 there.
    colors('lampAlone: the camera sees the light', 'lampAlone', [lamp], [(3, 1.5, 0.75)], 0.25)
    for room in 'lampSeen', 'lampGlow':
        colors(f'{room}: the camera sees the material', room, [lamp], [(0.2, 0.6, 0.1)], 0.02)
    colors('lampLinked: the mesh lights what it is linked to', 'lampLinked', [side, (4.5, 0)], [light, (0, 0, 0)], 5e-4)

    colors('light filters keep their class and settings', ('filtered', 'unfiltered'), [(0, 0), (4, 4)],
           [(0.5, 0.25, 0.125)] * 2, 0.02)

    middle = [(0, 0), (4, 0)]
    if all(r in images for r in ('multipliers', 'diffuseOnly', 'specularOnly', 'mixed')):
        whole, diffuse, specular, mixed = ([at(images[r][0], *p) for p in middle] for r in
                                           ('multipliers', 'diffuseOnly', 'specularOnly', 'mixed'))
        whole, diffuse, specular, mixed = map(np.array, (whole, diffuse, specular, mixed))
        check('a light without specular lights diffusely', np.ptp(diffuse / (0.5, 0.1, 0.1), -1).max() < 0.003, diffuse)
        check('a light without diffuse has no colour of the surface', np.ptp(specular, -1).max() < 0.003, specular)
        for name, image, a, b in ('whole', whole, 1, 1), ('mixed', mixed, 0.25, 2):
            sums = a * diffuse + b * specular
            check(f'multipliers {a} and {b}', (np.abs(image / sums - 1) < 0.05).all(), (image / sums).tolist())

    for room in CURVES:
        if room not in images or room + 'Equal' not in images:
            continue
        a, b = images[room][0], images[room + 'Equal'][0]
        check(f'{room} is the curve with these vertices', b.any() and np.abs(a - b).mean() < 0.02 * b.mean(),
              (float(np.abs(a - b).mean()), float(b.mean())))

    plates = [(-5 + 2 * i, 0) for i in range(6)]
    colors('colours of every type reach a shader', 'primvars', plates,
           [(0, 1, 0), (0, 0, 1), (1, 1, 0), (0, 1, 1), (1, 0, 1), (1, 1, 1)], 0.02)
    colors('light links of instances', 'linkedInstances', [(-3, 0), (0, 0), (3, 0)],
           [(0, 0, 0.5), (0.5, 0.5, 0.5), (0.5, 0, 0.5)], 0.02)
    colors('an invisible instancer', 'hiddenInstancer', [(-3, 0), (0, 0), (3, 0)], [(0, 0, 0)] * 3, 0)
    colors('primvars of instances with materials per subset', 'tintedInstances',
           [(x, y) for y in (-2, 2) for x in (-3, 0, 3)], [(1, 0, 0)] * 3 + [(0, 1, 0), (0, 0, 1), (1, 1, 0)], 0.02)
    for frame, expected in enumerate([[(1, 0, 0), (0.5, 0.5, 0.5)], [(0.5, 0.5, 0.5), (1, 0, 0)]]):
        colors(f'an animated subset in frame {frame + 1}', 'animatedSubset', [(0, -2), (0, 2)], expected, 0.02, frame)

    if 'primvars' in images and RENDERER.startswith('HdMoonray'):
        s = Rdla(out / 'primvars.rdla')
        for name, key, values in (('aHalf', 'float', [0.5]), ('aDouble', 'float', [0.25]), ('aVec2', 'vec2f', [1, 2]),
                                  ('aMatrix', 'mat4f', [1, 0, 0, 0, 0, 2, 0, 0, 0, 0, 3, 0, 4, 5, 6, 1])):
            data = s.objects.get(('UserData', f'/primvars/p0.primvars:{name}'), {})
            found = numbers(re.sub('(Vec2|Mat4)', '', data.get(f'{key}_values_0', '')))
            check(f'primvar {name}', near(found, values), data)
    if 'mixed' in images and RENDERER.startswith('HdMoonray'):
        s = Rdla(out / 'mixed.rdla')
        labels = [v.get('label') for (c, n), v in s.objects.items() if c == 'SphereLight' and n.startswith('/mixed/')]
        check("Karma's light path tag is the label of both lights", labels == ['"key"'] * 2, labels)
    if 'loop' in images and RENDERER.startswith('HdMoonray'):
        log = (out / 'loop.log').read_bytes().replace(b'\0', b'').decode('utf-8', 'replace')
        check('a warning about Loop subdivision', 'no Loop subdivision' in log)
    print('MOONRAY_TEST_OK' if not husk_checks.failed else f'{husk_checks.failed} failures')
    return not husk_checks.failed


if __name__ == '__main__':
    sys.exit(not main())
