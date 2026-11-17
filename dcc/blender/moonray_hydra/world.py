# Blender world -> hdMoonray environment, sent as the "moonray:light:/scene/World" render setting (JSON, see
# applyOverride in Light.cc). Blender's Hydra export only knows a constant colour or a single HDRI:
# - a constant Background, or one equirectangular Environment Texture (optionally turned by a Mapping node, which
#   Blender's export already applies to the dome), stays an EnvLight with Blender's values (strength, visibility);
# - anything else is translated like a material (export.py) into a map of the view direction, which hdMoonray puts
#   on a MeshLight dome: MoonRay's EnvLight only takes images, and the user chose not to bake worlds to images;
# - a MoonRay Environment node (EnvLight) sets the EnvLight's attributes directly.
import json
import math

from . import nodes
from .export import C3, FLOAT, TRANSLATORS, V, V3, Builder, _image_path


class WorldBuilder(Builder):
    """Builder for a procedural environment, evaluated on a dome around the origin: coordinates are directions."""

    def __init__(self, prefix, warn):
        super().__init__(prefix, warn=warn)
        self.translators = {**TRANSLATORS, **WORLD_TRANSLATORS}

    def direction(self):
        return self.normalize(self.position('world'))

    def generated_coords(self):
        return self.direction()

    def uv(self):
        return self.direction()

    def normal(self, space='world'):
        return self.direction()

    def observer(self):
        return self.mul(self.direction(), self.f(-1))


def _equirect_uv(b, d):
    """Blender's direction_to_equirectangular()."""
    x, y, z = (b.extract(d, i) for i in range(3))
    u = b.add(b.div(b.mul(b.binop('atan2', y, x), b.f(-1)), b.f(2 * math.pi)), b.f(0.5))
    v = b.add(b.div(b.binop('atan2', z, b.unary('sqrt', b.add(b.mul(x, x), b.mul(y, y)))), b.f(math.pi)), b.f(0.5))
    return b.combine(V3, u, v, b.f(0))


def _environment(b, n, out):
    """Environment Texture on the dome: an ImageMap looked up by direction."""
    path = _image_path(n.image)
    if not path:
        b.warn(f"Image '{n.image.name if n.image else '(none)'}' isn't saved to a file")
        return V(C3, (1.0, 0.0, 1.0))
    d = b.inp(n, 'Vector', V3, default=b.direction)
    if getattr(n, 'projection', 'EQUIRECTANGULAR') != 'EQUIRECTANGULAR':
        b.warn("Mirror ball environments are approximated as equirectangular")
    srgb = n.image.colorspace_settings.name.lower().startswith('srgb')
    return b.node('ImageMap', C3, {'texture': {'asset': path}, 'gamma': 'on' if srgb else 'off',
                                    'texture_coordinates': 'input texture coordinates',
                                    'input_texture_coordinates': _equirect_uv(b, d)})


def _sky(b, n, out):
    # MoonRay has no sky model: a rough clear-sky gradient keeps scenes lit. It is not Blender's Nishita sky.
    b.warn("Sky Texture is approximated by a gradient (MoonRay has no sky model)")
    z = b.extract(b.direction(), 2)
    sky = b.mix(V(C3, (0.6, 0.75, 1.0)), V(C3, (0.12, 0.3, 0.9)), b.clamp(b.mul(z, b.f(1.5))))
    return b.ifgreater(z, b.f(0), sky, V(C3, (0.1, 0.1, 0.1)))


# The transform Blender's Hydra export gives its world dome (row vectors): +X to world Y, +Y to Z, +Z to X.
BLENDER_DOME_XFORM = [0, 1, 0, 0, 0, 0, 1, 0, 1, 0, 0, 0, 0, 0, 0, 1]

WORLD_TRANSLATORS = {'ShaderNodeTexEnvironment': _environment, 'ShaderNodeTexImage': _environment,
                     'ShaderNodeTexSky': _sky}


def _linked_node(socket):
    while socket is not None and socket.is_linked:
        link = socket.links[0]
        if link.is_muted:
            return None
        if link.from_node.bl_idname != 'NodeReroute':
            return link.from_node
        socket = link.from_node.inputs[0]
    return None


