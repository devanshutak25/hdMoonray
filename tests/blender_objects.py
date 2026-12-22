# Object, light, motion, denoise, deep and bake features (objects.py, bake.py), each checked on the pixels of a tiny
# render seen from above by an orthographic camera (2 x 2 units unless noted):
#   blender.exe -b --factory-startup --python tests\blender_objects.py -- <addon_parent> <out_dir> [test ...]
# Prints MOONRAY_TEST_OK n/n, or a line per failure.
import sys
import functools
import math
import traceback
from pathlib import Path

import bpy
import numpy as np
import OpenImageIO as oiio

sys.path.insert(0, str(Path(__file__).parent))
import harness  # noqa: E402

out_dir, *only = harness.start_in_dir()
import moonray_hydra  # noqa: E402

print = functools.partial(print, flush=True)
SIZE = 64
TESTS = []


def test(fn):
    TESTS.append(fn)
    return fn


def reset():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.engine = 'HYDRA_MOONRAY'
    scene.render.resolution_x = scene.render.resolution_y = SIZE
    scene.render.image_settings.media_type = 'MULTI_LAYER_IMAGE'
    scene.render.film_transparent = True
    scene.moonray.pixel_samples = 4
    scene.moonray.denoise = False
    cam = bpy.data.objects.new('Cam', bpy.data.cameras.new('Cam'))
    cam.data.type, cam.data.ortho_scale = 'ORTHO', 2
    cam.location = 0, 0, 10
    scene.collection.objects.link(cam)
    scene.camera = cam
    return scene


def render(name):
    """The Combined pass, top row first."""
    path = out_dir / f'{name}.exr'
    harness.render(path)
    exr, _ = harness.read_exr(path)
    return np.stack([exr[f'{bpy.context.view_layer.name}.Combined.{c}'] for c in 'RGBA'], axis=-1)


def at(img, x, y):
    """Mean of a few pixels around a point of the camera's -1..1 view."""
    c, r = int((x + 1) / 2 * SIZE), int((1 - y) / 2 * SIZE)
    return img[max(r - 2, 0):r + 2, max(c - 2, 0):c + 2].mean(axis=(0, 1))


def material(name, node=None, **props):
    """An emission material; node is a shader node type whose first output (or props['output']) is the colour."""
    m = bpy.data.materials.new(name)
    m.node_tree.nodes.clear()
    out, em = m.node_tree.nodes.new('ShaderNodeOutputMaterial'), m.node_tree.nodes.new('ShaderNodeEmission')
    m.node_tree.links.new(em.outputs[0], out.inputs['Surface'])
    if node:
        output = props.pop('output', 0)
        n = m.node_tree.nodes.new(node)
        for k, v in props.items():
            setattr(n, k, v)
        m.node_tree.links.new(n.outputs[output], em.inputs['Color'])
    else:
        em.inputs['Color'].default_value = props.get('color', (1, 1, 1, 1))
    return m


def diffuse():
    m = bpy.data.materials.new('Diffuse')
    m.node_tree.nodes.clear()
    out, d = m.node_tree.nodes.new('ShaderNodeOutputMaterial'), m.node_tree.nodes.new('ShaderNodeBsdfDiffuse')
    m.node_tree.links.new(d.outputs[0], out.inputs['Surface'])
    return m


def plane(size, location, mat):
    bpy.ops.mesh.primitive_plane_add(size=size, location=location)
    ob = bpy.context.object
    if mat:
        ob.data.materials.append(mat)
    return ob


def sun(energy=3.0, location=(0, 0, 5)):
    ob = bpy.data.objects.new('Sun', bpy.data.lights.new('Sun', 'SUN'))
    ob.data.energy, ob.location = energy, location
    bpy.context.scene.collection.objects.link(ob)
    return ob


def collection(name, include=(), exclude=()):
    c = bpy.data.collections.new(name)
    for ob in (*include, *exclude):
        c.objects.link(ob)
    for member, ob in zip(c.collection_objects, c.objects):
        member.light_linking.link_state = 'INCLUDE' if ob in include else 'EXCLUDE'
    return c


