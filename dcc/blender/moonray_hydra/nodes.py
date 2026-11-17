# MoonRay's own shaders as Blender shader nodes, and the export of node trees to hdMoonray.
#
# Blender's Hydra export only knows its own nodes (as MaterialX). For a material that uses MoonRay nodes, the
# extension builds the whole network itself and sends it as the "moonray:material:<material prim path>" render
# setting; hdMoonray's Material.cc uses it in place of Blender's network, per terminal (surface, volume,
# displacement). Node classes are generated from shader_nodes.json (scripts/gen_blender_settings.py).
import json
import re
from pathlib import Path

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, FloatVectorProperty, IntProperty, StringProperty

SHADERS = json.loads((Path(__file__).parent / 'shader_nodes.json').read_text())

# Socket types: value attributes that can be bound to a map, and SceneObject attributes by interface kind.
VALUE_SOCKETS = {'Float': 'NodeSocketFloat', 'Rgb': 'NodeSocketColor', 'Rgba': 'NodeSocketColor',
                 'Vec2f': 'NodeSocketVector', 'Vec3f': 'NodeSocketVector', 'Vec4f': 'NodeSocketColor'}
LINK_SOCKETS = {'material': 'NodeSocketShader', 'volume': 'NodeSocketShader', 'map': 'NodeSocketColor',
                'normal': 'NodeSocketVector', 'displacement': 'NodeSocketVector'}
OUTPUTS = {'material': ('NodeSocketShader', "Material"), 'volume': ('NodeSocketShader', "Volume"),
           'map': ('NodeSocketColor', "Color"), 'normal': ('NodeSocketVector', "Normal"),
           'displacement': ('NodeSocketVector', "Displacement")}
MENUS = [('material', "Materials"), ('map', "Maps"), ('normal', "Normal Maps"), ('displacement', "Displacement"),
         ('volume', "Volumes")]
# MoonRay array attributes, edited as text: numbers separated by spaces, tuples by ';'.
ARRAY_TYPES = {'FloatVector': ('float[]', 1), 'IntVector': ('int[]', 1), 'StringVector': ('string[]', 1),
               'Vec2fVector': ('vec2[]', 2), 'Vec3fVector': ('vec3[]', 3), 'RgbVector': ('vec3[]', 3)}
SIZES = {'Rgb': 3, 'Rgba': 4, 'Vec2f': 2, 'Vec3f': 3, 'Vec4f': 4}


def _label(a):
    return a['label'].replace('_', ' ').title()


def _is_socket(a):
    return 'socket' in a or (a.get('bindable') and a['type'] in VALUE_SOCKETS)


def _array_text(a):
    _, n = ARRAY_TYPES[a['type']]
    if n == 1:
        return ' '.join(str(v) for v in a['default'])
    return '; '.join(' '.join(str(c) for c in v) for v in a['default'])


def _prop(a):
    kw = dict(name=_label(a), description=a['comment'], update=lambda self, ctx: self.refresh())
    t, default = a['type'], a.get('default')
    if 'enum' in a:
        key = next((k for k, v in a['enum'] if v == default), a['enum'][0][0])
        return EnumProperty(items=[(k, k.title(), "") for k, _ in a['enum']], default=key, **kw)
    if t == 'Bool':
        return BoolProperty(default=bool(default), **kw)
    if t == 'Int':
        return IntProperty(default=int(default), **kw)
    if t == 'Float':
        return FloatProperty(default=float(default), **kw)
    if t in SIZES:
        subtype = 'COLOR' if t.startswith('Rgb') else 'NONE'
        return FloatVectorProperty(size=SIZES[t], default=[float(v) for v in default], subtype=subtype, **kw)
    if t == 'String':
        return StringProperty(default=default or "", subtype='FILE_PATH' if a.get('filename') else 'NONE', **kw)
    if t in ARRAY_TYPES:
        return StringProperty(default=_array_text(a), **kw)
    return None


def _prop_value(a, v):
    """A node property as JSON for hdMoonray (see valueFromJson in Material.cc), or None to leave the default."""
    t = a['type']
    if t == 'String':
        if not v:
            return None
        return {'asset': bpy.path.abspath(v)} if a.get('filename') else v
    if t in ARRAY_TYPES:
        kind, n = ARRAY_TYPES[t]
        parse = str if kind == 'string[]' else (int if kind == 'int[]' else float)
        try:
            items = [[parse(x) for x in g.split()] for g in v.split(';')] if n > 1 else [parse(x) for x in v.split()]
        except ValueError:
            print(f"MoonRay: can't read '{v}' as {t} for {a['name']}")
            return None
        return {'t': kind, 'v': items} if items else None
    if t in SIZES:
        return [float(c) for c in v]
    return v  # bool, int, float, enum key (hdMoonray sets enums by name)


