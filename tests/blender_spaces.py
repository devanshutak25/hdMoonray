# Coordinate-space parity, MoonRay vs Cycles: normals, positions, view vectors and normal maps seen from a camera far
# from the origin and turned (with roll), on a rotated object off the origin. MoonRay's render space is the camera's
# frame, Cycles' shader space is world space, so any translator path that mixes the two shows here.
#   blender.exe -b --factory-startup --python D:\hdMoonray\tests\blender_spaces.py -- <addon_parent> <out_dir> [case...]
# Every case renders one sphere that fills the frame (no silhouette), as EXR, and compares per pixel:
#   E:* emission cases: the value (vector * 0.5 + 0.5, or a float) as emission.
#   L:* lit cases: a white Diffuse BSDF under a sun with its Normal from a normal map / bump; MoonRay is scaled by the
#       Cycles/MoonRay ratio of the plain diffuse case (sun units differ), then compared.
# Writes <out_dir>/spaces.txt and spaces_<case>_{moonray,cycles}.png. Fails if a mean |MoonRay - Cycles| channel is over
# TOL (INFO cases, bump, are only reported).
import math
import sys
from pathlib import Path

import bpy
import mathutils

addon_parent, out_dir, *only = sys.argv[sys.argv.index('--') + 1:]
out_dir = Path(out_dir)
out_dir.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, addon_parent)
import moonray_hydra  # noqa: E402
moonray_hydra.register()

TOL = 0.02
s = bpy.context.scene
s.view_settings.view_transform = 'Standard'
s.cycles.use_denoising = False
for o in list(bpy.data.objects):
    bpy.data.objects.remove(o)

CENTER, RADIUS = mathutils.Vector((1.5, 2.0, 0.7)), 2.0
bpy.ops.mesh.primitive_uv_sphere_add(radius=RADIUS, location=CENTER, rotation=(0.5, 0.3, 1.1), segments=96,
                                     ring_count=48)
bpy.ops.object.shade_smooth()
sphere = bpy.context.object

# Camera far off the origin, looking at the sphere, rolled 25 degrees; the frame stays inside the sphere.
cam_loc = mathutils.Vector((7.0, -6.0, 4.5))
look = (CENTER - cam_loc).normalized()
rot = look.to_track_quat('-Z', 'Y') @ mathutils.Quaternion((0, 0, 1), math.radians(25))
bpy.ops.object.camera_add(location=cam_loc, rotation=rot.to_euler())
s.camera = bpy.context.object
half = 0.65 * math.asin(RADIUS / (CENTER - cam_loc).length) / math.sqrt(2)  # half-width, corners on the sphere
s.camera.data.sensor_fit, s.camera.data.sensor_width = 'HORIZONTAL', 36
s.camera.data.lens = 18 / math.tan(half)

# Sun from behind the camera, a little to the left: Cycles darkens bent normals where the light grazes the geometry
# (bump_shadowing_term), MoonRay doesn't; this keeps that term at 1.
sun_dir = (cam_loc - CENTER).normalized() + 0.2 * look.cross(mathutils.Vector((0, 0, 1))).normalized()
bpy.ops.object.light_add(type='SUN', rotation=sun_dir.to_track_quat('Z', 'Y').to_euler())
bpy.context.object.data.energy, bpy.context.object.data.angle = 3.0, math.radians(1)

w = bpy.data.worlds.new('Black')
w.node_tree.nodes['Background'].inputs['Color'].default_value = (0, 0, 0, 1)
s.world = w
s.render.resolution_x = s.render.resolution_y = 64
s.render.image_settings.file_format = 'OPEN_EXR'


def saved_image(name, size, fn):
    """A non-colour PNG from fn(u, v) -> (r, g, b), saved to out_dir (generated images don't export)."""
    img = bpy.data.images.new(name, size, size)
    img.colorspace_settings.name = 'Non-Color'
    img.pixels = [c for j in range(size) for i in range(size) for c in (*fn((i + 0.5) / size, (j + 0.5) / size), 1)]
    img.filepath_raw, img.file_format = str(out_dir / f'{name}.png'), 'PNG'
    img.save()
    return img


