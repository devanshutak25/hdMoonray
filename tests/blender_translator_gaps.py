# Translator checks for the nodes the sweep can't cover by means alone, against Cycles:
#   blender.exe -b --factory-startup --python D:\hdMoonray\tests\blender_translator_gaps.py -- <addon_parent> <out_dir>
# 1. Camera-space nodes (Texture Coordinate Camera/Window, Camera Data, Vector Transform to/from camera) on a tilted
#    plane seen by a perspective camera on a non-square image: per-pixel mean |MoonRay - Cycles|, fails if off.
# 2. PNG pairs to compare by eye (<out_dir>/gaps_<scene>_{moonray,cycles}.png):
#    shaders: Add Shader (Principled emission + Emission, Mix + Emission, Emission + Emission), Light Path switch
#    (red to the camera, green in the mirror sphere below), HSL, generated and packed images; voronoi: every feature;
#    sky: the Preetham sky on an equirectangular camera; fisheye: equidistant fisheye at 120 degrees.
# Optional stage names after <out_dir> run only those stages.
import math
import sys
from pathlib import Path

import bpy

addon_parent, out_dir, *stages = sys.argv[sys.argv.index('--') + 1:]
stages = stages or ['coords', 'shaders', 'voronoi', 'sky', 'fisheye']
out_dir = Path(out_dir)
out_dir.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, addon_parent)
import moonray_hydra  # noqa: E402
moonray_hydra.register()

s = bpy.context.scene
s.view_settings.view_transform = 'Standard'
s.cycles.use_denoising = False


def clear():
    for o in list(bpy.data.objects):
        bpy.data.objects.remove(o)


def render(path, moonray_samples, cycles_samples):
    s.moonray.denoise = False
    s.moonray.pixel_samples, s.cycles.samples = moonray_samples, cycles_samples
    for eng, name in (('HYDRA_MOONRAY', 'moonray'), ('CYCLES', 'cycles')):
        s.render.engine = eng
        s.render.filepath = f'{path}_{name}{s.render.file_extension}'
        bpy.ops.render.render(write_still=True)


def pixels(f):
    img = bpy.data.images.load(f, check_existing=False)
    px = img.pixels[:]
    bpy.data.images.remove(img)
    return px


def material(name):
    m = bpy.data.materials.new(name)
    nt = m.node_tree
    nt.nodes.remove(nt.nodes['Principled BSDF'])
    return m, nt.nodes, nt.links, nt.nodes['Material Output']


def emit(nodes, links, out, socket):
    em = nodes.new('ShaderNodeEmission')
    links.new(socket, em.inputs['Color'])
    links.new(em.outputs[0], out.inputs['Surface'])


# --- 1. camera-space coordinates ---------------------------------------------------------------------------
clear()
bpy.ops.mesh.primitive_plane_add(size=6, location=(0.3, 0.5, -0.2), rotation=(0.4, -0.3, 0.2))
plane = bpy.context.object
bpy.ops.object.camera_add(location=(1.0, -5.0, 2.5), rotation=(math.radians(65), 0, math.radians(8)))
s.camera = bpy.context.object
s.world = bpy.data.worlds.new('Black')
s.world.node_tree.nodes['Background'].inputs['Color'].default_value = (0, 0, 0, 1)
s.render.resolution_x, s.render.resolution_y = 64, 40
s.render.image_settings.file_format = 'OPEN_EXR'


def coord_case(kind):
    m, nodes, links, out = material(kind)
    tc, geo = nodes.new('ShaderNodeTexCoord'), nodes.new('ShaderNodeNewGeometry')
    scale = nodes.new('ShaderNodeVectorMath')
    scale.operation = 'MULTIPLY'
    scale.inputs[1].default_value = (0.2, 0.2, 0.2)
    if kind in ('Camera', 'Window'):
        src = tc.outputs[kind]
    elif kind.startswith('View'):
        cd = nodes.new('ShaderNodeCameraData')
        src = cd.outputs[kind]
    else:  # VT:<type>:<from>:<to>
        _, vt, a, c = kind.split(':')
        n = nodes.new('ShaderNodeVectorTransform')
        n.vector_type, n.convert_from, n.convert_to = vt, a, c
        # Not inputs[0]: Blender 5.3 puts a hidden LightIndex input first.
        links.new((geo.outputs['Position'] if vt == 'POINT' else geo.outputs['Normal']), n.inputs['Vector'])
        src = n.outputs[0]
    links.new(src, scale.inputs[0])
    ab = nodes.new('ShaderNodeVectorMath')  # emission drops negative values differently: compare magnitudes
    ab.operation = 'ABSOLUTE'
    links.new(scale.outputs[0] if kind != 'Window' else src, ab.inputs[0])
    emit(nodes, links, out, ab.outputs[0])
    return m


