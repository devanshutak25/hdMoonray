# MoonRay's own shaders as Blender shader nodes. Node classes are generated from the class metadata in
# catalogue.py; export.py turns node trees that use them into hdMoonray networks.
#
# Each node is a ShaderNodeCustomGroup over a generated inner tree ('.MoonRay <class>', one per class), so its inputs sit
# in Blender's socket panels like Principled BSDF's: the tree's interface has MoonRay's attribute groups as panels, show_*
# switches as panel toggles and enums as menu sockets. Every attribute is an input socket; socket identifiers are the
# tree's own (Socket_N), tree['moonray_ids'] maps them to MoonRay attribute names. The inner tree computes nothing for
# Cycles or EEVEE: it routes every input through Switch / Index Switch nodes into a bundle on a hidden output, so
# Blender's socket usage inference greys out the inputs MoonRay ignores ("enable if" and "disable when" metadata).
import bpy
from bpy.app.handlers import persistent

from . import catalogue

TREE_VERSION = 3  # bump when _build_tree changes: trees and the nodes using them are rebuilt on load

# Socket types: value attributes that can be bound to a map, and SceneObject attributes by interface kind.
VALUE_SOCKETS = {'Float': 'NodeSocketFloat', 'Rgb': 'NodeSocketColor', 'Rgba': 'NodeSocketColor',
                 'Vec2f': 'NodeSocketVector', 'Vec3f': 'NodeSocketVector', 'Vec3d': 'NodeSocketVector',
                 'Vec4f': 'NodeSocketColor'}
LINK_SOCKETS = {'material': 'NodeSocketShader', 'volume': 'NodeSocketShader', 'map': 'NodeSocketColor',
                'normal': 'NodeSocketVector', 'displacement': 'NodeSocketVector'}
OTHER_SOCKETS = {'Bool': 'NodeSocketBool', 'Int': 'NodeSocketInt', 'String': 'NodeSocketString'}
OUTPUTS = {'world': ('NodeSocketShader', "Environment"), 'material': ('NodeSocketShader', "Material"),
           'volume': ('NodeSocketShader', "Volume"),
           'map': ('NodeSocketColor', "Color"), 'normal': ('NodeSocketVector', "Normal"),
           'displacement': ('NodeSocketVector', "Displacement")}
# Switch / bundle data types of the inner tree's sockets (menus go through a Menu Switch that outputs the item index).
DATA_TYPES = {'NodeSocketFloat': 'FLOAT', 'NodeSocketInt': 'INT', 'NodeSocketBool': 'BOOLEAN', 'NodeSocketColor': 'RGBA',
              'NodeSocketVector': 'VECTOR', 'NodeSocketString': 'STRING', 'NodeSocketShader': 'SHADER',
              'NodeSocketMenu': 'INT'}
# export.V types of MoonRay attributes and node outputs.
ATTR_TYPES = {'Float': 'float', 'Rgb': 'color3', 'Rgba': 'color4', 'Vec2f': 'vector2', 'Vec3f': 'vector3',
              'Vec3d': 'vector3', 'Vec4f': 'color4'}
OUTPUT_TYPES = {'material': 'shader', 'volume': 'volume', 'map': 'color3', 'normal': 'normal',
                'displacement': 'displacement', 'world': 'world'}
# Node header colours (the inner tree's colour tag) by category, like Blender's own nodes.
COLOR_TAGS = {'Input': 'INPUT', 'Texture': 'TEXTURE', 'Color': 'COLOR', 'Vector': 'VECTOR', 'Converter': 'CONVERTER',
              'Utilities': 'CONVERTER', 'Normal': 'VECTOR', 'Displacement': 'VECTOR'}


def _socket_type(a):
    if 'socket' in a:
        return LINK_SOCKETS[a['socket']]
    if 'enum' in a:
        return 'NodeSocketMenu'
    if a['type'] in catalogue.ARRAY_TYPES:
        return 'NodeSocketString'
    return VALUE_SOCKETS.get(a['type']) or OTHER_SOCKETS.get(a['type'])  # None: a type the add-on can't edit


