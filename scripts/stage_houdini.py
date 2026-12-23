#!/usr/bin/env python3
"""Stage the Houdini side of the MoonRay plugin into install/houdini/plugin/houdini.

moonray_dcc_plugins can't be checked out on Windows: its HDA file names contain '::'
(e.g. 'Vop::DW_MOONRAY::AttributeMap::1.hda'), which Windows forbids. Houdini reads the node
type from inside the HDA, so the files are exported straight from git objects with '::' -> '_'.
pythonrc.py is skipped: it only existed to fake a renderer folder before the delegate was available.

Whatever is in dcc/houdini goes on top, under the same relative path: render settings, LOPs, tools, UsdRenderers.json.
Run this after installing the delegate, whose build writes some of the same files.

Usage: stage_houdini.py [--src <openmoonray>] [--dst <install/houdini/plugin/houdini>]
"""
import argparse
import os
import shutil
import subprocess

import houdini_vops

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OVERLAY = os.path.join(ROOT, 'dcc', 'houdini')


def fix_hda(data):
    """Upstream's HDAs are marked as networks. Houdini 22 gives a network's node the outputs of its contents (none), not
    those of its dialog script, so 120 of the 126 shaders couldn't be connected. The flag is in the library's index, just
    before the operator's own sections. Also make the materials surface shaders: their material flag is on then."""
    end = data.index(b'INDX', data.index(b'INDEX_SECTION'))
    if data[end - 7:end] == b'\x01' + bytes(6):
        data = data[:end - 7] + b'\0' + data[end - 6:]
    if b'\n    output\tsurface\t' in data:
        data = data.replace(b'\n    shadertype\tgeneric\n', b'\n    shadertype\tsurface\n', 1)  # as long: the index holds
    return data


def overlay(dst):
    """Copy our own files (dcc/houdini) over upstream's. An HDA can be a folder of text files, and replaces what was there."""
    for folder, folders, names in os.walk(OVERLAY):
        folders[:] = [f for f in folders if f != '__pycache__']
        target = os.path.join(dst, os.path.relpath(folder, OVERLAY))
        if folder.endswith('.hda') and os.path.isdir(target):
            shutil.rmtree(target)
        elif os.path.isfile(target):
            os.remove(target)
        os.makedirs(target, exist_ok=True)
        shutil.rmtree(os.path.join(target, '__pycache__'), ignore_errors=True)  # or package.py would ship it
        for name in names:
            out = os.path.join(target, name)
            if os.path.isdir(out):
                shutil.rmtree(out)
            shutil.copy2(os.path.join(folder, name), out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--src', default=os.path.join(ROOT, 'src', 'openmoonray'))
    ap.add_argument('--dst', default=os.path.join(ROOT, 'install', 'houdini', 'plugin', 'houdini'))
    args = ap.parse_args()

    repo = os.path.join(args.src, 'moonray', 'moonray_dcc_plugins')
    names = subprocess.check_output(['git', '-C', repo, 'ls-tree', '-r', '--name-only', 'HEAD', 'houdini'],
                                    text=True).splitlines()
    count = 0
    for name in names:
        rel = name[len('houdini/'):]
        if not (rel.startswith('otls/') or rel.startswith('soho/') or rel == 'moonray_nodes.json'):
            continue
        out = os.path.join(args.dst, *rel.replace('::', '_').split('/'))
        os.makedirs(os.path.dirname(out), exist_ok=True)
        data = subprocess.check_output(['git', '-C', repo, 'show', f'HEAD:{name}'])
        if out.endswith('.hda'):
            data = houdini_vops.rebuild(fix_hda(data))
        with open(out, 'wb') as f:
            f.write(data)
        count += 1

    overlay(args.dst)
    print(f'staged {count} files of moonray_dcc_plugins and {os.path.relpath(OVERLAY, ROOT)} into {args.dst}')


if __name__ == '__main__':
    main()
