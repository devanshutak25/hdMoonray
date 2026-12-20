# Texture baking: renders an object's UV space with MoonRay's BakeCamera, one material slot at a time, into the active
# image texture node of each material (like Cycles).
import re
import tempfile
from pathlib import Path

import bpy
import numpy as np

# type -> (label, view layer flag, pass name, channels)
TYPES = {'COMBINED': ("Combined", 'use_pass_combined', 'Combined', 'RGB'),
         'DIFFUSE_COLOR': ("Diffuse Color", 'use_pass_diffuse_color', 'Diffuse Color', 'RGB'),
         'EMIT': ("Emission", 'use_pass_emit', 'Emission', 'RGB'),
         'NORMAL': ("Normal (World)", 'use_pass_normal', 'Normal', 'XYZ'),
         'POSITION': ("Position", 'use_pass_position', 'Position', 'XYZ')}

_target = None  # (original object, submesh index) while a bake renders


def active():
    return _target is not None


def camera_settings(depsgraph):
    """Replaces the render camera while baking."""
    if _target is None:
        return {}
    ob = next(i for i in depsgraph.ids if isinstance(i, bpy.types.Object) and i.original == _target[0])
    return {'moonray:camera:class': 'BakeCamera',
            'moonray:camera:bakeGeometry': f'/scene/O_{ob.as_pointer():016X}/SM_{_target[1]:04d}',
            'moonray:opaqueBackground': False}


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
    used = sorted({min(p.material_index, max(len(ob.material_slots) - 1, 0)) for p in ob.data.polygons})
    out = []
    for i, slot in enumerate(used):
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
        global _target
        ob, scene, layer = context.active_object, context.scene, context.view_layer
        s = scene.moonray
        if not ob.data.uv_layers:
            self.report({'ERROR'}, f"'{ob.name}' has no UV map")
            return {'CANCELLED'}
        _, flag, name, channels = TYPES[s.bake_type]
        r, settings = scene.render, scene.render.image_settings
        saved = [(o, k, getattr(o, k)) for o, k in (
            (r, 'resolution_x'), (r, 'resolution_y'), (r, 'resolution_percentage'), (r, 'use_border'), (r, 'filepath'),
            (r, 'use_compositing'), (r, 'use_sequencer'), (layer, flag), (layer, 'use_pass_combined'))]
        media, file_format = settings.media_type, settings.file_format
        results = {}  # image -> [colours, filled texels]
        try:
            targets = target_images(ob.evaluated_get(context.evaluated_depsgraph_get()))
            with tempfile.TemporaryDirectory(prefix='moonray_bake_') as tmp:
                r.resolution_percentage, r.use_border = 100, False
                r.use_compositing = r.use_sequencer = False
                settings.media_type = 'MULTI_LAYER_IMAGE'
                layer.use_pass_combined = True
                setattr(layer, flag, True)
                for index, image in targets:
                    r.resolution_x, r.resolution_y = image.size
                    path = str(Path(tmp) / f'{index}.exr')
                    r.filepath = path
                    _target = (ob.original, index)
                    bpy.ops.render.render(write_still=True)
                    rgb = _read_pass(path, name, channels)
                    alpha = _read_pass(path, 'Combined', 'A')[..., 0]
                    result = results.setdefault(image, [np.zeros_like(rgb), np.zeros(alpha.shape, bool)])
                    hit = alpha > 0
                    result[0][hit] = rgb[hit] / alpha[hit][:, None]  # texels at island borders are partly covered
                    result[1] |= hit
        except RuntimeError as e:
            self.report({'ERROR'}, str(e))
            return {'CANCELLED'}
        finally:
            _target = None
            settings.media_type = media
            settings.file_format = file_format
            for o, k, v in saved:
                setattr(o, k, v)
        for image, (rgb, filled) in results.items():
            if not filled.any():
                self.report({'WARNING'}, f"nothing was baked to '{image.name}': are the UVs inside 0-1?")
            if s.bake_type == 'NORMAL':
                rgb = rgb * 0.5 + 0.5
            _write(image, grow(rgb, filled, s.bake_margin))
        self.report({'INFO'}, f"Baked {len(targets)} material(s) of '{ob.name}'")
        return {'FINISHED'}
