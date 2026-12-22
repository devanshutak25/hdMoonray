# Material translation (dcc/blender/moonray_hydra/export.py) without Blender, on small stand-ins for node trees:
#   python tests/test_translation.py
import itertools
import json
import math
import sys
import types
from pathlib import Path
from types import SimpleNamespace as NS

from plain import load

ROOT = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / 'dcc/blender')
bpy, bpy.app = types.ModuleType('bpy'), types.ModuleType('bpy.app')
bpy.types = types.ModuleType('bpy.types')
bpy.types.__getattr__ = lambda name: type(name, (), {})  # nodes.py only derives from them
bpy.types.Material = type('Material', (), {'as_pointer': lambda self: id(self), 'id_type': 'MATERIAL'})
bpy.app.handlers = types.ModuleType('bpy.app.handlers')
bpy.app.handlers.persistent = lambda fn: fn
sys.modules.update({'bpy': bpy, 'bpy.app': bpy.app, 'bpy.app.handlers': bpy.app.handlers})
export, nodes = load('export', 'nodes', addon_parent=ROOT)
FLT_MAX = 3.4028234663852886e38


# --- stand-ins ----------------------------------------------------------------------------------------------
def socket(name, type='VALUE', value=0.0):
    s = NS(identifier=name, name=name, type=type, enabled=True, hide_value=False, is_linked=False, links=[])
    if type != 'SHADER':
        s.default_value = value
    return s


names = itertools.count()


def node(idname, inputs=(), outputs=(), cls=NS, **props):
    n = cls()
    n.__dict__.update(bl_idname=idname, name=f'n{next(names)}', mute=False, inputs=[socket(*i) for i in inputs],
                      outputs=[socket(*o) for o in outputs], **props)
    for s in n.inputs + n.outputs:
        s.node = n
    return n


def link(source, target, key=0, output=0):
    a = source.outputs[output]
    b = target.inputs[key] if isinstance(key, int) else next(s for s in target.inputs if s.identifier == key)
    b.links = [NS(from_node=source, from_socket=a, to_node=target, is_valid=True, is_muted=False)]
    b.is_linked = True
    a.links.append(b.links[0])


BSDF = ('BSDF', 'SHADER')


def diffuse():
    return node('ShaderNodeBsdfDiffuse', [('Color', 'RGBA', (0.8,) * 4), ('Roughness',),
                                          ('Normal', 'VECTOR', (0,) * 3)], [BSDF])


def emitter(color=(1.0, 0.5, 0.25, 1.0)):
    return node('ShaderNodeEmission', [('Color', 'RGBA', color), ('Strength', 'VALUE', 1.0)], [BSDF])


def transparent():
    return node('ShaderNodeBsdfTransparent', [('Color', 'RGBA', (1,) * 4)], [BSDF])


def mix(fac, a, b):
    m = node('ShaderNodeMixShader', [('Fac', 'VALUE', fac), ('Shader', 'SHADER'), ('Shader_001', 'SHADER')], [BSDF])
    link(a, m, 1)
    link(b, m, 2)
    return m


def add(a, b):
    m = node('ShaderNodeAddShader', [('Shader', 'SHADER'), ('Shader_001', 'SHADER')], [BSDF])
    link(a, m, 0)
    link(b, m, 1)
    return m


def attribute(name, kind='GEOMETRY'):
    return node('ShaderNodeAttribute', outputs=[('Color', 'RGBA'), ('Vector', 'VECTOR'), ('Fac',), ('Alpha',)],
                attribute_name=name, attribute_type=kind)


def material(root, output=0, trees=()):
    out = node('ShaderNodeOutputMaterial',
               [('Surface', 'SHADER'), ('Volume', 'SHADER'), ('Displacement', 'VECTOR')])
    out.inputs = {s.name: s for s in out.inputs}
    if root is not None:
        link(root, NS(inputs=list(out.inputs.values())), 0, output)
        root.outputs[output].links[-1].to_node = out
    m = bpy.types.Material()
    m.name, m.use_nodes = 'M', True
    m.node_tree = NS(get_output_node=lambda engine: out, nodes=[n for n in (root, *trees) if n is not None])
    return m


