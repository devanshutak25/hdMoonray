# Partial renders: checkpoints of a frame that a later render goes on from, and one frame split across machines, whose
# images are merged here. No bpy: tests/test_partial.py runs in plain Python. OpenImageIO is imported on use.
#
# MoonRay's render driver writes and reads the checkpoints (RndrRenderer::setCheckpoint). With num_machines and
# machine_id every machine renders the whole frame, with samples of its own: samples i * num_machines + machine_id of
# the sequence. So a share is a complete, noisier image, and the merged one is their mean by samples per pixel.
import math
import os
import re
from pathlib import Path

import numpy as np

SAMPLES_PASS = 'Samples'  # samples per pixel, in the shares
SHARE = 'moonray/share'  # metadata of the shares: "<machine>/<machines>"
PART = '.part.exr'  # added to a checkpoint's path while MoonRay writes it (RenderOutputWriter.cc)
_FRAME = 'Frame'  # metadata: Blender's stamp, on by default


# --- checkpoints ---------------------------------------------------------------------------------------------

def checkpoint_path(path, layer=None):
    """The path setting with a frame number (frames mustn't go on from each other's checkpoints), the view layer's name
    if it isn't the only one, and the extension MoonRay needs."""
    stem = re.sub(r'\.exr$', '', path, flags=re.I)
    if '#' not in stem:
        stem += '_####'
    if layer is not None:
        stem += '_' + re.sub(r'[^\w-]', '_', layer)
    return stem + '.exr'


def resume_problem(path, size, adaptive, aovs):
    """Why a render can't go on from a checkpoint, or None. MoonRay checks less, and only reports on the console.
    aovs: the hdMoonray AOVs this render has. That the scene is still the same can't be checked."""
    import OpenImageIO as oiio
    file = oiio.ImageInput.open(path)
    if file is None:
        oiio.geterror()  # or OpenImageIO prints it on exit
        return "it can't be read"
    try:
        spec = file.spec()
        problem = _mismatch(spec, size, adaptive, aovs)
        # MoonRay doesn't notice missing pixels.
        step = 64
        if not problem and any(file.read_scanlines(y, min(y + step, spec.y + spec.height), 0, 0, spec.nchannels,
                                                   oiio.FLOAT) is None
                               for y in range(spec.y, spec.y + spec.height, step)):
            problem = "it is incomplete"
        return problem
    finally:
        file.close()


def _mismatch(spec, size, adaptive, aovs):
    if spec.getattribute('progressCheckpointTileSamples') is None:
        return "it isn't a MoonRay checkpoint"
    # Blender's render border arithmetic is in single precision: allow for its rounding.
    if max(abs(spec.width - size[0]), abs(spec.height - size[1])) > 1:
        return f"it has another resolution ({spec.width} x {spec.height})"
    if not adaptive and spec.getattribute('adaptiveSamplingV1') is not None:
        return "it was rendered with adaptive sampling"
    for aov in aovs:
        # MoonRay computes display filters again. It checks the data kept with Cryptomatte ids itself.
        if aov == 'color' or re.match(r'displayFilter:|cryptomatte:\D', aov):
            continue
        name = re.sub(r'^cryptomatte:(\d+)$', lambda m: f'Cryptomatte{int(m[1]):02d}', aov)
        if not any(c == name or c.startswith(name + '.') for c in spec.channelnames):
            return f"it has no {aov}"
    return None


