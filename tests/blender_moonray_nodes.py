# MoonRay shader nodes: creates and exports every one, then renders a material built from them (noise into a
# DwaBaseMaterial, mixed with a DwaMetalMaterial):
#   blender.exe -b --factory-startup --python tests\blender_moonray_nodes.py -- <addon_parent> <out_dir>
import sys, json, bpy
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import harness  # noqa: E402

out_dir, = harness.start_in_dir()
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
        json.dumps(b.network(b.emit(n, n.outputs[0])))
    except Exception as e:
        bad.append((c.bl_idname, repr(e)))
assert not bad, bad
# Add menu: every node in exactly one category, older versions in Legacy
listed = sorted(c.bl_idname for cs in nodes.MENU_ITEMS.values() for c in cs)
assert listed == sorted(c.bl_idname for c in nodes.NODE_CLASSES if c.CLASS not in nodes.UNLISTED), 'menu misses or repeats a node'
legacy = {c.CLASS for c in nodes.MENU_ITEMS['Legacy']}
assert 'LayerMap' in legacy and 'LayerMap_v2' not in legacy and 'DwaVelvetMaterial_v2' not in legacy, legacy
print('MENU', {k: len(v) for k, v in nodes.MENU_ITEMS.items()})
# Sections are socket panels; header toggles and enums drive "enable if" through socket usage inference
n = nt.nodes.new('MoonRay_DwaBaseMaterial'); s = n.sockets(); sec = n.SECTIONS; dwa = n.name
assert n.TOGGLES[sec.index('Clearcoat')] == 'show_clearcoat'
assert not s['albedo'].is_inactive and s['clearcoat'].is_inactive
n.panel_states[sec.index('Clearcoat')].is_collapsed = False
s['show_clearcoat'].default_value = True
assert not s['clearcoat'].is_inactive
nt.links.new(nt.nodes.new('MoonRay_NoiseMap_v2').outputs[0], s['iridescence'])
assert sec[n.SECTION_OF['iridescence_colors']] == 'Iridescence'  # ungrouped, joins by name
# enable_if by enum number: normal_AA_dial is used for normal_AA_strategy "1" (toksvig)
assert s['normal_AA_dial'].is_inactive
nodes._assign(s['normal_AA_strategy'], n.ATTRS_BY_NAME['normal_AA_strategy'], 'toksvig')
assert not s['normal_AA_dial'].is_inactive
# material: noise -> DwaBase albedo, mixed with metal
mat = bpy.data.materials['Material']; nt = mat.node_tree
for n in list(nt.nodes):
    if n.bl_idname != 'ShaderNodeOutputMaterial': nt.nodes.remove(n)
outn = nt.nodes['Material Output']
base = nt.nodes.new('MoonRay_DwaBaseMaterial'); noise = nt.nodes.new('MoonRay_NoiseMap_v2')
metal = nt.nodes.new('MoonRay_DwaMetalMaterial'); mix = nt.nodes.new('MoonRay_DwaMixMaterial')
nt.links.new(noise.outputs[0], base.sockets()['albedo'])
ms = mix.sockets()
nt.links.new(base.outputs[0], ms['material0'])
nt.links.new(metal.outputs[0], ms['material1'])
nt.links.new(mix.outputs[0], outn.inputs['Surface'])
assert "'DwaMixMaterial'" in str(export.translate_material(mat, '/scene/M_X')[0])
scene.render.resolution_x, scene.render.resolution_y = 320, 240
scene.moonray.pixel_samples = 4
harness.render(out_dir / 'nodes.png')
# Panel states, values and usage survive save and reload
m.use_fake_user = True
blend = str(out_dir / 'nodes.blend')
bpy.ops.wm.save_as_mainfile(filepath=blend)
bpy.ops.wm.open_mainfile(filepath=blend)
n = bpy.data.materials['T'].node_tree.nodes[dwa]; s = n.sockets()
assert not n.panel_states[n.SECTIONS.index('Clearcoat')].is_collapsed and not s['clearcoat'].is_inactive
assert s['iridescence'].is_linked and s['fuzz'].is_inactive and s['show_clearcoat'].default_value
print('MOONRAY_TEST_OK')
