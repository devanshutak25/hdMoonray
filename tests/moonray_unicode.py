"""Renders with moonray.exe, converts and denoises, in a folder that isn't ASCII:

  python tests/moonray_unicode.py CORE OUT_DIR

CORE is the install folder of MoonRay core. Prints MOONRAY_TEST_OK."""
import os
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np

from husk_compare import ROOT, environment, read

SCENE = '''PerspectiveCamera("cam") {{ ["node_xform"] = translate(0, 0, 3) }}
EnvLight("light") {{ ["visible_in_camera"] = "force off" }}
LightSet("lights") {{ EnvLight("light") }}
ImageMap("map") {{ ["texture"] = "{texture}" }}
DwaEmissiveMaterial("red") {{ ["emission"] = bind(ImageMap("map")) }}
RdlMeshGeometry("quad") {{
    ["vertex_list_0"] = {{Vec3(-9, -9, 0), Vec3(9, -9, 0), Vec3(9, 9, 0), Vec3(-9, 9, 0)}},
    ["uv_list"] = {{Vec2(0, 0), Vec2(1, 0), Vec2(1, 1), Vec2(0, 1)}},
    ["vertices_by_index"] = {{0, 1, 2, 3}}, ["face_vertex_count"] = {{4}}, ["is_subd"] = false,
}}
GeometrySet("all") {{ RdlMeshGeometry("quad") }}
Layer("layer") {{ {{RdlMeshGeometry("quad"), "", DwaEmissiveMaterial("red"), LightSet("lights")}} }}
SceneVariables {{ ["camera"] = PerspectiveCamera("cam"), ["layer"] = Layer("layer"), ["image_width"] = 32,
    ["image_height"] = 24, ["pixel_samples"] = 2 }}
'''


def main():
    core, out = (Path(p).resolve() for p in sys.argv[1:3])
    env = environment(core, core)
    failed = 0

    def check(what, ok, found=''):
        nonlocal failed
        failed += not ok
        print(f"{'ok  ' if ok else 'FAIL'} {what}{'' if ok else f': found {found}'}")

    def run(name, *args):
        r = subprocess.run([str(core / f'bin/{name}.exe'), *map(str, args)], env=env, stdin=subprocess.DEVNULL,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=200)
        return r.returncode, r.stdout.decode('utf-8', 'replace')[-600:]

    oiiotool = ROOT / 'build/vcpkg_installed/x64-windows/tools/openimageio/oiiotool.exe'
    for folder in 'ascii', 'José Ž 雪':
        d = out / folder
        shutil.rmtree(d, ignore_errors=True)
        d.mkdir(parents=True)
        # Made in ASCII: this is no test of oiiotool.
        subprocess.run([str(oiiotool), '--pattern', 'constant:color=0.8,0.1,0.2', '64x64', '3', '-d', 'half', '-otex',
                        str(out / 'plain.tx')], env=env, check=True)
        for tile in 'plain.tx', 'tile.1001.tx':
            shutil.copy(out / 'plain.tx', d / tile)
        for texture in 'plain.tx', 'tile.<UDIM>.tx':
            scene, image = d / 'scene.rdla', d / 'image.exr'
            scene.write_text(SCENE.format(texture=(d / texture).as_posix()), 'utf-8')
            image.unlink(missing_ok=True)
            result = run('moonray', '-in', scene, '-out', image, '-threads', '2', '-exec_mode', 'scalar')
            pixel = [round(float(read(image)[c].mean()), 2) for c in 'RGB'] if image.is_file() else None
            check(f'{folder}: moonray with {texture}', pixel == [0.8, 0.1, 0.2], (pixel, result))
        for a, b in ('scene.rdla', 'scene.rdlb'), ('scene.rdlb', 'again.rdla'):
            result = run('rdl2_convert', '-i', d / a, '-o', d / b)
            check(f'{folder}: rdl2_convert to {b}', (d / b).is_file(), result)
        result = run('denoise', '-in', d / 'image.exr', '-out', d / 'denoised.exr')
        check(f'{folder}: denoise', (d / 'denoised.exr').is_file(), result)
    print('MOONRAY_TEST_OK' if not failed else f'{failed} failures')
    return not failed


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    sys.exit(not main())
