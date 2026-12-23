# MoonRay's VOPs as scripts/houdini_vops.py makes them, next to upstream's: in hython, without rendering.
#   hython tests/houdini_vops.py     (HOUDINI_PACKAGE_DIR: the staged plug-in; tests/run.py sets it)
import json
import random
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import hou

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path.insert(0, str(ROOT / 'scripts'))
import houdini_vops
import moonray_vops
from stage_houdini import fix_hda

NETWORK = hou.paneTabType.NetworkEditor
TYPES = {n: t for n, t in hou.vopNodeTypeCategory().nodeTypes().items() if '::DW_MOONRAY::' in n}
shipped = {n: Path(t.definition().libraryFilePath()) for n, t in TYPES.items()}
assert len(TYPES) == 126, len(TYPES)


def class_name(node_type):
    _, _, base, version = node_type.split('::')
    return base if version == '1' else f'{base}_v{version}'


def leaves(templates):
    for t in templates:
        if isinstance(t, hou.FolderParmTemplate) and t.folderType() != hou.folderType.MultiparmBlock:
            yield from leaves(t.parmTemplates())
        else:
            yield t


# --- the files: written without Houdini, so without a license. An Indie session marks Contents.gz: there is none. With
# it, these nodes, which aren't networks, wouldn't load from a scene ---
repo = ROOT / 'src/openmoonray/moonray/moonray_dcc_plugins'
git = lambda *args: subprocess.check_output(['git', '-C', str(repo), *args])
upstream = Path(tempfile.mkdtemp(prefix='moonray_vops_'))
for name in git('ls-tree', '-r', '--name-only', 'HEAD', 'houdini/otls').decode().split('\n')[:-1]:
    data = fix_hda(git('show', f'HEAD:{name}'))
    file = upstream / Path(name.replace('::', '_')).name
    file.write_bytes(data)
    (path,) = [p for p in shipped.values() if p.name == file.name]
    assert path.read_bytes() == houdini_vops.rebuild(data), f'{path}: stage it again'
    old, new = ({s[0]: s[1] for s in houdini_vops.read_sections(houdini_vops.read_sections(d)[-1][1])}
                for d in (data, path.read_bytes()))
    ours = {'Help', 'Tools.shelf', 'StartingValues'}
    assert new.keys() == old.keys() - {'Contents.gz'} | ours, (file.name, new.keys() ^ old.keys())
    assert all(new[k] == old[k] for k in new.keys() - ours - {'DialogScript'}), file.name

# --- panels ---
for n, t in TYPES.items():
    name, group = class_name(n), t.parmTemplateGroup()
    assert t.description().startswith('MoonRay ') and name in t.embeddedHelp(), n
    names = {x.name(): x for x in leaves(group.entries())}
    outside = [x for x in group.entries() if not isinstance(x, hou.FolderParmTemplate) and not x.isHidden()]
    assert len(outside) <= 11, (n, len(outside))
    for x in leaves(group.entries()):
        if x.isHidden() or name in houdini_vops.OBSOLETE:
            continue
        inner = x.parmTemplates()[0] if isinstance(x, hou.FolderParmTemplate) else x
        if x.name() == 'moonray_note':
            continue
        assert len(x.label()) <= houdini_vops.LABEL_LENGTH, f'{n}.{x.name()}: long label'
        assert inner.help(), f'{n}.{x.name()}: no help'
        for when in x.conditionals().values():
            terms = re.findall(r'(\w+) (?:==|!=|<) ("[^"]*"|[^\s}]+)', when)
            assert len(terms) == len(re.findall('==|!=|<', when)) > 0, (n, x.name(), when)
            for other, value in terms:
                t2, value = names[other], value.strip('"')
                assert not t2.isHidden(), (n, x.name(), when)
                if isinstance(t2, hou.StringParmTemplate):
                    assert value in t2.menuItems(), (n, x.name(), when)
                elif isinstance(t2, hou.ToggleParmTemplate):
                    assert value in '01', (n, x.name(), when)
        if isinstance(x, hou.StringParmTemplate) and x.menuItems():
            assert not [w for w in x.menuLabels() if '_' in w.replace('ref_', '') or w != w.strip()
                        or re.search(r'\b(Rgb|Hsv|Hsl|Uv|St|Id|Vec\d|[XYZ][xyz]{2}|[TRS][trs]{2})\b', w)], (n, x.name())
        elif isinstance(x, (hou.FloatParmTemplate, hou.IntParmTemplate)) and x.numComponents() == 1:
            start = houdini_vops.starting_values(name).get(x.name(), x.defaultValue()[0])
            for value in (x.defaultValue()[0], start):
                assert x.minValue() <= value <= x.maxValue(), f'{n}.{x.name()}: {value} is off its slider'
            assert not x.minIsStrict() and not x.maxIsStrict(), (n, x.name())
    folders = [x for x in group.entries() if isinstance(x, hou.FolderParmTemplate) and not x.isHidden()
               and x.folderType() != hou.folderType.MultiparmBlock]
    for x in folders:
        shown = [y.label() for y in leaves(x.parmTemplates()) if not y.isHidden()]
        assert len(shown) > 1 and len(set(shown)) == len(shown), (n, x.label(), shown)
    assert name in houdini_vops.OBSOLETE or folders or outside, f'{n}: an empty panel'
    assert len({x.label() for x in outside}) == len(outside), n
