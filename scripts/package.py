r"""Zip self-contained Blender, Houdini and Maya builds of the MoonRay plugin.

Each zip carries the delegate, MoonRay core (bin, rdl2dso, coredata, shaders) and only the vcpkg/OIDN DLLs those
binaries import, with relative paths instead of this machine's build paths, and the licence texts of all of them. Stops
if a piece is missing. Scripts and Houdini's node files come from the sources, not from the install folder.

Run from a shell with the MSVC environment (dumpbin), after scripts\build_release.ps1:
  . scripts\env.ps1; python scripts\package.py [blender houdini maya] --install build\v1_final [--out build\dist]

Without --install it takes the development builds in install. Stops if a delegate is older than the newest commit of its
sources.

Writes moonray_<host>_<version>.zip. Blender: Preferences > Get Extensions > Install from Disk. Houdini and Maya: unzip
into the packages or modules folder, see README.txt inside. Test them with tests\package_check.py.
"""
import argparse
import functools
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

from runtime_layout import OIDN, ROOT, VCPKG, layout, maya_module, packaged, version

# Loaded at runtime by name, so no import table points at them.
OIDN_DEVICES = ['OpenImageDenoise_device_cpu.dll', 'OpenImageDenoise_device_cuda.dll']
# DLLs the zips leave to Windows, the Visual C++ runtime (every host has it), the NVIDIA driver and the host.
SYSTEM = (r'api-ms-win-.*|(advapi32|bcrypt|cfgmgr32|crypt32|dbgeng|gdi32|kernel32|shell32|user32|ws2_32|'
          r'msvcp140|vcruntime140|vcruntime140_1|nvcuda)\.dll')
HOST = {'blender': r'(usd_ms|python313)\.dll', 'houdini': r'(libpxr_\w+|python313)\.dll',
        'maya': r'(usd_\w+|python311)\.dll'}
# Houdini's own libraries, among them its OpenVDB, for the DLL that reads its volumes (plugin/houdini_fields). That one
# must not find ours, which have other names and another build of OpenVDB.
HOUDINI_FIELDS = r'(lib(ce|geo|gt|gu|ut)|openvdb_sesi)\.dll'
# vcpkg packages compiled into the DLLs: static libraries and headers whose licences ask for a notice in binaries.
COMPILED_IN = ('minizip-ng', 'opensubdiv', 'pystring', 'random123', 'robin-map')

README = {
    'houdini': r"""MoonRay {version} for Houdini 22.0 (Windows)

1. Unzip into %USERPROFILE%\Documents\houdini22.0\packages, so that moonray.json and the
   folder moonray_houdini are in it.
2. Start Houdini, go to Solaris, and pick "Moonray" in the viewport renderer menu or a USD Render ROP.

Any other folder of HOUDINI_PACKAGE_DIR works too. Other Houdini versions ignore the package.
""",
    'maya': r"""MoonRay {version} for Maya 2026 (Windows): final frames

1. Unzip into %USERPROFILE%\Documents\maya\2026\modules (create the folder if it doesn't exist), so that moonray.mod and
   the folder moonray_maya are in it. Any other folder of MAYA_MODULE_PATH works too.
2. Start Maya, load moonrayForMaya in the Plug-in Manager and tick "Auto load".
3. Pick Render Settings > Render Using > MoonRay.

Needs MayaUSD with USD {usd_version}, such as MayaUSD 0.34.5. Maya itself can run on another of its USD versions.
"""}


def lib_index(dirs):
    idx = {}
    for d in dirs:
        for f in os.listdir(d):
            if f.lower().endswith('.dll'):
                idx.setdefault(f.lower(), os.path.join(d, f))
    return idx


@functools.cache  # the zips share most files
def dependents(path):
    # Not dll_clash_check.imports: that drops DLLs imported only by ordinal (jpeg62, libexpat).
    out = subprocess.run(['dumpbin', '/nologo', '/dependents', path], capture_output=True, text=True, check=True).stdout
    return {m.lower() for m in re.findall(r'^\s+(\S+\.(?:dll|so))\s*$', out, re.M | re.I)}