def _enc(n):
    n = mathutils.Vector(n).normalized()
    return tuple(0.5 + 0.5 * c for c in n)


# Mapped normals stay near the view direction (tilted up a little): normals facing away from the viewer get bent
# differently by each renderer (Cycles' ensure_valid_specular_reflection, MoonRay's adaptNormal).
bpy.context.view_layer.update()
N_WORLD = ((cam_loc - CENTER).normalized() + mathutils.Vector((0, 0, 0.25))).normalized()
N_OBJECT = (sphere.matrix_world.to_quaternion().inverted() @ N_WORLD).normalized()
T1 = N_OBJECT.orthogonal().normalized()
T2 = N_OBJECT.cross(T1)


def _obj_normal(u, v):
    return _enc(N_OBJECT + 0.15 * math.sin(u * 50) * T1 + 0.15 * math.cos(v * 25) * T2)


OBJ_NORMALS = saved_image('spaces_obj_normal', 256, _obj_normal)
TAN_NORMALS = saved_image('spaces_tan_normal', 256,
                          lambda u, v: _enc((0.6 * math.cos(u * 60), 0.3 * math.sin(v * 30), 1)))
CONST_W, CONST_O = _enc(N_WORLD), _enc(N_OBJECT)  # the same world normal, in world and object space


def material(name):
    m = bpy.data.materials.new(name)
    nt = m.node_tree
    nt.nodes.remove(nt.nodes['Principled BSDF'])
    return m, nt.nodes, nt.links, nt.nodes['Material Output']


def emit_vector(nodes, links, out, socket, scale=0.5, offset=0.5):
    ma = nodes.new('ShaderNodeVectorMath')
    ma.operation = 'MULTIPLY_ADD'
    ma.inputs[1].default_value = (scale,) * 3
    ma.inputs[2].default_value = (offset,) * 3
    links.new(socket, ma.inputs[0])
    emit_value(nodes, links, out, ma.outputs[0])


def emit_value(nodes, links, out, socket):
    em = nodes.new('ShaderNodeEmission')
    links.new(socket, em.inputs['Color'])
    links.new(em.outputs[0], out.inputs['Surface'])


def normal_map(nodes, links, space, color=None, image=None):
    nm = nodes.new('ShaderNodeNormalMap')
    nm.space = space
    if image is not None:
        tex = nodes.new('ShaderNodeTexImage')
        tex.image = image
        links.new(tex.outputs['Color'], nm.inputs['Color'])
    else:
        nm.inputs['Color'].default_value = (*color, 1)
    return nm


def bump(nodes, links, normal=None, strength=1.0):
    b = nodes.new('ShaderNodeBump')
    tex = nodes.new('ShaderNodeTexNoise')
    tex.inputs['Scale'].default_value = 3
    links.new(tex.outputs['Fac'], b.inputs['Height'])
    b.inputs['Distance'].default_value = 0.3
    b.inputs['Strength'].default_value = strength
    if normal is not None:
        links.new(normal, b.inputs['Normal'])
    return b


def geo(nodes, k):
    return nodes.new('ShaderNodeNewGeometry').outputs[k]


def texco(nodes, k):
    return nodes.new('ShaderNodeTexCoord').outputs[k]


# Emission cases: name -> socket builder (nodes, links) returning (socket, is_vector, scale, offset)
def _fresnel_with(nodes, links, normal):
    f = nodes.new('ShaderNodeFresnel')
    f.inputs['IOR'].default_value = 1.45
    if normal is not None:
        links.new(normal, f.inputs['Normal'])
    return f.outputs[0]


