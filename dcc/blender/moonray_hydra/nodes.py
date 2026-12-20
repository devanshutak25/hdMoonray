# MoonRay's own shaders as Blender shader nodes. Node classes are generated from shader_nodes.json
# (scripts/gen_blender_settings.py); export.py turns node trees that use them into hdMoonray networks.
#
# Each node is a ShaderNodeCustomGroup over a generated inner tree ('.MoonRay <class>', one per class), so its inputs sit
# in Blender's socket panels like Principled BSDF's: the tree's interface has MoonRay's attribute groups as panels, show_*
# switches as panel toggles and enums as menu sockets. Every attribute is an input socket; socket identifiers are the
# tree's own (Socket_N), tree['moonray_ids'] maps them to MoonRay attribute names. The inner tree computes nothing for
# Cycles or EEVEE: it routes every input through Switch / Index Switch nodes into a bundle on a hidden output, so
# Blender's socket usage inference greys out the inputs MoonRay ignores ("enable if" and "disable when" metadata).
import json
import re
import zlib
from pathlib import Path

import bpy
from bpy.app.handlers import persistent

from .node_layout import LAYOUT


def _apply_layout(shader):
    """Merges a class's node_layout.py entry into its metadata. 'moonray_default' keeps a replaced default."""
    layout = LAYOUT.get(shader['class'], {})
    by_name = {a['name']: a for a in shader['attrs']}
    for n, v in layout.get('defaults', {}).items():
        a = by_name[n]
        a['moonray_default'] = a['default']
        a['default'] = dict(a['enum'])[v] if 'enum' in a else v
    for key, field in (('labels', 'label'), ('help', 'comment')):
        for n, v in layout.get(key, {}).items():
            by_name[n][field] = v
    for n, conditions in layout.get('enable_if', {}).items():
        by_name[n]['enable_if'] = conditions
    for n, (low, high) in layout.get('ranges', {}).items():
        by_name[n].update(min=low, max=high)
    shader['main'] = list(layout.get('main', ()))
    shader['panels'] = [[title, list(names)] for title, names in layout.get('panels', ())]
    first = shader['main'] + [n for _, names in shader['panels'] for n in names]
    assert len(set(first)) == len(first) and by_name.keys() >= set(first), f"node_layout.py: {shader['class']}"
    rank = {n: i for i, n in enumerate(first)}
    shader['attrs'].sort(key=lambda a: rank.get(a['name'], len(rank)))
    return shader


SHADERS = [_apply_layout(s) for s in json.loads((Path(__file__).parent / 'shader_nodes.json').read_text())]
ATTRS_BY_CLASS = {s['class']: {a['name']: a for a in s['attrs']} for s in SHADERS}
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
# MoonRay array attributes, edited as text: numbers separated by spaces, tuples by ';'.
ARRAY_TYPES = {'FloatVector': ('float[]', 1), 'IntVector': ('int[]', 1), 'StringVector': ('string[]', 1),
               'Vec2fVector': ('vec2[]', 2), 'Vec3fVector': ('vec3[]', 3), 'RgbVector': ('vec3[]', 3)}
SIZES = {'Rgb': 3, 'Rgba': 4, 'Vec2f': 2, 'Vec3f': 3, 'Vec3d': 3, 'Vec4f': 4}
# export.V types of MoonRay attributes and node outputs.
ATTR_TYPES = {'Float': 'float', 'Rgb': 'color3', 'Rgba': 'color4', 'Vec2f': 'vector2', 'Vec3f': 'vector3',
              'Vec3d': 'vector3', 'Vec4f': 'color4'}
OUTPUT_TYPES = {'material': 'shader', 'volume': 'volume', 'map': 'color3', 'normal': 'normal',
                'displacement': 'displacement', 'world': 'world'}