def closure(seeds, idx, outside):
    """The DLLs of idx that the seed binaries need, directly or indirectly. Any other must match outside."""
    need, todo, missing = {}, list(seeds), set()
    while todo:
        path = todo.pop()
        for dep in dependents(path):
            if dep in idx:
                if dep not in need:
                    need[dep] = idx[dep]
                    todo.append(idx[dep])
            elif not re.fullmatch(outside, dep):
                missing.add(f'{dep} (for {os.path.basename(path)})')
    if missing:
        raise SystemExit(f"Not found, and not the host's or the system's: {', '.join(sorted(missing))}")
    return need


def vcpkg_owners():
    """{DLL in lower case: vcpkg package}"""
    owners = {}
    for listing in (VCPKG.parent / 'vcpkg/info').glob('*.list'):
        for dll in re.findall(r'^x64-windows/bin/(.+\.dll)$', listing.read_text(), re.M | re.I):
            owners[dll.lower()] = listing.name.split('_')[0]
    return owners


def licenses(files, ours, owners):
    """{name in the licenses folder: text file} for the DLLs in files. ours: the folders of MoonRay's own."""
    omr = ROOT / 'src/openmoonray'
    texts = {'openmoonray.txt': omr / 'LICENSE', 'openmoonray-third-party.md': omr / 'THIRD-PARTY.md'}
    packages, unknown = set(COMPILED_IN), []
    for path in map(Path, files):
        if OIDN in path.parents:
            texts.update({f'oidn-{t.name}': t for t in (OIDN / 'doc').glob('*.txt')})
            texts['oidn-LICENSE.txt'] = OIDN / 'doc/LICENSE.txt'
        elif VCPKG in path.parents and path.name.lower() in owners:
            packages.add(owners[path.name.lower()])
        elif not any(Path(d) in path.parents for d in ours):
            unknown.append(path.name)
    texts.update({f'{p}.txt': VCPKG / 'share' / p / 'copyright' for p in packages})
    unknown += [str(t) for t in texts.values() if not t.is_file() or not t.stat().st_size]
    if unknown:
        raise SystemExit(f"No licence text for: {', '.join(sorted(unknown))}")
    return texts


def check_age(dlls, repository):
    """Stops if a DLL is older than the newest commit of its sources."""
    committed = int(subprocess.check_output(['git', '-C', repository, 'log', '-1', '--format=%ct'], text=True))
    if old := [str(d) for d in dlls if d.stat().st_mtime < committed]:
        raise SystemExit(f"Older than the newest commit in {repository}: {', '.join(old)}. Build them again "
                         "(scripts/build_release.ps1)")


def stage(dcc, dst, install, core):
    """Copy delegate + core into dst (packaged() in runtime_layout.py), with their licences."""
    src = install / dcc
    check_age([src / 'bin/hydramoonray.dll', *(src / 'plugin').rglob('*.dll')],
              ROOT / 'src/openmoonray/moonray/hydra/hdMoonray')
    fields = src / 'plugin/houdini_fields/hdMoonrayHoudiniFields.dll'
    if fields.is_file() != (dcc == 'houdini'):
        raise SystemExit(f"{fields} {'is missing' if dcc == 'houdini' else 'is for Houdini only'}")
    if dcc == 'houdini':
        closure([str(fields)], {}, f'{SYSTEM}|{HOUDINI_FIELDS}')
    shutil.copytree(src / 'plugin', dst / 'plugin')
    for d in ('rdl2dso', 'coredata', 'shaders'):
        shutil.copytree(core / d, dst / d)
    # Without it MoonRay renders on the CPU: nobody would see an error.
    ptx = dst / 'shaders/OptixGPUPrograms.ptx'
    if not ptx.exists():
        raise SystemExit(f'{ptx} is missing: see the steps at the top of package.py')
    idx = lib_index(layout(src, core)['dll_dirs'])
    loaded = [src / 'bin/hydramoonray.dll', *(idx[d.lower()] for d in OIDN_DEVICES)]
    if dcc == 'maya':
        loaded += [core / 'bin/moonray.exe', core / 'bin/denoise.exe']
    seeds = [*loaded, *(src / 'plugin').glob('*.dll'), *(core / 'rdl2dso').glob('*.so')]
    files = {Path(p) for p in (*loaded, *closure(map(str, seeds), idx, f'{SYSTEM}|{HOST[dcc]}').values())}
    (dst / 'bin').mkdir()
    for path in files:
        shutil.copy2(path, dst / 'bin')
    for name in ('LICENSE', 'NOTICE'):
        shutil.copy2(ROOT / name, dst)
    (dst / 'licenses').mkdir()
    texts = licenses(files, (src, core), vcpkg_owners())
    for name, path in texts.items():
        shutil.copy2(path, dst / 'licenses' / name)
    print(f'{dcc}: {len(files)} files in bin, {len(texts)} licence texts')