def start_checkpoint(path, resume, *check):
    """Prepares for writing a checkpoint: (go on from it, why not or None). The checkpoint that is there is about to be
    overwritten: it is kept as <path>.bak. *check: as for resume_problem()."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    # A newer one that MoonRay couldn't put in place, because the file was in use.
    if os.path.exists(path + PART) and not resume_problem(path + PART, *check):
        os.replace(path + PART, path)
    if not os.path.exists(path):
        return False, None
    problem = resume_problem(path, *check) if resume else None
    go_on = resume and not problem
    backup = path + '.bak'
    if go_on:
        import shutil
        shutil.copyfile(path, backup)
    else:
        os.replace(path, backup)
    return go_on, problem


# --- one frame on several machines ---------------------------------------------------------------------------

def share_sampling(machines, pixel_samples, min_samples, max_samples, target_error):
    """The sampling settings of one machine so that all together take at least the samples asked for."""
    return {'pixel_samples': math.isqrt(-(-pixel_samples ** 2 // machines) - 1) + 1,  # samples per pixel are squares
            'min_adaptive_samples': -(-min_samples // machines),
            'max_adaptive_samples': -(-max_samples // machines),
            # The error of a mean falls with the square root of its samples.
            'target_adaptive_error': target_error * math.sqrt(machines)}


def combine(images, weights, nearest=False):
    """The weighted mean of images (height, width, channels), weights (height, width). nearest: the least values
    instead, for depth: MoonRay keeps the nearest of a pixel's samples."""
    if nearest:
        return np.minimum.reduce(images)
    total = np.sum(weights, axis=0, dtype=np.float64)[..., None]
    out = np.zeros(images[0].shape, np.float64)
    for image, weight in zip(images, weights):
        w = weight[..., None]
        out += np.where(w > 0, image, 0) * w
    return (out / np.where(total > 0, total, 1)).astype(np.float32)