# Lower-case words shown as acronyms (nice()).
ACRONYMS = {'aov': 'AOV', 'aovs': 'AOVs', 'sss': 'SSS', 'bssrdf': 'BSSRDF', 'ggx': 'GGX', 'uv': 'UV', 'uvs': 'UVs',
            'uvw': 'UVW', 'rgb': 'RGB', 'rgba': 'RGBA', 'hsv': 'HSV', 'ior': 'IOR', 'id': 'ID', 'udim': 'UDIM',
            'lod': 'LOD', 'tmi': 'TMI', 'lpe': 'LPE', 'vdb': 'VDB', 'srgb': 'sRGB', 'aa': 'AA', 'ao': 'AO',
            'hdr': 'HDR', 'trs': 'TRS', 'xyz': 'XYZ', 'hsl': 'HSL', 'lab': 'Lab', 'usd': 'USD', 'st': 'ST',
            'mip': 'MIP', 'ndc': 'NDC', 'nps': 'NPS', '2d': '2D', '3d': '3D', 'cie': 'CIE', 'ocio': 'OCIO',
            'acescg': 'ACEScg'}


def nice(text):
    """Display text for MoonRay names and labels: underscores to spaces, lower-first camelCase split (averageColor ->
    Average Color), words the author capitalised inside kept (GGX, sRGB), known acronyms, other words capitalised."""
    words = []
    for w in text.replace('_', ' ').split():
        words += re.sub(r'(?<=[a-z])(?=[A-Z][a-z])', ' ', w).split() if w[:1].islower() else [w]
    out = []
    for w in words:
        parts = re.split(r'([-/])', w)
        for k, part in enumerate(parts):
            low = part.lower()
            if part in '-/' or any(c.isupper() for c in part[1:]) or (len(part) == 1 and part.isupper()):
                continue
            parts[k] = ACRONYMS.get(low) or part[:1].upper() + part[1:]
        out.append(''.join(parts))
    return ' '.join(out)


def _label(a, section=''):
    """MoonRay's label for display, numbered like its attribute ("material5" -> "Material 5"), without its section's
    name in front ("Clearcoat Roughness" -> "Roughness")."""
    label = nice(a['label'])
    number = re.search(r'\d+$', a['name'])
    if number and not label[-1:].isdigit():
        label += ' ' + number[0]
    if section and label.lower().startswith(section.lower() + ' '):
        label = label[len(section) + 1:]
        label = label[:1].upper() + label[1:]
    return label


def _is_socket(a):
    """Whether MoonRay can bind the attribute (a map or a MoonRay object). Every attribute has a socket; links into
    the others only pass constants."""
    return 'socket' in a or (a.get('bindable') and a['type'] in VALUE_SOCKETS)


def _socket_type(a):
    if 'socket' in a:
        return LINK_SOCKETS[a['socket']]
    if 'enum' in a:
        return 'NodeSocketMenu'
    if a['type'] in ARRAY_TYPES:
        return 'NodeSocketString'
    return VALUE_SOCKETS.get(a['type']) or OTHER_SOCKETS.get(a['type'])  # None: a type the add-on can't edit


def _items(a):
    """An enum attribute's (MoonRay key, menu item name) pairs."""
    return [(k, nice(k)) for k, _ in a['enum']]


def _enum_default(a):
    return next((k for k, v in a['enum'] if v == a.get('default')), a['enum'][0][0])


def _array_text(a):
    _, n = ARRAY_TYPES[a['type']]
    if n == 1:
        return ' '.join(str(v) for v in a['default'])
    return '; '.join(' '.join(str(c) for c in v) for v in a['default'])


def _default(a):
    """An attribute's default as a socket value (enums by MoonRay key)."""
    t, d = a['type'], a.get('default')
    if 'enum' in a:
        return _enum_default(a)
    if t in ARRAY_TYPES:
        return _array_text(a)
    if t == 'String':
        return d or ""
    if t in SIZES:
        return [float(c) for c in d]
    return {'Bool': bool, 'Int': int, 'Float': float}[t](d)


