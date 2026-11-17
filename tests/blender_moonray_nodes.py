# MoonRay shader nodes: creates and exports every one, then renders a material built from them (noise into a
# DwaBaseMaterial, mixed with a DwaMetalMaterial):
#   blender.exe -b --factory-startup --python D:\hdMoonray\tests\blender_moonray_nodes.py -- <addon_parent> <out.png>
import sys, json, bpy
addon_parent, out = sys.argv[sys.argv.index('--') + 1:]
sys.path.insert(0, addon_parent)
import moonray_hydra  # noqa: E402
moonray_hydra.register()
from moonray_hydra import export, nodes  # noqa: E402
scene = bpy.context.scene
scene.render.engine = 'HYDRA_MOONRAY'
m = bpy.data.materials.new('T')
nt = m.node_tree
bad = []
for c in nodes.NODE_CLASSES:
    try:
        n = nt.nodes.new(c.bl_idname)
        b = export.Builder('/x')
        b.emit(n, n.outputs[0])
        json.dumps(b.nodes)
    except Exception as e:
        bad.append((c.bl_idname, repr(e)))
assert not bad, bad
# material: noise -> DwaBase albedo, mixed with metal
mat = bpy.data.materials['Material']; nt = mat.node_tree
for n in list(nt.nodes):
    if n.bl_idname != 'ShaderNodeOutputMaterial': nt.nodes.remove(n)
outn = nt.nodes['Material Output']
base = nt.nodes.new('MoonRayDwaBaseMaterial'); noise = nt.nodes.new('MoonRayNoiseMap_v2')
metal = nt.nodes.new('MoonRayDwaMetalMaterial'); mix = nt.nodes.new('MoonRayDwaMixMaterial')
nt.links.new(noise.outputs[0], base.sockets()['albedo'])
ms = mix.sockets()
nt.links.new(base.outputs[0], ms['material0'])
nt.links.new(metal.outputs[0], ms['material1'])
nt.links.new(mix.outputs[0], outn.inputs['Surface'])
assert '"DwaMixMaterial"' in export.material_network(mat, '/scene/M_X')
scene.render.resolution_x, scene.render.resolution_y = 320, 240
scene.moonray.pixel_samples = 4
scene.render.filepath = out
bpy.ops.render.render(write_still=True)
from pathlib import Path
assert Path(out).exists()
print('MOONRAY_TEST_OK', out)