def _socket_value(a, socket):
    v = socket.default_value
    if a['type'] == 'Float':
        return float(v)
    return [float(c) for c in v][:SIZES[a['type']]]


class MoonRayNode:
    """Mixed into the generated node classes. CLASS is the MoonRay class, ATTRS its shader_nodes.json attributes."""
    bl_width_default = 200

    @classmethod
    def poll(cls, ntree):
        return ntree.bl_idname == 'ShaderNodeTree'

    def init(self, context):
        for a in self.ATTRS:
            if not _is_socket(a):
                continue
            s = self.inputs.new(LINK_SOCKETS[a['socket']] if 'socket' in a else VALUE_SOCKETS[a['type']],
                                _label(a), identifier=a['name'])
            if 'socket' in a:
                s.hide_value = True
            elif a['type'] == 'Float':
                s.default_value = a['default']
            else:
                d = [float(c) for c in a['default']]
                n = len(s.default_value)
                s.default_value = (d + [1.0] * n)[:n]
        socket_type, name = OUTPUTS[self.KIND]
        self.outputs.new(socket_type, name)
        self.refresh()

    def _enabled(self, a):
        for attr, want in a.get('enable_if', {}).items():
            prop = 'mr_' + attr
            if not hasattr(self, prop):
                continue  # condition on a bound input: can't tell, keep it visible
            v = getattr(self, prop)
            have = ('true' if v else 'false') if isinstance(v, bool) else str(v)
            if have != want:
                return False
        return True

    def refresh(self):
        # Show only the inputs MoonRay uses with the current toggles ("enable if" metadata).
        sockets = self.sockets()
        for a in self.ATTRS:
            if a['name'] in sockets:
                sockets[a['name']].enabled = self._enabled(a)

    def sockets(self):
        # By identifier (the MoonRay attribute name); inputs[...] looks sockets up by their label.
        return {s.identifier: s for s in self.inputs}

    def _draw_props(self, layout, compact):
        for a in self.ATTRS:
            if _is_socket(a) or not self._enabled(a):
                continue
            if compact and not ('enum' in a or a['type'] in ('Bool', 'String')):
                continue
            layout.prop(self, 'mr_' + a['name'])

    def draw_buttons(self, context, layout):
        self._draw_props(layout, compact=True)

    def draw_buttons_ext(self, context, layout):
        self._draw_props(layout, compact=False)

    def export(self, builder, output):
        path = builder.path(self)
        params, sockets = {}, self.sockets()
        for a in self.ATTRS:
            name = a['name']
            if _is_socket(a):
                s = sockets[name]
                src = builder.source(s)
                if src:
                    builder.connect(src, path, name)
                elif 'socket' not in a:
                    params[name] = _socket_value(a, s)
            else:
                v = _prop_value(a, getattr(self, 'mr_' + name))
                if v is not None:
                    params[name] = v
        builder.add(path, self.CLASS, params)
        return path, 'out'


def _node_class(shader):
    ann = {}
    for a in shader['attrs']:
        if not _is_socket(a):
            p = _prop(a)
            if p is not None:
                ann['mr_' + a['name']] = p
    label = re.sub(r'(?<=[a-z0-9])(?=[A-Z])', ' ', shader['class']).replace('_', ' ')
    return type('MOONRAY_NODE_' + shader['class'], (MoonRayNode, bpy.types.Node), {
        'bl_idname': 'MoonRay' + shader['class'], 'bl_label': label,
        'bl_width_default': 240 if shader['kind'] == 'material' else 200,
        'CLASS': shader['class'], 'KIND': shader['kind'], 'ATTRS': shader['attrs'], '__annotations__': ann})


NODE_CLASSES = [_node_class(s) for s in SHADERS]


# --- export ---------------------------------------------------------------------------------------------------

# Translators for Blender's built-in nodes: bl_idname -> fn(builder, node, output socket) -> (path, output) or None.
TRANSLATORS = {}


