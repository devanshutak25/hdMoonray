# Volume objects and the light filter that reads OpenVDB, with files written here (a sequence, several grids,
# transforms), compared with Cycles.
#   blender.exe -b --factory-startup --python tests\blender_volumes.py -- <addon_parent> <out_dir>
import math
import sys
from pathlib import Path

import bpy
import numpy as np
import openvdb

sys.path.insert(0, str(Path(__file__).parent))
import harness  # noqa: E402

out_dir, *only = harness.start_in_dir()
bpy.ops.wm.read_factory_settings(use_empty=True)
scene, failures = bpy.context.scene, []
r = scene.render
r.resolution_x, r.resolution_y, r.film_transparent = 96, 64, True
r.image_settings.file_format, r.image_settings.color_mode = 'OPEN_EXR', 'RGBA'
scene.view_settings.view_transform = 'Raw'
scene.cycles.samples, scene.cycles.use_denoising, scene.cycles.volume_biased = 64, False, True
scene.moonray.pixel_samples, scene.moonray.denoise = 6, False
cam = scene.camera = bpy.data.objects.new('Cam', bpy.data.cameras.new('Cam'))
scene.collection.objects.link(cam)
cam.data.type, cam.data.ortho_scale = 'ORTHO', 6
cam.location, cam.rotation_euler = (0, -10, 0), (math.pi / 2, 0, 0)
sun = bpy.data.objects.new('Sun', bpy.data.lights.new('Sun', 'SUN'))
sun.rotation_euler, sun.data.energy = (0.6, 0.4, 0), 3
scene.collection.objects.link(sun)
VOXEL = 0.025  # MoonRay loses part of the outer voxels: 11% of an emission test at 0.05, 3% at 0.0125


def box(name, low, high, value):
    """A grid of voxels that is filled between two corners, in metres."""
    grid = openvdb.FloatGrid()
    grid.name, grid.gridClass = name, openvdb.GridClass.FOG_VOLUME
    size = [round((b - a) / VOXEL) for a, b in zip(low, high)]
    grid.copyFromArray(np.full(size, value, np.float32), ijk=[round(a / VOXEL) for a in low])
    grid.transform = openvdb.createLinearTransform(voxelSize=VOXEL)
    return grid


files = out_dir / 'vdb'
files.mkdir(exist_ok=True)
for frame in range(1, 5):  # a box that moves up by 0.5 m a frame; other grids elsewhere
    z = -1.5 + 0.5 * frame
    openvdb.write(str(files / f'smoke_{frame:04}.vdb'), grids=[
        box('temperature', (1, -0.5, -1), (2, 0.5, 0), 1.0), box('density', (-1, -0.5, z), (0.5, 0.5, z + 1), 1.0),
        box('heat', (-2, -0.5, -1), (-1, 0.5, 0), 2.0)])


def volume(name, first, **nodes):
    vol = bpy.data.volumes.new(name)
    vol.filepath = str(files / first)
    ob = bpy.data.objects.new(name, vol)
    scene.collection.objects.link(ob)
    mat = bpy.data.materials.new(name)
    tree = mat.node_tree
    tree.nodes.clear()
    shader, out = tree.nodes.new('ShaderNodeVolumePrincipled'), tree.nodes.new('ShaderNodeOutputMaterial')
    for k, v in nodes.items():
        shader.inputs[k.replace('_', ' ')].default_value = v
    tree.links.new(shader.outputs[0], out.inputs['Volume'])
    vol.materials.append(mat)
    return ob


def both(name):
    images = []
    for path in harness.render_both(out_dir / name):
        ch, _ = harness.read_exr(path)
        images.append(np.stack([ch[c] for c in 'RGBA'], axis=-1))
    return images