def translate(root, output=0):
    networks, reads = export.translate_material(material(root, output), '/M')
    text = json.dumps(networks)
    assert 'Infinity' not in text and 'NaN' not in text, text
    network = json.loads(text)['surface'] if networks else None
    if network:  # every connection between nodes that are there, each node once
        paths = [n['path'] for n in network['nodes']]
        assert len(set(paths)) == len(paths) and {p for c in network['connections'] for p in (c[0], c[2])} <= set(paths)
    return network, reads


def get(network, path):
    """A node as (type, attributes), its connected inputs followed."""
    n = next(n for n in network['nodes'] if n['path'] == path)
    return n['type'], {**n['params'], **{c[3]: get(network, c[0]) for c in network['connections'] if c[2] == path}}


def root(network):
    return get(network, network['nodes'][-1]['path'])


# --- the network and its reads ------------------------------------------------------------------------------
d = diffuse()
link(attribute('Col'), d, 'Color')
attribute('unused')
network, reads = translate(d)
kind, p = root(network)
assert kind == 'DwaBaseMaterial' and p['albedo'][1]['geomprop'] == 'Col', p
assert reads == {('Col', 'color')}, reads
assert translate(None) == (None, set())

d = diffuse()
link(attribute('Col'), d, 'Roughness', output=3)
network, reads = translate(d)
assert root(network)[1]['diffuse_roughness'][1]['geomprop'] == export.alpha_name('Col') and reads == {('Col', 'alpha')}

for make, output, want in (
        (lambda: attribute('p', 'OBJECT'), 0, ('object:p', 'color')),
        (lambda: attribute('p', 'VIEW_LAYER'), 2, ('layer:p', 'color')),
        (lambda: node('ShaderNodeVertexColor', outputs=[('Color', 'RGBA'), ('Alpha',)], layer_name=''), 0,
         (export.ACTIVE_COLOR, 'color')),
        (lambda: node('ShaderNodeUVMap', outputs=[('UV', 'VECTOR')], uv_map='Second'), 0, ('Second', 'vec2')),
        (lambda: node('ShaderNodeObjectInfo', outputs=[('Color', 'RGBA')]), 0, ('object:color', 'color')),
        (lambda: node('ShaderNodeObjectInfo', outputs=[('Object Index',)]), 0, ('object:pass_index', 'float')),
        (lambda: attribute(''), 0, None)):
    e = emitter()
    link(make(), e, 'Color', output)
    assert translate(e)[1] == ({want} if want else set()), want

# through a node group, whose input is an attribute read outside
inner = node('ShaderNodeMath', [('A',), ('B',), ('C',)], [('Value',)], operation='ADD', use_clamp=False)
gi = node('NodeGroupInput', outputs=[('In',)])
go = node('NodeGroupOutput', [('Out',)], is_active_output=True)
link(gi, inner, 0)
link(attribute('inside'), inner, 1, output=2)
link(inner, go)
group = node('ShaderNodeGroup', [('In',)], [('Out',)], node_tree=NS(nodes=[gi, inner, go, attribute('inside unused')]))
link(attribute('outside'), group, 0, output=2)
d = diffuse()
link(group, d, 'Roughness')
assert translate(d)[1] == {('inside', 'color'), ('outside', 'color')}


# MoonRay nodes: both ways they name an attribute
def moonray(name, **values):
    cls = next(c for c in nodes.NODE_CLASSES if c.CLASS == name)
    n = node('MoonRay_' + name, [(k, 'STRING', v) for k, v in values.items()], [('Color', 'RGBA')], cls=cls)
    n.node_tree = {'moonray_ids': {k: k for k in values}}
    return n


