# Blender shader node trees -> hdMoonray material networks.
#
# Blender's Hydra export turns node trees into MaterialX, but drops many nodes (Voronoi, Brick, Magic, Color Ramp,
# Attribute, Bump, hair, volumes...) and knows nothing of MoonRay's own shader nodes (nodes.py). The extension builds
# the network itself instead: MoonRay materials (DwaBaseMaterial...) for shader nodes, MaterialX pattern nodes
# (MoonRay's materialx_shaders, ND_*) and MoonRay maps for everything else. It goes to hdMoonray as the
# material's override (host.py; see networkFromJson in Material.cc), which replaces Blender's network per terminal
# (surface, volume, displacement).
import colorsys
import functools
import math
import re

import bpy

from . import catalogue, host, images, nodes

FLOAT, V2, V3, C3, C4 = 'float', 'vector2', 'vector3', 'color3', 'color4'
SIZE = {FLOAT: 1, V2: 2, V3: 3, C3: 3, C4: 4}
LUMINANCE = (0.2126, 0.7152, 0.0722)  # Blender's linear Rec.709 luminance, for colour -> float
# Blender socket types -> V types.
SOCKET_TYPES = {'VALUE': FLOAT, 'INT': FLOAT, 'BOOLEAN': FLOAT, 'RGBA': C3, 'VECTOR': V3, 'SHADER': 'shader'}
# Ops with an ND_<op>_<type>FA variant (vector or colour op float).
FA_OPS = {'add', 'subtract', 'multiply', 'divide', 'modulo', 'power', 'max', 'min'}
# Ops without an ND_<op>_color3.
VECTOR_OPS = {'sin', 'cos', 'tan', 'sqrt', 'exp', 'ln', 'asin', 'acos'}


FLT_MAX = 3.4028234663852886e38


def _modulo(x, y):
    return x - y * math.floor(x / y) if y else 0.0


def _finite(fn, *args):
    """fn(*args) in float's range: Cycles gets infinity beyond it, which JSON can't hold, so the largest float."""
    try:
        return max(-FLT_MAX, min(FLT_MAX, fn(*args)))
    except OverflowError:
        return FLT_MAX


def _power(x, y):
    """Cycles' safe_powf."""
    if y == 0:
        return 1.0
    if x == 0 or (x < 0 and not float(y).is_integer()):
        return 0.0
    return _finite(math.pow, abs(x), y) * (-1 if x < 0 and y % 2 else 1)


PY_BINARY = {'add': lambda x, y: x + y, 'subtract': lambda x, y: x - y, 'multiply': lambda x, y: x * y,
             'divide': lambda x, y: x / y if y else 0.0, 'min': min, 'max': max, 'modulo': _modulo,
             'power': _power, 'atan2': math.atan2}
PY_UNARY = {'sin': math.sin, 'cos': math.cos, 'tan': math.tan, 'absval': abs, 'floor': math.floor,
            'ceil': math.ceil, 'round': lambda x: math.floor(x + 0.5), 'sqrt': lambda x: math.sqrt(max(x, 0.0)),
            'exp': lambda x: _finite(math.exp, x), 'ln': lambda x: math.log(x) if x > 0 else 0.0,
            'sign': lambda x: (x > 0) - (x < 0),
            'asin': lambda x: math.asin(max(-1.0, min(1.0, x))), 'acos': lambda x: math.acos(max(-1.0, min(1.0, x)))}


def _hsv_to_rgb(c):
    """Cycles' hsv_to_rgb(): a hue outside 0-1 doesn't wrap like colorsys'."""
    h, s, v = c
    return colorsys.hsv_to_rgb(h, s, v) if 0 <= h <= 1 else (v, v * (1 - s), v * (1 - s * (h * 6 % 1)))


PY_COLOR = {'rgbtohsv': lambda c: colorsys.rgb_to_hsv(*c) if max(c) else (0.0, 0.0, 0.0), 'hsvtorgb': _hsv_to_rgb}


class V:
    """A typed value: a constant (float or tuple) or the output of a network node (ref = node path).
    Types: float, vector2, vector3, color3, color4, and shader, volume, normal, displacement for MoonRay objects."""
    __slots__ = ('t', 'const', 'ref')

    def __init__(self, t, const=None, ref=None):
        self.t, self.const, self.ref = t, const, ref

    def __repr__(self):
        return f'V({self.t}, {self.ref or self.const})'


def const(value, t):
    if t == FLOAT:
        return V(FLOAT, float(value if not isinstance(value, (tuple, list)) else value[0]))
    v = [float(c) for c in (value if isinstance(value, (tuple, list)) else [value] * SIZE[t])]
    return V(t, tuple((v + [v[-1] if v else 0.0] * 4)[:SIZE[t]]))


def _cast_const(v, t):
    c = v.const
    if t == FLOAT:
        if v.t == FLOAT:
            return V(FLOAT, c)
        if v.t in (C3, C4):
            return V(FLOAT, sum(a * b for a, b in zip(c, LUMINANCE)))
        return V(FLOAT, sum(c) / len(c))  # Blender: vector -> float is the average
    if v.t == FLOAT:
        return const(c, t)
    out = list(c)[:SIZE[t]]
    out += [1.0 if t == C4 and len(out) == 3 else 0.0] * (SIZE[t] - len(out))
    return V(t, tuple(out))


def feeding(socket):
    """The link that feeds an input socket, behind any reroutes, or None. Its node may be muted: that is up to the
    caller."""
    while socket.is_linked:
        link = socket.links[0]
        if not link.is_valid or link.is_muted:
            return None
        if link.from_node.bl_idname != 'NodeReroute':
            return link
        socket = link.from_node.inputs[0]
    return None


