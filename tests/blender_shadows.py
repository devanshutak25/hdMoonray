# Volume light filters, Clear Radius and Ignore Shadows From, each checked on the pixels of tiny renders seen from
# above, in scalar and vectorized mode:
#   blender.exe -b --factory-startup --python tests\blender_shadows.py -- <addon_parent> <out_dir>
import sys
from pathlib import Path

import bpy
import numpy as np
import openvdb

sys.path.insert(0, str(Path(__file__).parent))
import harness  # noqa: E402

out_dir, = harness.start_in_dir()
SIZE = 64
failures = []

scene = bpy.context.scene
bpy.ops.object.select_all(action='SELECT')
bpy.ops.object.delete()
scene.world = None
scene.render.engine = 'HYDRA_MOONRAY'
scene.render.resolution_x = scene.render.resolution_y = SIZE
scene.render.image_settings.media_type = 'MULTI_LAYER_IMAGE'
scene.moonray.pixel_samples = 4
scene.moonray.denoise = False
cam = bpy.data.objects.new('Cam', bpy.data.cameras.new('Cam'))
cam.data.type, cam.data.ortho_scale, cam.location = 'ORTHO', 2, (0, 0, 10)
scene.collection.objects.link(cam)
scene.camera = cam


def material(name, alpha=1.0):
    m = bpy.data.materials.new(name)
    bsdf = m.node_tree.nodes['Principled BSDF']
    bsdf.inputs['Base Color'].default_value = 0.8, 0.8, 0.8, 1
    bsdf.inputs['Specular IOR Level'].default_value = 0
    bsdf.inputs['Alpha'].default_value = alpha
    return m


def plane(name, size, location, mat):
    x, y = size[0] / 2, size[1] / 2
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([(-x, -y, 0), (x, -y, 0), (x, y, 0), (-x, y, 0)], [], [(0, 1, 2, 3)])
    mesh.materials.append(mat)
    ob = bpy.data.objects.new(name, mesh)
    ob.location = location
    scene.collection.objects.link(ob)
    return ob


def lamp(kind, energy, z):
    ob = bpy.data.objects.new(kind, bpy.data.lights.new(kind, kind))
    ob.data.energy, ob.location = energy, (0, 0, z)
    scene.collection.objects.link(ob)
    return ob


def group(name, *obs):
    c = bpy.data.collections.new(name)
    for ob in obs:
        c.objects.link(ob)
    return c


def render(name):
    path = out_dir / f'{mode}_{name}.exr'
    harness.render(path)
    exr, _ = harness.read_exr(path)
    img = exr[f'{bpy.context.view_layer.name}.Combined.R']

    def at(x, y=0.0):
        """Mean of a few pixels around a point of the camera's -1..1 view."""
        c, r = int((x + 1) / 2 * SIZE), int((1 - y) / 2 * SIZE)
        return float(img[r - 2:r + 2, c - 2:c + 2].mean())
    return at


def check(name, got, expected, tol=0.08):
    print(mode, name, got, expected)
    if not abs(got - expected) <= tol:  # NaN fails too
        failures.append(f'{mode} {name}: got {got:.3f}, expected {expected:.3f}')


def remove(*obs):
    for ob in obs:
        bpy.data.objects.remove(ob)


def receivers():
    """Two floors side by side under one long blocker; the left one ignores it."""
    grey = material('Grey')
    left, right = (plane(n, (1, 2), (x, 0, 0), grey) for n, x in (('Left', -0.5), ('Right', 0.5)))
    blocker = plane('Blocker', (2, 0.6), (0, 0, 1), grey)
    other = plane('Other', (0.6, 0.4), (0, -0.7, 1), grey)
    for ob in (blocker, other):
        ob.visible_camera = False
    sun = lamp('SUN', 3, 5)
    img = render('receivers_none')
    lit = img(-0.5, 0.7)
    check('blocked left', img(-0.5) / lit, 0)
    check('blocked right', img(0.5) / lit, 0)

    left.moonray.ignore_shadows_from = group('Ignored', blocker)
    for presence in (True, False):  # the two take different paths in MoonRay
        scene.moonray.enable_presence_shadows = presence
        img = render(f'receivers_presence{presence:d}')
        check('ignored left', img(-0.5) / lit, 1)
        check('still right', img(0.5) / lit, 0)
        check('another blocker', img(-0.15, -0.7) / lit, 0)
    scene.moonray.enable_presence_shadows = True

    # The blocker's links to a receiver and to a light at once.
    sun.data.use_shadow = False
    check('with shadow linking', render('receivers_linking')(0.5) / lit, 1)
    sun.data.use_shadow = True

    # Instances of a receiver and of a blocker are like their sources.
    empties = []
    for ob in (left, blocker):
        empty = bpy.data.objects.new('Instance', None)
        empty.instance_type, empty.instance_collection = 'COLLECTION', group('Source', ob)
        scene.collection.objects.unlink(ob)
        scene.collection.objects.link(empty)
        empties.append(empty)
        img = render(f'receivers_instance_{ob.name}')
        check(f'instanced {ob.name}, left', img(-0.5) / lit, 1)
        check(f'instanced {ob.name}, right', img(0.5) / lit, 0)

    left.moonray.ignore_shadows_from = None
    check('reset', render('receivers_reset')(-0.5) / lit, 0)
    remove(left, right, blocker, other, sun, *empties)


