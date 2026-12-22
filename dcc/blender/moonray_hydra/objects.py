# Per-object and per-light data Blender's Hydra export leaves out, sent as overrides (host.py; see GeometryMixin.cc and
# Light.cc):
# - ray visibility, light and shadow linking, light filters and textures, MoonRay geometry settings;
# - attributes materials read (colour attributes, UV maps, any named attribute, object info);
# - the original polygons of meshes MoonRay subdivides (Hydra gets triangles), with creases;
# - the transforms and points at shutter close: Hydra gets a single time sample, at shutter open.
# Large arrays go through temporary files of raw floats/ints.
import functools
import itertools
import math
import shutil
import tempfile
import weakref
from typing import NamedTuple

import bpy
import numpy as np

from . import export, images, passes

MESH_TYPES = {'MESH', 'SURFACE', 'FONT', 'CURVE', 'META'}  # exported as meshes, one prim per material slot
GEOMETRY_TYPES = MESH_TYPES | {'CURVES', 'VOLUME'}


def matrix(m):
    """A Blender matrix as 16 numbers, the way USD and MoonRay store it (row vectors)."""
    return [m[r][c] for c in range(4) for r in range(4)]


def tagged(group):
    """For property groups on IDs: makes Blender copy the ID again (the evaluated one, which renders read and animation
    changes) when Python assigns a property. It does so for properties with an update callback, whatever that does."""
    for p in group.__annotations__.values():
        if p.function is not bpy.props.CollectionProperty:
            p.keywords.setdefault('update', lambda self, context: None)
    return group


def _custom(block):
    """The copy of an evaluated ID to read custom properties from, which have no callback (see tagged): animation only
    reaches the evaluated copy; an assignment in Python only the original."""
    return block if block.animation_data else block.original


# --- mesh layout ---------------------------------------------------------------------------------------------

class SubMesh:
    """One mesh prim: which vertices, face corners and faces of the Blender mesh it holds, in the prim's order."""

    def __init__(self, verts, corners, faces, corner_faces):
        self.verts, self.corners, self.faces, self.corner_faces = verts, corners, faces, corner_faces


def _get(coll, attr, dtype, width=1):
    out = np.empty(len(coll) * width, dtype)
    coll.foreach_get(attr, out)
    return out.reshape(-1, width) if width > 1 else out


def submesh_slots(mesh, slots):
    """(material slot of each prim, prim index of each face) in Blender's Hydra export of a mesh with that many slots
    (io/usd/hydra/mesh.cc, build_submeshes): one prim per slot that has faces, in order; faces of slots that don't
    exist go to the nearest one."""
    return np.unique(np.clip(_get(mesh.polygons, 'material_index', np.int32), 0, max(slots - 1, 0)),
                     return_inverse=True)


def submeshes(mesh, slots, polygons):
    """The prims of a mesh (submesh_slots), with only the vertices they use, numbered by first use; all vertices in
    order if one prim uses them all. Triangles as exported, or whole polygons (polygons=True) for data that replaces
    the topology."""
    if not len(mesh.polygons):
        return []
    corner_verts = _get(mesh.loops, 'vertex_index', np.int32)
    used_slots, prims = submesh_slots(mesh, slots)
    if polygons:
        totals = _get(mesh.polygons, 'loop_total', np.int32)
        faces = np.arange(len(totals))
        corners, corner_faces = np.arange(len(corner_verts)), np.repeat(faces, totals)
    else:
        tris = mesh.loop_triangles
        corners = _get(tris, 'loops', np.int32, 3).ravel()
        faces = _get(tris, 'polygon_index', np.int32)
        corner_faces = np.repeat(faces, 3)
    out = []
    for i in range(len(used_slots)):
        pick = prims[corner_faces] == i
        c = corners[pick]
        used, first = np.unique(corner_verts[c], return_index=True)
        if pick.all() and len(used) == len(mesh.vertices):
            verts = np.arange(len(mesh.vertices))
        else:
            verts = used[np.argsort(first)]
        out.append(SubMesh(verts, c, faces[prims[faces] == i], corner_faces[pick]))
    return out


