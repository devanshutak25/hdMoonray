# Per-object and per-light data Blender's Hydra export leaves out, sent as overrides (host.py; see GeometryMixin.cc and
# Light.cc):
# - ray visibility, light and shadow linking, light filters and textures, MoonRay geometry settings;
# - attributes materials read (colour attributes, UV maps, any named attribute, object info);
# - the original polygons of meshes MoonRay subdivides (Hydra gets triangles), with creases;
# - the transforms (instances' too) and points at shutter close: Hydra gets a single time sample, at shutter open.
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
        self.moved = set()  # addresses of the objects whose last override moved their points: to be put back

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


def pointiness(co, normals, edges):
    """Cycles' Pointiness of each vertex (attr_create_pointiness): the angle between its normal and the mean direction
    of its edges, 0.5 where flat, more where convex, blurred over the neighbouring vertices. Vertices at the same place
    count as one."""
    co, weld = np.unique(np.round(co.astype(np.float64), 6), axis=0, return_inverse=True)
    weld = weld.reshape(-1)

    def total(index, values):
        return np.stack([np.bincount(index, v, len(co)) for v in values.T], axis=1)

    normal = total(weld, normals)
    normal /= np.maximum(np.linalg.norm(normal, axis=1, keepdims=True), 1e-30)
    edges = np.unique(np.sort(weld[edges], axis=1), axis=0)
    edges = edges[edges[:, 0] != edges[:, 1]]
    start, end = np.concatenate([edges, edges[:, ::-1]]).T
    direction = co[end] - co[start]
    direction /= np.linalg.norm(direction, axis=1, keepdims=True)
    count = np.bincount(start, minlength=len(co))
    mean = total(start, direction) / np.maximum(count, 1)[:, None]
    raw = np.where(count > 0, np.arccos(np.clip((normal * mean).sum(axis=1), -1, 1)) / np.pi, 0)
    return ((raw + np.bincount(start, raw[end], len(co))) / (count + 1))[weld]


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


def _geometry(store, ob, wanted, motion):
    """{submesh index, None for curves: override} of an object's geometry: primvars, subdivision, the motion of its
    points. motion: a Motion, None if the object isn't blurred."""
    s, out, ptr = ob.moonray, {}, ob.as_pointer()
    regions = motion.regions.get(ptr) if motion else None
    moves = ptr in store.moved or bool(motion) and bool(
        regions or s.velocity_blur or ptr in motion.curved or motion.objects.get(ptr, (None, None))[1] is not None)
    varying = {w for w in wanted if not w[0].startswith(('object:', 'layer:'))}
    if ob.type == 'CURVES':
        o = out.setdefault(None, {})
        o['primvars'] = _primvars(store, ob.data, varying, None)
        points = _points(ob) if moves else None
        arrays = _motion_arrays(store, ob, ob.data, points, motion) if points is not None else {}
        if arrays:
            o['arrays'] = _files(store, arrays, slice(None))
        return out
    subdivide = s.subdivision != 'NONE'
    if ob.type not in MESH_TYPES or not (varying or subdivide or moves):
        return out
    mesh = ob.to_mesh()
    if mesh is None:
        return out
    try:
        moving = _motion_arrays(store, ob, mesh, _get(mesh.vertices, 'co', np.float32, 3), motion) if moves else {}
        normals = None
        if 'vertex_list_0' in moving and not subdivide:
            normals = _get(mesh.corner_normals, 'vector', np.float32, 3)
            if regions:  # MoonRay then takes the points to world space itself, but forgets the normals
                normals = normals @ np.array(ob.matrix_world.to_3x3().inverted_safe())
                normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-30)
        sharpness = None
        if (export.POINTINESS, 'float') in varying and len(mesh.polygons):
            sharpness = pointiness(*(_get(mesh.vertices, k, np.float32, 3) for k in ('co', 'normal')),
                                   _get(mesh.edges, 'vertices', np.int32, 2))
            sharpness = sharpness[_get(mesh.loops, 'vertex_index', np.int32)]
        for i, sub in enumerate(submeshes(mesh, len(ob.material_slots), subdivide)):
            o = out.setdefault(i, {})
            o['primvars'] = _primvars(store, mesh, varying, sub)
            if sharpness is not None:
                o['primvars'].append({**_primvar(export.POINTINESS, 'float'), 'rate': 'face_varying',
                                      **store.file(sharpness[sub.corners])})
            arrays = _subdivision(store, mesh, sub) if subdivide else {}
            arrays.update(_files(store, moving, sub.verts))
            if normals is not None:
                arrays['normal_list'] = store.file(normals[sub.corners])
            if arrays:
                o['arrays'] = arrays
            if motion and motion.curved.get(ptr, (None, None))[1] is not None:
                o['xform1'] = matrix(ob.matrix_world)  # its points have the motion; its hair keeps the object's
            if regions:  # not on the whole object: its hair may have no second sample (see _motion_arrays)
                o['params'] = regions
    finally:
        ob.to_mesh_clear()
    return out