def clear_radius():
    """A blocker 1 m below a light that is 4 m above the floor."""
    grey = material('Grey')
    floor, blocker = plane('Floor', (4, 4), (0, 0, 0), grey), plane('Blocker', (0.2, 0.2), (0, 0, 3), grey)
    blocker.visible_camera = False
    light = lamp('POINT', 1000, 4)
    s = light.data.moonray
    blocker.hide_render = True
    lit = render('clear_unblocked')(0)
    blocker.hide_render = False
    check('shadow', render('clear_none')(0) / lit, 0)
    s.clear_radius = 0.5
    check('below the blocker', render('clear_small')(0) / lit, 0)
    s.clear_radius = 2
    check('beyond the blocker', render('clear_large')(0) / lit, 1)
    s.min_shadow_distance = 1
    check('with a minimum distance', render('clear_min')(0) / lit, 1)
    s.min_shadow_distance = 0
    # The floor is 4 m away: halfway through a falloff from 2 to 6 m.
    s.clear_radius_falloff = 4
    check('falloff', render('clear_falloff')(0) / lit, 0.5, 0.15)
    remove(floor, blocker, light)


def volume_filter():
    """A grid that is dense (2.0) in x 0..0.8 of its own space."""
    path = out_dir / 'filter.vdb'
    grid = openvdb.FloatGrid()
    grid.name = 'density'
    grid.transform = openvdb.createLinearTransform(voxelSize=0.1)
    grid.fill((0, -20, -20), (8, 20, 20), 2.0)
    openvdb.write(str(path), grids=[grid])
    floor, light = plane('Floor', (4, 4), (0, 0, 0), material('Grey')), lamp('SUN', 3, 5)
    lit = render('volume_none')(0.4)
    f = light.data.moonray.filters.add()
    f.type, f.vdb_file, f.density_max = 'VOLUME', str(path), 2.0
    # Without an object the light places the file: 5 m up, the floor is outside the grid.
    check('placed by the light', render('volume_light')(0.4) / lit, 0)
    f.target = place = bpy.data.objects.new('Place', None)
    scene.collection.objects.link(place)
    img = render('volume_file')
    check('dense', img(0.4) / lit, 1)
    check('empty', img(-0.4) / lit, 0)
    f.invert = True
    img = render('volume_inverted')
    check('inverted dense', img(0.4) / lit, 0)
    check('inverted empty', img(-0.4) / lit, 1)
    f.invert, f.density = False, 0.5
    check('half strength', render('volume_half')(-0.4) / lit, 0.5)
    f.density, f.volume_blur = 1, 0.3
    img = render('volume_blur')
    if not (0.02 < img(0.0) / lit < 0.98 and np.isfinite(img(0.4))):
        failures.append(f'{mode} volume blur: {img(0.0) / lit}')
    f.volume_blur = 0

    # A volume object gives its file and place: turned half around Z, the dense half is on the left. Hidden, too.
    data = bpy.data.volumes.new('Smoke')
    data.filepath = str(path)
    smoke = bpy.data.objects.new('Smoke', data)
    smoke.rotation_euler.z = np.pi
    smoke.hide_render = True
    scene.collection.objects.link(smoke)
    f.vdb_file, f.target = '', smoke
    img = render('volume_object')
    check('object dense', img(-0.4) / lit, 1)
    check('object empty', img(0.4) / lit, 0)
    remove(floor, light, smoke, place)


modes = [i.identifier for i in scene.moonray.bl_rna.properties['execution_mode'].enum_items]
for mode in ('scalar', 'vectorized'):
    assert mode in modes, modes
    scene.moonray.execution_mode = mode
    receivers()
    clear_radius()
    volume_filter()

harness.finish(failures)
