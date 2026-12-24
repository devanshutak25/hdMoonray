# Renders two frames of a small scene with MoonRay, from mayapy, to EXRs in $MOONRAY_TEST_OUT. Fails if one is missing.
import os
import subprocess
import sys

os.environ["MAYA_DISABLE_CER"] = "1"  # or the crash below shows a dialog
import maya.standalone

maya.standalone.initialize()

import maya.cmds as cmds
import maya.mel as mel

out = os.environ["MOONRAY_TEST_OUT"].replace("\\", "/")
os.makedirs(out, exist_ok=True)

cmds.loadPlugin("moonrayForMaya")
assert cmds.renderer("moonray", exists=True), "MoonRay is not in Maya's renderer list"

ball = cmds.polySphere(name="ball")[0]
cmds.setKeyframe(ball, attribute="translateX", time=1, value=-2)
cmds.setKeyframe(ball, attribute="translateX", time=2, value=2)
floor = cmds.polyPlane(width=20, height=20)[0]
cmds.move(0, -1, 0, floor)
blinn = cmds.shadingNode("blinn", asShader=True)
cmds.setAttr(blinn + ".color", 0.8, 0.1, 0.05, type="double3")
group = cmds.sets(renderable=True, noSurfaceShader=True, empty=True)
cmds.connectAttr(blinn + ".outColor", group + ".surfaceShader")
cmds.sets(ball, edit=True, forceElement=group)
cmds.directionalLight(rotation=(-45, 30, 0), intensity=3)
camera = cmds.camera(name="shot")[0]
# Below a group, so the camera's USD path has to match its DAG path.
cmds.group(camera, name="rig")
cmds.move(0, 2, 12, camera)
cmds.rotate(-8, 0, 0, camera)
mel.eval(f'makeCameraRenderable("{camera}")')

cmds.workspace(fileRule=("images", out))
cmds.setAttr("defaultRenderGlobals.imageFilePrefix", "maya", type="string")
for attr, value in (("animation", 1), ("startFrame", 1), ("endFrame", 2), ("byFrameStep", 1), ("extensionPadding", 4),
                    ("putFrameBeforeExt", 1), ("outFormatControl", 0)):
    cmds.setAttr("defaultRenderGlobals." + attr, value)
cmds.setAttr("defaultResolution.width", 320)
cmds.setAttr("defaultResolution.height", 180)

import moonray_maya

moonray_maya.ensure_settings()
cmds.setAttr("defaultRenderGlobals.moonray_pixel_samples", 3)
cmds.setAttr("defaultRenderGlobals.moonray_threads", int(os.environ.get("MOONRAY_TEST_THREADS", "4")))

images = [f"{out}/maya.{n:04d}.exr" for n in (1, 2)]
for path in images:
    if os.path.exists(path):
        os.remove(path)  # an earlier run's image would pass for this one's

mel.eval('putenv "MAYA_BATCH_RENDERING_STOPS_ON_ERROR" "1"; mayaBatchRenderProcedure(0, "", "", "moonray", "")')
for path in images:
    assert os.path.exists(path), f"no image written to {path}"
# The ball moved, so the colours must differ. Two black frames wouldn't.
oiiotool = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "build/vcpkg_installed/x64-windows/tools/openimageio/oiiotool.exe")
diff = subprocess.run([oiiotool, images[0], "--ch", "R,G,B", images[1], "--ch", "R,G,B", "--fail", "0.05", "--diff"],
                      capture_output=True, text=True).stdout
assert "FAILURE" in diff, f"both frames look the same, or can't be read:\n{diff}"
print("MOONRAY_TEST_OK", *images)
sys.stdout.flush()
os._exit(0)  # maya.standalone can crash while it shuts down, which would hide the result
