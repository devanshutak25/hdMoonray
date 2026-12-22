# The channels of Maya's images (dcc/maya/scripts/moonray_outputs.py) without Maya; the passes and Cryptomatte ids are
# those of the Blender extension:
#   python tests/test_maya_outputs.py
import json
import re

import plain_maya  # the path of dcc/maya/scripts
from plain import load

import moonray_outputs as outputs

passes, = load('passes')
assert plain_maya
aovs = {name: attributes for name, (attributes, _) in outputs.AOVS.items() if name not in outputs.CHANNELS}
blender = {name: aov for _, name, aov, *_, heading in passes.BUILTIN_PASSES if heading != 'Data'}
assert aovs.keys() == blender.keys()
for name, aov in blender.items():
    kind, _, value = aov.partition(':')
    result, key = {'lpe': ('light aov', 'lpe'), 'shader': ('material aov', 'material_aov')}[kind]
    assert aovs[name] == f'["result"] = "{result}", ["{key}"] = "{value}"', name
for name in ('left', 'pSphere1', 'ns:a|b', 'x' * 9):
    assert outputs.mmh3(name) == passes.mmh3(name) and outputs.crypto_id(name) == passes.crypto_id(name)


def render_outputs(text):
    """{channel name: attributes} of the RenderOutputs."""
    found = {}
    for body in re.findall(r'^RenderOutput\("[^"]*"\) \{\n(.*?)\n\}', text, re.M | re.S):
        attributes = dict(re.findall(r'\["(\w+)"\] = (".*?"|\d+)', body))
        assert attributes['file_name'] == '"aovs.exr"' and attributes['channel_format'] == '"float"'
        found[attributes.get('channel_name', '""').strip('"')] = attributes
    return found


# --- an image without Cryptomatte needs nothing afterwards ---
text, image = outputs.outputs(['depth', 'normal'])
assert render_outputs(text).keys() == {'', 'A', 'Z', 'N'}
assert image == {'channels': 'R,G,B,A,Z,N.X,N.Y,N.Z', 'header': {}} and outputs.finish('oiiotool', image) is None

# --- light groups like Blender's ---
text, image = outputs.outputs([outputs.LIGHT_GROUPS], ['fill', 'key'])
assert render_outputs(text)['Combined_key']['lpe'] == json.dumps(passes._lpe_label('key')[len('lpe:'):])
assert image['channels'].endswith('Combined_fill.R,Combined_fill.G,Combined_fill.B,'
                                  'Combined_key.R,Combined_key.G,Combined_key.B')

# --- Cryptomatte: one, its channels renamed, with the header its readers need ---
text, image = outputs.outputs(['CryptoMaterial', 'CryptoObject'], names=['b', 'a', 'a'])
assert '"cryptomatte"' in text and f'"{outputs.CRYPTO_ID}"' in text
assert 'CryptoMaterial02.A=Cryptomatte02.A' in image['channels'] and 'CryptoObject' not in image['channels']
key = f"cryptomatte/{passes.mmh3('CryptoMaterial'):08x}"[:19]
assert image['header'][f'{key}/name'] == 'CryptoMaterial'
assert json.loads(image['header'][f'{key}/manifest']) == {n: f'{passes.mmh3(n):08x}' for n in 'ab'}
command = outputs.finish('oiiotool', image)
assert command[:5] == ['oiiotool', '--evaloff', 'aovs.exr', '--ch', image['channels']]
assert command[command.index(f'{key}/name') - 1:][:3] == ['--sattrib', f'{key}/name', 'CryptoMaterial']
_, large = outputs.outputs(['CryptoObject'], names=[f'object_{i}' for i in range(5000)])
assert not any('manifest' in k for k in large['header'])  # too long for a command line

# --- denoised: the color from the other file ---
command = outputs.finish('oiiotool', {'channels': 'R,G,B,A,Z', 'header': {}}, denoised=True)
assert command[2:9] == ['aovs.exr', '--ch', 'A,Z', 'denoised.exr', '--ch', 'R,G,B', '--chappend']

print('MAYA_OUTPUTS_OK')