def compare(name, tolerance=0.17, colour=0.2):
    """MoonRay's grids are half a voxel smaller on each side."""
    a, b = both(name)
    core = b[..., 3] > 0.5 * b[..., 3].max()  # Cycles pads the grid, and emission doesn't depend on the density
    alpha = abs(a[..., 3] - b[..., 3]).mean() / max(b[..., 3].mean(), 1e-6)
    a_colour, b_colour = a[core][:, :3].mean(), b[core][:, :3].mean()
    ratio = a_colour / b_colour if b_colour > 1e-5 else 1 + a_colour * 100
    ok = b[..., 3].mean() > 0.005 and alpha < tolerance and abs(ratio - 1) < colour
    text = f'{name}: alpha {a[..., 3].mean():.3f} (Cycles {b[..., 3].mean():.3f}), differs by {alpha:.2f}; colour ' \
           f'MoonRay / Cycles {ratio:.2f}'
    print('ok  ' if ok else 'DIFF', text, flush=True)
    if not ok:
        failures.append(text)


# --- one file, its transforms
ob = volume('Smoke', 'smoke_0002.vdb', Density=2.0)
compare('still')
ob.location, ob.rotation_euler, ob.scale = (0.4, 1, -0.3), (0.2, 0.7, 0.4), (1.3, 0.8, 0.6)
compare('transformed')
ob.location, ob.rotation_euler, ob.scale = (0, 0, 0), (0, 0, 0), (1, 1, 1)
tree = ob.data.materials[0].node_tree
shader = next(n for n in tree.nodes if n.type == 'PRINCIPLED_VOLUME')
shader.inputs['Density Attribute'].default_value = 'heat'
compare('grid_heat')
layer = bpy.context.view_layer
layer.material_override = ob.data.materials[0].copy()
shader.inputs['Density Attribute'].default_value = 'density'
compare('override_heat')
layer.material_override = None
shader.inputs['Emission Strength'].default_value = 0.5
compare("emission")
shader.inputs['Emission Strength'].default_value = 0
shader.inputs['Temperature Attribute'].default_value = ''  # MoonRay can't read it
shader.inputs['Blackbody Intensity'].default_value, shader.inputs['Temperature'].default_value = 1, 1500
compare('blackbody')
shader.inputs['Blackbody Intensity'].default_value = 0
shader.inputs['Color'].default_value = 0.9, 0.3, 0.1, 1
compare('colour')

# --- a sequence: a new file each frame, also with Persistent Data
ob.data.is_sequence, ob.data.frame_duration, ob.data.frame_start = True, 4, 1
ob.data.filepath = str(files / 'smoke_0001.vdb')
r.use_persistent_data = True
for frame in (1, 3, 4):
    scene.frame_set(frame)
    compare(f'frame_{frame}')
r.use_persistent_data = False
ob.data.frame_offset = 1
scene.frame_set(2)
compare('offset')
ob.data.frame_offset, ob.data.is_sequence = 0, False
ob.data.filepath = str(files / 'smoke_0002.vdb')

# --- other shaders: the grid through nodes
for i, (kind, sockets) in enumerate((('ShaderNodeVolumeScatter', ('Color', (0.8, 0.5, 0.2, 1))),
                                     ('ShaderNodeVolumeAbsorption', ('Color', (0.8, 0.5, 0.2, 1))))):
    tree.nodes.clear()
    shader, out = tree.nodes.new(kind), tree.nodes.new('ShaderNodeOutputMaterial')
    source, scale = tree.nodes.new(('ShaderNodeAttribute', 'ShaderNodeVolumeInfo')[i]), tree.nodes.new('ShaderNodeMath')
    if i == 0:
        source.attribute_name = 'heat'
    scale.operation, scale.inputs[1].default_value = 'MULTIPLY', 3
    tree.links.new(source.outputs['Fac' if i == 0 else 'Density'], scale.inputs[0])
    tree.links.new(scale.outputs[0], shader.inputs['Density'])
    tree.links.new(shader.outputs[0], out.inputs['Volume'])
    shader.inputs[sockets[0]].default_value = sockets[1]
    compare(kind)

