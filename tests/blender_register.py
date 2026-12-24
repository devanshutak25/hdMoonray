# The extension registers, unregisters and registers again without leaving anything behind, and every setting and button
# has a tooltip. Without AVX2 it says so and registers nothing:
#   blender.exe -b --factory-startup --python tests\blender_register.py -- <addon_parent> <out_dir>
import ctypes
import os
import sys
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).parent))
import harness  # noqa: E402


def state():
    """What an add-on can leave in Blender."""
    compatible = {p.__name__ for p in bpy.types.Panel.__subclasses__()
                  if 'HYDRA_MOONRAY' in getattr(p, 'COMPAT_ENGINES', ()) and p.is_registered}
    owned = {f'{t.__name__}.{p.identifier}' for t in (bpy.types.Scene, bpy.types.ViewLayer, bpy.types.Object,
                                                      bpy.types.Light, bpy.types.Camera)
             for p in t.bl_rna.properties if p.identifier.startswith('moonray')}
    handlers = {(name, f.__module__) for name in ('load_post', 'depsgraph_update_post', 'render_complete', 'save_pre')
                for f in getattr(bpy.app.handlers, name)}
    menus = {(m.__name__, f.__module__) for m in (bpy.types.RENDER_PT_context, bpy.types.NODE_MT_shader_node_add_all)
             for f in m._dyn_ui_initialize()}
    return {'types': {n for n in dir(bpy.types) if 'moonray' in n.lower()}, 'operators': set(dir(bpy.ops.moonray)),
            'panels': compatible, 'properties': owned, 'handlers': handlers, 'menus': menus}


before = state()
harness.start_in_dir(register=False)
import moonray_hydra  # noqa: E402
failures, kernel32 = [], ctypes.windll.kernel32
has_feature = kernel32.IsProcessorFeaturePresent
kernel32.IsProcessorFeaturePresent = lambda feature: feature != 40 and has_feature(feature)
try:
    moonray_hydra.register()
    failures.append('registers without AVX2')
except RuntimeError as e:
    print('Without AVX2:', e)
if state() != before:
    failures.append('leaves something behind without AVX2')
kernel32.IsProcessorFeaturePresent = has_feature
moonray_hydra.register()
from moonray_hydra import camera, objects, panels, settings  # noqa: E402

registered, path = state(), os.environ['PATH']
for group in (settings.MoonRaySettings, *objects.CLASSES, camera.MoonRayCameraSettings, panels.MoonRayAOV,
              panels.MoonRayDisplayFilter):
    failures += [f'{group.__name__}.{p.identifier} has no tooltip' for p in group.bl_rna.properties
                 if not p.description and p.identifier not in ('rna_type', 'name', 'filters', 'filter_index')]
for name in registered['operators']:
    if getattr(bpy.ops.moonray, name).get_rna_type().description in ('', '(undocumented operator)'):
        failures.append(f'moonray.{name} has no tooltip')

for _ in range(2):
    moonray_hydra.unregister()
    failures += [f'left after unregister: {kind} {sorted(map(str, now - before[kind]))}'
                 for kind, now in state().items() if now - before[kind]]
    moonray_hydra.register()
    failures += [f'differs after registering again: {kind}' for kind, now in state().items() if now != registered[kind]]
if os.environ['PATH'] != path:
    failures.append('PATH grows with every registration')
harness.finish(failures)
