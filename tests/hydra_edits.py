# Edits a stage between renders of one Hydra engine and compares each image with a new engine's: stale images, crashes,
# renders that never end. No window. Run it in hython with the environment of scripts/houdini_env.ps1:
#   hython tests/hydra_edits.py OUT_DIR
# HDMOONRAY_EXEC_MODE picks the mode. An error Hydra reports fails it too.
import os
import sys
import time

import numpy as np
from PIL import Image
from pxr import Gf, Usd, UsdAppUtils, UsdGeom, UsdImagingGL, UsdLux

RENDERER = 'HdMoonrayRendererPlugin'
OUT = sys.argv[1]
os.makedirs(OUT, exist_ok=True)

stage = Usd.Stage.CreateInMemory()
camera = UsdGeom.Camera.Define(stage, '/camera')
camera.CreateClippingRangeAttr((0.1, 1000))
camera.CreateHorizontalApertureAttr(36)
camera.CreateVerticalApertureAttr(27)
camera.AddTranslateOp().Set((0, 1, 9))


def cube(name, at, size=(1, 1, 1), color=(0.7, 0.7, 0.7)):
    c = UsdGeom.Cube.Define(stage, name)
    c.CreateSizeAttr(1)
    c.CreateDisplayColorAttr([color])
    c.AddTranslateOp().Set(at)
    c.AddScaleOp().Set(size)
    return c


def light(name, x, color=(1, 1, 1), intensity=150):
    s = UsdLux.SphereLight.Define(stage, name)
    s.CreateNormalizeAttr(True)
    s.CreateIntensityAttr(intensity)
    s.CreateColorAttr(color)
    s.AddTranslateOp().Set((x, 4, 3))
    return UsdLux.LightAPI(s)


def instances(count):
    instancer.GetProtoIndicesAttr().Set([0] * count)
    instancer.GetPositionsAttr().Set([(i - 2, 2, 0) for i in range(count)])


def link(target):
    links = red.GetLightLinkCollectionAPI()
    links.CreateIncludeRootAttr(not target)
    links.CreateIncludesRel().SetTargets([target] if target else [])


cube('/world/floor', (0, -1, 0), (12, 0.2, 8))
left, right = cube('/world/left', (-2, 0, 0)), cube('/world/right', (2, 0, 0))
instancer = UsdGeom.PointInstancer.Define(stage, '/world/instancer')
cube('/world/instancer/cube', (0, 0, 0), (0.4, 0.4, 0.4), (0.2, 0.8, 0.4))
instancer.CreatePrototypesRel().SetTargets(['/world/instancer/cube'])
instancer.CreateProtoIndicesAttr()
instancer.CreatePositionsAttr()
instances(3)
light('/lights/key', 3)
red = light('/lights/red', -3, (1, 0.1, 0.1))

EDITS = {  # name: (edit, whether the image has to change)
    'link': (lambda: link('/world/left'), True),
    'link other': (lambda: link('/world/right'), True),
    'unlink': (lambda: link(None), True),
    'add light': (lambda: light('/lights/third', 0, (0.1, 0.1, 1)), True),
    'intensity': (lambda: UsdLux.LightAPI(stage.GetPrimAtPath('/lights/key')).GetIntensityAttr().Set(20), True),
    'remove light': (lambda: stage.RemovePrim('/lights/third'), True),
    'more instances': (lambda: instances(5), True),
    'no instances': (lambda: instances(0), True),
    'instances again': (lambda: instances(2), True),
    'move': (lambda: left.GetOrderedXformOps()[0].Set((-2, 1, 1)), True),
    'hide': (lambda: UsdGeom.Imageable(right).MakeInvisible(), True),
    'show': (lambda: UsdGeom.Imageable(right).MakeVisible(), True),
    'color': (lambda: right.GetDisplayColorAttr().Set([(1, 0.5, 0)]), True),
    'shutter': (lambda: (camera.CreateShutterOpenAttr(0), camera.CreateShutterCloseAttr(1)), False),
    'camera': (lambda: camera.GetOrderedXformOps()[0].Set((2, 2, 8)), True),
    'no lights': (lambda: [stage.RemovePrim(p) for p in ('/lights/key', '/lights/red')], True),
    'light again': (lambda: light('/lights/new', 1), True),
}


