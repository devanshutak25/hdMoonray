# Render passes: which ones a view layer registers and the overrides (host.py) that fill them (built-in passes, light
# groups, Cryptomatte and custom AOVs). No bpy here: tests/test_passes.py runs in plain Python.
import json
import struct

from .host import WORLD

LIGHTS = '[<L.>O]'  # end of a light path: any light or emissive surface

# Built-in Blender passes: (view layer flag, pass name, hdMoonray AOV, channels, channel ids, pass type,
# heading in the Passes panel).
# Channel counts must match the AOV's format exactly: Blender copies width*height*components floats per pass.
# Light passes are light path expressions (OSL syntax); colour passes are material AOVs (lobe albedo).
BUILTIN_PASSES = [
    ('use_pass_combined', 'Combined', 'color', 4, 'RGBA', 'COLOR', 'Data'),
    # cameraDepth is linear Z like Blender's Z pass; hdMoonray's "depth" is remapped to GL clip space.
    ('use_pass_z', 'Depth', 'cameraDepth', 1, 'Z', 'VALUE', 'Data'),
    ('use_pass_normal', 'Normal', 'normal', 3, 'XYZ', 'VECTOR', 'Data'),
    ('use_pass_position', 'Position', 'P', 3, 'XYZ', 'VECTOR', 'Data'),
    ('use_pass_uv', 'UV', 'St', 2, 'UV', 'VECTOR', 'Data'),
    ('use_pass_diffuse_direct', 'Diffuse Direct', f'lpe:C<RD>{LIGHTS}', 3, 'RGB', 'COLOR', 'Diffuse'),
    ('use_pass_diffuse_indirect', 'Diffuse Indirect', f'lpe:C<RD>.+{LIGHTS}', 3, 'RGB', 'COLOR', 'Diffuse'),
    ('use_pass_diffuse_color', 'Diffuse Color', 'shader:D.albedo', 3, 'RGB', 'COLOR', 'Diffuse'),
    ('use_pass_glossy_direct', 'Glossy Direct', f'lpe:C<R[GS]>{LIGHTS}', 3, 'RGB', 'COLOR', 'Glossy'),
    ('use_pass_glossy_indirect', 'Glossy Indirect', f'lpe:C<R[GS]>.+{LIGHTS}', 3, 'RGB', 'COLOR', 'Glossy'),
    ('use_pass_glossy_color', 'Glossy Color', 'shader:G.albedo', 3, 'RGB', 'COLOR', 'Glossy'),
    ('use_pass_transmission_direct', 'Transmission Direct', f'lpe:C<T.>{LIGHTS}', 3, 'RGB', 'COLOR', 'Transmission'),
    ('use_pass_transmission_indirect', 'Transmission Indirect', f'lpe:C<T.>.+{LIGHTS}', 3, 'RGB', 'COLOR',
     'Transmission'),
    ('use_pass_transmission_color', 'Transmission Color', 'shader:T.albedo', 3, 'RGB', 'COLOR', 'Transmission'),
    ('use_pass_emit', 'Emission', 'lpe:CO', 3, 'RGB', 'COLOR', 'Other'),
    # Lights seen directly by the camera: the world and any visible light shapes.
    ('use_pass_environment', 'Environment', 'lpe:C<L.>', 3, 'RGB', 'COLOR', 'Other'),
]
# MoonRay state variables a custom AOV can output, with their channel counts (hdMoonray RenderBuffer.cc).
STATE_VARIABLES = {'P': 3, 'N': 3, 'Ng': 3, 'St': 2, 'dPds': 3, 'dPdt': 3, 'dSdx': 1, 'dSdy': 1, 'dTdx': 1,
                   'dTdy': 1, 'Wp': 3, 'Z': 1, 'motionvec': 2}
_CHANNEL_IDS = {1: ('X', 'VALUE'), 2: ('XY', 'VECTOR'), 3: ('RGB', 'COLOR')}


def mmh3(name):
    """MurmurHash3_x86_32 (seed 0) of a name: Cryptomatte's id hash."""
    data, h, m = name.encode(), 0, 0xFFFFFFFF

    def mix(k):
        k = (k * 0xCC9E2D51) & m
        return (((k << 15) | (k >> 17)) & m) * 0x1B873593 & m

    n = len(data) // 4 * 4
    for i in range(0, n, 4):
        h ^= mix(int.from_bytes(data[i:i + 4], 'little'))
        h = ((((h << 13) | (h >> 19)) & m) * 5 + 0xE6546B64) & m
    if len(data) > n:
        h ^= mix(int.from_bytes(data[n:], 'little'))
    h ^= len(data)
    for shift, mul in ((16, 0x85EBCA6B), (13, 0xC2B2AE35)):
        h = ((h ^ (h >> shift)) * mul) & m
    return h ^ (h >> 16)


def crypto_id(name):
    """Cryptomatte's float32 id of a name: its hash as a float that is never a denormal, inf or NaN."""
    h = mmh3(name)
    if (h >> 23) & 255 in (0, 255):
        h ^= 1 << 23
    return struct.unpack('<f', struct.pack('<I', h))[0]


