# What a production scene has: references with namespaces, a particle instancer, particles, curves, objects and lights that
# aren't supported, render layers, and Render.exe with frame ranges and file name patterns. Run with mayapy like
# maya_render.py; images go to $MOONRAY_TEST_OUT.
import os
import re
import subprocess
import sys

os.environ["MAYA_DISABLE_CER"] = "1"  # or the crash below shows a dialog
import maya.standalone

maya.standalone.initialize()

import maya.cmds as cmds

out = os.environ["MOONRAY_TEST_OUT"].replace("\\", "/")
threads = os.environ.get("MOONRAY_TEST_THREADS", "4")
OIIOTOOL = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "build/vcpkg_installed/x64-windows/tools/openimageio/oiiotool.exe")
cmds.loadPlugin("moonrayForMaya")
import moonray_maya
import moonray_usd

warnings = []
moonray_usd.Scene.warn = staticmethod(warnings.append)
CELL = 20
failed = []


def paint(rgb, *objects):
    shader = cmds.shadingNode("lambert", asShader=True)
    cmds.setAttr(shader + ".color", *rgb, type="double3")
    cmds.setAttr(shader + ".diffuse", 1)
    group = cmds.sets(renderable=True, noSurfaceShader=True, empty=True)
    cmds.connectAttr(shader + ".outColor", group + ".surfaceShader")
    cmds.sets(objects, edit=True, forceElement=group)


def quad(x, rgb, name="quad"):
    shape = cmds.polyPlane(width=0.8, height=0.8, subdivisionsX=1, subdivisionsY=1, axis=(0, 0, 1), name=name)[0]
    cmds.move(x + 0.5, 0.5, 0, shape)
    paint(rgb, shape)
    return shape


def check(what, ok, note=""):
    print("ok  " if ok else "FAIL", what, note)
    if not ok:
        failed.append(what)


def pixels(path):
    dump = subprocess.run([OIIOTOOL, "--dumpdata", path], capture_output=True, text=True).stdout
    return {(int(x), int(y)): tuple(map(float, v.split()[:3])) for x, y, v in
            re.findall(r"Pixel \((\d+), (\d+)\): ([-\d.e+ ]+)", dump)}


# An asset, referenced twice.
quad(0, (0.8, 0.1, 0.1), "panel")
cmds.group("panel", name="asset")
cmds.file(rename=out + "/asset.ma")
cmds.file(save=True, type="mayaAscii")
cmds.file(new=True, force=True)
for i, name in enumerate(("a", "b")):
    cmds.file(out + "/asset.ma", reference=True, namespace=name)
    cmds.move(i, 0, 0, name + ":asset")
# 2: a particle instancer. Its source is far away. The particles themselves show as points, which MoonRay leaves out.
source = quad(100, (0.1, 0.8, 0.1), "source")
cmds.makeIdentity(source, apply=True, translate=True)
cmds.move(-100.5, -0.5, 0, source + ".vtx[*]", relative=True)
cmds.move(200, 0, 0, source)
points = cmds.particle(position=[(2.5, 0.5, 0)])[0]
cmds.particleInstancer(points, addObject=True, object=source)
# 3: a curve. Its control points are at the corners of the cell, the curve isn't.
wire = cmds.curve(point=[(3, 0, 0), (3, 1, 0), (4, 1, 0), (4, 0, 0)])
shape = cmds.listRelatives(wire, shapes=True)[0]
for name, value in (("aiRenderCurve", True), ("aiCurveWidth", 0.2)):
    if not cmds.attributeQuery(name, node=shape, exists=True):  # MtoA's
        cmds.addAttr(shape, longName=name, attributeType="bool" if value is True else "double")
    cmds.setAttr(f"{shape}.{name}", value)
# 4 and 5: particles as spheres, and as points
for x, kind in ((4, 4), (5, 3)):
    shape = cmds.nParticle(position=[(x + 0.5, 0.5, 0)])[1]
    cmds.setAttr(shape + ".particleRenderType", kind)
    cmds.setAttr(shape + ".radius", 0.4)
for kind in ("ambientLight", "volumeLight"):
    cmds.shadingNode(kind, asLight=True, name=kind + "_1")
