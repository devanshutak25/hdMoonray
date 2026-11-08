#!/usr/bin/env python3
"""Stage the Houdini side of the MoonRay plugin into install/houdini/plugin/houdini.

moonray_dcc_plugins can't be checked out on Windows: its HDA file names contain '::'
(e.g. 'Vop::DW_MOONRAY::AttributeMap::1.hda'), which Windows forbids. Houdini reads the node
type from inside the HDA, so the files are exported straight from git objects with '::' -> '_'.
pythonrc.py is skipped: it only existed to fake a renderer folder before the delegate was available.

Usage: stage_houdini.py [--src <openmoonray>] [--dst <install/houdini/plugin/houdini>]
"""
import argparse
import os
import shutil
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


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
        with open(out, 'wb') as f:
            f.write(data)
        count += 1

    # Viewport parameters ship with hdMoonray itself; use the main plugin id's file (see hd_moonray_debug).
    hd_soho = os.path.join(args.src, 'moonray', 'hydra', 'hdMoonray', 'plugin', 'houdini', 'soho', 'parameters')
    shutil.copy2(os.path.join(hd_soho, 'HdMoonrayRendererPlugin_Viewport.ds'),
                 os.path.join(args.dst, 'soho', 'parameters'))
    print(f'staged {count + 1} files into {args.dst}')


if __name__ == '__main__':
    main()