def _assign(s, a, v):
    """Sets a socket's (or interface socket's) value; enums by MoonRay key, vectors padded or cut to the socket."""
    if 'enum' in a:
        v = dict(catalogue.enum_items(a))[v]
    elif hasattr(s.default_value, '__len__') and not isinstance(s.default_value, str):
        n = len(s.default_value)
        v = ([float(c) for c in v] + [1.0] * n)[:n]
    s.default_value = v


def _get(s, a, names=None):
    """A socket's value; enums as MoonRay keys (names: the tree's menu item name -> key, see _build_tree)."""
    v = s.default_value
    if 'enum' in a:
        return (names or dict((name, k) for k, name in catalogue.enum_items(a))).get(v, catalogue.default(a))
    return v if isinstance(v, (bool, int, float, str)) else list(v)


def _prop_value(a, v):
    """A non-numeric attribute value as JSON for hdMoonray (see valueFromJson in Material.cc), or None to leave the
    default."""
    t = a['type']
    if t == 'String':
        if not v:
            return None
        return {'asset': bpy.path.abspath(v)} if a.get('filename') else v
    if t in catalogue.ARRAY_TYPES:
        kind, n = catalogue.ARRAY_TYPES[t]
        parse = str if kind == 'string[]' else (int if kind == 'int[]' else float)
        try:
            items = [[parse(x) for x in g.split()] for g in v.split(';')] if n > 1 else [parse(x) for x in v.split()]
        except ValueError:
            print(f"MoonRay: can't read '{v}' as {t} for {a['name']}")
            return None
        return {'t': kind, 'v': items} if items else None
    return v  # bool, int, enum key (hdMoonray sets enums by name)


def _socket_value(a, socket):
    v = socket.default_value
    if a['type'] == 'Float':
        return float(v)
    return [float(c) for c in v][:catalogue.SIZES[a['type']]]


