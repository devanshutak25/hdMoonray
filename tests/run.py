"""Runs the tests, or records what the extension sends to Hydra and compares two recordings.

  python tests/run.py [names]                every test that checks itself: plain (test_*.py), MoonRay, Blender,
                                             Houdini, Maya
  python tests/run.py --record NAME [names]  record every headless Blender script, at 1 sample per pixel
  python tests/run.py --compare A B          the differences between two recordings

Exit code 1 if anything fails or differs. Names pick scripts. The tests of a host that isn't installed, or has no
delegate yet, are skipped and listed. Blender and Maya get a copy of the working tree's scripts, so nothing has to be
installed first except the delegates. Everything is written to build/tests."""
import argparse
import concurrent.futures
import ctypes
import hashlib
import json
import os
import queue
import random
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import NamedTuple

from package_check import BLENDER, HERE, HUSK, MAYAPY, ROOT
from runtime_layout import environment, maya_module

sys.path.insert(0, str(ROOT / 'dcc/maya/scripts'))
from moonray_job import Job

BUILD = ROOT / 'build/tests'
BLENDER, HUSK, MAYAPY = Path(BLENDER), Path(HUSK), Path(MAYAPY)
HOUDINI = {'houdini_lops', 'houdini_viewport_gui', 'houdini_vops', 'husk_checks', 'husk_delegate', 'husk_geometry',
           'husk_ramps', 'husk_render', 'hydra_edits', 'hydra_motion', 'solaris_render'}
PACKAGES = {'package_blender', 'package_houdini', 'package_maya'}  # package_check.py with a zip of scripts/package.py

# A new script runs by default; these only when named.
WINDOW = {'blender_ui', 'blender_viewport_gui', 'houdini_viewport_gui', 'maya_render_view'}  # open a window of the host
BY_EYE = {'blender_bump', 'blender_cameras', 'blender_cornell', 'blender_lights', 'blender_material_gallery',
          'blender_materials', 'blender_showcase', 'blender_world'}  # write images for a person to judge
TIMEOUT = 3600  # seconds for a script: only a hang takes that long
SLOW = ('blender_node_sweep', 'blender_translator_gaps', 'blender_spaces')  # started first, not left to run alone
ON_REQUEST = (f"Only when named: by eye {', '.join(sorted(BY_EYE))}; opens a window {', '.join(sorted(WINDOW))}; "
              f"needs the zips in build/dist {', '.join(sorted(PACKAGES))}")


# --- recordings: {script: {output file name: settings}} -------------------------------------------------------
def unique(name, taken):
    """name, or name#2, name#3... if it is taken."""
    n, key = 1, name
    while key in taken:
        n += 1
        key = f'{name}#{n}'
    return key


def normalise(value, names, roots, key=''):
    """The value without what differs between two runs of the same code: addresses become the names of their IDs, files
    below the root folders (temporary ones, the output) their contents, and AOV aliases lose their hash."""
    if isinstance(value, str):
        if value[:1] in ('{', '['):
            try:
                return normalise(json.loads(value), names, roots)
            except ValueError:
                pass  # an expression
        path = os.path.normcase(value)
        if any(path.startswith(os.path.normcase(str(r)) + os.sep) for r in roots):
            p = Path(value)
            return f'<file {hashlib.sha1(p.read_bytes()).hexdigest()[:12]}>' if p.is_file() else f'<no file {p.name}>'
        value = re.sub(r'(lightLink|shadowLink)_[0-9A-F]+', r'\1_X', value)
        value = re.sub(r'\b(mr_\w+?)_[0-9a-f]{8}\b', r'\1', value)
        return re.sub(r'[0-9A-F]{16}', lambda m: names.get(m.group(), '<unknown address>'), value)
    if isinstance(value, dict):
        result = {}
        for k, v in value.items():
            result[unique(normalise(k, names, roots), result)] = normalise(v, names, roots, k)
        return result
    if isinstance(value, (list, tuple)):
        value = [normalise(v, names, roots) for v in value]
        # Python sets give these their order: another one each run.
        return sorted(value, key=json.dumps) if key in ('primvars', 'categories') else value
    return value if isinstance(value, (int, float, type(None))) else repr(value)


def differences(a, b, path=''):
    """A line for each difference between two recordings (or parts of them)."""
    short = lambda v: json.dumps(v)[:160]
    if isinstance(a, dict) and isinstance(b, dict):
        lines = []
        for k in sorted(a.keys() | b.keys()):
            at = f'{path} {k}'.strip()
            if k not in b:
                lines.append(f'{at}: only in the first: {short(a[k])}')
            elif k not in a:
                lines.append(f'{at}: only in the second: {short(b[k])}')
            else:
                lines += differences(a[k], b[k], at)
        return lines
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        return [line for i, (x, y) in enumerate(zip(a, b)) for line in differences(x, y, f'{path}[{i}]')]
    return [] if a == b else [f'{path}: {short(a)} -> {short(b)}']


