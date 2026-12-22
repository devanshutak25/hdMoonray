# Renders a .blend with MoonRay, every built-in pass and three custom AOVs, into a multilayer EXR:
#   blender.exe -b --factory-startup <scene.blend> --python tests\blender_aovs.py -- <addon_dir> <out.exr>
# (--factory-startup keeps an installed copy of the extension from registering alongside this one.)
import sys
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).parent))
import harness  # noqa: E402

out, = harness.start()
import moonray_hydra  # noqa: E402

scene = bpy.context.scene
scene.render.engine = 'HYDRA_MOONRAY'
scene.render.resolution_x = scene.render.resolution_y = 256
scene.moonray.pixel_samples = 4
scene.moonray.denoise = False
layer = scene.view_layers[0]
for flag, *_ in moonray_hydra.BUILTIN_PASSES:
    setattr(layer, flag, True)
for name, kind, value in (("StateN", 'state', 'N'), ("MatAlbedo", 'shader', 'albedo'), ("LpeDiffuse", 'lpe', 'CD[<L.>O]')):
    aov = layer.moonray_aovs.add()
    aov.name, aov.kind = name, kind
    if kind == 'state':
        aov.state_variable = value
    else:
        aov.expression = value

scene.render.image_settings.media_type = 'MULTI_LAYER_IMAGE'  # Blender 5: selects OPEN_EXR_MULTILAYER
harness.render(out)
print("MOONRAY_TEST_OK", out)
