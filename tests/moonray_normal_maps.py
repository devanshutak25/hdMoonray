"""Normal maps on mirrored texture coordinates, in moonray.exe: two floors with the same map, one with its U mirrored,
have to look the same.
  python tests/moonray_normal_maps.py [MoonRay's install folder] [output folder]
Needs OpenImageIO for Python."""
import os
import subprocess
import sys
from pathlib import Path

import OpenImageIO as oiio

ROOT = Path(__file__).resolve().parent.parent
core = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT / 'install/core').resolve()
out = Path(sys.argv[2] if len(sys.argv) > 2 else ROOT / 'build/tests/normal_maps').resolve()
out.mkdir(parents=True, exist_ok=True)
env = {**os.environ, 'RDL2_DSO_PATH': str(core / 'rdl2dso'), 'MOONRAY_CLASS_PATH': str(core / 'coredata'),
       'PATH': os.pathsep.join([str(core / 'bin'), str(ROOT / 'build/vcpkg_installed/x64-windows/bin'),
                                os.environ['PATH']])}
SLOPE = 0.5, 0.8, 0.9  # towards +V
image = oiio.ImageBuf(oiio.ImageSpec(64, 64, 3, oiio.HALF))
oiio.ImageBufAlgo.fill(image, SLOPE)
texture = (out / 'slope.tx').as_posix()
assert oiio.ImageBufAlgo.make_texture(oiio.MakeTxTexture, image, texture), oiio.geterror()

MAPS = {'ND_normalmap_float': f'["in"] = Vec3({", ".join(map(str, SLOPE))}),',
        'ND_hextilednormalmap_vector3': f'["file"] = "{texture}", ["rotation"] = 0,'}


def floor(name, x, mirrored):
    u = (1, 0, 0, 1) if mirrored else (0, 1, 1, 0)
    corners = ((x, -1), (x + 1, -1), (x + 1, 1), (x, 1))
    return f'''RdlMeshGeometry("{name}") {{
    ["face_vertex_count"] = {{4}}, ["vertices_by_index"] = {{0, 1, 2, 3}}, ["is_subd"] = false,
    ["vertex_list_0"] = {{{", ".join(f"Vec3({a}, {b}, 0)" for a, b in corners)}}},
    ["uv_list"] = {{{", ".join(f"Vec2({a}, {b})" for a, b in zip(u, (0, 0, 1, 1)))}}} }}\n'''


failed = False
for cls, params in MAPS.items():
    for mode in ('scalar', 'vectorized'):
        scene, path = out / f'{cls}.rdla', out / f'{cls}_{mode}.exr'
        scene.write_text(f'''SceneVariables {{ ["image_width"] = 64, ["image_height"] = 64, ["pixel_samples"] = 2,
    ["layer"] = Layer("/l"), ["camera"] = OrthographicCamera("/c") }}
OrthographicCamera("/c") {{ ["node_xform"] = translate(0, 0, 5), ["film_width_aperture"] = 2 }}
DistantLight("/sun") {{ ["node_xform"] = rotate(-50, 1, 0, 0), ["visible_in_camera"] = "force off" }}
LightSet("/ls") {{ DistantLight("/sun") }}
{cls}("/map") {{ {params} }}
RgbToNormalMap("/n") {{ ["input"] = bind({cls}("/map")) }}
DwaBaseMaterial("/m") {{ ["show_specular"] = false, ["input_normal"] = RgbToNormalMap("/n") }}
{floor("/plain", -1, False)}{floor("/mirrored", 0, True)}
GeometrySet("/g") {{ RdlMeshGeometry("/plain"), RdlMeshGeometry("/mirrored") }}
Layer("/l") {{ {{RdlMeshGeometry("/plain"), "", DwaBaseMaterial("/m"), LightSet("/ls")}},
    {{RdlMeshGeometry("/mirrored"), "", DwaBaseMaterial("/m"), LightSet("/ls")}} }}
''')
        path.unlink(missing_ok=True)
        log = subprocess.run([core / 'bin/moonray.exe', '-threads', '4', '-exec_mode', mode, '-in', scene, '-out', path],
                             env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=100)
        assert path.is_file(), log.stdout[-2000:] + log.stderr[-2000:]
        px = oiio.ImageBuf(str(path)).get_pixels(oiio.FLOAT)
        a, b = px[16:48, 8:24, 1].mean(), px[16:48, 40:56, 1].mean()
        ok = a > 0.02 and abs(a / max(b, 1e-6) - 1) < 0.02
        failed |= not ok
        print('ok  ' if ok else 'DIFF', f'{cls}, {mode}: {a:.3f}, mirrored {b:.3f}', flush=True)
print('' if failed else 'MOONRAY_TEST_OK')
sys.exit(failed)
