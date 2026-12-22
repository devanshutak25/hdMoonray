"""Runs the tests, or records what the extension sends to Hydra and compares two recordings.

  python tests/run.py [names]                plain tests (test_*.py) and the Blender scripts that check themselves
  python tests/run.py --record NAME [names]  record every headless Blender script, at 1 sample per pixel
  python tests/run.py --compare A B          the differences between two recordings

Exit code 1 if anything fails or differs. Names pick scripts. Blender gets a copy of the working tree's extension, so
nothing has to be installed first except the delegate itself. Everything is written to build/tests."""
import argparse
import concurrent.futures
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
BUILD = ROOT / 'build/tests'
BLENDER = Path(os.environ.get('HDMOONRAY_BLENDER', 'C:/Program Files/Blender Foundation/Blender 5.3/blender.exe'))

# A new script runs by default; these only when named.
WINDOW = {'blender_ui', 'blender_viewport_gui'}  # open a Blender window
BY_EYE = {'blender_bump', 'blender_cameras', 'blender_cornell', 'blender_lights', 'blender_material_gallery',
          'blender_materials', 'blender_showcase', 'blender_world'}  # write images for a person to judge
SLOW = ('blender_node_sweep', 'blender_translator_gaps', 'blender_spaces')  # started first, not left to run alone
ON_REQUEST = f"Only when named: by eye {', '.join(sorted(BY_EYE))}; opens a window {', '.join(sorted(WINDOW))}"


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


def stage(folder):
    """The working tree's extension with the installed paths.json, in a folder of its own."""
    installed = ROOT / 'install/blender/addon/moonray_hydra/paths.json'
    if not installed.is_file():
        sys.exit(f'{installed} is missing: build and install the Blender delegate first (README.md, Build)')
    shutil.copytree(ROOT / 'dcc/blender/moonray_hydra', folder / 'moonray_hydra',
                    ignore=shutil.ignore_patterns('__pycache__'))
    shutil.copy(installed, folder / 'moonray_hydra')
    return folder


def tail(log):
    """The end of a log, without MoonRay's report on each render."""
    noise = re.compile(r'\d\d:\d\d:\d\d .*\| |Render prep time|Starting render prep|.* render +\| Saved')
    return [line for line in log.read_text('utf-8', 'replace').splitlines() if line and not noise.match(line)][-25:]


def run(name, addon, out, threads, record):
    """(passed, seconds, note, log) of one script."""
    script, out = HERE / f'{name}.py', out / name
    out.mkdir()
    # From a shell set up for MoonRay these would win over the extension's own paths.
    env = {k: v for k, v in os.environ.items()
           if k.upper() not in ('RDL2_DSO_PATH', 'MOONRAY_CLASS_PATH', 'PXR_PLUGINPATH_NAME')}
    if name.startswith('test_'):
        command, cwd, marker = [sys.executable, '-B', script, addon], ROOT, ''
    else:
        command = [BLENDER, *([] if name in WINDOW else ['-b']), '-t', threads, '--factory-startup',
                   '--log-level', 'error', '--python-exit-code', 1,
                   '--python', HERE / 'record.py' if record else script, '--', addon, out,
                   *([script] if record else [])]
        cwd, marker = BLENDER.parent, 'RECORDED' if record else 'MOONRAY_TEST_OK'
    start, log = time.time(), out / 'log.txt'
    with open(log, 'wb') as f:
        code = subprocess.run([str(c) for c in command], cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=f,
                              stderr=subprocess.STDOUT).returncode
    marked = [line for line in log.read_text('utf-8', 'replace').splitlines() if marker in line]
    if code:
        note = f'exit code {code if code < 256 else hex(code)}'
    elif not marked:
        note = f'ended without {marker}: a crash?'
    else:
        note = marked[-1] if record else f'look at {out}' if name in BY_EYE | WINDOW else ''
    return not code and bool(marked), time.time() - start, note, log


