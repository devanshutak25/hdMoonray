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
# Add menu: every node in exactly one category, older versions in Legacy
listed = sorted(c.bl_idname for cs in nodes.MENU_ITEMS.values() for c in cs)
assert listed == sorted(c.bl_idname for c in nodes.NODE_CLASSES), 'menu misses or repeats a node'
legacy = {c.CLASS for c in nodes.MENU_ITEMS['Legacy']}
assert 'LayerMap' in legacy and 'LayerMap_v2' not in legacy and 'DwaVelvetMaterial_v2' not in legacy, legacy
print('MENU', {k: len(v) for k, v in nodes.MENU_ITEMS.items()})
# Sections: a closed section hides its unlinked inputs, a linked one stays; header toggles drive "enable if"
n = nt.nodes.new('MoonRayDwaBaseMaterial'); s = n.sockets(); sec = n.SECTIONS; dwa = n.name
assert n.TOGGLES[sec.index('Clearcoat')] == 'show_clearcoat'
assert s['albedo'].enabled and not s['clearcoat'].enabled and not s['iridescence'].enabled
n.moonray_open[sec.index('Clearcoat')] = True
assert not s['clearcoat'].enabled  # show_clearcoat is off
n.mr_show_clearcoat = True
assert s['clearcoat'].enabled
nt.links.new(nt.nodes.new('MoonRayNoiseMap_v2').outputs[0], s['iridescence'])
n.update()
assert s['iridescence'].enabled  # linked, in the closed Iridescence section
assert sec[n.SECTION_OF['iridescence_colors']] == 'Iridescence'  # ungrouped, joins by name
# enable_if by enum number: normal_AA_dial shows for normal_AA_strategy "1" (toksvig)
dial = nodes.ATTRS_BY_CLASS['DwaBaseMaterial']['normal_AA_dial']
assert not n._enabled(dial)
n.mr_normal_AA_strategy = 'toksvig'
assert n._enabled(dial)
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
# Section state and socket visibility survive save and reload
m.use_fake_user = True
blend = str(Path(out).with_suffix('.blend'))
bpy.ops.wm.save_as_mainfile(filepath=blend)
bpy.ops.wm.open_mainfile(filepath=blend)
n = bpy.data.materials['T'].node_tree.nodes[dwa]; s = n.sockets()
assert n.moonray_open[n.SECTIONS.index('Clearcoat')] and s['clearcoat'].enabled
assert s['iridescence'].enabled and not s['fuzz'].enabled
print('MOONRAY_TEST_OK', out)
