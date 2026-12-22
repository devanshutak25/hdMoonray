# MoonRay's shader classes as data: shader_nodes.json (scripts/gen_blender_settings.py) with node_layout.py applied, and
# what the add-on works out from them: sections, header toggles, conditions, categories. Imports no bpy.
#
#   SHADERS[class name]  a Shader: its attributes and everything that depends on the whole class
#   default, enum_items, holds   about one attribute, given its metadata (a value of Shader.attrs)
#   nice                 display text for MoonRay names
import json
import re
import zlib
from functools import cached_property
from pathlib import Path

from .node_layout import LAYOUT

# MoonRay array attributes, edited as text: numbers separated by spaces, tuples by ';'.
ARRAY_TYPES = {'FloatVector': ('float[]', 1), 'IntVector': ('int[]', 1), 'StringVector': ('string[]', 1),
               'Vec2fVector': ('vec2[]', 2), 'Vec3fVector': ('vec3[]', 3), 'RgbVector': ('vec3[]', 3)}
SIZES = {'Rgb': 3, 'Rgba': 4, 'Vec2f': 2, 'Vec3f': 3, 'Vec3d': 3, 'Vec4f': 4}

# Lower-case words shown as acronyms (nice()).
_ACRONYMS = {'aov': 'AOV', 'aovs': 'AOVs', 'sss': 'SSS', 'bssrdf': 'BSSRDF', 'ggx': 'GGX', 'uv': 'UV', 'uvs': 'UVs',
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
            parts[k] = _ACRONYMS.get(low) or part[:1].upper() + part[1:]
        out.append(''.join(parts))
    return ' '.join(out)


def enum_items(a):
    """An enum attribute's (MoonRay key, display name) pairs."""
    return [(k, nice(k)) for k, _ in a['enum']]


def default(a):
    """An attribute's default as edited in Blender: enums by MoonRay key, arrays as text."""
    t, d = a['type'], a.get('default')
    if 'enum' in a:
        return next((k for k, v in a['enum'] if v == d), a['enum'][0][0])
    if t in ARRAY_TYPES:
        if ARRAY_TYPES[t][1] == 1:
            return ' '.join(str(v) for v in d)
        return '; '.join(' '.join(str(c) for c in v) for v in d)
    if t == 'String':
        return d or ""
    if t in SIZES:
        return [float(c) for c in d]
    return {'Bool': bool, 'Int': int, 'Float': float}[t](d)


def read_array(t, text):
    """The text of an array attribute of type t as JSON for hdMoonray (see valueFromJson in Material.cc), None if it is
    empty. Raises ValueError if it isn't one."""
    kind, n = ARRAY_TYPES[t]
    parse = str if kind == 'string[]' else (int if kind == 'int[]' else float)
    items = [[parse(x) for x in g.split()] for g in text.split(';')] if n > 1 else [parse(x) for x in text.split()]
    return {'t': kind, 'v': items} if text.strip() else None


def holds(c, op, value, v):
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


# Ungrouped attributes of the Dwa materials, put in sections (a trailing "AOVs" one is made when needed).
_EXTRA_SECTIONS = {'label': 'AOVs', 'extra_aovs': 'AOVs', 'record_reflected_cryptomatte': 'AOVs',
                   'record_refracted_cryptomatte': 'AOVs', 'priority': 'Common'}


def _gates(b, n):
    """Whether attribute b is ignored while the bool n is off."""
    return b.get('enable_if', {}).get(n) == 'true' or any(
        len(c) == 1 and c[0][0] == n and c[0][1] == '==' and c[0][2].lower() in ('0', 'false')
        for c in b.get('disable_when', ()))


def _sections(shader):
    """(titles, attribute -> section index or -1, section index -> header toggle) for a shader.
    Sections are MoonRay's attribute groups, titles as MoonRay names them (nice() for display). An ungrouped attribute
    named after a group joins it, the longest name winning (iridescence_colors -> Iridescence); _EXTRA_SECTIONS go in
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
            title = _EXTRA_SECTIONS.get(a['name'])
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
            if a['type'] != 'Bool' or 'enum' in a:
                continue
            dependents = [b for b in members if b is not a and _gates(b, n)]
            if dependents and (n.startswith('show_') or n.endswith('_show') or len(dependents) == len(members) - 1):
                toggles[i] = n
                break
    return titles, section_of, toggles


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


def _category(name, kind):
    of_kind = [c for c in CATEGORIES if c[1] == kind]
    return next((t for t, _, prefixes in of_kind if prefixes and name.startswith(prefixes)), of_kind[-1][0])


def _legacy(names):
    """The names that have a newer _vN version in names."""
    versions = {}
    for n in names:
        m = re.fullmatch(r'(.*?)(?:_v(\d+))?', n)
        versions.setdefault(m[1], []).append((int(m[2] or 1), n))
    return {n for vs in versions.values() for _, n in sorted(vs)[:-1]}


class Shader:
    """A MoonRay shader class. name, kind (material, map, normal, displacement, volume or world), label (node title);
    attrs: attribute name -> metadata, in layout order; sections: titles of its collapsible sections; section_of:
    attribute name -> section index (-1: not in a section); toggles: section index -> the show_* attribute in that
    section's header; category: its CATEGORIES title; legacy: whether a newer _vN class replaces it; checksum: changes
    with the metadata or the layout."""

    def __init__(self, raw, legacy):
        raw = _apply_layout(raw)
        self.name, self.kind = raw['class'], raw['kind']
        self.label = re.sub(r'(?<=[a-z0-9])(?=[A-Z])', ' ', self.name).replace('_', ' ')
        self.attrs = {a['name']: a for a in raw['attrs']}
        self.sections, self.section_of, self.toggles = _sections(raw)
        self.category = _category(self.name, self.kind)
        self.legacy = self.name in legacy
        self.checksum = f"{zlib.crc32(json.dumps(raw, sort_keys=True).encode()):08x}"

    def ordered(self):
        """Attributes in interface order: those outside sections, then each section's, its header toggle first."""
        return sorted(self.attrs.values(), key=lambda a: (
            self.section_of[a['name']], a['name'] != self.toggles.get(self.section_of[a['name']])))

    def input_label(self, name):
        """MoonRay's label for display, numbered like its attribute ("material5" -> "Material 5"), without its section's
        name in front ("Clearcoat Roughness" -> "Roughness")."""
        label, i = nice(self.attrs[name]['label']), self.section_of[name]
        number = re.search(r'\d+$', name)
        if number and not label[-1:].isdigit():
            label += ' ' + number[0]
        if i >= 0 and label.lower().startswith(self.sections[i].lower() + ' '):
            label = label[len(self.sections[i]) + 1:]
            label = label[:1].upper() + label[1:]
        return label

    def conditions(self, name):
        """The attribute's "enable if" and "disable when" metadata as disable clauses [[(attr, op, value), ...], ...]:
        it is ignored when every term of any clause holds(). Clauses on attributes the class lacks (show_moisture) are
        left out."""
        a = self.attrs[name]
        clauses = [[(k, '!=', w)] for k, w in a.get('enable_if', {}).items()]
        clauses += [[tuple(t) for t in c] for c in a.get('disable_when', ())]
        clauses = [c for c in clauses if all(_readable(self.attrs.get(k), op, v) for k, op, v in c)]
        # Clauses on attributes that gate more inputs last: their switches wrap the others, so an off show_* switch also
        # greys the conditions inside it (specular_model and toon_specular_enable_* under show_specular).
        return sorted(clauses, key=lambda c: max(self._gated[k] for k, _, _ in c))

    @cached_property
    def _gated(self):
        """Attribute -> how many attributes have conditions on it."""
        def gates(b, n):
            return n in b.get('enable_if', {}) or any(t[0] == n for c in b.get('disable_when', ()) for t in c)
        return {n: sum(gates(b, n) for b in self.attrs.values()) for n in self.attrs}


def _load():
    raw = json.loads((Path(__file__).parent / 'shader_nodes.json').read_text())
    legacy = _legacy([s['class'] for s in raw])
    return {s['class']: Shader(s, legacy) for s in raw}


SHADERS = _load()  # MoonRay class name -> Shader
