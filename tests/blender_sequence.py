# What one render leaves behind for the next in the same process: a random walk through features (seeded), each step
# rendered twice, in one Blender in order and in another in reverse. A step whose two images differ, or that crashes,
# got something from the steps before it. Without a seed also the steps that once failed (KNOWN):
#   blender.exe -b --factory-startup --python tests\blender_sequence.py -- <addon_parent> <out_dir> [seed steps]
# and, to look into a failure, the fewest of the steps before one that break it, and rendering only some steps:
#   ... -- <addon_parent> <out_dir> shrink <step>
#   ... -- <addon_parent> <out_dir> play <name> <step>...
# Writes <out_dir>/steps.json and <out_dir>/<order>/<step>.exr.
import ctypes
import json
import math
import random
import re
import subprocess
import sys
import time
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
import harness  # noqa: E402

out_dir, *extra = harness.start_in_dir()

# --- the scene: everything a feature may show, once -----------------------------------------------------------
scene = bpy.context.scene
r, s, layer = scene.render, scene.moonray, scene.view_layers[0]
for ob in list(scene.objects):
    bpy.data.objects.remove(ob)
r.engine = 'HYDRA_MOONRAY'
r.image_settings.media_type, r.image_settings.color_depth = 'MULTI_LAYER_IMAGE', '32'
r.motion_blur_shutter = 1.0
s.denoise = False
s.checkpoint_path = str(out_dir / '_checkpoints/####.exr')
context = bpy.context


def material(name, shader=None, output='Surface', **inputs):
    m = bpy.data.materials.new(name)
    nodes = m.node_tree.nodes
    node = nodes['Principled BSDF']
    if shader:
        node = nodes.new(shader)
        out = next(n for n in nodes if n.bl_idname == 'ShaderNodeOutputMaterial')
        for link in list(m.node_tree.links):
            m.node_tree.links.remove(link)
        m.node_tree.links.new(node.outputs[0], out.inputs[output])
    for k, v in inputs.items():
        node.inputs[k.replace('_', ' ')].default_value = v
    return m


def new(name, data, *location, mat=None, **attributes):
    ob = bpy.data.objects.new(name, data)
    ob.location = location or (0, 0, 0)
    if mat:
        data.materials.append(mat)
    for k, v in attributes.items():
        setattr(ob, k, v)
    scene.collection.objects.link(ob)
    return ob


def mesh(op, **kw):
    op(**kw)
    data = context.object.data
    bpy.data.objects.remove(context.object)
    return data


def textured(name, texture, socket='Base Color'):
    m = material(name)
    nodes, links = m.node_tree.nodes, m.node_tree.links
    links.new(nodes.new(texture).outputs[0], nodes['Principled BSDF'].inputs[socket])
    return m


ops = bpy.ops.mesh
floor = new('Floor', mesh(ops.primitive_plane_add, size=30), mat=material('Grey', Base_Color=(0.5, 0.5, 0.5, 1)))
position = textured('Position', 'ShaderNodeTexGradient')  # in the world, so that it depends on render space
position.node_tree.links.new(position.node_tree.nodes.new('ShaderNodeNewGeometry').outputs['Position'],
                             position.node_tree.nodes['Gradient Texture'].inputs['Vector'])
materials = {'plain': material('Red', Base_Color=(0.8, 0.1, 0.1, 1)), 'noise': textured('Noise', 'ShaderNodeTexNoise'),
             'glass': material('Glass', 'ShaderNodeBsdfGlass', IOR=1.4),
             'cutout': material('Cutout', Base_Color=(0.1, 0.7, 0.2, 1), Alpha=0.4),
             'subsurface': material('Skin', Base_Color=(0.9, 0.5, 0.4, 1), Subsurface_Weight=1.0),
             'glow': material('Glow', Emission_Color=(1, 0.5, 0.1, 1), Emission_Strength=3.0), 'position': position}
body = new('Body', mesh(ops.primitive_uv_sphere_add, segments=16, ring_count=8), -0.9, 0, 1, mat=materials['plain'])
box = new('Box', mesh(ops.primitive_cube_add, size=1.2), 1.3, 0.3, 0.6,
          mat=material('Blue', Base_Color=(0.1, 0.2, 0.8, 1)))
