r"""DLL name clashes between a host app and the MoonRay runtime, checked at the symbol level.

Inside a host process, a DLL that is already loaded (or listed in the host's private assembly manifest) wins every
later import of the same name. For each such name, this checks that every symbol our DLLs import from it is exported
by the host's copy. Version numbers alone don't tell you that.

Run from a shell with the MSVC environment (dumpbin): . scripts\env.ps1
  python scripts\dll_clash_check.py "C:\Program Files\Blender Foundation\Blender 5.2\blender.shared" ^
         "C:\Program Files\Blender Foundation\Blender 5.2"  [-v]
"""
import os
import re
import subprocess
import sys
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OURS = [os.path.join(ROOT, p) for p in (r"install\core\bin", r"build\vcpkg_installed\x64-windows\bin",
                                        r"tools\oidn\bin", r"install\core\rdl2dso")]


def dlls(dirs):
    out = {}
    for d in dirs:
        for f in os.listdir(d):
            if f.lower().endswith((".dll", ".so")):  # MoonRay shader DSOs are DLLs named *.so
                out.setdefault(f.lower(), os.path.join(d, f))
    return out


def dumpbin(*args):
    return subprocess.run(["dumpbin", "/nologo", *args], capture_output=True, text=True, errors="replace").stdout


def exports(path):
    names = set()
    for line in dumpbin("/exports", path).splitlines():
        m = re.match(r"\s+\d+\s+[0-9A-F]+\s+(?:[0-9A-F]{8}\s+)?(\S+)", line)
        if m:
            names.add(m.group(1))
    return names


def imports(path):
    res, cur = defaultdict(set), None
    for line in dumpbin("/imports", path).splitlines():
        m = re.match(r"    (\S+\.(?:dll|DLL|so))$", line)
        if m:
            cur = m.group(1).lower()
            continue
        m = re.match(r"\s+[0-9A-F]+\s+(\S+)$", line)
        if cur and m:
            res[cur].add(m.group(1))
    return res


def main():
    args = [a for a in sys.argv[1:] if a != "-v"]
    if not args:
        sys.exit(__doc__)
    host, ours = dlls(args), dlls(OURS)
    clash = sorted(set(host) & set(ours))
    print("same-name DLLs:", ", ".join(clash) or "none")
    bad, exp_cache = defaultdict(dict), {}
    for name, path in ours.items():
        for dep, syms in imports(path).items():
            if dep in clash:
                ex = exp_cache.setdefault(dep, exports(host[dep]))
                missing = sorted(s for s in syms if s not in ex)
                if missing:
                    bad[dep][name] = len(missing)
                    if "-v" in sys.argv:
                        print(f"  {name} -> {dep}: e.g. {missing[:2]}")
    for dep in clash:
        state = "MISSING SYMBOLS: " + ", ".join(f"{k}({v})" for k, v in bad[dep].items()) if dep in bad else "ok"
        print(f"{dep:32} {state}")
    # Imports between DLLs of one library family (e.g. OIDN core <-> device) are fine when the host's whole family wins.


if __name__ == "__main__":
    main()
