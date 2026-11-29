# Bump node parity, MoonRay vs Cycles: one sphere per case (CASES below, left to right, top to bottom):
#   blender.exe -b --factory-startup --python D:\hdMoonray\tests\blender_bump.py -- <addon_parent> <out_dir>
# Writes <out_dir>/bump_{moonray,cycles}.png, the generated height/normal images and bump.blend.
import math
import sys
from pathlib import Path

import bpy

addon_parent, out_dir = sys.argv[sys.argv.index('--') + 1:]
out_dir = Path(out_dir)
out_dir.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, addon_parent)
import moonray_hydra  # noqa: E402
moonray_hydra.register()

scene = bpy.context.scene
bpy.ops.object.select_all(action='SELECT')
bpy.ops.object.delete()


def saved_image(name, size, fn):
    """A non-colour PNG from fn(u, v) -> (r, g, b), saved to out_dir (generated images don't export)."""
    img = bpy.data.images.new(name, size, size)
    img.colorspace_settings.name = 'Non-Color'
    px = []
    for j in range(size):
        for i in range(size):
            px += [*fn((i + 0.5) / size, (j + 0.5) / size), 1.0]
    img.pixels = px
    img.filepath_raw = str(out_dir / f"{name}.png")
    img.file_format = 'PNG'
    img.save()
    return img


# Height: rings in u, v; normal map: the matching tangent-space normals of sin waves along u.
HEIGHT = saved_image("bump_height", 256, lambda u, v: (0.5 + 0.5 * math.sin(u * 40) * math.sin(v * 20),) * 3)


def _wave_normal(u, v):
    du = 0.6 * math.cos(u * 60)
    n = (-du, 0.0, 1.0)
    length = math.sqrt(sum(c * c for c in n))
    return tuple(0.5 + 0.5 * c / length for c in n)


NORMAL = saved_image("bump_normal", 256, _wave_normal)


def principled(name):
    m = bpy.data.materials.new(name)
    nodes, links = m.node_tree.nodes, m.node_tree.links
    bsdf = nodes['Principled BSDF']
    bsdf.inputs['Base Color'].default_value = (0.7, 0.7, 0.7, 1)
    bsdf.inputs['Roughness'].default_value = 0.35
    return m, nodes, links, bsdf


def bump_into(nodes, links, bsdf, height_socket, distance=0.05, **inputs):
    bump = nodes.new('ShaderNodeBump')
    bump.inputs['Distance'].default_value = distance
    for k, v in inputs.items():
        if k == 'invert':
            bump.invert = v
        else:
            bump.inputs[k].default_value = v
    links.new(height_socket, bump.inputs['Height'])
    links.new(bump.outputs['Normal'], bsdf.inputs['Normal'])
    return bump


def noise(nodes, scale=12):
    tex = nodes.new('ShaderNodeTexNoise')
    tex.inputs['Scale'].default_value = scale
    return tex


def c_plain():
    return principled("Plain")[0]


def c_noise():
    m, nodes, links, bsdf = principled("Noise")
    bump_into(nodes, links, bsdf, noise(nodes).outputs['Fac'])
    return m


def c_noise_invert():
    m, nodes, links, bsdf = principled("NoiseInvert")
    bump_into(nodes, links, bsdf, noise(nodes).outputs['Fac'], invert=True)
    return m


def c_noise_strength0():
    m, nodes, links, bsdf = principled("NoiseStrength0")
    bump_into(nodes, links, bsdf, noise(nodes).outputs['Fac'], Strength=0.0)
    return m


def c_noise_strength_half():
    m, nodes, links, bsdf = principled("NoiseStrengthHalf")
    bump_into(nodes, links, bsdf, noise(nodes).outputs['Fac'], Strength=0.5)
    return m


def c_voronoi():
    m, nodes, links, bsdf = principled("Voronoi")
    tex = nodes.new('ShaderNodeTexVoronoi')
    tex.inputs['Scale'].default_value = 8
    bump_into(nodes, links, bsdf, tex.outputs['Distance'], distance=0.1)
    return m


