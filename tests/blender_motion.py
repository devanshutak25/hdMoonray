# Motion blur beyond straight lines between two frames (objects.py): velocity, curved paths, blur regions; each checked
# on the pixels of a tiny render seen from above by an orthographic camera (2 x 2 units):
#   blender.exe -b --factory-startup --python tests\blender_motion.py -- <addon_parent> <out_dir>
import math
import sys
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
import harness  # noqa: E402

out_dir, = harness.start_in_dir()
SIZE, failures = 64, []
scene = bpy.context.scene
for ob in list(scene.objects):
    bpy.data.objects.remove(ob)
scene.render.engine = 'HYDRA_MOONRAY'
scene.render.resolution_x = scene.render.resolution_y = SIZE
scene.render.image_settings.media_type = 'MULTI_LAYER_IMAGE'
scene.render.film_transparent = True
scene.render.use_persistent_data = True  # what a case leaves behind must not reach the next
scene.moonray.pixel_samples = 8
scene.moonray.denoise = False
scene.render.use_motion_blur, scene.render.motion_blur_shutter = True, 1.0
fps = scene.render.fps / scene.render.fps_base
cam = bpy.data.objects.new('Cam', bpy.data.cameras.new('Cam'))
cam.data.type, cam.data.ortho_scale, cam.location = 'ORTHO', 2, (0, 0, 10)
scene.collection.objects.link(cam)
scene.camera = cam
emission = bpy.data.materials.new('E')
emission.node_tree.nodes.clear()
out, em = (emission.node_tree.nodes.new(f'ShaderNode{n}') for n in ('OutputMaterial', 'Emission'))
emission.node_tree.links.new(em.outputs[0], out.inputs['Surface'])


def square(size=0.4, x=0.0, **attributes):
    """A square around x, with point attributes that are the same everywhere."""
    h = size / 2
    mesh = bpy.data.meshes.new('Square')
    mesh.from_pydata([(x - h, -h, 0), (x + h, -h, 0), (x + h, h, 0), (x - h, h, 0)], [], [(0, 1, 2, 3)])
    for name, v in attributes.items():
        mesh.attributes.new(name, 'FLOAT_VECTOR', 'POINT').data.foreach_set('vector', v * 4)
    mesh.materials.append(emission)
    ob = bpy.data.objects.new('Square', mesh)
    scene.collection.objects.link(ob)
    return ob


def animate(ob, path, keys):
    for frame, value in keys:
        setattr(ob, path, value)
        ob.keyframe_insert(path, frame=frame)
    for fc in ob.animation_data.action.layers[0].strips[0].channelbags[0].fcurves:
        for k in fc.keyframe_points:
            k.interpolation = 'LINEAR'


def alpha(name):
    scene.frame_set(10)
    path = out_dir / f'motion_{name}.exr'
    harness.render(path)
    return harness.read_exr(path)[0][f'{bpy.context.view_layer.name}.Combined.A']


def at(img, x, y=0.0):
    c, r = int((x + 1) / 2 * SIZE), int((1 - y) / 2 * SIZE)
    return float(img[max(r - 2, 0):r + 2, max(c - 2, 0):c + 2].mean())


def check(what, got, want, tol=0.08):
    print(what, np.round(np.asarray(got, float), 2).tolist())
    if not np.allclose(got, want, atol=tol):
        failures.append(f'{what}: {np.round(got, 3).tolist()} instead of {want}')


XS = (-0.8, -0.5, 0, 0.5, 0.8)
SMEAR = [0, 0.2, 0.4, 0.2, 0]  # a square of 0.4 that moves by 1, from -0.5 to 0.5

# --- velocity: a unit per frame, from a mesh that is where the shutter opens
ob = square(x=-0.5, velocity=(fps, 0, 0))
check('off', [at(alpha('velocity_off'), x) for x in XS], [0, 1, 0, 0, 0], 0.02)
ob.moonray.velocity_blur, ob.moonray.velocity_whole_frames = True, False
check('velocity', [at(alpha('velocity'), x) for x in XS], SMEAR)
ob.moonray.velocity_scale = 0
check('velocity scale 0', [at(alpha('velocity_scale'), x) for x in XS], [0, 1, 0, 0, 0], 0.02)
ob.moonray.velocity_scale = 1
ob.moonray.velocity_blur = False  # the points and velocities are put back, with Persistent Data
check('off again', [at(alpha('velocity_off_again'), x) for x in XS], [0, 1, 0, 0, 0], 0.02)
bpy.data.objects.remove(ob)

