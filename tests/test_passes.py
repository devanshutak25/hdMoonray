# Render passes (dcc/blender/moonray_hydra/passes.py) without Blender:
#   python tests/test_passes.py
import json
import struct
import sys
from types import SimpleNamespace as NS

from plain import Block, load

host, passes, display_filters = load('host', 'passes', 'display_filters')
assert 'bpy' not in sys.modules


def aov(name, kind, value):
    return NS(name=name, kind=kind, expression='' if kind == 'state' else value, state_variable=value)


def display_filter(cls, name=None, **values):
    """A filter with its defaults and these attributes; inputs start as panels.py sets them."""
    cls += 'DisplayFilter'
    default = display_filters.catalogue.default
    f = NS(name=name or cls, type=cls)
    for n, a in display_filters.FILTERS[cls].items():
        setattr(f, display_filters.prop(cls, n), display_filters.INPUTS.get(n, '') if 'socket' in a else default(a))
    for n, v in values.items():
        assert n in display_filters.FILTERS[cls], n
        setattr(f, display_filters.prop(cls, n), v)
    return f


def view_layer(*flags, name='Layer', depth=6, groups=(), aovs=(), override=None, filters=(), camera='PERSP', data=()):
    known = [p[0] for p in passes.BUILTIN_PASSES] + [flag for flag, _ in passes.CRYPTO_TYPES]
    assert set(flags) <= set(known), flags
    return NS(name=name, pass_cryptomatte_depth=depth, lightgroups=[NS(name=g) for g in groups], moonray_aovs=aovs,
              material_override=override, moonray_filters=filters, moonray_use_filters=True, moonray_crypto_data=data,
              id_data=NS(camera=NS(data=NS(type=camera))),
              **{f: f in flags for f in known})


def settings(layer, objects=(), ids=(), others=(), instanced=()):
    """What a fresh engine sends for the layer's passes, without what is always sent; the metadata."""
    scene = NS(camera=None, view_layers=[layer, *others])
    instances = [NS(is_instance=True, instance_object=ob, object=NS(data=None)) for ob in instanced]
    depsgraph = NS(view_layer=layer, view_layer_eval=layer, objects=objects, ids=ids, scene=scene,
                   object_instances=instances)
    overrides, meta = passes.pass_overrides(depsgraph)
    always = host.Host().settings(depsgraph)
    return {k: v for k, v in host.Host().settings(depsgraph, overrides).items() if k not in always}, meta


# Built-in passes: nothing by default, one row per flag, a channel id per channel, headings in one run each
assert passes.enabled_passes(view_layer()) == [] and settings(view_layer()) == ({}, {})
every = passes.enabled_passes(view_layer(*(p[0] for p in passes.BUILTIN_PASSES)))
assert len(every) == len({p[0] for p in every}) == len(passes.BUILTIN_PASSES) == 16
assert all(channels == len(ids) for _, _, channels, ids, _ in every), every
headings = [p[-1] for p in passes.BUILTIN_PASSES]
assert list(dict.fromkeys(headings)) == ['Data', 'Diffuse', 'Glossy', 'Transmission', 'Other']
assert sum(a != b for a, b in zip(headings, headings[1:])) == 4, headings

# Plain AOV names go as they are; expressions through an alias
sent = settings(view_layer('use_pass_z', 'use_pass_diffuse_direct'))[0]
alias = sent.pop('aovToken:Diffuse Direct')
assert alias.isidentifier() and sent == {'aovToken:Depth': 'cameraDepth', f'moonray:aov:{alias}': 'lpe:C<RD>[<L.>O]'}

# Custom AOVs: kinds, channel counts; without a name or an expression they are skipped
layer = view_layer(aovs=[aov('Path', 'lpe', 'C<RD>L'), aov('Mat', 'shader', 'albedo'), aov('Prim', 'primvars', 'Cd'),
                         aov('Normals', 'state', 'N'), aov('Motion', 'state', 'motionvec'), aov('Deep', 'state', 'Z'),
                         aov('', 'state', 'N'), aov('', 'lpe', 'C'), aov('Empty', 'lpe', '')])