def recorder():
    r = UsdAppUtils.FrameRecorder(RENDERER, False)
    r.SetRendererPlugin(RENDERER)
    r.SetImageWidth(96)
    r.SetCameraLightEnabled(False)
    return r


def image(r, name):
    path = os.path.join(OUT, name.replace(' ', '_') + '.png')
    r.Record(stage, camera, Usd.TimeCode(1), path)  # raises if anything in Hydra reported an error
    return np.asarray(Image.open(path).convert('RGB')).astype(float) / 255


failed = 0
engine = recorder()
last = image(engine, 'start')
for name, (edit, changes) in EDITS.items():
    edit()
    edited, fresh = image(engine, name), image(recorder(), name + ' new')
    stale, step = np.abs(edited - fresh).mean(), np.abs(fresh - last).mean()
    ok = stale < 0.0005 and (step > 0.0005 or not changes)
    failed += not ok
    print(f"{'ok  ' if ok else 'FAIL'} {name}: {stale:.4f} from a new engine's image, {step:.4f} from the last one",
          flush=True)
    last = fresh

# Settings and AOVs, whose images Python can't read: they only have to end. Another AOV reloads the geometry, which used
# to crash or hang with instances.
parameters = UsdImagingGL.Engine.Parameters()
parameters.gpuEnabled = False
engine = UsdImagingGL.Engine(parameters)
engine.SetRendererPlugin(RENDERER)
engine.SetCameraPath('/camera')
render = UsdImagingGL.RenderParams()
render.frame = Usd.TimeCode(1)


def size(w, h):
    engine.SetRenderBufferSize(Gf.Vec2i(w, h))
    engine.SetRenderViewport((0, 0, w, h))


size(96, 64)
steps = [(engine.SetRendererAov, (aov,)) for aov in ('color', 'depth', 'primId', 'color', 'normal', 'primId', 'color')]
steps += [(engine.SetRendererSetting, setting) for setting in (
    ('disableLighting', True), ('disableLighting', False), ('doubleSided', False), ('forcePolygon', True),
    ('enableMotionBlur', False), ('executionMode', 'scalar'), ('executionMode', 'vectorized'),
    ('executionMode', 'scalar'), ('executionMode', 'vectorized'))]
steps += [(size, s) for s in ((33, 17), (200, 120), (1, 1), (96, 64))]
for function, args in steps:
    function(*args)
    end = time.time() + 30
    engine.Render(stage.GetPseudoRoot(), render)
    while not engine.IsConverged() and time.time() < end:
        time.sleep(0.01)
        engine.Render(stage.GetPseudoRoot(), render)
    ok = engine.IsConverged()
    failed += not ok
    print(f"{'ok  ' if ok else 'FAIL'} {function.__name__}{args}", flush=True)

# Two viewers drawing in turns, which share MoonRay's render driver: they restarted each other for ever.
other = UsdImagingGL.Engine(parameters)
other.SetRendererPlugin(RENDERER)
other.SetCameraPath('/camera')
other.SetRenderBufferSize(Gf.Vec2i(96, 64))
other.SetRenderViewport((0, 0, 96, 64))
left.GetOrderedXformOps()[0].Set((-2, 0, 1))
waiting, end = [engine, other], time.time() + 30
while waiting and time.time() < end:
    for e in list(waiting):
        e.Render(stage.GetPseudoRoot(), render)
        if e.IsConverged():
            waiting.remove(e)
    time.sleep(0.01)
failed += bool(waiting)
print(f"{'FAIL' if waiting else 'ok  '} two engines at once")
print('MOONRAY_TEST_OK' if not failed else f'{failed} failures')
sys.exit(bool(failed))