def _visibility(ob):
    """Blender's ray visibility as MoonRay's per-lobe flags (shared by geometry and lights)."""
    return {'visible_diffuse_reflection': ob.visible_diffuse, 'visible_diffuse_transmission': ob.visible_diffuse,
            'visible_glossy_reflection': ob.visible_glossy, 'visible_mirror_reflection': ob.visible_glossy,
            'visible_glossy_transmission': ob.visible_transmission,
            'visible_mirror_transmission': ob.visible_transmission}


def _object_params(ob, override=None):
    """override: the view layer's material, shown in place of every slot's."""
    s = ob.moonray
    params = {**_visibility(ob), 'visible_in_camera': ob.visible_camera, 'visible_shadow': ob.visible_shadow,
              'visible_volume': ob.visible_volume_scatter, 'ray_epsilon': s.ray_epsilon,
              'shadow_ray_epsilon': s.shadow_ray_epsilon, 'use_local_motion_blur': False,
              'use_rotation_motion_blur': s.motion_path == 'ROTATION',
              'curved_motion_blur_sample_count': s.motion_samples}
    if ob.type in MESH_TYPES and s.subdivision != 'NONE':
        params.update(is_subd=True, subd_scheme=1 if s.subdivision == 'CATMULL_CLARK' else 0,
                      mesh_resolution=s.subdivision_resolution, adaptive_error=s.adaptive_error)
    if ob.type == 'CURVES' or ob.particle_systems:
        params.update(curves_subtype=int(s.curve_shape), tessellation_rate=s.curve_tessellation)
    if ob.type == 'VOLUME':
        path = _vdb_file(ob.data)
        if path:  # hdMoonray only knows a grid named density
            grid = next((export.density_grid(override or slot.material) for slot in ob.material_slots
                         if slot.material), 'density')
            params.update(model=path, density_grid=grid)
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


def shadow_exclusions(objects):
    """{object address: geometry attributes} for Ignore Shadows From: MoonRay's receivers have a label, and casters name
    the labels they cast no shadow on. Always both attributes, so that a removed collection resets them."""
    labels, casters = {}, {}
    for ob in objects:
        collection = ob.original.moonray.ignore_shadows_from if ob.type != 'LIGHT' else None
        if collection is not None:
            label = labels[ob.as_pointer()] = f'{collection.as_pointer():016X}'
            if label not in casters:
                casters[label] = set(collection.all_objects)
    out = {}
    for ob in objects:
        names = sorted(label for label, members in casters.items() if ob.original in members)
        out[ob.as_pointer()] = {'shadow_receiver_label': labels.get(ob.as_pointer(), ''),
                                'shadow_exclusion_mappings': '*:' + ','.join(names) if names else ''}
    return out


# --- lights --------------------------------------------------------------------------------------------------

_warned = set()


def _warn_once(message):
    if message not in _warned:
        _warned.add(message)
        print(f'MoonRay: {message}')


def _vdb_file(volume):
    """The file of an evaluated Volume at the current frame, '' without one."""
    return bpy.path.abspath(volume.grids.frame_filepath, library=volume.library) if volume.grids.load() else ''