def _assign(s, a, v):
    """Sets a socket's (or interface socket's) value; enums by MoonRay key, vectors padded or cut to the socket."""
    if 'enum' in a:
        v = dict(_items(a))[v]
    elif hasattr(s.default_value, '__len__') and not isinstance(s.default_value, str):
        n = len(s.default_value)
        v = ([float(c) for c in v] + [1.0] * n)[:n]
    s.default_value = v


def _get(s, a, names=None):
    """A socket's value; enums as MoonRay keys (names: the tree's menu item name -> key, see _build_tree)."""
    v = s.default_value
    if 'enum' in a:
        return (names or dict((name, k) for k, name in _items(a))).get(v, _enum_default(a))
    return v if isinstance(v, (bool, int, float, str)) else list(v)


def _prop_value(a, v):
    """A non-numeric attribute value as JSON for hdMoonray (see valueFromJson in Material.cc), or None to leave the
    default."""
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
    return v  # bool, int, enum key (hdMoonray sets enums by name)


def _socket_value(a, socket):
    v = socket.default_value
    if a['type'] == 'Float':
        return float(v)
    return [float(c) for c in v][:SIZES[a['type']]]


# --- Inner trees ------------------------------------------------------------------------------------------------
def _holds(c, op, value, v):
    """Whether the "disable when" term (attribute c, op, value) holds when c is v (an enum key, bool or number).
    MoonRay names enum values by key or by number ("normal_AA_strategy": "1"), bools as 0/1/true/false."""
    if 'enum' in c:
        n = dict(c['enum'])[v]
        if op == '<':
            return n < float(value)
        same = value in (v, str(n))
    elif c['type'] == 'Bool':
        same = v == (value.lower() in ('1', 'true'))
    else:
        if op == '<':
            return v < float(value)
        same = v == float(value)
    return same if op == '==' else not same


def _readable(c, op, value):
    """Whether the inner tree can evaluate a term: on an enum, a bool or a number that isn't a link socket."""
    if c is None or 'socket' in c:
        return False
    try:
        if 'enum' in c:
            return op != '<' or float(value) is not None
        if c['type'] == 'Bool':
            return op != '<' and value.lower() in ('0', '1', 'true', 'false')
        return c['type'] in ('Float', 'Int') and float(value) is not None
    except ValueError:
        return False


def _clauses(a, by_name):
    """a's "enable if" and "disable when" metadata as disable clauses [[(attr, op, value), ...], ...]: a is ignored
    when every term of any clause holds. Clauses on attributes the class lacks (show_moisture) are left out."""
    clauses = [[(k, '!=', w)] for k, w in a.get('enable_if', {}).items()]
    clauses += [[tuple(t) for t in c] for c in a.get('disable_when', ())]
    clauses = [c for c in clauses if all(_readable(by_name.get(k), op, v) for k, op, v in c)]
    # Clauses on attributes that gate more inputs last: their switches wrap the others, so an off show_* switch also
    # greys the conditions inside it (specular_model and toon_specular_enable_* under show_specular).
    if id(by_name) not in _GATED:
        def gates(b, n):
            return n in b.get('enable_if', {}) or any(t[0] == n for c in b.get('disable_when', ()) for t in c)
        _GATED[id(by_name)] = by_name, {n: sum(gates(b, n) for b in by_name.values()) for n in by_name}
    gated = _GATED[id(by_name)][1]
    return sorted(clauses, key=lambda c: max(gated[k] for k, _, _ in c))


_GATED = {}  # id(attributes by name) -> (them, kept alive; attribute -> how many attributes have conditions on it)


def _version(shader):
    """Changes with TREE_VERSION and the class's metadata, so regenerating shader_nodes.json rebuilds its tree."""
    return f"{TREE_VERSION}:{zlib.crc32(json.dumps(shader, sort_keys=True).encode()):08x}"


