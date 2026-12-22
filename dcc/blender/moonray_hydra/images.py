# Blender images as files MoonRay can read. texture() and image_map() give what goes in a texture attribute, or None
# after a warning: warn(message) is the caller's way of telling the user.
# Packed, generated and unsaved (painted) images are written to CACHE, named by their content. bpy is imported on use:
# tests/test_images.py runs in plain Python.
import hashlib
import re
import tempfile
from pathlib import Path

CACHE = Path(tempfile.gettempdir()) / 'moonray_blender_images'


def texture(image, warn):
    """The value of a light's or light filter's texture. MoonRay opens these as one file: no UDIM tiles."""
    return _texture(image, warn, tiles=False)


def image_map(image, warn):
    """The attributes that make an ImageMap show the image: its file, or its UDIM tiles, and their decoding."""
    asset = _texture(image, warn, tiles=True)
    return asset and {'texture': asset, 'gamma': 'on' if _srgb(image) else 'off'}


def _texture(image, warn, tiles):
    name, source = (image.name, image.source) if image is not None else ('(none)', '')
    if source in ('SEQUENCE', 'MOVIE', 'VIEWER') or (source == 'TILED' and not tiles):
        warn(f"Image '{name}' can't be used here: MoonRay doesn't read {source.lower()} images")
        return None
    path = _path(image) if image is not None else None
    if not path:
        warn(f"Image '{name}' isn't saved to a file")
        return None
    return {'asset': re.sub(r'\.1\d{3}\.', '.<UDIM>.', path) if source == 'TILED' else path}


def _path(image):
    import bpy
    if image.source in ('FILE', 'TILED') and image.filepath and not image.packed_file and not image.is_dirty:
        return bpy.path.abspath(image.filepath_raw or image.filepath, library=image.library)
    if image.source == 'TILED':
        return None  # UDIM tiles must be saved
    stem = re.sub(r'[^\w.-]', '_', bpy.path.display_name_from_filepath(image.filepath) or image.name)
    if image.packed_file and not image.is_dirty:
        # The original file's bytes, as packed.
        data = image.packed_file.data
        ext = Path(image.filepath).suffix or {'OPEN_EXR': '.exr', 'HDR': '.hdr', 'JPEG': '.jpg', 'TIFF': '.tif',
                                               'TARGA': '.tga'}.get(image.file_format, '.png')
        path = CACHE / f'{stem}_{hashlib.sha1(data).hexdigest()[:16]}{ext}'
        if not path.exists():
            CACHE.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        return str(path)
    return _save_pixels(image, stem)


def _save_pixels(image, stem):
    """Writes the image's pixels as they are: float images to a half-float EXR (scene linear), byte images to an
    8-bit PNG with the same bytes (MoonRay decodes sRGB only from 8-bit files). Not with image.save(): that writes
    display-encoded values for float colour images."""
    import numpy as np
    import OpenImageIO as oiio
    w, h = image.size
    if not w or not h:
        return None
    px = np.empty(w * h * image.channels, dtype=np.float32)
    image.pixels.foreach_get(px)
    px = px.reshape(h, w, image.channels)[::-1]  # Blender's rows go bottom-up
    if image.is_float:
        px, fmt, ext = np.ascontiguousarray(px), oiio.HALF, '.exr'
    else:
        px, fmt, ext = np.ascontiguousarray(np.round(np.clip(px, 0, 1) * 255).astype(np.uint8)), oiio.UINT8, '.png'
    path = CACHE / f'{stem}_{hashlib.sha1(px.tobytes()).hexdigest()[:16]}{ext}'
    if not path.exists():
        CACHE.mkdir(parents=True, exist_ok=True)
        out = oiio.ImageOutput.create(str(path))
        if out is None or not out.open(str(path), oiio.ImageSpec(w, h, image.channels, fmt)) or \
                not out.write_image(px) or not out.close():
            print(f"MoonRay: couldn't write image '{image.name}' to {path}: {oiio.geterror()}")
            return None
    return str(path)


def _srgb(image):
    """True if MoonRay should decode the image's file from sRGB."""
    if image.is_float and (image.packed_file is None or image.is_dirty):
        return False  # written from Blender's float pixels, which are scene linear
    return image.colorspace_settings.name.lower().startswith('srgb')