class Builder:
    """One terminal's network: node() and what builds on it add to it, network() gives it. reads: the (attribute name,
    primvar kind) pairs its nodes read, which objects.py sends."""

    def __init__(self, prefix, generated=None, warn=None):
        self.prefix, self.generated = prefix, generated  # generated(): the material's _texture_spaces()
        self._nodes, self._connections, self.uses_moonray, self.reads = [], [], False, set()
        self._spare = set()  # paths of nodes left behind by edits: dropped unless something else uses them
        self.done, self.names, self.groups, self.hint = {}, set(), [], 'n'
        self.warnings = warn if warn is not None else []
        self.translators = None  # bl_idname -> translator; None: TRANSLATORS
        self.volume_grid = None  # density_grid() while translating a volume
        self.converted = {}  # (ref of a to_world/to_render result, its source space) -> the value converted

    # -- network --------------------------------------------------------------------------------------------
    def _path(self, base):
        name, i = base, 1
        while name in self.names:
            name, i = f'{base}_{i}', i + 1
        self.names.add(name)
        return f'{self.prefix}/{name}'

    def node(self, cls, t, params):
        """Adds a MoonRay node; params are V, plain constants or None (default). Returns its output."""
        path = self._path(re.sub(r'\W', '_', self.hint) or 'n')
        meta = catalogue.SHADERS[cls].attrs if cls in catalogue.SHADERS else None
        p = {}
        for k, v in params.items():
            if v is None:
                continue
            if isinstance(v, V):
                if v.ref:
                    if meta and k in meta and not (meta[k].get('bindable') or 'socket' in meta[k]):
                        self.warn(f"{cls}.{k} can't take a texture; using its default")
                        continue
                    self._connections.append([v.ref, 'out', path, k])
                    continue
                v = v.const
            p[k] = list(v) if isinstance(v, tuple) else v
        self._nodes.append({'path': path, 'type': cls, 'params': p})
        return V(t, ref=path)

    def nd(self, op, t, suffix=None, **inputs):
        return self.node(f'ND_{op}_{suffix or t}', t, inputs)

    def warn(self, msg):
        if msg not in self.warnings:
            self.warnings.append(msg)

    def network(self, root):
        """The finished network of a root value, for hdMoonray: its terminal is the last node."""
        used, ahead = set(), [root.ref]
        while ahead:
            path = ahead.pop()
            if path not in used:
                used.add(path)
                ahead += [c[0] for c in self._connections if c[2] == path]
        unused = self._spare - used
        nodes = [n for n in self._nodes if n['path'] not in unused and n['path'] != root.ref]
        return {'nodes': nodes + [self._find(root.ref)],
                'connections': [c for c in self._connections if c[2] not in unused]}

    def _find(self, path):
        return next(n for n in self._nodes if n['path'] == path)

    def _get(self, node, attr, t, default):
        """A node's attribute, as set by node()."""
        bound = next((c for c in self._connections if c[2] == node['path'] and c[3] == attr), None)
        return V(t, ref=bound[0]) if bound else const(node['params'].get(attr, default), t)

    def _set(self, node, attr, v):
        self._connections[:] = [c for c in self._connections if c[2] != node['path'] or c[3] != attr]
        node['params'].pop(attr, None)
        if v.ref:
            self._connections.append([v.ref, 'out', node['path'], attr])
        else:
            node['params'][attr] = list(v.const) if isinstance(v.const, tuple) else v.const

    # -- edits of translated materials ------------------------------------------------------------------------
    def scale_presence(self, shader, presence):
        """The material with its presence multiplied. Other uses of shader, before or after, keep it as it was."""
        node = self._find(shader.ref)
        if node['type'] not in ('DwaBaseMaterial', 'DwaToonMaterial', 'DwaEmissiveMaterial', 'HairMaterial_v3'):
            return self.node('DwaMixMaterial', 'shader', {
                'material0': self.node('DwaBaseMaterial', 'shader', {'presence': 0.0}), 'material1': shader,
                'mix': presence})
        # The unscaled material moves to a copy: what is connected to it already, and shader itself, which
        # translators may hold and emit() gives again.
        scaled = V('shader', ref=shader.ref)
        shader.ref = self._path(node['path'].rsplit('/', 1)[1] + '_unscaled')
        self._spare.add(shader.ref)
        self._nodes.append({**node, 'path': shader.ref, 'params': dict(node['params'])})
        for c in self._connections:
            if c[0] == scaled.ref:
                c[0] = shader.ref
        self._connections += [[c[0], c[1], shader.ref, c[3]] for c in self._connections if c[2] == scaled.ref]
        old = self._get(node, 'presence', FLOAT, 1.0)
        self._set(node, 'presence', presence if old.const == 1.0 else self.mul(old, presence))
        return scaled

    def add_emission(self, shader, emitter):
        """The material with an emission material added to every material under it (through mixes and ray switches), or
        None if emitter isn't one or a material can't emit. Both given ones stay as they are, for their other uses."""
        source, copies = self._find(emitter.ref), {}
        if source['type'] != 'DwaEmissiveMaterial' or self._get(source, 'presence', FLOAT, 1.0).const != 1.0:
            return None

        def inputs(path):
            return [c for c in self._connections if c[2] == path and 'material' in c[3]]

        def can_emit(path):
            kind = self._find(path)['type']
            return kind in ('DwaBaseMaterial', 'DwaToonMaterial', 'DwaEmissiveMaterial') or (
                kind in ('DwaMixMaterial', 'RaySwitchMaterial') and all(can_emit(c[0]) for c in inputs(path)))

        def emission(x):
            return self._get(x, 'emission', C3, catalogue.SHADERS[x['type']].attrs['emission']['default'])

        def add(path):
            if path in copies:
                return copies[path]
            x = self._find(path)
            x = {**x, 'path': self._path(path.rsplit('/', 1)[1]), 'params': dict(x['params'])}
            copies[path] = x['path']
            self._spare.add(path)
            self._nodes.append(x)
            self._connections += [[c[0], c[1], x['path'], c[3]] for c in self._connections if c[2] == path]
            if x['type'] in ('DwaMixMaterial', 'RaySwitchMaterial'):
                for c in inputs(x['path']):
                    c[0] = add(c[0])
                return x['path']
            emits = x['type'] == 'DwaEmissiveMaterial' or x['params'].get('show_emission')
            self._set(x, 'emission', self.add(emission(x), emission(source)) if emits else emission(source))
            if x['type'] != 'DwaEmissiveMaterial':
                x['params']['show_emission'] = True
            return x['path']

        if not can_emit(shader.ref):
            return None
        self._spare.add(emitter.ref)
        return V('shader', ref=add(shader.ref))

    # -- typed helpers ----------------------------------------------------------------------------------------
    def cast(self, v, t):
        if v is None or v.t == t:
            return v
        if v.t not in SIZE or t not in SIZE:
            return None
        if v.const is not None:
            return _cast_const(v, t)
        if t == FLOAT:
            if v.t == V2:
                return self.nd('extract', FLOAT, 'vector2', **{'in': v, 'index': 0})
            weights = LUMINANCE if v.t in (C3, C4) else (1 / 3,) * 3
            return self.nd('dotproduct', FLOAT, 'vector3', in1=self.cast(v, V3), in2=V(V3, weights))
        if v.t == C4 and t != C3:
            v = self.cast(v, C3)
        return self.nd('convert', t, f'{v.t}_{t}', **{'in': v})

    def binop(self, op, a, b, t=None):
        t = t or (a.t if SIZE.get(a.t, 1) >= SIZE.get(b.t, 1) else b.t)
        if op == 'power' and a.const is None:
            # Cycles' safe_powf: 0 for negative bases (exact for non-integer exponents), never NaN.
            if t in (V3, C3):
                bb = self.cast(b, t) if b.t != FLOAT else b
                return self.combine(t, *(self.binop('power', self.extract(self.cast(a, t), i),
                                                    bb if bb.t == FLOAT else self.extract(bb, i)) for i in range(3)))
            r = self._nd_binop('power', self.binop('max', a, self.f(1e-30)), b, t)
            return self.ifgreater(a, self.f(0), r, const(0.0, r.t)) if a.t == FLOAT else r
        if a.const is not None and b.const is not None and op in PY_BINARY:
            ca, cb = _cast_const(a, t).const, _cast_const(b, t).const
            if t == FLOAT:
                return V(FLOAT, float(PY_BINARY[op](ca, cb)))
            return V(t, tuple(float(PY_BINARY[op](x, y)) for x, y in zip(ca, cb)))
        return self._nd_binop(op, a, b, t)

    def _nd_binop(self, op, a, b, t):
        if t != FLOAT and b.t == FLOAT and op in FA_OPS:
            return self.nd(op, t, f'{t}FA', in1=self.cast(a, t), in2=b)
        return self.nd(op, t, in1=self.cast(a, t), in2=self.cast(b, t))

    def unary(self, op, a):
        if a.const is None and op in ('sqrt', 'ln', 'asin', 'acos'):
            # Blender's safe versions: clamp into the domain instead of producing NaN.
            a = self.clamp(a, -1.0, 1.0) if op in ('asin', 'acos') else self.binop('max', a, self.f(1e-30 if op == 'ln' else 0.0))
        if a.const is not None and op in PY_UNARY:
            if a.t == FLOAT:
                return V(FLOAT, float(PY_UNARY[op](a.const)))
            return V(a.t, tuple(float(PY_UNARY[op](x)) for x in a.const))
        if a.const is not None and op in PY_COLOR:
            return V(a.t, PY_COLOR[op](a.const))
        if a.t == C3 and op in VECTOR_OPS:
            return self.cast(self.unary(op, self.cast(a, V3)), C3)
        return self.nd(op, a.t, **{'in': a})

    def add(self, a, b): return self.binop('add', a, b)
    def sub(self, a, b): return self.binop('subtract', a, b)
    def mul(self, a, b): return self.binop('multiply', a, b)
    def div(self, a, b): return self.binop('divide', a, b)

    def f(self, x):
        return V(FLOAT, float(x))

    def mix(self, a, b, fac, t=None, bounded=True):
        """a * (1 - fac) + b * fac. bounded=False: a linked fac may be outside 0-1."""
        t = t or (a.t if SIZE.get(a.t, 1) >= SIZE.get(b.t, 1) else b.t)
        fac = self.cast(fac, FLOAT)
        if fac.const is not None:
            if fac.const == 0:
                return self.cast(a, t)
            if fac.const == 1:
                return self.cast(b, t)
            bounded = 0 < fac.const < 1
        if all(v.const is not None for v in (a, b, fac)):
            return self.add(self.mul(self.cast(a, t), self.f(1 - fac.const)), self.mul(self.cast(b, t), fac))
        if not bounded and t != V3:  # ND_mix clamps floats and colours to 0, but not vectors
            return self.cast(self.mix(self.cast(a, t), self.cast(b, t), fac, V3), t)
        return self.nd('mix', t, bg=self.cast(a, t), fg=self.cast(b, t), mix=fac)

    def clamp(self, v, lo=0.0, hi=1.0):
        lo, hi = (x if isinstance(x, V) else self.f(x) for x in (lo, hi))
        if all(x.const is not None for x in (v, lo, hi)) and v.t == FLOAT:
            return self.f(min(max(v.const, lo.const), hi.const))
        return self.binop('min', self.binop('max', v, lo), hi)

    def extract(self, v, i):
        if v.const is not None:
            return self.f(v.const[i])
        return self.nd('extract', FLOAT, v.t, **{'in': v, 'index': i})

    def combine(self, t, *parts):
        if all(p.const is not None for p in parts):
            return V(t, tuple(p.const for p in parts))
        return self.nd('combine3', t, in1=parts[0], in2=parts[1], in3=parts[2])

    def dot(self, a, b):
        a, b = self.cast(a, V3), self.cast(b, V3)
        if a.const is not None and b.const is not None:
            return self.f(sum(x * y for x, y in zip(a.const, b.const)))
        return self.nd('dotproduct', FLOAT, 'vector3', in1=a, in2=b)

    def length(self, v):
        v = self.cast(v, V3)
        if v.const is not None:
            return self.f(math.hypot(*v.const))
        return self.nd('magnitude', FLOAT, 'vector3', **{'in': v})

    def normalize(self, v):
        v = self.cast(v, V3)
        if v.const is not None:
            return self.div(v, self.length(v))
        return self.nd('normalize', V3, **{'in': v})

    def ifgreater(self, value1, value2, in1, in2, t=None):
        """in1 if value1 > value2 else in2."""
        t = t or (in1.t if SIZE.get(in1.t, 1) >= SIZE.get(in2.t, 1) else in2.t)
        value1, value2 = self.cast(value1, FLOAT), self.cast(value2, FLOAT)
        if value1.const is not None and value2.const is not None:
            return self.cast(in1 if value1.const > value2.const else in2, t)
        return self.nd('ifgreater', t, value1=value1, value2=value2, in1=self.cast(in1, t), in2=self.cast(in2, t))

    def unless_zero(self, c, r, other):
        """r where c isn't 0, else other (Cycles' guards), per channel if c has more than one."""
        if c.const is not None and all(c.const if isinstance(c.const, tuple) else (c.const,)):
            return r
        if c.t == FLOAT:
            return self.ifgreater(self.unary('absval', c), self.f(0), r, other)
        return self.combine(r.t, *(self.unless_zero(*(self.extract(v, i) for v in (c, r, other))) for i in range(3)))

    def normal_map(self, v):
        """A Blender normal (vector) as a MoonRay NormalMap object, for input_normal and friends."""
        if v is None or v.t == 'normal':
            return v
        if v.t not in SIZE:
            return None
        return self.node('RgbToNormalMap', 'normal', {'input': self.cast(self.to_render(v), C3)})

    def link(self, v, kind):
        """A value for a MoonRay SceneObject attribute of the given kind (nodes.LINK_SOCKETS), or None."""
        if v is None:
            return None
        if kind == 'normal':
            return self.normal_map(v)
        if kind == 'map':
            return v if v.ref and v.t in SIZE else None
        want = {'material': 'shader', 'volume': 'volume', 'displacement': 'displacement'}[kind]
        if kind == 'material' and v.t in SIZE:
            v = emission_material(self, v)  # Cycles: a colour into a shader socket is an emitter
        return v if v.t == want else None

    # -- geometry ---------------------------------------------------------------------------------------------
    def position(self, space='object'):
        return self.nd('position', V3, space=space)

    def generated_coords(self):
        p = self.position('object')
        transform = self.generated and self.generated()
        if transform:
            offset, scale, _ = transform
            p = self.add(self.mul(p, V(V3, scale)), V(V3, offset))
        return p

    def read(self, name, *kinds):
        """Records that a node reads a geometry, object or view layer attribute, as these primvar kinds."""
        if name:
            self.reads.update((name, k) for k in kinds)

    def primvar(self, name, kind, default=None):
        """An attribute's value (kind: color, float, vec2), or a colour attribute's alpha."""
        self.read(name, kind)
        return self.nd('geompropvalue', {'color': C3, 'vec2': V2, 'float': FLOAT, 'alpha': FLOAT}[kind],
                       geomprop=alpha_name(name) if kind == 'alpha' else name, default=default)

    def uv(self):
        return self.cast(self.nd('texcoord', V2, index=0), V3)

    def normal(self, space='world'):
        return self.nd('normal', V3, space=space)

    def observer(self):
        """Unit vector from the shading point towards the viewer, in world space."""
        return self.to_world(self.cast(self.node('AttributeMap', C3, {'map_type': 'observer direction'}), V3))

    # MoonRay's render space is the render camera's frame (pbr::Scene: render2world = the camera's xform), Cycles'
    # shader space is world space. Translated vectors are world space like Cycles'; render-space sources (observer
    # direction, ND_normalmap, ND_bump) go through to_world, render-space inputs (input_normal, ND_bump's normal)
    # through to_render.
    def to_world(self, v):
        return self._convert(v, 'render', 'world')

    def to_render(self, v):
        return self._convert(v, 'world', 'render')

    def _convert(self, v, src, dst):
        if v is None or v.t not in SIZE:
            return v
        back = self.converted.get((v.ref, dst))
        if back is not None:  # converted the other way here: use the original
            return back
        # shortcut: a vector transform; equals the normal one while the camera isn't scaled or sheared.
        r = self.cast(self.node('TransformSpaceMap', C3, {'input': self.cast(v, V3), 'input_type': 'vector',
                                                           'from_space': src, 'to_space': dst}), V3)
        self.converted[(r.ref, src)] = v
        return r

    # -- walking the Blender tree ----------------------------------------------------------------------------
    def source(self, socket):
        """The V feeding an input socket, exporting upstream nodes first; None if unconnected."""
        link = feeding(socket)
        if link is None:
            return None
        if link.from_node.bl_idname == 'NodeGroupInput':
            return self._group_input(link.from_socket)
        return self.emit(link.from_node, link.from_socket)

    def _group_input(self, socket):
        if not self.groups:
            return None
        group = self.groups.pop()
        try:
            outer = _socket(group, socket.identifier, inputs=True)
            return self.value(outer) if outer is not None else None
        finally:
            self.groups.append(group)

    def emit(self, node, output):
        key = (tuple(g.name for g in self.groups), node.name, output.identifier)
        if key not in self.done:
            self.done[key] = None  # cycle guard
            hint = self.hint
            self.hint = '_'.join([g.name for g in self.groups] + [node.name])
            try:
                self.done[key] = self._emit(node, output)
            finally:
                self.hint = hint
        return self.done[key]

    def _emit(self, node, output):
        if node.mute:
            # Muted nodes pass their first matching input through, like Blender.
            for s in node.inputs:
                if s.type == output.type and s.enabled:
                    return self.value(s)
            return None
        if isinstance(node, nodes.MoonRayNode):
            self.uses_moonray = True
            return node.export(self, output)
        if node.bl_idname == 'ShaderNodeGroup':
            return self._group(node, output)
        fn = (self.translators or TRANSLATORS).get(node.bl_idname)
        if fn is None:
            self.warn(f"{node.bl_idname} ('{node.name}') isn't supported")
            return None
        return fn(self, node, output)

    def _group(self, node, output):
        tree = node.node_tree
        out = tree and next((n for n in tree.nodes if n.bl_idname == 'NodeGroupOutput' and n.is_active_output),
                            None)
        if out is None:
            return None
        inner = _socket(out, output.identifier, inputs=True)
        if inner is None:
            return None
        self.groups.append(node)
        try:
            return self.value(inner)
        finally:
            self.groups.pop()

    def value(self, socket, t=None, default=None):
        """An input socket's value: what's linked to it, else default() (for implicit inputs such as texture
        coordinates), else its own value. Cast to t if given."""
        v = self.source(socket) if socket is not None else None
        if v is None and default is not None and (socket is None or socket.hide_value or not
                                                   hasattr(socket, 'default_value')):
            v = default()
        if v is None and socket is not None and hasattr(socket, 'default_value'):
            st = SOCKET_TYPES.get(socket.type)
            dv = socket.default_value
            if st in SIZE:
                v = const(dv if not hasattr(dv, '__len__') else tuple(dv), st)
        return self.cast(v, t) if (v is not None and t) else v

    def inp(self, node, key, t=None, default=None):
        return self.value(_socket(node, key, inputs=True), t, default)


def _socket(node, key, inputs):
    sockets = node.inputs if inputs else node.outputs
    for s in sockets:
        if s.identifier == key:
            return s
    for s in sockets:
        if s.name == key and s.enabled:
            return s
    return None


# --- shaders ------------------------------------------------------------------------------------------------

TRANSLATORS = {}


def translator(*idnames):
    def register(fn):
        for i in idnames:
            TRANSLATORS[i] = fn
        return fn
    return register


def _const_or_default(b, v, default, what):
    """For MoonRay attributes that can't be bound: a constant, or the default with a warning."""
    if v is None:
        return default
    if v.const is not None:
        return v.const
    b.warn(f"{what} can't take a texture in MoonRay; using {default}")
    return default


# DwaBase fuzz covers far more than Cycles' sheen at the same weight (tests/blender_materials.py).
SHEEN_GAIN = 0.2


def _dwa_base(b, params):
    return b.node('DwaBaseMaterial', 'shader', params)


def emission_material(b, color, strength=None):
    c = b.cast(color, C3)
    if strength is not None:
        c = b.mul(c, b.cast(strength, FLOAT))
    return b.node('DwaEmissiveMaterial', 'shader', {'emission': c})


@translator('ShaderNodeBsdfPrincipled')
def principled(b, n, out):
    base = b.inp(n, 'Base Color', C3)
    p = {'albedo': base, 'metallic': b.inp(n, 'Metallic', FLOAT), 'metallic_color': base,
         'roughness': b.inp(n, 'Roughness', FLOAT), 'presence': b.inp(n, 'Alpha', FLOAT),
         'diffuse_roughness': b.inp(n, 'Diffuse Roughness', FLOAT),
         'refractive_index': _const_or_default(b, b.inp(n, 'IOR', FLOAT), 1.5, "Principled IOR"),
         'input_normal': b.normal_map(b.source(_socket(n, 'Normal', True))),
         'thin_geometry': bool(_const_or_default(b, b.inp(n, 'Thin Wall', FLOAT), 0.0, "Thin Wall")),
         'specular_model': 'GGX'}
    # Specular IOR Level 0.5 is the IOR's own reflectance: MoonRay's specular weight 1.
    p['specular'], metallic = b.mul(b.inp(n, 'Specular IOR Level', FLOAT), b.f(2.0)), p['metallic']
    if (p['specular'].ref or p['specular'].const < 1) and metallic.const != 0:
        # The level doesn't count for metal, but MoonRay's metal has the weight specular * metallic.
        p['specular'] = b.binop('max', p['specular'], metallic)
        p['metallic'] = b.div(metallic, b.binop('max', b.binop('min', p['specular'], b.f(1)), b.f(1e-6)))
        if p['metallic'].const == 1 and metallic.const < 1:
            p['metallic'] = b.f(0.9999)  # a constant 1 turns the diffuse part off
    # Blender tints metals' edges with Specular Tint (F82), MoonRay with metallic_edge_color.
    p['metallic_edge_color'] = b.inp(n, 'Specular Tint', C3)
    p['anisotropy'] = b.inp(n, 'Anisotropic', FLOAT)
    p['transmission'] = b.inp(n, 'Transmission Weight', FLOAT)
    p['transmission_color'] = base
    abbe = b.inp(n, 'Transmission Dispersion Scale', FLOAT)
    if abbe.ref or (abbe.const or 0) > 0:
        p['use_dispersion'] = True
        p['dispersion_abbe_number'] = _const_or_default(
            b, b.inp(n, 'Transmission Dispersion Abbe Number', FLOAT), 20.0, "Dispersion Abbe number")
    sss = b.inp(n, 'Subsurface Weight', FLOAT)
    if sss.ref or sss.const > 0:
        radius = b.inp(n, 'Subsurface Radius', V3)
        scale = b.inp(n, 'Subsurface Scale', FLOAT)
        if radius.const is not None:
            r = max(max(radius.const), 1e-6)
            p['scattering_color'] = V(C3, tuple(c / r for c in radius.const))
            p['scattering_radius'] = b.mul(b.mul(scale, b.f(r)), sss)
        else:
            p['scattering_color'] = b.cast(radius, C3)
            p['scattering_radius'] = b.mul(scale, sss)
        p['bssrdf'] = 'random walk' if n.subsurface_method.startswith('RANDOM_WALK') else 'normalized diffusion'
    coat = b.inp(n, 'Coat Weight', FLOAT)
    if coat.ref or coat.const > 0:
        p.update(show_clearcoat=True, clearcoat=coat, clearcoat_roughness=b.inp(n, 'Coat Roughness', FLOAT),
                 clearcoat_refractive_index=_const_or_default(b, b.inp(n, 'Coat IOR', FLOAT), 1.5, "Coat IOR"),
                 clearcoat_attenuation_color=b.inp(n, 'Coat Tint', C3))
        tint = p['clearcoat_attenuation_color']
        if tint.ref or tint.const != (1.0, 1.0, 1.0):
            p['clearcoat_thickness'] = 0.5  # MoonRay tints by the way in and out: once head-on, like Cycles
        coat_normal = b.normal_map(b.source(_socket(n, 'Coat Normal', True)))
        if coat_normal is not None:
            p.update(use_independent_clearcoat_normal=True, independent_clearcoat_normal=coat_normal)
    sheen = b.inp(n, 'Sheen Weight', FLOAT)
    if sheen.ref or sheen.const > 0:
        p.update(show_fuzz=True, fuzz=b.mul(sheen, b.f(SHEEN_GAIN)), fuzz_roughness=b.inp(n, 'Sheen Roughness', FLOAT),
                 fuzz_albedo=b.inp(n, 'Sheen Tint', C3))
    strength = b.inp(n, 'Emission Strength', FLOAT)
    if strength.ref or strength.const > 0:
        p.update(show_emission=True, emission=b.mul(b.inp(n, 'Emission Color', C3), strength))
    film = b.inp(n, 'Thin Film Thickness', FLOAT)
    if film.ref or film.const > 0:
        b.warn("Thin film isn't supported")
    return _dwa_base(b, p)