assert passes.enabled_passes(layer) == [
    ('Path', 'lpe:C<RD>L', 3, 'RGB', 'COLOR'), ('Mat', 'shader:albedo', 3, 'RGB', 'COLOR'),
    ('Prim', 'primvars:Cd', 3, 'RGB', 'COLOR'), ('Normals', 'N', 3, 'RGB', 'COLOR'),
    ('Motion', 'motionvec', 2, 'XY', 'VECTOR'), ('Deep', 'Z', 1, 'X', 'VALUE')]

# Light visibility has one channel
assert passes.enabled_passes(view_layer(aovs=[aov('Shadow', 'visibility', 'C<RD>L')])) == [
    ('Shadow', 'visibility:C<RD>L', 1, 'X', 'VALUE')]

# What primvar AOVs read from the geometry, for objects.py
assert passes.attributes_read(layer) == {('Cd', 'color')} and passes.attributes_read(view_layer()) == set()
assert passes.attributes_read(view_layer(aovs=[aov('Empty', 'primvars', '')])) == set()

# View layers: only the rendered one's passes. An alias stands for one expression, whatever the pass is called
a = view_layer('use_pass_z', aovs=[aov('Pick', 'shader', 'albedo'), aov('Same', 'lpe', 'C'), aov('Vec', 'state', 'N')])
b = view_layer(aovs=[aov('Pick', 'shader', 'roughness'), aov('Same', 'lpe', 'C'), aov('Vec', 'state', 'P')])
sent_a, sent_b = settings(a, others=[b])[0], settings(b, others=[a])[0]
assert sent_a['aovToken:Vec'] == 'N' and sent_b['aovToken:Vec'] == 'P' and 'aovToken:Depth' not in sent_b
assert sent_a['aovToken:Same'] == sent_b['aovToken:Same']
pick_a, pick_b = sent_a['aovToken:Pick'], sent_b['aovToken:Pick']
assert pick_a != pick_b and sent_a[f'moonray:aov:{pick_a}'] == 'shader:albedo'
assert sent_b[f'moonray:aov:{pick_b}'] == 'shader:roughness'
assert settings(a)[0]['aovToken:Pick'] == pick_a



# Display filters
def filters(*fs, **kw):
    return [(spec, problem) for _, spec, problem in passes.filters(view_layer(filters=fs, **kw))]


specs = filters(*(display_filter(cls.removesuffix('DisplayFilter')) for cls in display_filters.FILTERS))
problems = {cls: p for cls, (_, p) in zip(display_filters.FILTERS, specs) if p}
incomplete = ('Blend', 'Image', 'Op', 'Over', 'Shadow', 'TangentSpace')
assert problems.keys() == {f'{n}DisplayFilter' for n in incomplete}, problems
sent = settings(view_layer(filters=[display_filter('Clamp', 'Soft', input='Depth', max=(2, 2, 2))]))[0]
alias = sent['aovToken:Soft']
prefix, _, text = sent[f'moonray:aov:{alias}'].partition(':')
assert alias.isidentifier() and prefix == 'displayFilter' and json.loads(text) == {
    'class': 'ClampDisplayFilter', 'inputs': {'input': 'cameraDepth'},
    'params': {'min': [0, 0, 0], 'max': [2, 2, 2], 'invert_mask': False, 'mix': 1.0}}