# --- Inner trees ------------------------------------------------------------------------------------------------
def _build_tree(cls):
    shader = catalogue.SHADERS[cls.CLASS]
    t = bpy.data.node_groups.new(cls.TREE, 'ShaderNodeTree')
    t.color_tag = cls.COLOR_TAG
    t.description = f"Generated by the MoonRay add-on for {cls.CLASS} nodes; edits are lost"
    it = t.interface
    out_type, out_name = OUTPUTS[cls.KIND]
    it.new_socket(out_name, in_out='OUTPUT', socket_type=out_type)
    it.new_socket("Usage", in_out='OUTPUT', socket_type='NodeSocketBundle')  # hidden on nodes, see init()
    panels, created = {}, []
    for a in shader.ordered():
        if not _socket_type(a):
            continue
        name, i = a['name'], cls.SECTION_OF[a['name']]
        if i >= 0 and i not in panels:
            panels[i] = it.new_panel(catalogue.nice(cls.SECTIONS[i]), default_closed=True)
        s = it.new_socket(shader.input_label(name), description=a['comment'], in_out='INPUT',
                          socket_type=_socket_type(a), parent=panels.get(i))
        if cls.TOGGLES.get(i) == name:
            s.is_panel_toggle = True
        if 'socket' in a:
            s.hide_value = True
        else:
            if a['type'] == 'Vec2f':
                s.dimensions = 2
            if a.get('filename'):
                s.subtype = 'FILE_PATH'
            if a['type'] == 'Float' and (a.get('min'), a.get('max')) == (0, 1):
                s.subtype = 'FACTOR'
            if 'min' in a:
                s.min_value = a['min']
            if 'max' in a:
                s.max_value = a['max']
            if 'enum' not in a:  # menu items are known once a node uses the tree, see _menu_defaults()
                _assign(s, a, catalogue.default(a))
            if name == 'input_texture_coordinates':
                s.hide_value = True  # only of use with a link
        created.append((a, s))

    gi, go, bundle = t.nodes.new('NodeGroupInput'), t.nodes.new('NodeGroupOutput'), t.nodes.new('NodeCombineBundle')
    gi.location, bundle.location, go.location = (-900, 0), (600, 0), (800, 0)
    group_in = {s.identifier: s for s in gi.outputs}
    src, menus, y = {}, {}, 0

    def add(idname, x):
        nonlocal y
        n = t.nodes.new(idname)
        n.location, y = (x, y), y - 40
        n.hide = True
        return n

    for a, s in created:
        out = group_in[s.identifier]
        if 'enum' in a:  # the menu's items; outputs the chosen item's index for conditions on it
            ms = add('GeometryNodeMenuSwitch', -600)
            ms.data_type = 'INT'
            ms.enum_items.clear()
            for _, name in catalogue.enum_items(a):
                ms.enum_items.new(name)
            for j in range(len(a['enum'])):
                ms.inputs[1 + j].default_value = j
            t.links.new(out, ms.inputs[0])
            out = menus[a['name']] = ms.outputs[0]
        src[a['name']] = out

    def term(dt, k, op, value):
        """A switch on one term: (node, inputs taken when the term holds, inputs taken when it doesn't)."""
        c = shader.attrs[k]
        if 'enum' in c:
            sw = add('GeometryNodeIndexSwitch', 0)
            sw.data_type = dt
            while len(sw.index_switch_items) < len(c['enum']):
                sw.index_switch_items.new()
            t.links.new(menus[k], sw.inputs[0])
            holds = [catalogue.holds(c, op, value, key) for key, _ in c['enum']]
        else:
            sw = add('GeometryNodeSwitch', 0)
            sw.input_type = dt
            if c['type'] == 'Bool':
                t.links.new(src[k], sw.inputs[0])
                holds = [catalogue.holds(c, op, value, False), catalogue.holds(c, op, value, True)]
            else:  # a number: compare first; socket usage inference evaluates Math nodes on known values
                m = add('ShaderNodeMath', -300)
                m.operation = 'LESS_THAN' if op == '<' else 'COMPARE'
                t.links.new(src[k], m.inputs[0])
                m.inputs[1].default_value, m.inputs[2].default_value = float(value), 0.0
                t.links.new(m.outputs[0], sw.inputs[0])
                holds = [op == '!=', op != '!=']
        return sw, [1 + j for j, h in enumerate(holds) if h], [1 + j for j, h in enumerate(holds) if not h]

    sinks = []
    for a, s in created:
        out, dt = src[a['name']], DATA_TYPES[s.socket_type]
        for clause in shader.conditions(a['name']):
            # The value goes on where a term doesn't hold; where it holds, to the next term's switch (the last has none).
            levels = [term(dt, *x) for x in clause]
            for k, (sw, true_in, false_in) in enumerate(levels):
                for j in false_in:
                    t.links.new(out, sw.inputs[j])
                for j in true_in if k + 1 < len(levels) else ():
                    t.links.new(levels[k + 1][0].outputs[0], sw.inputs[j])
            out = levels[0][0].outputs[0]
        sinks.append(out)
        bundle.bundle_items.new(dt, a['name'])
    for j, out in enumerate(sinks):
        t.links.new(out, bundle.inputs[j])
    t.links.new(bundle.outputs[0], go.inputs[1])
    t['moonray_ids'] = {s.identifier: a['name'] for a, s in created}
    t['moonray_menus'] = {a['name']: {name: k for k, name in catalogue.enum_items(a)}
                          for a, _ in created if 'enum' in a}
    t['moonray_version'] = cls.VERSION
    return t


def _tree(cls):
    t = bpy.data.node_groups.get(cls.TREE)
    if t is not None and t.get('moonray_version') == cls.VERSION and not t.library:
        return t
    if t is not None and not t.library:
        t.name = cls.TREE + " (old)"  # migrate() rebuilds the nodes still using it
    return _build_tree(cls)


