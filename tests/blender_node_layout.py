# MoonRay node layout: for every MoonRay shader node class, checks that each MoonRay attribute is exactly one input
# socket, inside the panel of its section (Shader.section_of), that section toggles are panel toggles, that menus have
# shader_nodes.json's enum items, that defaults and ranges match, that socket names are unique within a panel, and that
# Blender's socket usage inference greys out exactly the inputs the "enable if" / "disable when" wiring should, in a few
# toggle/enum/number states. Then a few cases from the metadata audit (build/agent_audit/report.md):
#   blender.exe -b --factory-startup --python tests\blender_node_layout.py -- <addon_parent> <out_dir>
# Prints MOONRAY_TEST_OK, or the failures and MOONRAY_TEST_FAIL.
import sys
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).parent))
import harness  # noqa: E402

harness.start_in_dir()
from moonray_hydra import catalogue, nodes  # noqa: E402

bpy.context.scene.render.engine = 'HYDRA_MOONRAY'
nt = bpy.data.materials.new('Layout').node_tree
fails = []


def fail(cls, msg):
    fails.append(f"{cls}: {msg}")


def close(a, b):
    if isinstance(a, (list, tuple)):
        return len(a) == len(b) and all(close(x, y) for x, y in zip(a, b))
    if isinstance(a, float) or isinstance(b, float):
        return abs(a - b) < 1e-5
    return a == b


def expected_usage(c, values):
    """Which attributes the inner tree's wiring uses, given the values of the condition attributes: an attribute is
    used when no disable clause holds (Shader.conditions), and the attribute of a clause's k-th term also when the
    clauses after it don't hold and the clause's terms before k do (the switches on it are reached)."""
    shader, by_name = catalogue.SHADERS[c.CLASS], c.ATTRS_BY_NAME
    used = set()
    for a in c.ATTRS:
        clauses = shader.conditions(a['name'])
        holds = [[catalogue.holds(by_name[k], op, v, values[k]) for k, op, v in cl] for cl in clauses]
        if not any(all(h) for h in holds):
            used.add(a['name'])
        for i, cl in enumerate(clauses):
            if any(all(h) for h in holds[i + 1:]):
                continue
            for k, (name, _, _) in enumerate(cl):
                if all(holds[i][:k]):
                    used.add(name)
    return used


for c in nodes.NODE_CLASSES:
    shader = catalogue.SHADERS[c.CLASS]
    titles, section_of, toggles = shader.sections, shader.section_of, shader.toggles
    try:
        n = nt.nodes.new(c.bl_idname)
    except Exception as e:
        fail(c.CLASS, f"can't create: {e!r}")
        continue
    tree = n.node_tree
    ids = dict(tree['moonray_ids'])
    names = list(ids.values())
    want = [a['name'] for a in c.ATTRS]
    if sorted(names) != sorted(want):
        fail(c.CLASS, f"attributes {sorted(set(want) ^ set(names))} missing or extra, or repeated")
    items = {i.identifier: i for i in tree.interface.items_tree if i.item_type == 'SOCKET' and i.in_out == 'INPUT'}
    if set(items) != set(ids):
        fail(c.CLASS, "interface inputs and moonray_ids differ")
    panels = [i for i in tree.interface.items_tree if i.item_type == 'PANEL']
    if [p.name for p in panels] != [catalogue.nice(t) for t in titles]:
        fail(c.CLASS, f"panels {[p.name for p in panels]} != sections {titles}")
    sockets = n.sockets()
    if len(sockets) != len(want) or len(n.inputs) != len(want):
        fail(c.CLASS, f"{len(n.inputs)} inputs for {len(want)} attributes")
    menus = {}
    for node in tree.nodes:
        if node.bl_idname == 'GeometryNodeMenuSwitch' and node.inputs[0].is_linked:
            menus[ids[node.inputs[0].links[0].from_socket.identifier]] = [e.name for e in node.enum_items]
    for ident, name in ids.items():
        a, item, s = c.ATTRS_BY_NAME[name], items.get(ident), sockets.get(name)
        if item is None or s is None:
            continue
        i = section_of[name]
        panel = item.parent.name if item.parent is not None and item.parent.name else None
        if panel != (catalogue.nice(titles[i]) if i >= 0 else None):
            fail(c.CLASS, f"{name} in panel {panel!r}, section {titles[i] if i >= 0 else None!r}")
        is_toggle = toggles.get(i) == name
        if item.is_panel_toggle != is_toggle:
            fail(c.CLASS, f"{name} panel toggle {item.is_panel_toggle}, want {is_toggle}")
        if is_toggle and item.position != 0:
            fail(c.CLASS, f"toggle {name} isn't first in its panel")
        for k in ('min', 'max'):
            if k in a and abs(getattr(item, k + '_value') - a[k]) > 1e-6:
                fail(c.CLASS, f"{name} {k} {getattr(item, k + '_value')} != {a[k]}")
        st = nodes._socket_type(a)
        if not s.bl_idname.startswith(st):
            fail(c.CLASS, f"{name} socket {s.bl_idname}, want {st}")
        if 'socket' in a:
            if not s.hide_value:
                fail(c.CLASS, f"link socket {name} shows a value")
            continue
        if 'enum' in a:
            titles_ = [t for _, t in catalogue.enum_items(a)]
            if menus.get(name) != titles_ or len(set(titles_)) != len(titles_):
                fail(c.CLASS, f"menu {name} items {menus.get(name)} != {titles_}")
            for key, _ in a['enum']:  # every item is selectable on the node
                try:
                    nodes._assign(s, a, key)
                except Exception as e:
                    fail(c.CLASS, f"menu {name} can't take {key!r}: {e}")
            nodes._assign(s, a, catalogue.default(a))
            if item.default_value != dict(catalogue.enum_items(a))[catalogue.default(a)]:
                fail(c.CLASS, f"menu {name} interface default {item.default_value!r}")
        got, exp = nodes._get(s, a), catalogue.default(a)
        if isinstance(got, list):
            exp = (list(exp) + [1.0] * len(got))[:len(got)]
        if not close(got, exp):
            fail(c.CLASS, f"{name} default {got!r} != {exp!r}")
    seen = {}
    for item in items.values():
        key = (item.parent.name if item.parent is not None else '', item.name)
        if item.is_panel_toggle:
            continue  # named after its panel, drawn in the header
        if key in seen:
            fail(c.CLASS, f"two sockets named {item.name!r} in panel {key[0]!r}: {seen[key]}, {ids[item.identifier]}")
        seen[key] = ids[item.identifier]
    for title, state in zip(titles, n.panel_states):
        if not state.is_collapsed:
            fail(c.CLASS, f"panel {title} starts open")
    if c.ATTRS and -1 not in section_of.values():
        fail(c.CLASS, "every input is in a closed panel")
    if n.outputs[0].bl_idname != nodes.OUTPUTS[c.KIND][0] or not n.outputs[1].hide:
        fail(c.CLASS, "outputs")
    # Usage inference in four states: defaults, bools flipped, enums at their last item, numbers at 0
    conds = [a for a in c.ATTRS if 'enum' in a or a['type'] in ('Bool', 'Float', 'Int')]
    for state in range(4):
        values = {}
        for a in conds:
            s, v = sockets[a['name']], catalogue.default(a)
            if state == 1 and isinstance(v, bool):
                v = not v
            if state == 2 and 'enum' in a:
                v = a['enum'][-1][0]
            if state == 3 and a['type'] in ('Float', 'Int') and 'enum' not in a and 'socket' not in a:
                v = type(v)(0)
            if 'socket' not in a:
                nodes._assign(s, a, v)
                values[a['name']] = nodes._get(s, a)  # numbers may clamp to the socket's range
        used = expected_usage(c, values)
        for name, s in sockets.items():
            if s.is_inactive == (name in used):
                fail(c.CLASS, f"state {state}: {name} inactive {s.is_inactive}, want {name not in used}")
    nt.nodes.remove(n)