shapes = {'cube': box.data, 'cone': mesh(ops.primitive_cone_add, radius1=0.8, depth=1.4),
          'two': mesh(ops.primitive_torus_add, major_radius=0.6, minor_radius=0.25, major_segments=12, minor_segments=6)}
for data in (shapes['cone'], shapes['two']):
    data.materials.append(box.data.materials[0])
shapes['two'].materials.append(materials['plain'])
for p in shapes['two'].polygons:
    p.material_index = p.index % 2

smoke = new('Smoke', mesh(ops.primitive_cube_add, size=1.6), 0, -1.5, 1,
            mat=material('Smoke', 'ShaderNodeVolumePrincipled', 'Volume', Density=0.8))
water = new('Water', mesh(ops.primitive_cube_add, size=26),
            mat=material('Water', 'ShaderNodeBsdfGlass', IOR=1.3))
tile = new('Tile', mesh(ops.primitive_ico_sphere_add, radius=0.2, subdivisions=1), mat=material('Tile'))
tiles = bpy.data.collections.new('Tiles')
scene.collection.objects.unlink(tile)
tiles.objects.link(tile)
rows = [new(f'Row{i}', None, 0.6 * i - 1.2, -2, 0.3, instance_type='COLLECTION', instance_collection=tiles)
        for i in range(5)]
strands = bpy.data.hair_curves.new('Strands')
strands.add_curves([4] * 60)
for i, curve in enumerate(strands.curves):
    for j, point in enumerate(curve.points):
        point.position, point.radius = (0.05 * i - 1.5, 0.1 * j, 0.3 * j), 0.02
fur = new('Fur', strands, 0, -1, 0, mat=material('Fur', 'ShaderNodeBsdfHairPrincipled'))

pivot = new('Pivot', None)
still = {ob.name: ob.location.copy() for ob in (body, box)}
camera = new('Camera', bpy.data.cameras.new('Camera'), 0, -9, 3.5, rotation_euler=(math.radians(74), 0, 0))
scene.camera, cam = camera, camera.data
cam.dof.focus_distance = 5.0
for f in (9, 11):  # rendered at frame 10
    pivot.location.x = 0.5 * (f - 10)
    pivot.rotation_euler.z = 0.6 * (f - 10)
    for path in ('location', 'rotation_euler'):
        pivot.keyframe_insert(path, frame=f)
key = body.shape_key_add(name='Basis'), body.shape_key_add(name='Tall')
for p in key[1].points:
    p.co.z *= 1.6
for f in (9, 11):
    key[1].value = (f - 9) / 2
    key[1].keyframe_insert('value', frame=f)
scene.frame_set(10)
regions = bpy.data.collections.new('Regions')
regions.objects.link(new('Region', None, -1, 0, 1, empty_display_size=1.0))
shapes['cube'].attributes.new('velocity', 'FLOAT_VECTOR', 'POINT').data.foreach_set('vector', (24.0, 0, 0) * 8)


def light(name, kind, location, energy, **attributes):
    data = bpy.data.lights.new(name, kind)
    data.energy = energy
    for k, v in attributes.items():
        setattr(data, k, v)
    ob = new(name, data, *location)
    ob.rotation_euler = (-ob.location).to_track_quat('-Z', 'Y').to_euler()
    return ob


lamps = [light('Sun', 'SUN', (3, -3, 5), 2), light('Point', 'POINT', (3, -2, 3), 200, shadow_soft_size=0.3),
         light('Area', 'AREA', (-3, -2, 4), 200, size=1.5, color=(0.4, 0.6, 1)),
         light('Spot', 'SPOT', (0, -4, 5), 400, spot_size=0.8, shadow_soft_size=0.1),
         light('Back', 'POINT', (0, 4, 3), 100, color=(1, 0.5, 0.3))]
portal = light('Portal', 'AREA', (0, 0, 6), 1, size=5)
portal.data.moonray.portal = True

y, x = np.mgrid[:32, :32]
half = bpy.data.images.new('Half', 32, 32, float_buffer=True, is_data=True)
half.pixels.foreach_set(np.repeat(np.where(x > y, 1.0, 0.1), 4).astype(np.float32))
half.update()


