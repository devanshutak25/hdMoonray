# Camera parity, MoonRay vs Cycles: depth of field with bokeh, lens shift, orthographic and panoramic cameras.
#   blender.exe -b --factory-startup --python D:\hdMoonray\tests\blender_cameras.py -- <addon_parent> <out_dir>
# Writes <out_dir>/camera_<case>_{moonray,cycles}.png for every case in CASES.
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

# A row of coloured spheres receding from the camera, on a ground plane, under a sun and a grey sky.
bpy.ops.mesh.primitive_plane_add(size=60)
for i, color in enumerate([(0.8, 0.1, 0.1), (0.1, 0.7, 0.1), (0.1, 0.2, 0.9), (0.9, 0.8, 0.1), (0.8, 0.2, 0.8)]):
    bpy.ops.mesh.primitive_uv_sphere_add(radius=0.8, location=(i * 1.6 - 3.2, i * 3.0, 0.8), segments=48,
                                         ring_count=24)
    bpy.ops.object.shade_smooth()
    m = bpy.data.materials.new(f"S{i}")
    m.node_tree.nodes['Principled BSDF'].inputs['Base Color'].default_value = (*color, 1)
    bpy.context.object.data.materials.append(m)
bpy.ops.object.light_add(type='SUN', rotation=(math.radians(40), 0, math.radians(30)))
bpy.context.object.data.energy = 3
world = bpy.data.worlds.new("W")
world.node_tree.nodes['Background'].inputs['Color'].default_value = (0.3, 0.35, 0.45, 1)
scene.world = world

bpy.ops.object.camera_add(location=(0, -8, 2.5), rotation=(math.radians(82), 0, 0))
cam_obj = bpy.context.object
scene.camera = cam_obj
cam = cam_obj.data
scene.render.resolution_x, scene.render.resolution_y = 480, 270


def dof():
    cam.dof.use_dof, cam.dof.focus_distance, cam.dof.aperture_fstop = True, 9.0, 0.1
    cam.dof.aperture_blades, cam.dof.aperture_rotation = 6, math.radians(15)


def shift():
    cam.shift_x, cam.shift_y = 0.15, 0.1


def ortho():
    cam.type, cam.ortho_scale = 'ORTHO', 12


def equirect():
    cam.type, cam.panorama_type = 'PANO', 'EQUIRECTANGULAR'
    cam_obj.location, cam_obj.rotation_euler = (0, 2, 1.5), (math.radians(90), 0, 0)


def fisheye_equidistant():
    cam.type, cam.panorama_type, cam.fisheye_fov = 'PANO', 'FISHEYE_EQUIDISTANT', math.radians(180)


def fisheye_equisolid():
    cam.type, cam.panorama_type, cam.fisheye_lens = 'PANO', 'FISHEYE_EQUISOLID', 10.5


CASES = {'dof': dof, 'shift': shift, 'ortho': ortho, 'equirect': equirect,
         'fisheye_equidistant': fisheye_equidistant, 'fisheye_equisolid': fisheye_equisolid}
cases = sys.argv[sys.argv.index('--') + 3:] or list(CASES)

for case in cases:
    # Back to the default camera, then apply the case.
    cam.type, cam.shift_x, cam.shift_y, cam.dof.use_dof = 'PERSP', 0, 0, False
    cam_obj.location, cam_obj.rotation_euler = (0, -8, 2.5), (math.radians(82), 0, 0)
    CASES[case]()
    for engine, label in (('HYDRA_MOONRAY', 'moonray'), ('CYCLES', 'cycles')):
        scene.render.engine = engine
        scene.moonray.pixel_samples = 8
        scene.moonray.denoise = False
        scene.cycles.samples, scene.cycles.use_denoising = 64, False
        scene.render.filepath = str(out_dir / f"camera_{case}_{label}.png")
        bpy.ops.render.render(write_still=True)
print("MOONRAY_TEST_OK")