def _filter(ob, f, depsgraph):
    """A light filter's JSON, or None if it isn't complete."""
    target = f.target.evaluated_get(depsgraph) if f.target else ob
    if f.target and target.hide_render and depsgraph.scene_eval.render.use_persistent_data:
        _warn_once(f"light '{ob.name}', filter '{f.name}': with Persistent Data Blender doesn't move '{target.name}', "
                   "which is disabled in renders, so the filter can stay where it was")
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
    if f.type == 'VOLUME':
        if target.type == 'VOLUME':
            path = _vdb_file(target.data)
        else:
            path = f.vdb_file and bpy.path.abspath(f.vdb_file, library=ob.data.library)
        if not path:
            _warn_once(f"light '{ob.name}', filter '{f.name}': no OpenVDB file for this frame, the filter is off")
            return None
        # The remap also inverts: MoonRay's invert_density is 1 - density, wrong for densities above 1.
        dense, empty = (1.0 - f.density, 1.0) if f.invert else (1.0, 1.0 - f.density)
        return {'type': 'VdbLightFilter', 'xform': matrix(target.matrix_world),
                'params': {'vdb_map': path, 'density_grid_name': f.grid, 'color_tint': list(f.color),
                           'blur_value': f.volume_blur, 'vdb_interpolation_type': 'box',
                           'density_remap_inputs': {'t': 'float[]', 'v': [
                               f.density_min, max(f.density_max, f.density_min + 1e-4)]},
                           'density_remap_outputs': {'t': 'float[]', 'v': [empty, dense]},
                           'density_remap_interpolation_types': {'t': 'int[]', 'v': [1, 1]}}}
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


def is_portal(light):
    # Not Cycles' own switch: there a portal only guides sampling, in MoonRay the world lights nothing without one, so
    # Cycles scenes with a portal on some of their openings would go dark.
    return light.type == 'AREA' and light.moonray.portal


def _portal_params(light):
    """A portal only lets the world's light through: neutral values instead of the light's own."""
    # shortcut: a disk or ellipse is its bounding rectangle, MoonRay has no round portals.
    height = light.size_y if light.shape in ('RECTANGLE', 'ELLIPSE') else light.size
    return {'color': [1.0, 1.0, 1.0], 'exposure': 0.0, 'normalized': False, 'width': light.size, 'height': height}


def _light_params(ob):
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
    if light.type == 'SUN':  # Blender's export sends a quarter of the strength and half the angle
        params['angular_extent'] = math.degrees(light.angle)
        # MoonRay normalizes to the irradiance pi. hdMoonray always normalizes a sun without a size.
        params['intensity'] = light.energy / math.pi if light.normalize or not light.angle else light.energy
    else:
        texture = s.texture and images.texture(s.texture, lambda m: _warn_once(f"light '{ob.name}': {m}"))
        params['texture'] = texture or {'asset': ''}
        if s.clear_radius or s.clear_radius_falloff:
            params.update(clear_radius=s.clear_radius, clear_radius_falloff_distance=s.clear_radius_falloff,
                          clear_radius_interpolation_type=s.clear_radius_interpolation)
        if s.clear_radius_falloff:
            # MoonRay's presence shadows have no falloff.
            params['presence_shadows'] = 'force off'
            if 0 < s.max_shadow_distance < s.clear_radius + s.clear_radius_falloff:
                _warn_once(f"light '{ob.name}': a Max Shadow Distance below Clear Radius + Clear Falloff also fades "
                           "shadows far from the light, except in scalar mode")
    return {**params, 'label': getattr(ob, 'lightgroup', '')}