def world(name, texture=None, volume=None, strength=0.5, color=(0.3, 0.5, 0.9, 1), **attributes):
    w = bpy.data.worlds.new(name)
    nodes, links = w.node_tree.nodes, w.node_tree.links
    background = nodes['Background']
    background.inputs['Color'].default_value, background.inputs['Strength'].default_value = color, strength
    if texture:
        node = nodes.new(texture)
        for k, v in attributes.items():
            setattr(node, k, v)
        links.new(node.outputs[0], background.inputs['Color'])
    fog = nodes.new('ShaderNodeVolumePrincipled')
    fog.inputs['Density'].default_value = 0.05
    return w


worlds = {'none': None, 'blue': world('Blue'), 'black': world('Black', color=(0, 0, 0, 1)),
          'image': world('Image', 'ShaderNodeTexEnvironment', image=half, strength=1.0),
          'sky': world('Sky', 'ShaderNodeTexSky', strength=0.1),
          'gradient': world('Gradient', 'ShaderNodeTexGradient', strength=1.0)}


# --- features: each sets one thing, whatever was set before ---------------------------------------------------
FEATURES = {}  # name: (function that sets an option, options: the first is the neutral one)


def feature(*options):
    def add(f):
        FEATURES[f.__name__] = f, options
        return f
    return add


def show(ob, on):
    ob.hide_render = not on


@feature('vectorized', 'scalar', 'xpu', 'auto')
def mode(v): s.execution_mode = v


@feature([48, 48], [33, 57], [80, 40], [16, 16])
def size(v): r.resolution_x, r.resolution_y = v


@feature('uniform', 'adaptive')
def sampling(v): s.sampling_mode, s.min_adaptive_samples, s.max_adaptive_samples = v, 8, 36


@feature(4, 2, 6)
def samples(v): s.pixel_samples = v


@feature('blue', 'black', 'none', 'image', 'sky', 'gradient')
def background(v): scene.world = worlds[v]


@feature(False, True)
def fog(v):
    for w in filter(None, worlds.values()):
        links, nodes = w.node_tree.links, w.node_tree.nodes
        target = nodes['World Output'].inputs['Volume']
        if v and not target.is_linked:
            links.new(nodes['Principled Volume'].outputs[0], target)
        elif not v and target.is_linked:
            links.remove(target.links[0])


@feature(False, True)
def portals(v): show(portal, v)


@feature(False, True)
def volume(v): show(smoke, v)


@feature('off', 'object', 'points', 'curved', 'regions', 'velocity', 'camera')
def motion(v):
    r.use_motion_blur = v != 'off'
    body.parent = pivot if v in ('object', 'curved', 'regions') else None
    camera.parent = pivot if v == 'camera' else None
    key[1].mute = v != 'points'
    body.moonray.motion_path = 'CURVED' if v == 'curved' else 'LINEAR'
    body.moonray.blur_regions = regions if v == 'regions' else None
    box.moonray.velocity_blur = v == 'velocity'


@feature(0, 2, 5)
def instances(v):
    for i, row in enumerate(rows):
        show(row, i < v)


@feature(False, True)
def hair(v): show(fur, v)


@feature(['Area'], [], ['Point'], ['Sun', 'Spot'], ['Sun', 'Point', 'Area', 'Spot', 'Back'])
def lights(v):
    for ob in lamps:
        show(ob, ob.name in v)


@feature([], ['DECAY'], ['BARN_DOOR'], ['INTENSITY', 'COLOR_RAMP'], ['GOBO'])
def light_filters(v):
    for ob in lamps:
        ob.data.moonray.filters.clear()
        for kind in v:
            f = ob.data.moonray.filters.add()
            f.type, f.image, f.intensity, f.color_far = kind, half, 0.5, (1, 0.3, 0.1)
        ob.data.update_tag()


@feature([], ['ColorCorrect'], ['Convolution', 'Halftone'], ['Dof'])
def display_filters(v):
    layer.moonray_filters.clear()
    for cls in v:
        f = layer.moonray_filters.add()
        f.type, f.name = cls + 'DisplayFilter', cls


@feature([], ['z', 'normal'], ['diffuse_direct', 'diffuse_color', 'glossy_indirect'],
         ['position', 'emit', 'environment'])
def passes(v):
    for name in {n for _, options in (FEATURES['passes'],) for option in options for n in option}:
        setattr(layer, f'use_pass_{name}', name in v)