# Cryptomatte: MoonRay keeps one id per render (its first deep_id_attribute_names entry), so of Blender's Object,
# Material and Asset mattes the first one enabled is rendered.
CRYPTO_TYPES = (('use_pass_cryptomatte_object', 'CryptoObject'), ('use_pass_cryptomatte_material', 'CryptoMaterial'),
                ('use_pass_cryptomatte_asset', 'CryptoAsset'))


def crypto_type(layer, warn=False):
    enabled = [name for flag, name in CRYPTO_TYPES if getattr(layer, flag)]
    if warn and len(enabled) > 1:
        print(f"MoonRay: view layer '{layer.name}': renders {enabled[0]} only; MoonRay has one cryptomatte per render")
    return enabled[0] if enabled else None


def _crypto_names(depsgraph, kind):
    """{object or material: name} whose hashes are the cryptomatte ids; like in Cycles, an instance has its source's,
    and a material the name of the one that overrides it."""
    if kind == 'CryptoMaterial':
        override = depsgraph.view_layer_eval.material_override
        return {idb: (override or idb).name for idb in depsgraph.ids if idb.id_type == 'MATERIAL'}
    names = {}
    for ob in (*depsgraph.objects, *{i.instance_object for i in depsgraph.object_instances if i.is_instance}):
        top = ob
        while kind == 'CryptoAsset' and top.parent:  # Cycles' asset: the topmost parent
            top = top.parent
        names[ob] = top.name
    return names


def _cryptomatte(depsgraph):
    """(overrides for the view layer's cryptomatte, the metadata Blender's compositor reads (Cycles'))."""
    layer = depsgraph.view_layer
    kind = crypto_type(layer, warn=True)
    if kind is None:
        return {}, {}
    names = _crypto_names(depsgraph, kind)
    layer_name = f'{layer.name}.{kind}'
    prefix = f'cryptomatte/{mmh3(layer_name):08x}'[:len('cryptomatte/') + 7]
    manifest = {n: f'{mmh3(n):08x}' for n in sorted(set(names.values()))}
    return ({'variable': {'deep_id_attribute_names': 'cryptomatte_id'},
             'render': {'cryptomatteDepth': min(16, layer.pass_cryptomatte_depth)},
             'cryptomatte': {block: crypto_id(name) for block, name in names.items()}},
            {f'{prefix}/name': layer_name, f'{prefix}/hash': 'MurmurHash3_32',
             f'{prefix}/conversion': 'uint32_to_float32', f'{prefix}/manifest': json.dumps(manifest)})


def _lpe_label(name):
    """Light path expression for everything a light group emits: its lights and its emissive materials."""
    return f"lpe:C.*[<L.'{name}'><O.'{name}'>]"


def enabled_passes(layer):
    """(pass name, hdMoonray AOV, channels, channel ids, pass type) for every pass enabled on a view layer."""
    out = [p[1:6] for p in BUILTIN_PASSES if getattr(layer, p[0])]
    # Light groups, named like Cycles' passes.
    out += [(f'Combined_{g.name}', _lpe_label(g.name), 3, 'RGB', 'COLOR') for g in layer.lightgroups]
    # Cryptomatte layers like Cycles': <type>00, 01, ... each two (id, coverage) pairs.
    kind = crypto_type(layer)
    if kind:
        out += [(f'{kind}{i:02d}', f'cryptomatte:{i}', 4, 'rgba', 'COLOR')
                for i in range((min(16, layer.pass_cryptomatte_depth) + 1) // 2)]
    for aov in layer.moonray_aovs:
        if not aov.name or (aov.kind != 'state' and not aov.expression):
            continue
        if aov.kind == 'state':
            channels, token = STATE_VARIABLES[aov.state_variable], aov.state_variable
        else:
            channels, token = 3, f'{aov.kind}:{aov.expression}'
        out.append((aov.name, token, channels, *_CHANNEL_IDS[channels]))
    return out


def attributes_read(layer):
    """The attributes the view layer's primvar AOVs show, as (name, primvar kind) like Builder.reads (export.py)."""
    return {(aov.expression, 'color') for aov in layer.moonray_aovs if aov.kind == 'primvars' and aov.expression}


def pass_overrides(depsgraph):
    """(overrides, cryptomatte metadata for the render result) for the view layer being rendered."""
    overrides, meta = _cryptomatte(depsgraph)
    return {**overrides, 'aov': {name: aov for name, aov, *_ in enabled_passes(depsgraph.view_layer)}}, meta


def lightgroup_labels(depsgraph):
    """Blender light groups become MoonRay labels, which light path expressions select: a light's "label"
    (objects.py), the world dome's, and the material label of emissive meshes. MoonRay labels emission per material, so
    a material gets its objects' group only when they all share one."""
    groups = {}
    for ob in depsgraph.objects:
        group = getattr(ob, 'lightgroup', '')
        if not group:
            continue
        for slot in getattr(ob, 'material_slots', ()):
            if slot.material:
                groups.setdefault(slot.material, set()).add(group)
    labels = {material: next(iter(g)) for material, g in groups.items() if len(g) == 1}
    world_group = getattr(depsgraph.scene.world, 'lightgroup', '')
    if world_group:
        labels[WORLD] = world_group
    return {'label': labels}