ANY = ('color', 'vec3', 'vec2', 'float')
for name, attr in [('AttributeMap', 'primitive_attribute_name')] + [
        (c.CLASS, 'varname') for c in nodes.NODE_CLASSES if c.CLASS.startswith('UsdPrimvarReader_')]:
    b = export.Builder('/x')
    n = moonray(name, **{attr: 'Mask'})
    b.emit(n, n.outputs[0])
    assert b.reads == {('Mask', k) for k in ANY}, (name, b.reads)

# every material of the scene: with an override, all of them read what the override reads
def settings(override, *materials, instances=()):
    scene = NS(render=NS(resolution_x=2, resolution_y=1, pixel_aspect_x=1, pixel_aspect_y=1))
    return export.material_overrides(NS(view_layer_eval=NS(material_override=override), ids=materials,
                                        object_instances=instances, scene_eval=scene))


def reading(name):
    e = emitter()
    link(attribute(name), e, 'Color')
    return material(e)


one, two, clay = reading('one'), reading('two'), reading('clay')
assert settings(None, one, two)[1] == {id(one): {('one', 'color')}, id(two): {('two', 'color')}}
assert settings(clay, one, two)[1] == {id(one): {('clay', 'color')}, id(two): {('clay', 'color')}}
# translation fails: Blender's export reads named UV maps, nothing else
uv = node('ShaderNodeUVMap', uv_map='Second')
broken = material(attribute('Col'), trees=[node('ShaderNodeGroup', node_tree=NS(nodes=[uv]))])
broken.node_tree.get_output_node = lambda engine: 1 / 0
result, reads = settings(None, broken, one)
assert result['material'][broken] is None and result['material'][one]
assert reads == {id(broken): {('Second', 'vec2')}, id(one): {('one', 'color')}}, reads

# Generated: the texture space of the first mesh showing each material, also under an override; looked up only if read
def shown(material, location=(0, 0, 0), size=(1, 1, 1), uv='UVMap'):
    data = NS(texspace_location=location, texspace_size=size, uv_layers=NS(active=NS(name=uv)))
    return NS(object=NS(type='MESH', data=data, material_slots=[NS(material=None), NS(material=material)]))


class Instances(list):
    scans = 0

    def __iter__(self):
        self.scans += 1
        return super().__iter__()


def generated():
    e = emitter()
    link(node('ShaderNodeTexCoord', outputs=[('Generated', 'VECTOR')]), e, 'Color')
    return material(e)


def transforms(override, *materials):
    """({material: (scale, offset) of its Generated coordinates}, number of scans of the instances)"""
    # one: a box from -1 to 1 (scale 1/2, offset 1/2). two: 0 to 8 (1/8, 0). The last mesh comes too late to count.
    instances = Instances([NS(object=NS(type='LIGHT')), shown(one, (0, 0, 0), (1, 1, 1)),
                           shown(two, (4, 4, 4), (4, 4, 4)), shown(one, (9, 9, 9), (9, 9, 9))])
    found = settings(override, *materials, instances=instances)[0]['material']
    out = {}
    for m, networks in found.items():
        params = {n['type']: n['params'] for n in networks['surface']['nodes']}
        out[m] = params.get('ND_multiply_vector3', {}).get('in2'), params.get('ND_add_vector3', {}).get('in2')
    return out, instances.scans


one, two, unused = generated(), generated(), generated()
want = {one: ([0.5] * 3, [0.5] * 3), two: ([0.125] * 3, [0.0] * 3)}
assert transforms(None, one, two, unused) == ({**want, unused: (None, None)}, 1)
clay = generated()
assert transforms(clay, one, two) == (want, 1), transforms(clay, one, two)
assert transforms(reading('x'), one, two)[1] == 0

# A UV map every mesh has active: MoonRay's own coordinates, which bumps can follow; else a primvar
for uvs, primvar in ((('Second', 'Second'), False), (('Second', 'UVMap'), True), (('UVMap',), True)):
    e = emitter()
    link(node('ShaderNodeUVMap', outputs=[('UV', 'VECTOR')], uv_map='Second'), e, 'Color')
    m = material(e)
    found = settings(None, m, instances=Instances([shown(m, uv=uv) for uv in uvs]))[0]['material'][m]
    types = {n['type'].split('_')[1] for n in found['surface']['nodes'] if n['type'].startswith('ND_')}
    assert (types & {'geompropvalue', 'texcoord'}) == {'geompropvalue' if primvar else 'texcoord'}, (uvs, types)