def write_json(path, data):
    path.write_text(json.dumps(data, indent=4))


def zip_dir(src, zpath):
    with zipfile.ZipFile(zpath, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for base, _, files in os.walk(src):
            for f in files:
                p = os.path.join(base, f)
                z.write(p, os.path.relpath(p, src))
    print(f'{zpath}: {os.path.getsize(zpath) / 2**20:.0f} MB')


def blender(work, install, core):
    # Everything inside the extension, so "Install from Disk" works as is. paths.json is relative to it.
    shutil.copytree(ROOT / 'dcc/blender/moonray_hydra', work, ignore=shutil.ignore_patterns('__pycache__', 'paths.json'))
    stage('blender', work, install, core)
    write_json(work / 'paths.json', packaged())


def houdini(work, install, core):
    root = work / 'moonray_houdini'
    root.mkdir()
    stage('houdini', root, install, core)
    subprocess.run([sys.executable, ROOT / 'scripts/stage_houdini.py', '--dst', root / 'plugin/houdini'], check=True)
    paths = packaged('$MOONRAY_ROOT')
    write_json(work / 'moonray.json', {
        'enable': "houdini_version >= '22.0' and houdini_version < '22.1'", 'load_package_once': True, 'env': [
            {'MOONRAY_ROOT': '$HOUDINI_PACKAGE_PATH/moonray_houdini'},
            {'PATH': {'value': paths['dll_dirs'], 'method': 'append'}},
            {'PXR_PLUGINPATH_NAME': {'value': paths['plugin_dir'], 'method': 'prepend'}},
            {'RDL2_DSO_PATH': paths['rdl2_dso_path']},
            {'MOONRAY_CLASS_PATH': paths['class_path']}],
        'hpath': '$MOONRAY_ROOT/plugin/houdini'})
    (root / 'README.txt').write_text(README['houdini'].format(version=version()))


def maya(work, install, core):
    root = work / 'moonray_maya'
    for d in ('plug-ins', 'scripts', 'renderDesc'):
        shutil.copytree(ROOT / 'dcc/maya' / d, root / d, ignore=shutil.ignore_patterns('__pycache__', 'paths.json'))
    stage('maya', root, install, core)
    built = json.loads((install / 'maya/scripts/paths.json').read_text())
    write_json(root / 'scripts/paths.json', {**packaged('..'), 'moonray': '../bin/moonray.exe',
                                             'usd_version': built['usd_version'], 'version': version()})
    (work / 'moonray.mod').write_text(maya_module('moonray_maya'))
    (root / 'README.txt').write_text(README['maya'].format(version=version(), usd_version=built['usd_version']))


def main():
    hosts = {'blender': blender, 'houdini': houdini, 'maya': maya}
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('hosts', nargs='*', metavar='host', help='blender, houdini, maya (default: all)')
    ap.add_argument('--out', type=Path, default=ROOT / 'build/dist')
    ap.add_argument('--install', type=Path, default=ROOT / 'install', help='the prefix with the installed delegates and MoonRay core (default install)')
    ap.add_argument('--core', type=Path, help='another MoonRay core than the one in --install')
    args = ap.parse_args()
    if unknown := set(args.hosts) - set(hosts):
        ap.error(f"unknown host {', '.join(sorted(unknown))}")
    install, core = args.install.resolve(), (args.core or args.install / 'core').resolve()
    for host in args.hosts or hosts:
        # Only what this script made: --out may hold other things.
        work = args.out.resolve() / 'stage' / ('moonray_hydra' if host == 'blender' else host)
        if work.exists():
            shutil.rmtree(work)
        work.parent.mkdir(parents=True, exist_ok=True)
        if host != 'blender':
            work.mkdir()
        hosts[host](work, install, core)
        zip_dir(work, args.out / f'moonray_{host}_{version()}.zip')


if __name__ == '__main__':
    main()