# From the whole frame before (9), the shutter opens at 9.5.
ob = square(x=-1.0, velocity=(fps, 0, 0))
ob.moonray.velocity_blur = True
check('whole frames', [at(alpha('velocity_whole'), x) for x in XS], SMEAR)
bpy.data.objects.remove(ob)

# Starts at rest and accelerates to reach 1 after a frame: half the time in the first quarter of the way.
ob = square(0.1, x=-0.5, velocity=(0, 0, 0), acceleration=(2 * fps * fps, 0, 0))
ob.moonray.velocity_blur, ob.moonray.velocity_whole_frames = True, False
img = alpha('acceleration')
half = int((-0.25 + 1) / 2 * SIZE)
row = img[SIZE // 2]
check('acceleration: share of the first quarter', [row[:half].sum() / row.sum()], [0.5])
bpy.data.objects.remove(ob)

# --- paths: a quarter turn about a point 0.6 away: the chord passes at 0.42, the arc at 0.6
pivot = bpy.data.objects.new('Pivot', None)
scene.collection.objects.link(pivot)
animate(pivot, 'rotation_euler', ((9, (0, 0, -math.pi / 2)), (11, (0, 0, math.pi / 2))))
ob = square(0.2, x=0.6)
ob.parent = pivot
img = alpha('chord')
check('chord', [at(img, 0.42) > 0.1, at(img, 0.6) < 0.05], [1, 1], 0)
ob.moonray.motion_path = 'CURVED'
img = alpha('arc')
check('arc', [at(img, 0.38) < 0.05, at(img, 0.6) > 0.1], [1, 1], 0)
ob.moonray.motion_path = 'LINEAR'
img = alpha('chord_again')
check('chord again', [at(img, 0.42) > 0.1, at(img, 0.6) < 0.05], [1, 1], 0)
ob.parent = None
# The same turn about its own origin.
animate(ob, 'rotation_euler', ((9, (0, 0, -math.pi / 2)), (11, (0, 0, math.pi / 2))))
ob.moonray.motion_path = 'ROTATION'
img = alpha('rotation')
check('rotation', [at(img, 0.38) < 0.05, at(img, 0.6) > 0.1], [1, 1], 0)
bpy.data.objects.remove(ob)
bpy.data.objects.remove(pivot)

# --- regions: a square that moves up by 1; an empty holds its right half still, where it is at shutter close
regions = bpy.data.collections.new('Regions')
scene.collection.children.link(regions)
empty = bpy.data.objects.new('Region', None)
empty.empty_display_size, empty.location, empty.scale = 0.5, (0.6, 0, 0), (1, 4, 4)
empty.moonray.region_softness = 0
regions.objects.link(empty)
mesh = bpy.data.meshes.new('Two')
corners = (-0.2, -0.2), (0.2, -0.2), (0.2, 0.2), (-0.2, 0.2)
mesh.from_pydata([(x + dx, y, 0) for x in (-0.6, 0.6) for dx, y in corners], [], [(0, 1, 2, 3), (4, 5, 6, 7)])
mesh.materials.append(emission)
ob = bpy.data.objects.new('Two', mesh)
scene.collection.objects.link(ob)
animate(ob, 'location', ((9, (0, -1, 0)), (11, (0, 1, 0))))
ob.moonray.blur_regions = regions
for path in ('LINEAR', 'CURVED'):
    ob.moonray.motion_path = path
    img = alpha(f'region_{path}')
    check(f'region {path}, outside', [at(img, -0.6, y) for y in XS], SMEAR)
    check(f'region {path}, inside', [at(img, 0.6, y) for y in XS], [0, 0, 0, 1, 0], 0.05)
empty.moonray.region_strength = 1
check('region at full strength', [at(alpha('region_full'), 0.6, y) for y in XS], SMEAR)
ob.moonray.blur_regions = None
check('no regions', [at(alpha('region_none'), 0.6, y) for y in XS], SMEAR)

harness.finish(failures)