@feature(None, 'object', 'material', 'asset')
def cryptomatte(v):
    for kind in ('object', 'material', 'asset'):
        setattr(layer, f'use_pass_cryptomatte_{kind}', kind == v)


@feature([], ['NORMAL', 'COLOR'], ['POSITION', 'UV'])
def crypto_data(v): layer.moonray_crypto_data = set(v)


@feature('off', 'oidn', 'optix')
def denoise(v):
    s.denoise = v != 'off'
    s.denoiser = 'oidn' if v == 'off' else v


@feature('off', 'on', 'resume')
def checkpoint(v): s.use_checkpoint, s.use_resume = v != 'off', False


@feature(0, 1, 2)
def share(v): s.use_split, s.split_machine = v > 0, v or 1


@feature('off', 'whole', 'partly')
def medium(v):
    show(water, v != 'off')
    cam.moonray.medium, cam.moonray.medium_partly = water if v != 'off' else None, v == 'partly'


@feature('off', 'round', 'image')
def bokeh(v):
    cam.dof.use_dof, cam.dof.aperture_fstop = v != 'off', 0.05
    cam.moonray.bokeh_image = half if v == 'image' else None


@feature('CENTER', 'LEFT', 'RIGHT')
def eye(v): cam.moonray.stereo_eye = v


@feature('PERSP', 'ORTHO', 'EQUIRECTANGULAR', 'FISHEYE_EQUIDISTANT')
def lens(v):
    cam.type = v if v in ('PERSP', 'ORTHO') else 'PANO'
    cam.ortho_scale = 6
    if cam.type == 'PANO':
        cam.panorama_type = v


@feature(None, 'plain', 'glow')
def override(v): layer.material_override = materials[v] if v else None


@feature('plain', *(m for m in materials if m != 'plain'))
def body_material(v): body.data.materials[0] = materials[v]


@feature('cube', 'cone', 'two')
def shape(v): box.data = shapes[v]


@feature('NONE', 'CATMULL_CLARK', 'adaptive')
def subdivision(v):
    body.moonray.subdivision = 'CATMULL_CLARK' if v == 'adaptive' else v
    body.moonray.adaptive_error = 1.0 if v == 'adaptive' else 0.0


@feature(False, True)
def transparent(v): r.film_transparent = v


@feature(False, True)
def sample_map(v): cam.moonray.sample_map = half if v else None


@feature(True, False)
def persistent(v): r.use_persistent_data = v


@feature(None, 'bake', 'cancel', 'deep', 'preview')
def before(v): pass  # see play()


@feature(None, 'dSdx', 'N', 'Z')
def aov(v):
    layer.moonray_aovs.clear()
    if v:
        a = layer.moonray_aovs.add()
        a.name, a.kind, a.state_variable = 'State', 'state', v


@feature('front', 'side')
def view(v):
    camera.location, camera.rotation_euler = ((0, -9, 3.5), (math.radians(74), 0, 0)) if v == 'front' else (
        (5, -7, 4), (math.radians(70), 0, math.radians(35)))


# --- a step ---------------------------------------------------------------------------------------------------
NEUTRAL = {name: options[0] for name, (_, options) in FEATURES.items()}


def cancel_after(milliseconds):
    """Presses Ctrl+C on Blender, which stops the render. By calling its handler: a second signal would end Blender."""
    if not hasattr(cancel_after, 'handler'):
        crt = ctypes.CDLL('ucrtbase')
        crt.signal.restype, crt.signal.argtypes = ctypes.c_void_p, (ctypes.c_int, ctypes.c_void_p)
        cancel_after.handler = crt.signal(2, None)  # SIGINT
    timer = ctypes.c_void_p()  # not a Python thread: the render may hold Python's lock
    ctypes.windll.kernel32.CreateTimerQueueTimer(ctypes.byref(timer), None, ctypes.c_void_p(cancel_after.handler),
                                                 None, milliseconds, 0, 0)


def bake():
    for m in body.data.materials:
        node = m.node_tree.nodes.get('Target') or m.node_tree.nodes.new('ShaderNodeTexImage')
        node.name, node.image = 'Target', bake_image
        m.node_tree.nodes.active = node
    body.select_set(True)
    context.view_layer.objects.active = body
    bpy.ops.moonray.bake()


