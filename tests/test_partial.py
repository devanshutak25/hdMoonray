# Checkpoint paths and checks, the split of the samples and the maths of merging (dcc/blender/moonray_hydra/partial.py)
# without Blender; needs numpy:
#   python tests/test_partial.py
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace as NS

import numpy as np
from plain import load

partial, = load('partial')
assert 'bpy' not in sys.modules


def raises(function, *args):
    try:
        function(*args)
    except ValueError:
        return True
    return False


# --- checkpoints ---
assert partial.checkpoint_path('//c/####.exr') == '//c/####.exr'
assert partial.checkpoint_path('//c/shot.EXR') == '//c/shot_####.exr'
assert partial.checkpoint_path('//c/shot_##', 'View Layer.001') == '//c/shot_##_View_Layer_001.exr'


def spec(channels, **attributes):
    return NS(width=64, height=48, channelnames=channels, getattribute=attributes.get)


made = dict(progressCheckpointTileSamples=640)
names = ('checkpoint_beauty.R', 'lpe:C<RD>.+[<L.>O].R', 'shader:D.albedo.G', 'cameraDepth', 'Cryptomatte01.R')
aovs = ('color', 'lpe:C<RD>.+[<L.>O]', 'shader:D.albedo', 'cameraDepth', 'cryptomatte:1', 'cryptomatte:uv:0',
        'displayFilter:{}')
check = lambda s, size=(64, 48), adaptive=False, aovs=aovs: partial._mismatch(s, size, adaptive, aovs)
assert check(spec(names, **made)) is None and check(spec(names, **made), adaptive=True) is None
assert 'MoonRay' in check(spec(names))
assert 'resolution' in check(spec(names, **made), size=(128, 48))
assert 'adaptive' in check(spec(names, **made, adaptiveSamplingV1=(16, 64, 1)))
assert check(spec(names, **made, adaptiveSamplingV1=(16, 64, 1)), adaptive=True) is None
assert 'cryptomatte:2' in check(spec(names, **made), aovs=('cryptomatte:2',))
assert 'camera' in check(spec(names, **made), aovs=('camera',))  # not a prefix of cameraDepth

with tempfile.TemporaryDirectory() as folder:
    path = Path(folder) / 'new' / '0001.exr'
    problems = [None, "it is incomplete"]
    partial.resume_problem = lambda *args: problems.pop(0)
    assert partial.start_checkpoint(str(path), True, 'checks') == (False, None) and path.parent.is_dir()
    path.write_text('first')
    assert partial.start_checkpoint(str(path), True, 'checks') == (True, None)
    assert path.read_text() == 'first' and Path(f'{path}.bak').read_text() == 'first'
    path.write_text('second')
    assert partial.start_checkpoint(str(path), True, 'checks') == (False, "it is incomplete")
    assert not path.exists() and Path(f'{path}.bak').read_text() == 'second'
    path.write_text('third')
    assert partial.start_checkpoint(str(path), False, 'checks') == (False, None)  # not asked to resume
    assert not path.exists() and Path(f'{path}.bak').read_text() == 'third'

    # one that couldn't replace the file while it was in use
    part = Path(f'{path}{partial.PART}')
    for usable in (True, False):
        path.write_text('old')
        part.write_text('new')
        partial.resume_problem = lambda p, *args: None if usable or p == str(path) else "it is incomplete"
        assert partial.start_checkpoint(str(path), True, 'checks') == (True, None)
        assert path.read_text() == ('new' if usable else 'old') and part.exists() != usable

# --- shares ---
for machines in range(2, 20):
    for samples in range(1, 40):
        n = partial.share_sampling(machines, samples, 16, 4096, 10)['pixel_samples']
        assert n ** 2 * machines >= samples ** 2 and (n == 1 or (n - 1) ** 2 * machines < samples ** 2)
assert partial.share_sampling(4, 8, 17, 4096, 10) == {
    'pixel_samples': 4, 'min_adaptive_samples': 5, 'max_adaptive_samples': 1024, 'target_adaptive_error': 20}

assert partial.check_shares({'a': '1/2', 'b': '2/2'}) is None
assert '2, 4 of 4' in partial.check_shares({'a': '1/4', 'b': '3/4'})
assert partial.check_shares({'a': '1/2', 'b': None})
assert raises(partial.check_shares, {'a': '1/2'})
assert raises(partial.check_shares, {'a': '1/2', 'b': '1/2'})
assert raises(partial.check_shares, {'a': '1/2', 'b': '2/3'})

# --- merging ---
pixel = lambda *v: np.array(v, np.float32).reshape(1, 1, -1)
weight = lambda v: np.full((1, 1), v, np.float32)
assert np.allclose(partial.combine([pixel(1, 2), pixel(5, 6)], [weight(1), weight(3)]), pixel(4, 5))
assert np.allclose(partial.combine([pixel(np.inf), pixel(5)], [weight(0), weight(3)]), 5)  # no samples, no say
assert np.allclose(partial.combine([pixel(1), pixel(5)], [weight(0), weight(0)]), 0)
assert partial.combine([pixel(np.inf), pixel(3)], [weight(1), weight(1)], nearest=True) == 3

# ids 7 and 9 in both; -2 pushes the least covered out
a, b = pixel(7, 0.6, 9, 0.4), pixel(9, 0.7, -2, 0.3)
assert np.allclose(partial.combine_cryptomatte([a, b], [weight(1), weight(1)]), pixel(9, 0.55, 7, 0.3))
assert np.allclose(partial.combine_cryptomatte([a, a], [weight(4), weight(8)]), a)
assert np.allclose(partial.combine_cryptomatte([pixel(7, 1, 0, 0), pixel(0, 0, 0, 0)], [weight(1), weight(1)]),
                   pixel(7, 0.5, 0, 0))

assert partial._pass('ViewLayer.001.Diffuse Color.R') == ('ViewLayer.001', 'Diffuse Color')
assert partial._pass('R') == ('', '') and partial._matte('CryptoAsset02') == 'CryptoAsset'
assert partial._matte('Combined') is None
assert sorted(['L.C01.r', 'L.C00.a', 'L.C00.b', 'L.C00.g', 'L.C00.r'], key=partial._order) == \
    ['L.C00.r', 'L.C00.g', 'L.C00.b', 'L.C00.a', 'L.C01.r']
print('partial renders OK')