# Inputs: custom AOVs, light groups, the filters above, not those below; the pass needn't be enabled
grey = display_filter('ColorCorrect', 'Grey', saturation=0.0)
blend = display_filter('Blend', 'Mix', input1='Grey', input2='Combined_key', mask='Dir')
dirs = dict(groups=['key'], aovs=[aov('Dir', 'state', 'N')])
(first, _), (second, _) = filters(grey, blend, **dirs)
assert second['inputs'] == {'input1': first, 'input2': "lpe:C.*[<L.'key'><O.'key'>]", 'mask': 'N'}
assert filters(blend, grey, **dirs)[0][0] is None
assert passes.enabled_passes(view_layer(filters=[blend, grey], **dirs))[-1][0] == 'Grey'  # only what can run
off = view_layer(filters=[grey])
off.moonray_use_filters = False
assert passes.enabled_passes(off) == []
engines = view_layer(filters=[grey])
scene, engines.id_data = engines.id_data, None  # as in update_render_passes()
assert [p[0] for p in passes.enabled_passes(engines, scene)] == ['Grey']
# What MoonRay would crash on
for bad in (display_filter('Dof', input='Depth'), display_filter('Dof', depth='Normal'),
            display_filter('Clamp', 'Depth'),
            display_filter('Clamp', input='Clamp'), display_filter('Op', operation='add'),
            display_filter('Convolution', kernel_type='custom'),
            display_filter('Convolution', kernel_type='custom', custom_kernel='1 1 1 1'),
            display_filter('Ramp', positions='0 1'), display_filter('Ramp', positions='0 a b 1'),
            display_filter('Ramp', ramp_type='input_ramp', input='')):
    (spec, problem), = filters(bad)
    assert spec is None and problem, bad
assert filters(display_filter('Dof'), camera='PANO')[0][1] and not filters(display_filter('Dof'))[0][1]
assert filters(display_filter('Dof', use_camera_attributes=False), camera='PANO')[0][0]['params']['aperture'] == 8
assert filters(display_filter('Op', operation='abs'))[0][0]['inputs'] == {'input1': 'beauty'}
kernel = filters(display_filter('Convolution', kernel_type='custom', custom_kernel='0 1 0 1 -4 1 0 1 0'))[0][0]
assert kernel['params']['custom_kernel'] == {'t': 'float[]', 'v': [0, 1, 0, 1, -4, 1, 0, 1, 0]}

# Data kept with Cryptomatte ids: a pass per level, none of which the compositor could take for ids
layer = view_layer('use_pass_cryptomatte_object', depth=3, data={'NORMAL', 'UV'})
assert passes.enabled_passes(layer)[2:] == [
    *((f'CryptoNormal0{i}', f'cryptomatte:normals:{i}', 3, 'XYZ', 'VECTOR') for i in range(3)),
    *((f'CryptoUV0{i}', f'cryptomatte:uv:{i}', 2, 'UV', 'VECTOR') for i in range(3))]
assert passes.enabled_passes(view_layer(data={'NORMAL'})) == []
assert not any(f'Crypto{d[1]}'.startswith(kind) for d in passes.CRYPTO_DATA for _, kind in passes.CRYPTO_TYPES)

# Light groups
assert passes.enabled_passes(view_layer(groups=['key'])) == [
    ('Combined_key', "lpe:C.*[<L.'key'><O.'key'>]", 3, 'RGB', 'COLOR')]

# Hashes: published MurmurHash3_x86_32 values (seed 0), of every tail length
for text, value in (('', 0), ('hello', 0x248BFA47), ('hello, world', 0x149BBB7F), ('test', 0xBA6BD213),
                    ('The quick brown fox jumps over the lazy dog', 0x2E4FF723)):
    assert passes.mmh3(text) == value, text
assert struct.pack('<f', passes.crypto_id('hello')) == struct.pack('<I', 0x248BFA47)
special = next(n for n in map(str, range(10000)) if passes.mmh3(n) >> 23 & 255 in (0, 255))  # would be denormal or NaN
bits = struct.unpack('<I', struct.pack('<f', passes.crypto_id(special)))[0]
assert bits == passes.mmh3(special) ^ 1 << 23 and bits >> 23 & 255 in (1, 254)

# Cryptomatte: two levels per pass, 16 at most; ids per prim, the manifest once per name
OBJECT, MATERIAL, ASSET = (flag for flag, _ in passes.CRYPTO_TYPES)
for depth, count in ((1, 1), (2, 1), (3, 2), (6, 3), (16, 8), (32, 8)):
    found = passes.enabled_passes(view_layer(OBJECT, depth=depth))
    assert found == [(f'CryptoObject{i:02d}', f'cryptomatte:{i}', 4, 'rgba', 'COLOR') for i in range(count)], depth
