# The brightness of a white floor under each type of light, against Cycles.
#   blender.exe -b --factory-startup --python tests\blender_light_strength.py -- <addon_parent> <out_dir>
import sys
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).parent))
import harness  # noqa: E402

out_dir, = harness.start_in_dir()
bpy.ops.wm.read_factory_settings(use_empty=True)
scene, failures = bpy.context.scene, []
r = scene.render
r.resolution_x = r.resolution_y = 16
r.image_settings.file_format, scene.view_settings.view_transform = 'OPEN_EXR', 'Raw'
scene.moonray.pixel_samples, scene.moonray.denoise = 8, False
scene.cycles.samples, scene.cycles.use_denoising = 256, False
bpy.ops.mesh.primitive_plane_add(size=10)
floor = bpy.data.materials.new('Floor')
nodes = floor.node_tree.nodes
nodes.clear()
diffuse, output = nodes.new('ShaderNodeBsdfDiffuse'), nodes.new('ShaderNodeOutputMaterial')
floor.node_tree.links.new(diffuse.outputs[0], output.inputs['Surface'])
bpy.context.object.data.materials.append(floor)
cam = scene.camera = bpy.data.objects.new('Cam', bpy.data.cameras.new('Cam'))
cam.location, cam.data.lens = (0, 0, 5), 200
scene.collection.objects.link(cam)

for name, kind, props in (
        ('sun', 'SUN', {'energy': 3}), ('sun, wide', 'SUN', {'energy': 3, 'angle': 1.0, 'exposure': 1}),
        ('sun, a point', 'SUN', {'energy': 3, 'angle': 0}),
        ('sun, not normalized', 'SUN', {'energy': 30, 'angle': 0.5, 'normalize': False}),
        ('point', 'POINT', {'energy': 1000}), ('point, 1 m', 'POINT', {'energy': 1000, 'shadow_soft_size': 1}),
        ('area', 'AREA', {'energy': 500, 'size': 2}),
        ('disk', 'AREA', {'energy': 500, 'size': 2, 'shape': 'DISK'}),
        ('spot', 'SPOT', {'energy': 1000}),
        ('spot, wide', 'SPOT', {'energy': 1000, 'spot_size': 2, 'shadow_soft_size': 0.5, 'spot_blend': 0})):
    light = bpy.data.lights.new(name, kind)
    for k, v in props.items():
        setattr(light, k, v)
    ob = bpy.data.objects.new(name, light)
    ob.location.z = 8
    scene.collection.objects.link(ob)
    ours, cycles = (harness.read_exr(p)[0]['G'].mean() for p in harness.render_both(out_dir / 'light'))
    bpy.data.objects.remove(ob)
    text = f'{name}: MoonRay / Cycles {ours / cycles:.3f}'
    print('ok  ' if abs(ours / cycles - 1) < 0.02 else 'DIFF', text, flush=True)
    if abs(ours / cycles - 1) >= 0.02:
        failures.append(text)

harness.finish(failures)