def preview(*args):
    """Renders a material preview, once, while the render that calls this is at work."""
    bpy.app.handlers.render_stats.remove(preview)
    materials['plain'].asset_generate_preview()


bake_image = bpy.data.images.new('Bake', 32, 32)


def play(folder, steps):
    folder.mkdir(parents=True, exist_ok=True)
    now = {}
    for i, step in steps:
        path = folder / f'{i}.exr'
        path.unlink(missing_ok=True)
        print(f'--- step {i}', flush=True)
        for name, value in {**NEUTRAL, **step}.items():
            if name not in now or now[name] != value:
                FEATURES[name][0](value)
                now[name] = value
        if step.get('before') == 'bake':
            bake()
        elif step.get('before') == 'cancel':
            s.sampling_mode, s.pixel_samples = 'uniform', 100  # minutes
            cancel_after(400)
            bpy.ops.render.render()
            s.sampling_mode, s.pixel_samples = now['sampling'], now['samples']
        elif step.get('before') == 'deep':
            s.use_deep, s.deep_path = True, str(folder / 'deep.exr')
            bpy.ops.render.render()
            s.use_deep = False
        elif step.get('before') == 'preview':
            bpy.app.handlers.render_stats.append(preview)
            bpy.ops.render.render()
        if now['checkpoint'] == 'resume':
            s.pixel_samples = 1
            bpy.ops.render.render()
            s.pixel_samples, s.use_resume = now['samples'], True
        start = time.time()
        harness.render(path)
        s.use_resume = False
        print(f'--- rendered {i} in {time.time() - start:.2f} s', flush=True)


# What once went wrong, mostly in the step after another one.
KNOWN = [{'mode': 'scalar'}, {}, {'size': [80, 40]}, {'transparent': True}, {'display_filters': ['Dof']},
         {'lens': 'FISHEYE_EQUIDISTANT'}, {'before': 'deep'}, {'before': 'bake'}, {'mode': 'xpu'}, {'shape': 'cone'},
         {'mode': 'xpu', 'shape': 'cone'}, {'aov': 'dSdx', 'persistent': False}, {'passes': ['z'], 'persistent': False},
         {'checkpoint': 'resume', 'sampling': 'adaptive'}, {'before': 'preview'}, {'before': 'cancel'},
         {'volume': True}, {'volume': True, 'override': 'plain'},
         {'medium': 'whole'}, {'lens': 'EQUIRECTANGULAR'}, {'mode': 'auto', 'override': 'plain'},
         {'shape': 'cone'}, {'motion': 'points', 'aov': 'N'}, {'view': 'side', 'passes': ['normal', 'position']},
         {'background': 'black'}, {'background': 'black', 'view': 'side'},
         {'background': 'black', 'view': 'side', 'lens': 'ORTHO'}, {'denoise': 'oidn'}, {'denoise': 'oidn', 'mode': 'xpu'}]


