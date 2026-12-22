# Compares with Cycles what was written from memory of its source: the physical sky (brightness, sun direction),
# Pointiness and world volumes.
#   blender.exe -b --factory-startup --python tests\blender_cycles_parity.py -- <addon_parent> <out_dir>
import math
import sys
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
import harness  # noqa: E402

out_dir, = harness.start_in_dir()
scene, failures = bpy.context.scene, []
bpy.ops.object.select_all(action='SELECT')
bpy.ops.object.delete()
r = scene.render
r.image_settings.file_format, r.image_settings.color_depth = 'OPEN_EXR', '32'
scene.view_settings.view_transform = 'Raw'
scene.cycles.samples, scene.cycles.use_denoising = 64, False
scene.moonray.denoise, scene.moonray.pixel_samples = False, 8
cam = bpy.data.objects.new('Cam', bpy.data.cameras.new('Cam'))
scene.collection.objects.link(cam)
scene.camera = cam


def both(name):
    """The image from Cycles and from MoonRay, as (height, width, 3), top row first."""
    images = []
    for engine in ('CYCLES', 'HYDRA_MOONRAY'):
        r.engine = engine
        path = out_dir / f'{name}_{engine}.exr'
        harness.render(path)
        import OpenImageIO as oiio
        images.append(oiio.ImageBuf(str(path)).get_pixels(oiio.FLOAT)[..., :3])
    return images


def report(ok, text):
    print('ok  ' if ok else 'DIFF', text, flush=True)
    if not ok:
        failures.append(text)


# --- sky, as a panorama
cam.data.type, cam.data.panorama_type = 'PANO', 'EQUIRECTANGULAR'
cam.rotation_euler.x = math.pi / 2
r.resolution_x, r.resolution_y = 128, 64
world = bpy.data.worlds.new('Sky')
scene.world = world
tree = world.node_tree
sky = tree.nodes.new('ShaderNodeTexSky')
tree.links.new(sky.outputs['Color'], tree.nodes['Background'].inputs['Color'])
for kind, tol, angles in (('SINGLE_SCATTERING', 0.05, ((40, 0), (40, 90), (5, 200))),
                          ('MULTIPLE_SCATTERING', 0.15, ((80, 0), (40, 90), (10, 0), (2, 0), (-2, 0))),
                          ('HOSEK_WILKIE', 0.25, ((60, 0), (20, 90), (5, 200)))):
    sky.sky_type = kind
    for elevation, rotation in angles:
        if kind == 'HOSEK_WILKIE':
            e, a = math.radians(elevation), math.radians(rotation)
            sky.sun_direction = math.sin(a) * math.cos(e), math.cos(a) * math.cos(e), math.sin(e)
        else:
            sky.sun_elevation, sky.sun_rotation = math.radians(elevation), math.radians(rotation)
            sky.sun_disc = False
        name = f'sky_{kind}_{elevation}_{rotation}'
        a, b = (i[:32] for i in both(name))  # above the horizon
        ratio = b.mean(axis=(0, 1)) / a.mean(axis=(0, 1))
        report(np.all(abs(ratio - 1) < tol), f'{name}: MoonRay / Cycles {np.round(ratio, 2)}')
        glow = [np.unravel_index(i.sum(axis=2)[:28].argmax(), (28, 128)) for i in (a, b)]
        apart = abs((glow[0][1] - glow[1][1] + 64) % 128 - 64) * 360 / 128
        report(apart < 12 or elevation > 45, f'{name}: brightest directions {apart:.0f} degrees apart')
sky.sun_disc, sky.sun_elevation, sky.sun_rotation = True, math.radians(40), math.radians(60)

# --- sun disc and sky on a floor with a post
cam.data.type, cam.location, cam.rotation_euler = 'PERSP', (0, 0, 12), (0, 0, 0)
r.resolution_x = r.resolution_y = 64
bpy.ops.mesh.primitive_plane_add(size=30)
bpy.ops.mesh.primitive_cube_add(size=1, location=(0, 0, 1), scale=(0.6, 0.6, 2))
grey = bpy.data.materials.new('Grey')  # the engines' default materials differ
for ob in scene.objects:
    if ob.type == 'MESH':
        ob.data.materials.append(grey)
for sky.sky_type in ('SINGLE_SCATTERING', 'MULTIPLE_SCATTERING'):
    a, b = both(f'sun_{sky.sky_type}')
    ratio = b.mean(axis=(0, 1)) / a.mean(axis=(0, 1))
    report(np.all(abs(ratio - 1) < 0.05), f'{sky.sky_type}, sun and sky on a floor: MoonRay / Cycles {ratio.round(2)}')
low = [i.sum(axis=2) < 0.6 * np.median(i.sum(axis=2)) for i in (a, b)]
both_, any_ = (low[0] & low[1]).sum(), max((low[0] | low[1]).sum(), 1)
report(both_ / any_ > 0.6, f'shadow of a post: overlap {both_ / any_:.2f}')



def clear():
    for ob in [o for o in scene.objects if o != cam]:
        bpy.data.objects.remove(ob)