def recording(name):
    folders = sorted(log.parent for log in (BUILD / 'recordings' / name).glob('*/log.txt'))
    if not folders:
        sys.exit(f'No recording {name!r} in {BUILD / "recordings"}. Make it with --record {name}')
    if failed := [f.name for f in folders if not (f / 'record.json').is_file()]:
        sys.exit(f"Recording {name!r} is incomplete: {', '.join(failed)} failed")
    return {f.name: json.loads((f / 'record.json').read_text()) for f in folders}


def compare(a, b):
    a, b, total = recording(a), recording(b), 0
    for script in sorted(a.keys() | b.keys()):
        if script not in a or script not in b:
            lines = [f"only in the {'first' if script in a else 'second'} recording"]
        else:
            lines = differences(a[script], b[script])
        total += len(lines)
        print(f'{script}: {len(lines)} differences')
        print(''.join(f'    {line}\n' for line in lines[:25]), end='')
        if len(lines) > 25:
            print(f'    ... and {len(lines) - 25} more')
    print(f'{total} differences')
    return total == 0


# --- running --------------------------------------------------------------------------------------------------
_running = []  # an open file in the folder of this run: Windows then refuses to rename the folder


def fresh(folder):
    """Empties a folder, or returns None if another run is using it."""
    if folder.exists():
        old = folder.with_name(folder.name + '.old')
        shutil.rmtree(old, ignore_errors=True)
        try:
            folder.rename(old)
        except OSError:
            return None
        shutil.rmtree(old, ignore_errors=True)
    try:
        folder.mkdir(parents=True)
        _running.append(open(folder / 'running', 'x'))
    except OSError:  # another run started at the same moment
        return None
    return folder


def host_of(name):
    """(the host a script needs, its program, the variable that names another one)"""
    if name.startswith('blender_') or name == 'package_blender':
        return 'Blender', BLENDER, 'HDMOONRAY_BLENDER'
    if name.startswith('maya_') or name == 'package_maya':
        return 'Maya', MAYAPY, 'HDMOONRAY_MAYA'
    if name in HOUDINI | PACKAGES:
        return 'Houdini', HUSK, 'HDMOONRAY_HUSK'
    return 'Python', Path(sys.executable), ''


def missing(name, install, addon, core):
    """Why a script can't run here, or None."""
    moonray = core / 'bin/moonray.exe'
    if name.startswith('moonray_') and not moonray.is_file():
        return f'no {moonray}: build and install MoonRay core first (README.md, Build), or give its folder with --core'
    host, program, variable = host_of(name)
    if not program.is_file():
        return f'no {host} at {program}: set {variable}'
    delegate = install / host.lower() / 'plugin/pxr'
    if host != 'Python' and name not in PACKAGES and not (host == 'Blender' and addon) and not delegate.is_dir():
        return f'no {delegate}: build and install the {host} delegate first (README.md, Build)'
    return None


def stage(folder, install):
    """The working tree's extension with the installed paths.json, in a folder of its own."""
    shutil.copytree(ROOT / 'dcc/blender/moonray_hydra', folder / 'moonray_hydra',
                    ignore=shutil.ignore_patterns('__pycache__'))
    shutil.copy(install / 'blender/addon/moonray_hydra/paths.json', folder / 'moonray_hydra')
    return folder


def stage_maya(folder, install):
    """The same for the Maya module. Returns the folder for MAYA_MODULE_PATH."""
    for name in ('plug-ins', 'renderDesc', 'scripts'):
        shutil.copytree(ROOT / 'dcc/maya' / name, folder / 'moonray' / name,
                        ignore=shutil.ignore_patterns('__pycache__'))
    shutil.copy(install / 'maya/scripts/paths.json', folder / 'moonray/scripts')
    (folder / 'moonray.mod').write_text(maya_module('moonray'))
    return folder


class Command(NamedTuple):
    args: list
    cwd: Path = ROOT
    env: dict = {}
    marker: str = 'MOONRAY_TEST_OK'  # what a script prints when it has passed


