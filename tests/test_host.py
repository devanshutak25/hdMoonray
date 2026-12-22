# Host settings (dcc/blender/moonray_hydra/host.py) without Blender: addresses, encoding, labels, resets.
#   python tests/test_host.py
import json
import sys
from types import SimpleNamespace as NS

from plain import Block, load

host, = load('host')
assert 'bpy' not in sys.modules


def frame(*parts, instances=(), engine=None):
    """The settings an engine (default: a new one) sends for a frame."""
    instances = [NS(is_instance=True, instance_object=ob, object=NS(data=data)) for ob, data in instances]
    return (engine or host.Host()).settings(NS(object_instances=[NS(is_instance=False), *instances]), *parts)


def sent(*parts, **kw):
    """The same without what is always sent, JSON decoded."""
    always = frame()
    return {k: json.loads(v) if str(v)[:1] == '{' else v for k, v in frame(*parts, **kw).items() if k not in always}


ob, lamp, red = Block('Ob', 0xA, data='mesh'), Block('Lamp', 0xB, data='lamp'), Block('Red', 0xC, 'MATERIAL')
OB, LAMP, RED = 'O_000000000000000A', 'O_000000000000000B', 'M_000000000000000C'

# --- addresses ---
assert host.address(ob) == f'/scene/{OB}' and host.address(red) == f'/scene/{RED}'
assert host.address(ob, 12) == f'/scene/{OB}/SM_0012' and host.address(host.WORLD) == '/scene/World'
geometry = {'object': {ob: {None: {'params': {}, 'xform1': [1]}, 0: {'arrays': {}}}}}
lights = {'light': {lamp: {'xform1': [2], 'lightLink': 'a'}, host.WORLD: None}, 'cryptomatte': {ob: 0.5, red: 0.25}}
plain = {f'moonray:object:/scene/{OB}': {'params': {}, 'xform1': [1]},
         f'moonray:object:/scene/{OB}/SM_0000': {'arrays': {}},
         f'moonray:light:/scene/{LAMP}': {'xform1': [2], 'lightLink': 'a'}, 'moonray:light:/scene/World': '',
         f'moonray:cryptomatte:/scene/{OB}': 0.5, f'moonray:cryptomatte:/scene/{RED}': 0.25}
assert sent(geometry, lights) == plain
# instanced prims as well; neither the prototype nor the instances of a light move with their source
prototypes = {f'moonray:object:/scene/Instancer/{OB}': {'params': {}},
              f'moonray:light:/scene/Instancer/{LAMP}': {'lightLink': 'a'},
              f'moonray:cryptomatte:/scene/Instancer/{OB}': 0.5}
submesh = {f'moonray:object:/scene/Instancer/{OB}/SM_0000': {'arrays': {}}}
same = [(ob, 'mesh'), (ob, 'mesh'), (lamp, 'lamp')]
assert sent(geometry, lights, instances=same) == {**plain, **prototypes, **submesh}
# instances with other geometry than the object's (geometry nodes) don't get the object's
assert sent(geometry, lights, instances=[(ob, 'mesh'), (ob, 'other'), (lamp, 'lamp')]) == {**plain, **prototypes}

# --- names and encoding; later parts win ---
assert sent({'render': {'rdlOutput': 'a.rdla', 'denoise': None, 'motionSteps': (-0.25, 0.25), 'opaqueBackground': True},
             'variable': {'pixel_samples': 4}}, {'render': {'opaqueBackground': False}}) == {
    'rdlOutput': 'a.rdla', 'moonray:denoise': '', 'moonray:motionSteps': '-0.25 0.25',
    'moonray:opaqueBackground': False, 'moonray:sceneVariable:pixel_samples': 4}