def _light(ob, link, closed, depsgraph):
    s, portal = ob.data.moonray, is_portal(ob.data)
    out = {'params': _portal_params(ob.data) if portal else _light_params(ob), **link}
    if portal:
        out['portal'] = True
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
    regions = motion.regions if motion else {}
    objects = [i for i in depsgraph.ids if isinstance(i, bpy.types.Object) and (
        i.type in GEOMETRY_TYPES or i.type == 'LIGHT')]
    links, tests = light_links(objects)
    exclusions = shadow_exclusions(objects)
    lights, geometries, cache = {}, {}, {}
    aovs = passes.attributes_read(depsgraph.view_layer)  # no material may read them

    for ob in objects:
        ptr = ob.as_pointer()
        xform1, _ = closed.get(ptr, (None, None))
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
            geometry = _geometry(store, ob, names, motion if s.motion_blur else None)
        cache[ptr] = (key, geometry)

        whole = {'params': {**_object_params(ob, depsgraph.view_layer_eval.material_override), **exclusions[ptr],
                            **(regions.get(ptr, {}) if ob.type == 'CURVES' else {})},
                 'categories': [name for name, test in tests if test(ob.original)], **geometry.get(None, {})}
        whole['primvars'] = whole.get('primvars', []) + _constants(ob, depsgraph, names)
        if xform1 is not None:
            whole['xform1'] = xform1
        if motion and ptr in motion.instances:
            whole['instances'] = store.file([matrix(m) for m in motion.instances[ptr]])
        if motion and ptr in motion.hair:
            whole['hair'] = {f'PS_{psys:016X}': {'open': store.file(start), 'close': store.file(end)}
                             for psys, (start, end) in motion.hair[ptr].items()}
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
    instances: dict  # {instanced object's address: [an instance's transform at shutter open, at close, the next's...]}
    hair: dict  # {object address: {particle system address: (points at shutter open, at close)}}
    fps: float
    # {address of an object with a curved path: (points half way or None, its transforms half way and at close as 4x4
    # arrays, relative to the one at shutter open; None if they don't change or the object is instanced)}
    curved: dict
    regions: dict  # {object address: region_params()}


# MoonRay's velocities are per second of the scene variable fps, which nobody sets.
MOONRAY_FPS = 24.0


def velocity_path(points, velocity, acceleration, times):
    """Where points with a velocity (and an acceleration, or None) are at each of the times, in seconds."""
    return [points + t * velocity + (0 if acceleration is None else t * t / 2 * acceleration) for t in times]


def hermite_velocities(start, middle, end, frames):
    """velocity_list_0 and velocity_list_1 that make MoonRay's cubic the parabola through three positions, at shutter
    open, half way and at close."""
    rate = MOONRAY_FPS / frames
    return (4 * middle - 3 * start - end) * rate, (start - 4 * middle + 3 * end) * rate


def region_params(regions):
    """MoonRay's local motion blur from (position, quaternion as w x y z, scale, radius, softness, strength) tuples in
    world space."""
    def array(kind, values):
        return {'t': f'{kind}[]', 'v': values}

    def floats(values):
        return [float(x) for x in values]

    # A region without a size has no inverse.
    regions = [r for r in regions if r[3] > 0 and all(abs(x) > 1e-6 for x in r[2])]
    if not regions:
        return {}
    return {'use_local_motion_blur': True,
            'local_motion_blur_position_list': array('vec3', [floats(r[0]) for r in regions]),
            'local_motion_blur_orient_list': array('vec4', [floats((*r[1][1:], r[1][0])) for r in regions]),
            'local_motion_blur_scale_list': array('vec3', [floats(r[2]) for r in regions]),
            'local_motion_blur_radius_list': array('float', floats(r[3] for r in regions)),
            # Never the whole radius: MoonRay divides by the difference.
            'local_motion_blur_inner_radius_list': array('float', floats(
                r[3] * min(1 - r[4], 0.999) for r in regions)),
            'local_motion_blur_multiplier_list': array('float', floats(r[5] for r in regions))}


def _regions(ob, depsgraph):
    """region_params() of the empties in an object's Blur Regions, where they are now."""
    found = []
    for empty in ob.moonray.blur_regions.all_objects:
        if empty.type == 'EMPTY':
            empty = empty.evaluated_get(depsgraph)
            s = empty.moonray
            found.append((*empty.matrix_world.decompose(), empty.empty_display_size, s.region_softness,
                          s.region_strength))
    return region_params(found)


def _point_vectors(data, name, count):
    """A vector attribute of the points of a mesh or curves, None without one."""
    attr = data.attributes.get(name)
    if attr is None or attr.domain != 'POINT' or attr.data_type != 'FLOAT_VECTOR' or len(attr.data) != count:
        return None
    return _get(attr.data, 'vector', np.float32, 3)


