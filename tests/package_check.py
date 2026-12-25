"""Installs a zip of scripts/package.py like a user, into a new folder with a space and an accent in its name. Renders a
small image with the host's command-line program, clean preferences and no other MoonRay in sight. Checks where the DLLs
came from:

  python tests/package_check.py blender|houdini|maya OUT_DIR [ZIP]

ZIP: build/dist/moonray_<host>_<version>.zip. Needs OpenImageIO and numpy in Python.
HDMOONRAY_BLENDER, HDMOONRAY_HUSK, HDMOONRAY_MAYA: another blender.exe, husk.exe, mayapy.exe."""
import ctypes
import os
import re
import subprocess
import sys
import threading
import zipfile
from ctypes import wintypes
from pathlib import Path

from husk_compare import HERE, HUSK, ROOT, read
from runtime_layout import version

BLENDER = os.environ.get('HDMOONRAY_BLENDER', 'C:/Program Files/Blender Foundation/Blender 5.3/blender.exe')
MAYAPY = os.environ.get('HDMOONRAY_MAYA', 'D:/Program Files/Maya2026/bin/mayapy.exe')
THREADS = '4'
# What renders in the process that has them, so each must be among its DLLs.
NEEDED = {'scene_rdl2.dll', 'rendering_rndr.dll', 'embree4_omr.dll', 'openimageio_omr.dll'}
BLENDER_SCRIPT = '''
import bpy, os, sys
scene = bpy.context.scene
scene.render.engine = 'HYDRA_MOONRAY'
scene.render.resolution_x, scene.render.resolution_y, scene.render.resolution_percentage = 64, 48, 100
scene.moonray.pixel_samples = 2
scene.moonray.denoise = True
scene.render.image_settings.file_format = 'OPEN_EXR'
scene.render.filepath = sys.argv[-1]
bpy.ops.render.render(write_still=True)
'''
# Maya's processes are moonray.exe, denoise.exe and MayaUSD's oiiotool.exe too.
MAYA_SCRIPT = '''
import os, sys
os.environ['MAYA_DISABLE_CER'] = '1'  # or the crash below shows a dialog
import maya.standalone
maya.standalone.initialize()
import maya.cmds as cmds
cmds.loadPlugin("moonrayForMaya")
import moonray_maya
cmds.polySphere()
cmds.directionalLight(rotation=(-45, 30, 0))
camera = cmds.camera()[0]
cmds.move(0, 0, 6, camera)
moonray_maya.ensure_settings()
for name, value in (("pixel_samples", 2), ("threads", int(sys.argv[2])), ("denoise", True), ("cryptomatte", 1)):
    cmds.setAttr("defaultRenderGlobals.moonray_" + name, value)
moonray_maya.render_frame(camera, 64, 48, os.path.abspath(sys.argv[1]).replace(chr(92), "/"))
sys.stdout.flush()
os._exit(0)  # maya.standalone can crash while it shuts down
'''


class Entry(ctypes.Structure):
    """PROCESSENTRY32W"""
    _fields_ = [('size', wintypes.DWORD), ('usage', wintypes.DWORD), ('pid', wintypes.DWORD), ('heap', ctypes.c_size_t),
                ('module', wintypes.DWORD), ('threads', wintypes.DWORD), ('parent', wintypes.DWORD),
                ('priority', wintypes.LONG), ('flags', wintypes.DWORD), ('name', wintypes.WCHAR * 260)]


class Module(ctypes.Structure):
    """MODULEENTRY32W"""
    _fields_ = [('size', wintypes.DWORD), ('id', wintypes.DWORD), ('pid', wintypes.DWORD), ('usage', wintypes.DWORD),
                ('usage2', wintypes.DWORD), ('base', ctypes.c_void_p), ('length', wintypes.DWORD),
                ('handle', wintypes.HMODULE), ('name', wintypes.WCHAR * 256), ('path', wintypes.WCHAR * 260)]


kernel32 = ctypes.WinDLL('kernel32')
kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
kernel32.CreateToolhelp32Snapshot.argtypes = wintypes.DWORD, wintypes.DWORD
kernel32.CloseHandle.argtypes = wintypes.HANDLE,
for f in ('Process32FirstW', 'Process32NextW', 'Module32FirstW', 'Module32NextW'):
    getattr(kernel32, f).argtypes = wintypes.HANDLE, ctypes.c_void_p


