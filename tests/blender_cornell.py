# Cornell box with a spread of materials, rendered with MoonRay through the moonray_hydra extension:
#   blender.exe -b --factory-startup --python D:\hdMoonray\tests\blender_cornell.py -- <addon_parent_dir> <out.png>
# Also saves <out>.blend next to the image.
import math
import subprocess
import sys
from pathlib import Path

import bpy

addon_parent, out = sys.argv[sys.argv.index('--') + 1:]
sys.path.insert(0, addon_parent)
import moonray_hydra  # noqa: E402
moonray_hydra.register()

scene = bpy.context.scene
bpy.ops.object.select_all(action='SELECT')
bpy.ops.object.delete()  # factory cube, light and camera


def material(name, color=(0.8, 0.8, 0.8), metallic=0.0, roughness=0.5, emission=None, strength=0.0):
    m = bpy.data.materials.new(name)
    bsdf = m.node_tree.nodes['Principled BSDF']
    bsdf.inputs['Base Color'].default_value = (*color, 1.0)
    bsdf.inputs['Metallic'].default_value = metallic
    bsdf.inputs['Roughness'].default_value = roughness
    if emission:
        bsdf.inputs['Emission Color'].default_value = (*emission, 1.0)
        bsdf.inputs['Emission Strength'].default_value = strength
    return m


def add(obj, mat, smooth=False):
    obj.data.materials.append(mat)
    if smooth:
        bpy.ops.object.shade_smooth()
    return obj


def plane(name, loc, rot, mat):
    bpy.ops.mesh.primitive_plane_add(size=2.0, location=loc, rotation=rot)
    bpy.context.object.name = name
    return add(bpy.context.object, mat)


# Box: x in [-1, 1], y in [-1, 1] (open towards -y), z in [0, 2].
white = material("White", (0.73, 0.73, 0.73), roughness=1.0)
red = material("Red", (0.63, 0.065, 0.05), roughness=1.0)
green = material("Green", (0.14, 0.45, 0.091), roughness=1.0)
plane("Floor", (0, 0, 0), (0, 0, 0), white)
plane("Ceiling", (0, 0, 2), (math.pi, 0, 0), white)
plane("Back", (0, 1, 1), (math.pi / 2, 0, 0), white)
plane("Left", (-1, 0, 1), (0, math.pi / 2, 0), red)
plane("Right", (1, 0, 1), (0, -math.pi / 2, 0), green)

# Tall block with an image texture (tests UV + image texture export). The color grid is written to a real file
# next to the output, so the .blend opens with the texture anywhere.
grid = bpy.data.images.new("ColorGridGen", 512, 512)
grid.generated_type = 'COLOR_GRID'
grid_path = Path(out).with_name('color_grid.png')
grid.save_render(str(grid_path))
# MoonRay only reads tiled, mipmapped textures (TextureSampler disables automip), so convert to .tx with maketx.
maketx = Path(__file__).resolve().parents[1] / 'build/vcpkg_installed/x64-windows/tools/openimageio/maketx.exe'
tx_path = grid_path.with_suffix('.tx')
subprocess.run([str(maketx), str(grid_path), '-o', str(tx_path)], check=True)
checker = bpy.data.images.load(str(tx_path))
tex_mat = material("Checker", roughness=0.6)
nodes, links = tex_mat.node_tree.nodes, tex_mat.node_tree.links
tex = nodes.new('ShaderNodeTexImage')
tex.image = checker
links.new(tex.outputs['Color'], nodes['Principled BSDF'].inputs['Base Color'])
bpy.ops.mesh.primitive_cube_add(size=1.0, location=(-0.4, 0.45, 0.6), rotation=(0, 0, math.radians(18)),
                                scale=(0.55, 0.55, 1.2))
bpy.ops.object.transform_apply(scale=True)
add(bpy.context.object, tex_mat)  # the cube primitive already has per-face UVs

# Spheres: polished gold, glossy blue plastic, rough copper, and an emitter.
for name, loc, r, mat in (
        ("Gold", (0.35, 0.35, 0.32), 0.32, material("Gold", (1.0, 0.766, 0.336), metallic=1.0, roughness=0.12)),
        ("Plastic", (-0.45, -0.45, 0.2), 0.2, material("BluePlastic", (0.05, 0.15, 0.7), roughness=0.08)),
        ("Copper", (0.7, -0.55, 0.18), 0.18, material("RoughCopper", (0.955, 0.638, 0.538), metallic=1.0,
                                                       roughness=0.45)),
        ("Emitter", (0.05, -0.6, 0.12), 0.12, material("Emitter", (0.0, 0.0, 0.0), emission=(1.0, 0.45, 0.1),
                                                         strength=8.0))):
    bpy.ops.mesh.primitive_uv_sphere_add(segments=64, ring_count=32, radius=r, location=loc)
    bpy.context.object.name = name
    add(bpy.context.object, mat, smooth=True)

# Ceiling area light, slightly below the ceiling, pointing down.
bpy.ops.object.light_add(type='AREA', location=(0, 0, 1.98))
light = bpy.context.object.data
light.shape, light.size, light.energy = 'SQUARE', 0.5, 60.0

# Camera looking into the open side.
bpy.ops.object.camera_add(location=(0, -3.9, 1.0), rotation=(math.pi / 2, 0, 0))
scene.camera = bpy.context.object
scene.camera.data.lens = 38

world = bpy.data.worlds.new("Black")
world.color = (0, 0, 0)
if world.node_tree:  # new worlds come with a Background node (0.05 gray) that overrides world.color
    world.node_tree.nodes['Background'].inputs['Color'].default_value = (0, 0, 0, 1)
scene.world = world

scene.render.engine = 'HYDRA_MOONRAY'
scene.render.resolution_x = scene.render.resolution_y = 512
scene.render.resolution_percentage = 100
s = scene.moonray
s.pixel_samples, s.light_samples, s.bsdf_samples = 10, 2, 2
s.max_depth, s.max_diffuse_depth, s.max_glossy_depth, s.max_mirror_depth = 8, 4, 4, 6

scene.render.image_settings.color_mode = 'RGB'  # black outside the box, not transparent
scene.render.filepath = out
bpy.ops.render.render(write_still=True)
assert Path(out).exists(), "no image written"
bpy.ops.wm.save_as_mainfile(filepath=str(Path(out).with_suffix('.blend')))
print("MOONRAY_TEST_OK", out)
