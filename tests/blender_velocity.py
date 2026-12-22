# Velocity Blur with real data: an Alembic cache with changing topology and a Mantaflow liquid, both made here. Checks
# the unit of Blender's "velocity" attribute against the motion of the points, and the blur against Cycles.
#   blender.exe -b --factory-startup --python tests\blender_velocity.py -- <addon_parent> <out_dir>
import math
import shutil
import sys
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
import harness  # noqa: E402

out_dir, = harness.start_in_dir()
from moonray_hydra import motion, objects  # noqa: E402

failures, SIZE = [], 150


def scene_with(fps):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene, r = bpy.context.scene, bpy.context.scene.render
    r.fps, scene.frame_start, scene.frame_end = fps, 1, 12
    r.resolution_x = r.resolution_y = SIZE
    r.film_transparent, r.motion_blur_shutter = True, 1.0
    r.image_settings.file_format, r.image_settings.color_mode = 'OPEN_EXR', 'RGBA'
    scene.moonray.pixel_samples, scene.moonray.denoise = 6, False
    scene.cycles.samples, scene.cycles.use_denoising = 64, False
    cam = scene.camera = bpy.data.objects.new('Cam', bpy.data.cameras.new('Cam'))
    scene.collection.objects.link(cam)
    cam.data.type, cam.data.ortho_scale = 'ORTHO', 3
    return scene


def points(ob):
    """(world-space points, velocities) of an object now."""
    ev = ob.evaluated_get(bpy.context.evaluated_depsgraph_get())
    co = objects._get(ev.data.vertices, 'co', np.float32, 3) @ np.array(ev.matrix_world.to_3x3()).T
    return co + np.array(ev.matrix_world.translation), objects._get(
        ev.data.attributes['velocity'].data, 'vector', np.float32, 3)


def check(ok, text):
    print('ok  ' if ok else 'DIFF', text, flush=True)
    if not ok:
        failures.append(text)


