# Headless MoonRay render of Blender's factory scene (cube, light, camera):
#   blender.exe -b --factory-startup --python tests\blender_render.py -- <addon_parent_dir> <out.png>
import sys
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).parent))
import harness  # noqa: E402

out, = harness.start()

from pxr import Plug  # noqa: E402
plugin = Plug.Registry().GetPluginWithName('hd_moonray_debug')
assert plugin, "hd_moonray_debug plugin not registered"
plugin.Load()  # surfaces DLL load errors here instead of a silent Hydra fallback
assert plugin.isLoaded, "hd_moonray_debug failed to load"

scene = bpy.context.scene
scene.render.engine = 'HYDRA_MOONRAY'
scene.render.resolution_x, scene.render.resolution_y, scene.render.resolution_percentage = 320, 240, 100
scene.moonray.pixel_samples = 2
if out.lower().endswith('.exr'):
    scene.render.image_settings.file_format = 'OPEN_EXR'
harness.render(out)
print("MOONRAY_TEST_OK", out)