def command(name, folders, out, threads, record):
    """How to run a script, with preferences of its own."""
    script, addon, install = HERE / f'{name}.py', folders['addon'], folders['install']
    python = [sys.executable, '-B']
    houdini = {'HOUDINI_USER_PREF_DIR': out / 'houdini__HVER__', 'HOUDINI_PACKAGE_DIR': install / 'houdini/packages'}
    if name.startswith('test_'):
        return Command([*python, script, addon], marker='')
    if name.startswith('moonray_'):
        env = environment(folders['core'], folders['core'])  # what scripts/moonray_env.ps1 sets
        return Command([*python, script, folders['core'], out],
                       env={k: env[k] for k in ('PATH', 'RDL2_DSO_PATH', 'MOONRAY_CLASS_PATH')})
    if name in PACKAGES:
        return Command([*python, HERE / 'package_check.py', name.removeprefix('package_'), out])
    if name.startswith('husk_') or name == 'houdini_viewport_gui':  # get the delegate from their arguments
        return Command([*python, script, folders['core'], install / 'houdini', out],
                       env={'HOUDINI_USER_PREF_DIR': houdini['HOUDINI_USER_PREF_DIR']})
    if name.startswith('maya_'):
        return Command([MAYAPY, script], env={
            'MAYA_APP_DIR': out / 'maya', 'MAYA_MODULE_PATH': folders['maya'], 'MOONRAY_TEST_OUT': out,
            'MOONRAY_TEST_THREADS': threads})
    if name in HOUDINI:
        return Command([HUSK.with_name('hython.exe'), script, out], env={
            **houdini, 'MOONRAY_TEST_OUT': (out / 'image.exr').as_posix(), 'HOUDINI_MAXTHREADS': threads})
    return Command([BLENDER, *([] if name in WINDOW else ['-b']), '-t', threads, '--factory-startup',
                    '--log-level', 'error', '--python-exit-code', 1,
                    '--python', HERE / 'record.py' if record else script, '--', addon, out,
                    *([script] if record else [])], BLENDER.parent, marker='RECORDED' if record else 'MOONRAY_TEST_OK')


def processor_sets(threads, jobs):
    """An affinity mask for each script that runs at a time: threads processors, apart from the others' as long as there
    are enough. They start anywhere, as another run may be at work."""
    kernel32, own, system = ctypes.windll.kernel32, ctypes.c_size_t(), ctypes.c_size_t()
    kernel32.GetProcessAffinityMask(ctypes.c_void_p(-1), ctypes.byref(own), ctypes.byref(system))
    bits = [1 << i for i in range(64) if own.value >> i & 1]
    first = random.randrange(len(bits))
    return [sum({bits[(first + job * threads + i) % len(bits)] for i in range(threads)}) for job in range(jobs)]


def tail(log):
    """The end of a log, without MoonRay's report on each render."""
    noise = re.compile(r'\d\d:\d\d:\d\d .*\| |Render prep time|Starting render prep|.* render +\| Saved')
    return [line for line in log.read_text('utf-8', 'replace').splitlines() if line and not noise.match(line)][-25:]


def run(name, folders, out, threads, record, mask=None):
    """(passed, seconds, note, log) of one script. mask: one of processor_sets()."""
    out = out / name
    out.mkdir()
    args, cwd, extra, marker = command(name, folders, out, threads, record)
    # From a shell set up for MoonRay these would win over the plug-ins' own paths.
    env = {k: v for k, v in os.environ.items()
           if k.upper() not in ('RDL2_DSO_PATH', 'MOONRAY_CLASS_PATH', 'PXR_PLUGINPATH_NAME', 'HOUDINI_PATH')}
    env.update({k: str(v) for k, v in extra.items()})
    start, log = time.time(), out / 'log.txt'
    with open(log, 'wb') as f:
        process = subprocess.Popen([str(c) for c in args], cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=f,
                                   stderr=subprocess.STDOUT)
        job = Job()
        job.add(process)
        if mask:  # what it starts inherits this
            ctypes.windll.kernel32.SetProcessAffinityMask(ctypes.c_void_p(int(process._handle)), ctypes.c_size_t(mask))
        try:
            code = process.wait(TIMEOUT)
        except BaseException as e:  # too long, or Ctrl+C
            job.stop()
            process.kill()  # if it isn't in the job
            process.wait()
            if not isinstance(e, subprocess.TimeoutExpired):
                raise
            return False, time.time() - start, f'stopped after {TIMEOUT} s: it hangs?', log
    marked = [line for line in log.read_text('utf-8', 'replace').splitlines() if marker in line]
    if code:
        note = f'exit code {code if code < 256 else hex(code)}'
    elif not marked:
        note = f'ended without {marker}: a crash?'
    else:
        note = marked[-1] if record else f'look at {out}' if name in BY_EYE | WINDOW else ''
    return not code and bool(marked), time.time() - start, note, log


