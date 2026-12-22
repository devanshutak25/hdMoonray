# Texture baking: renders an object's UV space with MoonRay's BakeCamera, one material slot at a time, into the active
# image texture node of each material (like Cycles).
import re
import tempfile
from pathlib import Path
from types import SimpleNamespace

import bpy
import numpy as np

from . import export, host, objects

# type -> (label, kind and expression of the AOV that holds it: panels.MoonRayAOV; None: the Combined pass). New types
# go last: files store their position.
# Not Blender's Normal and Position passes: those are in the render camera's space and have no bump or normal maps.
TYPES = {'COMBINED': ("Combined", None),
         'DIFFUSE_COLOR': ("Diffuse Color", ('shader', 'D.albedo')),
         'EMIT': ("Emission", ('lpe', 'CO')),
         'NORMAL': ("Normal (World)", ('shader', 'normal')),
         'POSITION': ("Position", ('state', 'Wp')),
         'AO': ("Ambient Occlusion", ('lpe', 'C<RD>[<L.>O]')),
         'NORMAL_TANGENT': ("Normal (Tangent)", ('shader', 'normal'))}
NORMALS = ('NORMAL', 'NORMAL_TANGENT')
AOV_NAME = 'MoonRay Bake'

# While a bake renders: the original object, submesh index, type and AO distance, and what bake_overrides() finds in the
# render's depsgraph (the operator's has viewport modifiers).
_job = None


def active():
    return _job is not None


def _diffuse(surface, path):
    """A white diffuse material (root node at path) with the presence and normal of a surface network."""
    if surface is None:
        surface = {'nodes': [], 'connections': []}
    elif not surface['nodes']:
        return surface  # only a volume
    # shortcut: mixes lose their presence and normals (they are in the mixed materials); walk them if that matters.
    root, keep = surface['nodes'][-1] if surface['nodes'] else {}, ('presence', 'input_normal')
    params = {k: v for k, v in root.get('params', {}).items() if k in keep}
    connections = [c if c[2] != root.get('path') else [c[0], c[1], path, c[3]] for c in surface['connections']
                   if c[2] != root.get('path') or c[3] in keep]
    return {'nodes': surface['nodes'][:-1] + [{'path': path, 'type': 'DwaBaseMaterial', 'params': {
        **params, 'albedo': [1.0, 1.0, 1.0], 'show_specular': False, 'specular': 0.0}}], 'connections': connections}


def _materials(depsgraph, wanted):
    """Material overrides with _diffuse() surfaces, for the surfaces wanted(network or None) picks."""
    out = {}
    for block, networks in export.material_overrides(depsgraph)[0]['material'].items():
        surface = (networks or {}).get('surface')
        if wanted(surface):
            out[block] = {**(networks or {}), 'surface': _diffuse(surface, f'{host.address(block)}/mr_surface/bake')}
    return out


def _is_emission(surface):
    return bool(surface and surface['nodes'] and surface['nodes'][-1]['type'] == 'DwaEmissiveMaterial')


def bake_overrides(depsgraph):
    """Replaces the render camera while baking, and the materials and lights where the type needs it."""
    if _job is None:
        return {}
    ob = next(i for i in depsgraph.ids if isinstance(i, bpy.types.Object) and i.original == _job.object)
    out = {'camera': {'class': 'BakeCamera', 'bakeGeometry': host.address(ob, _job.index)},
           'render': {'opaqueBackground': False}}
    if _job.type == 'AO':
        # MoonRay's maps can't trace rays (ND_ambientocclusion is a stub that gives 1), so this is the direct light of
        # a white world, the only light, on white diffuse surfaces.
        lights = {i: {'params': {'intensity': 0.0}} for i in depsgraph.ids
                  if isinstance(i, bpy.types.Object) and i.type == 'LIGHT'}
        lights[host.WORLD] = {'params': {'texture': "", 'color': [1.0, 1.0, 1.0], 'intensity': 1.0,
                                         'max_shadow_distance': _job.distance}}
        out.update(light=lights, material=_materials(depsgraph, lambda surface: True),
                   variable={'enable_shadowing': True})
        out['render']['world:volume'] = None  # it would dim the light
    elif _job.type in NORMALS:
        out['material'] = _materials(depsgraph, _is_emission)  # nothing scatters light there: no normal
        # MoonRay's normals are in the render camera's space.
        camera = depsgraph.scene.camera.evaluated_get(depsgraph)
        _job.camera = np.array(camera.matrix_world.normalized().to_3x3())
        if _job.type == 'NORMAL_TANGENT':
            _job.world = np.array(ob.matrix_world.to_3x3())
            _job.frames = _corner_frames(ob, _job.index)
    return out


