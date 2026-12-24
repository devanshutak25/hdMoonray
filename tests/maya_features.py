# Checks the pixels of texture placement, aiImage, mesh lights, light textures, passes, Cryptomatte, denoising, adaptive
# sampling and the render region in Maya. Needs MtoA. Run with mayapy like maya_render.py; images go to $MOONRAY_TEST_OUT.
import math
import os
import re
import struct
import subprocess
import sys

os.environ["MAYA_DISABLE_CER"] = "1"  # or the crash below shows a dialog
import maya.standalone

maya.standalone.initialize()

import maya.cmds as cmds

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OIIOTOOL = os.path.join(ROOT, "build/vcpkg_installed/x64-windows/tools/openimageio/oiiotool.exe")
out = os.environ["MOONRAY_TEST_OUT"].replace("\\", "/") + "/features"
os.makedirs(out + "/tx", exist_ok=True)
os.environ["MOONRAY_TX_CACHE"] = out + "/tx"
for plugin in ("mtoa", "moonrayForMaya"):
    cmds.loadPlugin(plugin, quiet=True)
import mtoa.utils
import moonray_maya
import moonray_outputs

moonray_maya.ensure_settings()
reports, report = [], moonray_maya._report  # what the render processes print
moonray_maya._report = lambda output: (reports.append(output), report(output))


def options(**values):
    for name, value in values.items():
        cmds.setAttr("defaultRenderGlobals.moonray_" + name, value)


def put(node, **values):
    for name, value in values.items():
        cmds.setAttr(f"{node}.{name}", *(value if isinstance(value, tuple) else (value,)),
                     **({"type": "string"} if isinstance(value, str) else {}))
    return node


def quad(x, color=None, kind="surfaceShader", size=1, axis=(0, 0, 1), z=0, y=0, name="quad", **attributes):
    """A quad with a shader; color: the texture node on it."""
    shape = cmds.polyPlane(width=size, height=size, subdivisionsX=1, subdivisionsY=1, axis=axis, name=name)[0]
    cmds.move(x, y, z, shape)
    shader = put(cmds.shadingNode(kind, asShader=True, name=name + "_paint"), **attributes)
    if color:
        cmds.connectAttr(color + ".outColor", shader + (".outColor" if kind == "surfaceShader" else ".color"))
    group = cmds.sets(renderable=True, noSurfaceShader=True, empty=True)
    cmds.connectAttr(shader + ".outColor", group + ".surfaceShader")
    cmds.sets(shape, edit=True, forceElement=group)
    return shape


def texture(kind, path, **attributes):
    node = cmds.shadingNode(kind, asTexture=True)
    cmds.setAttr(node + ".ignoreColorSpaceFileRules", True)
    return put(node, **{"fileTextureName" if kind == "file" else "filename": path, "colorSpace": "Raw", **attributes})