def run_all(names, addon, record, jobs, threads, install, core):
    if record:
        out = fresh(BUILD / 'recordings' / record)
        if not out:
            sys.exit(f'Recording {record!r} is in use')
    else:
        out = next(filter(None, (fresh(BUILD / f'run{n}') for n in ('', *range(2, 100)))))
    skipped = {n: why for n in names if (why := missing(n, install, addon, core))}
    names = [n for n in names if n not in skipped]
    if not addon:
        in_blender = any(n.startswith('blender_') for n in names)
        addon = stage(out / 'addon', install) if in_blender else ROOT / 'dcc/blender'
    maya = stage_maya(out / 'maya', install) if any(n.startswith('maya_') for n in names) else None
    print(f'Testing {addon}, output in {out}', flush=True)
    for name, why in skipped.items():
        print(f'SKIP {name:<26}{why}', flush=True)
    failed, start = [], time.time()

    def report(name, passed, seconds, note, log):
        print(f"{'ok  ' if passed else 'FAIL'} {name:<26}{seconds:6.1f} s  {note}".rstrip(), flush=True)
        if not passed:
            failed.append(name)
            print(''.join(f'    {line}\n' for line in tail(log)) + f'    ({log})', flush=True)

    folders = {'addon': addon, 'install': install, 'core': core, 'maya': maya}
    args = folders, out, threads or max(1, os.cpu_count() // jobs), record
    masks = queue.SimpleQueue()
    for mask in processor_sets(threads, jobs) if threads else [None] * jobs:
        masks.put(mask)

    def run_limited(name):
        mask = masks.get()
        try:
            return run(name, *args, mask)
        finally:
            masks.put(mask)

    with concurrent.futures.ThreadPoolExecutor(jobs) as pool:
        tests = {pool.submit(run_limited, n): n
                 for n in sorted(names, key=lambda n: n not in SLOW) if n not in WINDOW}
        try:
            for test in concurrent.futures.as_completed(tests):
                report(tests[test], *test.result())
        except BaseException:  # Ctrl+C: don't start the rest
            pool.shutdown(cancel_futures=True)
            raise
    for name in names:  # one at a time: they take screenshots after fixed waits
        if name in WINDOW:
            report(name, *run_limited(name))
    print(f'{len(names) - len(failed)}/{len(names)} {"recorded" if record else "passed"} in {time.time() - start:.0f} s'
          + (f", failed: {', '.join(sorted(failed))}" if failed else '')
          + (f", {len(skipped)} skipped: {', '.join(sorted(skipped))}" if skipped else ''))
    return bool(names) and not failed


def main():
    ap = argparse.ArgumentParser(description=__doc__, epilog=ON_REQUEST,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('names', nargs='*', help='scripts to run, without .py')
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument('--record', metavar='NAME', help='make (or replace) a recording')
    mode.add_argument('--compare', nargs=2, metavar=('A', 'B'), help='compare two recordings')
    ap.add_argument('--addon', type=Path, metavar='DIR', help='test the extension in DIR/moonray_hydra as it is, not a '
                                                              'copy of the working tree')
    ap.add_argument('--install', type=Path, default=ROOT / 'install', metavar='DIR',
                    help='the folder of the installed delegates (default install)')
    ap.add_argument('--core', type=Path, default=ROOT / 'install/core', metavar='DIR',
                    help='the installed MoonRay core, for husk_* and moonray_* (default install/core)')
    ap.add_argument('-j', type=int, default=4, metavar='N', help='scripts at a time (default 4)')
    ap.add_argument('--threads', type=int, metavar='N', help='processors for each script and all it starts. Without it '
                    'the scripts share all, and MoonRay in Blender and Houdini takes nearly every one')
    args = ap.parse_args()
    if args.threads is not None and args.threads < 1:
        ap.error('--threads takes 1 or more')
    sys.stdout.reconfigure(errors='replace')  # logs hold characters the console may lack
    if args.compare:
        return compare(*args.compare)

    scripts = {p.stem for kind in ('test', 'moonray', 'blender', 'maya')
               for p in HERE.glob(f'{kind}_*.py')} | HOUDINI | PACKAGES
    if args.record:
        if not re.fullmatch(r'[\w-]+', args.record):  # it names a folder that is emptied
            sys.exit(f'A recording is named with letters, digits, - and _, not {args.record!r}')
        scripts = {s for s in scripts - WINDOW if s.startswith('blender_')}
    default = scripts if args.record else scripts - WINDOW - BY_EYE - PACKAGES
    names = sorted({Path(n).stem for n in args.names} or default)
    if unknown := set(names) - scripts:
        sys.exit(f"Can't {'record' if args.record else 'run'} {', '.join(sorted(unknown))}. "
                 f"The scripts are: {', '.join(sorted(scripts))}")
    addon = args.addon and args.addon.resolve()
    if addon and not (addon / 'moonray_hydra/paths.json').is_file():
        sys.exit(f'{addon / "moonray_hydra/paths.json"} is missing: --addon takes the folder that holds an '
                 'installed or packaged moonray_hydra')
    passed = run_all(names, addon, args.record, max(1, args.j), args.threads,
                     args.install.resolve(), args.core.resolve())
    if not args.names and not args.record:
        print(ON_REQUEST)
    return passed


if __name__ == '__main__':
    sys.exit(not main())
