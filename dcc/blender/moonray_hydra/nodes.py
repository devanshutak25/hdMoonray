# MoonRay's own shaders as Blender shader nodes. Node classes are generated from shader_nodes.json
# (scripts/gen_blender_settings.py); export.py turns node trees that use them into hdMoonray networks.
import json
import re
from pathlib import Path

import bpy
from bpy.props import (BoolProperty, BoolVectorProperty, EnumProperty, FloatProperty, FloatVectorProperty, IntProperty,
                       StringProperty)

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
# MoonRay array attributes, edited as text: numbers separated by spaces, tuples by ';'.
ARRAY_TYPES = {'FloatVector': ('float[]', 1), 'IntVector': ('int[]', 1), 'StringVector': ('string[]', 1),
               'Vec2fVector': ('vec2[]', 2), 'Vec3fVector': ('vec3[]', 3), 'RgbVector': ('vec3[]', 3)}
SIZES = {'Rgb': 3, 'Rgba': 4, 'Vec2f': 2, 'Vec3f': 3, 'Vec4f': 4}
# export.V types of MoonRay attributes and node outputs.
ATTR_TYPES = {'Float': 'float', 'Rgb': 'color3', 'Rgba': 'color4', 'Vec2f': 'vector2', 'Vec3f': 'vector3',
              'Vec4f': 'color4'}
OUTPUT_TYPES = {'material': 'shader', 'volume': 'volume', 'map': 'color3', 'normal': 'normal',
                'displacement': 'displacement', 'world': 'world'}


def _label(a, section=''):
    """MoonRay's label, title-cased, without its section's name in front ("Clearcoat Roughness" -> "Roughness")."""
    label = a['label'].replace('_', ' ').title()
    if section and label.lower().startswith(section.lower() + ' '):
        label = label[len(section) + 1:]
        label = label[:1].upper() + label[1:]
    return label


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
    """Mixed into the generated node classes. CLASS is the MoonRay class, ATTRS its shader_nodes.json attributes,
    SECTIONS its collapsible sections (MoonRay's attribute groups), SECTION_OF attribute name -> section index (-1: not
    in a section, always shown) and TOGGLES section index -> the show_* attribute drawn in that section's header.
    moonray_open holds which sections are open."""
    bl_width_default = 200

    @classmethod
    def poll(cls, ntree):
        return ntree.bl_idname == 'ShaderNodeTree'

    def init(self, context):
        for a in self.ATTRS:
            if not _is_socket(a):
                continue
            # Full labels: Blender lists the sockets of all open sections together, so "Roughness" would repeat.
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

    def update(self):
        self.refresh()  # links changed: linked sockets stay visible, even in closed sections

    def _open(self, a):
        i = self.SECTION_OF[a['name']]
        return i < 0 or self.moonray_open[i]

    def _enabled(self, a):
        for attr, want in a.get('enable_if', {}).items():
            prop = 'mr_' + attr
            if not hasattr(self, prop):
                continue  # condition on a bound input: can't tell, keep it visible
            v = getattr(self, prop)
            if isinstance(v, bool):
                have = {'true' if v else 'false'}
            else:  # MoonRay names enum values by key or by number ("normal_AA_strategy": "1")
                have = {str(v)} | {str(n) for k, n in ATTRS_BY_CLASS[self.CLASS][attr].get('enum', ()) if k == v}
            if want not in have:
                return False
        return True

    def refresh(self):
        # Show the inputs of open sections that MoonRay uses with the current toggles ("enable if" metadata).
        sockets = self.sockets()
        for a in self.ATTRS:
            s = sockets.get(a['name'])
            if s is not None:
                want = s.is_linked or (self._open(a) and self._enabled(a))
                if s.enabled != want:  # each change tags the tree, which calls update() again
                    s.enabled = want

    def sockets(self):
        # By identifier (the MoonRay attribute name); inputs[...] looks sockets up by their label.
        return {s.identifier: s for s in self.inputs}

    def _draw_props(self, layout, section, sidebar):
        title = self.SECTIONS[section] if section >= 0 else ''
        for a in self.ATTRS:
            if (self.SECTION_OF[a['name']] != section or _is_socket(a) or not self._enabled(a)
                    or self.TOGGLES.get(section) == a['name']):
                continue
            if a['type'] in ARRAY_TYPES and not sidebar:
                continue  # long text fields: sidebar only
            layout.prop(self, 'mr_' + a['name'], text=_label(a, title))

    def _draw(self, layout, sidebar):
        self._draw_props(layout.column(), -1, sidebar)
        for i, title in enumerate(self.SECTIONS):
            box = layout.box() if sidebar else layout.column()
            row = box.row(align=True)
            is_open = self.moonray_open[i]
            header = row.row()
            header.alignment = 'LEFT'
            header.prop(self, 'moonray_open', index=i, text=title, emboss=False,
                        icon='DISCLOSURE_TRI_DOWN' if is_open else 'DISCLOSURE_TRI_RIGHT')
            if i in self.TOGGLES:
                toggle = row.row()
                toggle.alignment = 'RIGHT'
                toggle.prop(self, 'mr_' + self.TOGGLES[i], text="")
            if is_open:
                self._draw_props(box.column(), i, sidebar)

    def draw_buttons(self, context, layout):
        self._draw(layout, sidebar=False)

    def draw_buttons_ext(self, context, layout):
        self._draw(layout, sidebar=True)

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