root = Block('Root', 0xA, parent=None)
objects = [root, Block('Child', 0xB, parent=Block('Mid', 0xC, parent=root))]
ids = [Block('Red', 0xD, 'MATERIAL'), Block('Mesh', 0xE, 'MESH')]
for flag, kind, want in ((OBJECT, 'CryptoObject', {'O_000000000000000A': 'Root', 'O_000000000000000B': 'Child'}),
                         (MATERIAL, 'CryptoMaterial', {'M_000000000000000D': 'Red'}),
                         (ASSET, 'CryptoAsset', {'O_000000000000000A': 'Root', 'O_000000000000000B': 'Root'})):
    result, meta = settings(view_layer(flag, depth=32), objects, ids)
    assert {k: v for k, v in result.items() if k.startswith('moonray:cryptomatte:')} == {
        f'moonray:cryptomatte:/scene/{prim}': passes.crypto_id(name) for prim, name in want.items()}, kind
    assert result['moonray:cryptomatteDepth'] == 16
    assert result['moonray:sceneVariable:deep_id_attribute_names'] == 'cryptomatte_id'
    assert result['moonray:aov:' + result[f'aovToken:{kind}00']] == 'cryptomatte:0'
    prefix = f"cryptomatte/{passes.mmh3(f'Layer.{kind}'):08x}"[:-1]
    assert meta[f'{prefix}/name'] == f'Layer.{kind}' and len(meta) == 4, meta
    assert json.loads(meta[f'{prefix}/manifest']) == {n: f'{passes.mmh3(n):08x}' for n in want.values()}

# A material override names every material
result, meta = settings(view_layer(MATERIAL, override=Block('Clay', 0x10, 'MATERIAL')), objects, ids)
assert result['moonray:cryptomatte:/scene/M_000000000000000D'] == passes.crypto_id('Clay')
assert '"Clay"' in next(v for k, v in meta.items() if k.endswith('/manifest'))

# Instances share their source's id, also when the source itself isn't in the scene
source = Block('Source', 0xF, data=None, parent=root)
for flag, name in ((OBJECT, 'Source'), (ASSET, 'Root')):
    result, meta = settings(view_layer(flag), objects, ids, instanced=[source, source])
    for prim in ('/scene/O_000000000000000F', '/scene/Instancer/O_000000000000000F'):
        assert result[f'moonray:cryptomatte:{prim}'] == passes.crypto_id(name)
    assert f'"{name}"' in next(v for k, v in meta.items() if k.endswith('/manifest'))
    assert 'moonray:cryptomatte:/scene/Instancer/O_000000000000000A' not in result

# Light groups' labels: a material's when all its objects share one, the world's
RED, BLUE = Block('Red', 1, 'MATERIAL'), Block('Blue', 2, 'MATERIAL')
slots = lambda *materials: [NS(material=m) for m in materials]  # noqa: E731
scene = NS(world=NS(lightgroup='sky'))
labelled = [NS(lightgroup='key', material_slots=slots(RED, BLUE, None)),
            NS(lightgroup='key', material_slots=slots(RED)), NS(lightgroup='rim', material_slots=slots(BLUE)),
            NS(lightgroup='', material_slots=slots(RED))]
assert passes.lightgroup_labels(NS(objects=labelled, scene=scene)) == {'label': {RED: 'key', host.WORLD: 'sky'}}
assert passes.lightgroup_labels(NS(objects=[], scene=NS(world=None))) == {'label': {}}

# Only the first matte type renders
layer = view_layer(MATERIAL, ASSET, depth=2)
assert passes.crypto_type(layer) == 'CryptoMaterial' and passes.crypto_type(view_layer()) is None
assert [p[0] for p in passes.enabled_passes(layer)] == ['CryptoMaterial00']

print('PASSES_OK')