def render(name, x, width, height=1, size=20, y=0):
    """The image of an orthographic camera as {(x, y): {channel: value}}, and its header."""
    camera = cmds.camera(orthographic=True, orthographicWidth=width, name=name)[0]
    cmds.move(x + width / 2, y, 10, camera)
    path = moonray_maya.render_frame(camera, round(width * size), round(height * size), f"{out}/{name}.exr")
    header = subprocess.run([OIIOTOOL, "--info", "-v", path], capture_output=True, text=True).stdout
    names, pixels = re.search("channel list: (.*)", header)[1].split(", "), {}
    for i in range(0, len(names), 3):  # as binary: the text of --dumpdata rounds small ids to 0
        three = (names[i:i + 3] * 3)[:3]
        subprocess.run([OIIOTOOL, path, "--ch", ",".join(three), "-d", "float", "-o", out + "/three.pfm"], check=True)
        with open(out + "/three.pfm", "rb") as f:
            _, extent, scale, data = f.read().split(b"\n", 3)
        w, h = map(int, extent.split())
        values = struct.unpack(f"{'<' if float(scale) < 0 else '>'}{w * h * 3}f", data)
        for j in range(w * h):
            pixels.setdefault((j % w, h - 1 - j // w), {}).update(zip(three, values[3 * j:3 * j + 3]))
    return pixels, header


def rgb(pixel, name=""):
    return [pixel[f"{name}.{c}" if name else c] for c in "RGB"]


def average(pixels, name=""):
    return [sum(rgb(p, name)[c] for p in pixels.values()) / len(pixels) for c in range(3)]


failed = []


def check(what, got, expected, tolerance=0.02):
    ok = all(abs(a - b) <= tolerance for a, b in zip(got, expected))
    print("ok  " if ok else "FAIL", what, [round(x, 4) for x in got], "expected", [round(x, 4) for x in expected])
    if not ok:
        failed.append(what)


options(pixel_samples=4, threads=int(os.environ.get("MOONRAY_TEST_THREADS", "4")))

# --- placement: the image's red and green are its U and V ---
ramp = out + "/uv.exr"
subprocess.run([OIIOTOOL, "--pattern", "fill:topleft=0,1,0:topright=1,1,0:bottomleft=0,0,0:bottomright=1,0,0", "256x256",
                "3", "-d", "float", "-o", ramp], check=True)
place = cmds.shadingNode("place2dTexture", asUtility=True)
CASES = [("file", dict(rotateUV=30.0)), ("file", dict(rotateFrame=30.0)),
         ("file", dict(rotateUV=20.0, rotateFrame=15.0, repeatUV=(0.5, 0.5), offset=(0.2, 0.2))),
         # What Arnold gives for these: (u + offset, flipped) * scale
         ("aiImage", dict(sscale=0.5, soffset=0.1, sflip=True)), ("aiImage", dict(tflip=True, tscale=0.5)),
         ("aiImage", dict(multiply=(0.5, 1, 1), offset=(0.1, 0, 0)))]
ARNOLD = [lambda u, v: ((0.9 - u) * 0.5, v), lambda u, v: (u, (1 - v) * 0.5), lambda u, v: (u * 0.5 + 0.1, v)]
for i, (kind, attributes) in enumerate(CASES):
    quad(i + 0.5, texture(kind, ramp, **attributes))
pixels, _ = render("placement", 0, len(CASES))
u, v = 0.425, 0.575
for i, (kind, attributes) in enumerate(CASES):
    if kind == "file":  # Maya's own answer
        put(place, **{"rotateUV": 0, "rotateFrame": 0, "repeatUV": (1, 1), "offset": (0, 0), **attributes}, uvCoord=(u, v))
        expected = cmds.getAttr(place + ".outUV")[0]
    else:
        expected = ARNOLD[i - 3](u, v)
    check(f"{kind} {attributes}", rgb(pixels[20 * i + 8, 8])[:2], expected)

# --- a baked texture is one file, however often it is rendered ---
quad(50.5, cmds.shadingNode("ramp", asTexture=True))
for i in range(2):
    render("baked", 50, 1)
baked = [name for name in os.listdir(out + "/tx") if name.startswith("ramp")]
check("files of a baked ramp", [sum(name.endswith(e) for name in baked) for e in (".tif", ".tx")], (1, 1), 0)

# --- lights, each over a white floor of its own: a mesh light is an area light of its shape ---
tinted = out + "/tinted.1001.exr"
subprocess.run([OIIOTOOL, "--pattern", "constant:color=1,0.5,0.25", "16x16", "3", "-d", "half", "-o", tinted], check=True)


def area_light(x, node=None):
    light = cmds.shadingNode("areaLight", asLight=True)
    cmds.move(x, 0, 2, light)
    if node:
        cmds.connectAttr(node + ".outColor", cmds.listRelatives(light, shapes=True)[0] + ".color")


def mesh_light(x, axis=(0, 0, -1), **attributes):
    shape = quad(x, size=2, axis=axis, z=2)
    cmds.select(shape)
    mtoa.utils.createMeshLight(legacy=False)
    put(cmds.ls(cmds.listRelatives(shape, allDescendents=True, fullPath=True), type="aiMeshLight")[0], **attributes)


for i in range(8):
    quad(100 * (i + 1), kind="lambert", size=4, color=None, diffuse=1.0, **{"color" + c: 1.0 for c in "RGB"})
area_light(100)
mesh_light(200)
mesh_light(300, intensity=0.5, aiNormalize=False)
mesh_light(400, showOriginalMesh=True)
area_light(500, texture("file", tinted, uvTilingMode=3))
area_light(600, texture("aiImage", tinted, multiply=(0.5, 1, 1)))
mesh_light(700, (0, 0, 1), lightVisible=True)
area = average(render("light0", 98.5, 0.5, 1, 20, 1.5)[0])
print("area light", area)
assert area[0] > 0.01
for i, (what, factor) in enumerate((("mesh light", (1, 1, 1)), ("mesh light, not normalized", (2, 2, 2)),
                                    ("mesh light with its mesh", (1, 1, 1)), ("UDIM tiles: white", (1, 1, 1)),
                                    ("aiImage on a light", (0.5, 0.5, 0.25))), 1):
    got = average(render(f"light{i}", 100 * i + 98.5, 0.5, 1, 20, 1.5)[0])
    check(what, [a / b for a, b in zip(got, area)], factor, 0.05)
check("a visible mesh light", rgb(render("visible", 699.5, 1)[0][10, 10]), (0.25,) * 3)  # 1 over its area of 4

# --- passes, light groups, Cryptomatte ---
quad(1000.5, kind="lambert", name="left", diffuse=1.0, colorR=0.8, colorG=0.2, colorB=0.1)
quad(1001.5, kind="blinn", name="middle", colorR=0.1)
quad(1002.5, name="glowing", outColorR=0.3, outColorG=0.6, outColorB=0.9)
faces = cmds.polyPlane(width=1, height=1, subdivisionsX=2, subdivisionsY=1, axis=(0, 0, 1), name="faces")[0]
cmds.move(1003.5, 0, 0, faces)
for face, shader in enumerate(("left_paint", "middle_paint")):
    group = cmds.listConnections(shader, type="shadingEngine")[0]
    cmds.sets(f"{faces}.f[{face}]", edit=True, forceElement=group)
for name, angle in (("key", 0), ("fill", 40), ("default", 20)):
    put(cmds.directionalLight(rotation=(0, angle, 0)), aiAov=name)
options(aov_lighting=True, aov_light_groups=True, cryptomatte=1)
objects, header = render("objects", 1000, 4)
assert re.search(r'cryptomatte/\w{7}/manifest: ".*middle', header), header
worst = max(abs(pixel[c] - sum(pixel[f"{name}.{c}"] for name in moonray_outputs.AOVS if name[-5:] != "Color"
                               and name not in moonray_outputs.CHANNELS)) for pixel in objects.values() for c in "RGB")
check("the passes add up to the image", [worst], [0], 1e-3)
left = objects[10, 10]
key, fill = rgb(left, "Combined_key"), rgb(left, "Combined_fill")
check("light groups", [b / a for a, b in zip(key, fill)], [math.cos(math.radians(40))] * 3)
assert "Combined_default.R" not in left
options(cryptomatte=2)
materials, _ = render("materials", 1000, 4)
for pixels, kind, names in ((objects, "CryptoObject", ("left", "middle", "glowing", "faces", "faces")),
                            (materials, "CryptoMaterial", ("left_paint", "middle_paint", "glowing_paint", "left_paint",
                                                           "middle_paint"))):
    for x, name in zip((10, 30, 50, 65, 75), names):
        pixel = pixels[x, 10]
        check(f"{kind} {name}", (pixel[kind + "00.R"] == moonray_outputs.crypto_id(name), pixel[kind + "00.G"]), (1, 1))

# --- denoising keeps the other channels; the region is what Maya's is; adaptive sampling gives the same image ---
options(denoise=True)
denoised, _ = render("denoised", 1000, 4)
check("denoised", rgb(denoised[10, 10]), rgb(left))
assert denoised[30, 10]["CryptoMaterial00.R"] == materials[30, 10]["CryptoMaterial00.R"]
options(denoise=False, cryptomatte=0, aov_lighting=False, aov_light_groups=False, sampling_mode=1,
        max_adaptive_samples=64)
put("defaultRenderGlobals", useRenderRegion=True, leftRegion=20, rightRegion=39, bottomRegion=5, topRegion=9)
region, _ = render("region", 1000, 4)
assert {p for p, pixel in region.items() if pixel["A"] > 0} == {(x, y) for x in range(20, 40) for y in range(10, 15)}
check("adaptive", rgb(region[30, 12]), rgb(objects[30, 12]))

errors = [line for text in reports for line in text.splitlines() if "Error: " in line or "Fatal: " in line]
assert reports and not errors, errors  # a setting the delegate refuses, such as the sampling mode
assert not failed, f"wrong pixels: {failed}"
print("MOONRAY_TEST_OK", out)
sys.stdout.flush()
os._exit(0)  # maya.standalone can crash while it shuts down, which would hide the result