# Cases from the metadata audit
def node(cls):
    return nt.nodes.new('MoonRay_' + cls)


def check(ok, msg):
    if not ok:
        fails.append('audit: ' + msg)


def section(n, attr):
    i = n.SECTION_OF[attr]
    return n.SECTIONS[i] if i >= 0 else None


toon = node('DwaToonMaterial')
s = toon.sockets()
check(toon.TOGGLES.get(toon.SECTIONS.index('Specular')) == 'show_specular', "DwaToon Specular toggle")
spec = [k for k in s if section(toon, k) == 'Specular' and k != 'show_specular']
nodes._assign(s['show_specular'], toon.ATTRS_BY_NAME['show_specular'], False)
off = [k for k in spec if s[k].is_inactive]
check(len(off) >= len(spec) - 1, f"DwaToon show_specular off greys {len(off)} of {len(spec)} Specular inputs")
check(section(toon, 'toon_specular_positions') == 'Toon Specular', "DwaToon toon_specular_* in Toon Specular")
hair = node('HairToonMaterial')
for k in ('1', '2', '3'):
    i = hair.SECTION_OF[f'specular_{k}_positions']
    check(i >= 0 and hair.TOGGLES.get(i) == f'specular_{k}_show', f"HairToon specular_{k}: section and toggle")
    check(i >= 0 and k in hair.SECTIONS[i], f"HairToon specular_{k}_positions in {section(hair, f'specular_{k}_positions')}")
for cls, attr in (('NoiseMap_v2', 'use_4D_noise'), ('DwaColorCorrectMaterial', 'TMI_enabled')):
    check(attr in node(cls).TOGGLES.values(), f"{cls} {attr} is a header toggle")
base = node('DwaBaseMaterial')
s = base.sockets()
check(base.SECTIONS[-1] == 'AOVs' and section(base, 'extra_aovs') == 'AOVs' and section(base, 'priority') == 'Advanced',
      "DwaBase AOVs section and priority in Advanced")
check(s['extra_aovs'].name == 'Extra AOVs' and s['diffuse_roughness'].name == 'Roughness', "DwaBase labels")
item = next(i for i in base.node_tree.interface.items_tree
            if getattr(i, 'identifier', '') == s['diffuse_roughness'].identifier)
check((item.min_value, item.max_value) == (0.0, 1.0), "diffuse_roughness range 0..1")
check(node('DwaMixMaterial').sockets()['material5'].name == 'Material 5', "DwaMix numbered material sockets")
nodes._assign(s['show_glitter'], base.ATTRS_BY_NAME['show_glitter'], False)  # glitter A: gated by "disable when"
check(s['glitter_color_A'].is_inactive, "glitter_color_A greys with show_glitter off")
proj = node('ProjectTriplanarMap_v2')
check(all(k in proj.sockets() for k in ('translate', 'rotate', 'scale')), "projection TRS (Vec3d) sockets")
check(len(node('ImageMap').sockets()['offset'].default_value) == 2, "Vec2f offset is a 2D vector")

for f in fails[:200]:
    print('FAIL', f)
print('CLASSES', len(nodes.NODE_CLASSES), 'FAILURES', len(fails))
print('MOONRAY_TEST_OK' if not fails else 'MOONRAY_TEST_FAIL')
if fails:
    sys.exit(1)
