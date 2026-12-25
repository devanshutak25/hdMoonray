# Checks the pixels of what MayaUSD doesn't export for MoonRay (dcc/maya/scripts/moonray_usd.py): materials, textures,
# lights, objects, camera and motion blur. Run with mayapy like maya_render.py; images go to $MOONRAY_TEST_OUT.
import os
import re
import subprocess
import sys

os.environ["MAYA_DISABLE_CER"] = "1"  # or the crash below shows a dialog
import maya.standalone

maya.standalone.initialize()

import maya.api.OpenMaya as om
import maya.cmds as cmds

out = os.environ["MOONRAY_TEST_OUT"].replace("\\", "/") + "/scène 1"  # a space and a non-ASCII character
os.makedirs(out, exist_ok=True)
cmds.loadPlugin("moonrayForMaya")
import moonray_maya

CELL = 10  # pixels of a unit quad, seen from the front by an orthographic camera
expected = []


def quad(value, kind="lambert", texture=None, tiles=0, displaced=None, **attributes):
    """A quad in the next cell. value: its color in the image, None for whatever it is. texture: a file, or a node."""
    shape = cmds.polyPlane(width=0.9, height=0.9, subdivisionsX=1, subdivisionsY=1, axis=(0, 0, 1))[0]
    cmds.move(len(expected) + 0.5, 0.5, 0, shape)
    expected.append(value)
    if kind:
        shader = cmds.shadingNode(kind, asShader=True)
        for name, v in attributes.items():
            cmds.setAttr(f"{shader}.{name}", *(v if isinstance(v, tuple) else (v,)),
                         **({"type": "double3"} if isinstance(v, tuple) else {}))
        if texture:
            node = texture
            if "/" in texture:
                node = cmds.shadingNode("file", asTexture=True)
                cmds.setAttr(node + ".fileTextureName", texture, type="string")
                cmds.setAttr(node + ".uvTilingMode", tiles)
            cmds.connectAttr(node + ".outColor", shader + (".color" if kind == "lambert" else ".baseColor"))
        group = cmds.sets(renderable=True, noSurfaceShader=True, empty=True)
        cmds.connectAttr(shader + ".outColor", group + ".surfaceShader")
        cmds.sets(shape, edit=True, forceElement=group)
        if displaced:
            node = cmds.shadingNode("displacementShader", asShader=True)
            cmds.connectAttr(displaced + ".outColorR", node + ".displacement")
            cmds.connectAttr(node + ".displacement", group + ".displacementShader")
    return shape


def image(name, rgb):
    picture = om.MImage()
    picture.create(16, 16)
    picture.setPixels(bytearray([*rgb, 255] * 256), 16, 16)
    picture.writeToFile(f"{out}/{name}", "png")
    return f"{out}/{name}"


red = image("röd.png", (255, 0, 0))
tile = image("tile.1001.png", (0, 0, 255))
image("tile.1002.png", (255, 255, 255))

quad((0.4, 0.16, 0.08), color=(0.5, 0.2, 0.1))  # lambert's diffuse is 0.8
quad((0.5, 0.2, 0.1), "standardSurface", specular=0, baseColor=(0.5, 0.2, 0.1))
quad((0.6131, 0.0702, 0.0206), diffuse=1, texture=red)  # sRGB red in ACEScg
quad((0.6131, 0.0702, 0.0206), "standardSurface", specular=0, texture=red)
udim = quad((1, 1, 1), diffuse=1, texture=tile, tiles=3)
cmds.polyEditUV(udim + ".map[*]", uValue=1)
source = quad((0.2, 0.5, 0.1), diffuse=1, color=(0.2, 0.5, 0.1))
instance = cmds.instance(source)[0]
cmds.move(len(expected) + 0.5, 0.5, 0, instance)
expected.append((0.2, 0.5, 0.1))
cmds.setAttr(quad((0, 0, 0), color=(1, 1, 1)) + ".template", True)
quad(None, None)  # Maya's default material: gray
moving = quad(None, diffuse=1, color=(1, 1, 1))
for time, offset in ((0, 1), (2, -1)):
    cmds.setKeyframe(moving, attribute="translateY", time=time, value=0.5 + offset)

ramp = cmds.shadingNode("ramp", asTexture=True)
for i in (0, 1, 2):
    cmds.setAttr(f"{ramp}.colorEntryList[{i}].color", 0.5, 0.25, 0.1, type="double3")
quad((0.5, 0.25, 0.1), diffuse=1, texture=ramp)
quad((0.4, 0.4, 0.4), color=(0.5, 0.5, 0.5), displaced=ramp)
unlinked = quad((0, 0, 0), color=(1, 1, 1))

light = cmds.listRelatives(cmds.directionalLight(intensity=3.14159265), parent=True)[0]
cmds.lightlink(b=True, light=light, object=unlinked)
count = len(expected)
camera = cmds.camera(orthographic=True, orthographicWidth=count, name="front of it")[0]
cmds.move(count / 2, 0.5, 10, camera)
cmds.setAttr(camera + ".shutterAngle", 180)
cmds.currentTime(1)
moonray_maya.ensure_settings()
for name, value in (("pixel_samples", 4), ("motion_blur", True), ("aov_depth", True), ("aov_normal", True),
                    ("threads", int(os.environ.get("MOONRAY_TEST_THREADS", "4")))):
    cmds.setAttr("defaultRenderGlobals.moonray_" + name, value)

path = moonray_maya.render_frame(camera, count * CELL, CELL, out + "/bïld.exr")
oiiotool = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "build/vcpkg_installed/x64-windows/tools/openimageio/oiiotool.exe")
dump = subprocess.run([oiiotool, "--dumpdata", path], capture_output=True, text=True, errors="replace").stdout
pixels = {(int(x), int(y)): tuple(map(float, values.split())) for x, y, values in
          re.findall(r"Pixel \((\d+), (\d+)\): ([-\d.e+ inf]+)", dump)}
assert len(pixels) == count * CELL * CELL, f"can't read {path}:\n{dump[:500]}"

failed = []
for i, value in enumerate(expected):
    pixel = pixels[i * CELL + CELL // 2, CELL // 2]
    print(i, [round(x, 4) for x in pixel], "expected", value)
    if value and any(abs(a - b) > 0.02 for a, b in zip(pixel, value)):
        failed.append(i)
default = pixels[8 * CELL + CELL // 2, CELL // 2]
if not 0.1 < default[0] < 1 or max(default[:3]) - min(default[:3]) > 0.02:
    failed.append("default material")
# It moves half a unit while the shutter is open: whole in the middle, and fading over the half unit at its edge.
column = [pixels[9 * CELL + CELL // 2, y][0] for y in range(CELL)]
print("blur", [round(x, 2) for x in column])
if column[CELL // 2] < 0.95 or not all(0.05 < column[y] < 0.95 for y in (0, 1, CELL - 1)):
    failed.append("motion blur")
# Channels: R, G, B, A, Z, N.X, N.Y, N.Z. The camera is 10 units away, the displaced quad half a unit nearer.
for cell, depth in ((0, 10), (11, 9.5)):
    pixel = pixels[cell * CELL + CELL // 2, CELL // 2]
    if any(abs(a - b) > 0.01 for a, b in zip(pixel[4:], (depth, 0, 0, 1))):
        failed.append(f"depth and normal of {cell}")
assert not failed, f"wrong pixels: {failed}"
print("MOONRAY_TEST_OK", path.encode("ascii", "replace").decode())
sys.stdout.flush()
os._exit(0)  # maya.standalone can crash while it shuts down, which would hide the result