def _layer(nodes, links, out_name, normal):
    lw = nodes.new('ShaderNodeLayerWeight')
    lw.inputs['Blend'].default_value = 0.3
    if normal is not None:
        links.new(normal, lw.inputs['Normal'])
    return lw.outputs[out_name]


def _normal_dot(nodes, links):
    n = nodes.new('ShaderNodeNormal')
    n.outputs['Normal'].default_value = (0.3, -0.5, 0.81)
    links.new(geo(nodes, 'Normal'), n.inputs['Normal'])
    return n.outputs['Dot']


def _vt(nodes, links, src, dst):
    vt = nodes.new('ShaderNodeVectorTransform')
    vt.vector_type, vt.convert_from, vt.convert_to = 'NORMAL', src, dst
    links.new(geo(nodes, 'Normal'), vt.inputs['Vector'])
    return vt.outputs[0]


EMISSION = {
    'E:GeometryNormal': lambda n, l: (geo(n, 'Normal'), True),
    'E:GeometryTrueNormal': lambda n, l: (geo(n, 'True Normal'), True),
    'E:GeometryIncoming': lambda n, l: (geo(n, 'Incoming'), True),
    'E:GeometryPosition': lambda n, l: (geo(n, 'Position'), 'pos'),
    'E:TexCoordNormal': lambda n, l: (texco(n, 'Normal'), True),
    'E:TexCoordObject': lambda n, l: (texco(n, 'Object'), 'pos'),
    'E:TexCoordReflection': lambda n, l: (texco(n, 'Reflection'), True),
    'E:Fresnel': lambda n, l: (_fresnel_with(n, l, None), False),
    'E:FresnelGeometryNormal': lambda n, l: (_fresnel_with(n, l, geo(n, 'Normal')), False),
    'E:FresnelWorldNormalMap': lambda n, l: (_fresnel_with(
        n, l, normal_map(n, l, 'WORLD', image=OBJ_NORMALS).outputs[0]), False),
    'E:LayerWeightFacing': lambda n, l: (_layer(n, l, 'Facing', None), False),
    'E:LayerWeightFresnelNormal': lambda n, l: (_layer(n, l, 'Fresnel', geo(n, 'Normal')), False),
    'E:NormalNodeDot': lambda n, l: (_normal_dot(n, l), False),
    'E:VectorTransformWorldObject': lambda n, l: (_vt(n, l, 'WORLD', 'OBJECT'), True),
    'E:VectorTransformObjectWorld': lambda n, l: (_vt(n, l, 'OBJECT', 'WORLD'), True),
    'E:NormalMapWorldConst': lambda n, l: (normal_map(n, l, 'WORLD', CONST_W).outputs[0], True),
    'E:NormalMapObjectConst': lambda n, l: (normal_map(n, l, 'OBJECT', CONST_O).outputs[0], True),
    'E:NormalMapObjectImage': lambda n, l: (normal_map(n, l, 'OBJECT', image=OBJ_NORMALS).outputs[0], True),
    'E:NormalMapTangentImage': lambda n, l: (normal_map(n, l, 'TANGENT', image=TAN_NORMALS).outputs[0], True),
    'E:Bump': lambda n, l: (bump(n, l).outputs[0], True),
    'E:BumpHalfStrength': lambda n, l: (bump(n, l, strength=0.5).outputs[0], True),
    'E:Tangent': lambda n, l: (geo(n, 'Tangent'), True),
}
# Lit cases: name -> Normal socket builder (None: plain diffuse, the brightness reference).
LIT = {
    'L:Plain': lambda n, l: None,
    'L:GeometryNormal': lambda n, l: geo(n, 'Normal'),
    'L:NormalMapWorldConst': lambda n, l: normal_map(n, l, 'WORLD', CONST_W).outputs[0],
    'L:NormalMapObjectConst': lambda n, l: normal_map(n, l, 'OBJECT', CONST_O).outputs[0],
    'L:NormalMapObjectImage': lambda n, l: normal_map(n, l, 'OBJECT', image=OBJ_NORMALS).outputs[0],
    'L:NormalMapTangentImage': lambda n, l: normal_map(n, l, 'TANGENT', image=TAN_NORMALS).outputs[0],
    'L:Bump': lambda n, l: bump(n, l).outputs[0],
    'L:BumpHalfStrength': lambda n, l: bump(n, l, strength=0.5).outputs[0],
    'L:BumpOnObjectNormalMap': lambda n, l: bump(n, l, normal_map(n, l, 'OBJECT', image=OBJ_NORMALS).outputs[0],
                                                 strength=0.5).outputs[0],
}
# Bump differentials (MoonRay's offset shading states vs Cycles' dP) differ a little: reported, not failed.
INFO = {'E:Bump', 'E:BumpHalfStrength', 'L:Bump', 'L:BumpHalfStrength', 'L:BumpOnObjectNormalMap'}