# --- presence of a shared material: other uses keep it, whichever comes first --------------------------------
for swap in (False, True):
    d = diffuse()
    cut = mix(0.25, transparent(), d)
    network, _ = translate(mix(0.5, *((d, cut) if swap else (cut, d))))
    kind, p = root(network)
    plain, scaled = (p['material0'], p['material1']) if swap else (p['material1'], p['material0'])
    assert kind == 'DwaMixMaterial' and scaled[1].pop('presence') == 0.25 and scaled == plain, p
    assert 'presence' not in plain[1], p
d = diffuse()  # the other use is connected already when the presence comes
network, _ = translate(mix(0.5, mix(0.5, d, diffuse()), mix(0.25, transparent(), d)))
p = root(network)[1]
assert 'presence' not in p['material0'][1]['material0'][1] and p['material1'][1]['presence'] == 0.25
d = diffuse()  # used twice, by two amounts; then one on the other
network, _ = translate(mix(0.5, mix(0.25, transparent(), d), mix(0.75, transparent(), d)))
p = root(network)[1]
assert (p['material0'][1]['presence'], p['material1'][1]['presence']) == (0.25, 0.75)
network, _ = translate(mix(0.5, transparent(), mix(0.5, transparent(), diffuse())))
assert root(network)[1]['presence'] == 0.25 and len(network['nodes']) == 1, network  # no copy left behind
network, _ = translate(mix(0.5, transparent(), mix(0.5, diffuse(), emitter())))
assert root(network)[0] == 'DwaMixMaterial' and root(network)[1]['material0'] == ('DwaBaseMaterial', {'presence': 0.0})

# --- emission ------------------------------------------------------------------------------------------------
network, _ = translate(add(emitter(), mix(0.5, diffuse(), emitter((0.5, 0.5, 0.5, 1.0)))))
kind, p = root(network)
assert kind == 'DwaMixMaterial' and p['material0'][1]['emission'] == [1.0, 0.5, 0.25], p
assert p['material0'][1]['show_emission'] is True and p['material1'][1]['emission'] == [1.5, 1.0, 0.75], p
assert len(network['nodes']) == 3, network  # the added emitter is gone
d = diffuse()  # used twice under the sum
network, _ = translate(add(mix(0.5, d, d), emitter()))
p = root(network)[1]
assert p['material0'][1]['emission'] == p['material1'][1]['emission'] == [1.0, 0.5, 0.25]
assert len(network['nodes']) == 2, network  # nothing left of the ones without emission
for swap in (False, True):  # used outside the sum too: that use doesn't emit
    for shared in (diffuse(), mix(0.5, diffuse(), diffuse())):
        lit = add(shared, emitter())
        p = root(translate(mix(0.5, *((shared, lit) if swap else (lit, shared))))[0])[1]
        assert ('show_emission' in str(p['material0']), 'show_emission' in str(p['material1'])) == (not swap, swap), p
mask = attribute('mask')  # a masked emitter can't be added exactly
masked = mix(0.5, transparent(), emitter())
link(mask, masked, 'Fac')
network, _ = translate(add(diffuse(), masked))
assert root(network)[0] == 'DwaMixMaterial' and 'show_emission' not in str(network), network

# --- the root is last, also when something it needs was added after it ----------------------------------------
b = export.Builder('/x')
shader = b.node('DwaBaseMaterial', 'shader', {'presence': 0.5})
result = b.scale_presence(shader, b.primvar('x', 'float'))
net = b.network(result)
assert net['nodes'][-1]['type'] == 'DwaBaseMaterial' and len(net['nodes']) == 3
assert get(net, result.ref)[1]['presence'][0] == 'ND_multiply_float'