@translator('ShaderNodeBsdfDiffuse')
def diffuse(b, n, out):
    return _dwa_base(b, {'albedo': b.inp(n, 'Color', C3), 'diffuse_roughness': b.inp(n, 'Roughness', FLOAT),
                         'show_specular': False, 'specular': 0.0,
                         'input_normal': b.normal_map(b.source(_socket(n, 'Normal', True)))})


@translator('ShaderNodeBsdfAnisotropic', 'ShaderNodeBsdfGlossy')
def glossy(b, n, out):
    color = b.inp(n, 'Color', C3)
    return _dwa_base(b, {'show_diffuse': False, 'metallic': 1.0, 'metallic_color': color,
                         'metallic_edge_color': color, 'roughness': b.inp(n, 'Roughness', FLOAT),
                         'anisotropy': b.inp(n, 'Anisotropy', FLOAT),
                         'input_normal': b.normal_map(b.source(_socket(n, 'Normal', True)))})


@translator('ShaderNodeBsdfMetallic')
def metallic(b, n, out):
    return _dwa_base(b, {'show_diffuse': False, 'metallic': 1.0, 'metallic_color': b.inp(n, 'Base Color', C3),
                         'metallic_edge_color': b.inp(n, 'Edge Tint', C3),
                         'roughness': b.inp(n, 'Roughness', FLOAT), 'anisotropy': b.inp(n, 'Anisotropy', FLOAT),
                         'input_normal': b.normal_map(b.source(_socket(n, 'Normal', True)))})


@translator('ShaderNodeBsdfGlass', 'ShaderNodeBsdfRefraction')
def glass(b, n, out):
    return _dwa_base(b, {'show_diffuse': False, 'transmission': 1.0, 'transmission_color': b.inp(n, 'Color', C3),
                         'roughness': b.inp(n, 'Roughness', FLOAT),
                         'refractive_index': _const_or_default(b, b.inp(n, 'IOR', FLOAT), 1.5, "Glass IOR"),
                         'specular': 1.0 if n.bl_idname == 'ShaderNodeBsdfGlass' else 0.0,
                         'input_normal': b.normal_map(b.source(_socket(n, 'Normal', True)))})


@translator('ShaderNodeBsdfTranslucent')
def translucent(b, n, out):
    return _dwa_base(b, {'show_diffuse': False, 'specular': 0.0, 'diffuse_transmission': 1.0,
                         'diffuse_transmission_color': b.inp(n, 'Color', C3),
                         'input_normal': b.normal_map(b.source(_socket(n, 'Normal', True)))})


@translator('ShaderNodeBsdfTransparent', 'ShaderNodeBsdfRayPortal', 'ShaderNodeHoldout')
def transparent(b, n, out):
    if n.bl_idname != 'ShaderNodeBsdfTransparent':
        b.warn(f"{n.bl_idname} renders as transparent")
    return _dwa_base(b, {'presence': 0.0})


@translator('ShaderNodeSubsurfaceScattering')
def subsurface(b, n, out):
    radius = b.inp(n, 'Radius', V3)
    r = max(max(radius.const), 1e-6) if radius.const is not None else 1.0
    return _dwa_base(b, {'albedo': b.inp(n, 'Color', C3), 'specular': 0.0,
                         'scattering_radius': b.mul(b.inp(n, 'Scale', FLOAT), b.f(r)),
                         'scattering_color': V(C3, tuple(c / r for c in radius.const)) if radius.const else
                         b.cast(radius, C3),
                         'bssrdf': 'random walk' if n.falloff.startswith('RANDOM_WALK') else 'normalized diffusion',
                         'input_normal': b.normal_map(b.source(_socket(n, 'Normal', True)))})


@translator('ShaderNodeBsdfSheen')
def sheen(b, n, out):
    return _dwa_base(b, {'show_diffuse': False, 'specular': 0.0, 'show_fuzz': True, 'fuzz': 1.0,
                         'fuzz_albedo': b.inp(n, 'Color', C3), 'fuzz_roughness': b.inp(n, 'Roughness', FLOAT),
                         'input_normal': b.normal_map(b.source(_socket(n, 'Normal', True)))})


@translator('ShaderNodeBsdfToon')
def toon(b, n, out):
    p = {'albedo': b.inp(n, 'Color', C3), 'input_normal': b.normal_map(b.source(_socket(n, 'Normal', True)))}
    if n.component == 'DIFFUSE':
        p.update(diffuse_model='ramp', show_specular=False, specular=0.0)
    else:
        p.update(show_diffuse=False, specular_model='Toon', roughness=b.inp(n, 'Smooth', FLOAT))
    return b.node('DwaToonMaterial', 'shader', p)


@translator('ShaderNodeBsdfHair', 'ShaderNodeBsdfHairPrincipled')
def hair(b, n, out):
    if n.bl_idname == 'ShaderNodeBsdfHair':
        color = b.inp(n, 'Color', C3)
        offset = b.inp(n, 'Offset', FLOAT)
        rough = b.inp(n, 'RoughnessU', FLOAT)
    else:
        if n.parametrization == 'COLOR':
            color = b.inp(n, 'Color', C3)
        else:
            # Melanin -> colour, after Cycles' sigma_a for eumelanin/pheomelanin (approximate: no absorption term).
            m = b.inp(n, 'Melanin', FLOAT)
            mc = m.const if m.const is not None else 0.8
            red = b.inp(n, 'Melanin Redness', FLOAT).const or 0.0
            eu, pheo = mc * (1 - red), mc * red
            sigma = [eu * e + pheo * p for e, p in zip((0.506, 0.841, 1.653), (0.343, 0.733, 1.924))]
            color = V(C3, tuple(math.exp(-s * 3.0) for s in sigma))
            if n.parametrization == 'ABSORPTION':
                b.warn("Principled Hair absorption parametrization approximated by melanin")
        offset = b.inp(n, 'Offset', FLOAT)
        rough = b.inp(n, 'Roughness', FLOAT)
    off = offset.const if offset.const is not None else 0.0
    return b.node('HairMaterial_v3', 'shader', {
        'hair_color': color, 'primary_specular_roughness': rough,
        'primary_specular_offset': math.degrees(off) if off else -3.0,
        'refractive_index': _const_or_default(b, b.inp(n, 'IOR', FLOAT) if _socket(n, 'IOR', True) else None,
                                              1.55, "Hair IOR")})


@translator('ShaderNodeEmission')
def emission(b, n, out):
    return emission_material(b, b.inp(n, 'Color', C3), b.inp(n, 'Strength', FLOAT))


@translator('ShaderNodeEeveeSpecular')
def eevee_specular(b, n, out):
    p = {'albedo': b.inp(n, 'Base Color', C3), 'roughness': b.inp(n, 'Roughness', FLOAT),
         'presence': b.sub(b.f(1), b.inp(n, 'Transparency', FLOAT)),
         'input_normal': b.normal_map(b.source(_socket(n, 'Normal', True)))}
    emit = b.inp(n, 'Emissive Color', C3)
    if emit.ref or any(emit.const):
        p.update(show_emission=True, emission=emit)
    coat = b.inp(n, 'Clear Coat', FLOAT)
    if coat.ref or coat.const > 0:
        p.update(show_clearcoat=True, clearcoat=coat, clearcoat_roughness=b.inp(n, 'Clear Coat Roughness', FLOAT))
    return _dwa_base(b, p)


def _is_transparent(socket):
    link = feeding(socket)
    return link is not None and link.from_node.bl_idname == 'ShaderNodeBsdfTransparent' and not link.from_node.mute


def _shader_input(b, n, key):
    v = b.inp(n, key)
    return b.link(v, 'material') if v is not None else None


@translator('ShaderNodeMixShader')
def mix_shader(b, n, out):
    switch = _ray_switch(b, n)
    if switch is not None:
        return switch
    fac = b.inp(n, 'Fac', FLOAT)
    s1, s2 = (_socket(n, k, True) for k in ('Shader', 'Shader_001'))
    # The alpha idiom: Mix(fac, Transparent, shader) is the shader with presence = fac.
    if _is_transparent(s1) and not _is_transparent(s2):
        shader = _shader_input(b, n, 'Shader_001')
        return b.scale_presence(shader, fac) if shader else None
    if _is_transparent(s2) and not _is_transparent(s1):
        shader = _shader_input(b, n, 'Shader')
        return b.scale_presence(shader, b.sub(b.f(1), fac)) if shader else None
    a, c = _shader_input(b, n, 'Shader'), _shader_input(b, n, 'Shader_001')
    if a is None or c is None:
        return a or c
    return b.node('DwaMixMaterial', 'shader', {'material0': a, 'material1': c, 'mix': fac})


# Light Path outputs MoonRay can switch materials on: the RaySwitchMaterial slots that get the Mix Shader's second
# shader. Cycles counts mirror (singular) bounces as glossy too.
RAY_SWITCH = {'Is Camera Ray': ('camera_ray_material',),
              'Is Diffuse Ray': ('indirect_diffuse_ray_material',),
              'Is Glossy Ray': ('indirect_glossy_ray_material', 'indirect_mirror_ray_material'),
              'Is Singular Ray': ('indirect_mirror_ray_material',)}


def _ray_switch(b, n):
    """Mix Shader by a Light Path ray type, straight into the Material Output: a RaySwitchMaterial, else None.
    MoonRay switches only the material a ray hits (its root material), so nested mixes keep the constants."""
    link = feeding(_socket(n, 'Fac', True))
    if (not link or link.from_node.bl_idname != 'ShaderNodeLightPath' or link.from_node.mute or
            link.from_socket.identifier not in RAY_SWITCH or b.groups or not n.outputs[0].links or
            any(x.to_node.bl_idname != 'ShaderNodeOutputMaterial' for x in n.outputs[0].links)):
        return None
    a, c = _shader_input(b, n, 'Shader'), _shader_input(b, n, 'Shader_001')
    if a is None or c is None:
        return None
    return b.node('RaySwitchMaterial', 'shader',
                  {'default_material': a, **{k: c for k in RAY_SWITCH[link.from_socket.identifier]}})


@translator('ShaderNodeAddShader')
def add_shader(b, n, out):
    a, c = _shader_input(b, n, 'Shader'), _shader_input(b, n, 'Shader_001')
    if a is None or c is None:
        return a or c
    # Shader + emission (MoonRay has no additive material): the emission goes into every material of the other side.
    # Exact, also through mixes (mix(A + E, B + E) = mix(A, B) + E).
    for e, other in ((a, c), (c, a)):
        result = b.add_emission(other, e)
        if result:
            return result
    b.warn("Add Shader is approximated by a 50/50 mix")
    return b.node('DwaMixMaterial', 'shader', {'material0': a, 'material1': c, 'mix': 0.5})


@translator('ShaderNodeShaderToRGB')
def shader_to_rgb(b, n, out):
    b.warn("Shader to RGB needs lighting inside the shader; MoonRay uses mid grey")
    return V(C3, (0.5, 0.5, 0.5)) if out.type == 'RGBA' else b.f(0.5)


# --- volumes ------------------------------------------------------------------------------------------------

def _grid_read(*sockets):
    """Name of the first volume grid that what is linked to the sockets reads, or None."""
    ahead, seen = list(sockets), set()
    while ahead:
        link = feeding(ahead.pop())
        if link is None:
            continue
        node = link.from_node
        # A muted node reads nothing itself, but may pass on what is linked to it.
        if not node.mute and node.bl_idname in ('ShaderNodeAttribute', 'ShaderNodeVolumePrincipled'):
            name = node.attribute_name if node.bl_idname == 'ShaderNodeAttribute' else \
                node.inputs['Density Attribute'].default_value
            if name:
                return name
        if node not in seen:
            seen.add(node)
            ahead += [i for i in node.inputs if i.is_linked]


def density_grid(material):
    """Name of the grid a volume shader takes its density from: the only one MoonRay reads."""
    tree = material.node_tree if material and material.use_nodes else None
    out = tree and tree.get_output_node('CYCLES')
    return out and _grid_read(out.inputs['Volume']) or 'density'


