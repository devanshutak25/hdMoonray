# Headless MoonRay render of Blender's factory scene (cube, light, camera), to <out_dir>/render.exr, then a frame that
# can't start, whose error the operator has to raise, and one that can again:
#   blender.exe -b --factory-startup --python tests\blender_render.py -- <addon_parent> <out_dir>
import sys
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).parent))
import harness  # noqa: E402

out_dir, = harness.start_in_dir()

from pxr import Plug  # noqa: E402
plugin = Plug.Registry().GetPluginWithName('hd_moonray_debug')
assert plugin, "hd_moonray_debug plugin not registered"
plugin.Load()  # surfaces DLL load errors here instead of a silent Hydra fallback
assert plugin.isLoaded, "hd_moonray_debug failed to load"

scene = bpy.context.scene
scene.render.engine = 'HYDRA_MOONRAY'
scene.render.resolution_x, scene.render.resolution_y, scene.render.resolution_percentage = 320, 240, 100
scene.moonray.pixel_samples = 2
scene.render.image_settings.file_format = 'OPEN_EXR'
harness.render(out_dir / 'render.exr')

import moonray_hydra  # noqa: E402
engine = moonray_hydra.MoonRayHydraRenderEngine
get_render_settings = engine.get_render_settings


def get_failing_settings(*args):  # what the extension itself never sends: camera.py checks the file
    return {**get_render_settings(*args), 'moonray:camera:pixel_sample_map': 'no such file.exr'}


scene.moonray.sampling_mode = 'uniform'
if moonray_hydra._last_render_error():
    for scene.render.use_persistent_data in (False, True):
        engine.get_render_settings, error = get_failing_settings, 'none'
        try:
            bpy.ops.render.render()
        except RuntimeError as e:
            error = str(e)
        assert "MoonRay couldn't render the frame" in error and 'no such file.exr' in error, error
        engine.get_render_settings = get_render_settings
        harness.render(out_dir / 'after.exr')
else:
    print("This delegate is too old to tell why a frame doesn't start")
print("MOONRAY_TEST_OK")
