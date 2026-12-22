# Blender world -> hdMoonray environment, sent as the world dome's override (host.py, Light.cc). Blender's Hydra
# export only knows a constant colour or a single HDRI:
# - a constant Background, or one equirectangular Environment Texture (optionally turned by a Mapping node, which
#   Blender's export already applies to the dome), stays an EnvLight with Blender's values (strength, visibility);
# - anything else is translated like a material (export.py) into a map of the view direction, which hdMoonray puts
#   on a MeshLight dome: MoonRay's EnvLight only takes images, and the user chose not to bake worlds to images;
# - a MoonRay Environment node (EnvLight) sets the EnvLight's attributes directly.
import math

import mathutils

from . import host, images, nodes
from .export import C3, FLOAT, TRANSLATORS, V, V3, Builder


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
    image = images.image_map(n.image, b.warn)
    if not image:
        return V(C3, (1.0, 0.0, 1.0))
    d = b.inp(n, 'Vector', V3, default=b.direction)
    if getattr(n, 'projection', 'EQUIRECTANGULAR') != 'EQUIRECTANGULAR':
        b.warn("Mirror ball environments are approximated as equirectangular")
    return b.node('ImageMap', C3, {**image, 'texture_coordinates': 'input texture coordinates',
                                    'input_texture_coordinates': _equirect_uv(b, d)})


def _perez(lam, theta, gamma):
    return (1 + lam[0] * math.exp(lam[1] / math.cos(theta))) * (1 + lam[2] * math.exp(lam[3] * gamma) +
                                                                lam[4] * math.cos(gamma) ** 2)


def _preetham(b, n):
    """Cycles' Preetham sky (sky_texture_precompute_preetham + sky_radiance_preetham), x, y and Y as one vector."""
    sun = mathutils.Vector(n.sun_direction).normalized()
    th, T = math.acos(max(-1.0, min(1.0, sun.z))), n.turbidity
    chi = (4 / 9 - T / 120) * (math.pi - 2 * th)
    zenith_Y = ((4.0453 * T - 4.9710) * math.tan(chi) - 0.2155 * T + 2.4192) * 0.06
    t1, t2, t3, T2 = th, th * th, th ** 3, T * T
    zenith_x = ((0.00166 * t3 - 0.00375 * t2 + 0.00209 * t1) * T2 +
                (-0.02903 * t3 + 0.06377 * t2 - 0.03202 * t1 + 0.00394) * T +
                (0.11693 * t3 - 0.21196 * t2 + 0.06052 * t1 + 0.25886))
    zenith_y = ((0.00275 * t3 - 0.00610 * t2 + 0.00317 * t1) * T2 +
                (-0.04214 * t3 + 0.08970 * t2 - 0.04153 * t1 + 0.00516) * T +
                (0.15346 * t3 - 0.26756 * t2 + 0.06670 * t1 + 0.26688))
    lam_Y = (0.1787 * T - 1.4630, -0.3554 * T + 0.4275, -0.0227 * T + 5.3251, 0.1206 * T - 2.5771,
             -0.0670 * T + 0.3703)
    lam_x = (-0.0193 * T - 0.2592, -0.0665 * T + 0.0008, -0.0004 * T + 0.2125, -0.0641 * T - 0.8989,
             -0.0033 * T + 0.0452)
    lam_y = (-0.0167 * T - 0.2608, -0.0950 * T + 0.0092, -0.0079 * T + 0.2102, -0.0441 * T - 1.6537,
             -0.0109 * T + 0.0529)
    lams = (lam_x, lam_y, lam_Y)
    zenith = [z / _perez(lam, 0.0, th) for z, lam in zip((zenith_x, zenith_y, zenith_Y), lams)]
    vec = lambda i: V(V3, tuple(lam[i] for lam in lams))  # noqa: E731

    d = b.normalize(b.inp(n, 'Vector', V3, default=b.direction))
    cos_theta = b.binop('max', b.extract(d, 2), b.f(math.sin(0.001)))  # theta clamped to the horizon
    cos_gamma = b.clamp(b.dot(d, V(V3, tuple(sun))), -1.0, 1.0)
    gamma = b.unary('acos', cos_gamma)
    f1 = b.add(b.mul(vec(0), b.unary('exp', b.div(vec(1), cos_theta))), b.f(1))
    f2 = b.add(b.add(b.mul(vec(2), b.unary('exp', b.mul(vec(3), gamma))), b.mul(vec(4), b.mul(cos_gamma, cos_gamma))),
               b.f(1))
    xyY = b.mul(b.mul(f1, f2), V(V3, tuple(zenith)))
    x, y, Y = (b.extract(xyY, i) for i in range(3))
    k = b.div(Y, y)
    xyz = b.combine(V3, b.mul(x, k), Y, b.mul(b.sub(b.sub(b.f(1), x), y), k))
    rows = list(zip(*(mathutils.Color(c).from_xyz_d65_to_scene_linear() for c in ((1, 0, 0), (0, 1, 0), (0, 0, 1)))))
    rgb = b.combine(C3, *(b.dot(xyz, V(V3, tuple(r))) for r in rows))
    return b.binop('max', rgb, b.f(0))