def _sections(shader):
    """(titles, attribute -> section index or -1, section index -> header toggle, open by default) for a shader.
    Sections are MoonRay's attribute groups. An ungrouped attribute named after a group joins it
    (iridescence_colors -> Iridescence); other ungrouped ones stay outside, always shown. A shader with a single
    group and nothing else gets no sections."""
    attrs = shader['attrs']
    titles = list(dict.fromkeys(a['group'] for a in attrs if a['group']))
    prefixes = [(t.lower().replace(' ', '_') + '_', i) for i, t in enumerate(titles)]
    section_of = {a['name']: titles.index(a['group']) if a['group'] else
                  next((i for p, i in prefixes if a['name'].startswith(p)), -1) for a in attrs}
    if len(titles) == 1 and -1 not in section_of.values():
        return [], {n: -1 for n in section_of}, {}, []
    assert len(titles) <= 32, shader['class']  # BoolVectorProperty size limit
    # A show_* switch that other attributes of its section depend on goes in the section header.
    toggles = {}
    for a in attrs:
        n, i = a['name'], section_of[a['name']]
        if (i >= 0 and n.startswith('show_') and a['type'] == 'Bool' and not _is_socket(a)
                and any(n in b.get('enable_if', {}) for b in attrs if section_of[b['name']] == i)):
            toggles.setdefault(i, n)
    by_name = {a['name']: a for a in attrs}
    default = [i in toggles and bool(by_name[toggles[i]]['default']) for i in range(len(titles))]
    if titles and -1 not in section_of.values() and not any(default):
        default[0] = True  # nothing outside sections: start with the first one open
    return titles, section_of, toggles, default


def _node_class(shader):
    titles, section_of, toggles, default = _sections(shader)
    ann = {}
    for a in shader['attrs']:
        if not _is_socket(a):
            p = _prop(a)
            if p is not None:
                ann['mr_' + a['name']] = p
    ann['moonray_open'] = BoolVectorProperty(size=max(len(titles), 1), default=default or [False],
                                             update=lambda self, ctx: self.refresh())
    label = re.sub(r'(?<=[a-z0-9])(?=[A-Z])', ' ', shader['class']).replace('_', ' ')
    return type('MOONRAY_NODE_' + shader['class'], (MoonRayNode, bpy.types.Node), {
        'bl_idname': 'MoonRay' + shader['class'], 'bl_label': label,
        'bl_width_default': 240 if shader['kind'] == 'material' else 200,
        'CLASS': shader['class'], 'KIND': shader['kind'], 'ATTRS': shader['attrs'],
        'SECTIONS': titles, 'SECTION_OF': section_of, 'TOGGLES': toggles, '__annotations__': ann})


NODE_CLASSES = [_node_class(s) for s in SHADERS]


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


LEGACY = _legacy([c.CLASS for c in NODE_CLASSES])
MENU_ITEMS = {}  # category title -> node classes
for _c in NODE_CLASSES:
    MENU_ITEMS.setdefault(_category(_c, LEGACY), []).append(_c)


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


classes = (*NODE_CLASSES, *MENU_CLASSES, NODE_MT_moonray)


def register():
    for c in classes:
        bpy.utils.register_class(c)
    bpy.types.NODE_MT_shader_node_add_all.append(_draw_add_menu)


def unregister():
    bpy.types.NODE_MT_shader_node_add_all.remove(_draw_add_menu)
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
