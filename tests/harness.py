# Shared by tests/blender_*.py: start-up, rendering, reading EXRs, and an exit code that tells failure from success.
# Importing it is enough for that last part: `blender -b --python` ignores exceptions, so a hook ends Blender with exit
# code 1. Only a script that doesn't get as far as the import (a syntax error) needs Blender's --python-exit-code 1.
# tests/run.py runs the scripts; it takes one as passed when it also prints MOONRAY_TEST_OK.
import atexit
import os
import sys
from pathlib import Path

import bpy
import OpenImageIO as oiio


def _exit():
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(1)


def failed():
    """Blender ends with exit code 1 when it quits, however it does."""
    atexit.register(_exit)


def _excepthook(kind, value, tb):
    sys.__excepthook__(kind, value, tb)
    if tb and tb.tb_frame.f_globals.get('__name__') == '__main__':  # the script or a timer of it: nothing will quit
        _exit()
    failed()  # Blender called the extension (a panel's draw, a render): let the script go on


sys.excepthook = _excepthook


def start_in_dir(register=True):
    """Every script's command line is `-- <addon_parent> <out_dir> [extra...]`: registers the extension found in the
    first folder, creates the second. Returns it as a Path, then the extra arguments."""
    addon_parent, out_dir, *extra = sys.argv[sys.argv.index('--') + 1:]
    sys.path.insert(0, addon_parent)
    sys.dont_write_bytecode = True  # it may be an installed copy: leave it as it is
    import moonray_hydra
    if register:
        moonray_hydra.register()
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    # Else a script with a window replaces the quit.blend of the user's last session as it quits.
    bpy.context.preferences.filepaths.temporary_directory = str(out_dir)
    return out_dir, *extra


def render(path):
    """Renders the scene to a file."""
    bpy.context.scene.render.filepath = str(path)
    bpy.ops.render.render(write_still=True)
    assert Path(path).exists(), "no image written"


def render_both(stem):
    """Renders the scene with MoonRay, then Cycles; returns the files, <stem>_moonray and <stem>_cycles."""
    r = bpy.context.scene.render
    files = []
    for engine, name in (('HYDRA_MOONRAY', 'moonray'), ('CYCLES', 'cycles')):
        r.engine = engine
        files.append(f'{stem}_{name}{r.file_extension}')
        render(files[-1])
    return files


def read_exr(path):
    """({channel name: 2D array, top row first}, {metadata name: value}) over every part: Blender 5 writes multilayer
    EXRs with one part per pass."""
    channels, meta = {}, {}
    for part in range(oiio.ImageBuf(str(path)).nsubimages):
        buf = oiio.ImageBuf(str(path), part, 0)
        spec = buf.spec()
        px = buf.get_pixels(oiio.FLOAT).reshape(spec.height, spec.width, spec.nchannels)
        channels.update({n: px[:, :, i] for i, n in enumerate(spec.channelnames)})
        meta.update({a.name: a.value for a in spec.extra_attribs})
    return channels, meta


def finish(failures):
    """Ends the script: MOONRAY_TEST_OK, or the failures and exit code 1."""
    if failures:
        print('\n'.join(failures))
        sys.exit(1)
    print('MOONRAY_TEST_OK')