def _order(cls):
    """Attributes in interface order: those outside sections, then each section's, its header toggle first."""
    out = [a for a in cls.ATTRS if cls.SECTION_OF[a['name']] < 0]
    for i in range(len(cls.SECTIONS)):
        attrs = [a for a in cls.ATTRS if cls.SECTION_OF[a['name']] == i]
        out += sorted(attrs, key=lambda a: a['name'] != cls.TOGGLES.get(i))
    return [a for a in out if _socket_type(a)]


def _build_tree(cls):
    t = bpy.data.node_groups.new(cls.TREE, 'ShaderNodeTree')
    t.color_tag = cls.COLOR_TAG
    t.description = f"Generated by the MoonRay add-on for {cls.CLASS} nodes; edits are lost"
    it = t.interface
    out_type, out_name = OUTPUTS[cls.KIND]
    it.new_socket(out_name, in_out='OUTPUT', socket_type=out_type)
    it.new_socket("Usage", in_out='OUTPUT', socket_type='NodeSocketBundle')  # hidden on nodes, see init()
    panels, created = {}, []
    for a in _order(cls):
        i = cls.SECTION_OF[a['name']]
        title = cls.SECTIONS[i] if i >= 0 else ''
        if i >= 0 and i not in panels:
            panels[i] = it.new_panel(nice(title), default_closed=True)
        s = it.new_socket(_label(a, title), description=a['comment'], in_out='INPUT', socket_type=_socket_type(a),
                          parent=panels.get(i))
        if cls.TOGGLES.get(i) == a['name']:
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
                _assign(s, a, _default(a))
            if a['name'] == 'input_texture_coordinates':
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
            for _, name in _items(a):
                ms.enum_items.new(name)
            for j in range(len(a['enum'])):
                ms.inputs[1 + j].default_value = j
            t.links.new(out, ms.inputs[0])
            out = menus[a['name']] = ms.outputs[0]
        src[a['name']] = out
    by_name = ATTRS_BY_CLASS[cls.CLASS]

    def term(dt, k, op, value):
        """A switch on one term: (node, inputs taken when the term holds, inputs taken when it doesn't)."""
        c = by_name[k]
        if 'enum' in c:
            sw = add('GeometryNodeIndexSwitch', 0)
            sw.data_type = dt
            while len(sw.index_switch_items) < len(c['enum']):
                sw.index_switch_items.new()
            t.links.new(menus[k], sw.inputs[0])
            holds = [_holds(c, op, value, key) for key, _ in c['enum']]
        else:
            sw = add('GeometryNodeSwitch', 0)
            sw.input_type = dt
            if c['type'] == 'Bool':
                t.links.new(src[k], sw.inputs[0])
                holds = [_holds(c, op, value, False), _holds(c, op, value, True)]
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
        for clause in _clauses(a, by_name):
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
    t['moonray_menus'] = {a['name']: {name: k for k, name in _items(a)} for a, _ in created if 'enum' in a}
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
        a = item.item_type == 'SOCKET' and ATTRS_BY_CLASS[node.CLASS].get(ids.get(item.identifier, ''))
        if a and 'enum' in a:
            for target in (item, sockets[a['name']]):
                if not target.default_value:
                    _assign(target, a, _enum_default(a))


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
        return b.node(self.CLASS, OUTPUT_TYPES[self.KIND], params)


# Ungrouped attributes of the Dwa materials, put in sections (a trailing "AOVs" one is made when needed).
EXTRA_SECTIONS = {'label': 'AOVs', 'extra_aovs': 'AOVs', 'record_reflected_cryptomatte': 'AOVs',
                  'record_refracted_cryptomatte': 'AOVs', 'priority': 'Common'}


def _gates(b, n):
    """Whether attribute b is ignored while the bool n is off."""
    return b.get('enable_if', {}).get(n) == 'true' or any(
        len(c) == 1 and c[0][0] == n and c[0][1] == '==' and c[0][2].lower() in ('0', 'false')
        for c in b.get('disable_when', ()))


