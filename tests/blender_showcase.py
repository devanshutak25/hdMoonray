# One scene exercising shaders, lights, world and camera together, rendered with MoonRay and Cycles:
#   blender.exe -b --factory-startup --python D:\hdMoonray\tests\blender_showcase.py -- <addon_parent> <out_dir>
# Writes <out_dir>/showcase_{moonray,cycles}.png and showcase.blend (open it in Blender with the extension enabled).
import math
import sys
from pathlib import Path

import bpy

addon_parent, out_dir = sys.argv[sys.argv.index('--') + 1:][:2]
out_dir = Path(out_dir)
out_dir.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, addon_parent)
import moonray_hydra  # noqa: E402
moonray_hydra.register()

scene = bpy.context.scene
bpy.ops.object.select_all(action='SELECT')
bpy.ops.object.delete()


def material(name):
    m = bpy.data.materials.new(name)
    return m, m.node_tree.nodes, m.node_tree.links, m.node_tree.nodes['Principled BSDF']


def sock(node, identifier):
    return next(s for s in node.inputs if s.identifier == identifier)


def obj_with(m):
    bpy.context.object.data.materials.append(m)
    return bpy.context.object


def sphere(loc, r=0.5):
    bpy.ops.mesh.primitive_uv_sphere_add(radius=r, location=loc, segments=64, ring_count=32)
    bpy.ops.object.shade_smooth()


# Floor: brick texture through a Color Ramp tint (translator: brick, ramp, mix).
m, nodes, links, bsdf = material("Floor")
brick, ramp = nodes.new('ShaderNodeTexBrick'), nodes.new('ShaderNodeValToRGB')
brick.inputs['Scale'].default_value = 3
ramp.color_ramp.elements[0].color = (0.35, 0.33, 0.3, 1)
ramp.color_ramp.elements[1].color = (0.6, 0.55, 0.5, 1)
links.new(brick.outputs['Fac'], ramp.inputs['Fac'])
mix = nodes.new('ShaderNodeMix')
mix.data_type, mix.blend_type = 'RGBA', 'MULTIPLY'
sock(mix, 'Factor_Float').default_value = 1.0
links.new(brick.outputs['Color'], sock(mix, 'A_Color'))
links.new(ramp.outputs['Color'], sock(mix, 'B_Color'))
links.new(next(o for o in mix.outputs if o.identifier == 'Result_Color'), bsdf.inputs['Base Color'])
bsdf.inputs['Roughness'].default_value = 0.8
bpy.ops.mesh.primitive_plane_add(size=14)
obj_with(m)

# Row of spheres.
# 1. Gold metal with noise roughness.
m, nodes, links, bsdf = material("Gold")
bsdf.inputs['Base Color'].default_value = (1.0, 0.71, 0.29, 1)
bsdf.inputs['Metallic'].default_value = 1.0
noise = nodes.new('ShaderNodeTexNoise')
noise.inputs['Scale'].default_value = 12
mr = nodes.new('ShaderNodeMapRange')
mr.inputs['To Min'].default_value, mr.inputs['To Max'].default_value = 0.1, 0.45
links.new(noise.outputs['Fac'], mr.inputs['Value'])
links.new(mr.outputs['Result'], bsdf.inputs['Roughness'])
sphere((-3.0, 0, 0.5))
obj_with(m)

# 2. Glass.
m, _, _, bsdf = material("Glass")
bsdf.inputs['Transmission Weight'].default_value = 1.0
bsdf.inputs['Roughness'].default_value = 0.0
bsdf.inputs['IOR'].default_value = 1.5
sphere((-1.8, 0.4, 0.5))
obj_with(m)

# 3. Voronoi cells into a coated red paint.
m, nodes, links, bsdf = material("CoatedCells")
vor = nodes.new('ShaderNodeTexVoronoi')
vor.inputs['Scale'].default_value = 6
mix = nodes.new('ShaderNodeMix')
mix.data_type = 'RGBA'
sock(mix, 'A_Color').default_value = (0.6, 0.03, 0.02, 1)
sock(mix, 'B_Color').default_value = (0.9, 0.5, 0.1, 1)
links.new(vor.outputs['Distance'], sock(mix, 'Factor_Float'))
links.new(next(o for o in mix.outputs if o.identifier == 'Result_Color'), bsdf.inputs['Base Color'])
bsdf.inputs['Coat Weight'].default_value = 1.0
bsdf.inputs['Roughness'].default_value = 0.5
sphere((-0.6, 0, 0.5))
obj_with(m)

# 4. MoonRay native: DwaBaseMaterial with a MoonRay noise map into albedo, mixed with DwaMetalMaterial.
m = bpy.data.materials.new("MoonRayNative")
nt = m.node_tree
nt.nodes.remove(nt.nodes['Principled BSDF'])
base, nmap = nt.nodes.new('MoonRay_DwaBaseMaterial'), nt.nodes.new('MoonRay_NoiseMap_v2')
metal, dmix = nt.nodes.new('MoonRay_DwaMetalMaterial'), nt.nodes.new('MoonRay_DwaMixMaterial')
nmap.sockets()['color'].default_value = True
nt.links.new(nmap.outputs[0], base.sockets()['albedo'])
nt.links.new(base.outputs[0], dmix.sockets()['material0'])
nt.links.new(metal.outputs[0], dmix.sockets()['material1'])
dmix.sockets()['mix'].default_value = 0.35
nt.links.new(dmix.outputs[0], nt.nodes['Material Output'].inputs['Surface'])
sphere((0.6, 0.4, 0.5))
obj_with(m)