# --- attributes ----------------------------------------------------------------------------------------------

_FIELDS = {'FLOAT': ('value', 1), 'INT': ('value', 1), 'INT8': ('value', 1), 'BOOLEAN': ('value', 1),
           'FLOAT2': ('vector', 2), 'FLOAT_VECTOR': ('vector', 3), 'FLOAT_COLOR': ('color', 4),
           'BYTE_COLOR': ('color', 4), 'FLOAT4X4': None, 'QUATERNION': ('value', 4)}
WIDTH = {'color': 3, 'vec3': 3, 'vec2': 2, 'float': 1}


def _values(attr):
    """A Blender attribute as floats, one row per element; None for types shaders can't read."""
    field = _FIELDS.get(attr.data_type)
    if field is None:
        return None
    name, width = field
    dtype = bool if attr.data_type == 'BOOLEAN' else np.float32
    return _get(attr.data, name, dtype, width).reshape(-1, width).astype(np.float32)


def _convert(v, kind):
    """Cycles' conversions: a float fills every channel, missing channels are 0, a colour's 4th is its alpha."""
    if kind == 'alpha':
        return v[:, 3:4] if v.shape[1] == 4 else np.ones((len(v), 1), np.float32)
    width = WIDTH[kind]
    if width == 1:
        return v if v.shape[1] == 1 else v[:, :3].mean(axis=1, keepdims=True)
    if v.shape[1] == 1:
        return np.repeat(v, width, axis=1)
    return v[:, :width] if v.shape[1] >= width else np.pad(v, ((0, 0), (0, width - v.shape[1])))


def _path_value(owners, name):
    """Cycles' object and view layer attribute lookup: a custom property, else an RNA path, on the first owner."""
    for o in owners:
        for get in (lambda: o[name], lambda: o.path_resolve(name)):
            try:
                v = get()
                v = [float(x) for x in v] if hasattr(v, '__len__') else [float(v)]
                return np.array(v[:4], np.float32).reshape(1, -1)
            except (KeyError, ValueError, TypeError, AttributeError):
                continue
    return None


class Store:
    """Temporary files for arrays, and the geometry settings they belong to, kept until the object changes."""

    def __init__(self):
        self.count = itertools.count()
        self.cache = {}  # object address -> (key, {submesh index: override})

    @functools.cached_property
    def dir(self):  # on first use: Blender also makes engines that never render
        path = tempfile.mkdtemp(prefix='moonray_')
        weakref.finalize(self, shutil.rmtree, path, True)
        return path

    def file(self, array, dtype=np.float32):
        path = f'{self.dir}/{next(self.count)}.bin'
        np.ascontiguousarray(array, dtype).tofile(path)
        return {'file': path.replace('\\', '/')}


# --- geometry ------------------------------------------------------------------------------------------------

def _primvar(name, kind):
    return {'name': export.alpha_name(name), 'type': 'float'} if kind == 'alpha' else {'name': name, 'type': kind}


def _primvars(store, geometry, wanted, sub):
    """Primvars of one prim (sub: a SubMesh, None for curves)."""
    out = []
    for name, kind in wanted:
        if ':' in name and name.split(':')[0] in ('object', 'layer'):
            continue  # constants, the same for every prim
        source = geometry.attributes.default_color_name if name == export.ACTIVE_COLOR else name
        attr = geometry.attributes.get(source) if source else None
        values = _values(attr) if attr is not None else None
        if values is None or not len(values):
            continue
        values, rate = _convert(values, kind), 'face_varying'
        if sub is None:
            rate = {'POINT': 'vertex', 'CURVE': 'uniform'}.get(attr.domain)
            if rate is None:
                continue
        elif attr.domain == 'CORNER':
            values = values[sub.corners]
        elif attr.domain == 'POINT':
            values = values[_get(geometry.loops, 'vertex_index', np.int32)[sub.corners]]
        elif attr.domain == 'FACE':
            values = values[sub.corner_faces]
        else:
            continue
        out.append({**_primvar(name, kind), 'rate': rate, **store.file(values)})
    return out