def _volume(b, n, scatter, absorption, density=None, emission=None):
    """A BaseVolume of Cycles' coefficients (svm/closure.h; colours, all but the emission times the density). On a
    Volume object MoonRay multiplies them, and the emission, by the density grid (objects.density_grid)."""
    extinction = b.add(scatter, absorption)
    # Constants divide by 0 safely, MoonRay's nodes don't.
    divisor = extinction if extinction.const is not None else b.binop('max', extinction, V(C3, (1e-6,) * 3))
    phase = getattr(n, 'phase', 'HENYEY_GREENSTEIN')
    if phase != 'HENYEY_GREENSTEIN':
        b.warn(f"volume phase {phase} is approximated by Henyey-Greenstein")
    # Rayleigh scatters as much forwards as backwards; its hidden Anisotropy may keep an old value.
    anisotropy = b.f(0) if phase == 'RAYLEIGH' or 'Anisotropy' not in n.inputs else b.inp(n, 'Anisotropy', FLOAT)
    p = {'attenuation_color': extinction, 'anisotropy': anisotropy, 'diffuse_color': b.div(scatter, divisor),
         'attenuation_intensity': b.binop('max', density, b.f(0)) if density else b.f(1)}
    if emission is not None:
        p.update(emission_color=emission, emission_intensity=1.0)
    return b.node('BaseVolume', 'volume', p)


def _absorbed(b, color):
    return b.binop('max', b.sub(V(C3, (1.0,) * 3), color), V(C3, (0.0,) * 3))


@translator('ShaderNodeVolumePrincipled')
def volume_principled(b, n, out):
    color = b.inp(n, 'Color', C3)
    absorption = b.mul(_absorbed(b, color), _absorbed(b, b.unary('sqrt', b.inp(n, 'Absorption Color', C3))))
    emission = b.mul(b.inp(n, 'Emission Color', C3), b.binop('max', b.inp(n, 'Emission Strength', FLOAT), b.f(0)))
    blackbody = b.inp(n, 'Blackbody Intensity', FLOAT)
    if blackbody.ref or blackbody.const > 0:
        temperature, tint = b.inp(n, 'Temperature', FLOAT), b.inp(n, 'Blackbody Tint', C3)
        if blackbody.ref or temperature.ref or tint.ref:
            b.warn("the blackbody emission of a volume can't be textured; it is ignored")
        else:
            if b.volume_grid and n.inputs['Temperature Attribute'].default_value:
                b.warn("the blackbody emission of a volume can't follow a temperature grid: it is the same wherever "
                       "there is density")
            # Stefan-Boltzmann
            power = 5.670373e-14 / math.pi * (1 + (max(temperature.const, 0.0) ** 4 - 1) * blackbody.const)
            emission = b.add(emission, b.mul(b.mul(tint, V(C3, _blackbody_rgb(temperature.const))),
                                             b.f(max(power, 0.0))))
    if _grid_read(n.inputs['Emission Color'], n.inputs['Emission Strength']):
        b.warn("the emission of a volume can't follow a grid: it is the same wherever there is density")
    return _volume(b, n, color, absorption, b.inp(n, 'Density', FLOAT), emission)


@translator('ShaderNodeVolumeScatter')
def volume_scatter(b, n, out):
    return _volume(b, n, b.inp(n, 'Color', C3), V(C3, (0.0,) * 3), b.inp(n, 'Density', FLOAT))


@translator('ShaderNodeVolumeAbsorption')
def volume_absorption(b, n, out):
    return _volume(b, n, V(C3, (0.0,) * 3), _absorbed(b, b.inp(n, 'Color', C3)), b.inp(n, 'Density', FLOAT))


@translator('ShaderNodeVolumeCoefficients')
def volume_coefficients(b, n, out):
    return _volume(b, n, b.inp(n, 'Scatter Coefficients', C3), b.inp(n, 'Absorption Coefficients', C3),
                   emission=b.inp(n, 'Emission Coefficients', C3))


@translator('ShaderNodeVolumeInfo')
def volume_info(b, n, out):
    if out.identifier != 'Density':
        b.warn(f"Volume Info '{out.identifier}' isn't supported")
        return V(C3, (1.0,) * 3) if out.identifier == 'Color' else b.f(0)
    return b.f(1)  # MoonRay multiplies the volume by the grid


# --- displacement -------------------------------------------------------------------------------------------

@translator('ShaderNodeDisplacement')
def displacement(b, n, out):
    height = b.mul(b.sub(b.inp(n, 'Height', FLOAT), b.inp(n, 'Midlevel', FLOAT)), b.inp(n, 'Scale', FLOAT))
    return b.node('NormalDisplacement', 'displacement', {'height': height})


@translator('ShaderNodeVectorDisplacement')
def vector_displacement(b, n, out):
    vec = b.sub(b.inp(n, 'Vector', V3), b.cast(b.inp(n, 'Midlevel', FLOAT), V3))
    if n.space == 'WORLD':
        vec = b.nd('transformvector', V3, **{'in': vec, 'fromspace': 'world', 'tospace': 'object'})
    scale = _const_or_default(b, b.inp(n, 'Scale', FLOAT), 1.0, "Vector Displacement scale")
    return b.node('VectorDisplacement', 'displacement',
                  {'vector': vec, 'factor': scale, 'source_space': 'tangent' if n.space == 'TANGENT' else 'object'})


# --- inputs -------------------------------------------------------------------------------------------------

@translator('ShaderNodeValue')
def value_node(b, n, out):
    return b.f(n.outputs[0].default_value)


@translator('ShaderNodeRGB')
def rgb_node(b, n, out):
    return const(tuple(n.outputs[0].default_value), C3)


@translator('ShaderNodeTexCoord')
def tex_coord(b, n, out):
    k = out.identifier
    if k == 'Generated':
        return b.generated_coords()
    if k == 'Normal':
        return b.normal('object')
    if k == 'UV':
        return b.uv()
    if k == 'Object':
        if n.object is not None:
            b.warn("Texture Coordinate 'Object' with another object uses this object's space")
        return b.position('object')
    if k == 'Reflection':
        nrm, view = b.normal('world'), b.observer()
        return b.sub(b.mul(b.cast(b.mul(b.dot(nrm, view), b.f(2)), V3), nrm), view)
    if k == 'Camera':
        return _camera_space(b, b.position('world'), 'point')
    if k == 'Window':
        return _window(b, b.position('world'))
    b.warn(f"Texture Coordinate '{k}' is approximated by world position")
    return b.position('world')


CYCLES_CAMERA = V(V3, (1.0, 1.0, -1.0))  # Cycles' camera space looks down +Z; MoonRay's (and Blender's) down -Z


def _camera_space(b, v, kind, inverse=False):
    """World -> Cycles camera space (or back), for the render camera (TransformSpaceMap)."""
    if inverse:
        v = b.mul(v, CYCLES_CAMERA)
    # The camera transform is rigid: a normal turns like a vector (TransformSpaceMap's normal mode doesn't match).
    r = b.cast(b.node('TransformSpaceMap', C3, {'input': b.cast(v, V3), 'input_type': 'point' if kind == 'point' else
                                                 'vector', 'from_space': 'camera' if inverse else 'world',
                                                 'to_space': 'world' if inverse else 'camera'}), V3)
    r = r if inverse else b.mul(r, CYCLES_CAMERA)
    return b.normalize(r) if kind == 'normal' else r


def _window(b, p):
    """Cycles' Window coordinates: the point's position in the camera frame, (0, 0) to (1, 1), z = 0."""
    s = b.cast(b.node('TransformSpaceMap', C3, {'input': b.cast(p, V3), 'input_type': 'point',
                                                 'from_space': 'world', 'to_space': 'screen'}), V3)
    # MoonRay's screen space spans [-1, 1] across the width and [-h/w, h/w] down the height.
    return b.add(b.mul(s, V(V3, (0.5, 0.5 * getattr(b, 'aspect', 1.0), 0.0))), V(V3, (0.5, 0.5, 0.0)))


@translator('ShaderNodeUVMap')
def uv_map(b, n, out):
    space = n.uv_map and b.generated and b.generated()
    if n.uv_map and not (space and space[2] == n.uv_map):
        return b.cast(b.primvar(n.uv_map, 'vec2'), V3)
    return b.uv()  # a primvar has no derivatives: a Bump of what it drives would be flat


ACTIVE_COLOR = 'mr:active_color'  # primvar of the colour attribute marked for rendering
POINTINESS = 'mr:pointiness'  # primvar computed from the mesh (objects.pointiness)


def alpha_name(name):
    return f'mr:alpha:{name}'


@translator('ShaderNodeAttribute', 'ShaderNodeVertexColor')
def attribute(b, n, out):
    if n.bl_idname == 'ShaderNodeVertexColor':
        name = n.layer_name or ACTIVE_COLOR
    else:
        name = {'GEOMETRY': '', 'VIEW_LAYER': 'layer:'}.get(n.attribute_type, 'object:') + n.attribute_name
        if n.attribute_type == 'INSTANCER':
            b.warn(f"Attribute '{n.attribute_name}' of type INSTANCER reads the object, not its instancer")
    k = out.identifier
    if b.volume_grid and name and ':' not in name:  # MoonRay multiplies the volume by its grid, whatever we give
        if name != b.volume_grid:
            b.warn(f"volumes read one grid, '{b.volume_grid}': '{name}' is taken as 1")
        return b.f(1) if k in ('Fac', 'Alpha') else V(C3 if k == 'Color' else V3, (1.0,) * 3)
    if k == 'Alpha':
        return b.primvar(name, 'alpha', 1.0)
    color = b.primvar(name, 'color', (0.0, 0.0, 0.0))
    if k == 'Fac':
        return b.cast(color, FLOAT)
    return b.cast(color, V3) if k == 'Vector' else color


@translator('ShaderNodeNewGeometry')
def geometry(b, n, out):
    k = out.identifier
    if k == 'Position':
        return b.position('world')
    if k in ('Normal', 'True Normal'):
        return b.normal('world')
    if k == 'Tangent':
        return b.nd('tangent', V3, space='world')
    if k == 'Incoming':
        return b.observer()
    if k == 'Parametric':
        return b.uv()
    if k == 'Backfacing':
        return b.cast(b.node('TwoSidedMap', C3, {'front_color': (0.0, 0.0, 0.0), 'back_color': (1.0, 1.0, 1.0)}),
                      FLOAT)
    if k == 'Pointiness':
        return b.primvar(POINTINESS, 'float', 0.5)
    b.warn(f"Geometry '{k}' isn't supported")
    return b.f(0.0)


@translator('ShaderNodeObjectInfo')
def object_info(b, n, out):
    k = out.identifier
    origin = b.nd('transformpoint', V3, **{'in': V(V3, (0.0, 0.0, 0.0)), 'fromspace': 'object',
                                          'tospace': 'world'})
    if k == 'Location':
        return origin
    if k == 'Random':
        return b.nd('randomfloat', FLOAT, **{'in': b.dot(origin, V(V3, (12.9898, 78.233, 37.719)))})
    if k == 'Color':
        return b.primvar('object:color', 'color', (1.0, 1.0, 1.0))
    if k == 'Alpha':
        return b.primvar('object:color', 'alpha', 1.0)
    if k == 'Object Index':
        return b.primvar('object:pass_index', 'float', 0.0)
    b.warn(f"Object Info '{k}' isn't supported")
    return b.f(0.0)


@translator('ShaderNodeFresnel')
def fresnel(b, n, out):
    return _fresnel(b, b.dot(b.normal_or(n), b.observer()), b.inp(n, 'IOR', FLOAT))


def _normal_or(b, n, key='Normal'):
    """The node's Normal input, else the shading normal: world space, like observer()."""
    v = b.source(_socket(n, key, True))
    if v is not None and v.t in SIZE:
        return b.cast(v, V3)
    return b.normal('world')


Builder.normal_or = _normal_or


def _fresnel(b, cos, eta):
    """Cycles' fresnel_dielectric_cos(|cos|, eta)."""
    c = b.unary('absval', cos)
    g = b.sub(b.add(b.mul(eta, eta), b.mul(c, c)), b.f(1))
    g = b.unary('sqrt', b.binop('max', g, b.f(0)))
    a = b.div(b.sub(g, c), b.add(g, c))
    bb = b.div(b.sub(b.mul(c, b.add(g, c)), b.f(1)), b.add(b.mul(c, b.sub(g, c)), b.f(1)))
    return b.mul(b.mul(b.f(0.5), b.mul(a, a)), b.add(b.f(1), b.mul(bb, bb)))


@translator('ShaderNodeLayerWeight')
def layer_weight(b, n, out):
    cos = b.dot(b.normal_or(n), b.observer())
    blend = b.inp(n, 'Blend', FLOAT)
    if out.identifier == 'Fresnel':
        eta = b.div(b.f(1), b.binop('max', b.sub(b.f(1), blend), b.f(1e-5)))
        return _fresnel(b, cos, eta)
    facing = b.unary('absval', cos)
    if blend.const is not None:
        bl = min(max(blend.const, 0.0), 0.99999)
        if bl != 0.5:
            facing = b.binop('power', facing, b.f(2 * bl if bl < 0.5 else 0.5 / (1 - bl)))
    else:
        bl = b.clamp(blend, 0.0, 0.99999)
        exp = b.ifgreater(b.f(0.5), bl, b.mul(bl, b.f(2)), b.div(b.f(0.5), b.sub(b.f(1), bl)))
        facing = b.binop('power', facing, exp)
    return b.sub(b.f(1), facing)


@translator('ShaderNodeAmbientOcclusion')
def ambient_occlusion(b, n, out):
    # MoonRay's maps can't trace rays: its ND_ambientocclusion always gives 1.
    b.warn("Ambient Occlusion isn't supported in materials; using 1 (unoccluded)")
    return b.f(1.0) if out.identifier == 'AO' else b.inp(n, 'Color', C3)


@translator('ShaderNodeBevel')
def bevel(b, n, out):
    b.warn("Bevel isn't supported; using the shading normal")
    return b.source(_socket(n, 'Normal', True))


@translator('ShaderNodeWireframe')
def wireframe(b, n, out):
    return b.cast(b.node('WireframeMap', C3, {
        'line_width': _const_or_default(b, b.inp(n, 'Size', FLOAT), 0.01, "Wireframe size"),
        'raster': n.use_pixel_size, 'line_color': (1.0, 1.0, 1.0), 'fill_color': (0.0, 0.0, 0.0)}), FLOAT)


@translator('ShaderNodeCameraData')
def camera_data(b, n, out):
    v = _camera_space(b, b.position('world'), 'point')
    if out.identifier == 'View Vector':
        return b.normalize(v)
    if out.identifier == 'View Z Depth':
        return b.extract(v, 2)
    return b.length(v)


