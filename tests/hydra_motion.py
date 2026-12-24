# Motion blur in an interactive renderer: one Hydra engine that stays alive while the frame, the scene, the camera's shutter
# and MoonRay's settings change, as in a viewport. A cube, a mesh whose points move and an instance move by one unit per
# frame. Run it in hython like hydra_edits.py:
#   hython tests/hydra_motion.py OUT_DIR
import os
import sys
import time

import numpy as np
from PIL import Image
from pxr import Gf, Sdf, Usd, UsdAppUtils, UsdGeom, UsdImagingGL, UsdLux

RENDERER = 'HdMoonrayRendererPlugin'
OUT = sys.argv[1]
os.makedirs(OUT, exist_ok=True)
WIDTH = 192
ROWS = {'object': 1.5, 'points': 0, 'instance': -1.5}  # y of each
STILL = 3  # y of a cube with one time sample, which must never blur

stage = Usd.Stage.CreateInMemory()
camera = UsdGeom.Camera.Define(stage, '/camera')
camera.CreateClippingRangeAttr((0.1, 1000))
camera.CreateProjectionAttr('orthographic')
for aperture in (camera.CreateHorizontalApertureAttr(), camera.CreateVerticalApertureAttr()):
    aperture.Set(120 if aperture.GetName() == 'horizontalAperture' else 80)  # 12 x 8 units
camera.AddTranslateOp().Set((0, 0, 12))
sun = UsdLux.DistantLight.Define(stage, '/sun')
sun.CreateNormalizeAttr(True)
sun.CreateIntensityAttr(2)


def cube(path):
    c = UsdGeom.Cube.Define(stage, path)
    c.CreateSizeAttr(1)
    return c


moves = cube('/object').AddTranslateOp()
mesh = UsdGeom.Mesh.Define(stage, '/points')
mesh.CreateFaceVertexCountsAttr([4])
mesh.CreateFaceVertexIndicesAttr([0, 1, 2, 3])
mesh.CreateSubdivisionSchemeAttr('none')
instancer = UsdGeom.PointInstancer.Define(stage, '/instance')
cube('/instance/cube')
instancer.CreatePrototypesRel().SetTargets(['/instance/cube'])
instancer.CreateProtoIndicesAttr([0])
for t in range(11):  # x = frame - 5
    x = t - 5
    moves.Set((x, ROWS['object'], 0), t)
    mesh.CreatePointsAttr().Set([(x + a, b, 0) for a, b in ((-.5, -.5), (.5, -.5), (.5, .5), (-.5, .5))], t)
    instancer.CreatePositionsAttr().Set([(x, ROWS['instance'], 0)], t)
still = cube('/still').AddTranslateOp()
still.Set((0, STILL, 0))


def recorder():
    r = UsdAppUtils.FrameRecorder(RENDERER, False)
    r.SetRendererPlugin(RENDERER)
    r.SetImageWidth(WIDTH)
    r.SetCameraLightEnabled(False)
    return r


def image(r, frame, name):
    path = os.path.join(OUT, name.replace(' ', '_') + '.png')
    r.Record(stage, camera, Usd.TimeCode(frame), path)
    return np.asarray(Image.open(path).convert('L')).astype(float) / 255


def span(pixels, y):
    """The x between which a row of the image isn't black, in units"""
    row = np.nonzero(pixels[int(len(pixels) * (0.5 - y / 8))] > 0.02)[0]
    return (row[0] / WIDTH * 12 - 6, (row[-1] + 1) / WIDTH * 12 - 6) if len(row) else (0, 0)


failed = 0


def check(what, ok, found=''):
    global failed
    failed += not ok
    print(f"{'ok  ' if ok else 'FAIL'} {what}{'' if ok else f': found {found}'}", flush=True)


def shutter(a, b):
    camera.CreateShutterOpenAttr(a)
    camera.CreateShutterCloseAttr(b)


engine = recorder()
for name, edit, frame, (a, b) in (  # the last one: what the shutter should be
        ('no shutter', lambda: None, 5, (0, 0)),
        ('shutter', lambda: shutter(-0.5, 0.5), 5, (-0.5, 0.5)),
        ('next frame', lambda: None, 6, (-0.5, 0.5)),
        ('frame before', lambda: None, 4, (-0.5, 0.5)),
        ('longer shutter', lambda: shutter(0, 2), 4, (0, 2)),
        ('edit', lambda: still.Set((1, STILL, 0)), 4, (0, 2)),
        ('shutter closed', lambda: shutter(0, 0), 4, (0, 0))):
    edit()
    pixels = image(engine, frame, name)
    for what, y in ROWS.items():
        got, want = span(pixels, y), (frame - 5 + a - 0.5, frame - 5 + b + 0.5)
        # The ends of a blur are faint: MoonRay may miss up to a tenth of its length.
        check(f'{name}: {what} from {want[0]} to {want[1]}', np.allclose(got, want, atol=0.1 + 0.1 * (b - a)), got)
    x = still.Get()[0]
    check(f'{name}: still cube', np.allclose(span(pixels, STILL), (x - 0.5, x + 0.5), atol=0.1), span(pixels, STILL))
    stale = np.abs(pixels - image(recorder(), frame, name + ' new')).mean()
    check(f"{name}: like a new engine's", stale < 0.0005, stale)

# MoonRay's own switch. Python can't read this engine's images, so look at the scene MoonRay got.
shutter(-0.5, 0.5)
dump = os.path.join(OUT, 'scene.rdla')
parameters = UsdImagingGL.Engine.Parameters()
parameters.gpuEnabled = False
viewer = UsdImagingGL.Engine(parameters)
viewer.SetRendererPlugin(RENDERER)
viewer.SetCameraPath('/camera')
viewer.SetRenderBufferSize(Gf.Vec2i(96, 64))
viewer.SetRenderViewport((0, 0, 96, 64))
render = UsdImagingGL.RenderParams()
render.frame = Usd.TimeCode(5)
for n, on in enumerate((True, False, True)):
    viewer.SetRendererSetting('enableMotionBlur', on)
    viewer.SetRendererSetting('rdlOutput', path := dump.replace('.rdla', f'{n}.rdla').replace('\\', '/'))
    end = time.time() + 30
    viewer.Render(stage.GetPseudoRoot(), render)
    while not viewer.IsConverged() and time.time() < end:
        time.sleep(0.01)
        viewer.Render(stage.GetPseudoRoot(), render)
    text = open(path).read()
    check(f"motion blur {'on' if on else 'off'}: converged", viewer.IsConverged())
    check(f"motion blur {'on' if on else 'off'}: in MoonRay's scene",
          ('["enable_motion_blur"] = false' not in text, 'blur(' in text) == (on, on), text[:400])
print('MOONRAY_TEST_OK' if not failed else f'{failed} failures')
sys.exit(bool(failed))
