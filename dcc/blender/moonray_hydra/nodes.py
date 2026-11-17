# MoonRay's own shaders as Blender shader nodes. Node classes are generated from shader_nodes.json
# (scripts/gen_blender_settings.py); export.py turns node trees that use them into hdMoonray networks.
import json
import re
from pathlib import Path

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, FloatVectorProperty, IntProperty, StringProperty

SHADERS = json.loads((Path(__file__).parent / 'shader_nodes.json').read_text())
ATTRS_BY_CLASS = {s['class']: {a['name']: a for a in s['attrs']} for s in SHADERS}

# Socket types: value attributes that can be bound to a map, and SceneObject attributes by interface kind.
VALUE_SOCKETS = {'Float': 'NodeSocketFloat', 'Rgb': 'NodeSocketColor', 'Rgba': 'NodeSocketColor',
                 'Vec2f': 'NodeSocketVector', 'Vec3f': 'NodeSocketVector', 'Vec4f': 'NodeSocketColor'}
LINK_SOCKETS = {'material': 'NodeSocketShader', 'volume': 'NodeSocketShader', 'map': 'NodeSocketColor',
                'normal': 'NodeSocketVector', 'displacement': 'NodeSocketVector'}
OUTPUTS = {'world': ('NodeSocketShader', "Environment"), 'material': ('NodeSocketShader', "Material"),
           'volume': ('NodeSocketShader', "Volume"),
           'map': ('NodeSocketColor', "Color"), 'normal': ('NodeSocketVector', "Normal"),
           'displacement': ('NodeSocketVector', "Displacement")}
MENUS = [('material', "Materials"), ('map', "Maps"), ('normal', "Normal Maps"), ('displacement', "Displacement"),
         ('volume', "Volumes"), ('world', "World")]
# MoonRay array attributes, edited as text: numbers separated by spaces, tuples by ';'.
ARRAY_TYPES = {'FloatVector': ('float[]', 1), 'IntVector': ('int[]', 1), 'StringVector': ('string[]', 1),
               'Vec2fVector': ('vec2[]', 2), 'Vec3fVector': ('vec3[]', 3), 'RgbVector': ('vec3[]', 3)}
SIZES = {'Rgb': 3, 'Rgba': 4, 'Vec2f': 2, 'Vec3f': 3, 'Vec4f': 4}
# export.V types of MoonRay attributes and node outputs.
ATTR_TYPES = {'Float': 'float', 'Rgb': 'color3', 'Rgba': 'color4', 'Vec2f': 'vector2', 'Vec3f': 'vector3',
              'Vec4f': 'color4'}
OUTPUT_TYPES = {'material': 'shader', 'volume': 'volume', 'map': 'color3', 'normal': 'normal',
                'displacement': 'displacement', 'world': 'world'}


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

    def export(self, b, output):
        """Adds this node to the export.Builder b; returns its output as an export.V."""
        params, sockets = {}, self.sockets()
        for a in self.ATTRS:
            name = a['name']
            if _is_socket(a):
                v = b.source(sockets[name])
                if 'socket' in a:
                    params[name] = b.link(v, a['socket'])
                elif v is not None:
                    params[name] = b.cast(v, ATTR_TYPES[a['type']])
                else:
                    params[name] = _socket_value(a, sockets[name])
            else:
                v = _prop_value(a, getattr(self, 'mr_' + name))
                if v is not None:
                    params[name] = v
        return b.node(self.CLASS, OUTPUT_TYPES[self.KIND], params)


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
