# Checkpoints, resuming and one frame split across machines:
#   blender.exe -b --factory-startup --python tests\blender_partial.py -- <addon_parent> <out_dir> [exec mode]
# A render resumed from a checkpoint with a quarter of the samples must be as close to a render in one go as noise
# allows, in every pass, several times in one process and on two frames; unusable checkpoints must start afresh and
# leave a copy; merged shares must be less noisy than each. Writes <out_dir>/partial_*.exr and checkpoints.
import math
import shutil
import subprocess
import sys
from pathlib import Path

import bpy
import numpy as np
import OpenImageIO as oiio

sys.path.insert(0, str(Path(__file__).parent))
import harness  # noqa: E402

out_dir, *extra = harness.start_in_dir()
import moonray_hydra  # noqa: E402
from moonray_hydra import partial  # noqa: E402

scene = bpy.context.scene
s, r, layer = scene.moonray, scene.render, scene.view_layers[0]
r.engine = 'HYDRA_MOONRAY'
r.resolution_x, r.resolution_y = 100, 76  # not a multiple of MoonRay's 8 pixel tiles
r.image_settings.media_type = 'MULTI_LAYER_IMAGE'
r.image_settings.color_depth = '32'
s.execution_mode = extra[0] if extra else 'auto'
s.denoise = False
layer.use_pass_z = layer.use_pass_normal = layer.use_pass_diffuse_color = layer.use_pass_diffuse_direct = True
layer.use_pass_cryptomatte_object = True
bpy.data.lights['Light'].shadow_soft_size = 1.5
bpy.ops.mesh.primitive_plane_add(size=20, location=(0, 0, -1))

failures = []


def check(ok, message):
    if not ok:
        failures.append(message)


def render(name, samples=16):
    path = out_dir / f'partial_{name}.exr'
    s.pixel_samples = samples
    harness.render(path)
    return {k.split('.', 1)[1]: v for k, v in harness.read_exr(path)[0].items()}


def error(a, b, channel='Combined.G'):
    return float(np.sqrt(np.mean((a[channel] - b[channel]) ** 2)))


def compare(name, image, reference, limit):
    check(image.keys() - {'Samples.X'} == reference.keys(), f'{name}: other passes: {image.keys() ^ reference.keys()}')
    for c in ('Combined.R', 'Combined.G', 'Combined.B', 'Diffuse Color.G', 'Diffuse Direct.G', 'Normal.Z'):
        e = error(image, reference, c)
        check(e < limit, f'{name}: {c} differs by {e:.4f} (at most {limit:.4f})')
    check(np.allclose(image['Combined.A'], reference['Combined.A'], atol=1e-3), f'{name}: alpha differs')
    near = np.isfinite(reference['Depth.Z']) & (reference['Depth.Z'] < 1e6)
    depth = np.abs(image['Depth.Z'] - reference['Depth.Z'])[near]
    check(np.median(depth) < 0.02, f'{name}: depth differs by {np.median(depth)}')
    same = image['CryptoObject00.r'] == reference['CryptoObject00.r']
    check(same.mean() > 0.97, f'{name}: cryptomatte ids differ in {1 - same.mean():.1%}')
    cover = np.abs(image['CryptoObject00.g'] - reference['CryptoObject00.g'])[same]
    check(cover.max() < 0.25, f'{name}: cryptomatte coverage differs by {cover.max():.3f}')


def samples_in(path):
    return oiio.ImageInput.open(str(path)).spec().getattribute('progressCheckpointTileSamples')


reference = render('reference')
noisy = render('noisy', 8)
limit = 0.75 * error(noisy, reference)  # what a resume that lost the first or the second part would exceed

# --- checkpoints ---
s.use_checkpoint = True
s.checkpoint_path = str(out_dir / 'checkpoints/####.exr')
files = {f: out_dir / f'checkpoints/{f:04d}.exr' for f in (1, 2)}
compare('checkpointed', render('checkpointed'), reference, limit)
check(samples_in(files[1]) == 16 * 16 * 64, f'the last checkpoint has {samples_in(files[1])} samples per tile')

s.use_resume = True
for frame in (1, 2, 1):  # twice in one process, and another frame between
    scene.frame_set(frame)
    s.use_resume = False
    render(f'part_{frame}', 8)
    check(samples_in(files[frame]) == 8 * 8 * 64, f'frame {frame}: no checkpoint of the part')
    part = files[frame].read_bytes()
    s.use_resume = True
    compare(f'resumed_{frame}', render(f'resumed_{frame}'), reference, limit)
    check(samples_in(files[frame]) == 16 * 16 * 64, f'frame {frame}: the resumed render wrote no checkpoint')
    check(Path(f'{files[frame]}.bak').read_bytes() == part, f'frame {frame}: the old checkpoint was not kept')
scene.frame_set(1)
finished = render('finished_a')
check(error(finished, render('finished_b')) < 1e-4, 'resuming a finished frame changes it')

# Many short steps: a resumed frame must not end before it has all its samples, also where tiles stick out of the image.
get_render_settings = moonray_hydra.MoonRayHydraRenderEngine.get_render_settings
moonray_hydra.MoonRayHydraRenderEngine.get_render_settings = lambda self, kind: get_render_settings(self, kind) | {
    'moonray:sceneVariable:checkpoint_mode': 1, 'moonray:sceneVariable:checkpoint_quality_steps': 2}
s.use_resume = False
render('steps_part', 8)
s.use_resume = True
render('steps')
check(samples_in(files[1]) == 16 * 16 * 64, f'a frame resumed in short steps ended at {samples_in(files[1]) / 64}')
moonray_hydra.MoonRayHydraRenderEngine.get_render_settings = lambda self, kind: get_render_settings(self, kind) | {
    'moonray:sceneVariable:checkpoint_mode': 0}

