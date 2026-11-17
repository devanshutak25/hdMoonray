# Gallery of every MoonRay material node (plus BaseVolume): one labelled sample each, in rows of Surface, Layering
# and Hair materials, rendered with MoonRay and saved for opening in Blender:
#   blender.exe -b --factory-startup --python D:\hdMoonray\tests\blender_material_gallery.py -- <addon_parent> <out_dir>
# Writes <out_dir>/material_gallery.png and material_gallery.blend. Fails if a material node has no sample.
import math
import sys
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector

addon_parent, out_dir = sys.argv[sys.argv.index('--') + 1:][:2]
out_dir = Path(out_dir)
out_dir.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, addon_parent)
import moonray_hydra  # noqa: E402
moonray_hydra.register()
from moonray_hydra import nodes as mrnodes  # noqa: E402

scene = bpy.context.scene
scene.render.engine = 'HYDRA_MOONRAY'
bpy.ops.object.select_all(action='SELECT')
bpy.ops.object.delete()

RED, GOLD, BLUE, BROWN, BLOND = (0.7, 0.08, 0.05), (1.0, 0.71, 0.29), (0.1, 0.25, 0.7), (0.25, 0.1, 0.04), (0.8, 0.6, 0.3)
used = set()


def mr(nt, cls, x=0, y=0, **values):
    """A MoonRay node: values go to sockets (by MoonRay attribute name) or node properties."""
    n = nt.nodes.new('MoonRay' + cls)
    n.location = (x, y)
    used.add(cls)
    s = n.sockets()
    for k, v in values.items():
        if k in s:
            n_comp = len(s[k].default_value) if hasattr(s[k].default_value, '__len__') else 0
            s[k].default_value = (*v, 1.0)[:n_comp] if isinstance(v, tuple) else v
        else:
            assert hasattr(n, 'mr_' + k), f"{cls} has no attribute {k}"
            setattr(n, 'mr_' + k, v)
    return n


def link(nt, src, dst, attr):
    nt.links.new(src.outputs[0], dst.sockets()[attr])


def material(name, build, terminal='Surface'):
    """A material whose node tree build(nt) makes; build returns the node feeding the output."""
    m = bpy.data.materials.new(name)
    nt = m.node_tree
    nt.nodes.remove(nt.nodes['Principled BSDF'])
    out = nt.nodes['Material Output']
    out.location = (400, 0)
    nt.links.new(build(nt).outputs[0], out.inputs[terminal])
    return m


def base(nt, color=RED, x=-300, y=0, **kw):
    return mr(nt, 'DwaBaseMaterial', x, y, albedo=color, roughness=0.35, **kw)


def metal(nt, x=-300, y=-300):
    return mr(nt, 'DwaMetalMaterial', x, y, metallic_color=GOLD, roughness=0.25)


def hair_v3(nt, color=BROWN, x=-300, y=0):
    return mr(nt, 'HairMaterial_v3', x, y, hair_color=color)


def hair_diffuse(nt, color=BLOND, x=-300, y=-300):
    return mr(nt, 'HairDiffuseMaterial', x, y, hair_color=color)


def mix_of(cls, a_attr, b_attr, a, b, **values):
    def build(nt):
        n = mr(nt, cls, 0, 0, **values)
        link(nt, a(nt), n, a_attr)
        link(nt, b(nt), n, b_attr)
        return n
    return build


def single(cls, **values):
    return lambda nt: mr(nt, cls, **values)


def wrap(cls, attr, inner, **values):
    def build(nt):
        n = mr(nt, cls, 0, 0, **values)
        link(nt, inner(nt), n, attr)
        return n
    return build


def layer_build(nt):
    n = mr(nt, 'DwaLayerMaterial')
    link(nt, metal(nt), n, 'material_A')
    link(nt, base(nt, BLUE), n, 'material_B')
    link(nt, mr(nt, 'CheckerboardMap', -300, 300, num_u_tiles=6, num_v_tiles=3), n, 'mask')
    return n


def ray_switch_build(nt):
    n = mr(nt, 'RaySwitchMaterial')
    link(nt, metal(nt), n, 'default_material')
    link(nt, base(nt), n, 'camera_ray_material')
    return n