@translator('ShaderNodeLightPath')
def light_path(b, n, out):
    # Is Camera/Diffuse/Glossy/Singular Ray straight into a Mix Shader at the output become a RaySwitchMaterial.
    b.warn("Light Path outputs are constants as seen by camera rays")
    return b.f(1.0 if out.identifier in ('Is Camera Ray',) else 0.0)


@translator('ShaderNodeTangent')
def tangent(b, n, out):
    return b.nd('tangent', V3, space='world')


@translator('ShaderNodeHairInfo', 'ShaderNodeParticleInfo', 'ShaderNodePointInfo',
            'ShaderNodeLightFalloff')
def info_defaults(b, n, out):
    if n.bl_idname == 'ShaderNodeLightFalloff':
        return b.inp(n, 'Strength', FLOAT)
    b.warn(f"{n.bl_idname} isn't supported; using defaults")
    return const(0.5, SOCKET_TYPES.get(out.type, FLOAT)) if out.type != 'SHADER' else None


# --- colour -------------------------------------------------------------------------------------------------

def _blend(b, mode, a, c, fac, bounded=True):
    """Blender's ramp_blend(): colour a blended with c by fac. bounded: see Builder.mix."""
    a, c = b.cast(a, C3), b.cast(c, C3)
    one = V(C3, (1.0, 1.0, 1.0))
    if mode == 'MIX':
        return b.mix(a, c, fac, bounded=bounded)
    if mode in ('ADD', 'SUBTRACT', 'MULTIPLY', 'DIVIDE', 'DARKEN', 'LIGHTEN', 'DIFFERENCE', 'EXCLUSION', 'SCREEN',
                'OVERLAY', 'SOFT_LIGHT', 'BURN', 'DODGE'):
        if mode == 'ADD':
            r = b.add(a, c)
        elif mode == 'SUBTRACT':
            r = b.sub(a, c)
        elif mode == 'MULTIPLY':
            r = b.mul(a, c)
        elif mode == 'DIVIDE':
            # Cycles leaves a channel as it is where c is 0: divide by 1 there.
            r = b.div(a, b.add(c, b.sub(one, b.unary('absval', b.unary('sign', c)))))
        elif mode == 'DARKEN':
            r = b.binop('min', a, c)
        elif mode == 'LIGHTEN':
            r = b.binop('max', a, c)
        elif mode == 'DIFFERENCE':
            r = b.unary('absval', b.sub(a, c))
        elif mode == 'EXCLUSION':
            r = b.sub(b.add(a, c), b.mul(b.mul(a, c), b.f(2)))
        elif mode == 'SCREEN':
            r = b.sub(one, b.mul(b.sub(one, a), b.sub(one, c)))
        elif mode == 'OVERLAY':
            r = b.nd('overlay', C3, fg=c, bg=a)
        elif mode == 'SOFT_LIGHT':
            scr = b.sub(one, b.mul(b.sub(one, c), b.sub(one, a)))
            r = b.add(b.mul(b.mul(b.sub(one, a), c), a), b.mul(a, scr))
        elif mode == 'BURN':
            r = b.nd('burn', C3, fg=c, bg=a)
        else:
            r = b.nd('dodge', C3, fg=c, bg=a)
        r = b.mix(a, r, fac, bounded=bounded)
        return b.binop('max', r, b.f(0)) if mode == 'EXCLUSION' else r
    if mode == 'LINEAR_LIGHT':
        return b.add(a, b.mul(b.sub(b.mul(c, b.f(2)), b.f(1)), b.cast(fac, FLOAT)))
    # HSV component swaps.
    ha, hc = b.unary('rgbtohsv', a), b.unary('rgbtohsv', c)
    take = {'HUE': (1, 0, 0), 'SATURATION': (0, 1, 0), 'VALUE': (0, 0, 1), 'COLOR': (1, 1, 0)}[mode]
    parts = [b.extract(hc if t else ha, i) for i, t in enumerate(take)]
    r = b.mix(a, b.unary('hsvtorgb', b.combine(C3, *parts)), fac, bounded=bounded)
    # Greys have no hue to give, and none to saturate.
    return r if mode == 'VALUE' else b.unless_zero(b.extract(ha if mode == 'SATURATION' else hc, 1), r, a)


@translator('ShaderNodeMix')
def mix_node(b, n, out):
    t = {'FLOAT': FLOAT, 'VECTOR': V3, 'RGBA': C3}.get(n.data_type)
    if t is None:
        b.warn("Mix of rotations isn't supported")
        return None
    suffix = {FLOAT: 'Float', V3: 'Vector', C3: 'Color'}[t]
    if t == V3 and n.factor_mode == 'NON_UNIFORM':
        fac = b.inp(n, 'Factor_Vector', V3)
    else:
        fac = b.inp(n, 'Factor_Float', FLOAT)
    if n.clamp_factor:
        fac = b.clamp(fac)
    a, c = b.inp(n, f'A_{suffix}', t), b.inp(n, f'B_{suffix}', t)
    if t == C3:
        r = _blend(b, n.blend_type, a, c, fac, n.clamp_factor)
        return b.clamp(r) if n.clamp_result else r
    if fac.t == V3:
        return b.add(a, b.mul(b.sub(c, a), fac))
    return b.mix(a, c, fac, t, n.clamp_factor)


@translator('ShaderNodeMixRGB')
def mix_rgb(b, n, out):
    r = _blend(b, n.blend_type, b.inp(n, 'Color1', C3), b.inp(n, 'Color2', C3), b.clamp(b.inp(n, 'Fac', FLOAT)))
    return b.clamp(r) if n.use_clamp else r


@translator('ShaderNodeInvert')
def invert(b, n, out):
    c = b.inp(n, 'Color', C3)
    return b.mix(c, b.sub(V(C3, (1.0, 1.0, 1.0)), c), b.inp(n, 'Fac', FLOAT))


@translator('ShaderNodeGamma')
def gamma(b, n, out):
    return b.binop('power', b.binop('max', b.inp(n, 'Color', C3), b.f(0)), b.inp(n, 'Gamma', FLOAT))


@translator('ShaderNodeBrightContrast')
def bright_contrast(b, n, out):
    c, bright, contrast = b.inp(n, 'Color', C3), b.inp(n, 'Bright', FLOAT), b.inp(n, 'Contrast', FLOAT)
    a = b.add(b.f(1), contrast)
    off = b.sub(bright, b.mul(contrast, b.f(0.5)))
    return b.binop('max', b.add(b.mul(c, a), off), b.f(0))


@translator('ShaderNodeHueSaturation')
def hue_saturation(b, n, out):
    c = b.inp(n, 'Color', C3)
    amount = b.combine(C3, b.sub(b.inp(n, 'Hue', FLOAT), b.f(0.5)), b.inp(n, 'Saturation', FLOAT),
                       b.inp(n, 'Value', FLOAT))
    return b.mix(c, b.nd('hsvadjust', C3, **{'in': c, 'amount': amount}), b.inp(n, 'Fac', FLOAT))


@translator('ShaderNodeRGBToBW')
def rgb_to_bw(b, n, out):
    return b.cast(b.inp(n, 'Color', C3), FLOAT)


def _rgb_to_hsl(b, c, i):
    """Component i of Cycles' rgb_to_hsl(); the hue is HSV's. One component only: MoonRay evaluates a map's inputs
    again for every use, so unused ones would cost."""
    if i == 0:
        return b.extract(b.unary('rgbtohsv', c), 0)
    r, g, bl = (b.extract(c, k) for k in range(3))
    cmax, cmin = b.binop('max', b.binop('max', r, g), bl), b.binop('min', b.binop('min', r, g), bl)
    total = b.add(cmax, cmin)
    light = b.binop('min', b.mul(total, b.f(0.5)), b.f(1))
    if i == 2:
        return light
    d = b.sub(cmax, cmin)
    s = b.div(d, b.ifgreater(light, b.f(0.5), b.sub(b.f(2), total), total))
    return b.ifgreater(d, b.f(0), s, b.f(0))


def _hsl_to_rgb(b, h, s, light):
    """Cycles' hsl_to_rgb()."""
    # (|6h - 3| - 1, 2 - |6h - 2|, 2 - |6h - 4|), clamped
    k = b.unary('absval', b.sub(b.cast(b.mul(h, b.f(6)), C3), V(C3, (3.0, 2.0, 4.0))))
    k = b.clamp(b.add(b.mul(k, V(C3, (1.0, -1.0, -1.0))), V(C3, (-1.0, 2.0, 2.0))))
    chroma = b.mul(b.sub(b.f(1), b.unary('absval', b.sub(b.mul(light, b.f(2)), b.f(1)))), s)
    return b.add(b.mul(b.sub(k, b.f(0.5)), chroma), light)


@translator('ShaderNodeSeparateColor', 'ShaderNodeSeparateRGB', 'ShaderNodeSeparateHSV')
def separate_color(b, n, out):
    c = b.inp(n, 'Color', C3) if _socket(n, 'Color', True) else b.inp(n, 'Image', C3)
    mode = getattr(n, 'mode', 'HSV' if n.bl_idname.endswith('HSV') else 'RGB')
    i = [s.identifier for s in n.outputs].index(out.identifier)
    if mode == 'HSL':
        return _rgb_to_hsl(b, c, i)
    if mode != 'RGB':
        c = b.unary('rgbtohsv', c)
    return b.extract(c, i)


@translator('ShaderNodeCombineColor', 'ShaderNodeCombineRGB', 'ShaderNodeCombineHSV')
def combine_color(b, n, out):
    parts = [b.value(s, FLOAT) for s in n.inputs[:3]]
    c = b.combine(C3, *parts)
    mode = getattr(n, 'mode', 'HSV' if n.bl_idname.endswith('HSV') else 'RGB')
    if mode == 'HSL':
        return _hsl_to_rgb(b, *parts)
    return c if mode == 'RGB' else b.unary('hsvtorgb', c)


@translator('ShaderNodeSeparateXYZ')
def separate_xyz(b, n, out):
    return b.extract(b.inp(n, 'Vector', V3), 'XYZ'.index(out.identifier))


@translator('ShaderNodeCombineXYZ')
def combine_xyz(b, n, out):
    return b.combine(V3, *(b.inp(n, k, FLOAT) for k in 'XYZ'))


# MoonRay's RampControl keeps at most RAMP_MAX_POINTS = 10 knots (RampControl.isph); more overflow a stack array in
# RampControl.cc's sortEntries and the ramp evaluates garbage.
RAMP_MAX = 10


def _ramp(b, inp, positions, colors, interps, t=C3):
    """MoonRay RampMap over a float input (positions ascending). Longer ramps are split into pieces of RAMP_MAX knots
    sharing their end knots, picked by comparing the input (which MoonRay then evaluates once per piece and test)."""
    def piece(lo, hi):
        cols = [[float(x) for x in c[:3]] for c in colors[lo:hi]]
        return b.node('RampMap', C3, {'ramp_type': 'input', 'input': inp,
                                       'positions': {'t': 'float[]', 'v': [float(p) for p in positions[lo:hi]]},
                                       'colors': {'t': 'vec3[]', 'v': cols},
                                       'interpolations': {'t': 'int[]', 'v': list(interps[lo:hi])},
                                       'wrap_type': 'clamp'})
    n, step = len(positions), RAMP_MAX - 1
    r = piece(0, min(n, RAMP_MAX))
    for lo in range(step, n - 1, step):
        r = b.ifgreater(inp, b.f(positions[lo]), piece(lo, min(n, lo + RAMP_MAX)), r, C3)
    return r


def _simplified(xs, colors, error):
    """The indices of as few points as keep a polyline within an error of all of them."""
    keep, ahead = {0, len(xs) - 1}, [(0, len(xs) - 1)]
    while ahead:
        lo, hi = ahead.pop()
        width, worst, at = xs[hi] - xs[lo], error, None
        for i in range(lo + 1, hi):
            t = (xs[i] - xs[lo]) / width if width else 0.0
            off = max(abs(a + (b - a) * t - c) for a, b, c in zip(colors[lo], colors[hi], colors[i]))
            if off > worst:
                worst, at = off, i
        if at is not None:
            keep.add(at)
            ahead += [(lo, at), (at, hi)]
    return sorted(keep)


def _ramp_knots(ramp, alpha=False):
    """(positions, RGB colours or alphas, RampMap interpolation) of a Color Ramp. MoonRay's smooth interpolations aren't
    Blender's and it only blends in RGB: other ramps than linear and constant ones are sampled."""
    value = lambda c: (c[3],) * 3 if alpha else tuple(c)[:3]
    stops = sorted(((e.position, value(e.color)) for e in ramp.elements), key=lambda k: k[0])
    kind = ramp.interpolation if ramp.color_mode == 'RGB' else 'LINEAR'  # Blender ignores it in HSV and HSL
    if kind in ('LINEAR', 'CONSTANT') and (alpha or ramp.color_mode == 'RGB'):
        return [x for x, _ in stops], [c for _, c in stops], int(kind == 'LINEAR')
    at = {x for x, _ in stops}  # there both sides count: it may jump
    knots = [(x, value(ramp.evaluate(x + d))) for x in at for d in (-1e-5, 1e-5)]
    knots += [(x, value(ramp.evaluate(x))) for x in (i / 256 for i in range(257)) if x not in at]
    knots.sort(key=lambda k: k[0])
    xs, colors = zip(*knots)
    keep = _simplified(xs, colors, 0.004 * max(1.0, *(abs(v) for c in colors for v in c)))
    return [xs[i] for i in keep], [colors[i] for i in keep], 1


@translator('ShaderNodeValToRGB')
def color_ramp(b, n, out):
    alpha = out.identifier == 'Alpha'
    positions, colors, interp = _ramp_knots(n.color_ramp, alpha)
    r = _ramp(b, b.inp(n, 'Fac', FLOAT), positions, colors, [interp] * len(positions))
    return b.cast(r, FLOAT) if alpha else r


def _curve_ramp(b, fac_in, curves, mapping, lo, hi, samples=33):
    """A RampMap sampling curve functions over [lo, hi]: one output channel per curve."""
    mapping.initialize()
    xs = [lo + (hi - lo) * i / (samples - 1) for i in range(samples)]
    cols = [tuple(c(x) for c in curves) + (0.0,) * (3 - len(curves)) for x in xs]
    t = b.div(b.sub(fac_in, b.f(lo)), b.f(hi - lo)) if (lo, hi) != (0.0, 1.0) else fac_in
    return _ramp(b, t, [(x - lo) / (hi - lo) for x in xs], cols, [1] * samples)