def _constants(ob, depsgraph, wanted):
    out = []
    for name, kind in wanted:
        scope, _, path = name.partition(':')
        if scope not in ('object', 'layer') or not path:
            continue
        owners = ob, ob.data
        if scope == 'layer':
            scene, world = depsgraph.scene_eval, depsgraph.scene_eval.world
            owners = (depsgraph.view_layer_eval if scene.animation_data else depsgraph.view_layer, _custom(scene),
                      world and _custom(world))
        v = _path_value([o for o in owners if o is not None], path)
        if v is not None:
            out.append({**_primvar(name, kind), 'rate': 'constant', 'value': [float(x) for x in _convert(v, kind)[0]]})
    return out


def _subdivision(store, mesh, sub):
    """Polygons, UVs and creases of one prim, replacing the triangles Hydra has."""
    index = np.full(len(mesh.vertices), -1, np.int32)
    index[sub.verts] = np.arange(len(sub.verts))
    corner_verts = _get(mesh.loops, 'vertex_index', np.int32)
    arrays = {'vertex_list_0': store.file(_get(mesh.vertices, 'co', np.float32, 3)[sub.verts]),
              'face_vertex_count': store.file(_get(mesh.polygons, 'loop_total', np.int32)[sub.faces], np.int32),
              'vertices_by_index': store.file(index[corner_verts[sub.corners]], np.int32),
              'normal_list': None}
    uv = mesh.uv_layers.active
    if uv is not None and len(uv.uv):
        arrays['uv_list'] = store.file(_get(uv.uv, 'vector', np.float32, 2)[sub.corners])
    crease = mesh.attributes.get('crease_edge')
    if crease is not None and len(crease.data):
        sharp = _get(crease.data, 'value', np.float32)
        edges = index[_get(mesh.edges, 'vertices', np.int32, 2)]
        keep = (sharp > 0) & (edges >= 0).all(axis=1)
        if keep.any():
            arrays['subd_crease_indices'] = store.file(edges[keep], np.int32)
            # OpenSubdiv's sharpness runs to 10 (infinitely sharp); Blender maps its 0-1 crease quadratically.
            arrays['subd_crease_sharpnesses'] = store.file(sharp[keep] ** 2 * 10)
    return arrays


def _points(ob):
    """Object-space points of a mesh or curves object at the depsgraph's current frame."""
    data = ob.data
    if ob.type == 'MESH':
        return _get(data.vertices, 'co', np.float32, 3)
    position = data.attributes.get('position')
    return _get(position.data, 'vector', np.float32, 3) if position is not None else None


def _geometry(store, ob, wanted, closed):
    """{submesh index, None for curves: override} of an object's geometry: primvars, subdivision, points at shutter
    close."""
    s, out = ob.moonray, {}
    varying = {w for w in wanted if not w[0].startswith(('object:', 'layer:'))}
    if ob.type == 'CURVES':
        o = out.setdefault(None, {})
        o['primvars'] = _primvars(store, ob.data, varying, None)
        if closed is not None and len(closed) == len(ob.data.points):
            o['arrays'] = {'vertex_list_1': store.file(closed)}
        return out
    subdivide = s.subdivision != 'NONE'
    if ob.type not in MESH_TYPES or not (varying or subdivide or closed is not None):
        return out
    mesh = ob.to_mesh()
    if mesh is None:
        return out
    try:
        if closed is not None and len(closed) != len(mesh.vertices):
            print(f"MoonRay: '{ob.name}' changes topology during the shutter: no deformation blur")
            closed = None
        for i, sub in enumerate(submeshes(mesh, len(ob.material_slots), subdivide)):
            o = out.setdefault(i, {})
            o['primvars'] = _primvars(store, mesh, varying, sub)
            arrays = _subdivision(store, mesh, sub) if subdivide else {}
            if closed is not None:
                arrays['vertex_list_1'] = store.file(closed[sub.verts])
            if arrays:
                o['arrays'] = arrays
    finally:
        ob.to_mesh_clear()
    return out