# --- pointiness, as emission
clear()
black = bpy.data.worlds.new('Black')
black.node_tree.nodes['Background'].inputs['Color'].default_value = (0, 0, 0, 1)
scene.world = black
bpy.ops.mesh.primitive_monkey_add(size=6)
monkey = bpy.context.object
m = bpy.data.materials.new('Pointiness')
nodes, links = m.node_tree.nodes, m.node_tree.links
nodes.clear()
geometry, emission, out = (nodes.new(t) for t in ('ShaderNodeNewGeometry', 'ShaderNodeEmission',
                                                  'ShaderNodeOutputMaterial'))
links.new(geometry.outputs['Pointiness'], emission.inputs['Color'])
links.new(emission.outputs['Emission'], out.inputs['Surface'])
monkey.data.materials.append(m)


def pointiness(name, limit=0.02):
    a, b = (i[..., 0] for i in both(name))
    inside = (a > 0.2) & (b > 0.2)
    off, like = np.abs(a - b)[inside].mean(), np.corrcoef(a[inside], b[inside])[0, 1]
    report(inside.sum() > 500 and off < limit and like > 0.9, f'{name}: mean difference {off:.3f}, correlation '
           f'{like:.2f}, range {a[inside].min():.2f}-{a[inside].max():.2f}')


pointiness('pointiness')
bevel = monkey.modifiers.new('Bevel', 'BEVEL')
bevel.width = 0.05
pointiness('pointiness_bevel')
monkey.modifiers.clear()
subdivision = monkey.modifiers.new('Subdivision', 'SUBSURF')
subdivision.levels, subdivision.render_levels = 0, 2
pointiness('pointiness_modifier')
monkey.modifiers.clear()
monkey.scale = 1.4, 0.8, 1.1
pointiness('pointiness_scaled')
monkey.scale = 1, 1, 1

# --- fog around a point light
clear()
bpy.ops.object.light_add(type='POINT', location=(0, 0, 4))
bpy.context.object.data.energy, bpy.context.object.data.shadow_soft_size = 500, 0.2
bpy.ops.mesh.primitive_plane_add(size=30)
floor = bpy.data.materials.new('Floor')  # the engines' default materials differ
bpy.context.object.data.materials.append(floor)
scene.moonray.max_volume_depth = 4
nodes, links = black.node_tree.nodes, black.node_tree.links
brown, blue = (0.9, 0.5, 0.2, 1), (0.2, 0.4, 0.8, 1)
for name, kind, values in (
        ('scatter', 'Scatter', {}), ('forward', 'Scatter', {'Anisotropy': 0.7, 'Color': brown}),
        ('backward', 'Scatter', {'Anisotropy': -0.5}), ('absorption', 'Absorption', {}),
        ('absorption_brown', 'Absorption', {'Color': brown}), ('principled', 'Principled', {}),
        ('principled_colours', 'Principled', {'Color': brown, 'Absorption Color': blue}),
        ('principled_emission', 'Principled', {'Emission Color': blue, 'Emission Strength': 0.02}),
        ('coefficients', 'Coefficients', {'Scatter Coefficients': (0.05, 0.02, 0.01),
                                          'Absorption Coefficients': (0.01, 0.03, 0.05),
                                          'Emission Coefficients': (0, 0.01, 0.02)})):
    volume = nodes.new(f'ShaderNodeVolume{kind}')
    for k, v in {**({} if kind == 'Coefficients' else {'Density': 0.05}), **values}.items():
        volume.inputs[k].default_value = v
    links.new(volume.outputs[0], nodes['World Output'].inputs['Volume'])
    a, b = both(f'fog_{name}')
    ratio = b.mean(axis=(0, 1)) / a.mean(axis=(0, 1))
    report(np.all(abs(ratio - 1) < 0.15), f'fog, {name}: MoonRay / Cycles {ratio.round(2)}')

scene.render.use_persistent_data = True  # the fog goes while the delegate lives on
both('fog_on')
links.remove(nodes['World Output'].inputs['Volume'].links[0])
a, b = both('fog_off')
report(abs(b.mean() / a.mean() - 1) < 0.05, f'fog off again: MoonRay / Cycles {b.mean() / a.mean():.2f}')

# --- no light and no world: only what emits, on black
clear()
scene.render.use_persistent_data = False
scene.world = None
bpy.ops.mesh.primitive_plane_add(size=4)
glow = bpy.data.materials.new('Glow')
nodes, links = glow.node_tree.nodes, glow.node_tree.links
emission = nodes.new('ShaderNodeEmission')
links.new(emission.outputs[0], nodes['Material Output'].inputs['Surface'])
bpy.context.object.data.materials.append(glow)
a, b = both('no_light')
report(abs(b[0, 0].max() - a[0, 0].max()) < 1e-3 and abs(b[32, 32].mean() / a[32, 32].mean() - 1) < 0.02,
       f'no light, no world: corner {b[0, 0].max():.3f} (Cycles {a[0, 0].max():.3f}), emitter {b[32, 32].mean():.3f}')

harness.finish(failures)