@translator('ShaderNodeFloatCurve')
def float_curve(b, n, out):
    m = n.mapping
    v = b.inp(n, 'Value', FLOAT)
    curve = lambda x: m.evaluate(m.curves[0], x)  # noqa: E731
    r = b.extract(_curve_ramp(b, v, [curve], m, m.clip_min_x, m.clip_max_x), 0)  # the ramp holds (v, 0, 0)
    return b.mix(v, r, b.inp(n, 'Factor', FLOAT))


@translator('ShaderNodeRGBCurve')
def rgb_curve(b, n, out):
    m = n.mapping
    c = b.inp(n, 'Color', C3)
    channels = []
    for i in range(3):
        # Cycles applies the combined (C) curve, then the channel curve (curvemapping_color_to_array).
        curve = lambda x, i=i: m.evaluate(m.curves[i], m.evaluate(m.curves[3], x))  # noqa: E731
        channels.append(b.extract(_curve_ramp(b, b.extract(c, i), [curve], m, 0.0, 1.0), 0))
    return b.mix(c, b.combine(C3, *channels), b.inp(n, 'Fac', FLOAT))


@translator('ShaderNodeVectorCurve')
def vector_curve(b, n, out):
    m = n.mapping
    v = b.inp(n, 'Vector', V3)
    parts = [b.extract(_curve_ramp(b, b.extract(v, i), [lambda x, i=i: m.evaluate(m.curves[i], x)], m, -1.0, 1.0),
                       0) for i in range(3)]
    return b.mix(v, b.combine(V3, *parts), b.inp(n, 'Fac', FLOAT), V3)


def _blackbody_rgb(kelvin):
    """Linear Rec.709 colour of a blackbody, normalised to luminance 1 (Tanner Helland's fit, linearised)."""
    t = min(max(kelvin, 800.0), 40000.0) / 100.0
    r = 255.0 if t <= 66 else 329.698727446 * (t - 60) ** -0.1332047592
    g = 99.4708025861 * math.log(t) - 161.1195681661 if t <= 66 else 288.1221695283 * (t - 60) ** -0.0755148492
    bl = 255.0 if t >= 66 else (0.0 if t <= 19 else 138.5177312231 * math.log(t - 10) - 305.0447927307)
    srgb = [min(max(x / 255.0, 0.0), 1.0) for x in (r, g, bl)]
    lin = [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in srgb]
    lum = sum(a * w for a, w in zip(lin, LUMINANCE)) or 1.0
    return tuple(x / lum for x in lin)


def _cie_xyz(nm):
    """CIE 1931 colour matching functions, Wyman, Sloan and Shirley's multi-lobe fit (JCGT 2013)."""
    def g(mu, s1, s2):
        return math.exp(-0.5 * ((nm - mu) / (s1 if nm < mu else s2)) ** 2)
    return (1.056 * g(599.8, 37.9, 31.0) + 0.362 * g(442.0, 16.0, 26.7) - 0.065 * g(501.1, 20.4, 26.2),
            0.821 * g(568.8, 46.9, 40.5) + 0.286 * g(530.9, 16.3, 31.1),
            1.217 * g(437.0, 11.8, 36.0) + 0.681 * g(459.0, 26.0, 13.8))


def _wavelength_rgb(nm):
    """Cycles' svm_node_wavelength: CIE XYZ to scene linear, / 2.52, clamped to 0; black outside 380-780 nm."""
    if nm < 380 or nm >= 780:
        return (0.0, 0.0, 0.0)
    import mathutils
    rgb = mathutils.Color(_cie_xyz(nm)).from_xyz_d65_to_scene_linear()
    return tuple(max(c / 2.52, 0.0) for c in rgb)


def _spectrum(b, v, fn, lo, hi):
    if v.const is not None:
        return V(C3, fn(v.const))
    xs = [lo + (hi - lo) * i / 32 for i in range(33)]
    return _ramp(b, b.div(b.sub(v, b.f(lo)), b.f(hi - lo)), [(x - lo) / (hi - lo) for x in xs],
                 [fn(x) for x in xs], [1] * 33)


@translator('ShaderNodeBlackbody')
def blackbody(b, n, out):
    return _spectrum(b, b.inp(n, 'Temperature', FLOAT), _blackbody_rgb, 800.0, 12000.0)


@translator('ShaderNodeWavelength')
def wavelength(b, n, out):
    return _spectrum(b, b.inp(n, 'Wavelength', FLOAT), _wavelength_rgb, 380.0, 780.0)


# --- converters ---------------------------------------------------------------------------------------------

def _trunc(b, a):
    return b.mul(b.unary('sign', a), b.unary('floor', b.unary('absval', a)))


def _fract(b, a):
    return b.sub(a, b.unary('floor', a))


def _wrap(b, v, hi, lo):
    r = b.sub(hi, lo)
    return b.unless_zero(r, b.sub(v, b.mul(r, b.unary('floor', b.div(b.sub(v, lo), r)))), lo)


def _smooth_min(b, a, c, k):
    if k.const is not None and k.const == 0:
        return b.binop('min', a, c)
    h = b.div(b.binop('max', b.sub(k, b.unary('absval', b.sub(a, c))), b.f(0)), k)
    return b.sub(b.binop('min', a, c), b.mul(b.mul(b.mul(h, h), h), b.div(k, b.f(6))))


def _math(b, op, a, c, d):
    """Blender Math node operations, elementwise on floats or vectors."""
    one = b.f(1)
    simple = {'ADD': 'add', 'SUBTRACT': 'subtract', 'MULTIPLY': 'multiply', 'DIVIDE': 'divide',
              'MINIMUM': 'min', 'MAXIMUM': 'max', 'FLOORED_MODULO': 'modulo', 'ARCTAN2': 'atan2'}
    if op in simple:
        return b.binop(simple[op], a, c)
    unary = {'SQRT': 'sqrt', 'ABSOLUTE': 'absval', 'EXPONENT': 'exp', 'SIGN': 'sign', 'ROUND': 'round',
             'FLOOR': 'floor', 'CEIL': 'ceil', 'SINE': 'sin', 'COSINE': 'cos', 'TANGENT': 'tan',
             'ARCSINE': 'asin', 'ARCCOSINE': 'acos'}
    if op in unary:
        return b.unary(unary[op], a)
    if op == 'MULTIPLY_ADD':
        return b.add(b.mul(a, c), d)
    if op == 'POWER':
        return b.binop('power', a, c)
    if op == 'LOGARITHM':  # Cycles' safe_logf: 0 for non-positive inputs
        r = b.div(b.unary('ln', a), b.unary('ln', c))
        return b.ifgreater(b.binop('min', a, c), b.f(0), r, const(0.0, r.t)) if a.t == FLOAT else r
    if op == 'INVERSE_SQRT':
        r = b.div(one, b.unary('sqrt', b.binop('max', a, b.f(1e-30))))
        return b.ifgreater(a, b.f(0), r, b.f(0)) if a.t == FLOAT else r
    if op == 'LESS_THAN':
        return b.ifgreater(c, a, one, b.f(0))
    if op == 'GREATER_THAN':
        return b.ifgreater(a, c, one, b.f(0))
    if op == 'COMPARE':
        return b.ifgreater(b.unary('absval', b.sub(a, c)), b.binop('max', d, b.f(1e-5)), b.f(0), one)
    if op == 'SMOOTH_MIN':
        return _smooth_min(b, a, c, d)
    if op == 'SMOOTH_MAX':
        return b.mul(_smooth_min(b, b.mul(a, b.f(-1)), b.mul(c, b.f(-1)), d), b.f(-1))
    if op == 'TRUNC':
        return _trunc(b, a)
    if op == 'FRACT':
        return _fract(b, a)
    if op == 'MODULO':
        return b.unless_zero(c, b.sub(a, b.mul(c, _trunc(b, b.div(a, c)))), const(0.0, a.t))
    if op == 'WRAP':
        return _wrap(b, a, c, d)
    if op == 'SNAP':
        return b.mul(b.unary('floor', b.div(a, c)), c)
    if op == 'PINGPONG':
        return b.unary('absval', b.sub(b.mul(_fract(b, b.div(b.sub(a, c), b.mul(c, b.f(2)))), b.mul(c, b.f(2))), c))
    if op == 'ARCTANGENT':
        return b.binop('atan2', a, one)
    if op in ('SINH', 'COSH', 'TANH'):
        ep, en = b.unary('exp', a), b.unary('exp', b.mul(a, b.f(-1)))
        if op == 'SINH':
            return b.mul(b.sub(ep, en), b.f(0.5))
        if op == 'COSH':
            return b.mul(b.add(ep, en), b.f(0.5))
        return b.div(b.sub(ep, en), b.add(ep, en))
    if op == 'RADIANS':
        return b.mul(a, b.f(math.pi / 180))
    if op == 'DEGREES':
        return b.mul(a, b.f(180 / math.pi))
    b.warn(f"Math {op} isn't supported")
    return a


@translator('ShaderNodeMath')
def math_node(b, n, out):
    a, c, d = (b.value(s, FLOAT) for s in n.inputs[:3])
    r = _math(b, n.operation, a, c, d)
    return b.clamp(r) if n.use_clamp else r


@translator('ShaderNodeVectorMath')
def vector_math(b, n, out):
    a, c, d = (b.value(s, V3) for s in n.inputs[:3])
    scale = b.value(n.inputs[3], FLOAT)
    op = n.operation
    if op == 'CROSS_PRODUCT':
        return b.nd('crossproduct', V3, in1=a, in2=c)
    if op == 'DOT_PRODUCT':
        return b.dot(a, c)
    if op == 'DISTANCE':
        return b.length(b.sub(a, c))
    if op == 'LENGTH':
        return b.length(a)
    if op == 'SCALE':
        return b.mul(a, scale)
    if op == 'NORMALIZE':
        return b.normalize(a)
    if op == 'PROJECT':
        return b.mul(c, b.div(b.dot(a, c), b.dot(c, c)))
    if op == 'REFLECT':
        nn = b.normalize(c)
        return b.sub(a, b.mul(nn, b.mul(b.dot(nn, a), b.f(2))))
    if op == 'REFRACT':  # Cycles' refract(); MaterialX's uses another eta convention
        nn = b.normalize(c)
        d = b.dot(nn, a)
        k = b.sub(b.f(1), b.mul(b.mul(scale, scale), b.sub(b.f(1), b.mul(d, d))))
        r = b.sub(b.mul(a, scale), b.mul(nn, b.add(b.mul(scale, d), b.unary('sqrt', k))))
        return b.ifgreater(b.f(0), k, V(V3, (0.0, 0.0, 0.0)), r)
    if op == 'FACEFORWARD':
        return b.ifgreater(b.f(0), b.dot(d, c), a, b.mul(a, b.f(-1)))
    if op == 'FRACTION':
        op = 'FRACT'
    if op == 'POWER':
        return b.binop('power', a, c)
    if op == 'MULTIPLY_ADD':
        return b.add(b.mul(a, c), d)
    r = _math(b, op, a, c, d)
    return r if out.identifier == 'Vector' else b.cast(r, FLOAT)


def _smoothstep_t(t, b, smoother):
    t = b.clamp(t)
    if smoother:
        return b.mul(b.mul(b.mul(t, t), t), b.add(b.mul(t, b.sub(b.mul(t, b.f(6)), b.f(15))), b.f(10)))
    return b.mul(b.mul(t, t), b.sub(b.f(3), b.mul(t, b.f(2))))


@translator('ShaderNodeMapRange')
def map_range(b, n, out):
    vec = n.data_type == 'FLOAT_VECTOR'
    t = V3 if vec else FLOAT
    keys = ('Vector', 'From_Min_FLOAT3', 'From_Max_FLOAT3', 'To_Min_FLOAT3', 'To_Max_FLOAT3', 'Steps_FLOAT3') \
        if vec else ('Value', 'From Min', 'From Max', 'To Min', 'To Max', 'Steps')
    v, f0, f1, t0, t1, steps = (b.inp(n, k, t) for k in keys)
    frac = b.div(b.sub(v, f0), b.sub(f1, f0))
    kind = n.interpolation_type
    if kind == 'STEPPED':
        frac = b.div(b.unary('floor', b.mul(frac, b.add(steps, b.f(1)))), steps)
    elif kind in ('SMOOTHSTEP', 'SMOOTHERSTEP'):
        frac = _smoothstep_t(frac, b, kind == 'SMOOTHERSTEP')
    r = b.add(t0, b.mul(frac, b.sub(t1, t0)))
    if n.clamp and kind in ('LINEAR', 'STEPPED'):
        lo, hi = b.binop('min', t0, t1), b.binop('max', t0, t1)
        r = b.binop('min', b.binop('max', r, lo), hi)
    return r


@translator('ShaderNodeClamp')
def clamp_node(b, n, out):
    v, lo, hi = b.inp(n, 'Value', FLOAT), b.inp(n, 'Min', FLOAT), b.inp(n, 'Max', FLOAT)
    if n.clamp_type == 'RANGE':
        lo, hi = b.binop('min', lo, hi), b.binop('max', lo, hi)
    return b.clamp(v, lo, hi)


# --- vectors ------------------------------------------------------------------------------------------------

def _rotate_euler(b, v, rot, inverse=False):
    """Blender XYZ Euler rotation (R = Rz Ry Rx) of a vector, or its inverse."""
    axes = [(0, (1.0, 0.0, 0.0)), (1, (0.0, 1.0, 0.0)), (2, (0.0, 0.0, 1.0))]
    for i, axis in (reversed(axes) if inverse else axes):
        angle = b.extract(rot, i)
        if angle.const == 0:
            continue
        deg = b.mul(angle, b.f((-1 if inverse else 1) * 180 / math.pi))
        v = b.nd('rotate3d', V3, **{'in': v, 'amount': deg, 'axis': V(V3, axis)})
    return v


@translator('ShaderNodeMapping')
def mapping(b, n, out):
    kind = n.vector_type
    v = b.inp(n, 'Vector', V3)
    rot, scale = b.inp(n, 'Rotation', V3), b.inp(n, 'Scale', V3)
    loc = b.inp(n, 'Location', V3) if kind in ('POINT', 'TEXTURE') else None
    if kind == 'TEXTURE':
        return b.div(_rotate_euler(b, b.sub(v, loc), rot, inverse=True), scale)
    if kind == 'NORMAL':
        return b.normalize(_rotate_euler(b, b.div(v, scale), rot))
    r = _rotate_euler(b, b.mul(v, scale), rot)
    return b.add(r, loc) if loc is not None else r