def build(name):
    m, nodes, links, out = material(name)
    if name in EMISSION:
        sock, kind = EMISSION[name](nodes, links)
        if kind == 'pos':
            emit_vector(nodes, links, out, sock, 0.1, 0.5)
        elif kind:
            emit_vector(nodes, links, out, sock)
        else:
            emit_value(nodes, links, out, sock)
    else:
        d = nodes.new('ShaderNodeBsdfDiffuse')
        d.inputs['Color'].default_value = (0.8, 0.8, 0.8, 1)
        nrm = LIT[name](nodes, links)
        if nrm is not None:
            links.new(nrm, d.inputs['Normal'])
        links.new(d.outputs[0], out.inputs['Surface'])
    return m


def pixels(f):
    img = bpy.data.images.load(f, check_existing=False)
    px = img.pixels[:]
    s.render.image_settings.file_format = 'PNG'
    img.save_render(f[:-4] + '.png', scene=s)
    s.render.image_settings.file_format = 'OPEN_EXR'
    bpy.data.images.remove(img)
    return [px[i:i + 3] for i in range(0, len(px), 4)]


def render(name, lit):
    s.moonray.denoise = False
    s.moonray.pixel_samples, s.cycles.samples = (16, 64) if lit else (4, 4)
    tag = name.replace(':', '_')
    files = []
    for eng, e in (('HYDRA_MOONRAY', 'moonray'), ('CYCLES', 'cycles')):
        s.render.engine = eng
        s.render.filepath = str(out_dir / f'spaces_{tag}_{e}.exr')
        bpy.ops.render.render(write_still=True)
        files.append(pixels(s.render.filepath))
    return files


lines, bad, scale = [], [], None
for name in [*EMISSION, *LIT]:
    if only and name not in only and name != 'L:Plain':
        continue
    sphere.data.materials.clear()
    sphere.data.materials.append(build(name))
    a, c = render(name, name in LIT)
    if name == 'L:Plain':
        scale = sum(map(sum, c)) / max(sum(map(sum, a)), 1e-9)
    k = scale if name in LIT else 1.0
    diff = [sum(abs(x[i] * k - y[i]) for x, y in zip(a, c)) / len(a) for i in range(3)]
    mean = [sum(y[i] for y in c) / len(c) for i in range(3)]
    line = (f"{name:<28} mean |MoonRay - Cycles| {' '.join(f'{d:.4f}' for d in diff)}   Cycles mean "
            f"{' '.join(f'{x:.3f}' for x in mean)}" + (f"   (MoonRay x {k:.3f})" if name in LIT else "") +
            ("   [info]" if name in INFO else ""))
    print(line)
    lines.append(line)
    if max(diff) > TOL and name not in INFO:
        bad.append(line)

(out_dir / 'spaces.txt').write_text('\n'.join(lines))
print('\n'.join(lines))
print('SPACES_DONE', len(bad), 'failing')
if bad:
    print('\n'.join(bad))
    sys.exit(1)
print('MOONRAY_TEST_OK')