def _visibility(ob):
    """Blender's ray visibility as MoonRay's per-lobe flags (shared by geometry and lights)."""
    return {'visible_diffuse_reflection': ob.visible_diffuse, 'visible_diffuse_transmission': ob.visible_diffuse,
            'visible_glossy_reflection': ob.visible_glossy, 'visible_mirror_reflection': ob.visible_glossy,
            'visible_glossy_transmission': ob.visible_transmission,
            'visible_mirror_transmission': ob.visible_transmission}


def _object_params(ob):
    s = ob.moonray
    params = {**_visibility(ob), 'visible_in_camera': ob.visible_camera, 'visible_shadow': ob.visible_shadow,
              'visible_volume': ob.visible_volume_scatter, 'ray_epsilon': s.ray_epsilon,
              'shadow_ray_epsilon': s.shadow_ray_epsilon}
    if ob.type in MESH_TYPES and s.subdivision != 'NONE':
        params.update(is_subd=True, subd_scheme=1 if s.subdivision == 'CATMULL_CLARK' else 0,
                      mesh_resolution=s.subdivision_resolution, adaptive_error=s.adaptive_error)
    if ob.type == 'CURVES' or ob.particle_systems:
        params.update(curves_subtype=int(s.curve_shape), tessellation_rate=s.curve_tessellation)
    return params


# --- light linking -------------------------------------------------------------------------------------------

def _linked(collection):
    """Test for the (original) objects a light linking collection covers: the included ones, or without any
    inclusion everything but the excluded ones."""
    include, exclude = set(), set()
    for member, ob in zip(collection.collection_objects, collection.objects):
        (include if member.light_linking.link_state == 'INCLUDE' else exclude).add(ob)
    for member, child in zip(collection.collection_children, collection.children):
        (include if member.light_linking.link_state == 'INCLUDE' else exclude).update(child.all_objects)
    return lambda ob: ob not in exclude and (not include or ob in include)


def light_links(objects):
    """({light: {"lightLink", "shadowLink"}}, [(category, test)]) for the lights that don't reach every object."""
    links, tests = {}, []
    for ob in objects:
        if ob.type != 'LIGHT':
            continue
        linking, link = ob.original.light_linking, {}
        for key, collection in (('lightLink', linking.receiver_collection), ('shadowLink', linking.blocker_collection)):
            if collection is not None:
                link[key] = f'{key}_{ob.as_pointer():X}'
                tests.append((link[key], _linked(collection)))
        if not ob.data.use_shadow:
            link['shadowLink'] = 'none'  # nobody is in it
        links[ob.as_pointer()] = link
    return links, tests


# --- lights --------------------------------------------------------------------------------------------------

_warned = set()


def _warn_once(message):
    if message not in _warned:
        _warned.add(message)
        print(f'MoonRay: {message}')