mix = TYPES['Vop::DW_MOONRAY::DwaMixMaterial::1'].parmTemplateGroup().find('mix')
assert (mix.minValue(), mix.maxValue()) == (0, 1)
assert len({t.description() for t in TYPES.values()}) == len(TYPES), 'two nodes with one label'


# --- the same USD, parameters and connectors as upstream's assets, at the defaults and with other values ---
def poke(node, seed):
    r = random.Random(seed)
    for t in sorted(leaves(node.parmTemplateGroup().entries()), key=lambda t: t.name()):
        p = node.parmTuple(t.name())
        if t.type() == hou.parmTemplateType.Float:
            p.set([r.random() for _ in p])
        elif t.type() == hou.parmTemplateType.Int and not t.isHidden():
            p.set([r.randint(1, 9)])
        elif t.type() == hou.parmTemplateType.Toggle:
            p.set([r.randint(0, 1)])
        elif t.type() == hou.parmTemplateType.String:
            p.set([r.choice(t.menuItems()) if t.menuItems() else 'text'] * len(p))
        elif t.type() == hou.parmTemplateType.Ramp:
            color = t.parmType() == hou.rampParmType.Color
            p[0].set(hou.Ramp([hou.rampBasis.Linear] * 2, (0, 1), ((1, 0, 0), (0, 1, 0)) if color else (0.2, 0.8)))


def network():
    """(USD, connectors, parameters) of a library with every node twice."""
    library = hou.node('/stage').createNode('materiallibrary')
    found = {}
    for i, n in enumerate(sorted(TYPES)):
        for edited in (False, True):
            node = library.createNode(n, f'n{i}_{edited:d}')
            node.setMaterialFlag(True)
            if edited:
                poke(node, i)
        found[n] = (node.inputNames(), node.inputDataTypes(), [x for x in node.inputNames() if node.isInputVisible(x)],
                    node.outputNames(), node.outputDataTypes(),
                    {p.name(): p.parmTemplate().type() for p in node.parmTuples()
                     if p.name() != 'moonray_note' and p.parmTemplate().type() not in (hou.parmTemplateType.FolderSet, hou.parmTemplateType.Folder)
                     or p.isMultiParmParent()})
        assert not node.errors(), (n, node.errors())
    usd = re.sub(r'(HoudiniCreatorNode|EditorNodes) = \S+', '', library.activeLayer().ExportToString())
    scene = upstream / 'scene.cpio'
    library.saveItemsToFile(library.children(), str(scene))
    library.destroy()
    return usd, found, scene.read_bytes()


ours = network()
for file in upstream.glob('*.hda'):
    hou.hda.installFile(str(file), force_use_assets=True)
assert not TYPES['Vop::DW_MOONRAY::DwaBaseMaterial::1'].description().startswith('MoonRay ')
theirs = network()
assert ours[1] == theirs[1], [n for n in TYPES if ours[1][n] != theirs[1][n]]
assert ours[0] == theirs[0], 'other USD than with upstream\'s assets'
for file in upstream.glob('*.hda'):
    hou.hda.uninstallFile(str(file))
assert TYPES['Vop::DW_MOONRAY::DwaBaseMaterial::1'].description() == 'MoonRay Base Material'