@translator('ShaderNodeVectorRotate')
def vector_rotate(b, n, out):
    v, center = b.inp(n, 'Vector', V3), b.inp(n, 'Center', V3)
    p = b.sub(v, center)
    sign = -1 if n.invert else 1
    kind = n.rotation_type
    if kind == 'EULER_XYZ':
        r = _rotate_euler(b, p, b.inp(n, 'Rotation', V3), inverse=n.invert)
    else:
        axis = {'X_AXIS': V(V3, (1.0, 0.0, 0.0)), 'Y_AXIS': V(V3, (0.0, 1.0, 0.0)),
                'Z_AXIS': V(V3, (0.0, 0.0, 1.0))}.get(kind) or b.inp(n, 'Axis', V3)
        deg = b.mul(b.inp(n, 'Angle', FLOAT), b.f(sign * 180 / math.pi))
        r = b.nd('rotate3d', V3, **{'in': p, 'amount': deg, 'axis': axis})
    return b.add(r, center)


SPACES = {'OBJECT': 'object', 'WORLD': 'world'}


@translator('ShaderNodeVectorTransform')
def vector_transform(b, n, out):
    kind = n.vector_type.lower()
    op = 'transform' + kind
    v, src, dst = b.inp(n, 'Vector', V3), n.convert_from, n.convert_to
    if src == dst:
        return v
    if src == 'CAMERA':
        v, src = _camera_space(b, v, kind, inverse=True), 'WORLD'
    if dst != 'CAMERA':
        return v if src == dst else b.nd(op, V3, **{'in': v, 'fromspace': SPACES[src], 'tospace': SPACES[dst]})
    if src != 'WORLD':
        v = b.nd(op, V3, **{'in': v, 'fromspace': SPACES[src], 'tospace': 'world'})
    return _camera_space(b, v, kind)


@translator('ShaderNodeNormal')
def normal_node(b, n, out):
    nrm = tuple(n.outputs['Normal'].default_value)
    if out.identifier == 'Normal':
        return V(V3, nrm)
    return b.dot(b.inp(n, 'Normal', V3), V(V3, nrm))


@translator('ShaderNodeNormalMap')
def normal_map(b, n, out):
    strength = b.inp(n, 'Strength', FLOAT)
    color = b.inp(n, 'Color', C3)
    if n.space == 'TANGENT':
        # ND_normalmap's bitangent is cross(T, N); Cycles' is cross(N, T): flip green.
        # shortcut: Cycles takes the sign from MikkTSpace (mirrored UVs); add a bitangent input if those matter.
        rgb = b.add(b.mul(b.cast(color, V3), V(V3, (1.0, -1.0, 1.0))), V(V3, (0.0, 1.0, 0.0)))
        return b.to_world(b.nd('normalmap', V3, 'float', **{'in': rgb, 'scale': strength}))
    # Object/world space maps: decode, then into world space.
    vec = b.sub(b.mul(b.cast(color, V3), b.f(2)), b.f(1))
    if n.space in ('OBJECT', 'BLENDER_OBJECT'):
        vec = b.nd('transformnormal', V3, **{'in': vec, 'fromspace': 'object', 'tospace': 'world'})
    return b.normalize(b.mix(b.normal('world'), vec, b.binop('max', strength, b.f(0)), V3))


@translator('ShaderNodeBump')
def bump(b, n, out):
    # MoonRay's ND_bump_vector3 follows Cycles' svm_node_set_bump (offset shading points over the pixel footprint);
    # Strength blends like Cycles: normalize(s * bumped + (1 - s) * normal).
    world_in = b.cast(b.source(_socket(n, 'Normal', True)), V3)  # None: the shading normal
    height = b.inp(n, 'Height', FLOAT)
    distance = b.inp(n, 'Distance', FLOAT)
    if n.invert:
        distance = b.mul(distance, b.f(-1))
    strength = b.binop('max', b.inp(n, 'Strength', FLOAT), b.f(0))
    if height.const is not None or distance.const == 0 or strength.const == 0:
        return world_in
    normal_in = b.to_render(world_in)
    bumped = b.nd('bump', V3, height=height, scale=distance, normal=normal_in,
                  filter_width=b.inp(n, 'Filter Width', FLOAT))
    if strength.const == 1:
        return b.to_world(bumped)
    # ND_bump works in render space; an ND_bump without height is the render-space shading normal.
    base = normal_in or b.nd('bump', V3)
    return b.to_world(b.normalize(b.add(b.mul(bumped, strength), b.mul(base, b.sub(b.f(1), strength)))))


# --- textures -----------------------------------------------------------------------------------------------

def _tex_coords(b, n):
    return b.inp(n, 'Vector', V3, default=b.generated_coords)


@translator('ShaderNodeTexImage', 'ShaderNodeTexEnvironment')
def image_texture(b, n, out):
    image = images.image_map(n.image, b.warn)
    if not image:
        return V(C3, (1.0, 0.0, 1.0)) if out.identifier == 'Color' else b.f(1.0)
    p = {**image, 'wrap_around': getattr(n, 'extension', 'REPEAT') == 'REPEAT',
         'alpha_only': out.identifier == 'Alpha'}
    if n.bl_idname == 'ShaderNodeTexEnvironment':
        b.warn("Environment Texture on a surface isn't supported; using UVs")
    else:
        if n.projection != 'FLAT':
            b.warn(f"Image projection {n.projection} isn't supported; using flat")
        vec = b.source(_socket(n, 'Vector', True))
        if vec is not None:
            p.update(texture_coordinates='input texture coordinates', input_texture_coordinates=b.cast(vec, V3))
    img = b.node('ImageMap', C3, p)
    return b.cast(img, FLOAT) if out.identifier == 'Alpha' else img


# MaterialX Perlin noise spreads 1/1.5 as wide as Cycles' (measured: standard deviation at detail 0, 2 and 6).
NOISE_GAIN = 1.5


def _fbm(b, p, octaves, roughness, lacunarity):
    """Blender-normalised fBm in [0, 1] from MaterialX fractal3d (signed, unnormalised)."""
    octs = max(1, int(octaves) + 1)
    norm = sum(roughness ** i for i in range(octs)) or 1.0
    noise = b.nd('fractal3d', FLOAT, octaves=octs, lacunarity=lacunarity, diminish=roughness, position=p)
    return b.add(b.mul(noise, b.f(0.5 * NOISE_GAIN / norm)), b.f(0.5))


@translator('ShaderNodeTexNoise')
def noise_texture(b, n, out):
    p = b.mul(_tex_coords(b, n), b.inp(n, 'Scale', FLOAT))
    detail = _const_or_default(b, b.inp(n, 'Detail', FLOAT), 2.0, "Noise detail")
    rough = _const_or_default(b, b.inp(n, 'Roughness', FLOAT), 0.5, "Noise roughness")
    lac = _const_or_default(b, b.inp(n, 'Lacunarity', FLOAT), 2.0, "Noise lacunarity")
    if getattr(n, 'noise_type', 'FBM') != 'FBM':
        b.warn(f"Noise type {n.noise_type} is approximated by fBm")
    dist = b.inp(n, 'Distortion', FLOAT)
    if dist.ref or dist.const:
        offset = b.nd('fractal3d', V3, octaves=1, position=b.add(p, V(V3, (13.5, 7.25, 3.125))))
        p = b.add(p, b.mul(offset, dist))
    if out.identifier == 'Color':
        octs = max(1, int(detail) + 1)
        norm = sum(rough ** i for i in range(octs)) or 1.0
        c = b.nd('fractal3d', C3, octaves=octs, lacunarity=lac, diminish=rough, position=p)
        return b.add(b.mul(c, b.f(0.5 * NOISE_GAIN / norm)), b.f(0.5))
    return _fbm(b, p, detail, rough, lac)


# MoonRay's 'linear' Worley distance is the squared distance; 'linear squared' is the Euclidean one (Worley.cc).
VORONOI_METRIC = {'EUCLIDEAN': 'linear squared', 'MANHATTAN': 'manhattan', 'CHEBYCHEV': 'chebyshev',
                  'MINKOWSKI': 'minkowski'}


@translator('ShaderNodeTexVoronoi')
def voronoi(b, n, out):
    """Blender's Voronoi from MoonRay's Worley noise, which gives the 4 nearest feature points (distance, direction
    and cell id of each), one jittered point per cell like Blender. Smooth F1 uses those 4 points and distance to
    edge the 2 closest; Blender looks at every neighbouring cell, so they can differ where a farther point matters.
    Every vectorized Worley sample takes ~1 MB of shading arena and MoonRay evaluates a map input again for every
    use: ~20 Worley samples per shade crash a render, so keep each feature to a few."""
    scale = b.inp(n, 'Scale', FLOAT)
    p = b.mul(_tex_coords(b, n), scale)
    feature, k = n.feature, out.identifier
    if n.voronoi_dimensions != '3D':
        b.warn(f"Voronoi {n.voronoi_dimensions} is approximated in 3D")
    detail = b.inp(n, 'Detail', FLOAT)
    if detail.ref or detail.const > 0:
        b.warn("Voronoi detail isn't supported")
    # Distance to edge and n-sphere radius are Euclidean in Blender, whatever the metric.
    metric = n.distance if feature in ('F1', 'F2', 'SMOOTH_F1') else 'EUCLIDEAN'
    cache = {}

    def worley(mode, i):
        if (mode, i) not in cache:
            params = {'space': 'input texture coordinates', 'input_texture_coordinates': p,
                      'jitter': b.inp(n, 'Randomness', FLOAT), 'distance_method': VORONOI_METRIC[metric],
                      'minkowski_number': b.inp(n, 'Exponent', FLOAT), 'output_mode': mode,
                      'F1': 0.0, 'cell_id': f'f{i + 1}', f'F{i + 1}': 1.0}
            r = b.node('NoiseWorleyMap_v3', C3, params)
            cache[mode, i] = r if mode == 'cell id' else b.extract(r, 0) if mode == 'distance' else b.cast(r, V3)
        return cache[mode, i]

    def offset(i):
        """Shading point -> feature point i: the unit gradient times the distance, measured in the metric."""
        g = worley('gradient', i)
        d = worley('distance', i)
        if metric != 'EUCLIDEAN':
            a = b.unary('absval', g)
            if metric == 'MANHATTAN':
                norm = b.dot(a, V(V3, (1.0, 1.0, 1.0)))
            elif metric == 'CHEBYCHEV':
                norm = b.binop('max', b.binop('max', b.extract(a, 0), b.extract(a, 1)), b.extract(a, 2))
            else:
                e = b.inp(n, 'Exponent', FLOAT)
                norm = b.binop('power', b.dot(b.binop('power', a, e), V(V3, (1.0, 1.0, 1.0))), b.div(b.f(1), e))
            d = b.div(d, b.binop('max', norm, b.f(1e-6)))
        return b.mul(g, d)

    nearest = 1 if feature == 'F2' else 0
    if feature == 'DISTANCE_TO_EDGE':
        # Distance to the bisector of the two closest points, (d1^2 - d0^2) / (2 |p1 - p0|). Blender takes the
        # nearest bisector of all neighbours; it's this one but near corners.
        if k != 'Distance':
            return b.f(0.0)
        d0, d1 = worley('distance', 0), worley('distance', 1)
        chord = b.length(b.sub(b.mul(worley('gradient', 1), d1), b.mul(worley('gradient', 0), d0)))
        sq = lambda d: b.nd('power', FLOAT, in1=d, in2=2.0)  # noqa: E731
        return b.div(b.sub(sq(d1), sq(d0)), b.mul(chord, b.f(2)))
    if feature == 'N_SPHERE_RADIUS':
        # Half the distance from the closest point to its nearest other point: F2 seen from the closest point.
        if k != 'Radius':
            return b.f(0.0)
        f2 = b.node('NoiseWorleyMap_v3', C3, {
            'space': 'input texture coordinates', 'input_texture_coordinates': b.add(p, offset(0)),
            'jitter': b.inp(n, 'Randomness', FLOAT), 'distance_method': VORONOI_METRIC['EUCLIDEAN'],
            'output_mode': 'distance', 'F1': 0.0, 'F2': 1.0})
        return b.mul(b.extract(f2, 0), b.f(0.5))
    if k == 'Color':
        if feature == 'SMOOTH_F1':
            b.warn("Voronoi Smooth F1 colour is the closest cell's")
        return worley('cell id', nearest)
    if k == 'Position':
        if feature == 'SMOOTH_F1':
            b.warn("Voronoi Smooth F1 position is the closest point's")
        return b.div(b.add(p, offset(nearest)), scale)
    if k != 'Distance':
        b.warn(f"Voronoi output {k} isn't supported")
        return b.f(0.0)
    if feature != 'SMOOTH_F1':
        return worley('distance', nearest)
    # Cycles' voronoi_smooth_f1 over the 4 nearest points, farthest first. Each step is
    # sd' = mix(sd, d, h) - s h (1 - h), h = smoothstep(0.5 + 0.5 (sd - d) / s), which is d + H(sd - d): a RampMap of
    # H keeps every sd used once (MoonRay evaluates a map input again for each use, and every vectorized Worley
    # sample takes ~1 MB of shading arena: 22 of them per shade crashed).
    s = min(max(_const_or_default(b, b.inp(n, 'Smoothness', FLOAT), 1.0, "Voronoi smoothness") / 2, 0.0), 0.5)
    if s == 0:
        return worley('distance', 0)

    def neg_h(x):  # -H(x) >= 0: 0 above s, -x below -s
        t = min(max(0.5 + 0.5 * x / s, 0.0), 1.0)
        h = t * t * (3 - 2 * t)
        return -(x * (1 - h) - s * h * (1 - h))

    span = 16.0  # beyond any distance difference: -H is linear down there, exactly as the ramp interpolates
    xs = [-span] + [-s + 2 * s * i / 7 for i in range(8)] + [span]  # RAMP_MAX knots: one ramp (max error 0.004)
    sd = worley('distance', 3)
    for i in (2, 1, 0):
        d = worley('distance', i)
        t = b.add(b.mul(b.sub(sd, d), b.f(0.5 / span)), b.f(0.5))
        ramp = _ramp(b, t, [(x + span) / (2 * span) for x in xs], [(neg_h(x),) * 3 for x in xs], [1] * len(xs))
        sd = b.sub(d, b.extract(ramp, 0))
    return sd


