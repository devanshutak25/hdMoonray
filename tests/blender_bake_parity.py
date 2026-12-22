# Bakes every type with MoonRay (bake.py) and with Cycles and compares the images texel by texel.
#   blender.exe -b --factory-startup --python tests\blender_bake_parity.py -- <addon_parent> <out_dir> [case...]
import math
import sys
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
import harness  # noqa: E402

out_dir, *only = harness.start_in_dir()
scene, failures = bpy.context.scene, []
SIZE = 64
TYPES = ('AO', 'NORMAL_TANGENT', 'NORMAL', 'POSITION', 'DIFFUSE_COLOR', 'EMIT')
# Mean and 98th percentile of the absolute difference allowed (normals are baked as n / 2 + 1 / 2; AO is noisy).
LIMITS = {'AO': (0.02, 0.08), 'NORMAL_TANGENT': (0.006, 0.03), 'NORMAL': (0.006, 0.03), 'POSITION': (0.01, 0.05),
          'DIFFUSE_COLOR': (0.01, 0.04), 'EMIT': (0.01, 0.04)}


def reset():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    global scene
    scene = bpy.context.scene
    cam = bpy.data.objects.new('Cam', bpy.data.cameras.new('Cam'))
    cam.location, cam.rotation_euler = (3, -4, 2), (1.1, 0.4, 0.7)
    scene.collection.objects.link(cam)
    scene.camera = cam
    scene.world = bpy.data.worlds.new('World')
    s = scene.moonray
    s.pixel_samples, s.bake_margin, s.bake_ao_distance = 8, 0, 1.0
    s.denoise = False
    scene.cycles.samples, scene.cycles.use_denoising = 128, False
    scene.render.bake.margin = 0


def image(name, size=SIZE, value=None):
    img = bpy.data.images.new(name, size, size, float_buffer=True, is_data=True)
    if value is not None:
        rgba = np.ones((size, size, 4), np.float32)
        rgba[..., :3] = value
        img.pixels.foreach_set(rgba.ravel())
        img.update()
    return img


def material(name, size=SIZE):
    """A material with the image to bake to, a colour that follows the UVs and some emission."""
    mat = bpy.data.materials.new(name)
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    bsdf = next((n for n in nodes if n.type == 'BSDF_PRINCIPLED'), None)
    if bsdf is None:
        bsdf, out = nodes.new('ShaderNodeBsdfPrincipled'), nodes.new('ShaderNodeOutputMaterial')
        links.new(bsdf.outputs[0], out.inputs['Surface'])
    bsdf.name = 'bsdf'
    target = nodes.new('ShaderNodeTexImage')
    target.name, target.image = 'target', image(name, size)
    nodes.active = target
    uv = nodes.new('ShaderNodeTexCoord')
    links.new(uv.outputs['UV'], bsdf.inputs['Base Color'])
    links.new(uv.outputs['UV'], bsdf.inputs['Emission Color'])
    bsdf.inputs['Emission Strength'].default_value = 0.7
    return mat


def terrain(n=8, mats=1, height=0.25):
    """A bumpy grid that fills the image, with a post that shades it."""
    x, y = np.meshgrid(np.linspace(-1, 1, n + 1), np.linspace(-1, 1, n + 1))
    z = height * np.sin(2.5 * x) * np.cos(2 * y + 0.5)
    me = bpy.data.meshes.new('Terrain')
    at = lambda i, j: j * (n + 1) + i
    faces = [(at(i, j), at(i + 1, j), at(i + 1, j + 1), at(i, j + 1)) for j in range(n) for i in range(n)]
    me.from_pydata(np.stack([x, y, z], -1).reshape(-1, 3).tolist(), [], faces)
    add_uvs(me)
    me.shade_smooth()
    ob = bpy.data.objects.new('Terrain', me)
    scene.collection.objects.link(ob)
    for i in range(mats):
        me.materials.append(material(f'Mat{i}'))
    bpy.context.view_layer.update()
    bpy.ops.mesh.primitive_cube_add(size=0.3, location=(0.3, 0.2, 0.55))
    bpy.context.object.data.materials.append(bpy.data.materials.new('Post'))
    post = bpy.context.object
    post.parent = ob
    activate(ob)
    return ob


def add_uvs(me, uv=lambda x, y: (x / 2 + 0.5, y / 2 + 0.5)):
    layer = me.uv_layers.active or me.uv_layers.new()
    for loop in me.loops:
        layer.uv[loop.index].vector = uv(*me.vertices[loop.vertex_index].co[:2])


def activate(ob):
    for o in bpy.context.selected_objects:
        o.select_set(False)
    ob.select_set(True)
    bpy.context.view_layer.objects.active = ob


