# A clear sky as an environment image, for the Sky Texture types MoonRay can't compute per ray (world.py): sunlight
# scattered by air, dust and ozone around the Earth, in W/(m^2 sr) weighted by the eye's response, with the models of
# Cycles: SINGLE (Nishita et al. 1993) and MULTIPLE, which adds the light scattered more than once and by the ground
# (measured: both within a few percent of Cycles). No bpy here: tests/test_world.py runs in plain Python.
import contextlib
import hashlib
import math
import os
from typing import NamedTuple

import numpy as np

from . import images
from .export import _cie_xyz

VERSION = 2  # part of the files' names: raise it when the image of the same sky changes
KEPT = 32  # sky files kept in the cache: an animated sun writes one per frame
WIDTH, HEIGHT = 1024, 512
# The sky is smooth: it is computed on this grid (elevation, denser at the horizon, by angle around from the sun).
ELEVATIONS, AZIMUTHS = 97, 49
STEPS, SUN_STEPS = 32, 16

STEP_NM = 20.0
NM = np.arange(380.0, 781.0, STEP_NM)
CMF = np.array([_cie_xyz(nm) for nm in NM]) * STEP_NM
# Sunlight above the atmosphere, W/(m^2 nm): a blackbody at 5778 K, seen from the Earth.
SUN = (1.19104e-16 / (NM * 1e-9) ** 5 / (np.exp(0.0143878 / (NM * 1e-9 * 5778)) - 1) * 1e-9 *
       math.pi * (6.957e8 / 1.49598e11) ** 2)


class Model(NamedTuple):
    earth: float  # radii of the Earth and of the atmosphere, m
    top: float
    densities: object  # air, dust and ozone at a height, relative to where they are densest
    air: np.ndarray  # scattering by wavelength there, 1/m
    dust: np.ndarray
    extinction: np.ndarray  # of air, dust and ozone, by wavelength
    g: float  # how much dust scatters forwards
    light: np.ndarray  # sunlight above the atmosphere by wavelength, as XYZ
    multiple: np.ndarray | None  # light scattered more than once, by wavelength


# --- single scattering
# Coefficients at sea level (ozone: at its densest), 1/m. Rayleigh: 8 pi^3 (n^2 - 1)^2 / (3 N wavelength^4).
RAYLEIGH = 8 * math.pi ** 3 * (1.0002926 ** 2 - 1) ** 2 / (3 * 2.504e25 * (NM * 1e-9) ** 4)
MIE, MIE_EXTINCTION = 2e-5, 1.11 * 2e-5
# Ozone's Chappuis band (rounded cross sections, 1e-21 cm^2) times 300 Dobson units, spread over the layer below.
OZONE = np.array([0, 0.01, 0.04, 0.13, 0.36, 0.73, 1.2, 1.8, 2.9, 3.9, 4.6, 5.1, 4.0, 3.0, 2.1, 1.4, 0.87, 0.62, 0.42,
                  0.28, 0.2]) * 1e-21 * 8.07e18 / 15000



def _single_densities(height):
    return np.stack([np.exp(-height / 8000), np.exp(-height / 1200),
                     np.maximum(1 - np.abs(height - 25000) / 15000, 0)])


SINGLE = Model(6360e3, 6420e3, _single_densities, RAYLEIGH, np.full_like(RAYLEIGH, MIE),
               np.stack([RAYLEIGH, np.full_like(RAYLEIGH, MIE_EXTINCTION), OZONE], 1), 0.76, SUN[:, None] * CMF, None)


# --- multiple scattering, at 630, 560, 490 and 430 nm: enough for three colours
def _multiple_densities(height):
    km = height / 1000
    log = np.log(np.maximum(km, 1))
    return np.stack([np.exp(-0.0777 * km ** 1.1636), np.exp(-km / 0.73), np.exp(-(log - 3.2226) ** 2 / 0.18 - log)])


