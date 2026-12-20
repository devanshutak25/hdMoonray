# One scene per Blender light type, rendered with MoonRay (and Cycles for comparison):
#   blender.exe -b --factory-startup --python D:\hdMoonray\tests\blender_lights.py -- <addon_parent> <out_dir> [hdri]
# Writes <out_dir>/lights_<type>_{moonray,cycles}.png. With an HDRI path, also renders an HDRI-lit scene.
import math
import sys
from pathlib import Path

import bpy

args = sys.argv[sys.argv.index('--') + 1:]
addon_parent, out_dir = args[0], Path(args[1])
hdri = args[2] if len(args) > 2 else None
sys.path.insert(0, addon_parent)
import moonray_hydra  # noqa: E402
moonray_hydra.register()

scene = bpy.context.scene
bpy.ops.object.select_all(action='SELECT')
bpy.ops.object.delete()

mat = bpy.data.materials.new("Grey")
mat.node_tree.nodes['Principled BSDF'].inputs['Base Color'].default_value = (0.6, 0.6, 0.6, 1)
bpy.ops.mesh.primitive_plane_add(size=8)
bpy.context.object.data.materials.append(mat)
bpy.ops.mesh.primitive_uv_sphere_add(radius=0.6, location=(0, 0, 0.6), segments=64, ring_count=32)
bpy.ops.object.shade_smooth()
bpy.context.object.data.materials.append(mat)
bpy.ops.object.camera_add(location=(0, -5.5, 2.6), rotation=(math.radians(68), 0, 0))
scene.camera = bpy.context.object
world = bpy.data.worlds.new("World")
scene.world = world
world.node_tree.nodes['Background'].inputs['Color'].default_value = (0, 0, 0, 1)

scene.render.resolution_x, scene.render.resolution_y = 320, 240
scene.render.image_settings.color_mode = 'RGB'
scene.moonray.pixel_samples = 6
scene.moonray.denoise = False
scene.cycles.samples = 64

LIGHTS = {
    'point': dict(type='POINT', energy=300, shadow_soft_size=0.25, location=(1.5, -1.5, 2.5)),
    'spot': dict(type='SPOT', energy=800, shadow_soft_size=0.1, spot_size=math.radians(40), spot_blend=0.3,
                 location=(0, -2, 3.5), rotation=(math.radians(30), 0, 0)),
    'sun': dict(type='SUN', energy=3, angle=math.radians(5), rotation=(math.radians(40), 0, math.radians(30))),
    'area_square': dict(type='AREA', shape='SQUARE', size=1.0, energy=200, location=(0, -1, 3)),
    'area_rectangle': dict(type='AREA', shape='RECTANGLE', size=2.0, size_y=0.5, energy=200, location=(0, -1, 3)),
    'area_disk': dict(type='AREA', shape='DISK', size=1.0, energy=200, location=(0, -1, 3)),
    'area_ellipse': dict(type='AREA', shape='ELLIPSE', size=2.0, size_y=0.5, energy=200, location=(0, -1, 3)),
}


def render(tag):
    for engine, name in (('HYDRA_MOONRAY', 'moonray'), ('CYCLES', 'cycles')):
        scene.render.engine = engine
        scene.render.filepath = str(out_dir / f"lights_{tag}_{name}.png")
        bpy.ops.render.render(write_still=True)


for tag, p in LIGHTS.items():
    p = dict(p)
    loc, rot = p.pop('location', (0, 0, 3)), p.pop('rotation', (0, 0, 0))
    data = bpy.data.lights.new(tag, p.pop('type'))
    for k, v in p.items():
        setattr(data, k, v)
    obj = bpy.data.objects.new(tag, data)
    obj.location, obj.rotation_euler = loc, rot
    scene.collection.objects.link(obj)
    render(tag)
    bpy.data.objects.remove(obj)

if hdri:
    nodes, links = world.node_tree.nodes, world.node_tree.links
    env = nodes.new('ShaderNodeTexEnvironment')
    env.image = bpy.data.images.load(hdri)
    links.new(env.outputs['Color'], nodes['Background'].inputs['Color'])
    render('hdri')
print("MOONRAY_TEST_OK")