def _velocity_unit(ob, velocity, fps):
    """What makes units per second of an object's velocities: 1, but for Mantaflow's liquids. Blender 5.3 ignores Time
    Scale there and is only right at 25 frames per second, in Cycles too (measured: tests/blender_velocity.py)."""
    domain = next((m.domain_settings for m in ob.modifiers if m.type == 'FLUID' and m.fluid_type == 'DOMAIN'), None)
    if domain is None:
        return 1.0
    if not velocity.any():
        print(f"MoonRay: '{ob.name}' has no velocities in its cache, so no blur: bake the mesh again with Speed "
              "Vectors on and the cache's Format set to Uni Cache (Blender 5.3 doesn't write them to OpenVDB)")
    return 25.0 / fps * domain.time_scale


def _path(ob, data, points, motion):
    """An object's points at shutter open, half way (None: on the straight line) and at close, all in its space at
    shutter open. points: the depsgraph's. The motion comes from one source, the velocities or the other samples."""
    s, curve = ob.moonray, motion.curved.get(ob.as_pointer())
    start = end = points
    middle = None
    velocity = _point_vectors(data, 'velocity', len(points)) if s.velocity_blur else None
    if velocity is not None:
        # Seconds since the moment the points are from. Alembic caches and Cycles have units per second too.
        frame = motion.frame + motion.interval[0]
        begin = (frame - math.floor(frame)) / motion.fps if s.velocity_whole_frames else 0.0
        length = (motion.interval[1] - motion.interval[0]) / motion.fps
        acceleration = _point_vectors(data, 'acceleration', len(points))
        # The scale is one of time, so that Frames Per Second makes seconds of frames for both attributes.
        scale = s.velocity_scale * _velocity_unit(ob, velocity, motion.fps)
        start, middle, end = velocity_path(points, velocity, acceleration, [
            t * scale for t in (begin, begin + length / 2, begin + length)])
        if begin == 0:
            start = points
        if acceleration is None and curve is None:
            middle = None
    else:
        closed = motion.objects.get(ob.as_pointer(), (None, None))[1]
        if closed is not None and len(closed) != len(points):
            print(f"MoonRay: '{ob.name}' changes topology during the shutter: no deformation blur (Velocity Blur, in "
                  "its Motion Blur panel, needs a velocity attribute)")
        elif closed is not None:
            end = closed
        if curve is not None:
            middle = curve[0] if curve[0] is not None and len(curve[0]) == len(points) else (start + end) / 2
    if curve is not None and curve[1] is not None:
        middle, end = (p @ m[:3, :3].T + m[:3, 3] for p, m in zip((middle, end), curve[1]))
    # shortcut: no curved paths for curves, XPU mode builds them with two samples (createRoundCurvesGAS).
    return start, None if ob.type == 'CURVES' else middle, end


def _motion_arrays(store, ob, data, points, motion):
    """{attribute: array, None for MoonRay's default} that move an object's points, numbered like points."""
    ptr, arrays, regions = ob.as_pointer(), {}, None
    if motion:
        start, middle, end = _path(ob, data, points, motion)
        regions = motion.regions.get(ptr)
        if start is not points:
            arrays['vertex_list_0'] = start
        # With regions MoonRay drops an object's own motion too, unless there are two samples of its points.
        if regions or not np.array_equal(start, end) or middle is not None and not np.array_equal(start, middle):
            arrays['vertex_list_1'] = end
            if middle is not None:
                velocities = hermite_velocities(start, middle, end, motion.interval[1] - motion.interval[0])
                if regions:  # it moves the points to world space, but not these
                    world = np.array(ob.matrix_world.to_3x3()).T
                    velocities = [v @ world for v in velocities]
                arrays['velocity_list_0'], arrays['velocity_list_1'] = velocities
    sent = bool(arrays)
    # A lone second sample goes over Hydra's data; the rest replaces some. Later frames also undo what earlier ones sent
    # (Persistent Data): Hydra only sends again what changed.
    if regions or arrays.keys() - {'vertex_list_1'} or ptr in store.moved:
        arrays = {'vertex_list_0': points, 'vertex_list_1': None, 'velocity_list_0': None, 'velocity_list_1': None,
                  **arrays}
    (store.moved.add if sent else store.moved.discard)(ptr)
    return arrays


def _files(store, arrays, pick):
    return {name: None if a is None else store.file(a[pick]) for name, a in arrays.items()}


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