def _menu_defaults(node):
    """Menu sockets start empty: their items only exist once a node uses the tree."""
    ids, sockets = node.node_tree['moonray_ids'], node.sockets()
    for item in node.node_tree.interface.items_tree:
        a = item.item_type == 'SOCKET' and node.ATTRS_BY_NAME.get(ids.get(item.identifier, ''))
        if a and 'enum' in a:
            for target in (item, sockets[a['name']]):
                if not target.default_value:
                    _assign(target, a, catalogue.default(a))


class MoonRayNode:
    """Mixed into the generated node classes. CLASS is the MoonRay class, ATTRS its shader_nodes.json attributes,
    SECTIONS its collapsible sections (MoonRay's attribute groups, panels of the inner tree), SECTION_OF attribute
    name -> section index (-1: not in a section), TOGGLES section index -> the show_* attribute in that section's
    header, TREE the inner tree's name."""
    bl_width_default = 240

    @classmethod
    def poll(cls, ntree):
        return ntree.bl_idname == 'ShaderNodeTree'

    def init(self, context):
        self.node_tree = _tree(type(self))
        self.outputs[1].hide = True  # the usage bundle: only there for Blender's socket usage inference
        _menu_defaults(self)

    def menu_names(self, a):
        """The menu item name -> MoonRay key of an enum attribute, as this node's tree has them."""
        return self.node_tree.get('moonray_menus', {}).get(a['name']) if self.node_tree else None

    def draw_label(self):
        return self.bl_label  # not the inner tree's name

    def sockets(self):
        """Input sockets by MoonRay attribute name."""
        ids = self.node_tree.get('moonray_ids', {}) if self.node_tree else {}
        return {ids[s.identifier]: s for s in self.inputs if s.identifier in ids}

    def export(self, b, output):
        """Adds this node to the export.Builder b; returns its output as an export.V."""
        params, sockets = {}, self.sockets()
        for a in self.ATTRS:
            name, s = a['name'], sockets.get(a['name'])
            if s is None:
                continue
            if 'socket' in a:
                params[name] = b.link(b.source(s), a['socket'])
                continue
            v = b.source(s) if a['type'] in VALUE_SOCKETS else None
            if v is not None and (v.const is not None or a.get('bindable')):
                params[name] = b.cast(v, ATTR_TYPES[a['type']])
                continue
            if s.is_linked:
                b.warn(f"{self.CLASS}.{name} can't take a texture; using its value")
            if a['type'] in VALUE_SOCKETS:
                params[name] = _socket_value(a, s)
            else:
                v = _prop_value(a, _get(s, a, self.menu_names(a)))
                if v is not None:
                    params[name] = v
        for name in ('primitive_attribute_name', 'varname'):
            b.read(params.get(name), 'color', 'vec3', 'vec2', 'float')
        return b.node(self.CLASS, OUTPUT_TYPES[self.KIND], params)


def _node_class(shader):
    return type('MOONRAY_NODE_' + shader.name, (MoonRayNode, bpy.types.ShaderNodeCustomGroup), {
        'bl_idname': 'MoonRay_' + shader.name, 'bl_label': shader.label,
        'CLASS': shader.name, 'KIND': shader.kind, 'ATTRS': list(shader.attrs.values()), 'ATTRS_BY_NAME': shader.attrs,
        'SECTIONS': shader.sections, 'SECTION_OF': shader.section_of, 'TOGGLES': shader.toggles,
        'TREE': '.MoonRay ' + shader.name, 'VERSION': f'{TREE_VERSION}:{shader.checksum}',
        'COLOR_TAG': COLOR_TAGS.get(shader.category, 'SHADER')})


NODE_CLASSES = [_node_class(s) for s in catalogue.SHADERS.values()]


