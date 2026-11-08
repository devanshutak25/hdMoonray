#!/usr/bin/env python3
"""Make `class X;` / `struct X;` forward declarations match the kind used at X's definition.

MSVC mangles class and struct differently ('V' vs 'U'), so a mismatched forward declaration silently
produces different symbol names than the defining DLL exports, and the link fails with LNK2019.
GCC/Clang don't care, which is why upstream MoonRay has such mismatches.

Usage: fix_fwd_decl_kind.py [--apply] <src_dir>...
Only names defined exactly once (by kind) across the given trees are fixed; ambiguous names are reported.
"""
import os
import re
import sys

EXTS = ('.h', '.hh', '.hpp', '.cc', '.cpp')
DEF_RE = re.compile(r'^\s*(?:template\s*<[^>]*>\s*)?(class|struct)\s+(?:[A-Z_]+\s+|alignas\([^)]*\)\s+|__declspec\([^)]*\)\s+|ALIGN\([^)]*\)\s+|CACHE_ALIGN\s+)*([A-Za-z_]\w*)\s*(?:final\s*)?(?::[^;{]*)?\{', re.M)
FWD_RE = re.compile(r'^(\s*)(class|struct)\s+([A-Za-z_]\w*)\s*;', re.M)


def files(roots):
    for root in roots:
        for d, _, names in os.walk(root):
            if '_build' in d or os.sep + '.git' in d:
                continue
            for n in names:
                if n.endswith(EXTS):
                    yield os.path.join(d, n)


def main():
    apply = '--apply' in sys.argv
    roots = [a for a in sys.argv[1:] if a != '--apply']
    kinds = {}  # name -> set of kinds at definitions
    texts = {}
    for f in files(roots):
        try:
            t = open(f, encoding='utf-8').read()
        except UnicodeDecodeError:
            t = open(f, encoding='latin-1').read()
        texts[f] = t
        for m in DEF_RE.finditer(t):
            kinds.setdefault(m.group(2), set()).add(m.group(1))
    changed = 0
    for f, t in texts.items():
        def fix(m):
            nonlocal changed
            name, kind = m.group(3), m.group(2)
            k = kinds.get(name)
            if not k or len(k) != 1 or kind in k:
                if k and len(k) > 1 and kind not in k:
                    print(f'ambiguous {name}: {sorted(k)} at {f}')
                return m.group(0)
            want = next(iter(k))
            print(f'{f}: {kind} {name}; -> {want}')
            changed += 1
            return f'{m.group(1)}{want} {name};'
        nt = FWD_RE.sub(fix, t)
        if apply and nt != t:
            with open(f, 'w', encoding='utf-8', newline='') as fh:
                fh.write(nt)
    print(f'{changed} forward declaration(s) {"fixed" if apply else "to fix"}')


if __name__ == '__main__':
    main()
