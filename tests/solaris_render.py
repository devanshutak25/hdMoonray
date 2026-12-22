# Renders a small Solaris stage with MoonRay, from hython, to $MOONRAY_TEST_OUT. Fails if no image was written.
import os
import hou

names = list(hou.lop.availableRendererNames())
labels = list(hou.lop.availableRendererLabels())
print("renderers:", list(zip(names, labels)))
assert "HdMoonrayRendererPlugin" in names, "MoonRay delegate not visible to Solaris"

vop = [t for t in hou.vopNodeTypeCategory().nodeTypes() if "MOONRAY" in t.upper()]
print("moonray VOP types:", len(vop), sorted(vop)[:3])

stage = hou.node("/stage")
library = stage.createNode("materiallibrary")
closed = [n for n in vop if "DW_MOONRAY" in n and not library.createNode(n).outputNames()]
assert vop and not closed, f"shaders without outputs: {closed}"  # see fix_hda() in scripts/stage_houdini.py
material = library.createNode("Vop::DW_MOONRAY::DwaBaseMaterial::1")
assert material.isMaterialFlagSet()
library.destroy()
point = stage.createNode("light::2.0")
assert point.parm("xn__moonrayclass_nva").eval() == "SphereLight"  # its default type is Point
emitter = stage.createNode("geometrylight")
emitter.setInput(0, stage.createNode("cube", "emitter"))
emitter.parm("primpattern").set("/emitter")
emitter.cook()  # raises if the default of moonray:class fails
sphere = stage.createNode("sphere")
grid = stage.createNode("cube")
grid.parmTuple("s").set((10, 0.01, 10))
grid.parm("ty").set(-1)
merge = stage.createNode("merge")
merge.setInput(0, sphere)
merge.setInput(1, grid)
cam = stage.createNode("camera")
cam.setInput(0, merge)
cam.parm("tz").set(6)
light = stage.createNode("domelight::3.0")
light.setInput(0, cam)
sun = stage.createNode("distantlight::2.0")
sun.setInput(0, light)
sun.parm("rx").set(-45)
sun.parm("xn__inputsintensity_i0a").set(3)
settings = stage.createNode("rendersettings")
settings.setInput(0, sun)
for name, value in (("camera", "/cameras/" + cam.name()), ("resolutionx", 480), ("resolutiony", 360)):
    p = settings.parm(name)
    try:
        p.set(value) if p else None
    except hou.Error as e:
        print("skip", name, e)
print("settings parms:", [p.name() for p in settings.parms() if "res" in p.name() or "camera" in p.name()][:8])

out = os.environ["MOONRAY_TEST_OUT"]
rop = stage.createNode("usdrender_rop")
rop.setInput(0, settings)
rop.parm("renderer").set("HdMoonrayRendererPlugin")
rop.parm("outputimage").set(out)
rop.parm("husk_all_aovs").set(0) if rop.parm("husk_all_aovs") else None
if os.path.exists(out):
    os.remove(out)  # an earlier run's image would pass for this one's
rop.render(verbose=True, output_progress=True)
assert os.path.exists(out), f"no image written to {out}"
print("MOONRAY_TEST_OK", out)
