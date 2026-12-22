# Cryptomatte: renders the factory cube and a sphere with MoonRay and Blender's Object cryptomatte (depth 6) into a
# multilayer EXR, then checks the CryptoObject00..02 layers (4 channels each), the ids (Cryptomatte hashes of the
# object names, so the compositor can find them) and coverage, the manifest metadata, and that the compositor's
# Cryptomatte node extracts the cube's matte. Last, changes of type with Persistent Data, and a Curves object:
#   blender.exe -b --factory-startup --python tests\blender_cryptomatte.py -- <addon_parent> <out_dir> [object|material|asset]
import json
import sys
from pathlib import Path

import bpy
from bpy_extras.object_utils import world_to_camera_view

sys.path.insert(0, str(Path(__file__).parent))
import harness  # noqa: E402

out_dir, *kind = harness.start_in_dir()
out = out_dir / 'cryptomatte.exr'
kind = (kind or ['object'])[0]
import moonray_hydra  # noqa: E402

scene = bpy.context.scene
scene.render.engine = 'HYDRA_MOONRAY'
W, H = 160, 120
scene.render.resolution_x, scene.render.resolution_y = W, H
scene.moonray.pixel_samples = 4
scene.moonray.denoise = False
layer = scene.view_layers[0]
setattr(layer, f'use_pass_cryptomatte_{kind}', True)
layer.pass_cryptomatte_depth = 6
cube = bpy.data.objects['Cube']
bpy.ops.mesh.primitive_uv_sphere_add(radius=0.7, location=(1.8, 1.9, 0))
sphere = bpy.context.object
sphere.data.materials.append(bpy.data.materials.new('SphereMat'))
names = {'object': ('Cube', 'Sphere'), 'material': ('Material', 'SphereMat'), 'asset': ('Cube', 'Sphere')}[kind]
prefix = {'object': 'CryptoObject', 'material': 'CryptoMaterial', 'asset': 'CryptoAsset'}[kind]

# Compositor: Render Layers -> Cryptomatte (the cube's matte) -> Viewer.
tree = bpy.data.node_groups.new('Crypto', 'CompositorNodeTree')
scene.compositing_node_group = tree
rl = tree.nodes.new('CompositorNodeRLayers')
crypto = tree.nodes.new('CompositorNodeCryptomatteV2')
viewer = tree.nodes.new('CompositorNodeViewer')
tree.links.new(rl.outputs['Image'], crypto.inputs['Image'])
tree.links.new(crypto.outputs['Matte'], viewer.inputs[0])

scene.render.image_settings.media_type = 'MULTI_LAYER_IMAGE'
harness.render(out)

exr, meta = harness.read_exr(out)
meta = {k: v for k, v in meta.items() if k.startswith('cryptomatte/')}
layers = [c for c in exr if prefix in c]
assert len(layers) == 12, f"expected 3 layers x 4 channels, got {layers}"


def channel(name):
    return exr[f'{layer.name}.{name}']


def at(ob):
    u, v, _ = world_to_camera_view(scene, scene.camera, ob.matrix_world.translation)
    return H - 1 - int(v * H), int(u * W)  # EXR rows run top-down


ids = {n: moonray_hydra.passes.crypto_id(n) for n in names}
for ob, name in zip((cube, sphere), names):
    r, c = at(ob)
    rank0 = channel(f'{prefix}00.r')[r, c], channel(f'{prefix}00.g')[r, c]
    print(f'MRCM {name}: id {rank0[0]!r} (want {ids[name]!r}), coverage {rank0[1]:.3f}')
    assert rank0[0] == ids[name] and rank0[1] > 0.95, f"{name}: rank 0 is {rank0}"
cov = sum(channel(f'{prefix}{i:02d}.{k}') for i in range(3) for k in 'ga')
assert cov.max() < 1.001 and channel(f'{prefix}00.g')[0, 0] == 0, "coverage over 1, or a matte on the background"

print('MRCM metadata', {k: v[:80] for k, v in meta.items()})
key = next(k for k, v in meta.items() if k.endswith('/name'))
assert meta[key] == f'{layer.name}.{prefix}', meta
manifest = json.loads(meta[key[:-len('name')] + 'manifest'])
assert all(manifest[n] == f'{moonray_hydra.passes.mmh3(n):08x}' for n in names), manifest

# The compositor node finds the layer, and the matte of names[0] covers the cube.
print('MRCM node layer', repr(crypto.layer_name))
crypto.matte_id = names[0]
tree.interface.new_socket('Image', in_out='OUTPUT', socket_type='NodeSocketColor')
group_out = tree.nodes.new('NodeGroupOutput')
tree.links.new(crypto.outputs['Matte'], group_out.inputs[0])
matte_path = out_dir / 'crypto_matte.exr'
scene.render.image_settings.media_type = 'IMAGE'
scene.render.image_settings.file_format = 'OPEN_EXR'
harness.render(matte_path)
matte = harness.read_exr(matte_path)[0]['R'][::-1]  # bottom-up, like at() before flipping
r, c = at(cube)
rs, cs = at(sphere)
print(f'MRCM compositor matte: cube {matte[H - 1 - r, c]:.3f}, sphere {matte[H - 1 - rs, cs]:.3f}')
assert matte[H - 1 - r, c] > 0.95 and matte[H - 1 - rs, cs] < 0.05, "compositor matte is wrong"

# With Persistent Data the ids follow the type, also when Cryptomatte is off at first. Curves have ids too.
data = bpy.data.hair_curves.new('Strands')
data.add_curves([4] * 40)
for i, curve in enumerate(data.curves):
    for j, point in enumerate(curve.points):
        point.position, point.radius = (0.05 * i - 1, 0, 0.7 * j - 1), 0.04
data.materials.append(bpy.data.materials.new('StrandMat'))
strands = bpy.data.objects.new('Strands', data)
strands.location, strands.parent = (-1.8, -1.9, 0), cube
scene.collection.objects.link(strands)
bpy.context.view_layer.update()  # at() reads matrix_world
scene.compositing_node_group = None
scene.render.image_settings.media_type = 'MULTI_LAYER_IMAGE'
scene.render.use_persistent_data = True
types = {'off': None, 'object': ('Cube', 'Sphere', 'Strands'), 'material': ('Material', 'SphereMat', 'StrandMat'),
         'asset': ('Cube', 'Sphere', 'Cube')}
for i, kind in enumerate(('off', 'object', 'material', 'asset', 'off', 'object')):
    for k in ('object', 'material', 'asset'):
        setattr(layer, f'use_pass_cryptomatte_{k}', k == kind)
    path = out_dir / f'kept{i}_{kind}.exr'
    harness.render(path)
    if kind == 'off':
        continue
    ids = harness.read_exr(path)[0][f'{layer.name}.Crypto{kind.title()}00.r']
    for ob, name in zip((cube, sphere, strands), types[kind]):
        got, want = ids[at(ob)], moonray_hydra.passes.crypto_id(name)
        print(f'MRCM kept {i} {kind} {ob.name}: id {got!r} (want {want!r})')
        assert got == want, f"{kind} after a change of type: {ob.name} has {got}, not the id of {name}"
print("MOONRAY_TEST_OK")
