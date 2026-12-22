# MoonRay's own camera settings: bokeh image, stereo eyes, a camera inside a medium, and the sample map. Checks:
#   blender.exe -b --factory-startup --python tests\blender_camera_features.py -- <addon_parent> <out_dir>
# Everything is rendered twice: with a new delegate each time, then with one that lives on (Persistent Data), where
# each setting must also go away again. Writes <out_dir>/camera_<new|kept>_<case>.exr.
import math
import sys
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
import harness  # noqa: E402

out_dir, = harness.start_in_dir()

SIZE = 96
scene = bpy.context.scene
bpy.ops.object.select_all(action='SELECT')
bpy.ops.object.delete()
scene.render.engine = 'HYDRA_MOONRAY'
scene.render.resolution_x = scene.render.resolution_y = SIZE
scene.render.image_settings.media_type = 'MULTI_LAYER_IMAGE'
scene.moonray.sampling_mode = 'uniform'
scene.moonray.pixel_samples = 8
scene.moonray.denoise = False

black, gradient = bpy.data.worlds.new('Black'), bpy.data.worlds.new('Gradient')
black.node_tree.nodes['Background'].inputs['Color'].default_value = (0, 0, 0, 1)
tree = gradient.node_tree
tree.links.new(tree.nodes.new('ShaderNodeTexGradient').outputs['Color'], tree.nodes['Background'].inputs['Color'])


def material(name, shader, **inputs):
    m = bpy.data.materials.new(name)
    nodes = m.node_tree.nodes
    node = nodes.new(shader)
    for k, v in inputs.items():
        node.inputs[k].default_value = v
    out = next(n for n in nodes if n.bl_idname == 'ShaderNodeOutputMaterial')
    m.node_tree.links.new(node.outputs[0], out.inputs['Surface'])
    return m


def add(op, mat, **kw):
    op(**kw)
    ob = bpy.context.object
    ob.data.materials.append(mat)
    return ob


def image(name, pixels):
    """A float image from a (rows bottom-up, columns) array of greys."""
    h, w = pixels.shape
    img = bpy.data.images.new(name, w, h, float_buffer=True, is_data=True)
    rgba = np.ones((h, w, 4), np.float32)
    rgba[..., :3] = pixels[..., None]
    img.pixels.foreach_set(rgba.ravel())
    img.update()
    return img


lamp = add(bpy.ops.mesh.primitive_uv_sphere_add, material('Lamp', 'ShaderNodeEmission', Strength=50), radius=0.3,
           location=(0, 20, 0))
glass = add(bpy.ops.mesh.primitive_uv_sphere_add, material('Glass', 'ShaderNodeBsdfGlass', Roughness=0, IOR=1.333),
            radius=0.8, location=(0, 4, 0), segments=64, ring_count=32)
bpy.ops.object.shade_smooth()
water = add(bpy.ops.mesh.primitive_cube_add, material('Water', 'ShaderNodeBsdfGlass', Roughness=0, IOR=1.333), size=16)
wall = add(bpy.ops.mesh.primitive_plane_add, material('Wall', 'ShaderNodeBsdfDiffuse'), size=30, location=(0, 5, 0),
           rotation=(math.radians(90), 0, 0))
bpy.ops.object.camera_add(rotation=(math.radians(90), 0, 0))  # looks along +Y
scene.camera = bpy.context.object
cam = scene.camera.data

run, failures = '', []


def check(ok, message):
    if not ok:
        failures.append(f'{run}: {message}')


def render(name, world, *visible):
    scene.world = world
    for ob in (lamp, glass, water, wall):
        ob.hide_render = ob not in visible
    path = out_dir / f'camera_{run}_{name}.exr'
    harness.render(path)
    exr, _ = harness.read_exr(path)
    rgb = np.stack([exr[f'{bpy.context.view_layer.name}.Combined.{c}'] for c in 'RGB'], axis=-1)
    check(np.isfinite(rgb).all(), f'{name} has NaN or infinity')
    return np.nan_to_num(rgb).mean(axis=-1)


