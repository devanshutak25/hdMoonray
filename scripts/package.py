r"""Zip self-contained Blender, Houdini and Maya builds of the MoonRay plugin.

Each zip carries the delegate, MoonRay core (bin, rdl2dso, coredata, shaders) and only the vcpkg/OIDN DLLs those
binaries import, with relative paths instead of this machine's build paths, and the licence texts of all of them. Stops
if a piece is missing. Scripts and Houdini's node files come from the sources, not from the install folder.

Run from a shell with the MSVC environment (dumpbin), after scripts\build_release.ps1:
  . scripts\env.ps1; python scripts\package.py [blender houdini maya] --install build\v1_final [--out build\dist]

Without --install it takes the development builds in install. Stops if a delegate is older than the newest commit of its
sources.

Writes moonray_<host>_<version>.zip and SHA256SUMS.txt. Blender: Preferences > Get Extensions > Install from Disk. Houdini and Maya: unzip
into the packages or modules folder, see README.txt inside. Test them with tests\package_check.py.
"""
import argparse
import functools
import hashlib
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
# The same for what isn't from vcpkg: {name in the licenses folder: text file}. cudart_static is in rendering_rt.dll and
# denoiser.dll, parts of OptiX' headers there and in OptixGPUPrograms.ptx, ISPC's standard library in most DLLs.
CUDA = Path('C:/Program Files/NVIDIA GPU Computing Toolkit/CUDA/v12.8')  # as in scripts/CMakeUserPresets.json
OPTIX = ROOT / 'tools/optix-8.0.0'
TOOL_TEXTS = {'nvidia-cuda-EULA.txt': CUDA / 'EULA.txt', 'nvidia-optix-LICENSE.txt': OPTIX / 'LICENSE.txt',
              'nvidia-optix-headers-BSD.txt': OPTIX / 'include/optix_function_table_definition.h',
              'ispc-LICENSE.txt': ROOT / 'tools/ispc/LICENSE.txt',
              'ispc-third-party-programs.txt': ROOT / 'tools/ispc/third-party-programs.txt'}
# libcrypto looks for openssl.cnf and engines in the folder it was built for. Where any user can make that folder, that lets
# them run code in others' programs. Only administrators can write to this one.
OPENSSL_BUILT = re.compile(rb'[A-Za-z]:[^\0"]*?openssl_x64-windows')
OPENSSL_FOLDER = rb'C:\Program Files\Common Files\SSL'

REQUIREMENTS = r"""
Needs Windows 11, a processor with AVX2 and the Visual C++ runtime: https://aka.ms/vs/17/release/vc_redist.x64.exe

To uninstall, close the program and delete what you unzipped. Manual, known issues, problem reports:
https://github.com/devanshutak25/hdMoonray

This is an unofficial port of OpenMoonRay, not affiliated with DreamWorks Animation. Licences: LICENSE, NOTICE and the
folder licenses.
"""
README = {
    'houdini': r"""MoonRay {version} for Houdini 22.0 (Windows)

1. Unzip into %USERPROFILE%\Documents\houdini22.0\packages, so that moonray.json and the
   folder moonray_houdini are in it.
2. Start Houdini, go to Solaris, and pick "MoonRay" in the viewport renderer menu or a USD Render ROP.

Any other folder of HOUDINI_PACKAGE_DIR works too. Other Houdini versions ignore the package.

GPU rendering needs an NVIDIA RTX GPU with driver 570 or newer. Without one, MoonRay renders on the CPU.
""" + REQUIREMENTS,
    'maya': r"""MoonRay {version} for Maya 2026 (Windows): final frames

1. Unzip into %USERPROFILE%\Documents\maya\2026\modules (create the folder if it doesn't exist), so that moonray.mod and
   the folder moonray_maya are in it. Any other folder of MAYA_MODULE_PATH works too.
2. Start Maya, load moonrayForMaya in the Plug-in Manager and tick "Auto load".
3. Pick Render Settings > Render Using > MoonRay.

Needs MayaUSD with USD {usd_version}, such as MayaUSD 0.34.5. Maya itself can run on another of its USD versions.
""" + REQUIREMENTS}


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
    texts = {'openmoonray.txt': omr / 'LICENSE', 'openmoonray-third-party.md': omr / 'THIRD-PARTY.md', **TOOL_TEXTS}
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


def move_openssl(data):
    """libcrypto with OPENSSL_FOLDER instead of the folder it was built for, padded to the same length with "\\."."""
    def padded(match):
        room = len(match[0]) - len(OPENSSL_FOLDER)
        if room < 0:
            raise SystemExit(f'No room for {OPENSSL_FOLDER} in {match[0]}: use a longer path for the checkout')
        return OPENSSL_FOLDER + b'\\' * (room % 2) + b'\\.' * (room // 2)

    return OPENSSL_BUILT.sub(padded, data)


def check_private(folder, home=Path.home()):
    """Stops if a file holds the path of this user's folder."""
    path = re.compile(re.escape(home.as_posix()).replace('/', r'[\\/]+').encode(), re.I)
    if found := [str(p.relative_to(folder)) for p in folder.rglob('*') if p.is_file() and path.search(p.read_bytes())]:
        raise SystemExit(f"The path of your user folder is in: {', '.join(found)}")


def write_sums(folder):
    """SHA256SUMS.txt for this version's zips in folder, also those of earlier runs."""
    lines = []
    for zipped in sorted(folder.glob(f'moonray_*_{version()}.zip')):
        with open(zipped, 'rb') as f:
            lines.append(f'{hashlib.file_digest(f, "sha256").hexdigest()}  {zipped.name}\n')
    (folder / 'SHA256SUMS.txt').write_text(''.join(lines), newline='\n')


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
    # Every delegate build installs Houdini's panels.
    shutil.copytree(src / 'plugin', dst / 'plugin', ignore=None if dcc == 'houdini' else shutil.ignore_patterns('houdini'))
    for d in ('rdl2dso', 'coredata', 'shaders'):
        # The .proxy files are for scene_rdl2's command-line tools, which the zips don't have.
        shutil.copytree(core / d, dst / d, ignore=shutil.ignore_patterns('*.proxy'))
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
    crypto = dst / 'bin/libcrypto-3-x64.dll'
    crypto.write_bytes(move_openssl(crypto.read_bytes()))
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
        check_private(work)
        zip_dir(work, args.out / f'moonray_{host}_{version()}.zip')
    write_sums(args.out)


if __name__ == '__main__':
    main()