def _filter(ob, f, depsgraph):
    """A light filter's JSON, or None if it isn't complete."""
    target = f.target.evaluated_get(depsgraph) if f.target else ob
    if f.type == 'INTENSITY':
        return {'type': 'IntensityLightFilter',
                'params': {'intensity': f.intensity, 'exposure': f.exposure, 'color': list(f.color),
                           'invert': f.invert, 'light_path_selection': int(f.light_paths)}}
    if f.type == 'DECAY':
        return {'type': 'DecayLightFilter',
                'params': {'falloff_near': f.use_near, 'near_start': f.near_start, 'near_end': f.near_end,
                           'falloff_far': f.use_far, 'far_start': f.far_start, 'far_end': f.far_end}}
    if f.type == 'COLOR_RAMP':
        return {'type': 'ColorRampLightFilter',
                'params': {'begin_distance': f.near_start, 'end_distance': f.far_end, 'density': f.density,
                           'colors': {'t': 'vec3[]', 'v': [list(f.color), list(f.color_far)]},
                           'distances': {'t': 'float[]', 'v': [0.0, 1.0]},
                           'interpolation_types': {'t': 'int[]', 'v': [1, 1]}}}
    if f.type == 'BARN_DOOR':
        return {'type': 'BarnDoorLightFilter',
                'params': {'projector_width': f.width, 'projector_height': f.height, 'rotation': math.degrees(f.rotation),
                           'radius': f.radius, 'edge': f.edge, 'density': f.density, 'invert': f.invert,
                           'color': list(f.color)}}
    if f.type == 'BLOCKER':
        if not f.target:
            return None
        return {'type': 'RodLightFilter', 'xform': matrix(target.matrix_world),
                'params': {'width': f.width, 'height': f.height, 'depth': f.depth, 'radius': f.radius, 'edge': f.edge,
                           'color': list(f.color), 'density': f.density, 'invert': f.invert}}
    texture = f.image and images.texture(f.image, lambda m: _warn_once(f"light '{ob.name}', filter '{f.name}': {m}"))
    if not texture:
        return None
    angle = ob.data.spot_size if ob.data.type == 'SPOT' else f.angle
    film = 24.0
    # Never 0: MoonRay then leaves the blur's random numbers unset, and its vectorized filter turns them into NaN.
    blur = max(f.blur, 1e-4)
    return {'type': 'CookieLightFilter_v2', 'xform': matrix(target.matrix_world.normalized()),
            'params': {'texture': texture, 'projector_film_width_aperture': film,
                       'projector_focal': film / 2 / math.tan(min(angle, 3.1) / 2), 'density': f.density,
                       'invert': f.invert, 'blur_near_value': blur, 'blur_mid_value': blur,
                       'blur_far_value': blur, 'outside_projection': 'black'}}


def _light(ob, link, closed, depsgraph):
    light, s = ob.data, ob.data.moonray
    params = _visibility(ob)
    params['visible_in_camera'] = 'use default' if ob.visible_camera else 'force off'
    for factor, lobes in ((light.diffuse_factor, 'diffuse'), (light.specular_factor, ('glossy', 'mirror'))):
        if factor == 0:
            params.update({k: False for k in params if any(lobe in k for lobe in (
                (lobes,) if isinstance(lobes, str) else lobes))})
        elif factor != 1:
            _warn_once(f"light '{ob.name}': MoonRay has no fractional Diffuse/Specular influence; only 0 turns it off")
    params.update(max_shadow_distance=s.max_shadow_distance, min_shadow_distance=s.min_shadow_distance,
                  ray_termination=s.ray_termination)
    if light.type == 'AREA':
        params.update(sidedness='2-sided' if s.two_sided else 'regular')
        if light.shape in ('SQUARE', 'RECTANGLE'):
            params['spread'] = light.spread / math.pi
    if light.type != 'SUN':
        texture = s.texture and images.texture(s.texture, lambda m: _warn_once(f"light '{ob.name}': {m}"))
        params['texture'] = texture or {'asset': ''}
    group = getattr(ob, 'lightgroup', '')
    out = {'params': {**params, 'label': group}, **link}
    filters = [f for f in (_filter(ob, f, depsgraph) for f in s.filters if f.enabled) if f]
    if filters:
        out['filters'] = filters
    if closed is not None:
        out['xform1'] = closed
    return out


# --- everything together -------------------------------------------------------------------------------------