COORDS = ['Camera', 'Window', 'View Vector', 'View Z Depth', 'View Distance', 'VT:POINT:WORLD:CAMERA',
          'VT:POINT:OBJECT:CAMERA', 'VT:VECTOR:CAMERA:WORLD', 'VT:NORMAL:WORLD:CAMERA', 'VT:NORMAL:CAMERA:OBJECT']
lines, bad = [], []
for kind in (COORDS if 'coords' in stages else []):
    plane.data.materials.clear()
    plane.data.materials.append(coord_case(kind))
    f = str(out_dir / 'gaps_coord')
    render(f, 4, 4)
    a, c = pixels(f + '_moonray.exr'), pixels(f + '_cycles.exr')
    diff = [sum(abs(a[i + k] - c[i + k]) for i in range(0, len(a), 4)) / (len(a) // 4) for k in range(3)]
    mean = [sum(c[i + k] for i in range(0, len(c), 4)) / (len(c) // 4) for k in range(3)]
    line = f"{kind:<26} mean |MoonRay - Cycles| {' '.join(f'{d:.4f}' for d in diff)}   Cycles mean " \
           f"{' '.join(f'{x:.3f}' for x in mean)}"
    lines.append(line)
    # Cycles' Texture Coordinate Camera sits 1.5-3% farther out than its own Camera Data and Vector Transform camera
    # space (which MoonRay matches); the translator follows the latter.
    if max(diff) > 0.005 + (0.03 if kind == 'Camera' else 0.01) * max(abs(x) for x in mean):
        bad.append(line)

# --- 2. shader scenes ---------------------------------------------------------------------------------------
clear()
s.render.image_settings.file_format = 'PNG'
s.render.image_settings.color_mode = 'RGB'


def principled(name, **inputs):
    m = bpy.data.materials.new(name)
    bsdf = m.node_tree.nodes['Principled BSDF']
    for k, v in inputs.items():
        bsdf.inputs[k].default_value = v
    return m, m.node_tree.nodes, m.node_tree.links, bsdf, m.node_tree.nodes['Material Output']


def f_add_principled_emission():
    m, nodes, links, bsdf, out = principled('AddPrincipledEmission', **{
        'Base Color': (0.2, 0.2, 0.8, 1), 'Emission Color': (1, 0.2, 0.1, 1), 'Emission Strength': 0.5})
    em, add = nodes.new('ShaderNodeEmission'), nodes.new('ShaderNodeAddShader')
    em.inputs['Color'].default_value = (0.1, 0.8, 0.1, 1)
    em.inputs['Strength'].default_value = 0.5
    links.new(bsdf.outputs[0], add.inputs[0])
    links.new(em.outputs[0], add.inputs[1])
    links.new(add.outputs[0], out.inputs['Surface'])
    return m


def f_add_mix_emission():
    m, nodes, links, out = material('AddMixEmission')
    d, g, mix = nodes.new('ShaderNodeBsdfDiffuse'), nodes.new('ShaderNodeBsdfGlossy'), nodes.new('ShaderNodeMixShader')
    d.inputs['Color'].default_value = (0.8, 0.3, 0.1, 1)
    g.inputs['Roughness'].default_value = 0.2
    noise = nodes.new('ShaderNodeTexNoise')
    noise.inputs['Scale'].default_value = 8
    em, add = nodes.new('ShaderNodeEmission'), nodes.new('ShaderNodeAddShader')
    links.new(noise.outputs['Fac'], em.inputs['Strength'])
    em.inputs['Color'].default_value = (0.1, 0.3, 1.0, 1)
    links.new(d.outputs[0], mix.inputs[1])
    links.new(g.outputs[0], mix.inputs[2])
    links.new(em.outputs[0], add.inputs[0])
    links.new(mix.outputs[0], add.inputs[1])
    links.new(add.outputs[0], out.inputs['Surface'])
    return m


def f_add_emission_emission():
    m, nodes, links, out = material('AddEmissionEmission')
    a, c, add = nodes.new('ShaderNodeEmission'), nodes.new('ShaderNodeEmission'), nodes.new('ShaderNodeAddShader')
    a.inputs['Color'].default_value = (0.6, 0.1, 0.0, 1)
    c.inputs['Color'].default_value = (0.0, 0.2, 0.6, 1)
    links.new(a.outputs[0], add.inputs[0])
    links.new(c.outputs[0], add.inputs[1])
    links.new(add.outputs[0], out.inputs['Surface'])
    return m


def f_light_path():
    m, nodes, links, out = material('LightPath')
    lp, mix = nodes.new('ShaderNodeLightPath'), nodes.new('ShaderNodeMixShader')
    green, red = nodes.new('ShaderNodeEmission'), nodes.new('ShaderNodeEmission')
    green.inputs['Color'].default_value = (0.1, 1.0, 0.1, 1)
    red.inputs['Color'].default_value = (1.0, 0.1, 0.1, 1)
    links.new(lp.outputs['Is Camera Ray'], mix.inputs['Fac'])
    links.new(green.outputs[0], mix.inputs[1])
    links.new(red.outputs[0], mix.inputs[2])
    links.new(mix.outputs[0], out.inputs['Surface'])
    return m


def f_mirror():
    return principled('Mirror', **{'Metallic': 1.0, 'Roughness': 0.0, 'Base Color': (0.9, 0.9, 0.9, 1)})[0]


def f_hsl():
    # Hue rotated in HSL, lightness raised: Separate HSL -> math -> Combine HSL.
    m, nodes, links, bsdf, out = principled('HSL')
    tex = nodes.new('ShaderNodeTexChecker')
    tex.inputs['Color1'].default_value, tex.inputs['Color2'].default_value = (0.8, 0.2, 0.1, 1), (0.1, 0.3, 0.7, 1)
    sep, comb = nodes.new('ShaderNodeSeparateColor'), nodes.new('ShaderNodeCombineColor')
    sep.mode = comb.mode = 'HSL'
    hue, light = nodes.new('ShaderNodeMath'), nodes.new('ShaderNodeMath')
    hue.operation, light.operation = 'FRACT', 'MULTIPLY_ADD'
    add = nodes.new('ShaderNodeMath')
    links.new(tex.outputs['Color'], sep.inputs[0])
    links.new(sep.outputs[0], add.inputs[0])
    add.inputs[1].default_value = 0.33
    links.new(add.outputs[0], hue.inputs[0])
    links.new(hue.outputs[0], comb.inputs[0])
    links.new(sep.outputs[1], comb.inputs[1])
    links.new(sep.outputs[2], light.inputs[0])
    light.inputs[1].default_value, light.inputs[2].default_value = 0.6, 0.3
    links.new(light.outputs[0], comb.inputs[2])
    links.new(comb.outputs[0], bsdf.inputs['Base Color'])
    return m


def image_material(name, img):
    m, nodes, links, bsdf, out = principled(name)
    tex = nodes.new('ShaderNodeTexImage')
    tex.image = img
    links.new(tex.outputs['Color'], bsdf.inputs['Base Color'])
    return m


def f_generated_byte():
    img = bpy.data.images.new('GenColorGrid', 512, 512)
    img.generated_type = 'COLOR_GRID'
    return image_material('GeneratedByte', img)


def f_generated_float():
    img = bpy.data.images.new('GenFloatUV', 256, 256, float_buffer=True)
    img.generated_type = 'UV_GRID'
    return image_material('GeneratedFloat', img)


def f_painted():
    # A generated image with pixels set from Python and never saved (dirty).
    img = bpy.data.images.new('Painted', 64, 64, float_buffer=True)
    img.pixels.foreach_set([v for y in range(64) for x in range(64)
                            for v in ((x / 63) * 2.0, (y / 63), 0.2 if (x // 8 + y // 8) % 2 else 0.8, 1.0)])
    return image_material('Painted', img)


def f_packed():
    # Saved, packed, then the file deleted: only the packed bytes remain.
    img = bpy.data.images.new('PackedGrid', 256, 256)
    img.generated_type = 'COLOR_GRID'
    img.filepath_raw, img.file_format = str(out_dir / 'gaps_packed_source.png'), 'PNG'
    img.save()
    img.pack()
    Path(img.filepath_raw).unlink()
    print('packed image:', img.source, repr(img.filepath), img.packed_file and img.packed_file.size)
    return image_material('Packed', img)


# The mirror sphere sits right under the Light Path one: green in the reflection, red seen directly.
SHADERS = [f_add_principled_emission, f_add_mix_emission, f_add_emission_emission, f_hsl, f_light_path,
           f_generated_byte, f_generated_float, f_painted, f_packed, f_mirror]


def spheres(features, cols, z=0.0):
    for i, f in enumerate(features):
        x, y = (i % cols - (cols - 1) / 2) * 1.1, z - (i // cols) * 1.1
        bpy.ops.mesh.primitive_uv_sphere_add(radius=0.48, location=(x, 0, y), segments=64, ring_count=32)
        bpy.ops.object.shade_smooth()
        bpy.context.object.data.materials.append(f())


def stage():
    bpy.ops.mesh.primitive_plane_add(size=30, location=(0, 1.2, 0), rotation=(math.pi / 2, 0, 0))
    bpy.context.object.data.materials.append(principled('Backdrop', **{'Base Color': (0.4, 0.4, 0.4, 1)})[0])
    bpy.ops.object.light_add(type='AREA', location=(-2, -4, 3), rotation=(math.radians(55), 0, math.radians(-25)))
    bpy.context.object.data.size, bpy.context.object.data.energy = 3, 600
    s.world = bpy.data.worlds.new('Grey')
    s.world.node_tree.nodes['Background'].inputs['Color'].default_value = (0.2, 0.2, 0.2, 1)


if 'shaders' in stages:
    spheres(SHADERS, 5, 0.55)
    stage()
    bpy.ops.object.camera_add(location=(0, -8.5, 0), rotation=(math.pi / 2, 0, 0))
    s.camera = bpy.context.object
    s.camera.data.lens = 45
    s.render.resolution_x, s.render.resolution_y = 800, 400
    render(str(out_dir / 'gaps_shaders'), 16, 64)

# Voronoi: every feature and output on spheres (emission, so lighting doesn't matter).
clear()
VORONOI = [('F1', 'Distance'), ('F1', 'Color'), ('F1', 'Position'), ('F2', 'Distance'), ('SMOOTH_F1', 'Distance'),
           ('DISTANCE_TO_EDGE', 'Distance'), ('N_SPHERE_RADIUS', 'Radius'), ('F1', 'Distance', 'MANHATTAN'),
           ('F2', 'Color'), ('SMOOTH_F1', 'Color')]


def voronoi_material(feature, output, metric='EUCLIDEAN'):
    def f():
        m, nodes, links, out = material(f'Voronoi_{feature}_{output}')
        v = nodes.new('ShaderNodeTexVoronoi')
        v.feature, v.distance = feature, metric
        v.inputs['Scale'].default_value = 4
        emit(nodes, links, out, v.outputs[output])
        return m
    return f


if 'voronoi' in stages:
    spheres([voronoi_material(*v) for v in VORONOI], 5, 0.55)
    s.world = bpy.data.worlds.new('Black2')
    s.world.node_tree.nodes['Background'].inputs['Color'].default_value = (0, 0, 0, 1)
    bpy.ops.object.camera_add(location=(0, -8.5, 0), rotation=(math.pi / 2, 0, 0))
    s.camera = bpy.context.object
    s.camera.data.lens = 45
    s.render.resolution_x, s.render.resolution_y = 800, 400
    render(str(out_dir / 'gaps_voronoi'), 8, 16)

# Preetham sky, whole sphere of directions.
clear()
if 'sky' in stages:
    w = bpy.data.worlds.new('Preetham')
    sky = w.node_tree.nodes.new('ShaderNodeTexSky')
    sky.sky_type, sky.turbidity = 'PREETHAM', 3.0
    sky.sun_direction = (0.3, -0.6, 0.45)
    w.node_tree.links.new(sky.outputs[0], w.node_tree.nodes['Background'].inputs['Color'])
    s.world = w
    # A procedural world is a MeshLight dome, which renders black in a scene without geometry.
    bpy.ops.mesh.primitive_cube_add(size=0.01, location=(0, 0, -50))
    bpy.ops.object.camera_add(location=(0, 0, 0), rotation=(math.pi / 2, 0, 0))
    s.camera = bpy.context.object
    s.camera.data.type, s.camera.data.panorama_type = 'PANO', 'EQUIRECTANGULAR'
    s.render.resolution_x, s.render.resolution_y = 256, 128
    s.view_settings.exposure = -2
    render(str(out_dir / 'gaps_sky'), 4, 16)
    s.view_settings.exposure = 0
    a, c = pixels(str(out_dir / 'gaps_sky_moonray.png')), pixels(str(out_dir / 'gaps_sky_cycles.png'))
    sky_diff = sum(abs(x - y) for x, y in zip(a, c)) / len(a)
    lines.append(f"Preetham sky: mean |MoonRay - Cycles| of display values {sky_diff:.4f}")
    if sky_diff > 0.02:
        bad.append(lines[-1])

# Equidistant fisheye at 120 degrees (square image, where MoonRay and Cycles agree).
clear()
if 'fisheye' in stages:
    spheres(SHADERS[:5], 5, 0.0)
    stage()
    bpy.ops.object.camera_add(location=(0, -3.0, 0), rotation=(math.pi / 2, 0, 0))
    s.camera = bpy.context.object
    s.camera.data.type, s.camera.data.panorama_type = 'PANO', 'FISHEYE_EQUIDISTANT'
    s.camera.data.fisheye_fov = math.radians(120)
    s.render.resolution_x = s.render.resolution_y = 256
    render(str(out_dir / 'gaps_fisheye'), 8, 32)

(out_dir / 'gaps.txt').write_text('\n'.join(lines))
print('\n'.join(lines))
print('GAPS_DONE', len(bad), 'failing')
if bad:
    print('\n'.join(bad))
    sys.exit(1)
print('MOONRAY_TEST_OK')