def _sections(shader):
    """(titles, attribute -> section index or -1, section index -> header toggle) for a shader.
    Sections are MoonRay's attribute groups, titles as MoonRay names them (nice() for display). An ungrouped attribute
    named after a group joins it, the longest name winning (iridescence_colors -> Iridescence); EXTRA_SECTIONS go in
    theirs; other ungrouped ones stay outside, always shown. node_layout.py then moves attributes and orders the
    sections. A shader with a single group and nothing else gets no sections."""
    attrs = shader['attrs']
    titles = list(dict.fromkeys(a['group'] for a in attrs if a['group']))
    prefixes = [(t.lower().replace(' ', '_') + '_', i) for i, t in enumerate(titles)]
    section_of = {a['name']: titles.index(a['group']) if a['group'] else
                  max(((len(p), i) for p, i in prefixes if a['name'].startswith(p)), default=(0, -1))[1]
                  for a in attrs}
    if titles:
        for a in attrs:
            title = EXTRA_SECTIONS.get(a['name'])
            if title and section_of[a['name']] < 0 and (title == 'AOVs' or title in titles):
                if title not in titles:
                    titles.append(title)
                section_of[a['name']] = titles.index(title)
    wanted = [title for title, _ in shader['panels']]
    title_of = {n: titles[i] if i >= 0 else None for n, i in section_of.items()}
    title_of.update({n: None for n in shader['main']})
    title_of.update({n: title for title, names in shader['panels'] for n in names})
    titles = [t for t in wanted + [t for t in titles if t not in wanted] if t in title_of.values()]
    section_of = {n: titles.index(t) if t else -1 for n, t in title_of.items()}
    if len(titles) == 1 and -1 not in section_of.values():
        return [], {n: -1 for n in section_of}, {}
    # A bool in the section header: a show_* / *_show switch that other attributes of its section depend on, or one
    # that gates all of them (TMI_enabled, use_4D_noise). Not in Common or Advanced.
    toggles = {}
    for i, title in enumerate(titles):
        members = [a for a in attrs if section_of[a['name']] == i]
        for a in members if title not in ('Common', 'Advanced') else ():
            n = a['name']
            if a['type'] != 'Bool' or 'enum' in a or _is_socket(a):
                continue
            dependents = [b for b in members if b is not a and _gates(b, n)]
            if dependents and (n.startswith('show_') or n.endswith('_show') or len(dependents) == len(members) - 1):
                toggles[i] = n
                break
    return titles, section_of, toggles


def _node_class(shader):
    titles, section_of, toggles = _sections(shader)
    label = re.sub(r'(?<=[a-z0-9])(?=[A-Z])', ' ', shader['class']).replace('_', ' ')
    return type('MOONRAY_NODE_' + shader['class'], (MoonRayNode, bpy.types.ShaderNodeCustomGroup), {
        'bl_idname': 'MoonRay_' + shader['class'], 'bl_label': label,
        'CLASS': shader['class'], 'KIND': shader['kind'], 'ATTRS': shader['attrs'],
        'SECTIONS': titles, 'SECTION_OF': section_of, 'TOGGLES': toggles,
        'TREE': '.MoonRay ' + shader['class'], 'VERSION': _version(shader), 'COLOR_TAG': 'NONE'})