@translator('ShaderNodeTexWave')
def wave(b, n, out):
    p = b.mul(_tex_coords(b, n), b.inp(n, 'Scale', FLOAT))
    # Avoid exact zero (Blender adds the same epsilon).
    p = b.mul(b.add(p, b.f(0.000001)), b.f(0.999999))
    if n.wave_type == 'BANDS':
        d = n.bands_direction
        val = b.mul(b.extract(p, 'XYZ'.index(d)), b.f(20)) if d in 'XYZ' else \
            b.mul(b.add(b.add(b.extract(p, 0), b.extract(p, 1)), b.extract(p, 2)), b.f(10))
    else:
        d = n.rings_direction
        q = p if d == 'SPHERICAL' else b.mul(p, V(V3, tuple(0.0 if 'XYZ'.index(d) == i else 1.0 for i in range(3))))
        val = b.mul(b.length(q), b.f(20))
    dist = b.inp(n, 'Distortion', FLOAT)
    if dist.ref or dist.const:
        ds = b.inp(n, 'Detail Scale', FLOAT)
        fbm = _fbm(b, b.mul(p, ds), _const_or_default(b, b.inp(n, 'Detail', FLOAT), 2.0, "Wave detail"),
                   _const_or_default(b, b.inp(n, 'Detail Roughness', FLOAT), 0.5, "Wave roughness"), 2.0)
        val = b.add(val, b.mul(dist, b.sub(b.mul(fbm, b.f(2)), b.f(1))))
    val = b.add(val, b.inp(n, 'Phase Offset', FLOAT))
    prof = n.wave_profile
    if prof == 'SIN':
        fac = b.add(b.f(0.5), b.mul(b.f(0.5), b.unary('sin', b.sub(val, b.f(math.pi / 2)))))
    elif prof == 'SAW':
        fac = _fract(b, b.div(val, b.f(2 * math.pi)))
    else:
        x = b.div(val, b.f(2 * math.pi))
        fac = b.mul(b.unary('absval', b.sub(x, b.unary('floor', b.add(x, b.f(0.5))))), b.f(2))
    return fac if out.identifier == 'Fac' else b.cast(fac, C3)


@translator('ShaderNodeTexMagic')
def magic(b, n, out):
    p = b.mul(_tex_coords(b, n), b.inp(n, 'Scale', FLOAT))
    dist = b.inp(n, 'Distortion', FLOAT)
    px, py, pz = (b.extract(p, i) for i in range(3))
    neg = lambda v: b.mul(v, b.f(-1))  # noqa: E731
    sin, cos = (lambda v: b.unary('sin', v)), (lambda v: b.unary('cos', v))
    x = sin(b.mul(b.add(b.add(px, py), pz), b.f(5)))
    y = cos(b.mul(b.sub(b.add(neg(px), py), pz), b.f(5)))
    z = neg(cos(b.mul(b.add(b.sub(neg(px), py), pz), b.f(5))))
    depth = n.turbulence_depth
    steps = [  # Blender's svm_magic: (component, function) per extra depth level
        ('y', lambda x, y, z: neg(cos(b.add(b.sub(x, y), z)))),
        ('x', lambda x, y, z: cos(b.sub(b.sub(x, y), z))),
        ('z', lambda x, y, z: sin(b.sub(b.sub(neg(x), y), z))),
        ('x', lambda x, y, z: neg(cos(b.sub(b.add(neg(x), y), z)))),
        ('y', lambda x, y, z: neg(sin(b.add(b.add(neg(x), y), z)))),
        ('y', lambda x, y, z: neg(cos(b.add(b.add(neg(x), y), z)))),
        ('x', lambda x, y, z: cos(b.add(b.add(x, y), z))),
        ('z', lambda x, y, z: sin(b.sub(b.add(x, y), z))),
        ('x', lambda x, y, z: neg(cos(b.add(b.sub(neg(x), y), z)))),
        ('y', lambda x, y, z: neg(sin(b.add(b.sub(x, y), z)))),
    ]
    if depth > 0:
        x, y, z = b.mul(x, dist), b.mul(y, dist), b.mul(z, dist)
        for comp, fn in steps[:depth]:
            v = b.mul(fn(x, y, z), dist)
            x, y, z = (v if comp == 'x' else x), (v if comp == 'y' else y), (v if comp == 'z' else z)
    if dist.ref or dist.const:
        d2 = b.mul(dist, b.f(2))
        x, y, z = b.div(x, d2), b.div(y, d2), b.div(z, d2)
    color = b.combine(C3, b.sub(b.f(0.5), x), b.sub(b.f(0.5), y), b.sub(b.f(0.5), z))
    return color if out.identifier == 'Color' else b.cast(color, FLOAT)


@translator('ShaderNodeTexChecker')
def checker(b, n, out):
    p = b.mul(b.add(b.mul(_tex_coords(b, n), b.inp(n, 'Scale', FLOAT)), b.f(0.000001)), b.f(0.999999))
    s = b.unary('floor', p)
    total = b.add(b.add(b.unary('absval', b.extract(s, 0)), b.unary('absval', b.extract(s, 1))),
                  b.unary('absval', b.extract(s, 2)))
    odd = b.binop('modulo', total, b.f(2))  # 1 where Cycles picks colour 1
    if out.identifier == 'Fac':
        return odd
    return b.mix(b.inp(n, 'Color2', C3), b.inp(n, 'Color1', C3), odd)


@translator('ShaderNodeTexGradient')
def gradient(b, n, out):
    p = _tex_coords(b, n)
    x, y = b.extract(p, 0), b.extract(p, 1)
    kind = n.gradient_type
    if kind == 'LINEAR':
        r = x
    elif kind == 'QUADRATIC':
        r = b.binop('max', x, b.f(0))
        r = b.mul(r, r)
    elif kind == 'EASING':
        r = b.clamp(x)
        t = b.mul(r, r)
        r = b.sub(b.mul(t, b.f(3)), b.mul(b.mul(t, r), b.f(2)))
    elif kind == 'DIAGONAL':
        r = b.mul(b.add(x, y), b.f(0.5))
    elif kind == 'RADIAL':
        r = b.add(b.div(b.binop('atan2', y, x), b.f(2 * math.pi)), b.f(0.5))
    else:
        r = b.binop('max', b.sub(b.f(0.999999), b.length(p)), b.f(0))
        if kind == 'QUADRATIC_SPHERE':
            r = b.mul(r, r)
    r = b.clamp(r)
    return r if out.identifier == 'Fac' else b.cast(r, C3)


@translator('ShaderNodeTexWhiteNoise')
def white_noise(b, n, out):
    # Cycles hashes the coordinate bits; cell noise on a very fine lattice is as random per point.
    p = b.mul(_tex_coords(b, n), b.f(1e5))
    if out.identifier == 'Value':
        return b.nd('cellnoise3d', FLOAT, position=p)
    parts = [b.nd('cellnoise3d', FLOAT, position=b.add(p, V(V3, off)))
             for off in ((0.0, 0.0, 0.0), (17.0, 31.0, 47.0), (53.0, 71.0, 89.0))]
    return b.combine(C3, *parts)


@translator('ShaderNodeTexBrick')
def brick(b, n, out):
    p = b.mul(_tex_coords(b, n), b.inp(n, 'Scale', FLOAT))
    px, py = b.extract(p, 0), b.extract(p, 1)
    width = b.inp(n, 'Brick Width', FLOAT)
    height = b.inp(n, 'Row Height', FLOAT)
    row = b.unary('floor', b.div(py, height))
    offset = b.f(0)
    if n.squash_frequency and n.squash != 1.0:
        hit = b.binop('modulo', row, b.f(n.squash_frequency))
        width = b.ifgreater(hit, b.f(0.5), width, b.mul(width, b.f(n.squash)))
    if n.offset_frequency and n.offset:
        # Every offset_frequency-th row is shifted by offset * its brick width.
        hit = b.binop('modulo', row, b.f(n.offset_frequency))
        offset = b.ifgreater(hit, b.f(0.5), b.f(0), b.mul(width, b.f(n.offset)))
    xo = b.add(px, offset)
    col = b.unary('floor', b.div(xo, width))
    x = b.sub(xo, b.mul(width, col))
    y = b.sub(py, b.mul(height, row))
    tint = b.clamp(b.add(b.nd('cellnoise3d', FLOAT, position=b.combine(V3, col, row, b.f(0.5))),
                         b.inp(n, 'Bias', FLOAT)))
    min_dist = b.binop('min', b.binop('min', x, y), b.binop('min', b.sub(width, x), b.sub(height, y)))
    size, smooth = b.inp(n, 'Mortar Size', FLOAT), b.inp(n, 'Mortar Smooth', FLOAT)
    t = b.sub(b.f(1), b.div(min_dist, b.binop('max', size, b.f(1e-6))))
    if smooth.const == 0:
        mortar = b.ifgreater(min_dist, size, b.f(0), b.f(1))
    else:
        mortar = b.ifgreater(min_dist, size, b.f(0),
                             _smoothstep_t(b.div(t, b.binop('max', smooth, b.f(1e-6))), b, False))
    if out.identifier == 'Fac':
        return mortar
    color = b.mix(b.inp(n, 'Color1', C3), b.inp(n, 'Color2', C3), tint)
    return b.mix(color, b.inp(n, 'Mortar', C3), mortar)


@translator('ShaderNodeTexGabor')
def gabor(b, n, out):
    b.warn("Gabor noise is approximated by Perlin noise")
    p = b.mul(_tex_coords(b, n), b.mul(b.inp(n, 'Scale', FLOAT), b.inp(n, 'Frequency', FLOAT)))
    v = b.nd('noise3d', FLOAT, position=p)
    return b.add(b.mul(v, b.f(0.5)), b.f(0.5)) if out.identifier == 'Intensity' else v


@translator('ShaderNodeTexSky', 'ShaderNodeTexIES', 'ShaderNodeTexPointDensity')
def unsupported_texture(b, n, out):
    b.warn(f"{n.bl_idname} isn't supported on surfaces")
    return V(C3, (0.0, 0.0, 0.0)) if out.type == 'RGBA' else b.f(0.0)


# --- materials ----------------------------------------------------------------------------------------------

TERMINALS = (('surface', 'Surface', 'shader'), ('volume', 'Volume', 'volume'),
             ('displacement', 'Displacement', 'displacement'))


def _texture_spaces(depsgraph):
    """{material: (offset and scale from object to Generated coordinates, from the first mesh using it (texture space);
    name of the active UV map, None if its meshes have different ones)}"""
    spaces = {}
    for inst in depsgraph.object_instances:
        obj = inst.object
        if obj.type != 'MESH':
            continue
        uv = obj.data.uv_layers.active
        uv = uv and uv.name
        for material in {s.material for s in obj.material_slots if s.material}:
            if material not in spaces:
                loc, size = obj.data.texspace_location, obj.data.texspace_size
                scale = tuple(0.5 / s if s else 1.0 for s in size)
                spaces[material] = tuple(0.5 - l * sc for l, sc in zip(loc, scale)), scale, uv
            elif spaces[material][2] != uv:
                spaces[material] = *spaces[material][:2], None
    return spaces


def translate_material(material, prim_path, depsgraph=None, always=True, generated=None):
    """({terminal: network}, or None to keep Blender's own export; the Builder.reads of the networks).
    always=False translates only materials that use MoonRay nodes. generated: see Builder."""
    tree = material.node_tree if material.use_nodes else None
    out = tree and tree.get_output_node('CYCLES')
    if not out:
        return None, set()
    networks, reads, warnings, moonray = {}, set(), [], False
    for terminal, socket_name, want in TERMINALS:
        b = Builder(f'{prim_path}/mr_{terminal}', generated, warnings)
        if depsgraph is not None:
            r = depsgraph.scene_eval.render
            b.aspect = (r.resolution_x * r.pixel_aspect_x) / max(r.resolution_y * r.pixel_aspect_y, 1e-6)
        b.volume_grid = density_grid(material) if terminal == 'volume' else None
        v = b.source(out.inputs[socket_name])
        if v is None:
            continue
        if terminal == 'surface':
            v = b.link(v, 'material')
        elif terminal == 'displacement' and v.t in SIZE:
            v = b.node('VectorDisplacement', 'displacement', {'vector': b.cast(v, V3), 'source_space': 'object'})
        if v is None or v.t != want:
            continue
        moonray |= b.uses_moonray
        reads |= b.reads
        networks[terminal] = b.network(v)
    if 'volume' in networks and not out.inputs['Surface'].is_linked:
        # Volume only: Cycles draws no surface, but hdMoonray would keep Blender's default one. An empty terminal
        # removes it (presence 0 isn't enough: camera rays would skip the volume too).
        networks['surface'] = {'nodes': [], 'connections': []}
    if not networks or not (always or moonray):
        return None, set()
    for w in warnings:
        print(f"MoonRay: material '{material.name}': {w}")
    return networks, reads


def _uv_maps(tree):
    """The attributes Blender's own export of a tree reads: named UV maps (it has no other attribute nodes)."""
    reads = set()
    for n in tree.nodes if tree else ():
        if n.bl_idname == 'ShaderNodeUVMap' and n.uv_map:
            reads.add((n.uv_map, 'vec2'))
        elif n.bl_idname == 'ShaderNodeGroup':
            reads |= _uv_maps(n.node_tree)
    return reads


def material_overrides(depsgraph):
    """(Overrides for every material in the depsgraph, {material's address: the attributes it reads} for
    objects.object_overrides)."""
    networks, reads = {}, {}
    override = depsgraph.view_layer_eval.material_override  # every surface shows this material (clay renders)
    spaces = functools.cache(lambda: _texture_spaces(depsgraph))  # only if a material reads Generated or a UV map
    for idb in depsgraph.ids:
        if isinstance(idb, bpy.types.Material):
            ptr = idb.as_pointer()
            try:
                # The meshes have idb in their slots, also when it shows the override.
                networks[idb], reads[ptr] = translate_material(
                    override or idb, host.address(idb), depsgraph, generated=lambda: spaces().get(idb))
            except Exception as e:  # never lose the render over one material: fall back to Blender's export
                print(f"MoonRay: material '{idb.name}' couldn't be translated ({e!r}); using Blender's export")
                networks[idb] = None
            if networks[idb] is None:
                reads[ptr] = _uv_maps(idb.node_tree)
    return {'material': networks}, reads