def run_all(names, addon, record, jobs):
    if record:
        out = fresh(BUILD / 'recordings' / record)
        if not out:
            sys.exit(f'Recording {record!r} is in use')
    else:
        out = next(filter(None, (fresh(BUILD / f'run{n}') for n in ('', *range(2, 100)))))
    if not addon:
        in_blender = any(n.startswith('blender_') for n in names)
        addon = stage(out / 'addon') if in_blender else ROOT / 'dcc/blender'
    print(f'Testing {addon}, output in {out}', flush=True)
    failed, start = [], time.time()

    def report(name, passed, seconds, note, log):
        print(f"{'ok  ' if passed else 'FAIL'} {name:<26}{seconds:6.1f} s  {note}".rstrip(), flush=True)
        if not passed:
            failed.append(name)
            print(''.join(f'    {line}\n' for line in tail(log)) + f'    ({log})', flush=True)

    args = addon, out, max(1, os.cpu_count() // jobs), record
    with concurrent.futures.ThreadPoolExecutor(jobs) as pool:
        tests = {pool.submit(run, n, *args): n
                 for n in sorted(names, key=lambda n: n not in SLOW) if n not in WINDOW}
        try:
            for test in concurrent.futures.as_completed(tests):
                report(tests[test], *test.result())
        except BaseException:  # Ctrl+C: don't start the rest
            pool.shutdown(cancel_futures=True)
            raise
    for name in names:  # one at a time: they take screenshots after fixed waits
        if name in WINDOW:
            report(name, *run(name, *args))
    print(f'{len(names) - len(failed)}/{len(names)} {"recorded" if record else "passed"} in {time.time() - start:.0f} s'
          + (f", failed: {', '.join(sorted(failed))}" if failed else ''))
    return not failed


def main():
    ap = argparse.ArgumentParser(description=__doc__, epilog=ON_REQUEST,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('names', nargs='*', help='scripts to run, without .py')
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument('--record', metavar='NAME', help='make (or replace) a recording')
    mode.add_argument('--compare', nargs=2, metavar=('A', 'B'), help='compare two recordings')
    ap.add_argument('--addon', type=Path, metavar='DIR', help='test the extension in DIR/moonray_hydra as it is, not a '
                                                              'copy of the working tree')
    ap.add_argument('-j', type=int, default=4, metavar='N', help='scripts at a time (default 4)')
    args = ap.parse_args()
    sys.stdout.reconfigure(errors='replace')  # logs hold characters the console may lack
    if args.compare:
        return compare(*args.compare)

    scripts = {p.stem for p in (*HERE.glob('test_*.py'), *HERE.glob('blender_*.py'))}
    if args.record:
        if not re.fullmatch(r'[\w-]+', args.record):  # it names a folder that is emptied
            sys.exit(f'A recording is named with letters, digits, - and _, not {args.record!r}')
        scripts = {s for s in scripts - WINDOW if s.startswith('blender_')}
    names = sorted({Path(n).stem for n in args.names} or (scripts if args.record else scripts - WINDOW - BY_EYE))
    if unknown := set(names) - scripts:
        sys.exit(f"Can't {'record' if args.record else 'run'} {', '.join(sorted(unknown))}. "
                 f"The scripts are: {', '.join(sorted(scripts))}")
    if any(n.startswith('blender_') for n in names) and not BLENDER.is_file():
        sys.exit(f'No Blender at {BLENDER}: set HDMOONRAY_BLENDER to blender.exe')
    addon = args.addon and args.addon.resolve()
    if addon and not (addon / 'moonray_hydra/paths.json').is_file():
        sys.exit(f'{addon / "moonray_hydra/paths.json"} is missing: --addon takes the folder that holds an '
                 'installed or packaged moonray_hydra')
    passed = run_all(names, addon, args.record, max(1, args.j))
    if not args.names and not args.record:
        print(ON_REQUEST)
    return passed


if __name__ == '__main__':
    sys.exit(not main())