def targets(ob):
    out = []
    for slot in ob.material_slots:
        img = slot.material.node_tree.nodes.active.image
        if img not in out:
            out.append(img)
    return out


def read(img):
    px = np.empty(len(img.pixels), np.float32)
    img.pixels.foreach_get(px)
    return px.reshape(img.size[1], img.size[0], 4)[..., :3].copy()


def bake_moonray(ob, kind):
    scene.render.engine = 'HYDRA_MOONRAY'
    scene.moonray.bake_type = kind
    clear(ob)
    assert bpy.ops.moonray.bake() == {'FINISHED'}
    return [read(i) for i in targets(ob)]


def clear(ob):
    for i in targets(ob):
        i.pixels.foreach_set(np.full(len(i.pixels), -9.0, np.float32))


def bake_cycles(ob, kind):
    """The same from Cycles; -9 where it writes nothing."""
    scene.render.engine = 'CYCLES'
    b = scene.render.bake
    b.use_clear, b.margin, b.use_selected_to_active = False, 0, False
    clear(ob)
    scene.cycles.samples = 1 if kind == 'POSITION' else 128  # it multiplies positions by the samples
    if kind == 'AO':
        if scene.world is not None:
            scene.world.light_settings.distance = scene.moonray.bake_ao_distance
        bpy.ops.object.bake(type='AO')
    elif kind == 'DIFFUSE_COLOR':
        bpy.ops.object.bake(type='DIFFUSE', pass_filter={'COLOR'})
    elif kind == 'NORMAL_TANGENT':
        bpy.ops.object.bake(type='NORMAL', normal_space='TANGENT')
    elif kind == 'NORMAL':
        bpy.ops.object.bake(type='NORMAL', normal_space='OBJECT')
    else:
        bpy.ops.object.bake(type=kind)
    out = [read(i) for i in targets(ob)]
    if kind == 'NORMAL':  # Cycles has no world space, and its object space goes through the matrix like a vector
        for px in out:
            hit = px[..., 0] > -8
            n = (px[hit] * 2 - 1) @ np.array(ob.matrix_world.to_3x3()).T
            px[hit] = n / np.linalg.norm(n, axis=-1, keepdims=True) / 2 + 0.5
    return out


def save(name, px):
    import OpenImageIO as oiio
    oiio.ImageBuf(np.ascontiguousarray(px[::-1])).write(str(out_dir / f'{name}.exr'))


def inner(mask):
    """Without the texels next to an uncovered one or at the image's border, where MoonRay's rays can miss the mesh (the
    margin fills them)."""
    m = np.pad(mask, 1)
    return mask & m[:-2, 1:-1] & m[2:, 1:-1] & m[1:-1, :-2] & m[1:-1, 2:]


def check(case, ob, types=TYPES, tolerance=1.0):
    for kind in types:
        ours, theirs = bake_moonray(ob, kind), bake_cycles(ob, kind)
        for i, (a, b) in enumerate(zip(ours, theirs)):
            name = f'{case}_{kind}' + (f'_{i}' if len(ours) > 1 else '')
            save(name + '_moonray', a)
            save(name + '_cycles', b)
            m = inner(b[..., 0] > -8)
            if not m.any():  # an image whose slot has no faces
                assert (b[..., 0] == -9).all() and (a[..., 0] == -9).all(), f'{name}: touched'
                continue
            d = abs(a - b).max(axis=-1)[m]
            mean, high = d.mean(), np.percentile(d, 98)
            ok = mean < LIMITS[kind][0] * tolerance and high < LIMITS[kind][1] * tolerance and np.isfinite(d).all()
            text = (f'{name}: mean {mean:.4f}, 98% {high:.4f}, max {d.max():.3f}, means {a[m].mean(0).round(3)} '
                    f'{b[m].mean(0).round(3)}, texels {m.sum()}')
            print('ok  ' if ok else 'DIFF', text, flush=True)
            if not ok:
                failures.append(text)


CASES = {}


def case(fn):
    CASES[fn.__name__] = fn
    return fn


@case
def rotated():
    ob = terrain()
    ob.location, ob.rotation_euler = (0.5, -0.2, 0.3), (0.3, 0.5, 1.0)
    check('rotated', ob)


@case
def uneven():
    ob = terrain()
    ob.rotation_euler, ob.scale = (0.3, 0.5, 1.0), (1.5, 0.6, 1.2)
    check('uneven', ob)


@case
def negative():
    ob = terrain()
    ob.rotation_euler, ob.scale = (0.3, 0.5, 1.0), (-1.2, 0.8, 1.0)
    check('negative', ob)