def combine_cryptomatte(images, weights):
    """The same for all layers of a Cryptomatte, (height, width, 4 * layers): pairs of an id and its coverage."""
    height, width, channels = images[0].shape
    total = np.sum(weights, axis=0, dtype=np.float64)
    total = np.where(total > 0, total, 1)
    ids = np.concatenate([i[..., 0::2] for i in images], axis=2)
    cover = np.concatenate([i[..., 1::2] * (w / total)[..., None] for i, w in zip(images, weights)], axis=2)
    order = np.argsort(ids, axis=2)
    ids, cover = np.take_along_axis(ids, order, 2), np.take_along_axis(cover, order, 2)
    for k in range(1, ids.shape[2]):  # add up each run of the same id in its last place
        same = ids[..., k] == ids[..., k - 1]
        cover[..., k] += np.where(same, cover[..., k - 1], 0)
        cover[..., k - 1] = np.where(same, 0, cover[..., k - 1])
    order = np.argsort(-cover, axis=2)[..., :channels // 2]
    out = np.zeros((height, width, channels), np.float32)
    out[..., 1::2] = np.take_along_axis(cover, order, 2)
    out[..., 0::2] = np.where(out[..., 1::2] > 0, np.take_along_axis(ids, order, 2), 0)
    return out


def _pass(channel):
    """(view layer, pass) of a channel in Blender's EXRs: ViewLayer.Diffuse Color.R, or R in a plain image."""
    layer, _, name = channel.rpartition('.')[0].rpartition('.')
    return layer, name


def _matte(name):
    """The Cryptomatte a pass is a layer of (CryptoObject00), or None."""
    m = re.fullmatch(r'(Crypto(?:Object|Material|Asset))\d\d', name)
    return m and m[1]


def _read(path):
    """([spec of each part], {channel: 2D array})"""
    import OpenImageIO as oiio
    file = oiio.ImageInput.open(path)
    if file is None:
        raise ValueError(f"{path} can't be read: {oiio.geterror()}")
    try:
        specs, channels = [], {}
        while file.seek_subimage(len(specs), 0):
            spec = file.spec()
            pixels = file.read_image(oiio.FLOAT)
            if pixels is None:
                raise ValueError(f"{path} is incomplete: {file.geterror()}")
            pixels = pixels.reshape(spec.height, spec.width, spec.nchannels)
            channels.update({name: pixels[..., i] for i, name in enumerate(spec.channelnames)})
            specs.append(oiio.ImageSpec(spec))
        file.geterror()  # the seek past the last part
        return specs, channels
    finally:
        file.close()


def _attribute(specs, name):
    return next((v for v in (s.getattribute(name) for s in specs) if v is not None), None)


def check_shares(shares):
    """What is missing, or None. shares: {path: SHARE metadata or None}. ValueError if they don't belong together."""
    if len(shares) < 2:
        raise ValueError("Select the images of two or more machines")
    if None in shares.values():
        return "Not every image says which machine rendered it: merged all the same"
    machine, machines = zip(*(map(int, s.split('/')) for s in shares.values()))
    if len(set(machines)) > 1:
        raise ValueError(f"The images are from frames split across {' and '.join(map(str, sorted(set(machines))))} "
                         "machines")
    if len(set(machine)) < len(machine):
        # The same samples again: they would count twice and add nothing.
        raise ValueError("Two images are from the same machine (Machine must differ on each)")
    missing = sorted(set(range(1, machines[0] + 1)) - set(machine))
    return f"Merged without machine {', '.join(map(str, missing))} of {machines[0]}" if missing else None


def group_frames(paths):
    """[[paths of a frame's shares], ...], by the frame number in their metadata."""
    import OpenImageIO as oiio
    frames = {}
    for path in paths:
        file = oiio.ImageInput.open(path)
        if file is None:
            raise ValueError(f"{path} can't be read: {oiio.geterror()}")
        frames.setdefault(file.spec().getattribute(_FRAME), []).append(path)
        file.close()
    return list(frames.values())


def merge(paths, out):
    """Merges the shares of one frame into the EXR out, laid out like the first. Returns a warning or None; ValueError
    if they can't be merged.
    shortcut: holds all shares in memory; read them pass by pass if that gets too much.
    shortcut: every pass but depth and Cryptomatte is a mean; custom AOVs with another filter need a rule here."""
    import OpenImageIO as oiio
    specs, first = _read(paths[0])
    images, shares = [first], {paths[0]: _attribute(specs, SHARE)}
    for path in paths[1:]:
        other, channels = _read(path)
        if channels.keys() != first.keys() or [(s.width, s.height) for s in other] != \
                [(s.width, s.height) for s in specs]:
            raise ValueError(f"{path} has other passes or another size than {paths[0]}")
        images.append(channels)
        shares[path] = _attribute(other, SHARE)
    warning = check_shares(shares)

    groups = {}  # channels merged together
    for channel in first:
        layer, name = _pass(channel)
        groups.setdefault((layer, _matte(name) or name), []).append(channel)
    merged = {}
    for (layer, name), channels in groups.items():
        counts = [c for c in first if _pass(c) == (layer, SAMPLES_PASS)]
        stacks = [np.stack([i[c] for c in sorted(channels, key=_order)], axis=2) for i in images]
        weights = [i[counts[0]] if counts else np.ones(stacks[0].shape[:2], np.float32) for i in images]
        if name == SAMPLES_PASS:
            result = np.sum(stacks, axis=0)
        elif _matte(name + '00'):
            result = combine_cryptomatte(stacks, weights)
        else:
            result = combine(stacks, weights, nearest=name == 'Depth')
        merged.update({c: result[..., i] for i, c in enumerate(sorted(channels, key=_order))})

    for spec in specs:
        spec.erase_attribute(SHARE)
    part = str(Path(out).with_suffix('.part.exr'))  # never half a file under the final name
    file = oiio.ImageOutput.create(part)
    ok = file is not None and file.open(part, tuple(specs))
    for i, spec in enumerate(specs):
        ok = ok and (i == 0 or file.open(part, spec, 'AppendSubimage')) and \
            file.write_image(np.ascontiguousarray(np.stack([merged[c] for c in spec.channelnames], axis=2)))
    if not (ok and file.close()):
        raise ValueError(f"Can't write {out}: {file.geterror() if file else oiio.geterror()}")
    os.replace(part, out)
    return warning


def _order(channel):
    """Sorts the channels of a pass, and of all layers of a Cryptomatte, by layer, then r, g, b, a."""
    name, _, c = channel.rpartition('.')
    return name, 'rgba'.find(c.lower()), c