_AIR = np.array([6.605e-6, 1.067e-5, 1.842e-5, 3.156e-5])
_BLUER = 550 / np.array([630.0, 560.0, 490.0, 430.0])
_DUST = 3.81e-5 * _BLUER ** 0.93  # fitted to Cycles' images, like what it absorbs and g
MULTIPLE = Model(
    6371e3, 6471e3, _multiple_densities, _AIR, _DUST,
    np.stack([_AIR, _DUST + 6.3e-6 * _BLUER ** 2.95, np.array([4.397e-5, 4.956e-5, 1.708e-5, 1.397e-6])], 1), 0.782,
    # Sunlight, W/(m^2 nm), times what each wavelength stands for in linear Rec.709 (rows) as XYZ
    np.array([1.679, 1.828, 1.986, 1.307])[:, None] * (
        np.array([[137.67, -8.633, -1.718], [32.549, 91.298, -12.005], [-38.914, 34.317, 29.890],
                  [8.573, -11.103, 117.476]]) @ np.array([[0.4124, 0.2126, 0.0193], [0.3576, 0.7152, 0.1192],
                                                          [0.1805, 0.0722, 0.9505]])),
    0.02 * np.array([0.217, 0.347, 0.594, 1.0]))
ALBEDO = 0.3  # of the ground, for MULTIPLE
HOSEK = 1 / 60  # the brightness of Cycles' Hosek / Wilkie sky to that of MULTIPLE


def haze(turbidity):
    """The dust density for MULTIPLE that looks like Hosek and Wilkie's sky at a turbidity (fitted to Cycles')."""
    return 0.32 * max(turbidity - 1, 0.0) ** 1.5


def _depth_above(model, r2, b):
    """What light passes from the top of the atmosphere to a point, per Model.densities(). r2: the point's squared
    distance from the Earth's centre; b: the dot product of its position and the direction to the light."""
    step = (np.sqrt(b * b - r2 + model.top ** 2) - b) / SUN_STEPS
    # Rays into the ground go on below it.
    return sum(model.densities(np.maximum(np.sqrt(np.maximum(r2 + 2 * b * t + t * t, 0)) - model.earth, 0)) * step
               for t in (step * (i + 0.5) for i in range(SUN_STEPS)))


def _grid(model, sun_z, altitude, density, albedo):
    """XYZ radiance by elevation (ELEVATIONS, nadir to zenith) and angle around from the sun (AZIMUTHS, 0 to pi)."""
    t = np.linspace(-1, 1, ELEVATIONS)
    elevation = (np.sign(t) * t * t * math.pi / 2)[:, None, None]
    azimuth = np.linspace(0, math.pi, AZIMUTHS)[None, :, None]
    cos_sun = np.sin(elevation) * sun_z + np.cos(elevation) * np.cos(azimuth) * math.sqrt(max(1 - sun_z * sun_z, 0))
    earth, r0 = model.earth, model.earth + altitude
    b = r0 * np.sin(elevation)
    ground = b * b - r0 * r0 + earth * earth
    length = np.where((b < 0) & (ground > 0), -b - np.sqrt(np.maximum(ground, 0)),
                      np.sqrt(b * b - r0 * r0 + model.top ** 2) - b)
    step = length / STEPS
    t = step * (np.arange(STEPS) + 0.5)
    r2 = r0 * r0 + 2 * b * t + t * t
    sun_b = r0 * sun_z + t * cos_sun
    density = np.array(density)[:, None, None, None]
    local = model.densities(np.maximum(np.sqrt(r2) - earth, 0)) * density * step
    behind, above = np.cumsum(local, -1) - local, _depth_above(model, r2, sun_b) * density
    lit = (sun_b >= 0) | (sun_b * sun_b - r2 + earth * earth <= 0)  # not in the Earth's shadow
    if model.multiple is not None:
        r = np.sqrt(r2)
        up = sun_b / r  # the sun's height there
        sky = 1 / (1 + 5 * np.exp(-17.92 * up))
        # The ground: how much of all directions it fills, and what is between the sun, it and the point
        fills = (1 - np.sqrt(np.maximum(r2 - earth * earth, 0)) / r) / 2 * albedo / math.pi * np.maximum(up, 0)
        e2 = np.full_like(r, earth * earth)
        bounce = (_depth_above(model, e2, earth * np.maximum(up, 0)) + _depth_above(model, e2, np.sqrt(e2)) -
                  _depth_above(model, r2, r)) * density

    c, g = cos_sun[..., 0], model.g
    air = 3 / (16 * math.pi) * (1 + c * c)
    dust = 3 * (1 - g * g) * (1 + c * c) / (8 * math.pi * (2 + g * g) * (1 + g * g - 2 * g * c) ** 1.5)
    xyz = np.zeros((*c.shape, 3))
    for i, extinction in enumerate(model.extinction):
        through = np.tensordot(extinction, local, 1)
        seen = np.exp(-np.tensordot(extinction, behind, 1))
        if model.multiple is None:
            seen *= np.exp(-through)  # Cycles' whole step is in front of its light: a less blue horizon
        else:
            seen *= -np.expm1(-through) / np.maximum(through, 1e-12)
        light = seen * np.exp(-np.tensordot(extinction, above, 1)) * lit
        radiance = model.air[i] * air * (light * local[0]).sum(-1) + model.dust[i] * dust * (light * local[1]).sum(-1)
        if model.multiple is not None:
            again = model.multiple[i] * sky + fills * np.exp(-np.tensordot(extinction, bounce, 1))
            radiance += (seen * again * (model.air[i] * local[0] + model.dust[i] * local[1])).sum(-1)
        xyz += radiance[..., None] * model.light[i]
    return xyz


