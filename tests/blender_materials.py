# One sphere per Blender material feature, rendered with MoonRay and Cycles (MaterialX coverage check):
#   blender.exe -b --factory-startup --python D:\hdMoonray\tests\blender_materials.py -- <addon_parent> <out_dir>
# Writes <out_dir>/materials_{moonray,cycles}.png and materials.blend; the sphere order is FEATURES below.
import math
import sys
from pathlib import Path

import bpy

addon_parent, out_dir = sys.argv[sys.argv.index('--') + 1:]
out_dir = Path(out_dir)
sys.path.insert(0, addon_parent)
import moonray_hydra  # noqa: E402
moonray_hydra.register()

scene = bpy.context.scene
bpy.ops.object.select_all(action='SELECT')
bpy.ops.object.delete()


def principled(name, **inputs):
    m = bpy.data.materials.new(name)
    bsdf = m.node_tree.nodes['Principled BSDF']
    for k, v in inputs.items():
        bsdf.inputs[k].default_value = v
    return m, m.node_tree.nodes, m.node_tree.links, bsdf


def tex_to_color(name, tex_type, **props):
    m, nodes, links, bsdf = principled(name)
    tex = nodes.new(tex_type)
    for k, v in props.items():
        setattr(tex, k, v)
    links.new(tex.outputs['Color'], bsdf.inputs['Base Color'])
    return m, nodes, links, bsdf, tex


def f_noise():
    return tex_to_color("Noise", 'ShaderNodeTexNoise')[0]


def f_checker():
    m, *_, tex = tex_to_color("Checker", 'ShaderNodeTexChecker')
    tex.inputs['Scale'].default_value = 8
    return m


def f_voronoi():
    return tex_to_color("Voronoi", 'ShaderNodeTexVoronoi')[0]


def f_ramp():
    m, nodes, links, bsdf = principled("Ramp")
    grad, ramp = nodes.new('ShaderNodeTexGradient'), nodes.new('ShaderNodeValToRGB')
    ramp.color_ramp.elements[0].color = (0.9, 0.1, 0.05, 1)
    ramp.color_ramp.elements[1].color = (0.05, 0.2, 0.9, 1)
    links.new(grad.outputs['Fac'], ramp.inputs['Fac'])
    links.new(ramp.outputs['Color'], bsdf.inputs['Base Color'])
    return m


def f_mix_color():
    m, nodes, links, bsdf = principled("MixColor")
    noise, mix = nodes.new('ShaderNodeTexNoise'), nodes.new('ShaderNodeMix')
    mix.data_type = 'RGBA'
    mix.inputs['A'].default_value = (1, 0.8, 0.1, 1)
    mix.inputs['B'].default_value = (0.1, 0.6, 0.2, 1)
    links.new(noise.outputs['Fac'], mix.inputs['Factor'])
    links.new(mix.outputs['Result'], bsdf.inputs['Base Color'])
    return m


def f_math_roughness():
    m, nodes, links, bsdf = principled("MathRough", **{'Base Color': (0.8, 0.3, 0.1, 1), 'Metallic': 1.0})
    noise, math_ = nodes.new('ShaderNodeTexNoise'), nodes.new('ShaderNodeMath')
    math_.operation = 'MULTIPLY'
    math_.inputs[1].default_value = 0.6
    noise.inputs['Scale'].default_value = 10
    links.new(noise.outputs['Fac'], math_.inputs[0])
    links.new(math_.outputs['Value'], bsdf.inputs['Roughness'])
    return m


def f_bump():
    m, nodes, links, bsdf = principled("Bump", **{'Base Color': (0.7, 0.7, 0.7, 1)})
    noise, bump = nodes.new('ShaderNodeTexNoise'), nodes.new('ShaderNodeBump')
    noise.inputs['Scale'].default_value = 12
    links.new(noise.outputs['Fac'], bump.inputs['Height'])
    links.new(bump.outputs['Normal'], bsdf.inputs['Normal'])
    return m


def f_glass():
    return principled("Glass", **{'Transmission Weight': 1.0, 'Roughness': 0.0, 'IOR': 1.45})[0]