def _sky(b, n, out):
    if n.sky_type == 'PREETHAM':
        return _preetham(b, n)
    # MoonRay has no sky model for the others (precomputed scattering, or Hosek-Wilkie's tables, which Python can't
    # reach): a rough clear-sky gradient keeps scenes lit.
    b.warn(f"Sky Texture {n.sky_type} is approximated by a gradient (MoonRay has no sky model)")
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


def _override(world):
    """The world dome's override, or None to keep Blender's export."""
    tree = world.node_tree if world is not None and world.use_nodes else None
    out = tree and tree.get_output_node('CYCLES')
    if not out:
        return None
    node = _linked_node(out.inputs['Surface'])
    if node is None:
        return {'params': {'intensity': 0.0}}
    warnings = []
    params = _visibility(world)
    result = {'params': params}
    try:
        if isinstance(node, nodes.MoonRayNode) and node.KIND == 'world':
            b = Builder(f'{host.WORLD}/mr_world', warn=warnings)
            params.update(b.network(node.export(b, node.outputs[0]))['nodes'][-1]['params'])
            # Blender doesn't place the dome for worlds it can't read: give it Blender's usual orientation.
            # MoonRay's texture_rotation spins the image in its own plane, which tears an environment map: turn the dome
            # around the vertical axis instead.
            turn = mathutils.Matrix.Rotation(math.radians(params.pop('texture_rotation', 0.0)), 4, 'Z')
            dome = mathutils.Matrix([BLENDER_DOME_XFORM[i:i + 4] for i in range(0, 16, 4)])
            result['xform'] = [c for row in dome @ turn.transposed() for c in row]
            return result
        if node.bl_idname not in ('ShaderNodeBackground', 'ShaderNodeEmission'):
            warnings.append(f"world output from {node.bl_idname} isn't supported")
            return None
        color_in, strength_in = node.inputs['Color'], node.inputs['Strength']
        src = _linked_node(color_in)
        if not strength_in.is_linked and src is None:
            params.update(texture="", color=list(color_in.default_value)[:3], intensity=strength_in.default_value)
            return result
        if not strength_in.is_linked and src is not None and src.bl_idname == 'ShaderNodeTexEnvironment' \
                and src.projection == 'EQUIRECTANGULAR':
            vec = _linked_node(src.inputs['Vector'])
            plain = vec is None or vec.bl_idname == 'ShaderNodeTexCoord' or (
                vec.bl_idname == 'ShaderNodeMapping' and _rotation_only(vec))
            # Without a warning: an image the EnvLight can't take goes on to the ImageMap below, which gives its own.
            texture = plain and images.texture(src.image, lambda message: None)
            if texture:
                params.update(texture=texture, color=[1.0, 1.0, 1.0],
                              intensity=strength_in.default_value)
                return result
        # Anything else: a procedural environment on a MeshLight dome.
        b = WorldBuilder(f'{host.WORLD}/mr_world', warnings)
        color = b.mul(b.value(color_in, C3), b.value(strength_in, FLOAT))
        if color.const is not None:
            params.update(texture="", color=list(color.const), intensity=1.0)
            return result
        for name in sorted({name for name, _ in b.reads}):
            b.warn(f"attribute '{name}' isn't available in a world; using its default")
        # texture="": Blender's export puts a placeholder colour image on the dome, which would tint the map.
        params.update(texture="", color=[1.0, 1.0, 1.0], intensity=1.0)
        result['map'] = b.network(color)
        return result
    finally:
        for w in warnings:
            print(f"MoonRay: world '{world.name}': {w}")


def world_overrides(depsgraph):
    try:
        override = _override(depsgraph.scene_eval.world)
    except Exception as e:  # never lose the render over the world: fall back to Blender's export
        print(f"MoonRay: the world couldn't be translated ({e!r}); using Blender's export")
        override = None
    return {'light': {host.WORLD: override}}
