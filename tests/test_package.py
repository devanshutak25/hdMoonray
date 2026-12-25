# scripts/package.py and runtime_layout.py: one version, one layout, and no DLL without a licence or an origin:
#   python tests/test_package.py
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
import package
from runtime_layout import OIDN, VCPKG, layout, maya_module, packaged, version

DCC = ROOT / 'dcc'


def stops(function, *args):
    try:
        function(*args)
    except SystemExit as e:
        return str(e)
    raise AssertionError(f'{function.__name__} did not stop')


# The version is in Blender's manifest only.
assert re.fullmatch(r'\d+\.\d+\.\d+', version())
assert f' moonray {version()} moonray_maya\n' in maya_module('moonray_maya')
for name in ('maya/moonray.mod.in', 'maya/paths.json.in', 'maya/plug-ins/moonrayForMaya.py'):
    assert not re.search(r'\d+\.\d+\.\d+', (DCC / name).read_text()), f'{name} has a version of its own'

# The CMake templates of a development build hold the same folders as layout().
values = {'CMAKE_INSTALL_PREFIX': 'D:/plugin', 'MOONRAY_CORE': 'D:/core', 'HDM_ROOT': ROOT.as_posix(),
          'VCPKG_INSTALLED_DIR': VCPKG.parent.as_posix(), 'VCPKG_TARGET_TRIPLET': VCPKG.name}
fill = lambda name: json.loads(re.sub('@([A-Z_]+)@', lambda m: values.get(m[1], ''), (DCC / name).read_text()))
expected = layout('D:/plugin', 'D:/core')
found = fill('maya/paths.json.in')
assert {k: found[k] for k in expected} == expected, found
# Blender loads its own OpenImageDenoise, whatever the PATH says.
blender = {**expected, 'dll_dirs': [d for d in expected['dll_dirs'] if d != (OIDN / 'bin').as_posix()]}
assert fill('blender/paths.json.in') == blender
env = {k: v for entry in fill('houdini_package/moonray.json.in')['env'] for k, v in entry.items()}
full = lambda p: p.replace('$MOONRAY_HOUDINI', 'D:/plugin').replace('$MOONRAY_CORE', 'D:/core')
assert {'dll_dirs': [full(p) for p in env['PATH']['value']], 'plugin_dir': full(env['PXR_PLUGINPATH_NAME']['value']),
        'rdl2_dso_path': full(env['RDL2_DSO_PATH']), 'class_path': full(env['MOONRAY_CLASS_PATH'])} == expected
assert packaged('..')['dll_dirs'] == ['../bin']

# The scripts are the working tree's, whatever is installed.
with tempfile.TemporaryDirectory() as tmp:
    install, commands = Path(tmp, 'install'), []
    for d in ('blender/addon/moonray_hydra', 'maya/plug-ins', 'maya/scripts', 'maya/renderDesc'):
        (install / d).mkdir(parents=True)
        (install / d / 'old.py').write_text('old')
    (install / 'maya/scripts/paths.json').write_text('{"usd_version": "0.25.5"}')
    originals = package.stage, package.subprocess
    package.stage = lambda *args: None
    package.subprocess = SimpleNamespace(run=lambda command, check: commands.append(list(map(str, command))))
    package.blender(Path(tmp, 'blender'), install, None)
    for host in (package.houdini, package.maya):
        work = Path(tmp, host.__name__)
        work.mkdir()
        host(work, install, None)
    package.stage, package.subprocess = originals
    names = lambda folder: {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob('*')
                            if p.is_file() and '__pycache__' not in p.parts and p.name != 'paths.json'}
    assert names(Path(tmp, 'blender')) == names(DCC / 'blender/moonray_hydra')
    for d in ('plug-ins', 'scripts', 'renderDesc'):
        assert names(Path(tmp, 'maya/moonray_maya', d)) == names(DCC / 'maya' / d)
    (_, script, _, folder), = commands
    assert script.endswith('stage_houdini.py') and Path(folder) == Path(tmp, 'houdini/moonray_houdini/plugin/houdini')