# --- constant folding: what Cycles gives ----------------------------------------------------------------------
b = export.Builder('/x')
f = b.f
for x, y, want in ((0, -1, 0), (0, 0, 1), (0, 0.5, 0), (-8, 1 / 3, 0), (-2, 3, -8), (-2, -2, 0.25), (2, 0.5, 2 ** 0.5),
                   (1e30, 30, FLT_MAX), (-1e30, 31, -FLT_MAX), (-1e30, 30, FLT_MAX), (1e10, 10, FLT_MAX),
                   (1e30, -30, 0)):
    assert math.isclose(b.binop('power', f(x), f(y)).const, want), (x, y, want)
assert b.binop('power', export.V('vector3', (0.0, 2.0, -1.0)), f(-1)).const == (0.0, 0.5, -1.0)
assert b.unary('exp', f(1e4)).const == b.unary('exp', f(100)).const == FLT_MAX and b.unary('exp', f(0)).const == 1
assert [b.unary('round', f(x)).const for x in (0.5, 1.5, 2.5, -0.5, -1.5, 2.4)] == [1, 2, 3, 0, -1, 2]
assert export._math(b, 'TANH', f(1e4), f(0), f(0)).const == 1

# --- Color Ramp: other ramps than linear and constant ones are sampled, with few knots ----------------------------
def ramp(mode, interpolation, evaluate, *stops):
    return NS(color_mode=mode, interpolation=interpolation, elements=[NS(position=x, color=c) for x, c in stops],
              evaluate=evaluate)


RED, HALF = (1.0, 0.0, 0.0, 1.0), (0.0, 1.0, 0.0, 0.5)
stops = (0.75, HALF), (0.25, RED)
for kind, interp in (('LINEAR', 1), ('CONSTANT', 0)):
    assert export._ramp_knots(ramp('RGB', kind, None, *stops)) == ([0.25, 0.75], [RED[:3], HALF[:3]], interp)
    assert export._ramp_knots(ramp('HSV', kind, None, *stops), True) == ([0.25, 0.75], [(1.0,) * 3, (0.5,) * 3], 1)
bent = lambda x: (abs(x - 0.3), 0.0 if x < 0.75 else 1.0, x * x, 1 - x)  # a corner, a step, a curve
for mode, kind in (('HSV', 'LINEAR'), ('RGB', 'EASE')):
    xs, colors, interp = export._ramp_knots(ramp(mode, kind, bent, *stops))
    assert interp == 1 and xs == sorted(xs) and (xs[0], xs[-1]) == (0, 1) and len(xs) < 20, xs
    i = xs.index(0.75)
    assert xs[i + 1] == 0.75 and (colors[i][1], colors[i + 1][1]) == (0, 1), (xs, colors)
    for x in (0.01, 0.29, 0.31, 0.5, 0.74, 0.76, 0.99):
        k = next(k for k in range(len(xs) - 1) if xs[k] <= x < xs[k + 1])
        t = (x - xs[k]) / (xs[k + 1] - xs[k])
        got = [p + (q - p) * t for p, q in zip(colors[k], colors[k + 1])]
        assert max(abs(p - q) for p, q in zip(got, bent(x))) < 0.006, (x, got, bent(x))
xs, alphas, _ = export._ramp_knots(ramp('RGB', 'EASE', bent, *stops), True)
assert xs == [0, 1] and max(abs(p - q) for p, q in zip(alphas[1], (0, 0, 0))) < 1e-4, (xs, alphas)

# --- Pointiness: a primvar objects.py computes, 0.5 on geometry without it -------------------------------------
b, n = export.Builder('/m'), node('ShaderNodeNewGeometry', outputs=[('Pointiness',)])
v = b.emit(n, n.outputs[0])
assert v.t == 'float' and b.reads == {(export.POINTINESS, 'float')} and not b.warnings, (v, b.reads, b.warnings)
x = b.network(v)['nodes'][-1]
assert (x['type'], x['params']) == ('ND_geompropvalue_float', {'geomprop': export.POINTINESS, 'default': 0.5}), x
print('MOONRAY_TEST_OK')