cmds.createNode("fluidShape", name="smoke")
cmds.directionalLight(intensity=3.14159265)

camera = cmds.camera(orthographic=True, orthographicWidth=6, name="shot")[0]
cmds.move(3, 0.5, 10, camera)
cmds.imagePlane(camera=camera)
for shape in cmds.ls(type="camera"):
    cmds.setAttr(shape + ".renderable", shape.startswith("shot"))
cmds.setAttr("defaultRenderGlobals.currentRenderer", "moonray", type="string")
moonray_maya.ensure_settings()
cmds.setAttr("defaultRenderGlobals.moonray_pixel_samples", 3)
cmds.setAttr("defaultRenderGlobals.moonray_threads", int(threads))
image = pixels(moonray_maya.render_frame(camera, 6 * CELL, CELL, out + "/production.exr"))
assert len(image) == 6 * CELL * CELL


def near(x, rgb, y=CELL // 2, column=CELL // 2):
    pixel = image[x * CELL + column, y]
    return all(abs(a - b) < 0.03 for a, b in zip(pixel, rgb)), [round(v, 3) for v in pixel]


check("a reference", *near(0, (0.8, 0.1, 0.1)))
check("the same, in another namespace", *near(1, (0.8, 0.1, 0.1)))
check("the material of an instancer's object", *near(2, (0.1, 0.8, 0.1)))
check("a curve is smooth", image[3 * CELL + CELL // 2, 5][0] > 0.05 and near(3, (0, 0, 0), 1, 1)[0],
      [image[3 * CELL + CELL // 2, 5], image[3 * CELL + 1, 1]])
check("a sphere particle", image[4 * CELL + CELL // 2, CELL // 2][0] > 0.2, image[4 * CELL + CELL // 2, CELL // 2])
check("particles as points are left out", *near(5, (0, 0, 0)))
for text in ("ambientLight is not supported, left out: ambientLight_1", "volumeLight is not supported", "fluidShape", "imagePlane",
             "Particle Render Type to Spheres"):
    check(f"a warning with {text!r}", sum(text in w for w in warnings) == 1, warnings)

# --- Render.exe: render layers, frames, names ---
import maya.app.renderSetup.model.renderSetup as renderSetup

for layer, pattern in (("left", "a:*, *Light*"), ("right", "b:*, *Light*")):
    collection = renderSetup.instance().createRenderLayer(layer).createCollection(layer + "_all")
    collection.getSelector().setPattern(pattern)
cmds.setAttr("defaultRenderLayer.renderable", False)
cmds.setAttr("defaultRenderGlobals.preRenderMel", f'sysFile -makeDir "{out}/premel"', type="string")
cmds.file(rename=out + "/shot.mb")
cmds.file(save=True, type="mayaBinary")
run = subprocess.run([os.path.join(os.path.dirname(sys.executable), "Render.exe"), "-r", "moonray", "-s", "1", "-e", "5",
                      "-b", "4", "-x", str(6 * CELL), "-y", str(CELL), "-threads", threads, "-samples", "2", "-fnc", "3",
                      "-pad", "5", "-rd", out + "/images", "-im", "<Scene>/<RenderLayer>_<Camera>", out + "/shot.mb"],
                     capture_output=True, text=True, errors="replace")
found = sorted(os.path.relpath(os.path.join(folder, name), out + "/images").replace("\\", "/")
               for folder, _, names in os.walk(out + "/images") for name in names)
check("Render.exe's files", run.returncode == 0 and found == [
    f"shot/{layer}_shot1.{frame:05d}.exr" for layer in ("left", "right") for frame in (1, 5)], found)
for layer, lit, dark in (("left", 0, 1), ("right", 1, 0)):
    image = pixels(f"{out}/images/shot/{layer}_shot1.00001.exr")
    check(f"layer {layer}", near(lit, (0.8, 0.1, 0.1))[0] and near(dark, (0, 0, 0))[0])
check("Pre Render MEL of a frame", os.path.isdir(out + "/premel"))
if failed:
    print(run.stdout[-3000:], run.stderr[-3000:])
assert not failed, failed
print("MOONRAY_TEST_OK", out)
sys.stdout.flush()
os._exit(0)  # maya.standalone can crash while it shuts down, which would hide the result