# --- as a light filter: light only gets to a floor at z 0.25 where the box is around it, also from another grid
ob.data.is_sequence, ob.data.frame_duration = True, 4
ob.data.filepath = str(files / 'smoke_0001.vdb')
ob.hide_render = True
bpy.ops.mesh.primitive_plane_add(size=5, location=(0, 0, 0.25))
floor = bpy.context.object
floor.data.materials.append(bpy.data.materials.new('Floor'))
cam.location, cam.rotation_euler, sun.rotation_euler = (0, 0, 9), (0, 0, 0), (0, 0, 0)
r.engine = 'HYDRA_MOONRAY'


def lit(x, frame, y=0.0):
    scene.frame_set(frame)
    harness.render(out_dir / 'filter.exr')
    image = harness.read_exr(out_dir / 'filter.exr')[0]['G']
    return image[round(32 - y * 16), round(48 + x * 16)]


full = lit(-0.25, 1)
f = sun.data.moonray.filters.add()
f.type, f.target = 'VOLUME', ob
sun.data.update_tag()
r.use_persistent_data = True
for text, value, wanted in (('frame 1, below', lit(-0.25, 1), 0), ('frame 2, inside', lit(-0.25, 2), 1),
                            ('frame 2, beside', lit(1.5, 2), 0), ('frame 4, above', lit(-0.25, 4), 0),
                            ('frame 3, inside', lit(-0.25, 3), 1)):
    ok = abs(value / full - wanted) < 0.05
    print('ok  ' if ok else 'DIFF', f'light filter, {text}: {value / full:.2f}, not {wanted}' if not ok else
          f'light filter, {text}', flush=True)
    if not ok:
        failures.append(f'light filter, {text}: {value / full:.2f}, not {wanted}')
r.use_persistent_data = False  # Blender doesn't update hidden objects then
f.grid, ob.location, ob.rotation_euler, ob.scale = 'heat', (0, 0, 0), (0, 0, math.pi / 2), (1, 1, 1)
ob.location.z = 0.75  # its z -1..0 becomes -0.25..0.75, its x -2..-1 becomes y
for text, value, wanted in (('another grid, turned: inside', lit(0.3, 2, -1.5), 1),
                            ('another grid, turned: outside', lit(0.3, 2, -0.5), 0)):
    if abs(value / full - wanted) > 0.05:
        failures.append(f'light filter, {text}: {value / full:.2f}, not {wanted}')
    print('ok  ' if abs(value / full - wanted) <= 0.05 else 'DIFF', f'light filter, {text}', flush=True)
bpy.data.objects.remove(floor)
sun.data.moonray.filters.clear()
ob.hide_render = ob.data.is_sequence = False
ob.data.filepath = str(files / 'smoke_0002.vdb')
ob.location, ob.rotation_euler = (0, 0, 0), (0, 0, 0)
cam.location, cam.rotation_euler, sun.rotation_euler = (0, -10, 0), (math.pi / 2, 0, 0), (0.6, 0.4, 0)

ob.scale = -1.3, 0.8, 0.6
compare('mirrored')

# --- instances: of a collection, plain, scaled, turned and mirrored; of geometry nodes
ob.scale = 1, 1, 1
source = bpy.data.collections.new('Source')
source.objects.link(ob)
scene.collection.objects.unlink(ob)
empties = []
for x, z, angle, scale in ((-1.7, 1, 0, (1, 1, 1)), (1, 1, 0, (0.7, 0.7, 0.7)), (-1.4, -1, 0.6, (1, 0.8, 1)),
                           (1.2, -1, 0, (-1, 1, 1))):
    e = bpy.data.objects.new('Instance', None)
    e.instance_type, e.instance_collection = 'COLLECTION', source
    e.location, e.rotation_euler.y, e.scale = (x, 0, z), angle, scale
    scene.collection.objects.link(e)
    empties.append(e)