def _instances(depsgraph):
    """{(emitter, instanced object, persistent ID): (transform, made by a particle system)}"""
    out = {}
    for inst in depsgraph.object_instances:
        if not inst.is_instance:
            continue
        source, emitter = inst.instance_object, inst.parent
        # Lights and volumes get a prim per instance, without a second transform.
        if source.type in MESH_TYPES | {'CURVES'} and source.moonray.motion_blur and emitter.moonray.motion_blur:
            out[emitter.as_pointer(), source.as_pointer(), tuple(inst.persistent_id)] = (
                inst.matrix_world.copy(), inst.particle_system is not None)
    return out


def match_instances(start, end):
    """Motion.instances from _instances() at shutter open and close. If an emitter's instances aren't the same ones at
    both, none of them is blurred: persistent IDs can be plain numbers, which then belong to other instances. Particles
    keep theirs when others are born or die."""
    changed = {key[0] for key in start.keys() ^ end.keys() if not (start.get(key) or end[key])[1]}
    out = {}
    for key, (xform, particle) in start.items():
        if key in end and (particle or key[0] not in changed) and end[key][0] != xform:
            out.setdefault(key[1], []).extend((xform, end[key][0]))
    return out


def _hair(ob):
    """{particle system index: object-space points of its hair}, in the order of Blender's Hydra export
    (io/usd/hydra/curves.cc, build_hair_data): hair by hair, without the children. GeometryMixin.cc compares them with
    the exported ones."""
    out = {}
    for i, psys in enumerate(ob.particle_systems):
        part = psys.settings
        if part.type != 'HAIR' or part.render_type != 'PATH' or not len(psys.particles):
            continue
        # shortcut: a Python call per point, seconds for a million; use a bulk accessor if Blender gets one.
        world = np.array([psys.co_hair(ob, particle_no=hair, step=step) for hair in range(len(psys.particles))
                          for step in range(2 ** part.render_step + 1)])
        inverse = np.array(ob.matrix_world.inverted_safe())
        out[i] = world @ inverse[:3, :3].T + inverse[:3, 3]
    return out


def _deforms(ob):
    return ob.type in ('MESH', 'CURVES') and (ob.modifiers or getattr(ob.data, 'shape_keys', None) or
                                              ob.data.original.animation_data)