def _rotation_only(n):
    """True for a Mapping node that only rotates: Blender's own world export turns the dome by it."""
    if any(s.is_linked for s in n.inputs if s.identifier != 'Vector'):
        return False
    loc = n.inputs['Location'].default_value if 'Location' in n.inputs else (0.0,) * 3
    if any(abs(c) > 1e-6 for c in loc) or any(abs(c - 1) > 1e-6 for c in n.inputs['Scale'].default_value):
        return False
    vec = _linked_node(n.inputs['Vector'])
    return vec is None or vec.bl_idname == 'ShaderNodeTexCoord'


def _visibility(world):
    vis = getattr(world, 'cycles_visibility', None)  # Cycles' ray visibility, when Cycles is enabled
    if vis is None:
        return {}
    params = {'visible_diffuse_reflection': vis.diffuse, 'visible_diffuse_transmission': vis.diffuse,
              'visible_glossy_reflection': vis.glossy, 'visible_glossy_transmission': vis.transmission,
              'visible_mirror_reflection': vis.glossy, 'visible_mirror_transmission': vis.transmission}
    if not vis.camera:
        params['visible_in_camera'] = 'force off'
    return params


def world_setting(world):
    """JSON for hdMoonray's "moonray:light:/scene/World" setting, or "" to keep Blender's export."""
    tree = world.node_tree if world is not None and world.use_nodes else None
    out = tree and tree.get_output_node('CYCLES')
    if not out:
        return ""
    node = _linked_node(out.inputs['Surface'])
    if node is None:
        return json.dumps({'params': {'intensity': 0.0}})
    warnings = []
    params = _visibility(world)
    result = {'params': params}
    try:
        if isinstance(node, nodes.MoonRayNode) and node.KIND == 'world':
            b = Builder('/scene/World/mr_world', warn=warnings)
            node.export(b, node.outputs[0])
            params.update(b.nodes[-1]['params'])
            # Blender doesn't place the dome for worlds it can't read: give it Blender's usual orientation.
            result['xform'] = BLENDER_DOME_XFORM
            return json.dumps(result)
        if node.bl_idname not in ('ShaderNodeBackground', 'ShaderNodeEmission'):
            warnings.append(f"world output from {node.bl_idname} isn't supported")
            return ""
        color_in, strength_in = node.inputs['Color'], node.inputs['Strength']
        src = _linked_node(color_in)
        if not strength_in.is_linked and src is None:
            params.update(texture="", color=list(color_in.default_value)[:3], intensity=strength_in.default_value)
            return json.dumps(result)
        if not strength_in.is_linked and src is not None and src.bl_idname == 'ShaderNodeTexEnvironment' \
                and _image_path(src.image) and src.projection == 'EQUIRECTANGULAR':
            vec = _linked_node(src.inputs['Vector'])
            if vec is None or vec.bl_idname == 'ShaderNodeTexCoord' or (
                    vec.bl_idname == 'ShaderNodeMapping' and _rotation_only(vec)):
                params.update(texture={'asset': _image_path(src.image)}, color=[1.0, 1.0, 1.0],
                              intensity=strength_in.default_value)
                return json.dumps(result)
        # Anything else: a procedural environment on a MeshLight dome.
        b = WorldBuilder('/scene/World/mr_world', warnings)
        color = b.mul(b.value(color_in, C3), b.value(strength_in, FLOAT))
        if color.const is not None:
            params.update(texture="", color=list(color.const), intensity=1.0)
            return json.dumps(result)
        root = next(x for x in b.nodes if x['path'] == color.ref)
        b.nodes.remove(root)
        b.nodes.append(root)  # the root last: hdMoonray's map
        # texture="": Blender's export puts a placeholder colour image on the dome, which would tint the map.
        params.update(texture="", color=[1.0, 1.0, 1.0], intensity=1.0)
        result['map'] = {'nodes': b.nodes, 'connections': b.connections}
        return json.dumps(result)
    finally:
        for w in warnings:
            print(f"MoonRay: world '{world.name}': {w}")
