# World parity, MoonRay vs Cycles, seen through an equirectangular camera with a sphere and a floor:
#   blender.exe -b --factory-startup --python D:\hdMoonray\tests\blender_world.py -- <addon_parent> <out_dir> [case...]
# Writes <out_dir>/world_<case>_{moonray,cycles}.png and a generated test HDRI (world_test.exr).
import math
import sys
from pathlib import Path

import bpy

addon_parent, out_dir = sys.argv[sys.argv.index('--') + 1:][:2]
out_dir = Path(out_dir)
sys.path.insert(0, addon_parent)
import moonray_hydra  # noqa: E402
moonray_hydra.register()

scene = bpy.context.scene
bpy.ops.object.select_all(action='SELECT')
bpy.ops.object.delete()
bpy.ops.mesh.primitive_uv_sphere_add(radius=0.5, location=(0, 2, 0.5), segments=48, ring_count=24)
bpy.ops.object.shade_smooth()
bpy.ops.mesh.primitive_plane_add(size=6)
bpy.ops.object.camera_add(location=(0, 0, 1), rotation=(math.radians(90), 0, 0))
scene.camera = bpy.context.object
scene.camera.data.type, scene.camera.data.panorama_type = 'PANO', 'EQUIRECTANGULAR'
scene.render.resolution_x, scene.render.resolution_y = 512, 256

# A test HDRI: four coloured quadrants in longitude, brighter towards the zenith, and a small hot spot.
W, H = 256, 128
img = bpy.data.images.new("world_test", W, H, float_buffer=True)
img.colorspace_settings.is_data = True  # else save() writes display-encoded values (set before the pixels)
px = []
for y in range(H):
    for x in range(W):
        c = [(1, 0.1, 0.1), (0.1, 1, 0.1), (0.1, 0.1, 1), (1, 1, 0.1)][x * 4 // W]
        k = 0.2 + 0.8 * y / H
        hot = 20.0 if abs(x - W * 0.3) < 4 and abs(y - H * 0.75) < 4 else 1.0
        px += [c[0] * k * hot, c[1] * k * hot, c[2] * k * hot, 1.0]
img.pixels = px
img.filepath_raw = str(out_dir / "world_test.exr")
img.file_format = 'OPEN_EXR'
img.save()


def world(name):
    w = bpy.data.worlds.new(name)
    scene.world = w
    return w, w.node_tree.nodes, w.node_tree.links, w.node_tree.nodes['Background']


def constant():
    _, _, _, bg = world("Constant")
    bg.inputs['Color'].default_value = (0.2, 0.4, 0.8, 1)
    bg.inputs['Strength'].default_value = 2.0


def hdri(rotate=False):
    _, nodes, links, bg = world("HDRI")
    env = nodes.new('ShaderNodeTexEnvironment')
    env.image = img
    links.new(env.outputs['Color'], bg.inputs['Color'])
    if rotate:
        tc, mp = nodes.new('ShaderNodeTexCoord'), nodes.new('ShaderNodeMapping')
        mp.inputs['Rotation'].default_value = (0, 0, math.radians(90))
        links.new(tc.outputs['Generated'], mp.inputs['Vector'])
        links.new(mp.outputs['Vector'], env.inputs['Vector'])


def procedural():
    # Gradient sky (Color Ramp on the view direction's z) with noise clouds: needs the MeshLight dome.
    _, nodes, links, bg = world("Procedural")
    tc, sep, ramp, noise, mix = (nodes.new(t) for t in ('ShaderNodeTexCoord', 'ShaderNodeSeparateXYZ',
                                                         'ShaderNodeValToRGB', 'ShaderNodeTexNoise', 'ShaderNodeMix'))
    links.new(tc.outputs['Generated'], sep.inputs[0])
    links.new(sep.outputs['Z'], ramp.inputs['Fac'])
    ramp.color_ramp.elements[0].color = (0.9, 0.6, 0.3, 1)
    ramp.color_ramp.elements[1].color = (0.1, 0.25, 0.8, 1)
    noise.inputs['Scale'].default_value = 3
    links.new(tc.outputs['Generated'], noise.inputs['Vector'])
    mix.data_type = 'RGBA'
    links.new(noise.outputs['Fac'], mix.inputs['Factor'])
    links.new(ramp.outputs['Color'], mix.inputs['A'])
    mix.inputs['B'].default_value = (1, 1, 1, 1)
    links.new(mix.outputs['Result'], bg.inputs['Color'])
    bg.inputs['Strength'].default_value = 1.5


def sky():
    _, nodes, links, bg = world("Sky")
    links.new(nodes.new('ShaderNodeTexSky').outputs['Color'], bg.inputs['Color'])


def native():
    w, nodes, links, bg = world("Native")
    env = nodes.new('MoonRay_EnvLight')
    env.sockets()['texture'].default_value = str(out_dir / "world_test.exr")
    env.sockets()['intensity'].default_value = 0.5
    links.new(env.outputs[0], nodes['World Output'].inputs['Surface'])


CASES = {'constant': constant, 'hdri': hdri, 'hdri_rotated': lambda: hdri(True), 'procedural': procedural,
         'sky': sky, 'native': native}
cases = sys.argv[sys.argv.index('--') + 3:] or list(CASES)
for case in cases:
    CASES[case]()
    for engine, label in (('HYDRA_MOONRAY', 'moonray'), ('CYCLES', 'cycles')):
        if case == 'native' and engine == 'CYCLES':
            hdri()
            scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value = 0.5
        scene.render.engine = engine
        scene.moonray.pixel_samples = 8
        scene.moonray.denoise = False
        scene.cycles.samples, scene.cycles.use_denoising = 32, False
        scene.render.filepath = str(out_dir / f"world_{case}_{label}.png")
        bpy.ops.render.render(write_still=True)
print("MOONRAY_TEST_OK")