SURFACES = [
    ("DwaBaseMaterial", lambda nt: base(nt, x=0, show_clearcoat=True, clearcoat=1.0)),
    ("DwaMetalMaterial", lambda nt: metal(nt, 0, 0)),
    ("DwaRefractiveMaterial", single('DwaRefractiveMaterial', transmission_color=(0.6, 0.9, 1.0), roughness=0.0)),
    ("DwaSolidDielectricMaterial", single('DwaSolidDielectricMaterial', albedo=(0.2, 0.6, 0.2), roughness=0.1)),
    ("DwaSkinMaterial", single('DwaSkinMaterial', albedo=(0.85, 0.55, 0.45), scattering_radius=0.2)),
    ("DwaFabricMaterial", single('DwaFabricMaterial', warp_color=(0.6, 0.1, 0.4), weft_color=(0.2, 0.1, 0.6))),
    ("DwaVelvetMaterial_v2", single('DwaVelvetMaterial_v2', albedo=(0.4, 0.02, 0.1))),
    ("DwaToonMaterial", single('DwaToonMaterial', albedo=(0.95, 0.5, 0.1))),
    ("DwaEmissiveMaterial", single('DwaEmissiveMaterial', emission=(4.0, 1.6, 0.5))),
    ("UsdPreviewSurface", single('UsdPreviewSurface', diffuseColor=BLUE, roughness=0.3, clearcoat=1.0)),
]
LAYERING = [
    ("DwaMixMaterial", mix_of('DwaMixMaterial', 'material0', 'material1', base, metal, mix=0.5)),
    ("DwaLayerMaterial", layer_build),
    ("DwaAdjustMaterial", wrap('DwaAdjustMaterial', 'input_material', lambda nt: base(nt, show_clearcoat=True,
                                                                                      clearcoat=1.0),
                               disable_specular=True, disable_clearcoat=True)),
    ("DwaColorCorrectMaterial", wrap('DwaColorCorrectMaterial', 'input_material', base, hue_shift=0.33)),
    ("DwaSwitchMaterial", mix_of('DwaSwitchMaterial', 'material0', 'material1', base, metal, choice=1)),
    ("SwitchMaterial", mix_of('SwitchMaterial', 'material0', 'material1', base, metal, choice=1)),
    ("DwaTwoSidedMaterial", mix_of('DwaTwoSidedMaterial', 'front_material', 'back_material', base,
                                   lambda nt: base(nt, BLUE, y=-300))),
    ("RaySwitchMaterial", ray_switch_build),
]
HAIR = [
    ("HairMaterial_v3", lambda nt: hair_v3(nt, x=0)),
    ("HairDiffuseMaterial", lambda nt: hair_diffuse(nt, x=0, y=0)),
    ("HairToonMaterial", single('HairToonMaterial', hair_color=(0.1, 0.3, 0.8))),
    ("HairLayerMaterial", mix_of('HairLayerMaterial', 'hair_material_A', 'hair_material_B', hair_v3, hair_diffuse,
                                 mask=0.5)),
    ("HairColorCorrectMaterial", wrap('HairColorCorrectMaterial', 'input_hair_material', hair_v3, hue_shift=0.5)),
]


def sphere(loc, r=0.4, open_top=False):
    bpy.ops.mesh.primitive_uv_sphere_add(radius=r, location=loc, segments=48, ring_count=24)
    bpy.ops.object.shade_smooth()
    ob = bpy.context.object
    if open_top:  # shows the inside, for the two-sided material
        bm = bmesh.new()
        bm.from_mesh(ob.data)
        bmesh.ops.delete(bm, geom=[v for v in bm.verts if v.co.z > 0.15], context='VERTS')
        bm.to_mesh(ob.data)
        bm.free()
    return ob


def hair_ball(loc, m, r=0.3, count=2500, points=6, length=0.35):
    """A scalp sphere covered in strands (a Curves object) that use material m."""
    scalp = sphere(loc, r)
    scalp.data.materials.append(bpy.data.materials.get('Scalp') or material('Scalp', lambda nt: base(nt, BROWN, x=0)))
    curves = bpy.data.hair_curves.new('Hair')
    curves.add_curves([points] * count)
    golden = math.pi * (3 - math.sqrt(5))
    co = []
    for i in range(count):
        z = 1 - 2 * (i + 0.5) / count
        rr, a = math.sqrt(1 - z * z), golden * i
        d = (rr * math.cos(a), rr * math.sin(a), z)
        for j in range(points):
            t = j / (points - 1) * length
            co += [d[0] * (r + t), d[1] * (r + t), d[2] * (r + t) - 0.6 * t * t]  # droop
    curves.position_data.foreach_set('vector', co)
    radius = curves.attributes.get('radius') or curves.attributes.new('radius', 'FLOAT', 'POINT')
    radius.data.foreach_set('value', [0.004] * (count * points))
    curves.materials.append(m)
    ob = bpy.data.objects.new('Hair', curves)
    ob.location = loc
    scene.collection.objects.link(ob)
    return ob