# --- nodes saved with upstream's assets load in ours ---
library = hou.node('/stage').createNode('materiallibrary')
(upstream / 'scene.cpio').write_bytes(theirs[2])
library.loadItemsFromFile(str(upstream / 'scene.cpio'))  # raises on a warning
usd = re.sub(r'(HoudiniCreatorNode|EditorNodes) = \S+', '', library.activeLayer().ExportToString())
assert usd == theirs[0], 'a scene from before changes when it is loaded'
library.destroy()

# --- the Tab menu ---
library = hou.node('/stage').createNode('materiallibrary')
mask = library.parm('tabmenumask').eval().split()
tools = {k: t for k, t in hou.shelves.tools().items() if 'moonray' in k.lower()}
top = {k: t for k, t in tools.items() if k.startswith('vop_moonray_')}
assert '*builder' in mask, f'{mask}: do the tools at the top of a library still show?'
for k, t in top.items():
    assert t.toolMenuOpType(NETWORK) == 'Vop/materialbuilder' and t.toolMenuLocations()[0].startswith('MoonRay'), k
of_type = {t.toolMenuOpType(NETWORK): t for t in tools.values()}
own = {n: of_type[t.nameWithCategory()] for n, t in TYPES.items() if t.nameWithCategory() in of_type}
for n in TYPES:
    name = class_name(n)
    shown = name not in houdini_vops.OBSOLETE and houdini_vops.menu(name)
    assert bool(shown) == (n in own), n
    if shown:
        assert own[n].toolMenuLocations() == (f'MoonRay/{shown}',) and name in own[n].keywords(), n
assert not [k for k, t in tools.items() if 'Digital Assets' in t.toolMenuLocations()]


# --- what the tools make. Their scripts run as from the Tab menu, but for the pane ---
def run(tool, parent):
    import voptoolutils
    before = set(parent.children())
    generic = voptoolutils.genericTool
    voptoolutils.genericTool = lambda kwargs, node_type, name=None: parent.createNode(node_type, name)
    try:
        exec(tool.script(), {'kwargs': {}})
    finally:
        voptoolutils.genericTool = generic
    (node,) = set(parent.children()) - before
    return node


def material(node):
    prim = library.stage().GetPrimAtPath(f'/materials/{node.name()}')
    assert prim and prim.GetTypeName() == 'Material', node.name()
    return {a.GetName()[16:]: a.GetConnections()[0].GetPrimPath()
            for a in prim.GetAttributes() if a.GetName().startswith('outputs:moonray:') and a.HasAuthoredConnections()}


for k, t in sorted(top.items()):
    node = run(t, library)
    assert node.isMaterialFlagSet(), k
    terminals = material(node)
    assert terminals.keys() == {'volume' if 'olume' in k else 'surface'}, (k, terminals)
    shader = library.stage().GetPrimAtPath(terminals.popitem()[1])
    assert shader.GetAttribute('info:id').Get(), k
builder = run(top['vop_moonray_materialbuilder'], library)
displacement = run(own['Vop::DW_MOONRAY::NormalDisplacement::1'], builder)
assert builder.outputNames() == ('surface', 'displacement', 'volume')
builder.node('displacement_output').setInput(0, displacement)
image = run(own['Vop::DW_MOONRAY::ImageMap::1'], builder)
(surface,) = [c for c in builder.children() if 'DwaBaseMaterial' in c.type().name()]
surface.setNamedInput('albedo', image, 0)
assert material(builder).keys() == {'surface', 'displacement'}
prim = library.stage().GetPrimAtPath(material(builder)['surface'])
assert prim.GetAttribute('inputs:albedo').GetConnections()[0].GetPrimPath().name == image.name()

# --- what greys out ---
def enabled(node, *names):
    return [name for name in names if not node.parmTuple(name).isDisabled()]


def set_and_check(node_type, menu, cases):
    node = library.createNode(f'Vop::DW_MOONRAY::{node_type}')
    names = sorted({name for expected in cases.values() for name in expected})
    for value, expected in cases.items():
        node.parm(menu).set(value)
        node.updateParmStates()
        assert enabled(node, *names) == sorted(expected), (node_type, value, enabled(node, *names))