class Builder:
    """Collects one terminal's network in dependency order: the root is added last (hdMoonray's terminal)."""

    def __init__(self, prefix):
        self.prefix, self.nodes, self.connections = prefix, [], []
        self.done, self.paths, self.uses_moonray, self.unsupported = {}, {}, False, []

    def path(self, node, suffix=''):
        key = (node.name, suffix)
        if key not in self.paths:
            base = re.sub(r'\W', '_', node.name + suffix)
            if not re.match(r'[A-Za-z_]', base):
                base = 'n' + base
            name, i = base, 1
            while name in self.paths.values():
                name, i = f'{base}_{i}', i + 1
            self.paths[key] = name
        return f'{self.prefix}/{self.paths[key]}'

    def add(self, path, type_, params):
        self.nodes.append({'path': path, 'type': type_, 'params': params})

    def connect(self, src, path, input_name):
        self.connections.append([src[0], src[1], path, input_name])

    def source(self, socket):
        """The (path, output) feeding an input socket, exporting the upstream nodes first; None if unconnected."""
        while socket.is_linked:
            link = socket.links[0]
            if not link.is_valid or link.is_muted:
                return None
            node = link.from_node
            if node.bl_idname == 'NodeReroute':
                socket = node.inputs[0]
                continue
            return self.emit(node, link.from_socket)
        return None

    def emit(self, node, output):
        key = (node.name, output.identifier)
        if key not in self.done:
            self.done[key] = None  # cycle guard
            if node.mute:
                result = None
            elif isinstance(node, MoonRayNode):
                self.uses_moonray = True
                result = node.export(self, output)
            elif node.bl_idname in TRANSLATORS:
                result = TRANSLATORS[node.bl_idname](self, node, output)
            else:
                self.unsupported.append(f"{node.bl_idname} ('{node.name}')")
                result = None
            self.done[key] = result
        return self.done[key]


TERMINALS = (('surface', 'Surface'), ('volume', 'Volume'), ('displacement', 'Displacement'))


def material_network(material, prim_path):
    """JSON for hdMoonray's "moonray:material:<prim>" setting, or "" to keep Blender's own export."""
    tree = material.node_tree if material.use_nodes else None
    out = tree and tree.get_output_node('CYCLES')
    if not out:
        return ""
    networks = {}
    for terminal, socket_name in TERMINALS:
        b = Builder(f'{prim_path}/mr_{terminal}')
        if b.source(out.inputs[socket_name]) and b.uses_moonray:
            networks[terminal] = {'nodes': b.nodes, 'connections': b.connections}
            for n in b.unsupported:
                print(f"MoonRay: material '{material.name}': {n} isn't supported; its link is ignored")
    return json.dumps(networks) if networks else ""


def material_settings(depsgraph, sent):
    """Render settings for every material in the depsgraph. `sent` holds the keys sent before, so that a
    material that no longer needs an override gets "" (Hydra keeps settings it was given)."""
    result = {}
    for idb in depsgraph.ids:
        if isinstance(idb, bpy.types.Material):
            # Blender's Hydra export names material prims after the evaluated ID's address.
            path = f'/scene/M_{idb.as_pointer():016X}'
            result[f'moonray:material:{path}'] = material_network(idb, path)
    for key in sent - result.keys():
        result[key] = ""
    sent.clear()
    sent.update(k for k, v in result.items() if v)
    return result


# --- UI -------------------------------------------------------------------------------------------------------

def _menu_class(kind, label):
    def draw(self, context):
        for c in NODE_CLASSES:
            if c.KIND == kind:
                op = self.layout.operator('node.add_node', text=c.bl_label)
                op.type, op.use_transform = c.bl_idname, True
    return type(f'NODE_MT_moonray_{kind}', (bpy.types.Menu,), {'bl_label': label, 'draw': draw})


MENU_CLASSES = [_menu_class(k, label) for k, label in MENUS]


class NODE_MT_moonray(bpy.types.Menu):
    bl_label = "MoonRay"

    def draw(self, context):
        for m in MENU_CLASSES:
            self.layout.menu(m.__name__)


def _draw_add_menu(self, context):
    if context.engine == 'HYDRA_MOONRAY':
        self.layout.separator()
        self.layout.menu('NODE_MT_moonray')


classes = (*NODE_CLASSES, *MENU_CLASSES, NODE_MT_moonray)


def register():
    for c in classes:
        bpy.utils.register_class(c)
    bpy.types.NODE_MT_shader_node_add_all.append(_draw_add_menu)


def unregister():
    bpy.types.NODE_MT_shader_node_add_all.remove(_draw_add_menu)
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