def spread(grey):
    """(centre x, standard deviation in x, in y) of the light in an image, in pixels."""
    y, x = np.mgrid[:SIZE, :SIZE]
    w = grey / max(grey.sum(), 1e-9)
    cx, cy = (w * x).sum(), (w * y).sum()
    return cx, math.sqrt((w * (x - cx) ** 2).sum()), math.sqrt((w * (y - cy) ** 2).sum())


def noise(grey):
    return np.abs(np.diff(grey, axis=0)).mean()


y, x = np.mgrid[:32, :32]
slit = image('Slit', (np.abs(y - 15.5) < 3).astype(np.float32))  # wide and low
half = image('Half', (x >= 16).astype(np.float32))  # one sample on the left
cam.dof.focus_distance, cam.dof.aperture_fstop = 1.0, 0.4

for run in ('new', 'kept'):
    scene.render.use_persistent_data = run == 'kept'
    s = cam.moonray

    cam.dof.use_dof = True
    _, w, h = spread(render('disk', black, lamp))
    check(0.8 < w / h < 1.25, f'the default bokeh is not round: {w} x {h}')
    s.bokeh_image = slit
    _, w, h = spread(render('slit', black, lamp))
    check(w > 2 * h, f'the bokeh image has no effect: {w} x {h}')
    s.bokeh_image = None
    _, w, h = spread(render('disk_again', black, lamp))
    check(0.8 < w / h < 1.25, f'the bokeh image stays: {w} x {h}')
    cam.dof.use_dof = False

    # Beyond the convergence distance the left eye sees things further left, at it both see them in the same place.
    for cam.type in ('PERSP', 'PANO'):
        cam.panorama_type = 'EQUIRECTANGULAR'
        lamp.scale = [1 if cam.type == 'PERSP' else 5] * 3
        cam.stereo.interocular_distance = 1.0 if cam.type == 'PERSP' else 4.0
        for distance, apart in ((5.0, True), (20.0, False)):
            cam.stereo.convergence_distance = distance
            at = {}
            for s.stereo_eye in ('LEFT', 'CENTER', 'RIGHT'):
                at[s.stereo_eye] = spread(render(f'{cam.type}_{distance:.0f}_{s.stereo_eye}', black, lamp))[0]
            s.stereo_eye = 'CENTER'
            check((at['RIGHT'] - at['LEFT'] > 1) if apart else abs(at['RIGHT'] - at['LEFT']) < 0.5,
                  f'{cam.type}, converging at {distance}: {at}')
            check(abs(at['CENTER'] - (at['LEFT'] + at['RIGHT']) / 2) < 0.5, f'{cam.type}: center not between: {at}')
    cam.type, lamp.scale = 'PERSP', (1, 1, 1)

    # Glass with the IOR of the water around it disappears.
    without = render('no_glass', gradient, water)
    visible = np.abs(render('glass_in_air', gradient, water, glass) - without).mean()
    for s.medium_partly in (True, False):
        s.medium = water
        left = np.abs(render(f'glass_in_water_{s.medium_partly}', gradient, water, glass) - without).mean()
        check(left < 0.3 * visible, f'partly={s.medium_partly}: the glass is still visible: {left}, in air {visible}')
    s.medium = None
    again = np.abs(render('glass_in_air_again', gradient, water, glass) - without).mean()
    check(abs(again - visible) < 0.2 * visible, f'the medium stays: {again}, before {visible}')

    plain = render('no_map', gradient, wall)
    s.sample_map = half
    mapped = render('map', gradient, wall)
    few, many = noise(mapped[:, 4:SIZE // 2 - 4]), noise(mapped[:, SIZE // 2 + 4:-4])
    check(few > 2 * many, f'the sample map has no effect: noise {few}, {many}')
    s.sample_map = None
    check(noise(render('no_map_again', gradient, wall)) < 1.2 * noise(plain) + 1e-6, 'the sample map stays')

harness.finish(failures)