# --- tangent space -------------------------------------------------------------------------------------------

def _corner_frames(ob, index):
    """(UVs, frames) of the corners of a submesh's triangles, in object space: (triangles, 3, 2) and (triangles, 3, 7),
    a frame being normal, tangent and the bitangent's sign."""
    mesh = ob.to_mesh()
    try:
        if objects._get(mesh.polygons, 'loop_total', np.int32).max() > 4:  # calc_tangents refuses them
            import bmesh
            bm = bmesh.new()
            bm.from_mesh(mesh)
            bmesh.ops.triangulate(bm, faces=[f for f in bm.faces if len(f.verts) > 4])
            bm.to_mesh(mesh)
            bm.free()
        uvs = mesh.uv_layers.active  # the one Blender's Hydra export gives MoonRay
        mesh.calc_tangents(uvmap=uvs.name)
        frames = np.concatenate([objects._get(mesh.corner_normals, 'vector', np.float32, 3),
                                 objects._get(mesh.loops, 'tangent', np.float32, 3),
                                 objects._get(mesh.loops, 'bitangent_sign', np.float32)[:, None]], axis=1)
        corners = objects.submeshes(mesh, len(ob.material_slots), False)[index].corners.reshape(-1, 3)
        return objects._get(uvs.uv, 'vector', np.float32, 2)[corners], frames[corners]
    finally:
        ob.to_mesh_clear()


def rasterize(uvs, values, width, height):
    """(image, covered texels), bottom-up, of values at the corners of UV triangles, interpolated at texel centres."""
    image, covered = np.zeros((height, width, values.shape[2])), np.zeros((height, width), bool)
    p = uvs.astype(np.float64) * (width, height) - 0.5  # texel centres are at whole numbers
    low = np.maximum(np.ceil(p.min(axis=1) - 1e-6), 0).astype(int)
    high = np.minimum(np.floor(p.max(axis=1) + 1e-6), (width - 1, height - 1)).astype(int)
    e1, e2 = p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]
    area = e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0]
    # shortcut: a Python loop over the triangles that hold a texel; batch the small ones if millions are too slow.
    for i in np.flatnonzero((low <= high).all(axis=1) & (area != 0)):
        (x0, y0), (x1, y1) = low[i], high[i]
        x, y = np.arange(x0, x1 + 1) - p[i, 0, 0], np.arange(y0, y1 + 1)[:, None] - p[i, 0, 1]
        b = (x * e2[i, 1] - y * e2[i, 0]) / area[i]
        c = (y * e1[i, 0] - x * e1[i, 1]) / area[i]
        a = 1 - b - c
        inside = (a >= -1e-6) & (b >= -1e-6) & (c >= -1e-6)
        box = slice(y0, y1 + 1), slice(x0, x1 + 1)
        image[box][inside] = np.stack([a[inside], b[inside], c[inside]], axis=1) @ values[i]
        covered[box] |= inside
    return image, covered


def _normalized(v):
    return v / np.maximum(np.linalg.norm(v, axis=-1, keepdims=True), 1e-30)