# --- Nodes saved before nodes became groups ---------------------------------------------------------------------
class MoonRayLegacyNode:
    """A node saved by older versions of the add-on (bl_idname MoonRay<class>, a plain Python node with values in
    mr_* properties and sockets named by attribute): kept loadable so migrate() can replace it. NEW is its new class."""

    @classmethod
    def poll(cls, ntree):
        return ntree.bl_idname == 'ShaderNodeTree'

    def draw_buttons(self, context, layout):
        layout.operator('moonray.update_nodes')


LEGACY_CLASSES = [type('MOONRAY_LEGACY_' + c.CLASS, (MoonRayLegacyNode, bpy.types.Node), {
    'bl_idname': 'MoonRay' + c.CLASS, 'bl_label': c.bl_label + " (old)", 'NEW': c}) for c in NODE_CLASSES]


def _outdated(n):
    return isinstance(n, MoonRayLegacyNode) or (isinstance(n, MoonRayNode) and (
        n.node_tree is None or n.node_tree.get('moonray_version') != n.VERSION))


def _old_state(n):
    """Attribute -> value (enums as keys) of an outdated node."""
    if isinstance(n, MoonRayNode):
        return {k: _get(s, n.ATTRS_BY_NAME[k], n.menu_names(n.ATTRS_BY_NAME[k]))
                for k, s in n.sockets().items() if hasattr(s, 'default_value') and k in n.ATTRS_BY_NAME}
    raw = n.bl_system_properties_get() or {}
    values = {s.identifier: _get(s, {}) for s in n.inputs if hasattr(s, 'default_value')}
    for a in n.NEW.ATTRS:
        v = raw.get('mr_' + a['name'])
        if v is None:  # never set: the default it had then, MoonRay's
            if 'moonray_default' in a and a['name'] not in values:
                values[a['name']] = catalogue.default({**a, 'default': a['moonray_default']})
            continue
        if 'enum' in a:  # stored as the item's index
            v = a['enum'][v][0] if isinstance(v, int) and 0 <= v < len(a['enum']) else None
        elif hasattr(v, 'to_list'):
            v = v.to_list()
        elif a['type'] == 'Bool':
            v = bool(v)
        if v is not None:
            values[a['name']] = v
    return values


def _attr_of(n, socket):
    if isinstance(n, MoonRayNode):
        return n.node_tree.get('moonray_ids', {}).get(socket.identifier) if n.node_tree else None
    return socket.identifier


def _replace(tree, old):
    """Replaces outdated MoonRay nodes with new ones, keeping values, links and placement."""
    new = {}
    for o in old:
        cls = o.NEW if isinstance(o, MoonRayLegacyNode) else type(o)
        values = _old_state(o)
        n = tree.nodes.new(cls.bl_idname)
        for p in ('parent', 'location', 'width', 'label', 'hide', 'mute', 'use_custom_color', 'color', 'select'):
            setattr(n, p, getattr(o, p))
        sockets = n.sockets()
        for k, v in values.items():
            a = cls.ATTRS_BY_NAME.get(k)
            if a and k in sockets and hasattr(sockets[k], 'default_value'):
                try:
                    _assign(sockets[k], a, v)
                except (TypeError, ValueError, KeyError) as e:
                    print(f"MoonRay: can't keep {cls.CLASS}.{k} = {v!r} ({e})")
        new[o.name] = n

    def remap(node, socket, output):
        n = new.get(node.name)
        if n is None:
            return socket
        if output:
            return n.outputs[0] if socket.identifier == node.outputs[0].identifier else None
        return n.sockets().get(_attr_of(node, socket))

    links = [(remap(l.from_node, l.from_socket, True), remap(l.to_node, l.to_socket, False), l.is_muted)
             for l in tree.links if l.from_node.name in new or l.to_node.name in new]
    for o in old:
        name = o.name
        tree.nodes.remove(o)
        new[name].name = name
    for f, t, muted in links:
        if f is not None and t is not None:
            tree.links.new(f, t).is_muted = muted


def _node_trees():
    for coll in (bpy.data.materials, bpy.data.worlds, bpy.data.lights):
        for idb in coll:
            if idb.node_tree is not None and idb.library is None:
                yield idb.node_tree
    for t in bpy.data.node_groups:
        if t.bl_idname == 'ShaderNodeTree' and t.library is None and 'moonray_version' not in t:
            yield t