def label(text, loc):
    font = bpy.data.curves.new('Label', 'FONT')
    font.body, font.size, font.align_x = text, 0.1, 'CENTER'
    ob = bpy.data.objects.new('Label ' + text, font)
    ob.location, ob.rotation_euler = loc, (math.radians(CAMERA_TILT), 0, 0)  # faces the camera
    scene.collection.objects.link(ob)
    ob.data.materials.append(bpy.data.materials.get('LabelInk') or material(
        'LabelInk', lambda nt: mr(nt, 'DwaEmissiveMaterial', emission=(0.9, 0.9, 0.9))))


SPACING, ROWS = 1.05, 1.8
CAMERA_TILT = 53
for row, (items, y) in enumerate(((SURFACES, 0.0), (LAYERING, ROWS), (HAIR, 2 * ROWS))):
    x0 = -(len(items) - 1) * SPACING / 2
    for i, (cls, build) in enumerate(items):
        x = x0 + i * SPACING
        if items is HAIR:
            hair_ball((x, y, 0.45), material(cls, build))
        else:
            ob = sphere((x, y, 0.4), open_top=cls == 'DwaTwoSidedMaterial')
            ob.data.materials.append(material(cls, build))
        label(cls, (x, y, 1.2) if items is HAIR else (x, y - 0.55, 0.02))  # hair: above, the row in front hides the floor

# BaseVolume: a cube of orange fog at the end of the hair row.
vol = material('BaseVolume', single('BaseVolume', diffuse_color=(1.0, 0.5, 0.2), attenuation_intensity=2.0),
               terminal='Volume')
bpy.ops.mesh.primitive_cube_add(size=0.7, location=((len(HAIR) + 1) * SPACING / 2 + 0.3, 2 * ROWS, 0.36))
bpy.context.object.data.materials.append(vol)
label('BaseVolume', ((len(HAIR) + 1) * SPACING / 2 + 0.3, 2 * ROWS, 1.2))

missing = {c.CLASS for c in mrnodes.NODE_CLASSES if c.KIND == 'material'} - used
assert not missing, f"no sample for {sorted(missing)}"

# Floor, lights, world, camera.
bpy.ops.mesh.primitive_plane_add(size=30)
bpy.context.object.data.materials.append(material('Floor', lambda nt: base(nt, (0.18, 0.18, 0.18), x=0)))
for loc, energy, size in (((-4, -4, 6), 700, 4), ((7, -5, 4), 250, 3)):  # key and fill, out of frame
    rot = (Vector((0, ROWS, 0)) - Vector(loc)).to_track_quat('-Z', 'Y').to_euler()
    bpy.ops.object.light_add(type='AREA', location=loc, rotation=rot)
    bpy.context.object.data.energy, bpy.context.object.data.size = energy, size
w = bpy.data.worlds.new('Gallery')
scene.world = w
w.node_tree.nodes['Background'].inputs['Color'].default_value = (0.3, 0.33, 0.4, 1)
w.node_tree.nodes['Background'].inputs['Strength'].default_value = 0.3
bpy.ops.object.camera_add(location=(0, -7.6, 7.2), rotation=(math.radians(CAMERA_TILT), 0, 0))
scene.camera = bpy.context.object
scene.camera.data.lens = 31

scene.render.resolution_x, scene.render.resolution_y = 1600, 900
scene.moonray.pixel_samples = 8
scene.render.filepath = str(out_dir / 'material_gallery.png')
bpy.ops.render.render(write_still=True)
bpy.ops.wm.save_as_mainfile(filepath=str(out_dir / 'material_gallery.blend'))
print('MOONRAY_TEST_OK', out_dir / 'material_gallery.png')