SIDES = [f'{sign}_{axis}_{what}' for sign in ('positive', 'negative') for axis in 'xyz'
         for what in ('texture', 'scale', 'active')]
for node_type in ('ProjectTriplanarMap::1', 'ProjectTriplanarMap::2', 'ProjectTriplanarNormalMap::1',
                  'ProjectTriplanarNormalMap::2'):
    set_and_check(node_type, 'number_of_textures', {'one': SIDES[:3], 'three': SIDES[:9], 'six': SIDES})
for node_type in ('BaseVolume::1', 'CutoutVolume::1', 'VdbVolume::1'):
    set_and_check(node_type, 'bake_resolution_mode',
                  {'default': [], 'divisions': ['bake_divisions'], 'voxel size': ['bake_voxel_size']})

# --- inputs of new nodes: the ones used most, outside folders, are open ---
for parent in (library, builder):
    for n in TYPES:
        node = moonray_vops.prepare(parent.createNode(n))
        for group in node.inputGroupNames():
            assert node.isInputGroupExpanded(group) == (group == ''), (n, group)
for node in (surface, displacement, image):
    assert '' not in node.inputGroupNames() or node.isInputGroupExpanded(''), node
main = {surface.inputNames()[i] for i in range(len(surface.inputNames()))} & {'albedo', 'roughness', 'input_normal'}
assert len(main) == 3 and all(surface.isInputVisible(i) for i in main)

# --- nodes in a builder's Tab menu: MoonRay's, the MaterialX ones MoonRay has, and a few of Houdini's own. Matches the mask as
# Houdini's filter does: a word is a node's name or its render mask ---
words = builder.parm('tabmenumask').eval().split()
left_out, plain = [w[1:] for w in words if w[0] == '^'], [w for w in words if w[0] != '^']
nd = set((ROOT / 'tests/nd_classes.txt').read_text().split())
listed = [n for n, t in hou.vopNodeTypeCategory().nodeTypes().items()
          if not any(hou.text.patternMatch(w, n) for w in left_out)
          and (n in plain or {'mtlx': 'MaterialX'}.get(t.renderMask(), t.renderMask()) in plain)]
assert set(TYPES) < set(listed)
for n in set(listed) - set(TYPES) - {'mtlxstandard_surface', 'mtlxopen_pbr_surface'}:  # these two: Material.cc
    if n.startswith('mtlx'):
        shader = re.sub(r'^mtlx|::.*', '', n)
        assert any(c == f'ND_{shader}' or c.startswith(f'ND_{shader}_') for c in nd), f'{n}: MoonRay does not have it'
    else:
        assert n in {'parameter', 'constant', 'collect', 'null', 'genericshader', 'subnet', 'subnetconnector', 'suboutput',
                     'subinput'}, n
assert {'mtlximage', 'mtlxmix', 'mtlxextract'} < set(listed)

# --- values for new nodes: from the Tab menu only, in USD, and not again on a copy ---
assert displacement.parm('height_multiplier').eval() == 0.1
assert abs(library.stage().GetPrimAtPath(material(builder)['displacement']).GetAttribute('inputs:height_multiplier').Get()
           - 0.1) < 1e-6
for n, t in TYPES.items():
    values = json.loads(t.definition().sections()['StartingValues'].contents())
    plain, new = library.createNode(n), moonray_vops.prepare(library.createNode(n))
    assert all(p.isAtDefault() for p in plain.parmTuples() if not p.isMultiParmInstance()
               and p.parmTemplate().type() != hou.parmTemplateType.Ramp), n
    changed = {p.name() for p in new.parmTuples() if not p.isAtDefault() and '#' not in p.parmTemplate().name()
               and not p.isMultiParmInstance() and p.parmTemplate().type() != hou.parmTemplateType.Ramp}
    assert changed == {k for k in values if new.parmTuple(k).parmTemplate().type() != hou.parmTemplateType.Ramp}, (n, changed)
surface.parmTuple('metallic_color').set((1, 1, 1))  # MoonRay's default, the user's choice now
surface.parm('roughness').set(0.123)
for copy in (hou.copyNodesTo([surface], builder)[0], hou.copyNodesTo([builder], library)[0].node(surface.name())):
    assert copy.parm('roughness').eval() == 0.123 and copy.parmTuple('metallic_color').eval() == (1, 1, 1)
print('MOONRAY_TEST_OK')