def snapshot(flags, pid, kind, first, following):
    handle = kernel32.CreateToolhelp32Snapshot(flags, pid)
    if handle in (None, wintypes.HANDLE(-1).value):  # the process has ended, or only starts
        return
    try:
        entry = kind(size=ctypes.sizeof(kind))
        more = first(handle, ctypes.byref(entry))
        while more:
            yield entry
            more = following(handle, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(handle)


def watch(pid, stop, found):
    """Fills found, {(pid, program): paths of its DLLs}, for a process and its descendants."""
    family = {pid}
    while not stop.wait(0.05):
        parents = [(e.pid, e.parent) for e in snapshot(2, 0, Entry, kernel32.Process32FirstW, kernel32.Process32NextW)]
        for _ in range(4):
            family |= {p for p, parent in parents if parent in family}
        for p in family:
            paths = [m.path for m in snapshot(0x18, p, Module, kernel32.Module32FirstW, kernel32.Module32NextW)]
            if paths:
                found.setdefault((p, Path(paths[0]).name.lower()), set()).update(map(Path, paths))


def run(name, command, env, out):
    """{(pid, program): DLLs}"""
    found, stop, log = {}, threading.Event(), out / f'{name}.log'
    with open(log, 'wb') as f:
        process = subprocess.Popen([str(c) for c in command], env=env, cwd=out, stdin=subprocess.DEVNULL, stdout=f,
                                   stderr=subprocess.STDOUT)
        watcher = threading.Thread(target=watch, args=(process.pid, stop, found))
        watcher.start()
        try:
            code = process.wait(900)
        finally:
            process.kill()
            stop.set()
            watcher.join()
    assert code == 0, f'{name}: exit code {code}\n' + '\n'.join(log.read_text('utf-8', 'replace').splitlines()[-25:])
    return found


def check(host, found, unpacked):
    """The DLLs in the zip that the renderer loaded come from there, and nothing from this repository."""
    renderers = {k: v for k, v in found.items() if NEEDED <= {p.name.lower() for p in v}}
    assert renderers, f'no process loaded {NEEDED}: {[k[1] for k in found]}'
    shipped = {p.name.lower() for p in (unpacked / 'bin').iterdir()}
    for (_, program), paths in found.items():
        stray = [str(p) for p in paths if p.is_relative_to(ROOT) and not p.is_relative_to(unpacked)]
        assert not stray, f'{program} loaded DLLs of the repository: {stray}'
    for (_, program), paths in renderers.items():
        ours = {p for p in paths if p.is_relative_to(unpacked)}
        assert NEEDED <= {p.name.lower() for p in ours}, f'{program}: MoonRay from elsewhere: {sorted(map(str, paths))}'
        others = sorted(p.name for p in paths - ours if p.name.lower() in shipped)
        print(f"{host}: {program} loaded {len(ours)} files of the package; from the host instead: {others or 'none'}")


def main():
    host = sys.argv[1]
    out = Path(sys.argv[2]).resolve() / 'Zo\u00eb user'
    package = Path(sys.argv[3]) if len(sys.argv) > 3 else ROOT / f'build/dist/moonray_{host}_{version()}.zip'
    out.mkdir(parents=True)  # fails if it exists: an earlier run's files would pass for this one's
    system = os.environ['SystemRoot']
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(
        ('PXR_', 'RDL2_', 'MOONRAY_', 'HDMOONRAY_', 'HOUDINI_', 'MAYA_', 'BLENDER_', 'PYTHON', 'USD', 'MULTI_USD'))}
    env.update(PATH=f'{system}\\System32;{system}', TEMP=str(out), TMP=str(out))
    image = out / 'image.exr'
    if host == 'blender':
        env['BLENDER_USER_RESOURCES'] = str(out)
        run('install', [BLENDER, '--command', 'extension', 'install-file', '-r', 'user_default', '-e',
                        package.resolve()], env, out)
        unpacked = out / 'extensions/user_default/moonray_hydra'
        script = out / 'render.py'
        script.write_text(BLENDER_SCRIPT)
        found = run('render', [BLENDER, '-b', '-t', THREADS, '--python-exit-code', 1, '--python', script, '--', image],
                    env, out)
    else:
        folder = out / {'houdini': 'houdini22.0/packages', 'maya': 'maya/modules'}[host]
        with zipfile.ZipFile(package) as z:
            z.extractall(folder)
        unpacked = folder / f'moonray_{host}'
        if host == 'houdini':
            env['HOUDINI_USER_PREF_DIR'] = str(out / 'houdini__HVER__')
            found = run('render', [HUSK, '-R', 'HdMoonrayRendererPlugin', '-c', '/cam', '-r', '64', '48', '--threads',
                                   THREADS, '-o', image, HERE / 'scene_basic.usda'], env, out)
        else:
            env['MAYA_APP_DIR'] = str(out / 'maya')
            script = out / 'render.py'
            script.write_text(MAYA_SCRIPT)
            found = run('render', [MAYAPY, script.name, image.name, THREADS], env, out)
            programs = {name for _, name in found}
            assert {'moonray.exe', 'denoise.exe'} <= programs, programs
            # oiiotool.exe gave them this name. It can end before watch() sees it.
            assert 'CryptoObject00.R' in read(image), 'no Cryptomatte'
    assert unpacked.is_dir(), f'{unpacked} is missing: {package} has another layout'
    colour = [p for n, p in read(image).items() if n.rpartition('.')[2] in ('R', 'G', 'B')]
    assert colour and max(p.max() for p in colour) > 0.01, f'{image} is black'
    # Maya's processes find the module through a link, where its own path isn't ASCII.
    linked = re.compile(r'^.*\\moonray_maya_[^\\]+\\module(?=\\)')
    found = {k: {Path(linked.sub(lambda _: str(unpacked), str(p))) for p in v} for k, v in found.items()}
    check(host, found, unpacked)
    print('MOONRAY_TEST_OK', image)


if __name__ == '__main__':
    main()