def _sample(engine, depsgraph, frame, interval):
    fps = depsgraph.scene_eval.render.fps / depsgraph.scene_eval.render.fps_base
    frame_set(engine, frame + interval[1])
    end, curved, regions, camera = {}, set(), {}, depsgraph.scene.camera
    camera = camera.evaluated_get(depsgraph) if camera is not None else None  # RNA gives the original
    for ob in depsgraph.ids:
        if not isinstance(ob, bpy.types.Object) or not (ob.type in GEOMETRY_TYPES or ob.type == 'LIGHT'):
            continue
        if not ob.moonray.motion_blur:
            continue
        end[ob.as_pointer()] = (matrix(ob.matrix_world), _points(ob) if _deforms(ob) else None, _hair(ob))
        if ob.type in MESH_TYPES and ob.moonray.motion_path == 'CURVED':
            curved.add(ob.as_pointer())
        if ob.type in MESH_TYPES | {'CURVES'} and ob.moonray.blur_regions:
            regions[ob.as_pointer()] = _regions(ob, depsgraph)  # MoonRay compares them with the points at close
    # Their prototypes have no place of their own: neither a path nor regions can apply to them.
    instanced = {i.instance_object.as_pointer() for i in depsgraph.object_instances if i.is_instance} if (
        curved or regions) else set()
    instances = _instances(depsgraph)
    camera_closed = matrix(camera.matrix_world.normalized()) if camera is not None else None
    middle = {}
    if curved:
        frame_set(engine, frame + sum(interval) / 2)
        middle = {ob.as_pointer(): (matrix(ob.matrix_world), _points(ob) if _deforms(ob) else None)
                  for ob in depsgraph.ids if isinstance(ob, bpy.types.Object) and ob.as_pointer() in curved}
    frame_set(engine, frame + interval[0])
    closed, hair, curves = {}, {}, {}
    for ob in depsgraph.ids:
        if not isinstance(ob, bpy.types.Object) or ob.as_pointer() not in end:
            continue
        xform, points, strands = end[ob.as_pointer()]
        if points is not None:
            start = _points(ob)
            if len(start) == len(points) and np.array_equal(start, points):
                points = None
        now = matrix(ob.matrix_world)
        if ob.as_pointer() in middle:
            half, half_points = middle[ob.as_pointer()]
            path = None
            if ob.as_pointer() not in instanced and (half != now or xform != now):
                inverse = np.array(ob.matrix_world.inverted_safe())
                path = [inverse @ np.array(m).reshape(4, 4).T for m in (half, xform)]
            if path or half_points is not None:
                curves[ob.as_pointer()] = half_points, path
        xform = xform if xform != now else None
        if xform is not None or points is not None:
            closed[ob.as_pointer()] = (xform, points)
        # By index: frame_set() may have replaced the evaluated particle systems.
        moved = {ob.particle_systems[i].as_pointer(): (start, strands[i]) for i, start in _hair(ob).items()
                 if i in strands and len(start) == len(strands[i]) and not np.array_equal(start, strands[i])}
        if moved:
            hair[ob.as_pointer()] = moved
    return Motion(frame, interval, closed, camera_closed, match_instances(_instances(depsgraph), instances), hair,
                  fps, curves, {ptr: r for ptr, r in regions.items() if r and ptr not in instanced})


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
    motion_path: P.EnumProperty(name="Path", default='LINEAR', items=[
        ('LINEAR', "Straight", "Straight lines from the shutter's opening to its closing"),
        ('ROTATION', "Rotation", "The object turns about its origin, by less than half a turn. Adaptive subdivision is "
                                 "off for it"),
        ('CURVED', "Curved", "A parabola through a third sample, half way: for objects that accelerate, orbit or bend. "
                             "The whole scene is evaluated once more per frame. Meshes only; instances of the object "
                             "keep a straight path")])
    motion_samples: P.IntProperty(
        name="Path Samples", default=8, min=3, max=16,  # XPU mode's limit
        description="Points along a curved path, joined by straight lines")
    velocity_blur: P.BoolProperty(
        name="Velocity Blur",
        description="Blur by the points' \"velocity\" attribute, in units per second, instead of comparing two frames: "
                    "for fluids and caches whose topology changes. Liquids need Speed Vectors and the Uni Cache "
                    "format, Alembic caches exported velocities. An \"acceleration\" attribute, if there is one, curves the "
                    "path")
    velocity_scale: P.FloatProperty(
        name="Velocity Scale", default=1.0, soft_min=0.0, soft_max=10.0,
        description="Multiplies the velocity; the frame rate if the attribute is in units per frame")
    velocity_whole_frames: P.BoolProperty(
        name="Whole Frames", default=True,
        description="The simulation or cache only changes at whole frames: move its points along their velocity to "
                    "when the shutter opens. Turn it off for geometry that is right between frames")
    blur_regions: P.PointerProperty(
        type=bpy.types.Collection, name="Blur Regions",
        description="Empties in this collection reduce the blur of what they enclose, as spheres of their display size "
                    "with their rotation and scale. Not for instances and hair particles. Object texture "
                    "coordinates become world ones")
    region_strength: P.FloatProperty(
        name="Blur Strength", default=0.0, min=0.0, max=1.0, subtype='FACTOR',
        description="How much motion blur is left inside this empty")
    region_softness: P.FloatProperty(
        name="Softness", default=0.5, min=0.0, max=1.0, subtype='FACTOR',
        description="Part of the radius over which the full blur comes back")
    ignore_shadows_from: P.PointerProperty(
        type=bpy.types.Collection, name="Ignore Shadows From",
        description="The objects in this collection cast no shadows on this object, whatever the light. Volumes in it "
                    "still do")


FILTER_TYPES = [  # new types last: files store the position
    ('GOBO', "Gobo", "Project an image through the light"),
    ('BARN_DOOR', "Barn Doors", "Flaps that cut the light to a rectangle"),
    ('BLOCKER', "Blocker", "Darken or tint the light inside a rounded box, placed by an object"),
    ('DECAY', "Decay", "Fade the light in and out by distance"),
    ('COLOR_RAMP', "Color by Distance", "Tint the light from one color to another with distance"),
    ('INTENSITY', "Intensity", "Scale or tint the light, optionally only for indirect light"),
    ('VOLUME', "Volume", "Let the light through where an OpenVDB grid is dense, and darken or tint it elsewhere")]