def object_overrides(depsgraph, store, reads, motion=None, updated=None):
    """The overrides for every object and light. reads: from export.material_overrides. motion: a Motion. updated:
    original IDs whose geometry changed since the last call with this Store (viewport), None to rebuild everything."""
    closed = motion.objects if motion else {}
    objects = [i for i in depsgraph.ids if isinstance(i, bpy.types.Object) and (
        i.type in GEOMETRY_TYPES or i.type == 'LIGHT')]
    links, tests = light_links(objects)
    lights, geometries, cache = {}, {}, {}
    aovs = passes.attributes_read(depsgraph.view_layer)  # no material may read them

    for ob in objects:
        ptr = ob.as_pointer()
        xform1, points1 = closed.get(ptr, (None, None))
        if ob.type == 'LIGHT':
            lights[ob] = _light(ob, links[ptr], xform1, depsgraph)
            continue

        names = set(aovs)
        for slot in ob.material_slots:
            if slot.material:
                names |= reads.get(slot.material.as_pointer(), set())
        s = ob.moonray
        key = (frozenset(names), s.subdivision, len(ob.material_slots))
        old = store.cache.get(ptr)
        if old and old[0] == key and updated is not None and not (
                ob.original in updated or (ob.data is not None and ob.data.original in updated)):
            geometry = old[1]
        else:
            geometry = _geometry(store, ob, names, points1)
        cache[ptr] = (key, geometry)

        whole = {'params': _object_params(ob),
                 'categories': [name for name, test in tests if test(ob.original)], **geometry.get(None, {})}
        whole['primvars'] = whole.get('primvars', []) + _constants(ob, depsgraph, names)
        if xform1 is not None:
            whole['xform1'] = xform1
        geometries[ob] = {**geometry, None: whole}
    store.cache = cache
    return {'light': lights, 'object': geometries}


# --- motion blur ---------------------------------------------------------------------------------------------

def shutter(scene):
    """(open, close) in frames relative to the current frame, or None without motion blur."""
    r = scene.render
    if not r.use_motion_blur or r.motion_blur_shutter <= 0:
        return None
    start = {'START': 0.0, 'CENTER': -0.5, 'END': -1.0}[r.motion_blur_position] * r.motion_blur_shutter
    return start, start + r.motion_blur_shutter


def frame_set(engine, frame):
    whole = math.floor(frame)
    engine.frame_set(whole, frame - whole)


class Motion(NamedTuple):
    frame: float  # the frame being rendered
    interval: tuple  # shutter open and close, relative to it
    objects: dict  # what moves by shutter close: {object address: (transform, points or None)}
    camera: list  # the camera's transform at shutter close


def motion_overrides(motion):
    if motion is None:
        return {'render': {'motionSteps': None}}
    start, close = motion.interval
    return {'render': {'motionSteps': motion.interval},
            'camera': {'xform1': motion.camera, 'mb_shutter_open': start, 'mb_shutter_close': close}}


def sample_motion(engine, depsgraph):
    """The Motion of a render, None without motion blur. Leaves the depsgraph at shutter open."""
    scene = depsgraph.scene_eval
    # Not frame_current_final: frame_set() applies Time Stretching itself.
    interval, frame = shutter(scene), scene.frame_current + scene.frame_subframe
    if interval is None:
        return None
    try:
        return _sample(engine, depsgraph, frame, interval)
    except Exception:
        frame_set(engine, frame)
        raise


def _sample(engine, depsgraph, frame, interval):
    frame_set(engine, frame + interval[1])
    end, camera = {}, depsgraph.scene.camera
    camera = camera.evaluated_get(depsgraph) if camera is not None else None  # RNA gives the original
    for ob in depsgraph.ids:
        if not isinstance(ob, bpy.types.Object) or not (ob.type in GEOMETRY_TYPES or ob.type == 'LIGHT'):
            continue
        if not ob.moonray.motion_blur:
            continue
        data = ob.data
        deforms = ob.type in ('MESH', 'CURVES') and (ob.modifiers or getattr(data, 'shape_keys', None) or
                                                    data.original.animation_data)
        end[ob.as_pointer()] = (matrix(ob.matrix_world), _points(ob) if deforms else None)
    camera_closed = matrix(camera.matrix_world.normalized()) if camera is not None else None
    frame_set(engine, frame + interval[0])
    closed = {}
    for ob in depsgraph.ids:
        if not isinstance(ob, bpy.types.Object) or ob.as_pointer() not in end:
            continue
        xform, points = end[ob.as_pointer()]
        if points is not None:
            start = _points(ob)
            if len(start) == len(points) and np.array_equal(start, points):
                points = None
        xform = xform if xform != matrix(ob.matrix_world) else None
        if xform is not None or points is not None:
            closed[ob.as_pointer()] = (xform, points)
    return Motion(frame, interval, closed, camera_closed)


