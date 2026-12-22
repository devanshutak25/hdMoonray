# Color Ramp against Cycles along a strip: color modes, hue interpolations, alpha, hard steps.
#   blender.exe -b --factory-startup --python tests\blender_color_ramp.py -- <addon_parent> <out_dir>
import sys
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
import harness  # noqa: E402

out_dir, = harness.start_in_dir()
bpy.ops.wm.read_factory_settings(use_empty=True)
scene, failures = bpy.context.scene, []
r = scene.render
r.resolution_x, r.resolution_y, r.film_transparent = 256, 90, True
r.image_settings.file_format, r.image_settings.color_mode = 'OPEN_EXR', 'RGB'
r.image_settings.color_depth, scene.view_settings.view_transform = '32', 'Raw'
scene.cycles.samples, scene.cycles.use_denoising = 16, False
scene.cycles.pixel_filter_type, scene.moonray.pixel_filter = 'BOX', 'box'
scene.moonray.pixel_samples, scene.moonray.denoise, scene.moonray.pixel_filter_width = 4, False, 1
cam = scene.camera = bpy.data.objects.new('Cam', bpy.data.cameras.new('Cam'))
cam.data.type, cam.data.ortho_scale, cam.location = 'ORTHO', 1, (0, 0, 2)
scene.collection.objects.link(cam)

RAMPS = {
    'red_blue': ((0.1, (1, 0, 0, 1)), (0.9, (0, 0.1, 1, 0.2))),
    'wrap': ((0.0, (1, 0.8, 0, 0)), (1.0, (1, 0, 0.7, 1))),  # the near way crosses hue 0
    'three': ((0.0, (0.1, 0.6, 0.2, 1)), (0.4, (0.9, 0.9, 0.9, 0.5)), (1.0, (0.2, 0.1, 0.5, 0))),  # a grey: no hue
    'step': ((0.2, (0.8, 0.2, 0.1, 1)), (0.5, (0.1, 0.7, 0.3, 1)), (0.5, (0.1, 0.2, 0.9, 0)), (0.8, (1, 1, 0.2, 1))),
    'half_turn': ((0.0, (1, 0, 0, 1)), (1.0, (0, 1, 1, 1))),
    'dark': ((0.0, (0, 0, 0, 1)), (0.5, (0.3, 0.02, 0.01, 1)), (1.0, (2.0, 1.5, 0.5, 1)))}
CASES = [(mode, hue, name) for mode in ('HSV', 'HSL') for hue in ('NEAR', 'FAR', 'CW', 'CCW') for name in RAMPS]
CASES += [('RGB', kind, name) for kind in ('LINEAR', 'CONSTANT', 'EASE', 'B_SPLINE', 'CARDINAL')
          for name in ('three', 'step')]
ROWS = 8  # strips per image
STRIP = 90 // ROWS
for start in range(0, len(CASES), ROWS):
    for ob in [o for o in scene.objects if o != cam]:
        bpy.data.objects.remove(ob)
    shown = [(c, alpha) for c in CASES[start:start + ROWS] for alpha in (False, True)]
    for i, ((mode, kind, name), alpha) in enumerate(shown):
        bpy.ops.mesh.primitive_plane_add(size=1, location=(-0.25 + 0.5 * alpha, 0, 0))
        plane = bpy.context.object
        plane.scale = 0.5, STRIP / 256, 1
        plane.location.y = (45 - STRIP * (i // 2 + 0.5)) / 256
        mat = bpy.data.materials.new('Ramp')
        nodes, links = mat.node_tree.nodes, mat.node_tree.links
        nodes.clear()
        uv, xyz, ramp, emission, output = (nodes.new(f'ShaderNode{t}') for t in (
            'TexCoord', 'SeparateXYZ', 'ValToRGB', 'Emission', 'OutputMaterial'))
        band = ramp.color_ramp
        band.color_mode = mode
        setattr(band, 'interpolation' if mode == 'RGB' else 'hue_interpolation', kind)
        while len(band.elements) > 1:
            band.elements.remove(band.elements[-1])
        for k, (position, color) in enumerate(RAMPS[name]):
            e = band.elements[0] if k == 0 else band.elements.new(position)
            e.position, e.color = position, color
        links.new(uv.outputs['UV'], xyz.inputs[0])
        links.new(xyz.outputs['X'], ramp.inputs[0])
        links.new(ramp.outputs['Alpha' if alpha else 'Color'], emission.inputs['Color'])
        links.new(emission.outputs[0], output.inputs['Surface'])
        plane.data.materials.append(mat)
    ours, cycles = (np.stack([harness.read_exr(p)[0][c] for c in 'RGB'], axis=-1)
                    for p in harness.render_both(out_dir / f'ramps_{start}'))
    for i, ((mode, kind, name), alpha) in enumerate(shown):
        row, x = STRIP * (i // 2) + STRIP // 2, 128 * alpha
        a, b = ours[row, x + 2:x + 126], cycles[row, x + 2:x + 126]
        off = abs(a - b).max(axis=1)
        # A hard step: the pixel it is in may differ (Cycles' ramps are tables of 256 colours).
        off = np.sort(off)[:-2] if name == 'step' or kind == 'CONSTANT' else off
        name += ' alpha' * alpha
        text = f'{mode} {kind} {name}: off by {off.max():.3f} at most, {off.mean():.4f} on average'
        ok = off.max() < 0.03 and b.max() > 0
        print('ok  ' if ok else 'DIFF', text, flush=True)
        if not ok:
            failures.append(text)

harness.finish(failures)