NODE_CLASSES = [_node_class(s) for s in SHADERS]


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
                values[a['name']] = _default({**a, 'default': a['moonray_default']})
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
            a = ATTRS_BY_CLASS[cls.CLASS].get(k)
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
# Categories in menu order, like Blender's own Add menu: (title, kind, class-name prefixes). A class goes in the first
# category of its kind whose prefixes match, else in the last category of its kind, so newly generated shaders still
# show up. Older versions of a class (LayerMap next to LayerMap_v2) go in Legacy.
CATEGORIES = [
    ("Surface", 'material', ('DwaBase', 'DwaMetal', 'DwaRefractive', 'DwaSolidDielectric', 'DwaSkin', 'DwaFabric',
                             'DwaVelvet', 'DwaToon', 'DwaEmissive', 'UsdPreviewSurface')),
    ("Hair", 'material', ('Hair',)),
    ("Layering", 'material', ()),
    ("Input", 'map', ('AttributeMap', 'UsdPrimvarReader', 'Constant', 'CurvatureMap', 'DeformationMap',
                      'DirectionalMap', 'LODMap', 'RandomMap', 'WireframeMap', 'Hair', 'OpenVdbMap')),
    ("Texture", 'map', ('ImageMap', 'UsdUVTexture', 'CheckerboardMap', 'GradientMap', 'Noise', 'ToonMap')),
    ("Color", 'map', ('ColorCorrect', 'BlendMap', 'LayerMap', 'HsvToRgb', 'RgbToHsv', 'RgbToLab')),
    ("Vector", 'map', ('Project', 'UVTransform', 'UsdTransform2d', 'TransformSpace', 'TransformNormal', 'AxisAngle')),
    ("Converter", 'map', ('OpMap', 'OpSqrt', 'ClampMap', 'RemapMap', 'RampMap', 'FloatToRgb', 'RgbToFloat',
                          'MultiChannelToFloat', 'NormalToRgb')),
    ("Utilities", 'map', ()),
    ("Normal", 'normal', ()),
    ("Displacement", 'displacement', ()),
    ("Volume", 'volume', ()),
    ("World", 'world', ()),
]
MENU_GROUPS = {'material': 0, 'map': 1}  # separators between materials, maps, the rest and Legacy
# Node header colours (the inner tree's colour tag) by category, like Blender's own nodes.
COLOR_TAGS = {'Input': 'INPUT', 'Texture': 'TEXTURE', 'Color': 'COLOR', 'Vector': 'VECTOR', 'Converter': 'CONVERTER',
              'Utilities': 'CONVERTER', 'Normal': 'VECTOR', 'Displacement': 'VECTOR'}


def _legacy(names):
    """The names that have a newer _vN version in names."""
    versions = {}
    for n in names:
        m = re.fullmatch(r'(.*?)(?:_v(\d+))?', n)
        versions.setdefault(m[1], []).append((int(m[2] or 1), n))
    return {n for vs in versions.values() for _, n in sorted(vs)[:-1]}


def _category(cls, legacy):
    if cls.CLASS in legacy:
        return "Legacy"
    of_kind = [c for c in CATEGORIES if c[1] == cls.KIND]
    return next((t for t, _, prefixes in of_kind if prefixes and cls.CLASS.startswith(prefixes)), of_kind[-1][0])


# Not in the menu: they project from a camera object, which shader nodes can't reference yet. Old files still load them.
UNLISTED = {'ProjectCameraMap', 'ProjectCameraMap_v2', 'ProjectCameraNormalMap'}
LEGACY = _legacy([c.CLASS for c in NODE_CLASSES])
MENU_ITEMS = {}  # category title -> node classes
for _c in NODE_CLASSES:
    if _c.CLASS not in UNLISTED:
        MENU_ITEMS.setdefault(_category(_c, LEGACY), []).append(_c)
    _c.COLOR_TAG = COLOR_TAGS.get(_category(_c, ()), 'SHADER')
    _c.ATTRS_BY_NAME = ATTRS_BY_CLASS[_c.CLASS]


def _menu_class(title, group):
    def draw(self, context):
        for c in sorted(MENU_ITEMS[title], key=lambda c: c.bl_label):
            op = self.layout.operator('node.add_node', text=c.bl_label)
            op.type, op.use_transform = c.bl_idname, True
    return type(f"NODE_MT_moonray_{title.lower()}", (bpy.types.Menu,),
                {'bl_label': title, 'draw': draw, 'GROUP': group})


MENU_CLASSES = [_menu_class(t, MENU_GROUPS.get(k, 2)) for t, k, _ in CATEGORIES if t in MENU_ITEMS]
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