def migrate():
    """Replaces old and outdated MoonRay nodes in every local node tree; removes unused inner trees. Returns how many
    nodes it replaced."""
    count = 0
    for tree in list(_node_trees()):
        old = [n for n in tree.nodes if _outdated(n)]
        if old:
            _replace(tree, old)
            count += len(old)
    for t in list(bpy.data.node_groups):
        if 'moonray_version' in t and t.users == 0 and t.library is None:
            bpy.data.node_groups.remove(t)
    if count:
        print(f"MoonRay: updated {count} MoonRay nodes")
    return count


class MOONRAY_OT_update_nodes(bpy.types.Operator):
    """Replace MoonRay nodes saved by an older version of the add-on (appended or linked in) with current ones"""
    bl_idname = 'moonray.update_nodes'
    bl_label = "Update MoonRay Nodes"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        self.report({'INFO'}, f"Updated {migrate()} nodes")
        return {'FINISHED'}


@persistent
def _load_post(*_):
    migrate()


# --- Add menu ---------------------------------------------------------------------------------------------------
MENU_GROUPS = {'material': 0, 'map': 1}  # separators between materials, maps, the rest and Legacy
# Not in the menu: they project from a camera object, which shader nodes can't reference yet. Old files still load them.
UNLISTED = {'ProjectCameraMap', 'ProjectCameraMap_v2', 'ProjectCameraNormalMap'}
MENU_ITEMS = {}  # menu title -> node classes: the class's category, or Legacy
for _c, _s in zip(NODE_CLASSES, catalogue.SHADERS.values()):
    if _s.name not in UNLISTED:
        MENU_ITEMS.setdefault("Legacy" if _s.legacy else _s.category, []).append(_c)


def _menu_class(title, group):
    def draw(self, context):
        for c in sorted(MENU_ITEMS[title], key=lambda c: c.bl_label):
            op = self.layout.operator('node.add_node', text=c.bl_label)
            op.type, op.use_transform = c.bl_idname, True
    return type(f"NODE_MT_moonray_{title.lower()}", (bpy.types.Menu,),
                {'bl_label': title, 'draw': draw, 'GROUP': group})


MENU_CLASSES = [_menu_class(t, MENU_GROUPS.get(k, 2)) for t, k, _ in catalogue.CATEGORIES if t in MENU_ITEMS]
if "Legacy" in MENU_ITEMS:
    MENU_CLASSES.append(_menu_class("Legacy", 3))


class NODE_MT_moonray(bpy.types.Menu):
    bl_label = "MoonRay"

    def draw(self, context):
        for prev, m in zip([None] + MENU_CLASSES, MENU_CLASSES):
            if prev and prev.GROUP != m.GROUP:
                self.layout.separator()
            self.layout.menu(m.__name__)


def _draw_add_menu(self, context):
    if context.engine == 'HYDRA_MOONRAY':
        self.layout.separator()
        self.layout.menu('NODE_MT_moonray')


classes = (*NODE_CLASSES, *LEGACY_CLASSES, MOONRAY_OT_update_nodes, *MENU_CLASSES, NODE_MT_moonray)


def _migrate_open_file():
    migrate()  # a file already open when the add-on is enabled


def register():
    for c in classes:
        bpy.utils.register_class(c)
    bpy.types.NODE_MT_shader_node_add_all.append(_draw_add_menu)
    bpy.app.handlers.load_post.append(_load_post)
    bpy.app.timers.register(_migrate_open_file, first_interval=0.0)


def unregister():
    if bpy.app.timers.is_registered(_migrate_open_file):
        bpy.app.timers.unregister(_migrate_open_file)
    bpy.app.handlers.load_post.remove(_load_post)
    bpy.types.NODE_MT_shader_node_add_all.remove(_draw_add_menu)
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