def _lerp(table, x):
    """The table's rows at the fractional indices x."""
    i = np.clip(x.astype(int), 0, len(table) - 2)
    f = (x - i).reshape(-1, *[1] * (table.ndim - 1))
    return table[i] * (1 - f) + table[i + 1] * f


def _add_sun(model, image, elevation, phi, sun_elevation, sun_phi, size, intensity, altitude, density):
    """Adds Cycles' sun disc (limb darkening, bottom to top gradient). The disc is about a pixel wide, so its light is
    shared out by how much of each pixel it covers, then scaled to the disc's exact total."""
    half = max(size, 1e-4) / 2
    pixel = math.pi / HEIGHT

    def angle(e, p):
        return 2 * np.arcsin(np.sqrt(np.clip(np.sin((e - sun_elevation) / 2) ** 2 + np.cos(e) *
                                             math.cos(sun_elevation) * np.sin((p - sun_phi) / 2) ** 2, 0, 1)))

    near = angle(elevation[:, None], phi[None, :])
    rows, cols = np.nonzero(near < half + pixel)
    n = 8 if len(rows) < 4000 else 2
    offset = ((np.arange(n) + 0.5) / n - 0.5) * pixel
    de, dp = (x.ravel() for x in np.meshgrid(offset, offset))
    e = elevation[rows][:, None] + de
    a = angle(e, phi[cols][:, None] + dp) / half
    limb = np.where(a < 1, 1 - 0.6 * (1 - np.sqrt(np.maximum(1 - a * a, 0))), 0)
    if not limb.any():  # smaller than the samples' spacing
        limb[np.argmin(near[rows, cols])] = 1
    total = limb.mean(1) @ np.cos(elevation[rows]) * pixel * pixel

    r0 = model.earth + altitude
    horizon = -math.acos(model.earth / r0)
    ends = np.maximum([sun_elevation - half, sun_elevation + half], horizon)
    depth = _depth_above(model, r0 * r0, r0 * np.sin(ends)) * np.array(density)[:, None]
    bottom, top = np.exp(-model.extinction @ depth).T @ model.light  # irradiance facing the sun, XYZ
    high = np.clip((e - sun_elevation) / (2 * half) + 0.5, 0, 1)[..., None]
    colour = bottom + (top - bottom) * high
    # 0.8: the limb darkening's mean over the disc
    image[rows, cols] += ((limb * (e > horizon))[..., None] * colour).mean(1) * (0.8 * intensity / total)