def to_tangent(normals, frames, world):
    """World-space normals in the tangent space of interpolated frames (see _corner_frames), like Blender's bake: the
    frame isn't normalized after interpolation, which MikkTSpace shaders undo exactly. world: 3x3 object to world."""
    local = normals @ world  # the inverse of a normal's transform is the transposed matrix, also with uneven scale
    n, t = frames[..., :3], frames[..., 3:6]
    b = np.cross(n, t) * frames[..., 6:]
    # The inverse of the matrix (t, b, n), without its determinant: only the direction matters...
    out = np.stack([(local * np.cross(b, n)).sum(axis=-1), (local * np.cross(n, t)).sum(axis=-1),
                    (local * np.cross(t, b)).sum(axis=-1)], axis=-1)
    # ... and the sign, which is also wrong where MoonRay turned the normal to the other side of the face.
    out = _normalized(np.where(out[..., 2:] < 0, -out, out))
    return np.where(out.any(axis=-1, keepdims=True), out, (0.0, 0.0, 1.0))


def _bake_normals(rgb, hit):
    """(normals, valid texels) of the job from MoonRay's normals."""
    if _job.camera is None:
        raise RuntimeError("the render gave no camera to convert the normals with")
    normals = _normalized(rgb @ _job.camera.T)
    if _job.type == 'NORMAL':
        return normals, hit
    if _job.frames is None:
        raise RuntimeError(f"'{_job.object.name}' has no tangents (see the console)")
    frames, covered = rasterize(*_job.frames, hit.shape[1], hit.shape[0])
    frames = grow(frames, covered, 2)  # MoonRay also fills texels whose centre is just outside the triangles
    hit = hit & frames.any(axis=-1)
    return to_tangent(normals, frames, _job.world), hit


def grow(rgb, filled, pixels):
    """Extends the filled texels outwards by a number of pixels, so filtering doesn't pick up the background."""
    h, w = filled.shape
    shifts = [(y, x) for y in range(3) for x in range(3) if (y, x) != (1, 1)]
    for _ in range(pixels):
        # Sums of the eight neighbours, from arrays padded by one texel.
        colors = np.pad(rgb * filled[..., None], ((1, 1), (1, 1), (0, 0)))
        mask = np.pad(filled.astype(np.float32), 1)
        total = sum(colors[y:y + h, x:x + w] for y, x in shifts)
        count = sum(mask[y:y + h, x:x + w] for y, x in shifts)
        edge = ~filled & (count > 0)
        if not edge.any():
            break
        rgb[edge] = total[edge] / count[edge][:, None]
        filled = filled | edge
    return rgb


def _read_pass(path, name, channels):
    """One pass of a multilayer EXR as a bottom-up array, one layer per channel."""
    import OpenImageIO as oiio
    found = {}
    for part in range(oiio.ImageBuf(path).nsubimages):  # Blender writes one part per pass
        buf = oiio.ImageBuf(path, part, 0)
        spec = buf.spec()
        pixels = buf.get_pixels(oiio.FLOAT).reshape(spec.height, spec.width, spec.nchannels)
        found.update({n: pixels[::-1, :, i] for i, n in enumerate(spec.channelnames)})
    out = []
    for c in channels:
        key = next((k for k in found if re.search(rf'(^|\.){re.escape(name)}\.{c}$', k)), None)
        if key is None:
            raise RuntimeError(f"the render has no {name}.{c} (has {sorted(found)})")
        out.append(found[key])
    return np.stack(out, axis=-1)


def target_images(ob):
    """[(submesh index, image)] for the material slots that have faces."""
    out = []
    for i, slot in enumerate(objects.submesh_slots(ob.data, len(ob.material_slots))[0]):
        mat = ob.material_slots[slot].material if ob.material_slots else None
        mat = mat.original if mat else None
        node = mat.node_tree.nodes.active if mat and mat.node_tree else None
        if node is None or node.bl_idname != 'ShaderNodeTexImage' or node.image is None:
            raise RuntimeError(f"material '{mat.name if mat else '(none)'}' needs an active Image Texture node "
                               "with the image to bake to")
        out.append((i, node.image))
    return out


def _write(image, rgb):
    if not image.is_float and image.colorspace_settings.name == 'sRGB':
        rgb = np.clip(rgb, 0, 1)
        rgb = np.where(rgb <= 0.0031308, rgb * 12.92, 1.055 * rgb ** (1 / 2.4) - 0.055)
    rgba = np.ones((*rgb.shape[:2], 4), np.float32)
    rgba[..., :3] = rgb
    image.pixels.foreach_set(rgba.ravel())
    image.update()


