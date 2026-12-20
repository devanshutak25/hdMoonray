# Light group passes: two lights, an emissive cube and the world, each in its own light group, rendered by MoonRay
# into a multilayer EXR. Checks each Combined_<group> pass has the right channels, isn't empty, that the groups sum
# to the Combined pass, and that the compositor's Render Layers node offers the passes:
#   blender.exe -b --factory-startup --python D:\hdMoonray\tests\blender_lightgroups.py -- <addon_parent> <out.exr> [auto|vectorized|scalar|xpu]
import sys
from pathlib import Path

import bpy
import numpy as np
import OpenImageIO as oiio

addon_parent, out = sys.argv[sys.argv.index('--') + 1:][:2]
sys.path.insert(0, addon_parent)
import moonray_hydra  # noqa: E402
moonray_hydra.register()

scene = bpy.context.scene
scene.render.engine = 'HYDRA_MOONRAY'
scene.render.resolution_x = scene.render.resolution_y = 128
scene.moonray.pixel_samples = 16
scene.moonray.denoise = False
# Execution mode from the command line (default auto, i.e. vectorized): the groups must add up to Combined in each.
scene.moonray.execution_mode = sys.argv[sys.argv.index('--') + 3] if len(sys.argv) > sys.argv.index('--') + 3 else 'auto'
layer = scene.view_layers[0]
GROUPS = ('key', 'fill', 'glow', 'env')
for g in GROUPS:
    bpy.ops.scene.view_layer_add_lightgroup(name=g)
assert [g.name for g in layer.lightgroups] == list(GROUPS)

bpy.data.objects['Light'].lightgroup = 'key'
bpy.ops.object.light_add(type='AREA', location=(-4, -3, 3))
fill = bpy.context.object
fill.data.energy, fill.data.size, fill.data.color = 300, 2, (0.2, 0.4, 1.0)
fill.rotation_euler = (0.8, 0, -0.9)
fill.lightgroup = 'fill'
bpy.ops.mesh.primitive_plane_add(size=20, location=(0, 0, -1))
bpy.ops.mesh.primitive_cube_add(size=0.6, location=(1.6, -1.2, -0.7))
glow = bpy.context.object
m = bpy.data.materials.new('Glow')
em = m.node_tree.nodes['Principled BSDF']
em.inputs['Emission Color'].default_value = (1, 0.3, 0.05, 1)
em.inputs['Emission Strength'].default_value = 8
glow.data.materials.append(m)
glow.lightgroup = 'glow'
world = scene.world
world.node_tree.nodes['Background'].inputs['Color'].default_value = (0.1, 0.25, 0.1, 1)
world.lightgroup = 'env'

passes = {name: ch for name, _, ch, *_ in moonray_hydra._passes(layer)}
for g in GROUPS:
    assert passes[f'Combined_{g}'] == 3, passes

scene.render.image_settings.media_type = 'MULTI_LAYER_IMAGE'
scene.render.filepath = out
bpy.ops.render.render(write_still=True)
assert Path(out).exists(), "no image written"

# Compositor: the Render Layers node offers every light group pass.
tree = bpy.data.node_groups.new('LG', 'CompositorNodeTree')
scene.compositing_node_group = tree
rl = tree.nodes.new('CompositorNodeRLayers')
offered = {s.name for s in rl.outputs if s.enabled}
missing = {f'Combined_{g}' for g in GROUPS} - offered
assert not missing, f"Render Layers node lacks {missing}; has {sorted(offered)}"

# Pixels: each group lights something; together they make the beauty.
def read_exr(path):
    """{channel name: 2D array} over every part: Blender 5 writes multilayer EXRs with one part per pass."""
    out_channels = {}
    for sub in range(oiio.ImageBuf(path).nsubimages):
        buf = oiio.ImageBuf(path, sub, 0)
        s = buf.spec()
        px = buf.get_pixels(oiio.FLOAT).reshape(s.height, s.width, s.nchannels)
        out_channels.update({n: px[:, :, i] for i, n in enumerate(s.channelnames)})
    return out_channels


exr = read_exr(out)


def channels(prefix, comps='RGB'):
    return np.stack([exr[f'{prefix}.{c}'] for c in comps], axis=-1)


layer_prefix = f'{layer.name}.'
combined = channels(layer_prefix + 'Combined')
total = np.zeros_like(combined)
for g in GROUPS:
    c = channels(f'{layer_prefix}Combined_{g}')
    print(f'MRLG {g}: mean {c.mean(axis=(0, 1)).round(4).tolist()}')
    assert c.max() > 0.01, f"light group {g} is empty"
    total += c
err = np.abs(total - combined).mean() / combined.mean()
print(f'MRLG combined mean {combined.mean(axis=(0, 1)).round(4).tolist()}, sum of groups '
      f'{total.mean(axis=(0, 1)).round(4).tolist()}, relative error {err:.4f}')
assert err < 0.02, f"light groups don't add up to Combined (relative error {err:.4f})"
print("MOONRAY_TEST_OK", out)