assert sent({'material': {red: None}}) == {f'moonray:material:/scene/{RED}': ''}
assert sent({'material': {red: {'surface': ob}}}) == {f'moonray:material:/scene/{RED}': ''}  # not JSON
camera = frame({'camera': {'fov': 90.0, 'xform1': [1.0, 0.5]}})  # every attribute, every time
assert camera['moonray:camera:fov'] == 90.0 and camera['moonray:camera:xform1'] == '1.0 0.5'
assert camera['moonray:camera:zoom'] == 1.0 and camera['moonray:camera:class'] == '' and camera.keys() == frame().keys()

# --- labels ---
networks = lambda: {'surface': {'nodes': [{'path': 'a'}, {'path': 'b'}]}}  # noqa: E731
labels = {'label': {red: 'key', host.WORLD: 'sky'}}
result = sent(labels, {'material': {red: networks()}, 'light': {host.WORLD: {'map': {}, 'params': {'intensity': 1}}}})
assert result[f'moonray:material:/scene/{RED}'] == {
    'surface': {'nodes': [{'path': 'a'}, {'path': 'b', 'params': {'label': 'key'}}]}}
assert result['moonray:light:/scene/World'] == {'map': {}, 'params': {'intensity': 1, 'label': 'sky'}}
for untranslated in (None, {'surface': {'nodes': []}}, {'volume': {'nodes': [{}]}}):  # nothing to label but the world
    result = sent({'material': {red: untranslated}, 'light': {host.WORLD: None}}, labels)
    assert result[f'moonray:material:/scene/{RED}'] == (untranslated or '')
    assert result['moonray:light:/scene/World'] == {'params': {'label': 'sky'}}

# --- AOVs ---
result = sent({'aov': {'Depth': 'cameraDepth', 'My Pass': 'lpe:C'}})
alias = result['aovToken:My Pass']
assert alias.isidentifier() and result == {'aovToken:Depth': 'cameraDepth', 'aovToken:My Pass': alias,
                                           f'moonray:aov:{alias}': 'lpe:C'}

# --- resets: once, to what hdMoonray takes as not set, only for what this engine sent ---
everything = (geometry, lights, {
    'material': {red: networks()}, 'render': {'rdlOutput': 'a.rdla', 'cryptomatteDepth': 6}, 'aov': {'P': 'lpe:C'},
    'variable': {'deep_id_attribute_names': 'cryptomatte_id'},
    'camera': {'class': 'BakeCamera', 'bakeGeometry': 'x', 'bias': 0.1, 'dof_aperture': 2.0, 'mb_shutter_open': 0.0,
               'mb_shutter_close': 0.5}})
engine = host.Host()
first = frame(*everything, instances=[(ob, 'mesh')], engine=engine)
assert first == frame(*everything, instances=[(ob, 'mesh')], engine=engine)  # nothing to put back
second = frame(engine=engine)
put_back = {k: v for k, v in second.items() if k not in frame()}
kept = {k for k in first if k.startswith(('aovToken:', 'moonray:aov:'))} | {
    'moonray:sceneVariable:deep_id_attribute_names', 'moonray:camera:bakeGeometry', 'moonray:camera:bias'}
world = 'moonray:light:/scene/World'  # was "" already
assert put_back.keys() == first.keys() - frame().keys() - kept - {world}
defaults = {'moonray:camera:dof_aperture': 8.0, 'moonray:camera:mb_shutter_open': -0.25,
            'moonray:camera:mb_shutter_close': 0.25}
assert put_back == {**dict.fromkeys(put_back, ''), **defaults} and second['moonray:camera:class'] == ''
assert frame(engine=engine) == frame() == frame(engine=host.Host())
# instances gone, their source stays; and back
frame(geometry, instances=[(ob, 'mesh')], engine=engine)
second = frame(geometry, engine=engine)
assert [k for k, v in second.items() if v == '' and ':object:' in k] == [
    k for k in second if '/scene/Instancer/' in k] and second[f'moonray:object:/scene/{OB}']
assert frame(geometry, engine=engine) == frame(geometry)

print('HOST_OK')