class MOONRAY_OT_bake(bpy.types.Operator):
    bl_idname = 'moonray.bake'
    bl_label = "Bake"
    bl_description = "Render the active object's UV space into the active image texture node of its materials"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        ob = context.active_object
        return ob is not None and ob.type == 'MESH' and ob.mode == 'OBJECT' and context.scene.camera is not None

    def execute(self, context):
        global _job
        ob, scene, layer = context.active_object, context.scene, context.view_layer
        s = scene.moonray
        if not ob.data.uv_layers:
            self.report({'ERROR'}, f"'{ob.name}' has no UV map")
            return {'CANCELLED'}
        aov = TYPES[s.bake_type][1]
        r, settings = scene.render, scene.render.image_settings
        saved = [(o, k, getattr(o, k)) for o, k in (
            (r, 'resolution_x'), (r, 'resolution_y'), (r, 'resolution_percentage'), (r, 'use_border'), (r, 'filepath'),
            (r, 'use_compositing'), (r, 'use_sequencer'), (layer, 'use_pass_combined'),
            (layer, 'moonray_use_filters'), (scene, 'world'))]
        media, file_format = settings.media_type, settings.file_format
        aovs, world = len(layer.moonray_aovs), None
        results = {}  # image -> [colours, filled texels]
        try:
            targets = target_images(ob.evaluated_get(context.evaluated_depsgraph_get()))
            with tempfile.TemporaryDirectory(prefix='moonray_bake_') as tmp:
                r.resolution_percentage, r.use_border = 100, False
                r.use_compositing = r.use_sequencer = False
                settings.media_type = 'MULTI_LAYER_IMAGE'
                layer.use_pass_combined = True
                layer.moonray_use_filters = False  # they work on the image, and the bake camera has no lens to read
                if aov:
                    item = layer.moonray_aovs.add()
                    item.name, item.kind = AOV_NAME, aov[0]
                    setattr(item, 'state_variable' if aov[0] == 'state' else 'expression', aov[1])
                if s.bake_type == 'AO' and scene.world is None:
                    scene.world = world = bpy.data.worlds.new(AOV_NAME)  # bake_overrides() makes it white
                for index, image in targets:
                    r.resolution_x, r.resolution_y = image.size
                    path = str(Path(tmp) / f'{index}.exr')
                    r.filepath = path
                    _job = SimpleNamespace(object=ob.original, index=index, type=s.bake_type,
                                           distance=s.bake_ao_distance, camera=None, world=None, frames=None)
                    bpy.ops.render.render(write_still=True)
                    rgb = _read_pass(path, AOV_NAME if aov else 'Combined', 'RGB')
                    alpha = _read_pass(path, 'Combined', 'A')[..., 0]
                    result = results.setdefault(image, [np.zeros_like(rgb), np.zeros(alpha.shape, bool)])
                    hit = alpha > 0
                    if s.bake_type in NORMALS:
                        rgb, hit = _bake_normals(rgb, hit)
                    else:
                        rgb[hit] /= alpha[hit][:, None]  # texels at island borders are partly covered
                    result[0][hit] = rgb[hit]
                    result[1] |= hit
        except RuntimeError as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}
        finally:
            _job = None
            settings.media_type = media
            settings.file_format = file_format
            for o, k, v in saved:
                setattr(o, k, v)
            while len(layer.moonray_aovs) > aovs:
                layer.moonray_aovs.remove(aovs)
            if world is not None:
                bpy.data.worlds.remove(world)
        for image, (rgb, filled) in results.items():
            if not filled.any():
                self.report({'WARNING'}, f"nothing was baked to '{image.name}': are the UVs inside 0-1?")
            if s.bake_type in NORMALS:
                rgb = rgb * 0.5 + 0.5
            _write(image, grow(rgb, filled, s.bake_margin))
        self.report({'INFO'}, f"Baked {len(targets)} material(s) of '{ob.name}'")
        return {'FINISHED'}
