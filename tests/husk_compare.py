"""Renders tests/scene_*.usda in husk (Houdini) with two builds of MoonRay and compares every channel:

  python tests/husk_compare.py OLD_CORE OLD_HOUDINI NEW_CORE NEW_HOUDINI OUT_DIR [--modes vectorized scalar xpu]

Each pair is an install folder of MoonRay core and of the Houdini delegate. Needs OpenImageIO and numpy in Python.
Exit code 1 if a render fails or a channel differs by more than noise. HDMOONRAY_HUSK: another husk.exe."""
import argparse
import concurrent.futures
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
HUSK = os.environ.get('HDMOONRAY_HUSK', 'C:/Program Files/Side Effects Software/Houdini 22.0.429/bin/husk.exe')
SCENES = {'basic': ['-c', '/cam', '-r', '480', '320'], 'features': ['-s', '/Render/settings']}


def render(core, houdini, scene, mode, out, threads):
    """(exit code, seconds, log)"""
    env = dict(os.environ)
    env['PATH'] = os.pathsep.join(map(str, (houdini / 'bin', core / 'bin', ROOT / 'build/vcpkg_installed/x64-windows/bin',
                                            ROOT / 'tools/oidn/bin', env['PATH'])))
    env.update(PXR_PLUGINPATH_NAME=str(houdini / 'plugin/pxr'), RDL2_DSO_PATH=str(core / 'rdl2dso'),
               MOONRAY_CLASS_PATH=str(core / 'coredata'), HDMOONRAY_EXEC_MODE=mode)
    log = out.with_suffix('.log')
    out.unlink(missing_ok=True)
    start = time.time()
    with open(log, 'wb') as f:
        try:
            code = subprocess.run([HUSK, '-R', 'HdMoonrayRendererPlugin', *SCENES[scene], '-f', '1', '-n', '1', '--threads', str(threads),
                                   '--make-output-path', '-o', str(out),
                                   str(HERE / f'scene_{scene}.usda')], env=env, stdin=subprocess.DEVNULL, stdout=f,
                                  stderr=subprocess.STDOUT, timeout=280).returncode
        except subprocess.TimeoutExpired:
            code = 'timeout'
    return code, time.time() - start, log


def read(path):
    import OpenImageIO as oiio
    found = {}
    for part in range(oiio.ImageBuf(str(path)).nsubimages):
        buf = oiio.ImageBuf(str(path), part, 0)
        pixels = buf.get_pixels(oiio.FLOAT)
        found.update({n: pixels[..., i] for i, n in enumerate(buf.spec().channelnames)})
    return found


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('folders', nargs=4, type=Path)
    ap.add_argument('out', type=Path)
    ap.add_argument('--modes', nargs='+', default=['vectorized', 'scalar', 'xpu'])
    ap.add_argument('--threads', type=int, default=4)
    args = ap.parse_args()
    import numpy as np
    args.out.mkdir(parents=True, exist_ok=True)
    folders = [f.resolve() for f in args.folders]
    jobs = {(side, scene, mode): (*pair, scene, mode, args.out.resolve() / f'{scene}_{mode}_{side}.exr', args.threads)
            for side, pair in (('old', folders[:2]), ('new', folders[2:])) for scene in SCENES for mode in args.modes}
    failed = 0
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        done = dict(zip(jobs, pool.map(lambda j: render(*j), jobs.values())))
    for (side, scene, mode), (code, seconds, log) in done.items():
        ok = code == 0 and jobs[side, scene, mode][4].is_file()
        failed += not ok
        print(f"{'ok  ' if ok else 'FAIL'} {scene} {mode} {side}: exit {code}, {seconds:.1f} s  {'' if ok else log}")
    for scene in SCENES:
        for mode in args.modes:
            files = [jobs[side, scene, mode][4] for side in ('old', 'new')]
            if not all(f.is_file() for f in files):
                continue
            old, new = map(read, files)
            if old.keys() != new.keys():
                failed += 1
                print(f'FAIL {scene} {mode}: channels {sorted(old.keys() ^ new.keys())} are in one image only')
            for name in sorted(old.keys() & new.keys()):
                a, b = (np.where(np.isfinite(x[name]), x[name], 0) for x in (old, new))
                scale = max(np.abs(a).mean(), 1e-6)
                mean, pixel = abs(a.mean() - b.mean()) / scale, np.abs(a - b).mean() / scale
                bad = mean > 0.01 or pixel > 0.1 or (np.isfinite(old[name]) != np.isfinite(new[name])).any()
                failed += bad
                print(f"{'FAIL' if bad else 'ok  '} {scene} {mode} {name}: mean {a.mean():.5g} -> {b.mean():.5g}, "
                      f'mean pixel difference {pixel:.2%}')
    print('MOONRAY_TEST_OK' if not failed else f'{failed} failures')
    return failed == 0


if __name__ == '__main__':
    sys.exit(not main())