compare('instances')
for e in empties:
    bpy.data.objects.remove(e)
group = bpy.data.node_groups.new('Points', 'GeometryNodeTree')
group.interface.new_socket('Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
line, put, info, out = (group.nodes.new(t) for t in ('GeometryNodeMeshLine', 'GeometryNodeInstanceOnPoints',
                                                     'GeometryNodeObjectInfo', 'NodeGroupOutput'))
line.inputs['Count'].default_value, line.inputs['Offset'].default_value = 3, (1.8, 0, 0)
line.inputs['Start Location'].default_value = -1.8, 0, 0
info.inputs['Object'].default_value, info.inputs['As Instance'].default_value = ob, True
group.links.new(line.outputs[0], put.inputs['Points'])
group.links.new(info.outputs['Geometry'], put.inputs['Instance'])
group.links.new(put.outputs[0], out.inputs[0])
host = bpy.data.objects.new('Host', bpy.data.meshes.new('Host'))
scene.collection.objects.link(host)
host.modifiers.new('Points', 'NODES').node_group = group
compare('nodes_instances')
bpy.data.objects.remove(host)

# --- a grid emits, also as a light on its own smoke and on a floor, like a box of the same size
source.objects.unlink(ob)
scene.collection.objects.link(ob)
tree.nodes.clear()
shader, out = tree.nodes.new('ShaderNodeVolumePrincipled'), tree.nodes.new('ShaderNodeOutputMaterial')
tree.links.new(shader.outputs[0], out.inputs['Volume'])
shader.inputs['Density'].default_value, shader.inputs['Emission Strength'].default_value = 2, 1
sun.data.energy = 1e-6  # not none: MoonRay would add a light
bpy.ops.mesh.primitive_plane_add(size=8, location=(0, 0, -1.2))
bpy.context.object.data.materials.append(bpy.data.materials.new('Floor'))
bpy.ops.mesh.primitive_cube_add(size=1, location=(-0.25 - VOXEL / 2, -VOXEL / 2, -VOXEL / 2))  # voxels are around their corners
cube = bpy.context.object
cube.scale = 1.5, 1, 1
cube.data.materials.append(ob.data.materials[0])
cam.location, cam.rotation_euler, r.engine = (0, -10, 3), (1.3, 0, 0), 'HYDRA_MOONRAY'
empty = bpy.data.objects.new('Instance', None)  # turns the grid round onto itself
empty.instance_type, empty.instance_collection, empty.scale.x, empty.location.x = 'COLLECTION', source, -1, -0.55
scene.collection.objects.link(empty)
smoke = np.zeros((r.resolution_y, r.resolution_x), bool)
smoke[22:40, 34:52] = True
images = {}
for density in (2, 8):  # the denser, the more there is to integrate within a step
    shader.inputs['Density'].default_value = density
    for name in ('box', 'grid', 'instance'):
        cube.hide_render, ob.hide_render = name != 'box', name == 'box'
        for c, wanted in ((source, name == 'instance'), (scene.collection, name != 'instance')):
            if (ob.name in c.objects) != wanted:
                (c.objects.link if wanted else c.objects.unlink)(ob)
        harness.render(out_dir / f'light_{name}_{density}.exr')
        channels = harness.read_exr(out_dir / f'light_{name}_{density}.exr')[0]
        images[name] = channels['G']
        if name == 'box':
            floor = ~smoke & (channels['A'] > 0.5)
            continue
        for text, where in (('smoke', smoke), ('floor', floor)):
            ratio = images[name][where].mean() / images['box'][where].mean()
            text = f'emission, density {density}, {text}: {name} / box {ratio:.2f}'
            print('ok  ' if abs(ratio - 1) < 0.1 else 'DIFF', text, flush=True)
            if abs(ratio - 1) >= 0.1:
                failures.append(text)

harness.finish(failures)