def close(a, b, tol=0.03):
    a, b = np.asarray(a), np.asarray(b)
    assert np.abs(a - b).max() < tol, f'got {a.round(3).tolist()}, expected {b.tolist()}'


@test
def visibility():
    reset()
    plane(1, (0, 0, 0), material('E'))
    assert at(render('vis_on'), 0, 0)[3] > 0.95
    bpy.context.object.visible_camera = False
    close(at(render('vis_off'), 0, 0), [0, 0, 0, 0])


@test
def mirrored():
    """A negative scale, of an object, of an instance and of what is instanced, doesn't turn smooth surfaces black."""
    scene = reset()
    sun()
    source = bpy.data.collections.new('Source')
    for x, scale in ((-0.75, 1), (-0.25, -1), (0, 1), (0, -1)):
        bpy.ops.mesh.primitive_uv_sphere_add(radius=0.2, location=(x, 0.5 if x else 0, 0))
        ob = bpy.context.object
        bpy.ops.object.shade_smooth()
        ob.data.materials.append(diffuse())
        ob.scale.x = scale
        if not x:
            ob.users_collection[0].objects.unlink(ob)
            source.objects.link(ob)
            ob.location.x = 0.25 * scale
    for y, scale in ((-0.1, 1), (-0.7, -1)):
        empty = bpy.data.objects.new('Instance', None)
        empty.instance_type, empty.instance_collection = 'COLLECTION', source
        empty.location.y, empty.scale.x = y, scale
        scene.collection.objects.link(empty)
    img = render('mirrored')
    lit = at(img, -0.75, 0.5)[0]
    assert lit > 0.5, f'unlit sphere ({lit})'
    for x, y in ((-0.25, 0.5), (-0.25, -0.1), (0.25, -0.1), (-0.25, -0.7), (0.25, -0.7)):
        close(at(img, x, y)[0], lit)


@test
def light_linking():
    reset()
    a, b, lamp = plane(0.8, (-0.5, 0, 0), diffuse()), plane(0.8, (0.5, 0, 0), diffuse()), sun()
    img = render('link_none')
    lit = at(img, -0.5, 0)[0]
    assert lit > 0.1, f'unlit plane ({lit})'
    close(at(img, 0.5, 0)[0], lit)
    lamp.light_linking.receiver_collection = collection('Recv', include=[b])
    img = render('link_include')
    close([at(img, -0.5, 0)[0], at(img, 0.5, 0)[0]], [0, lit])
    lamp.light_linking.receiver_collection = collection('Recv2', exclude=[b])
    img = render('link_exclude')
    close([at(img, -0.5, 0)[0], at(img, 0.5, 0)[0]], [lit, 0])


@test
def shadow_linking():
    reset()
    plane(4, (0, 0, 0), diffuse())
    blocker = plane(0.8, (0, 0, 1), diffuse())
    blocker.visible_camera = False
    lamp = sun()
    img = render('shadow_on')
    lit = at(img, -0.8, 0)[0]
    assert at(img, 0, 0)[0] < 0.3 * lit, 'no shadow to begin with'
    lamp.light_linking.blocker_collection = collection('Block', exclude=[blocker])
    close(at(render('shadow_excluded'), 0, 0)[0], lit, 0.05)
    lamp.light_linking.blocker_collection = None
    lamp.data.use_shadow = False
    close(at(render('shadow_off'), 0, 0)[0], lit, 0.05)