# --- sequences ------------------------------------------------------------------------------------------------
def walk(seed, count):
    """count steps: each changes a few features of the one before, and now and then goes back to neutral ones."""
    rng, step, steps = random.Random(seed), {}, []
    for _ in range(count):
        for name in rng.sample(list(FEATURES), rng.choice((1, 2, 4, 6))):
            step[name] = rng.choice(FEATURES[name][1])
        for name in rng.sample(list(step), min(len(step), rng.choice((0, 1, 2, len(step) // 2)))):
            del step[name]
        steps.append(dict(step))
    return steps


def spawn(name, indices):
    """Plays steps in a new Blender. None, or (the step it ended at, how)."""
    log = out_dir / f'{name}.log'
    command = [bpy.app.binary_path, '-b', '-t', r.threads, '--factory-startup', '--log-level', 'error',
               '--python-exit-code', 1, '--python', __file__, '--', sys.argv[sys.argv.index('--') + 1], out_dir,
               'play', name, *indices]
    with open(log, 'wb') as f:
        try:  # a crash can leave Blender hanging; much time per step, as other tests run too
            code = subprocess.run([str(c) for c in command], stdout=f, stderr=subprocess.STDOUT,
                                  stdin=subprocess.DEVNULL, timeout=60 + 20 * len(indices)).returncode
        except subprocess.TimeoutExpired:
            code = 'no answer'
    if not code:
        return None
    reached = [line for line in log.read_text('utf-8', 'replace').splitlines() if line.startswith('--- step ')]
    return int(reached[-1].split()[-1]) if reached else indices[0], hex(code) if isinstance(code, int) else code


def without_ranks(image):
    """An image, its Cryptomatte replaced by what ids of about the same coverage may swap places in."""
    out = {c: v for c, v in image.items() if '.Crypto' not in c}
    ranks = {c.rpartition('.')[2] + c[-4:-2]: v for c, v in image.items()
             if re.search(r'Crypto(Object|Material|Asset)\d\d\.\w$', c)}
    if ranks:
        out['coverage'] = sum(v for c, v in ranks.items() if c[0] in 'ga')
        whole = ranks['g00'] > 0.95
        # a number for each id, larger than an image's other values so that a wrong one counts
        out['id'] = np.where(whole, np.frexp(np.where(np.isfinite(ranks['r00']), ranks['r00'], 0))[0], 0)
    return out


def difference(a, b, limit=0.05):
    """What differs between two images of a step, or ''. The order of threads changes the noise, so it compares means of
    about 8 x 8 pixels."""
    a, b = (harness.read_exr(p)[0] for p in (a, b))
    if a.keys() != b.keys():
        return f'passes {sorted(a.keys() ^ b.keys())}'
    a, b = without_ranks(a), without_ranks(b)
    worst = {}
    for c in a.keys() - {f'{layer.name}.Samples.X'}:  # where adaptive sampling stops is noise too
        if a[c].shape != b[c].shape:
            return f'size {a[c].shape} {b[c].shape}'
        good = [np.isfinite(i[c]) & (np.abs(i[c]) < 1e6) for i in (a, b)]  # no depth where there is nothing
        x, y = ([v.mean() for row in np.array_split(np.where(good[0] & good[1], i[c], 0), i[c].shape[0] // 8)
                 for v in np.array_split(row, row.shape[1] // 8, axis=1)] for i in (a, b))
        x, y = np.array(x), np.array(y)
        worst[c] = max(2 * np.abs(x - y).mean() / (np.abs(x).mean() + np.abs(y).mean() + 0.01),
                       2 * (good[0] != good[1]).mean())
    c = max(worst, key=worst.get)
    return f'{c} by {worst[c]:.1%}' if worst[c] > limit else ''


def broken(name, before, step):
    """Whether a step goes wrong after some others, compared with the step alone."""
    alone = out_dir / 'alone' / f'{step}.exr'
    if not alone.exists() and spawn('alone', [step]) is not None:
        return 'crashes alone'
    crashed = spawn(name, [*before, step])
    if crashed is not None:
        return crashed[1] if crashed[0] == step else ''
    return difference(out_dir / name / f'{step}.exr', alone)


def shrink(step, before):
    size = max(1, len(before) // 2)
    print('all:', broken('shrink', before, step), flush=True)
    while True:
        for i in range(0, len(before), size):
            fewer = before[:i] + before[i + size:]
            if found := broken('shrink', fewer, step):
                print(f'{fewer} {step}: {found}', flush=True)
                before = fewer
                break
        else:
            if size == 1:
                return before
            size = max(1, size // 2)


if extra[:1] == ['play']:
    steps = json.loads((out_dir / 'steps.json').read_text())
    play(out_dir / extra[1], [(int(i), steps[int(i)]) for i in extra[2:]])
elif extra[:1] == ['shrink']:
    steps = json.loads((out_dir / 'steps.json').read_text())
    last, before = int(extra[1]), json.loads(extra[2]) if extra[2:] else None
    least = shrink(last, list(range(last)) if before is None else before)
    for i in (*least, last):
        print(i, steps[i])
else:
    steps = walk(*map(int, extra)) if extra else KNOWN + walk(1, 5)
    (out_dir / 'steps.json').write_text(json.dumps(steps))
    order, failures = list(range(len(steps))), []
    for name, indices in (('forward', order), ('reverse', order[::-1])):
        if (crashed := spawn(name, indices)) is not None:
            failures.append(f'{name}: ended at step {crashed[0]}: {crashed[1]}')
    for i in order:
        pair = [out_dir / name / f'{i}.exr' for name in ('forward', 'reverse')]
        if all(p.exists() for p in pair) and (found := difference(*pair)):
            failures.append(f'step {i}: {found}')
    harness.finish(failures)