# --- properties ----------------------------------------------------------------------------------------------

P = bpy.props


def _geometry_changed(self, context):
    """Blender resends the geometry: what an override replaced goes back to Hydra's."""
    ob = self.id_data
    if ob.data is not None:
        ob.data.update_tag()


@tagged
class MoonRayObjectSettings(bpy.types.PropertyGroup):
    subdivision: P.EnumProperty(
        name="Subdivision", default='NONE', update=_geometry_changed,
        description="Subdivide the mesh while rendering (tessellation for displacement), after its modifiers",
        items=[('NONE', "None", "Render the mesh as it is"),
               ('CATMULL_CLARK', "Catmull-Clark", "Smooth subdivision surface, with edge creases"),
               ('SIMPLE', "Simple", "Keep the shape (bilinear); faces are shaded flat")])
    subdivision_resolution: P.IntProperty(
        name="Resolution", default=4, min=1, soft_max=64,
        description="Number of segments each face edge is split into (the maximum, with an Adaptive Error)")
    adaptive_error: P.FloatProperty(
        name="Adaptive Error", default=0.0, min=0.0, soft_max=10.0,
        description="Edge length to aim for, in pixels seen from the camera; 0 always uses the full Resolution")
    ray_epsilon: P.FloatProperty(
        name="Ray Offset", default=0.0, min=0.0, precision=5,
        description="Distance from the surface at which rays leaving it start; 0 is automatic")
    shadow_ray_epsilon: P.FloatProperty(
        name="Shadow Offset", default=0.0, min=0.0, precision=5,
        description="Same for shadow rays: raise it against self-shadowing artifacts of coarse meshes")
    curve_shape: P.EnumProperty(name="Curve Shape", default='0', items=[
        ('0', "Rounded Ribbons", "Flat curves facing the ray, for fine hair"),
        ('1', "3D Curves", "Round tubes, for curves seen close up")])
    curve_tessellation: P.IntProperty(name="Curve Subdivisions", default=4, min=1, soft_max=16,
                                      description="Segments per curve span")
    motion_blur: P.BoolProperty(name="Motion Blur", default=True, description="Blur this object's motion")


FILTER_TYPES = [
    ('GOBO', "Gobo", "Project an image through the light"),
    ('BARN_DOOR', "Barn Doors", "Flaps that cut the light to a rectangle"),
    ('BLOCKER', "Blocker", "Darken or tint the light inside a rounded box, placed by an object"),
    ('DECAY', "Decay", "Fade the light in and out by distance"),
    ('COLOR_RAMP', "Color by Distance", "Tint the light from one color to another with distance"),
    ('INTENSITY', "Intensity", "Scale or tint the light, optionally only for indirect light")]


# Starting values that show each type's effect, where the shared properties' defaults don't: white changes nothing.
FILTER_DEFAULTS = {'BLOCKER': {'color': (0, 0, 0)}, 'COLOR_RAMP': {'color_far': (1.0, 0.35, 0.1)}}


def _filter_type_changed(self, context):
    for field in ('color', 'color_far'):
        self.property_unset(field)
    for field, value in FILTER_DEFAULTS.get(self.type, {}).items():
        setattr(self, field, value)