def render(sun, to_rgb, altitude, density, disc, multiple, hosek):
    """The sky as an equirectangular image laid out like Blender's (Z up, the centre column looks along +X), top row
    first. See image_file()."""
    model = MULTIPLE if multiple else SINGLE
    altitude = min(max(altitude, 1.0), model.top - model.earth - 1)
    elevation = math.pi / 2 - (np.arange(HEIGHT) + 0.5) * math.pi / HEIGHT
    phi = math.pi - (np.arange(WIDTH) + 0.5) * 2 * math.pi / WIDTH
    sun_elevation, sun_phi = math.asin(min(max(sun[2], -1.0), 1.0)), math.atan2(sun[1], sun[0])
    grid = _grid(model, math.sin(sun_elevation), altitude, density, ALBEDO if hosek is None else hosek)
    # Below the horizon only MULTIPLE has a ground. Cycles fades the horizon of its single scattering out there, and
    # goes on with that of Hosek and Wilkie's.
    seen = elevation if multiple and hosek is None else np.maximum(elevation, 0)
    image = _lerp(grid, (np.sign(seen) * np.sqrt(np.abs(seen) * 2 / math.pi) + 1) / 2 * (ELEVATIONS - 1))
    if not multiple:
        image *= np.maximum(1 + 2.5 * np.minimum(np.sin(elevation), 0), 0)[:, None, None] ** 3
    around = np.abs((phi - sun_phi + math.pi) % (2 * math.pi) - math.pi)
    image = _lerp(image.swapaxes(0, 1), around / math.pi * (AZIMUTHS - 1)).swapaxes(0, 1)
    if hosek is not None:
        image *= HOSEK
    if disc:
        _add_sun(model, image, elevation, phi, sun_elevation, sun_phi, *disc, altitude, density)
    return np.maximum(image @ np.array(to_rgb).T, 0).astype(np.float32)


def image_file(sun, to_rgb, altitude=0.0, density=(1.0, 1.0, 1.0), disc=None, multiple=False,
               hosek=None):
    """Path of the sky's image, computed unless it is in the cache; None if it can't be written.
    sun: unit vector to the sun; to_rgb: rows of the XYZ -> scene linear matrix; altitude: m above sea level; density:
    of air, dust and ozone; disc: (angular size, intensity) to show the sun; multiple: with the light scattered more
    than once; hosek: the ground's albedo, for a sky like Hosek and Wilkie's (with multiple and haze())."""
    args = tuple(map(float, sun)), to_rgb, float(altitude), tuple(map(float, density)), disc, multiple, hosek
    path = images.CACHE / f'sky_{hashlib.sha1(repr((VERSION, args)).encode()).hexdigest()[:16]}.exr'
    if path.exists():
        with contextlib.suppress(OSError):
            os.utime(path)  # used now: not the next to go
        return str(path)
    import OpenImageIO as oiio
    pixels = render(*args)
    images.CACHE.mkdir(parents=True, exist_ok=True)
    # Under another name until it is complete: the name stands for the content. Full floats: the sun is beyond half's.
    part = path.with_name(f'part{os.getpid()}_{path.name}')
    out = oiio.ImageOutput.create(str(part))
    if out is None or not out.open(str(part), oiio.ImageSpec(WIDTH, HEIGHT, 3, oiio.FLOAT)) or \
            not out.write_image(np.ascontiguousarray(pixels)) or not out.close():
        print(f"MoonRay: couldn't write the sky to {part}: {oiio.geterror()}")
        return None
    os.replace(part, path)
    with contextlib.suppress(OSError):  # in use, or another Blender was faster
        for old in sorted(images.CACHE.glob('sky_*.exr'), key=lambda p: p.stat().st_mtime)[:-KEPT]:
            old.unlink()
    return str(path)