# Starting values that show each type's effect, where the shared properties' defaults don't: white changes nothing.
FILTER_DEFAULTS = {'BLOCKER': {'color': (0, 0, 0)}, 'VOLUME': {'color': (0, 0, 0)},
                   'COLOR_RAMP': {'color_far': (1.0, 0.35, 0.1)}}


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
    target: P.PointerProperty(type=bpy.types.Object, name="Object",
                              description="Object that places the filter; without one the light does. If it moves, "
                                          "leave it enabled in renders (or turn Persistent Data off)")
    image: P.PointerProperty(type=bpy.types.Image, name="Image")
    angle: P.FloatProperty(name="Angle", default=math.radians(45), min=0.02, max=3.1, subtype='ANGLE',
                           description="Field of view of the projection (spot lights use their cone)")
    blur: P.FloatProperty(name="Blur", default=0.0, min=0.0, max=0.1)
    density: P.FloatProperty(name="Density", default=1.0, min=0.0, max=1.0, subtype='FACTOR',
                             description="Strength of the filter")
    invert: P.BoolProperty(name="Invert")
    color: P.FloatVectorProperty(name="Color", subtype='COLOR', default=(1, 1, 1), min=0, soft_max=1)
    color_far: P.FloatVectorProperty(name="Far Color", subtype='COLOR', default=(1, 1, 1), min=0, soft_max=1)
    vdb_file: P.StringProperty(name="OpenVDB File", subtype='FILE_PATH',
                               description="Used unless the object is a volume, which gives its own file. Placed by the "
                                           "object, or by the light if there is none")
    grid: P.StringProperty(name="Grid", default='density', description="Name of the grid in the OpenVDB file")
    density_min: P.FloatProperty(name="Empty Below", default=0.0,
                                 description="Grid values up to this one count as empty")
    density_max: P.FloatProperty(name="Dense Above", default=1.0,
                                 description="Grid values from this one on count as fully dense")
    volume_blur: P.FloatProperty(name="Blur Radius", default=0.0, min=0.0,
                                 description="Radius of the blur, in the object's local space")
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
    clear_radius: P.FloatProperty(
        name="Clear Radius", default=0.0, min=0.0, subtype='DISTANCE',
        description="Objects closer than this to the light cast no shadow. With a Clear Falloff: surfaces closer than "
                    "this to the light receive none")
    clear_radius_falloff: P.FloatProperty(
        name="Clear Falloff", default=0.0, min=0.0, subtype='DISTANCE',
        description="Shadows fade in with the surface's distance from the light, over this distance from the Clear "
                    "Radius on. Transparent surfaces then cast solid shadows from this light")
    clear_radius_interpolation: P.EnumProperty(name="Falloff Shape", default='linear', items=[
        ('linear', "Linear", ""), ('exponential_up', "Slow Start", "Quadratic, steepest at the end"),
        ('exponential_down', "Fast Start", "Quadratic, steepest at the start"),
        ('smoothstep', "Smooth", "")])
    ray_termination: P.BoolProperty(name="Stop Rays", description="Paths that hit the light's shape end there")
    two_sided: P.BoolProperty(name="Two-Sided", description="Emit from both sides")
    portal: P.BoolProperty(
        name="Portal", description="Let the world's light in through this area instead of emitting. The world is then "
                                   "only visible, and only lights the scene, through portals")
    texture: P.PointerProperty(type=bpy.types.Image, name="Texture",
                               description="Image on the light's surface, multiplied by its color")
    filters: P.CollectionProperty(type=MoonRayLightFilter)
    filter_index: P.IntProperty()


FILTER_FIELDS = {
    'GOBO': ('image', 'target', 'angle', 'blur', 'density', 'invert'),
    'BARN_DOOR': ('width', 'height', 'rotation', 'radius', 'edge', 'color', 'density', 'invert'),
    'BLOCKER': ('target', 'width', 'height', 'depth', 'radius', 'edge', 'color', 'density', 'invert'),
    'VOLUME': ('target', 'vdb_file', 'grid', 'density_min', 'density_max', 'volume_blur', 'color', 'density', 'invert'),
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