def normal_map(ob, px):
    for slot in ob.material_slots:
        nodes, links = slot.material.node_tree.nodes, slot.material.node_tree.links
        tex, nm = nodes.new('ShaderNodeTexImage'), nodes.new('ShaderNodeNormalMap')
        tex.image, tex.interpolation = image('nmap', px.shape[0], px), 'Linear'
        links.new(tex.outputs['Color'], nm.inputs['Color'])
        links.new(nm.outputs['Normal'], nodes['bsdf'].inputs['Normal'])


def waves(size=SIZE):
    y, x = (np.mgrid[:size, :size] + 0.5) / size
    n = np.stack([0.5 * np.sin(12 * x + 3 * y), 0.4 * np.cos(9 * y - 5 * x), np.ones_like(x)], -1)
    return n / np.linalg.norm(n, axis=-1, keepdims=True) / 2 + 0.5


@case
def normalmap():
    ob = terrain()
    ob.rotation_euler = (0.3, 0.5, 1.0)
    normal_map(ob, waves())
    check('normalmap', ob, ('NORMAL_TANGENT', 'NORMAL'))
    # Cycles counts what a normal map turns below the surface as open sky, MoonRay as occluded.
    check('normalmap', ob, ('AO',), tolerance=2)


@case
def mirrored():
    ob = terrain()
    ob.rotation_euler = (0.3, 0.5, 1.0)
    add_uvs(ob.data, lambda x, y: (0.5 - x / 2, y / 2 + 0.5))  # U runs the other way
    normal_map(ob, waves())
    check('mirrored', ob, ('NORMAL_TANGENT', 'NORMAL'), tolerance=1.5)


@case
def bump():
    ob = terrain()
    # Along U and Y (object space): both ways to vary over the pixels. Not a noise: the engines' differ.
    nodes, links = ob.active_material.node_tree.nodes, ob.active_material.node_tree.links
    node, coord, split = (nodes.new(t) for t in ('ShaderNodeBump', 'ShaderNodeTexCoord', 'ShaderNodeSeparateXYZ'))
    waves = [nodes.new('ShaderNodeMath') for _ in range(3)]
    links.new(coord.outputs['Object'], split.inputs[0])
    uv = nodes.new('ShaderNodeSeparateXYZ')
    links.new(coord.outputs['UV'], uv.inputs[0])
    for wave, source in zip(waves, (uv.outputs['X'], split.outputs['Y'])):
        wave.operation = 'SINE'
        scale = nodes.new('ShaderNodeMath')
        scale.operation, scale.inputs[1].default_value = 'MULTIPLY', 9
        links.new(source, scale.inputs[0])
        links.new(scale.outputs[0], wave.inputs[0])
        links.new(wave.outputs[0], waves[2].inputs[waves.index(wave)])
    node.inputs['Distance'].default_value, node.inputs['Strength'].default_value = 0.06, 0.8
    links.new(waves[2].outputs[0], node.inputs['Height'])
    links.new(node.outputs['Normal'], nodes['bsdf'].inputs['Normal'])
    ob.rotation_euler = (0.3, 0.5, 1.0)
    check('bump', ob, ('NORMAL_TANGENT', 'NORMAL'))


@case
def ngons():
    """N-gons in two of three slots, two images of different sizes; the third slot has no faces."""
    ob = terrain(mats=3)
    me = ob.data
    ob.material_slots[1].material.node_tree.nodes['target'].image = image('Second', 48)
    import bmesh
    bm = bmesh.new()
    bm.from_mesh(me)
    for i, f in enumerate(bm.faces):
        f.material_index = 1 if f.calc_center_median().x > 0 else 0
    bmesh.ops.dissolve_faces(bm, faces=[f for f in bm.faces if f.calc_center_median().x > 0.5
                                        and abs(f.calc_center_median().y) < 0.5])
    bm.to_mesh(me)
    bm.free()
    assert max(p.loop_total for p in me.polygons) > 4
    check('ngons', ob)


@case
def modifier():
    ob = terrain(4, height=0.5)
    mod = ob.modifiers.new('Subdivision', 'SUBSURF')
    mod.levels, mod.render_levels = 0, 3
    check('modifier', ob, ('AO', 'NORMAL_TANGENT', 'NORMAL', 'POSITION'))


