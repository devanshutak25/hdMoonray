# Runs inside Blender for `tests/run.py --record`: runs a test script and writes the settings the extension sends to
# Hydra for each render to <out_dir>/record.json, {output file name: settings}.
#   blender.exe -b --factory-startup --python tests\record.py -- <addon_parent> <out_dir> <script>
# Renders take 1 sample, so the script's own checks may fail: that is reported, and is not an error.
import json
import runpy
import sys
import tempfile
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).parent))
import harness  # noqa: E402
from run import normalise, unique  # noqa: E402

out_dir, script = harness.start_in_dir(register=False)
import moonray_hydra  # noqa: E402

records, names = {}, {}
engine = moonray_hydra.MoonRayHydraRenderEngine
get_render_settings = engine.get_render_settings


def recorded(self, engine_type):
    settings = dict(get_render_settings(self, engine_type))
    names.update({f'{i.as_pointer():016X}': f'<{type(i).__name__} {i.name}>' for i in self._depsgraph.ids})
    output = 'preview' if self.is_preview else Path(bpy.context.scene.render.filepath).name
    records[unique(output, records)] = normalise(settings, names, (tempfile.gettempdir(), out_dir))
    return settings | {'moonray:sceneVariable:sampling_mode': 'uniform', 'moonray:sceneVariable:pixel_samples': 1}


engine.get_render_settings = recorded
sys.argv = [script, '--', *sys.argv[sys.argv.index('--') + 1:][:2]]
note = ''
try:
    runpy.run_path(script, run_name='__main__')
except (AssertionError, SystemExit) as e:
    if not isinstance(e, SystemExit) or e.code:
        note = f'; its own checks failed, which 1 sample can cause: {e!r:.100}'
finally:
    (out_dir / 'record.json').write_text(json.dumps(records, indent=1, sort_keys=True))
print(f'RECORDED {len(records)} renders{note}', flush=True)