def c_image():
    m, nodes, links, bsdf = principled("Image")
    tex = nodes.new('ShaderNodeTexImage')
    tex.image = HEIGHT
    bump_into(nodes, links, bsdf, tex.outputs['Color'], distance=0.02)
    return m


def c_normal_map_chain():
    m, nodes, links, bsdf = principled("NormalMapChain")
    tex, nmap = nodes.new('ShaderNodeTexImage'), nodes.new('ShaderNodeNormalMap')
    tex.image = NORMAL
    links.new(tex.outputs['Color'], nmap.inputs['Color'])
    bump = bump_into(nodes, links, bsdf, noise(nodes, 6).outputs['Fac'], distance=0.05)
    links.new(nmap.outputs['Normal'], bump.inputs['Normal'])
    return m


def c_normal_map_only():
    m, nodes, links, bsdf = principled("NormalMapOnly")
    tex, nmap = nodes.new('ShaderNodeTexImage'), nodes.new('ShaderNodeNormalMap')
    tex.image = NORMAL
    links.new(tex.outputs['Color'], nmap.inputs['Color'])
    links.new(nmap.outputs['Normal'], bsdf.inputs['Normal'])
    return m


def c_bump_chain():
    m, nodes, links, bsdf = principled("BumpChain")
    tex = nodes.new('ShaderNodeTexImage')
    tex.image = HEIGHT
    first = nodes.new('ShaderNodeBump')
    first.inputs['Distance'].default_value = 0.02
    links.new(tex.outputs['Color'], first.inputs['Height'])
    second = bump_into(nodes, links, bsdf, noise(nodes, 25).outputs['Fac'], distance=0.02)
    links.new(first.outputs['Normal'], second.inputs['Normal'])
    return m


CASES = [c_plain, c_noise, c_noise_invert, c_noise_strength0, c_noise_strength_half,
         c_voronoi, c_image, c_normal_map_only, c_normal_map_chain, c_bump_chain]
COLS = 5
for i, f in enumerate(CASES):
    x, y = (i % COLS - (COLS - 1) / 2) * 1.1, -(i // COLS - 0.5) * 1.1
    bpy.ops.mesh.primitive_uv_sphere_add(radius=0.48, location=(x, 0, y), segments=64, ring_count=32)
    bpy.ops.object.shade_smooth()
    obj = bpy.context.object
    obj.name = f.__name__[2:]
    obj.data.materials.append(f())

bpy.ops.mesh.primitive_plane_add(size=20, location=(0, 1, 0), rotation=(math.pi / 2, 0, 0))
backdrop = bpy.data.materials.new("Backdrop")
backdrop.node_tree.nodes['Principled BSDF'].inputs['Base Color'].default_value = (0.3, 0.3, 0.3, 1)
bpy.context.object.data.materials.append(backdrop)
# A low key light, so slopes read clearly.
bpy.ops.object.light_add(type='AREA', location=(-5, -3, 2), rotation=(math.radians(70), 0, math.radians(-60)))
bpy.context.object.data.size, bpy.context.object.data.energy = 2, 900
bpy.ops.object.camera_add(location=(0, -8.5, 0), rotation=(math.pi / 2, 0, 0))
scene.camera = bpy.context.object
scene.camera.data.lens = 45
world = bpy.data.worlds.new("World")
world.node_tree.nodes['Background'].inputs['Color'].default_value = (0.05, 0.05, 0.05, 1)
scene.world = world

scene.render.resolution_x, scene.render.resolution_y = 800, 400
scene.render.image_settings.color_mode = 'RGB'
scene.moonray.pixel_samples = 8
scene.cycles.samples = 64
for engine, name in (('HYDRA_MOONRAY', 'moonray'), ('CYCLES', 'cycles')):
    scene.render.engine = engine
    scene.render.filepath = str(out_dir / f"bump_{name}.png")
    bpy.ops.render.render(write_still=True)
scene.render.engine = 'HYDRA_MOONRAY'
bpy.ops.wm.save_as_mainfile(filepath=str(out_dir / "bump.blend"))
print("MOONRAY_TEST_OK")
