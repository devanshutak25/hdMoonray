# What moonray_maya.py does with its render processes, and the texture cache's path, without Maya:
#   python tests/test_maya_processes.py
import ctypes
import os
import shutil
import subprocess
import sys
import tempfile
import time
import types
from pathlib import Path

from plain_maya import Scene, stub_maya

shown = stub_maya()
import moonray_maya
import moonray_textures

if 'parent' in sys.argv:  # what the test below kills
    child = 'import os, time; print(os.getpid(), flush=True); time.sleep(120)'
    moonray_maya._run([sys.executable, '-c', child], None, sys.argv[-1], lambda: False)

# --- the render processes end with Maya, even if it is killed ---
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    log = Path(tmp, 'child.log')
    parent = subprocess.Popen([sys.executable, '-B', __file__, 'parent', str(log)])
    end = time.time() + 60
    while not (log.is_file() and log.read_text().endswith('\n')):
        assert parent.poll() is None and time.time() < end, 'the child did not start'
        time.sleep(0.05)
    kernel32 = ctypes.WinDLL('kernel32')
    kernel32.OpenProcess.restype = ctypes.c_void_p
    child = ctypes.c_void_p(kernel32.OpenProcess(0x100001, False, int(log.read_text())))  # SYNCHRONIZE, TERMINATE
    assert child
    assert kernel32.WaitForSingleObject(child, 0) == 0x102  # still running
    parent.kill()
    parent.wait()
    ended = kernel32.WaitForSingleObject(child, 10000) == 0
    if not ended:
        kernel32.TerminateProcess(child, 1)
    kernel32.CloseHandle(child)
    assert ended, 'the render process outlived its parent'


# --- what they say reaches the user, though they end well ---
def said(output, code=0):
    shown.clear()
    with tempfile.TemporaryDirectory() as tmp:
        script = f'import sys; sys.stdout.buffer.write({output!r}); sys.exit({code})'
        moonray_maya._run([sys.executable, '-c', script], None, os.path.join(tmp, 'log.txt'), lambda: False)
    return list(shown)


assert said(b'Loading\nWarning (unknown): 1x1 mip level\nRuntimeError: no\n') == []
assert said(b'Render prep...\x1b[31mError: a\x1b[0m\r\nMoonRay: grey\nError: a\n\x1b[35mFatal: ImageMap("x"): b\n') == [
    ('displayError', 'MoonRay: the render failed in part, its image is wrong. Fatal: ImageMap("x"): b'),
    ('displayWarning', 'MoonRay: Error: a'), ('displayWarning', 'MoonRay: grey')]
assert said('Error: wide\n'.encode('utf-16-le')) == [('displayWarning', 'MoonRay: Error: wide')]
many = said(b''.join(b'Error: %d\n' % i for i in range(50)) + b'Fatal: last\n')
assert len(many) == moonray_maya.MAX_MESSAGES + 1 and many[0][0] == 'displayError' and '41 more' in many[-1][1], many
try:
    said(b'Fatal: broken\n', 3)
    raise AssertionError('no error')
except RuntimeError as e:
    assert 'exit code 3' in str(e) and 'Fatal: broken' in str(e)

# --- a texture cache with a non-ASCII name: its short path, or a warning where the drive has none ---
with tempfile.TemporaryDirectory() as tmp:
    for name, short in (('plain', None), ('caf\xe9', 'CAF~1'), ('caf\xe9', None)):
        os.environ['MOONRAY_TX_CACHE'] = os.path.join(tmp, name)
        if short:
            moonray_textures._short = lambda path: path.replace(name, short)
        else:
            moonray_textures._short = lambda path: path
        scene = Scene()
        folder = moonray_textures.Textures(scene, 'oiiotool', None).folder
        assert os.path.isdir(os.path.join(tmp, name)) and folder == os.path.join(tmp, short or name)
        assert len(scene.warnings) == (not folder.isascii()), scene.warnings
    # _short itself: the same folder, in ASCII where Windows can
    moonray_textures._short = moonray_maya._short
    scene = Scene()
    folder = moonray_textures.Textures(scene, 'oiiotool', None).folder
    assert os.path.samefile(folder, os.environ['MOONRAY_TX_CACHE'])
    assert folder.isascii() != bool(scene.warnings), (folder, scene.warnings)

# --- the module in a folder that mayapy can't read, by a link that goes with the work folder ---
with tempfile.TemporaryDirectory() as tmp:
    module, work = Path(tmp, 'Zo\xeb', 'moonray_maya'), Path(tmp, 'work')
    (module / 'scripts').mkdir(parents=True)
    (module / 'scripts/paths.json').write_text('{}')
    work.mkdir()
    assert moonray_maya._linked(str(work)) == moonray_maya.HERE
    moonray_maya.HERE = str(module / 'scripts')
    linked = moonray_maya._linked(str(work))
    assert linked.isascii() and Path(linked, 'paths.json').read_text() == '{}', linked
    shutil.rmtree(work)
    assert (module / 'scripts/paths.json').is_file(), 'the module went with the link'

# --- a processor without AVX2 ---
moonray_maya.ctypes = types.SimpleNamespace(windll=types.SimpleNamespace(kernel32=types.SimpleNamespace(
    IsProcessorFeaturePresent=lambda feature: feature != 40)))
try:
    moonray_maya.register()
    raise AssertionError('registered')
except RuntimeError as e:
    assert 'AVX2' in str(e)
print('MAYA_PROCESSES_OK')