# DLLs are followed through each other; one that nobody provides stops the packaging.
imports = {'a.dll': {'b.dll', 'kernel32.dll', 'usd_tf.dll'}, 'b.dll': {'a.dll', 'c.dll'}, 'c.dll': set()}
package.dependents = lambda path: imports[path]
idx, outside = {n: n for n in imports}, f"{package.SYSTEM}|{package.HOST['maya']}"
assert package.closure(['a.dll'], idx, outside).keys() == imports.keys()
del idx['c.dll']
assert 'c.dll (for b.dll)' in stops(package.closure, ['a.dll'], idx, outside)

# Houdini's OpenVDB is only allowed to the DLL that reads its volumes; our DLLs aren't, to that one.
imports['fields.dll'] = {'openvdb_sesi.dll', 'libgu.dll'}
fields = f'{package.SYSTEM}|{package.HOUDINI_FIELDS}'
assert not package.closure(['fields.dll'], {}, fields)
assert 'openvdb_sesi.dll' in stops(package.closure, ['fields.dll'], idx, f"{package.SYSTEM}|{package.HOST['houdini']}")
imports['fields.dll'].add('openvdb_omr.dll')
assert 'openvdb_omr.dll' in stops(package.closure, ['fields.dll'], {}, fields)

# A delegate older than the newest commit of its sources stops it too.
with tempfile.TemporaryDirectory() as tmp:
    dll = Path(tmp, 'a.dll')
    dll.touch()
    package.check_age([dll], ROOT)
    os.utime(dll, (0, 0))
    assert 'a.dll' in stops(package.check_age, [dll], ROOT)

with tempfile.TemporaryDirectory() as tmp:
    ours, share = Path(tmp, 'ours'), Path(tmp, 'vcpkg')
    package.VCPKG, package.COMPILED_IN, package.TOOL_TEXTS = share, (), {}
    (share / 'share/known').mkdir(parents=True)
    (share / 'share/known/copyright').write_text('text')
    package.ROOT = Path(tmp)
    (Path(tmp) / 'src/openmoonray').mkdir(parents=True)
    for name in ('LICENSE', 'THIRD-PARTY.md'):
        (Path(tmp) / 'src/openmoonray' / name).write_text('text')
    owners = {'known.dll': 'known', 'bare.dll': 'bare'}
    dll = lambda name: share / 'bin' / name
    assert 'known.txt' in package.licenses([ours / 'bin/x.dll', dll('Known.dll')], [ours], owners)
    assert 'stranger.dll' in stops(package.licenses, [dll('stranger.dll')], [ours], owners)
    assert 'bare' in stops(package.licenses, [dll('bare.dll')], [ours], owners)

# libcrypto keeps its length, and finds nothing in the folder it was built for.
for built in (rb'D:\repo\tools\vcpkg\packages\openssl_x64-windows', rb'D:\repos\tools\vcpkg\packages\openssl_x64-windows'):
    dll = b'\0"' + built + b'"\0' + built + rb'\lib\engines-3' + b'\0'
    moved = package.move_openssl(dll)
    assert len(moved) == len(dll) and b'openssl_x64' not in moved
    folder = moved.split(b'\0')[2].decode()
    assert os.path.normpath(folder) == r'C:\Program Files\Common Files\SSL\lib\engines-3', folder
assert 'No room' in stops(package.move_openssl, rb'D:\openssl_x64-windows')

with tempfile.TemporaryDirectory() as tmp:
    folder = Path(tmp)
    (folder / 'a.json').write_text(r'{"path": "C:\\Users\\someone\\x"}')
    package.check_private(folder, Path('C:/Users/other'))
    assert 'a.json' in stops(package.check_private, folder, Path('C:/Users/someone'))
    (folder / f'moonray_maya_{version()}.zip').write_bytes(b'abc')
    (folder / 'moonray_maya_0.0.1.zip').write_bytes(b'old')
    package.write_sums(folder)
    assert (folder / 'SHA256SUMS.txt').read_text() == (
        f'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad  moonray_maya_{version()}.zip\n')
print('PACKAGE_OK')