def f_coat():
    return principled("Coat", **{'Base Color': (0.6, 0.02, 0.02, 1), 'Roughness': 0.6, 'Coat Weight': 1.0,
                                 'Coat Roughness': 0.02})[0]


def f_sheen():
    return principled("Sheen", **{'Base Color': (0.1, 0.1, 0.4, 1), 'Sheen Weight': 1.0,
                                  'Sheen Tint': (1, 1, 1, 1)})[0]


def f_subsurface():
    return principled("Subsurface", **{'Base Color': (0.9, 0.6, 0.5, 1), 'Subsurface Weight': 1.0,
                                       'Subsurface Scale': 0.2})[0]


def f_mix_shader():
    m = bpy.data.materials.new("MixShader")
    nodes, links = m.node_tree.nodes, m.node_tree.links
    out = nodes['Material Output']
    nodes.remove(nodes['Principled BSDF'])
    diffuse, glossy, mix = (nodes.new('ShaderNodeBsdfDiffuse'), nodes.new('ShaderNodeBsdfGlossy'),
                            nodes.new('ShaderNodeMixShader'))
    diffuse.inputs['Color'].default_value = (0.1, 0.5, 0.1, 1)
    mix.inputs['Fac'].default_value = 0.5
    links.new(diffuse.outputs[0], mix.inputs[1])
    links.new(glossy.outputs[0], mix.inputs[2])
    links.new(mix.outputs[0], out.inputs['Surface'])
    return m


def f_emission_shader():
    m = bpy.data.materials.new("EmissionShader")
    nodes, links = m.node_tree.nodes, m.node_tree.links
    nodes.remove(nodes['Principled BSDF'])
    em = nodes.new('ShaderNodeEmission')
    em.inputs['Color'].default_value = (0.2, 0.6, 1.0, 1)
    em.inputs['Strength'].default_value = 3
    links.new(em.outputs[0], nodes['Material Output'].inputs['Surface'])
    return m


FEATURES = [f_noise, f_checker, f_voronoi, f_ramp, f_mix_color, f_math_roughness, f_bump, f_glass, f_coat, f_sheen,
            f_subsurface, f_mix_shader, f_emission_shader]
COLS = 5
for i, f in enumerate(FEATURES):
    x, y = (i % COLS - (COLS - 1) / 2) * 1.1, -(i // COLS - 1) * 1.1
    bpy.ops.mesh.primitive_uv_sphere_add(radius=0.48, location=(x, 0, y), segments=64, ring_count=32)
    bpy.ops.object.shade_smooth()
    obj = bpy.context.object
    obj.name = f.__name__[2:]
    obj.data.materials.append(f())

bpy.ops.mesh.primitive_plane_add(size=20, location=(0, 1, 0), rotation=(math.pi / 2, 0, 0))
backdrop, *_ = principled("Backdrop", **{'Base Color': (0.5, 0.5, 0.5, 1)})
bpy.context.object.data.materials.append(backdrop)
bpy.ops.object.light_add(type='AREA', location=(-2, -4, 3), rotation=(math.radians(55), 0, math.radians(-25)))
bpy.context.object.data.size, bpy.context.object.data.energy = 3, 600
bpy.ops.object.camera_add(location=(0, -8.5, 0), rotation=(math.pi / 2, 0, 0))
scene.camera = bpy.context.object
scene.camera.data.lens = 45
world = bpy.data.worlds.new("World")
world.node_tree.nodes['Background'].inputs['Color'].default_value = (0.25, 0.25, 0.25, 1)
scene.world = world

scene.render.resolution_x, scene.render.resolution_y = 800, 520
scene.render.image_settings.color_mode = 'RGB'
scene.moonray.pixel_samples = 8
scene.cycles.samples = 64
for engine, name in (('HYDRA_MOONRAY', 'moonray'), ('CYCLES', 'cycles')):
    scene.render.engine = engine
    scene.render.filepath = str(out_dir / f"materials_{name}.png")
    bpy.ops.render.render(write_still=True)
scene.render.engine = 'HYDRA_MOONRAY'
bpy.ops.wm.save_as_mainfile(filepath=str(out_dir / "materials.blend"))
print("MOONRAY_TEST_OK")