@test
def primvar_aov():
    """A primvar AOV shows an attribute that no connected node reads."""
    reset()
    ob = plane(1.8, (0, 0, 0), None)
    for d in ob.data.color_attributes.new('Paint', 'FLOAT_COLOR', 'CORNER').data:
        d.color = 0.2, 0.6, 0.9, 1
    ob.data.materials.append(material('Plain'))
    layer = bpy.context.view_layer
    aov = layer.moonray_aovs.add()
    aov.name, aov.kind, aov.expression = 'Paint', 'primvars', 'Paint'
    try:
        render('primvar_aov')
    finally:
        layer.moonray_aovs.clear()
    exr, _ = harness.read_exr(out_dir / 'primvar_aov.exr')
    close([exr[f'{layer.name}.Paint.{c}'][SIZE // 2, SIZE // 2] for c in 'RGB'], [0.2, 0.6, 0.9])


@test
def attributes():
    reset()
    ob = plane(1.8, (0, 0, 0), None)
    me = ob.data
    color = me.color_attributes.new('Paint', 'FLOAT_COLOR', 'CORNER')
    for d in color.data:
        d.color = 0.2, 0.6, 0.9, 0.25
    value = me.attributes.new('weight', 'FLOAT', 'POINT')
    for d, v in zip(value.data, me.vertices):
        d.value = 1.0 if v.co.x > 0 else 0.0
    uv = me.uv_layers.new(name='Second')
    for d in uv.uv:
        d.vector = 0.25, 0.75
    ob['heat'] = 0.4
    ob.color = 0.1, 0.5, 0.3, 1
    cases = [('ShaderNodeVertexColor', {'layer_name': 'Paint'}, [0.2, 0.6, 0.9]),
             ('ShaderNodeVertexColor', {}, [0.2, 0.6, 0.9]),
             ('ShaderNodeVertexColor', {'layer_name': 'Paint', 'output': 'Alpha'}, [0.25] * 3),
             ('ShaderNodeAttribute', {'attribute_name': 'weight'}, [0.5] * 3),
             ('ShaderNodeAttribute', {'attribute_name': 'heat', 'attribute_type': 'OBJECT'}, [0.4] * 3),
             ('ShaderNodeUVMap', {'uv_map': 'Second'}, [0.25, 0.75, 0]),
             ('ShaderNodeObjectInfo', {'output': 'Color'}, [0.1, 0.5, 0.3])]
    me.materials.append(None)
    for i, (node, props, expected) in enumerate(cases):
        me.materials[0] = material(f'A{i}', node, **props)
        img = render(f'attr_{i}')
        try:
            close(at(img, 0, 0)[:3], expected)
        except AssertionError as e:
            raise AssertionError(f'{node} {props}: {e}') from None


@test
def attributes_per_material():
    """Two materials split the mesh into two prims with their own vertex numbering."""
    reset()
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=4, y_subdivisions=4, size=2)
    me = bpy.context.object.data
    a = me.color_attributes.new('Paint', 'FLOAT_COLOR', 'POINT')
    for d, v in zip(a.data, me.vertices):
        d.color = (v.co.x + 1) / 2, (v.co.y + 1) / 2, 0, 1
    for i in range(2):
        me.materials.append(material(f'P{i}', 'ShaderNodeVertexColor', layer_name='Paint'))
    for p in me.polygons:
        p.material_index = int(p.center.y > 0)
    img = render('attr_split')
    for x, y in ((-0.6, -0.6), (0.6, -0.6), (-0.6, 0.6), (0.6, 0.6)):
        close(at(img, x, y)[:2], [(x + 1) / 2, (y + 1) / 2], 0.05)


@test
def subdivision():
    reset()
    bpy.ops.mesh.primitive_cube_add(size=1.6)
    ob = bpy.context.object
    ob.data.materials.append(material('UV', 'ShaderNodeUVMap', uv_map='UVMap'))
    flat = render('subd_none')
    assert flat[..., 3].mean() > 0.6
    ob.moonray.subdivision, ob.moonray.subdivision_resolution = 'SIMPLE', 4
    img = render('subd_simple')
    close(img[..., 3].mean(), flat[..., 3].mean(), 0.01)
    close(at(img, 0.3, 0.3)[:3], at(flat, 0.3, 0.3)[:3], 0.05)
    ob.moonray.subdivision = 'CATMULL_CLARK'
    round_ = render('subd_catmull')
    assert at(round_, 0.7, 0.7)[3] < 0.05 and at(round_, 0, 0)[3] > 0.95, 'the cube is not rounded'
    crease = ob.data.attributes.new('crease_edge', 'FLOAT', 'EDGE')
    for d in crease.data:
        d.value = 1.0
    assert render('subd_crease')[..., 3].mean() > round_[..., 3].mean() + 0.1, 'creases have no effect'


def _motion_scene():
    scene = reset()
    scene.moonray.pixel_samples = 8
    scene.render.use_motion_blur, scene.render.motion_blur_shutter = True, 1.0
    scene.frame_set(10)
    return scene, plane(0.4, (0, 0, 0), material('E'))


def _linear(ob):
    for fc in ob.animation_data.action.layers[0].strips[0].channelbags[0].fcurves:
        for k in fc.keyframe_points:
            k.interpolation = 'LINEAR'


@test
def motion_object():
    scene, ob = _motion_scene()
    for frame, x in ((9, -1.0), (11, 1.0)):  # 1 unit per frame: covers -0.5..0.5 over the centred shutter
        ob.location.x = x
        ob.keyframe_insert('location', frame=frame)
    _linear(ob)
    scene.frame_set(10)
    img = render('mb_object')
    print('MB object profile', img[SIZE // 2, ::8, 3].round(2).tolist())
    close([at(img, x, 0)[3] for x in (-0.8, -0.5, 0, 0.5, 0.8)], [0, 0.2, 0.4, 0.2, 0], 0.08)
    assert scene.frame_current == 10 and abs(ob.location.x) < 1e-4, 'the frame was not restored'
    ob.moonray.motion_blur = False
    close(at(render('mb_object_off'), 0.35, 0)[3], 0, 0.02)


@test
def motion_deform():
    scene, ob = _motion_scene()
    ob.shape_key_add(name='Basis')
    key = ob.shape_key_add(name='Move')
    for d in key.data:
        d.co.x += 2
    for frame, v in ((9, -0.5), (11, 0.5)):
        key.slider_min = -1
        key.value = v
        key.keyframe_insert('value', frame=frame)
    _linear(ob.data.shape_keys)
    scene.frame_set(10)
    img = render('mb_deform')
    close([at(img, x, 0)[3] for x in (-0.8, -0.5, 0, 0.5, 0.8)], [0, 0.2, 0.4, 0.2, 0], 0.08)


@test
def motion_instances():
    scene, ob = _motion_scene()
    c = bpy.data.collections.new('Src')
    scene.collection.objects.unlink(ob)
    c.objects.link(ob)
    inst, still = bpy.data.objects.new('Inst', None), bpy.data.objects.new('Still', None)
    for o in (inst, still):
        o.instance_type, o.instance_collection = 'COLLECTION', c
        scene.collection.objects.link(o)
    still.location.y = -0.7
    for frame, x in ((9, -1.0), (11, 1.0)):
        inst.location.x = x
        inst.keyframe_insert('location', frame=frame)
    _linear(inst)
    scene.frame_set(10)
    img = render('mb_instances')
    close([at(img, x, 0)[3] for x in (-0.8, -0.5, 0, 0.5, 0.8)], [0, 0.2, 0.4, 0.2, 0], 0.08)
    close([at(img, x, -0.7)[3] for x in (-0.4, 0, 0.4)], [0, 1, 0], 0.02)
    inst.moonray.motion_blur = False
    close(at(render('mb_instances_off'), 0.35, 0)[3], 0, 0.02)
    inst.moonray.motion_blur = True

    # A quarter turn about the empty, 0.6 away: from two samples, along the chord (through x = 0.42), not the arc.
    inst.animation_data_clear()
    inst.location.x, ob.location.x, still.hide_render = 0, 0.6, True
    for frame, angle in ((9, -math.pi / 2), (11, math.pi / 2)):
        inst.rotation_euler.z = angle
        inst.keyframe_insert('rotation_euler', frame=frame)
    _linear(inst)
    scene.frame_set(10)
    img = render('mb_instances_turn')
    near, far = (at(img, x, 0)[3] for x in (0.28, 0.6))
    assert min(near, far) > 0.15 and abs(near - far) < 0.1, (near, far)


@test
def motion_hair():
    """A thick hair along Y, its root on a tiny plane that a shape key moves."""
    scene, ob = _motion_scene()
    for v in ob.data.vertices:
        v.co *= 0.01
    ob.rotation_euler.x = -math.pi / 2
    ob.shape_key_add(name='Basis')
    key = ob.shape_key_add(name='Move')
    for d in key.data:
        d.co.x += 2
    key.slider_min = -1
    for frame, v in ((9, -0.5), (11, 0.5)):
        key.value = v
        key.keyframe_insert('value', frame=frame)
    _linear(ob.data.shape_keys)
    bpy.ops.object.particle_system_add()
    part = ob.particle_systems[0].settings
    part.type, part.count, part.hair_length, part.render_type = 'HAIR', 1, 0.8, 'PATH'
    part.radius_scale, part.root_radius, part.tip_radius, part.use_close_tip = 1, 0.4, 0.4, False
    scene.frame_set(10)
    img = render('mb_hair')
    print('MB hair profile', img[int(0.3 * SIZE), ::8, 3].round(2).tolist())
    close([at(img, x, 0.4)[3] for x in (-0.8, -0.5, 0, 0.5, 0.8)], [0, 0.2, 0.4, 0.2, 0], 0.08)


@test
def motion_camera():
    scene, ob = _motion_scene()
    cam = scene.camera
    for frame, x in ((9, -1.0), (11, 1.0)):
        cam.location.x = x
        cam.keyframe_insert('location', frame=frame)
    _linear(cam)
    scene.frame_set(10)
    img = render('mb_camera')
    print('MB camera profile', img[SIZE // 2, ::8, 3].round(2).tolist())
    close([at(img, x, 0)[3] for x in (-0.8, -0.5, 0, 0.5, 0.8)], [0, 0.2, 0.4, 0.2, 0], 0.08)


@test
def light_filters():
    reset()
    plane(4, (0, 0, 0), diffuse())
    lamp = bpy.data.objects.new('Spot', bpy.data.lights.new('Spot', 'SPOT'))
    lamp.data.energy, lamp.data.spot_size, lamp.location = 500, 1.2, (0, 0, 4)
    lamp.data.spot_blend = 0
    bpy.context.scene.collection.objects.link(lamp)
    base = render('filter_none')
    lit = at(base, 0.4, 0.4)[0]
    assert lit > 0.05
    filters = lamp.data.moonray.filters

    f = filters.add()
    f.type, f.intensity = 'INTENSITY', 0.5
    close(at(render('filter_intensity'), 0.4, 0.4)[0] / lit, 0.5, 0.05)

    f.type, f.use_far, f.far_start, f.far_end = 'DECAY', True, 1, 3
    close(at(render('filter_decay'), 0.4, 0.4)[0], 0)

    f.type, f.near_start, f.far_end, f.color, f.color_far = 'COLOR_RAMP', 1, 3, (1, 0, 0), (0, 1, 0)
    c = at(render('filter_ramp'), 0.4, 0.4)
    assert c[0] < 0.02 * lit and c[1] > 0.5 * lit, c

    empty = bpy.data.objects.new('Box', None)
    empty.location = 0.5, 0, 0
    bpy.context.scene.collection.objects.link(empty)
    f.type, f.target, f.color, f.width, f.height, f.depth = 'BLOCKER', empty, (0, 0, 0), 0.8, 4, 4
    img = render('filter_blocker')
    assert at(img, 0.5, 0)[0] < 0.05 * lit and at(img, -0.5, 0)[0] > 0.8 * lit, \
        f'blocker: left {at(img, -0.5, 0)[0]}, right {at(img, 0.5, 0)[0]}, lit {lit}'

    image = bpy.data.images.new('Gobo', 64, 64, float_buffer=True)
    px = np.ones((64, 64, 4), np.float32)
    px[:, 32:, :3] = 0  # right half black
    image.pixels.foreach_set(px.ravel())
    f.type, f.target, f.image = 'GOBO', None, image
    img = render('filter_gobo')
    assert at(img, 0.5, 0)[0] < 0.1 * lit and at(img, -0.5, 0)[0] > 0.8 * lit, \
        f'gobo: left {at(img, -0.5, 0)[0]}, right {at(img, 0.5, 0)[0]}, lit {lit}'

    f.type, f.width, f.height, f.color = 'BARN_DOOR', 0.2, 0.2, (1, 1, 1)
    img = render('filter_barn')
    assert at(img, 0, 0)[0] > 0.8 * lit and at(img, 0.8, 0)[0] < 0.1 * lit, 'barn doors have no effect'


@test
def denoising():
    scene = reset()
    plane(4, (0, 0, 0), diffuse())
    bpy.ops.object.light_add(type='AREA', location=(1, 0, 1))
    bpy.context.object.data.size = 2
    bpy.context.object.visible_camera = False
    scene.moonray.pixel_samples = 1
    noise = lambda img: np.abs(np.diff(img[..., 0], axis=0)).mean()
    noisy = render('noisy')
    for denoiser in ('oidn', 'optix'):
        scene.moonray.denoise, scene.moonray.denoiser = True, denoiser
        img = render(f'denoised_{denoiser}')
        print(f'noise {noise(noisy):.5f} -> {denoiser} {noise(img):.5f}')
        assert noise(img) < 0.5 * noise(noisy), denoiser
        close(img[..., 0].mean() / noisy[..., 0].mean(), 1, 0.1)
        close(img[..., 3], noisy[..., 3], 1e-4)


@test
def deep_and_rdla():
    scene = reset()
    plane(1, (0, 0, 0), material('E', color=(0.2, 0.4, 0.8, 1)))
    scene.camera.data.type = 'PERSP'  # deep Z starts at the clip plane for orthographic cameras
    s = scene.moonray
    deep, rdla = out_dir / 'deep_0001.exr', out_dir / 'scene_0001.rdla'
    for p in (deep, rdla):
        p.unlink(missing_ok=True)
    s.use_deep, s.deep_path, s.use_rdla, s.rdla_path = True, str(out_dir / 'deep_####.exr'), True, \
        str(out_dir / 'scene_####.rdla')
    render('deep_flat')
    assert rdla.exists() and 'RdlMeshGeometry' in rdla.read_text(), 'no RDLA'
    assert deep.exists(), 'no deep file'
    buf = oiio.ImageInput.open(str(deep))
    assert buf.spec().deep, 'not a deep file'
    data = buf.read_native_deep_image()
    names = buf.spec().channelnames
    pixel = SIZE // 2 * SIZE + SIZE // 2
    assert data.samples(pixel) > 0 and data.samples(0) == 0, 'wrong samples'
    values = {n: data.deep_value(pixel, i, 0) for i, n in enumerate(names)}
    print('deep', values)
    close(abs(values['Z']), 10, 0.05)


@test
def material_override():
    reset()
    plane(1, (0, 0, 0), material('E', color=(1, 0, 0, 1)))
    bpy.context.view_layer.material_override = material('Clay', color=(0, 0.5, 0, 1))
    close(at(render('override'), 0, 0)[:3], [0, 0.5, 0])


@test
def baking():
    scene = reset()
    ob = plane(1, (3, 2, 1), None)  # out of the camera's view
    ob.rotation_euler = 0.5, 0.3, 0
    for v in ob.data.uv_layers[0].uv:
        v.vector = 0.1 + 0.8 * v.vector.x, 0.1 + 0.8 * v.vector.y
    m = material('Bake', 'ShaderNodeUVMap', uv_map='UVMap')
    ob.data.materials.append(m)
    image = bpy.data.images.new('Baked', 48, 32, float_buffer=True)
    node = m.node_tree.nodes.new('ShaderNodeTexImage')
    node.image = image
    m.node_tree.nodes.active = node
    scene.moonray.bake_margin = 2
    for kind in ('COMBINED', 'EMIT'):
        scene.moonray.bake_type = kind
        assert bpy.ops.moonray.bake() == {'FINISHED'}
        px = np.array(image.pixels[:]).reshape(32, 48, 4)
        for y, x in ((8, 12), (24, 12), (16, 36)):
            close(px[y, x, :2], [(x + 0.5) / 48, (y + 0.5) / 32], 0.03)
        assert px[0, 0, 0] == 0, 'filled beyond the margin'
    scene.moonray.bake_type = 'NORMAL'
    bpy.ops.moonray.bake()
    n = np.array(image.pixels[:]).reshape(32, 48, 4)[16, 24, :3] * 2 - 1
    bpy.context.view_layer.update()
    close(n, ob.matrix_world.to_3x3().col[2][:], 0.03)
    assert scene.render.resolution_x == SIZE, 'settings not restored'


@test
def curves():
    reset()
    data = bpy.data.hair_curves.new('C')
    data.add_curves([2, 2])
    for i, (x, y) in enumerate(((-0.5, -0.8), (-0.5, 0.8), (0.5, -0.8), (0.5, 0.8))):
        data.points[i].position = x, y, 0
        data.points[i].radius = 0.15
    a = data.attributes.new('tint', 'FLOAT_COLOR', 'CURVE')
    a.data[0].color, a.data[1].color = (1, 0, 0, 1), (0, 0, 1, 1)
    ob = bpy.data.objects.new('C', data)
    data.materials.append(material('T', 'ShaderNodeAttribute', attribute_name='tint', output='Color'))
    bpy.context.scene.collection.objects.link(ob)
    for shape in ('0', '1'):
        ob.moonray.curve_shape = shape
        img = render(f'curves_{shape}')
        close(at(img, -0.5, 0)[:3], [1, 0, 0])
        close(at(img, 0.5, 0)[:3], [0, 0, 1])


@test
def instances():
    """A collection instance gets its source's visibility and attributes."""
    scene = reset()
    c = bpy.data.collections.new('Src')
    ob = plane(0.6, (0, 0, 0), material('I', 'ShaderNodeObjectInfo', output='Color'))
    ob.color = 0.3, 0.7, 0.1, 1
    scene.collection.objects.unlink(ob)
    c.objects.link(ob)
    for x in (-0.5, 0.5):
        inst = bpy.data.objects.new('Inst', None)
        inst.instance_type, inst.instance_collection, inst.location = 'COLLECTION', c, (x, 0, 0)
        scene.collection.objects.link(inst)
    img = render('instances')
    for x in (-0.5, 0.5):
        close(at(img, x, 0)[:3], [0.3, 0.7, 0.1])

    # ... and an instanced light its source's filters.
    scene = reset()
    plane(1, (0, 0, 0), diffuse())
    lamp, c = sun(), bpy.data.collections.new('Lamps')
    scene.collection.objects.unlink(lamp)
    c.objects.link(lamp)
    inst = bpy.data.objects.new('Inst', None)
    inst.instance_type, inst.instance_collection = 'COLLECTION', c
    scene.collection.objects.link(inst)
    lit = at(render('instanced_light'), 0, 0)[0]
    f = lamp.data.moonray.filters.add()
    f.type, f.intensity = 'INTENSITY', 0.5
    assert lit > 0.1
    close(at(render('instanced_light_filtered'), 0, 0)[0] / lit, 0.5, 0.05)


@test
def lightgroup_per_light():
    reset()
    sun()
    assert bpy.ops.moonray.lightgroup_per_light() == {'FINISHED'}
    assert [g.name for g in bpy.context.view_layer.lightgroups] == ['Sun']
    for preset in moonray_hydra.panels.AOV_PRESETS:
        bpy.ops.moonray.aov_preset(preset=preset)
    plane(1, (0, 0, 0), diffuse())
    render('presets')


chosen = [t for t in TESTS if not only or t.__name__ in only]
passed = 0
for t in chosen:
    try:
        t()
        passed += 1
        print(f'PASS {t.__name__}')
    except Exception as e:
        print(f'FAIL {t.__name__}: {e!r}')
        if not isinstance(e, AssertionError):
            traceback.print_exc()
print(f"{'MOONRAY_TEST_OK' if passed == len(chosen) else 'MOONRAY_TEST_FAILED'} {passed}/{len(chosen)}")
if passed != len(chosen):
    sys.exit(1)
