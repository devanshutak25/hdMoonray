# scripts/package.py and runtime_layout.py: one version, one layout, and no DLL without a licence or an origin:
#   python tests/test_package.py
import json
import re
import sys
import tempfile
from pathlib import Path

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

# DLLs are followed through each other; one that nobody provides stops the packaging.
imports = {'a.dll': {'b.dll', 'kernel32.dll', 'usd_tf.dll'}, 'b.dll': {'a.dll', 'c.dll'}, 'c.dll': set()}
package.dependents = lambda path: imports[path]
idx, outside = {n: n for n in imports}, f"{package.SYSTEM}|{package.HOST['maya']}"
assert package.closure(['a.dll'], idx, outside).keys() == imports.keys()
del idx['c.dll']
assert 'c.dll (for b.dll)' in stops(package.closure, ['a.dll'], idx, outside)

with tempfile.TemporaryDirectory() as tmp:
    ours, share = Path(tmp, 'ours'), Path(tmp, 'vcpkg')
    package.VCPKG, package.COMPILED_IN = share, ()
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
print('PACKAGE_OK')