def blur(ob, name, width):
    """The blurred silhouette against Cycles' and against the still one, which it is centred on. width: of its blur."""
    scene, r, found = bpy.context.scene, bpy.context.scene.render, {}
    ob.moonray.velocity_blur = True
    for kind in ('still', 'CYCLES', 'HYDRA_MOONRAY'):
        r.engine, r.use_motion_blur = kind if kind != 'still' else 'CYCLES', kind != 'still'
        path = out_dir / f'{name}_{kind}.exr'
        harness.render(path)
        rows = harness.read_exr(path)[0]['A']
        column = rows[:, SIZE // 2 - 8:SIZE // 2 + 8].mean(axis=1)  # the motion is vertical in the image
        total, at = column.sum(), np.arange(SIZE) * scene.camera.data.ortho_scale / SIZE
        found[kind] = np.nonzero(column > 0.03)[0][[0, -1]] * scene.camera.data.ortho_scale / SIZE, column @ at / total
    grown = {k: np.ptp(v[0]) - np.ptp(found['still'][0]) for k, v in found.items()}
    moved = found['HYDRA_MOONRAY'][1] - found['still'][1]
    check(abs(grown['HYDRA_MOONRAY'] - width) < 0.05 and abs(moved) < 0.02,
          f"{name}: blur {grown['HYDRA_MOONRAY']:.2f} long, points move {width:.2f}, Cycles {grown['CYCLES']:.2f}; "
          f'off centre by {moved:.3f}')
    return grown


# --- Alembic: a grid that gets a row of vertices more each frame, with 6 units per second down -Z
scene = scene_with(24)
tree = bpy.data.node_groups.new('Cache', 'GeometryNodeTree')
tree.interface.new_socket('Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
new, link = tree.nodes.new, tree.links.new
grid, time, move, store, turn = (new(t) for t in (
    'GeometryNodeMeshGrid', 'GeometryNodeInputSceneTime', 'GeometryNodeSetPosition', 'GeometryNodeStoreNamedAttribute',
    'GeometryNodeTransform'))
count, height, offset = new('ShaderNodeMath'), new('ShaderNodeMath'), new('ShaderNodeCombineXYZ')
count.operation, count.inputs[1].default_value = 'ADD', 2
height.operation, height.inputs[1].default_value = 'MULTIPLY', -6
link(time.outputs['Frame'], count.inputs[0])
link(count.outputs[0], grid.inputs['Vertices X'])
link(time.outputs['Seconds'], height.inputs[0])
link(height.outputs[0], offset.inputs['Z'])
turn.inputs['Rotation'].default_value = math.pi / 2, 0, 0
link(grid.outputs[0], turn.inputs['Geometry'])
link(turn.outputs[0], move.inputs['Geometry'])
link(offset.outputs[0], move.inputs['Offset'])
store.data_type, store.domain = 'FLOAT_VECTOR', 'POINT'
store.inputs['Name'].default_value = 'velocity'
next(i for i in store.inputs if i.name == 'Value' and i.enabled).default_value = 0, 0, -6
link(move.outputs[0], store.inputs['Geometry'])
link(store.outputs[0], new('NodeGroupOutput').inputs[0])
source = bpy.data.objects.new('Source', bpy.data.meshes.new('Source'))
scene.collection.objects.link(source)
source.modifiers.new('Cache', 'NODES').node_group = tree
source.select_set(True)
cache = str(out_dir / 'cache.abc')
bpy.ops.wm.alembic_export(filepath=cache, start=1, end=12, selected=True)
bpy.data.objects.remove(source)
bpy.ops.wm.alembic_import(filepath=cache, as_background_job=False)
ob = bpy.context.selected_objects[0]
seen = {}
for frame in (6, 7, 8):
    scene.frame_set(frame)
    seen[frame] = points(ob)
assert len(seen[6][0]) != len(seen[7][0]), 'the topology should change'
moved, velocity = (seen[8][0].mean(axis=0) - seen[6][0].mean(axis=0)) * 24 / 2, seen[7][1].mean(axis=0)
check(np.allclose(moved, velocity, atol=0.01),
      f'Alembic: points move {moved.round(2)} a second, velocity {velocity.round(2)}')
scene.frame_set(7, subframe=0.5)
check(np.allclose(points(ob)[0].mean(axis=0), seen[7][0].mean(axis=0)), 'Alembic: changes at whole frames')
scene.frame_set(7)
c = seen[7][0].mean(axis=0)
scene.camera.location, scene.camera.rotation_euler = (c[0], -10, c[2]), (math.pi / 2, 0, 0)
grown = blur(ob, 'alembic', 6 / 24)
check(abs(grown['CYCLES'] - grown['HYDRA_MOONRAY']) < 0.05, 'Alembic: like Cycles')

# --- a falling liquid ball, far from the frame rate at which the attribute is right
fps = 60
scene = scene_with(fps)
bpy.ops.mesh.primitive_cube_add(size=4, location=(0, 0, 2))
domain = bpy.context.object
bpy.ops.object.modifier_add(type='FLUID')
domain.modifiers[0].fluid_type = 'DOMAIN'
d = domain.modifiers[0].domain_settings
cache = out_dir / 'liquid'
shutil.rmtree(cache, ignore_errors=True)
d.domain_type, d.resolution_max, d.use_mesh, d.use_speed_vectors = 'LIQUID', 32, True, True
d.cache_directory, d.cache_type, d.cache_data_format = str(cache), 'MODULAR', 'UNI'
d.cache_frame_start, d.cache_frame_end = 1, 12
bpy.ops.mesh.primitive_uv_sphere_add(radius=0.6, location=(0, 0, 3))
ball = bpy.context.object
ball.hide_render = True
bpy.ops.object.modifier_add(type='FLUID')
ball.modifiers[0].fluid_type = 'FLOW'
flow = ball.modifiers[0].flow_settings
flow.flow_type, flow.flow_behavior, flow.use_initial_velocity = 'LIQUID', 'GEOMETRY', True
flow.velocity_coord = 0, 0, -6
bpy.context.view_layer.objects.active = domain
bpy.context.view_layer.update()
assert bpy.ops.fluid.bake_data() == {'FINISHED'} and bpy.ops.fluid.bake_mesh() == {'FINISHED'}
seen = {}
for frame in range(5, 12):
    scene.frame_set(frame)
    seen[frame] = [a.mean(axis=0) for a in points(domain)]
moved, velocity = (seen[11][0] - seen[5][0])[2] * fps / 6, np.mean([seen[f][1][2] for f in seen])
unit = motion._velocity_unit(domain.evaluated_get(bpy.context.evaluated_depsgraph_get()), points(domain)[1], fps)
check(0.85 < velocity * unit / moved < 1.2,
      f'liquid: points move {moved:.2f} a second, velocity {velocity:.2f} * {unit:.2f} = {velocity * unit:.2f}')
scene.frame_set(8)
c = seen[8][0]
scene.camera.location, scene.camera.rotation_euler = (c[0], -10, c[2]), (math.pi / 2, 0, 0)
blur(domain, 'liquid', abs(seen[9][0] - seen[7][0])[2] / 2)

harness.finish(failures)
