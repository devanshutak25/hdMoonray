# Display filters, light visibility and the data kept with Cryptomatte ids: renders the factory cube on a floor into
# multilayer EXRs and checks the passes against numpy on the passes they come from:
#   blender.exe -b --factory-startup --python tests\blender_display_filters.py -- <addon_parent> <out_dir>
# Every execution mode, then changes with a delegate that lives on (Persistent Data): a late filter, a resolution.
import sys
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
import harness  # noqa: E402

out_dir, = harness.start_in_dir()
from moonray_hydra import display_filters, passes  # noqa: E402

scene = bpy.context.scene
scene.render.engine = 'HYDRA_MOONRAY'
scene.render.resolution_x, scene.render.resolution_y = 157, 93  # tiles at the borders are partly outside
scene.render.image_settings.media_type = 'MULTI_LAYER_IMAGE'
scene.render.image_settings.color_depth = '32'
scene.moonray.pixel_samples = 4
scene.moonray.denoise = False
bpy.ops.mesh.primitive_plane_add(size=20, location=(0, 0, -1))
layer = scene.view_layers[0]
for flag in ('use_pass_combined', 'use_pass_z', 'use_pass_normal', 'use_pass_cryptomatte_object'):
    setattr(layer, flag, True)
layer.pass_cryptomatte_depth = 4
layer.moonray_crypto_data = {'NORMAL', 'POSITION', 'UV', 'COLOR'}
for name, kind, value in (("Visible", 'visibility', 'C[<T.><RS>]*[<R[DG]><TD>][LO]'), ("P", 'state', 'P'),
                          ("Broken", 'lpe', 'C<<')):
    aov = layer.moonray_aovs.add()
    aov.name, aov.kind = name, kind
    setattr(aov, 'state_variable' if kind == 'state' else 'expression', value)

picture = out_dir / 'filter_input.exr'
image = bpy.data.images.new('Input', 8, 8, float_buffer=True)
image.colorspace_settings.name = 'Non-Color'  # saved as they are: the filter shows the file's own values
image.pixels = [0.25, 0.5, 0.75, 1.0] * 64
image.filepath_raw, image.file_format = str(picture), 'OPEN_EXR'
image.save()


def add(cls, name, **values):
    f = layer.moonray_filters.add()
    f.type, f.name = cls + 'DisplayFilter', name
    for n, v in values.items():
        setattr(f, display_filters.prop(f.type, n), v)
    return f


add('ColorCorrect', 'Bright', exposure=1.0)
add('ColorCorrect', 'Grey', input='Bright', saturation=0.0)
add('Op', 'Sum', operation='add', input1='Combined', input2='Bright')
add('Convolution', 'Blur', kernel_type='box', kernel_size=5)
add('Clamp', 'NearDepth', input='Depth', max=(5, 5, 5))
add('Clamp', 'Lit', input='Visible')
add('Image', 'Picture', image_path=str(picture))
add('Clamp', 'Of Broken', input='Broken')  # MoonRay's fatal colour, not a crash
for cls in ('Dof', 'Halftone', 'Discretize', 'Ramp', 'Remap', 'RgbToFloat', 'RgbToHsv', 'Toon', 'Constant'):
    add(cls, cls)
add('Blend', 'Blend', input2='Normal', mask='Alpha')
add('Over', 'Over', input_bottom='Picture')
add('Shadow', 'Shadow', occluded='Combined', unoccluded='Bright')
add('TangentSpace', 'Tangent', input='Normal', dPds='Normal')
assert {f.type for f in layer.moonray_filters} == display_filters.FILTERS.keys()
assert not [(f.name, problem) for f, _, problem in passes.filters(layer) if problem]
failures = []


def check(what, got, want, tolerance=1e-3):
    error = np.abs(got - want).max()
    print(what, 'largest error', error)
    if not error <= tolerance:  # NaN fails too
        failures.append(f'{what}: {error}')


def render(name):
    path = out_dir / f'display_filters_{name}.exr'
    harness.render(path)
    exr, _ = harness.read_exr(path)

    def read(pass_name, channels='RGB'):
        return np.stack([exr[f'{layer.name}.{pass_name}.{c}'] for c in channels], -1)

    size = scene.render.resolution_y, scene.render.resolution_x
    combined = read('Combined')
    assert combined.shape[:2] == size, combined.shape
    check(f'{name} exposure', read('Bright'), combined * 2)
    grey = read('Grey')
    check(f'{name} chained', grey.max(-1), grey.min(-1))
    check(f'{name} sum', read('Sum'), combined * 3)
    padded = np.pad(combined, ((2, 2), (2, 2), (0, 0)))
    blur = sum(padded[y:y + size[0], x:x + size[1]] for y in range(5) for x in range(5)) / 25
    check(f'{name} blur', read('Blur')[2:-2, 2:-2], blur[2:-2, 2:-2])  # borders are clamped
    check(f'{name} depth', read('NearDepth')[..., 0], np.clip(read('Depth', 'Z')[..., 0], 0, 5))
    check(f'{name} picture', read('Picture'), np.array([0.25, 0.5, 0.75]))
    visible = read('Visible', 'X')[..., 0]
    check(f'{name} visibility filtered', read('Lit')[..., 0], visible)
    if not (visible.min() >= 0 and visible.max() <= 1 and np.ptp(visible) > 0.5):
        failures.append(f'{name}: visibility from {visible.min()} to {visible.max()}')
    coverage = read('CryptoObject00', 'g')[..., 0]
    check(f'{name} crypto coverage over 1', np.maximum(coverage, 1), 1, 1e-4)  # no path is counted twice
    whole = coverage > 0.9999  # one object fills the pixel
    assert whole.any()
    check(f'{name} crypto normal', read('CryptoNormal00', 'XYZ')[whole], read('Normal', 'XYZ')[whole], 1e-2)
    check(f'{name} crypto position', read('CryptoPosition00', 'XYZ')[whole], read('P')[whole], 1e-2)
    check(f'{name} crypto colour', read('CryptoColor00')[whole], combined[whole], 1e-2)
    assert np.isfinite(read('CryptoUV03', 'UV')).all()
    return read


for mode in ('scalar', 'vectorized', 'xpu'):
    scene.moonray.execution_mode = mode
    render(mode)

scene.moonray.execution_mode = 'auto'
scene.render.use_persistent_data = True
render('kept')
add('ColorCorrect', 'Late', exposure=-1.0)
read = render('late')
check('late filter', read('Late'), read('Combined') / 2)
layer.moonray_filters[0].ColorCorrect_offset = (0.0, 0.0, 0.0)  # the same filter again
scene.render.resolution_x, scene.render.resolution_y = 211, 120
render('resized')
layer.moonray_use_filters = False
harness.render(out_dir / 'display_filters_off.exr')
channels = harness.read_exr(out_dir / 'display_filters_off.exr')[0]
assert not any('.Bright.' in c for c in channels)
harness.finish(failures)
