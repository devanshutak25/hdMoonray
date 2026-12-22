r"""Zip self-contained Blender and Houdini builds of the MoonRay plugin for testers.

Each zip carries the delegate, MoonRay core (bin, rdl2dso, coredata, shaders) and only the vcpkg/OIDN DLLs those
binaries import, with relative paths instead of this machine's build paths. Stops if a piece is missing.

Run from a shell with the MSVC environment (dumpbin), after `ninja install` in build\core, hd-blender, hd-houdini
and scripts\stage_houdini.py:
  . scripts\env.ps1; python scripts\package.py [--out build\dist]

Writes moonray_blender_<version>.zip (Blender: Preferences > Get Extensions > Install from Disk) and
moonray_houdini_<version>.zip (unzip anywhere, see README.txt inside).
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import tomllib
import zipfile


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INSTALL = os.path.join(ROOT, 'install')
CORE = os.path.join(INSTALL, 'core')
# Same search order as the dev package files: MoonRay, then vcpkg, then OIDN.
LIB_DIRS = [os.path.join(CORE, 'bin'), os.path.join(ROOT, r'build\vcpkg_installed\x64-windows\bin'),
            os.path.join(ROOT, r'tools\oidn\bin')]
# Loaded at runtime by name, so no import table points at them.
OIDN_DEVICES = ['OpenImageDenoise_device_cpu.dll', 'OpenImageDenoise_device_cuda.dll']

HOUDINI_README = r"""MoonRay for Houdini 22.0 (Windows) - test build {version}

1. Unzip this folder anywhere, e.g. C:\moonray_houdini.
2. Copy moonray_houdini\packages\moonray.json to %USERPROFILE%\Documents\houdini22.0\packages\
   (create the packages folder if it doesn't exist).
3. Edit the copied moonray.json: set MOONRAY_ROOT to the folder from step 1, with forward slashes.
4. Start Houdini, go to Solaris, and pick "Moonray" in the viewport renderer menu or a USD Render ROP.
"""


def lib_index():
    idx = {}
    for d in LIB_DIRS:
        for f in os.listdir(d):
            if f.lower().endswith('.dll'):
                idx.setdefault(f.lower(), os.path.join(d, f))
    return idx


def dependents(path):
    # Not dll_clash_check.imports: that drops DLLs imported only by ordinal (jpeg62, libexpat).
    out = subprocess.run(['dumpbin', '/nologo', '/dependents', path], capture_output=True, text=True, check=True).stdout
    return {m.lower() for m in re.findall(r'^\s+(\S+\.dll)\s*$', out, re.M | re.I)}


def closure(seeds, idx):
    """DLLs from LIB_DIRS that the seed binaries need, directly or indirectly. Host/system DLLs aren't in idx."""
    need, todo = {}, list(seeds)
    while todo:
        for dep in dependents(todo.pop()):
            if dep in idx and dep not in need:
                need[dep] = idx[dep]
                todo.append(idx[dep])
    return need


def stage(dcc, dst, idx):
    """Copy delegate + core into dst as bin/, plugin/, rdl2dso/, coredata/, shaders/."""
    src = os.path.join(INSTALL, dcc)
    shutil.copytree(os.path.join(src, 'plugin'), os.path.join(dst, 'plugin'))
    for d in ('rdl2dso', 'coredata', 'shaders'):
        shutil.copytree(os.path.join(CORE, d), os.path.join(dst, d))
    # Without these MoonRay renders on the CPU, and Houdini has no MoonRay nodes: nobody would see an error.
    need = [os.path.join(dst, 'shaders', 'OptixGPUPrograms.ptx')]
    if dcc == 'houdini':
        need.append(os.path.join(dst, 'plugin', 'houdini', 'otls'))
    for path in need:
        if not os.path.exists(path):
            raise SystemExit(f'{path} is missing: see the steps at the top of package.py')
    bindir = os.path.join(dst, 'bin')
    os.makedirs(bindir)
    seeds = [os.path.join(src, 'bin', 'hydramoonray.dll')]
    seeds += [os.path.join(dst, 'plugin', f) for f in os.listdir(os.path.join(dst, 'plugin')) if f.endswith('.dll')]
    seeds += [os.path.join(dst, 'rdl2dso', f) for f in os.listdir(os.path.join(dst, 'rdl2dso'))]
    seeds += [idx[d.lower()] for d in OIDN_DEVICES]
    shutil.copy2(seeds[0], bindir)
    files = closure(seeds, idx)
    files.update({d.lower(): idx[d.lower()] for d in OIDN_DEVICES})
    for path in files.values():
        shutil.copy2(path, bindir)
    print(f'{dcc}: {len(files) + 1} DLLs in bin')


def zip_dir(src, zpath, prefix=''):
    with zipfile.ZipFile(zpath, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for base, _, files in os.walk(src):
            for f in files:
                p = os.path.join(base, f)
                z.write(p, os.path.join(prefix, os.path.relpath(p, src)))
    print(f'{zpath}: {os.path.getsize(zpath) / 2**20:.0f} MB')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', default=os.path.join(ROOT, 'build', 'dist'))
    args = ap.parse_args()
    ext_src = os.path.join(INSTALL, 'blender', 'addon', 'moonray_hydra')
    with open(os.path.join(ext_src, 'blender_manifest.toml'), 'rb') as f:
        version = tomllib.load(f)['version']
    work = os.path.join(args.out, 'stage')
    if os.path.exists(work):  # only what this script made: --out may hold other things
        shutil.rmtree(work)
    idx = lib_index()

    # Blender: everything inside the extension, so "Install from Disk" works as is. paths.json is relative to it.
    ext = os.path.join(work, 'moonray_hydra')
    shutil.copytree(ext_src, ext, ignore=shutil.ignore_patterns('__pycache__', 'paths.json'))
    stage('blender', ext, idx)
    with open(os.path.join(ext, 'paths.json'), 'w') as f:
        json.dump({'dll_dirs': ['bin'], 'plugin_dir': 'plugin/pxr', 'rdl2_dso_path': 'rdl2dso',
                   'class_path': 'coredata'}, f, indent=4)
    zip_dir(ext, os.path.join(args.out, f'moonray_blender_{version}.zip'))

    # Houdini: a folder plus a package file whose one absolute path the tester sets.
    hou = os.path.join(work, 'moonray_houdini')
    stage('houdini', hou, idx)
    os.makedirs(os.path.join(hou, 'packages'))
    pkg = {'enable': True, 'load_package_once': True, 'env': [
        {'MOONRAY_ROOT': 'C:/moonray_houdini'},
        {'PATH': {'value': ['$MOONRAY_ROOT/bin'], 'method': 'append'}},
        {'PXR_PLUGINPATH_NAME': {'value': '$MOONRAY_ROOT/plugin/pxr', 'method': 'prepend'}},
        {'RDL2_DSO_PATH': '$MOONRAY_ROOT/rdl2dso'},
        {'MOONRAY_CLASS_PATH': '$MOONRAY_ROOT/coredata'}],
        'path': '$MOONRAY_ROOT/plugin/houdini'}
    with open(os.path.join(hou, 'packages', 'moonray.json'), 'w') as f:
        json.dump(pkg, f, indent=4)
    with open(os.path.join(hou, 'README.txt'), 'w') as f:
        f.write(HOUDINI_README.format(version=version))
    zip_dir(hou, os.path.join(args.out, f'moonray_houdini_{version}.zip'), 'moonray_houdini')


if __name__ == '__main__':
    main()