@case
def ao():
    ob = terrain()
    for distance in (0.2, 20.0):
        scene.moonray.bake_ao_distance = distance
        check(f'ao_{distance:g}', ob, ('AO',))
    scene.moonray.bake_ao_distance = 1.0
    world = scene.world
    scene.world = None
    check('ao_noworld', ob, ('AO',))
    assert scene.world is None
    scene.world = world
    scene.moonray.bake_ao_distance = 0  # unlimited (Cycles: white)
    far, = bake_moonray(ob, 'AO')
    scene.moonray.bake_ao_distance = 1.0
    assert abs(far - 1).max() > 0.1
    plain = {kind: bake_moonray(ob, kind)[0] for kind in TYPES}
    # none of these may light the AO
    for kind in ('POINT', 'SUN'):
        bpy.ops.object.light_add(type=kind, location=(0, 0, 3))
        bpy.context.object.data.energy = 500 if kind == 'POINT' else 5
    bpy.ops.mesh.primitive_plane_add(size=1, location=(0, 0, 2))
    glow = material('Glow')
    glow.node_tree.nodes['bsdf'].inputs['Emission Strength'].default_value = 20
    bpy.context.object.data.materials.append(glow)
    nodes, links = world.node_tree.nodes, world.node_tree.links
    volume = nodes.new('ShaderNodeVolumeScatter')
    links.new(volume.outputs[0], next(n for n in nodes if n.type == 'OUTPUT_WORLD').inputs['Volume'])
    activate(ob)
    for kind, wanted in plain.items():
        d = abs(bake_moonray(ob, kind)[0] - wanted).max(axis=-1)
        if d.mean() > LIMITS[kind][0] or np.percentile(d, 98) > LIMITS[kind][1]:
            failures.append(f'lights and fog change {kind}: mean {d.mean():.4f}, 98% {np.percentile(d, 98):.4f}')


@case
def far():
    """Far from the camera and the world's centre."""
    ob = terrain()
    ob.location, ob.rotation_euler = (300, 100, 0), (0, 0, 1.0)
    check('far', ob, ('NORMAL', 'POSITION'))


def state():
    r, layer = scene.render, bpy.context.view_layer
    of = lambda block: {p.identifier: repr(getattr(block, p.identifier)) for p in block.bl_rna.properties
                        if p.type in ('BOOLEAN', 'INT', 'FLOAT', 'ENUM', 'STRING')}
    return [of(r), of(r.image_settings), of(layer), of(scene.moonray), len(layer.moonray_aovs), scene.world,
            list(bpy.data.worlds), list(bpy.data.objects), list(bpy.data.meshes)]


@case
def restored():
    """Everything is as it was after a bake, a failed one and a cancelled one."""
    from moonray_hydra import bake
    ob, r = terrain(), scene.render
    r.engine = 'HYDRA_MOONRAY'
    r.image_settings.file_format, r.image_settings.color_depth = 'PNG', '16'
    r.resolution_x, r.resolution_y, r.resolution_percentage, r.use_border, r.filepath = 321, 123, 50, True, '//x'
    bpy.context.view_layer.moonray_aovs.add().name = 'Mine'
    world, before, read_pass = scene.world, state(), bake._read_pass

    def broken(path, *args):
        Path(path).unlink()  # as a cancelled render leaves it
        return read_pass(path, *args)

    for name, fn in (('bake', read_pass), ('cancelled bake', broken)):
        for kind in ('AO', 'NORMAL_TANGENT', 'POSITION', 'COMBINED'):
            for w in (world, None):
                scene.world, scene.moonray.bake_type = w, kind
                before = state()
                bake._read_pass = fn
                try:
                    result = bpy.ops.moonray.bake()
                    assert result == {'FINISHED'} and fn is read_pass, result
                except RuntimeError as e:  # an operator's error report
                    assert fn is broken and 'cancelled' in str(e), e
                finally:
                    bake._read_pass = read_pass
                assert not bake.active()
                for a, b in zip(before, state()):
                    assert a == b, (name, kind, [k for k in a if a[k] != b[k]] if isinstance(a, dict) else (a, b))
    ob.active_material.node_tree.nodes.active = ob.active_material.node_tree.nodes['bsdf']
    try:
        bpy.ops.moonray.bake()
        failures.append('baked without an image')
    except RuntimeError as e:
        assert 'Image Texture' in str(e), e
    print('ok   restored')


@case
def roundtrip():
    """A tangent bake used as the normal map of the same mesh gives the same normals."""
    ob = terrain()
    ob.rotation_euler = (0.3, 0.5, 1.0)  # not an uneven scale: MoonRay's tangent frame is in world space
    normal_map(ob, waves())
    wanted, = bake_moonray(ob, 'NORMAL')
    tangent, = bake_moonray(ob, 'NORMAL_TANGENT')
    node = next(n for n in ob.active_material.node_tree.nodes if n.type == 'NORMAL_MAP')
    node.inputs['Color'].links[0].from_node.image = image('baked', SIZE, tangent)
    again, = bake_moonray(ob, 'NORMAL')
    d = abs(again - wanted).max(axis=-1)[2:-2, 2:-2]
    print(f'roundtrip: mean {d.mean():.4f}, 98% {np.percentile(d, 98):.4f}')
    if d.mean() > 0.006:
        failures.append(f'roundtrip: {d.mean():.4f}')


for name, fn in CASES.items():
    if not only or name in only:
        reset()
        fn()
harness.finish(failures)