# 5. Sheen + subsurface skin-ish.
m, _, _, bsdf = material("Soft")
bsdf.inputs['Base Color'].default_value = (0.85, 0.55, 0.45, 1)
bsdf.inputs['Subsurface Weight'].default_value = 1.0
bsdf.inputs['Subsurface Scale'].default_value = 0.1
bsdf.inputs['Sheen Weight'].default_value = 0.5
sphere((1.8, 0, 0.5))
obj_with(m)

# 6. Emission with a wave texture, plus Mix Shader with Transparent (alpha idiom).
m, nodes, links, bsdf = material("Glow")
wave, em = nodes.new('ShaderNodeTexWave'), nodes.new('ShaderNodeEmission')
wave.inputs['Scale'].default_value = 3
em.inputs['Strength'].default_value = 4
links.new(wave.outputs['Color'], em.inputs['Color'])
add = nodes.new('ShaderNodeAddShader')
bsdf.inputs['Base Color'].default_value = (0.05, 0.2, 0.6, 1)
links.new(bsdf.outputs[0], add.inputs[0])
links.new(em.outputs[0], add.inputs[1])
links.new(add.outputs[0], nodes['Material Output'].inputs['Surface'])
sphere((3.0, 0.4, 0.5))
obj_with(m)

# A cube with Magic texture behind, out of focus.
m, nodes, links, bsdf = material("Magic")
magic = nodes.new('ShaderNodeTexMagic')
magic.turbulence_depth = 3
links.new(magic.outputs['Color'], bsdf.inputs['Base Color'])
bpy.ops.mesh.primitive_cube_add(size=1.6, location=(0.0, 4.0, 0.8), rotation=(0, 0, math.radians(30)))
obj_with(m)

# Lights: key area, coloured spot, point, and a low sun.
bpy.ops.object.light_add(type='AREA', location=(-3, -3, 4), rotation=(math.radians(45), 0, math.radians(-40)))
bpy.context.object.data.energy, bpy.context.object.data.size = 400, 2.5
bpy.ops.object.light_add(type='SPOT', location=(4, -1, 3.5), rotation=(math.radians(40), 0, math.radians(75)))
spot = bpy.context.object.data
spot.energy, spot.color, spot.spot_size, spot.spot_blend = 600, (1.0, 0.5, 0.2), math.radians(45), 0.3
bpy.ops.object.light_add(type='POINT', location=(0.6, -1.5, 1.6))
bpy.context.object.data.energy, bpy.context.object.data.color = 60, (0.4, 0.6, 1.0)
bpy.ops.object.light_add(type='SUN', rotation=(math.radians(70), 0, math.radians(150)))
bpy.context.object.data.energy = 1.5

# World: procedural sky (gradient on view direction), goes to the MoonRay dome.
w = bpy.data.worlds.new("Sky")
scene.world = w
wn, wl = w.node_tree.nodes, w.node_tree.links
tc, sep, wr = wn.new('ShaderNodeTexCoord'), wn.new('ShaderNodeSeparateXYZ'), wn.new('ShaderNodeValToRGB')
wl.new(tc.outputs['Generated'], sep.inputs[0])
wl.new(sep.outputs['Z'], wr.inputs['Fac'])
wr.color_ramp.elements[0].color = (0.8, 0.7, 0.6, 1)
wr.color_ramp.elements[1].color = (0.15, 0.3, 0.7, 1)
wl.new(wr.outputs['Color'], wn['Background'].inputs['Color'])
wn['Background'].inputs['Strength'].default_value = 0.6

# Camera: 50 mm, depth of field on the middle sphere, hexagonal bokeh.
bpy.ops.object.camera_add(location=(0, -8, 2.2), rotation=(math.radians(80), 0, 0))
cam = bpy.context.object
scene.camera = cam
cam.data.lens = 40
cam.data.dof.use_dof = True
cam.data.dof.focus_distance = 8.0
cam.data.dof.aperture_fstop = 1.4
cam.data.dof.aperture_blades = 6

scene.render.resolution_x, scene.render.resolution_y = 960, 540
scene.moonray.pixel_samples = 16
scene.cycles.samples, scene.cycles.use_denoising = 128, False
for engine, label in (('HYDRA_MOONRAY', 'moonray'), ('CYCLES', 'cycles')):
    scene.render.engine = engine
    scene.render.filepath = str(out_dir / f"showcase_{label}.png")
    bpy.ops.render.render(write_still=True)
scene.render.engine = 'HYDRA_MOONRAY'
bpy.ops.wm.save_as_mainfile(filepath=str(out_dir / "showcase.blend"))
print("MOONRAY_TEST_OK")
