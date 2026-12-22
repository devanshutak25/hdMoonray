# Light portals: a closed room with a window, lit only by the world outside. Checks the light on the floor, seen from the
# ceiling, with the window's area light as an ordinary light, as a portal, and as the portal of worlds that come, go and
# change:
#   blender.exe -b --factory-startup --python tests\blender_portals.py -- <addon_parent> <out_dir>
# Everything is rendered twice: with a new delegate each time, then with one that lives on (Persistent Data), where
# the light and the world change class. Writes <out_dir>/portals_<new|kept>_<case>.exr.
import math
import sys
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
import harness  # noqa: E402

out_dir, = harness.start_in_dir()

scene = bpy.context.scene
bpy.ops.object.select_all(action='SELECT')
bpy.ops.object.delete()
scene.render.engine = 'HYDRA_MOONRAY'
scene.render.resolution_x = scene.render.resolution_y = 64
scene.render.image_settings.media_type = 'MULTI_LAYER_IMAGE'
scene.moonray.pixel_samples = 8
scene.moonray.denoise = False

# 4 x 4 x 3 m; the wall at y = 2 is a frame around a 2 x 1 m window.
verts = [(x, y, z) for z in (0, 3) for x, y in ((-2, -2), (2, -2), (2, 2), (-2, 2))]
verts += [(-1, 2, 1), (1, 2, 1), (1, 2, 2), (-1, 2, 2)]
faces = [(0, 1, 2, 3), (4, 7, 6, 5), (0, 4, 5, 1), (1, 5, 6, 2), (3, 7, 4, 0),
         (3, 2, 9, 8), (2, 6, 10, 9), (6, 7, 11, 10), (7, 3, 8, 11)]
mesh = bpy.data.meshes.new('Room')
mesh.from_pydata(verts, [], faces)
grey = bpy.data.materials.new('Grey')
grey.node_tree.nodes['Principled BSDF'].inputs['Base Color'].default_value = (0.6, 0.6, 0.6, 1)
mesh.materials.append(grey)
scene.collection.objects.link(bpy.data.objects.new('Room', mesh))
cam = bpy.data.objects.new('Cam', bpy.data.cameras.new('Cam'))
cam.location = 0, 0, 2.9  # looks down
scene.collection.objects.link(cam)
scene.camera = cam


def window(x=0.0, width=2.0):
    """A red area light in the window, facing the room."""
    data = bpy.data.lights.new('Window', 'AREA')
    data.shape, data.size, data.size_y, data.energy, data.color = 'RECTANGLE', width, 1, 100, (1, 0, 0)
    ob = bpy.data.objects.new('Window', data)
    ob.location, ob.rotation_euler = (x, 2, 1.5), (math.radians(-90), 0, 0)
    scene.collection.objects.link(ob)
    return ob


def world(name, color=(0, 0, 0, 1)):
    w = bpy.data.worlds.new(name)
    w.node_tree.nodes['Background'].inputs['Color'].default_value = color
    return w


blue, black, procedural = world('Blue', (0, 0.5, 1, 1)), world('Black'), world('Procedural')
tree = procedural.node_tree
tree.links.new(tree.nodes.new('ShaderNodeTexGradient').outputs['Color'], tree.nodes['Background'].inputs['Color'])
tree.nodes['Background'].inputs['Strength'].default_value = 5


def portal(light, on):
    light.moonray.portal = on
    light.update_tag()


def floor(name):
    path = out_dir / f'portals_{name}.exr'
    harness.render(path)
    exr, _ = harness.read_exr(path)
    rgb = np.array([exr[f'{bpy.context.view_layer.name}.Combined.{c}'].mean() for c in 'RGB'])
    assert np.isfinite(rgb).all(), f'{name}: {rgb}'
    print(name, rgb)
    return rgb


failures = []


def check(ok, message):
    if not ok:
        failures.append(message)


for run in ('new', 'kept'):
    scene.render.use_persistent_data = run == 'kept'
    ob = window()
    scene.world = blue
    rgb = floor(f'{run}_light')
    check(rgb[0] > rgb[2], f'{run}: the area light is not red: {rgb}')

    ob.hide_render = True
    open_window = floor(f'{run}_open')
    check(open_window[2] > 1e-3, f'{run}: the world does not light the room: {open_window}')
    ob.hide_render = False

    portal(ob.data, True)
    through = floor(f'{run}_portal')
    check(through[0] < 0.01 * through[2], f'{run}: the portal emits its own light: {through}')
    check(np.allclose(through[1:], open_window[1:], rtol=0.15), f'{run}: portal {through}, without it {open_window}')

    ob.data.energy = 0  # its own power doesn't matter
    check(np.allclose(floor(f'{run}_no_power')[1:], through[1:], rtol=0.05), f'{run}: a portal without power differs')
    ob.data.energy = 100

    for name, w in (('no_world', None), ('black_world', black)):
        scene.world = w
        rgb = floor(f'{run}_{name}')
        check(rgb.max() < 1e-4, f'{run}: a portal with {name} gives light: {rgb}')
    scene.world = procedural
    rgb = floor(f'{run}_procedural')
    check(rgb.max() > 1e-3, f'{run}: a procedural world does not light the room: {rgb}')
    scene.world = blue
    check(np.allclose(floor(f'{run}_world_back')[1:], through[1:], rtol=0.05), f'{run}: the world did not come back')

    ob.rotation_euler.x = math.radians(90)  # faces out
    rgb = floor(f'{run}_reversed')
    check(rgb.max() < 1e-4, f'{run}: a portal lights what is behind it: {rgb}')
    ob.rotation_euler.x = math.radians(-90)

    # The same window as two portals side by side.
    ob.hide_render = True
    halves = [window(x, 1.0) for x in (-0.5, 0.5)]
    for half in halves:
        portal(half.data, True)
    rgb = floor(f'{run}_two')
    check(np.allclose(rgb[1:], through[1:], rtol=0.1), f'{run}: two half portals {rgb}, one {through}')
    for half in halves:
        bpy.data.objects.remove(half)
    ob.hide_render = False

    portal(ob.data, False)
    rgb = floor(f'{run}_light_again')
    check(rgb[0] > rgb[2], f'{run}: the portal did not become a light again: {rgb}')
    bpy.data.objects.remove(ob)

harness.finish(failures)
