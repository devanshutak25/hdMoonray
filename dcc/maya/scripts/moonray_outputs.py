# SPDX-License-Identifier: Apache-2.0
"""The image's channels as MoonRay's RenderOutputs, in the text of an .rdla file, without Maya or USD.

The passes have the names and light path expressions of the Blender extension (dcc/blender/moonray_hydra/passes.py).
"""

import json
import struct

LIGHTS = '[<L.>O]'  # end of a light path: any light or emissive surface


def _lpe(expression):
    return f'["result"] = "light aov", ["lpe"] = "{expression}"', 'RGB'


def _albedo(lobes):
    return f'["result"] = "material aov", ["material_aov"] = "{lobes}.albedo"', 'RGB'


# An image with AOVs has its own copy of the beauty. Attributes of the RenderOutput, and its channels.
BEAUTY = {'': ('["result"] = "beauty"', 'RGB'), 'A': ('["result"] = "alpha"', '')}
AOVS = {
    'depth': ('["result"] = "depth", ["math_filter"] = "min"', ''),
    'normal': ('["result"] = "state variable", ["state_variable"] = "N", ["channel_suffix_mode"] = "xyz"', 'XYZ'),
    'Diffuse Direct': _lpe(f'C<RD>{LIGHTS}'),
    'Diffuse Indirect': _lpe(f'C<RD>.+{LIGHTS}'),
    'Diffuse Color': _albedo('D'),
    'Glossy Direct': _lpe(f'C<R[GS]>{LIGHTS}'),
    'Glossy Indirect': _lpe(f'C<R[GS]>.+{LIGHTS}'),
    'Glossy Color': _albedo('G'),
    'Transmission Direct': _lpe(f'C<T.>{LIGHTS}'),
    'Transmission Indirect': _lpe(f'C<T.>.+{LIGHTS}'),
    'Transmission Color': _albedo('T'),
    'Emission': _lpe('CO'),
    'Environment': _lpe('C<L.>'),
}
CHANNELS = {'depth': 'Z', 'normal': 'N'}  # not the AOV's name
# Not in the image: what the denoiser reads next to it, a file each.
DENOISER = {'albedo': '["result"] = "material aov", ["material_aov"] = "albedo"',
            'normals': '["result"] = "state variable", ["state_variable"] = "N"'}
LIGHT_GROUPS = 'light groups'  # as an AOV: a pass for each
CRYPTOMATTES = 'CryptoObject', 'CryptoMaterial'  # MoonRay keeps one id per render: the first of them only
CRYPTO_LAYERS = 3
CRYPTO_ID = 'cryptomatte_id'  # the geometry's attribute with it


def cryptomatte(aovs):
    """The Cryptomatte to render, or None."""
    return next((a for a in aovs if a in CRYPTOMATTES), None)


def outputs(aovs, groups=(), names=()):
    """(the .rdla text, what finish() needs) of an image aovs.exr. groups: the light groups. names: of all that the
    Cryptomatte can show."""
    kind = cryptomatte(aovs)
    passes = {**BEAUTY, **{CHANNELS.get(a, a): AOVS[a] for a in aovs if a in AOVS}}
    if LIGHT_GROUPS in aovs:
        passes.update({f'Combined_{g}': _lpe(f"C.*[<L.'{g}'><O.'{g}'>]") for g in groups})
    text, channels = '', []
    for name, (attributes, suffixes) in passes.items():
        text += _output(name or 'beauty', 'aovs.exr', attributes + (f', ["channel_name"] = "{name}"' if name else ''))
        channels += [f'{name}.{s}' if name else s for s in suffixes] or [name]
    if kind:
        text += _output(kind, 'aovs.exr', f'["result"] = "cryptomatte", ["cryptomatte_depth"] = {2 * CRYPTO_LAYERS}')
        # Without an output of the id itself MoonRay doesn't look for it: all would be 0.
        text += _output(CRYPTO_ID, 'aovs.exr', f'["result"] = "primitive attribute", ["primitive_attribute"] = '
                                               f'"{CRYPTO_ID}", ["channel_name"] = "{CRYPTO_ID}"')
        channels += [f'{kind}{i:02d}.{c}=Cryptomatte{i:02d}.{c}' for i in range(CRYPTO_LAYERS) for c in 'RGBA']
    return text, {'channels': ','.join(channels), 'header': _header(kind, names) if kind else {}}


def finish(oiiotool, image, denoised=False):
    """The command that makes finished.exr of aovs.exr, or None if that needs nothing. image: from outputs(). MoonRay
    names a Cryptomatte's channels Cryptomatte00.R, whichever it is, and writes no header for it. denoised: take the
    color from denoised.exr."""
    if not denoised and not image['header']:
        return None
    command = [oiiotool, '--evaloff', 'aovs.exr', '--ch', image['channels']]  # it would take the {} of names for its own
    if denoised:  # last, so that the header stays
        command[-1] = image['channels'].removeprefix('R,G,B,')
        command += ['denoised.exr', '--ch', 'R,G,B', '--chappend']
    for name, value in image['header'].items():
        command += ['--sattrib', name, value]
    return [*command, '--nosoftwareattrib', '-d', 'float', '-o', 'finished.exr']


def denoiser_outputs():
    return ''.join(_output(name, name + '.exr', attributes) for name, attributes in DENOISER.items())


def _output(name, file, attributes):
    return (f'RenderOutput("maya_{name}") {{\n    ["file_name"] = "{file}", ["channel_format"] = "float", '
            f'{attributes},\n}}\n')


def _header(kind, names):
    """What Cryptomatte's readers need to find its channels, and the names behind the ids."""
    prefix = f'cryptomatte/{mmh3(kind):08x}'[:len('cryptomatte/') + 7]
    header = {f'{prefix}/name': kind, f'{prefix}/hash': 'MurmurHash3_32', f'{prefix}/conversion': 'uint32_to_float32'}
    manifest = json.dumps({n: f'{mmh3(n):08x}' for n in sorted(set(names))}, separators=(',', ':'))
    # shortcut: a Windows command line ends at 32767 characters, so scenes of 700 objects or so get no names in the file
    # (the mattes work); write the header without oiiotool when someone needs them.
    if len(manifest) + manifest.count('"') < 25000:
        header[f'{prefix}/manifest'] = manifest
    return header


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
