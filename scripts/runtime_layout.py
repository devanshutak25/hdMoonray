"""Where a MoonRay plug-in finds its runtime files. The CMake templates (dcc/*/*.json.in) hold the same for a build."""
import os
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VCPKG = ROOT / 'build/vcpkg_installed/x64-windows'
OIDN = ROOT / 'tools/oidn'


def layout(delegate, core, third_party=(VCPKG / 'bin', OIDN / 'bin')):
    """The runtime folders of a delegate and a MoonRay core install, with the keys of paths.json. DLL folders are in
    search order. A packaged plug-in has everything in one folder: packaged()."""
    delegate, core = Path(delegate), Path(core)
    paths = {'dll_dirs': [delegate / 'bin', core / 'bin', *third_party], 'plugin_dir': delegate / 'plugin/pxr',
             'rdl2_dso_path': core / 'rdl2dso', 'class_path': core / 'coredata'}
    return {k: list(dict.fromkeys(p.as_posix() for p in v)) if isinstance(v, list) else v.as_posix()
            for k, v in paths.items()}


def packaged(root='.'):
    return layout(root, root, ())


def environment(delegate, core):
    """This process's environment with the runtime of the two installs, for a host started from a test."""
    paths = layout(delegate, core)
    return {**os.environ, 'PATH': os.pathsep.join([*paths['dll_dirs'], os.environ['PATH']]),
            'PXR_PLUGINPATH_NAME': paths['plugin_dir'], 'RDL2_DSO_PATH': paths['rdl2_dso_path'],
            'MOONRAY_CLASS_PATH': paths['class_path']}


def version():
    """The version of all three plug-ins. Blender needs it in its manifest, so that is where it is kept."""
    return tomllib.loads((ROOT / 'dcc/blender/moonray_hydra/blender_manifest.toml').read_text('utf-8'))['version']


def maya_module(path):
    """The text of moonray.mod for a module in path, relative to the file."""
    values = {'PLUGIN_VERSION': version(), 'MODULE_PATH': path}
    return re.sub('@([A-Z_]+)@', lambda m: values[m[1]], (ROOT / 'dcc/maya/moonray.mod.in').read_text())