# Another program has the file open while the frame ends, then lets go.
s.use_resume = False
render('locked_part', 8)
s.use_resume = True
reader = subprocess.Popen(['powershell', '-NoProfile', '-Command', f"$f = [IO.File]::Open('{files[1]}', 'Open', 'Read', "
                           "'Read'); 'open'; Start-Sleep 4; $f.Close()"], stdout=subprocess.PIPE, text=True)
reader.stdout.readline()
render('locked')
reader.wait()
check(samples_in(files[1]) == 16 * 16 * 64, 'the last checkpoint was lost while another program read the file')

# The resumed part alone: an image with the first part blackened in the checkpoint must come out darker.
s.use_resume = False
render('part', 8)
path = str(files[1])
source = oiio.ImageBuf(path)
black = oiio.ImageBufAlgo.mul(source, [0.0 if c.startswith('checkpoint_beauty') else 1.0
                                       for c in source.spec().channelnames])
source.clear()  # closes the file
check(black.write(path, oiio.FLOAT), 'could not blacken the checkpoint')
s.use_resume = True
ratio = render('blackened')['Combined.G'].mean() / reference['Combined.G'].mean()
check(abs(ratio - 0.75) < 0.05, f'the checkpoint has not a quarter of the weight: {ratio:.3f} of the light, not 0.75')


def unusable(name, change=None, restore=None):
    before = files[1].read_bytes()
    if change:
        change()
    render(f'unusable_{name}')
    check(Path(f'{files[1]}.bak').read_bytes() == (before if name != 'truncated' else before[:len(before) // 2]),
          f'{name}: the old checkpoint was not kept')
    if restore:
        restore()
    check(samples_in(files[1]) == 16 * 16 * 64, f'{name}: no new checkpoint')


unusable('truncated', lambda: files[1].write_bytes(files[1].read_bytes()[:files[1].stat().st_size // 2]))
unusable('size', lambda: setattr(r, 'resolution_x', 132), lambda: setattr(r, 'resolution_x', 100))
render('back')
unusable('passes', lambda: setattr(layer, 'use_pass_position', True),
         lambda: setattr(layer, 'use_pass_position', False))

# Adaptive sampling, and a second view layer with a file of its own.
s.sampling_mode, s.min_adaptive_samples, s.max_adaptive_samples = 'adaptive', 16, 64
s.target_adaptive_error, s.use_resume = 0.01, False
other = scene.view_layers.new('Other')
render('adaptive_part')
s.max_adaptive_samples, s.use_resume = 256, True
compare('adaptive', render('adaptive_resumed'), reference, limit)
made = sorted(p.name for p in files[1].parent.glob('0001_*.exr'))
check(made == ['0001_Other.exr', '0001_ViewLayer.exr'], f'checkpoints of the view layers: {made}')
scene.view_layers.remove(other)
s.use_checkpoint, s.sampling_mode = False, 'uniform'
after = render('after_adaptive', 4)  # fewer samples than were resumed from
check(math.isclose(after['Combined.G'].mean(), reference['Combined.G'].mean(), rel_tol=0.05),
      'an ordinary render after an adaptive resume lacks samples')

# A time limit ends the frame early, with a checkpoint and an image.
s.use_checkpoint = True
s.sampling_mode, s.use_resume, s.checkpoint_interval, s.checkpoint_time_cap = 'uniform', False, 0.1, 0.02
limited = render('limited', 200)
check(samples_in(files[1]) < 200 * 200 * 64, 'the time limit did not end the frame')
check(math.isclose(limited['Combined.G'].mean(), reference['Combined.G'].mean(), rel_tol=0.05), 'limited: wrong image')
s.use_checkpoint, s.checkpoint_time_cap = False, 0.0

# --- one frame on several machines ---
s.use_split, s.split_machines = True, 4
for mode in ('uniform', 'adaptive'):
    s.sampling_mode, s.min_adaptive_samples, s.max_adaptive_samples = mode, 64, 256
    shares, paths = [], []
    for s.split_machine in range(1, 5):
        name = f'{mode}_share{s.split_machine}'
        shares.append(render(name))
        paths.append(str(out_dir / f'partial_{name}.exr'))
    check(error(shares[0], shares[1]) > 1e-4, f'{mode}: the machines rendered the same samples')
    if mode == 'uniform':
        check(np.all(shares[0]['Samples.X'] == 64), f"samples of a share: {np.unique(shares[0]['Samples.X'])}")
    files_arg = [{'name': Path(p).name} for p in paths]
    check(bpy.ops.moonray.merge_shares(directory=str(out_dir), files=files_arg) == {'FINISHED'}, 'the operator failed')
    merged = {k.split('.', 1)[1]: v for k, v in
              harness.read_exr(out_dir / f'partial_{mode}_share1_merged.exr')[0].items()}
    # None of the merged samples are the reference's: expect 1.41 times its noise. noisy is at 1.73, a share at 2.24.
    compare(f'{mode}_merged', merged, reference, limit / 0.75)
    check(np.allclose(merged['Samples.X'], sum(i['Samples.X'] for i in shares)), f'{mode}: samples do not add up')
    each = np.mean([error(i, reference) for i in shares])
    check(error(merged, reference) < 0.75 * each, f'{mode}: merged {error(merged, reference)}, a share {each}')

shutil.copy(paths[0], out_dir / 'partial_copy.exr')
try:
    partial.merge([paths[0], str(out_dir / 'partial_copy.exr')], str(out_dir / 'partial_wrong.exr'))
    check(False, 'merged the same share twice')
except ValueError:
    pass

harness.finish(failures)
