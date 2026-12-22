# Blender images as MoonRay textures (dcc/blender/moonray_hydra/images.py) without Blender:
#   python tests/test_images.py
import sys
import tempfile
import types
from pathlib import Path
from types import SimpleNamespace as NS

from plain import load

images, = load('images')
assert 'bpy' not in sys.modules
bpy = types.ModuleType('bpy')
bpy.path = NS(abspath=lambda path, library=None: path.replace('//', 'C:/scene/'),
              display_name_from_filepath=lambda path: Path(path).stem)
sys.modules['bpy'] = bpy


def image(source='FILE', path='//wood.png', data=None, dirty=False, is_float=False, space='sRGB', size=(1, 1)):
    pixels = NS(foreach_get=lambda out: out.fill(0.5))
    return NS(name='Wood', source=source, filepath=path, filepath_raw=path, packed_file=data and NS(data=data),
              is_dirty=dirty, is_float=is_float, library=None, file_format='PNG', size=size, channels=4, pixels=pixels,
              colorspace_settings=NS(name=space))


def ask(fn, *args, **kw):
    """(result, warnings)"""
    warnings = []
    return fn(image(*args, **kw) if args or kw else None, warnings.append), warnings


# Saved files: where they are; the ImageMap also learns whether to decode sRGB
wood = {'asset': 'C:/scene/wood.png'}
assert ask(images.texture, 'FILE') == (wood, [])
assert ask(images.image_map, 'FILE') == ({'texture': wood, 'gamma': 'on'}, [])
assert ask(images.image_map, space='Non-Color')[0]['gamma'] == 'off'

# UDIM tiles: only an ImageMap reads them
for path in ('//t.<UDIM>.exr', '//t.1001.exr'):
    assert ask(images.image_map, 'TILED', path)[0]['texture'] == {'asset': 'C:/scene/t.<UDIM>.exr'}
result, warnings = ask(images.texture, 'TILED', '//t.<UDIM>.exr')
assert result is None and len(warnings) == 1 and 'tiled' in warnings[0], warnings

# What MoonRay can't read: nothing, and one warning that names the image
for fn in (images.texture, images.image_map):
    for args in (('SEQUENCE',), ('MOVIE',), ('VIEWER',), ('TILED', '//t.<UDIM>.png', b'x'),
                 ('GENERATED', '', None, False, False, 'sRGB', (0, 0))):
        result, warnings = ask(fn, *args)
        assert result is None and len(warnings) == 1 and "'Wood'" in warnings[0], (args, result, warnings)
    assert ask(fn) == (None, ["Image '(none)' isn't saved to a file"])

# Images without a file of their own are written, named by their content
with tempfile.TemporaryDirectory() as tmp:
    images.CACHE = Path(tmp) / 'new'
    a, b, again = (Path(ask(images.texture, data=data)[0]['asset']) for data in (b'one', b'two', b'one'))
    assert a.read_bytes() == b'one' and b.read_bytes() == b'two' and a == again and a.suffix == '.png', (a, b)
    assert ask(images.image_map, data=b'one', is_float=True)[0]['gamma'] == 'on'  # the file's own bytes
    try:
        import numpy  # noqa: F401
        import OpenImageIO as oiio
    except ImportError:
        print('painted images not tested: no numpy or OpenImageIO')
    else:
        for is_float, suffix, gamma in ((False, '.png', 'on'), (True, '.exr', 'off')):  # float pixels are linear
            painted = ask(images.image_map, dirty=True, is_float=is_float)[0]
            path = painted['texture']['asset']
            assert painted['gamma'] == gamma and path.endswith(suffix), painted
            assert abs(oiio.ImageBuf(path).getpixel(0, 0)[0] - 0.5) < 0.01

print('IMAGES_OK')
