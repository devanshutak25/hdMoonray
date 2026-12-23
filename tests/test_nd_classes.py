# Every ND_* class the Blender and Maya translators can emit is one of MoonRay's (tests/nd_classes.txt, the names in
# install/core/rdl2dso): one that isn't renders nothing, or black.
#   python tests/test_nd_classes.py
import ast
import re
import sys
import types
from pathlib import Path

from plain import ADDON_PARENT, load
from plain_maya import CLASSES, ROOT

bpy, bpy.app = types.ModuleType('bpy'), types.ModuleType('bpy.app')
bpy.types = types.ModuleType('bpy.types')
bpy.types.__getattr__ = lambda name: type(name, (), {})
bpy.app.handlers = types.ModuleType('bpy.app.handlers')
bpy.app.handlers.persistent = lambda fn: fn
sys.modules.update({'bpy': bpy, 'bpy.app': bpy.app, 'bpy.app.handlers': bpy.app.handlers})
export, = load('export')
FLOAT, V2, V3, C3, C4 = export.FLOAT, export.V2, export.V3, export.C3, export.C4

known = set((ROOT / 'tests/nd_classes.txt').read_text().split())
installed = {p.stem for p in (ROOT / 'install/core/rdl2dso').glob('ND_*.so')}
assert not installed or installed == known, f'nd_classes.txt is out of date: {sorted(installed ^ known)}'

# --- Blender: what Builder's operations make of textures of each type ---
b = export.Builder('/x')
ref = lambda t: export.V(t, ref='/texture')
for t in (FLOAT, V3, C3):
    for op in export.PY_UNARY:
        assert b.unary(op, ref(t)).t == t
    for u in (FLOAT, V3, C3):
        for op in export.PY_BINARY.keys() - {'atan2'}:
            b.binop(op, ref(t), ref(u))
        b.mix(ref(t), ref(u), ref(FLOAT))
        b.mix(ref(t), ref(u), ref(FLOAT), bounded=False)
        b.ifgreater(ref(FLOAT), ref(FLOAT), ref(t), ref(u))
b.binop('atan2', ref(FLOAT), ref(FLOAT))  # of numbers only
for op in export.PY_COLOR:
    b.unary(op, ref(C3))
for t in (V3, C3):
    b.combine(t, *(ref(FLOAT),) * 3)
for t in export.SIZE:
    for u in export.SIZE:
        b.cast(ref(t), u)
    if t != FLOAT:
        b.extract(ref(t), 0)
for operation in (b.dot, b.length, b.normalize):
    operation(*(ref(V3),) * (2 if operation == b.dot else 1))
for kind in ('color', 'vec2', 'float', 'alpha'):
    b.primvar('a', kind)
emitted = {n['type'] for n in b._nodes}

# --- Blender: the calls of nd() with a name ---
BUILDER = {'op, t', "op, t, f'{t}FA'", 'op, a.t', "'convert', t, f'{v.t}_{t}'", "'mix', t", "'extract', FLOAT, v.t",
           "'combine3', t", "'ifgreater', t"}  # above
SPACES = {'op, V3'}  # vector_transform's
for path in Path(ADDON_PARENT, 'moonray_hydra').glob('*.py'):
    for call in ast.walk(ast.parse(path.read_text('utf-8'))):
        if not isinstance(call, ast.Call) or getattr(call.func, 'attr', '') != 'nd':
            continue
        text = ', '.join(map(ast.unparse, call.args))
        if m := re.fullmatch(r"'(\w+)', (FLOAT|V2|V3|C3|C4)(?:, '(\w+)')?", text):
            emitted.add(f'ND_{m[1]}_{m[3] or getattr(export, m[2])}')
        elif text in SPACES:
            emitted |= {f'ND_transform{kind}_vector3' for kind in ('point', 'vector', 'normal')}
        else:
            assert text in BUILDER or text.startswith("'geompropvalue', "), f'{path.name}: nd({text}): add it here'

# --- Maya: tests/test_maya_materials.py lets no others through ---
emitted |= {name for name in CLASSES if name.startswith('ND_')}
for path in (ROOT / 'dcc/maya/scripts').glob('*.py'):
    emitted |= set(re.findall(r"'(ND_\w+)'", path.read_text('utf-8')))

assert len(emitted) > 60 and not emitted - known, f'MoonRay has no {sorted(emitted - known)}'
print('ND_CLASSES_OK')
