# MoonRay shader catalogue (dcc/blender/moonray_hydra/catalogue.py) without Blender:
#   python tests/test_catalogue.py
# Checks all 113 classes' sections, layout, defaults and conditions, then a few cases read by hand from shader_nodes.json.
import sys

from plain import load

catalogue, node_layout = load('catalogue', 'node_layout')
LAYOUT = node_layout.LAYOUT
SHADERS = catalogue.SHADERS

assert 'bpy' not in sys.modules
assert len(SHADERS) == 113, len(SHADERS)
assert LAYOUT.keys() <= SHADERS.keys(), LAYOUT.keys() - SHADERS.keys()

missing = set()  # attributes that conditions name but the class lacks
for name, shader in SHADERS.items():
    attrs = shader.attrs
    # Sections: every attribute once, sections in order and none empty, toggles first in theirs
    order = [a['name'] for a in shader.ordered()]
    assert len(order) == len(attrs) and set(order) == attrs.keys() == shader.section_of.keys(), name
    used = [shader.section_of[n] for n in order]
    assert used == sorted(used) and set(used) - {-1} == set(range(len(shader.sections))), (name, used)
    assert len(set(shader.sections)) == len(shader.sections), (name, shader.sections)
    for i, n in shader.toggles.items():
        assert attrs[n]['type'] == 'Bool' and order[used.index(i)] == n, (name, n)
    # Layout: names exist, inputs land where it puts them
    layout = LAYOUT.get(name, {})
    for key in ('defaults', 'labels', 'ranges', 'help', 'enable_if'):
        assert layout.get(key, {}).keys() <= attrs.keys(), (name, key)
    assert all(shader.section_of[n] == -1 for n in layout.get('main', ())), name
    for title, names in layout.get('panels', ()):
        for n in names if shader.sections else ():
            assert shader.sections[shader.section_of[n]] == title, (name, n)
    for n, a in attrs.items():
        assert shader.input_label(n), (name, n)
        if 'socket' not in a:
            v = catalogue.default(a)
            if 'enum' in a:
                items = catalogue.enum_items(a)
                assert a['default'] in dict(a['enum']).values() and v in dict(items), (name, n, a['default'])
                assert len({t for _, t in items}) == len(items), (name, n, items)
            else:
                for x in v if isinstance(v, list) else [v]:
                    assert a.get('min', x) <= x <= a.get('max', x), (name, n, v)
        # Conditions: on attributes of the class, with values that can be compared
        for clause in shader.conditions(n):
            for k, op, value in clause:
                c = attrs[k]
                assert catalogue.holds(c, op, value, catalogue.default(c)) in (True, False), (name, n, k)
        named = [k for k in a.get('enable_if', ())] + [t[0] for c in a.get('disable_when', ()) for t in c]
        missing |= {k for k in named if k not in attrs}
assert missing == {'show_moisture', 'show_clearcoat'}, missing  # MoonRay's Dwa classes share their conditions

# By hand, from shader_nodes.json
base = SHADERS['DwaBaseMaterial']
assert (base.kind, base.label, base.category, base.legacy) == ('material', 'Dwa Base Material', 'Surface', False)
assert SHADERS['LayerMap'].legacy and not SHADERS['LayerMap_v2'].legacy
assert base.sections[base.section_of['iridescence_colors']] == 'Iridescence'  # ungrouped, joins by name
assert base.toggles[base.sections.index('Clearcoat')] == 'show_clearcoat'
assert base.input_label('diffuse_roughness') == 'Roughness'
assert SHADERS['DwaMixMaterial'].input_label('material5') == 'Material 5'
# "enable if" on two switches: the one that gates more inputs last
assert base.conditions('independent_clearcoat_normal') == [[('use_independent_clearcoat_normal', '!=', 'true')],
                                                          [('show_clearcoat', '!=', 'true')]]
# "disable when" of two terms; the clause on show_moisture, which this class lacks, is left out
assert base.conditions('iridescence') == [[('show_specular', '==', '0'), ('show_clearcoat', '==', '0')]]
assert base.conditions('show_specular') == []
# an enum named by number (toksvig = 1) and by key
(((k, op, value),),) = base.conditions('normal_AA_dial')
assert k == 'normal_AA_strategy'
assert [key for key, _ in base.attrs[k]['enum'] if not catalogue.holds(base.attrs[k], op, value, key)] == ['toksvig']
control = base.attrs['iridescence_color_control']
assert catalogue.holds(control, '==', 'use ramp', 'use ramp')
assert not catalogue.holds(control, '==', 'use ramp', 'use hue interpolation')

print('MOONRAY_TEST_OK', len(SHADERS), 'classes')
