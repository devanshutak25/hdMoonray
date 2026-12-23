# The recordings of tests/run.py: what normalise() removes and keeps, and how differences() pairs the renders; and the
# limits on a script, its time and its processors:
#   python tests/test_run.py
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import run
from run import differences, normalise, unique


def settings(address, folder, alias):
    """What the extension might send, with the parts that change from run to run."""
    return {f'moonray:object:/scene/O_{address}': '{"primvars": [{"file": "%s/0.bin"}, "b"], "level": 2}' % folder,
            f'moonray:light:/scene/O_{address}': f'{{"lightLink": "lightLink_{address.lstrip("0")}"}}',
            f'moonray:aov:mr_Depth_{alias}': 'state', 'expression': "{'a' CD[<L.>O]"}


with tempfile.TemporaryDirectory() as tmp:
    folders = [Path(tmp, name) for name in ('a', 'b', 'c')]
    for folder, data in zip(folders, (b'same', b'same', b'other')):
        folder.mkdir()
        (folder / '0.bin').write_bytes(data)
    A, B = '00000212AB34CD5E', '000001F0AB34CD50'
    a, b, c = (normalise(settings(address, folder.as_posix(), alias), {address: '<Object Cube>'}, [tmp])
               for address, folder, alias in zip((A, B, B), folders, ('0123abcd', '89abcdef', '89abcdef')))
    assert a == b and 'moonray:object:/scene/O_<Object Cube>' in a and 'moonray:aov:mr_Depth' in a, (a, b)
    assert a['expression'] == "{'a' CD[<L.>O]"  # looks like JSON, isn't
    assert len(differences(a, c)) == 1, differences(a, c)  # the contents of the file
    assert normalise(f'{tmp}/x.exr', {}, [tmp]) == '<no file x.exr>'
    assert normalise('D:/elsewhere/x.exr', {}, [tmp]) == 'D:/elsewhere/x.exr'

# Two prims whose IDs have the same name (linked libraries) stay two; only lists without an order are sorted.
assert normalise({A: 1, B: 2}, {A: '<Object X>', B: '<Object X>'}, []) == {'<Object X>': 1, '<Object X>#2': 2}
assert normalise({'categories': ['b', 'a'], 'points': [2, 1]}, {}, []) == {'categories': ['a', 'b'], 'points': [2, 1]}
assert unique('x', ('x', 'x#2')) == 'x#3'

# Renders are paired by file name: one more is one difference, wherever it comes.
one = {'a.exr': {'samples': 1}, 'c.exr': {'samples': 3, 'xform': [1, 2]}}
two = {'a.exr': {'samples': 1}, 'b.exr': {'samples': 2}, 'c.exr': {'samples': 3, 'xform': [1, 2]}}
assert differences(one, one) == []
assert differences(one, two) == ['b.exr: only in the second: {"samples": 2}']
assert differences({'c.exr': {'xform': [1, 2]}}, {'c.exr': {'xform': [1, 5]}}) == ['c.exr xform[1]: 2 -> 5']
assert len(differences({'x': [1]}, {'x': [1, 2]})) == 1

# A script that hangs is stopped with what it started, and nothing else is.
HANG = ('import subprocess, sys, time\n'
        'print("started", subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"]).pid, flush=True)\n'
        'time.sleep(120)')
running = lambda pid: f'"{pid}"' in subprocess.run(
    ['tasklist', '/fi', f'PID eq {pid}', '/fo', 'csv', '/nh'], capture_output=True, text=True).stdout
other = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])
try:
    run.TIMEOUT, run.command = 3, lambda *args: run.Command([sys.executable, '-c', HANG])
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        passed, seconds, note, log = run.run('hangs', {}, Path(tmp), 1, None)
        child = int(log.read_text().split('started ')[1])
    assert not passed and seconds < 60 and 'stopped after 3 s' in note, (passed, seconds, note)
    time.sleep(0.5)
    assert not running(child) and other.poll() is None
finally:
    other.kill()

# --threads: a script and what it starts get that many processors, others than the scripts beside it.
own = run.processor_sets(64, 1)[0].bit_count()  # fewer than the machine's if this test is limited itself
masks = run.processor_sets(2, 3)
assert [m.bit_count() for m in masks] == [min(2, own)] * 3, masks
assert (masks[0] | masks[1] | masks[2]).bit_count() == min(6, own), masks
MASK = ('import ctypes; own = ctypes.c_size_t(); system = ctypes.c_size_t(); ctypes.windll.kernel32'
        '.GetProcessAffinityMask(ctypes.c_void_p(-1), ctypes.byref(own), ctypes.byref(system)); print("mask", own.value)')
run.command = lambda *args: run.Command([sys.executable, '-c', 'import subprocess, sys, time; time.sleep(0.5); '
                                         f'subprocess.run([sys.executable, "-c", {MASK!r}])'], marker='mask')
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    log = run.run('limited', {}, Path(tmp), 2, None, masks[0])[3].read_text()
assert int(log.split()[1]) == masks[0], (log, masks)
print('RUN_OK')