@tagged
class MoonRayLightFilter(bpy.types.PropertyGroup):
    name: P.StringProperty(name="Name", default="Filter")
    enabled: P.BoolProperty(name="Enabled", default=True)
    type: P.EnumProperty(name="Type", default='GOBO', items=FILTER_TYPES, update=_filter_type_changed)
    target: P.PointerProperty(type=bpy.types.Object, name="Object", description="Object that places the filter")
    image: P.PointerProperty(type=bpy.types.Image, name="Image")
    angle: P.FloatProperty(name="Angle", default=math.radians(45), min=0.02, max=3.1, subtype='ANGLE',
                           description="Field of view of the projection (spot lights use their cone)")
    blur: P.FloatProperty(name="Blur", default=0.0, min=0.0, max=0.1)
    density: P.FloatProperty(name="Density", default=1.0, min=0.0, max=1.0, subtype='FACTOR',
                             description="Strength of the filter")
    invert: P.BoolProperty(name="Invert")
    color: P.FloatVectorProperty(name="Color", subtype='COLOR', default=(1, 1, 1), min=0, soft_max=1)
    color_far: P.FloatVectorProperty(name="Far Color", subtype='COLOR', default=(1, 1, 1), min=0, soft_max=1)
    width: P.FloatProperty(name="Width", default=1.0, min=0.0)
    height: P.FloatProperty(name="Height", default=1.0, min=0.0)
    depth: P.FloatProperty(name="Depth", default=1.0, min=0.0, subtype='DISTANCE')
    radius: P.FloatProperty(name="Corner Radius", default=0.0, min=0.0)
    edge: P.FloatProperty(name="Soft Edge", default=0.0, min=0.0)
    rotation: P.FloatProperty(name="Rotation", default=0.0, subtype='ANGLE')
    use_near: P.BoolProperty(name="Fade In")
    near_start: P.FloatProperty(name="Near Start", default=0.0, min=0.0, subtype='DISTANCE')
    near_end: P.FloatProperty(name="Near End", default=1.0, min=0.0, subtype='DISTANCE')
    use_far: P.BoolProperty(name="Fade Out", default=True)
    far_start: P.FloatProperty(name="Far Start", default=5.0, min=0.0, subtype='DISTANCE')
    far_end: P.FloatProperty(name="Far End", default=10.0, min=0.0, subtype='DISTANCE')
    intensity: P.FloatProperty(name="Intensity", default=1.0, min=0.0)
    exposure: P.FloatProperty(name="Exposure", default=0.0)
    light_paths: P.EnumProperty(name="Affects", default='0', items=[
        ('0', "All Light", ""), ('1', "All Indirect", ""), ('2', "First Indirect Bounce", ""),
        ('3', "Indirect Diffuse", ""), ('5', "Indirect Specular", "")])


@tagged
class MoonRayLightSettings(bpy.types.PropertyGroup):
    max_shadow_distance: P.FloatProperty(
        name="Max Shadow Distance", default=0.0, min=0.0, subtype='DISTANCE',
        description="Objects further than this from the shaded point cast no shadow; 0 is unlimited")
    min_shadow_distance: P.FloatProperty(
        name="Min Shadow Distance", default=0.0, min=0.0, subtype='DISTANCE',
        description="Objects closer than this to the shaded point cast no shadow")
    ray_termination: P.BoolProperty(name="Stop Rays", description="Paths that hit the light's shape end there")
    two_sided: P.BoolProperty(name="Two-Sided", description="Emit from both sides")
    texture: P.PointerProperty(type=bpy.types.Image, name="Texture",
                               description="Image on the light's surface, multiplied by its color")
    filters: P.CollectionProperty(type=MoonRayLightFilter)
    filter_index: P.IntProperty()


FILTER_FIELDS = {
    'GOBO': ('image', 'target', 'angle', 'blur', 'density', 'invert'),
    'BARN_DOOR': ('width', 'height', 'rotation', 'radius', 'edge', 'color', 'density', 'invert'),
    'BLOCKER': ('target', 'width', 'height', 'depth', 'radius', 'edge', 'color', 'density', 'invert'),
    'DECAY': ('use_near', 'near_start', 'near_end', 'use_far', 'far_start', 'far_end'),
    'COLOR_RAMP': ('near_start', 'color', 'far_end', 'color_far', 'density'),
    'INTENSITY': ('intensity', 'exposure', 'color', 'invert', 'light_paths')}

CLASSES = (MoonRayObjectSettings, MoonRayLightFilter, MoonRayLightSettings)


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)
    bpy.types.Object.moonray = P.PointerProperty(type=MoonRayObjectSettings)
    bpy.types.Light.moonray = P.PointerProperty(type=MoonRayLightSettings)


def unregister():
    del bpy.types.Object.moonray
    del bpy.types.Light.moonray
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
