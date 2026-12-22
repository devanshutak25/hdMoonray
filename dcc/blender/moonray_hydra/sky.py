# A clear sky as an environment image, for the Sky Texture types MoonRay can't compute per ray (world.py): sunlight
# scattered once by air, dust and ozone around the Earth (Nishita et al. 1993, the model of Cycles' Single Scattering),
# in W/(m^2 sr) weighted by the eye's response, like Cycles. No bpy here: tests/test_world.py runs in plain Python.
# shortcut: single scattering only (Cycles' Multiple Scattering is brighter near the horizon and at dusk), and a black
# ground; add a second-order table if those matter.
import contextlib
import hashlib
import math
import os

import numpy as np

from . import images
from .export import _cie_xyz

VERSION = 1  # part of the files' names: raise it when the image of the same sky changes
KEPT = 32  # sky files kept in the cache: an animated sun writes one per frame
WIDTH, HEIGHT = 1024, 512
# The sky is smooth: it is computed on this grid (elevation, denser at the horizon, by angle around from the sun).
ELEVATIONS, AZIMUTHS = 97, 49
STEPS, SUN_STEPS = 32, 16

EARTH, TOP = 6360e3, 6420e3  # radii of the Earth and of the atmosphere, m
STEP_NM = 20.0
NM = np.arange(380.0, 781.0, STEP_NM)
CMF = np.array([_cie_xyz(nm) for nm in NM]) * STEP_NM
# Sunlight above the atmosphere, W/(m^2 nm): a blackbody at 5778 K, seen from the Earth.
SUN = (1.19104e-16 / (NM * 1e-9) ** 5 / (np.exp(0.0143878 / (NM * 1e-9 * 5778)) - 1) * 1e-9 *
       math.pi * (6.957e8 / 1.49598e11) ** 2)
# Coefficients at sea level (ozone: at its densest), 1/m. Rayleigh: 8 pi^3 (n^2 - 1)^2 / (3 N wavelength^4).
RAYLEIGH = 8 * math.pi ** 3 * (1.0002926 ** 2 - 1) ** 2 / (3 * 2.504e25 * (NM * 1e-9) ** 4)
MIE, MIE_EXTINCTION, MIE_G = 2e-5, 1.11 * 2e-5, 0.76
# Ozone's Chappuis band (rounded cross sections, 1e-21 cm^2) times 300 Dobson units, spread over _densities()' layer.
OZONE = np.array([0, 0.01, 0.04, 0.13, 0.36, 0.73, 1.2, 1.8, 2.9, 3.9, 4.6, 5.1, 4.0, 3.0, 2.1, 1.4, 0.87, 0.62, 0.42,
                  0.28, 0.2]) * 1e-21 * 8.07e18 / 15000
EXTINCTION = np.stack([RAYLEIGH, np.full_like(RAYLEIGH, MIE_EXTINCTION), OZONE], 1)


def haze(turbidity):
    """The dust density of a turbidity: the optical depth of air and dust over that of air, at 550 nm."""
    air = np.interp(550.0, NM, RAYLEIGH) * 8000
    return max(turbidity - 1, 0.0) * float(air) / (MIE_EXTINCTION * 1200)


def _densities(height):
    """Air, dust and ozone at a height, relative to where they are densest."""
    height = np.maximum(height, 0)  # rays into the ground go on below it
    return np.stack([np.exp(-height / 8000), np.exp(-height / 1200),
                     np.maximum(1 - np.abs(height - 25000) / 15000, 0)])


def _depth_above(r2, b):
    """What light passes from the top of the atmosphere to a point, per _densities(). r2: the point's squared distance
    from the Earth's centre; b: the dot product of its position and the direction to the light."""
    step = (np.sqrt(b * b - r2 + TOP * TOP) - b) / SUN_STEPS
    return sum(_densities(np.sqrt(np.maximum(r2 + 2 * b * t + t * t, 0)) - EARTH) * step
               for t in (step * (i + 0.5) for i in range(SUN_STEPS)))


def _grid(sun_z, altitude, density):
    """XYZ radiance by elevation (ELEVATIONS, nadir to zenith) and angle around from the sun (AZIMUTHS, 0 to pi)."""
    t = np.linspace(-1, 1, ELEVATIONS)
    elevation = (np.sign(t) * t * t * math.pi / 2)[:, None, None]
    azimuth = np.linspace(0, math.pi, AZIMUTHS)[None, :, None]
    cos_sun = np.sin(elevation) * sun_z + np.cos(elevation) * np.cos(azimuth) * math.sqrt(max(1 - sun_z * sun_z, 0))
    r0 = EARTH + altitude
    b = r0 * np.sin(elevation)
    ground = b * b - r0 * r0 + EARTH * EARTH
    length = np.where((b < 0) & (ground > 0), -b - np.sqrt(np.maximum(ground, 0)),
                      np.sqrt(b * b - r0 * r0 + TOP * TOP) - b)
    step = length / STEPS
    t = step * (np.arange(STEPS) + 0.5)
    r2 = r0 * r0 + 2 * b * t + t * t
    sun_b = r0 * sun_z + t * cos_sun
    density = np.array(density)[:, None, None, None]
    local = _densities(np.sqrt(r2) - EARTH) * density * step
    depth = np.cumsum(local, -1) - local / 2 + _depth_above(r2, sun_b) * density
    lit = (sun_b >= 0) | (sun_b * sun_b - r2 + EARTH * EARTH <= 0)  # not in the Earth's shadow

    c, g = cos_sun[..., 0], MIE_G
    air = 3 / (16 * math.pi) * (1 + c * c)
    dust = 3 * (1 - g * g) * (1 + c * c) / (8 * math.pi * (2 + g * g) * (1 + g * g - 2 * g * c) ** 1.5)
    xyz = np.zeros((*c.shape, 3))
    for i in range(len(NM)):
        light = np.exp(-np.tensordot(EXTINCTION[i], depth, 1)) * lit
        radiance = RAYLEIGH[i] * air * (light * local[0]).sum(-1) + MIE * dust * (light * local[1]).sum(-1)
        xyz += radiance[..., None] * SUN[i] * CMF[i]
    return xyz


def _lerp(table, x):
    """The table's rows at the fractional indices x."""
    i = np.clip(x.astype(int), 0, len(table) - 2)
    f = (x - i).reshape(-1, *[1] * (table.ndim - 1))
    return table[i] * (1 - f) + table[i + 1] * f


def _add_sun(image, elevation, phi, sun_elevation, sun_phi, size, intensity, altitude, density):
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

    r0 = EARTH + altitude
    horizon = -math.acos(EARTH / r0)
    ends = np.maximum([sun_elevation - half, sun_elevation + half], horizon)
    depth = _depth_above(r0 * r0, r0 * np.sin(ends)) * np.array(density)[:, None]
    bottom, top = (SUN[:, None] * np.exp(-EXTINCTION @ depth)).T @ CMF  # irradiance facing the sun, XYZ
    high = np.clip((e - sun_elevation) / (2 * half) + 0.5, 0, 1)[..., None]
    colour = bottom + (top - bottom) * high
    # 0.8: the limb darkening's mean over the disc
    image[rows, cols] += ((limb * (e > horizon))[..., None] * colour).mean(1) * (0.8 * intensity / total)


def render(sun, to_rgb, altitude, density, disc, zenith):
    """The sky as an equirectangular image laid out like Blender's (Z up, the centre column looks along +X), top row
    first. See image_file()."""
    altitude = min(max(altitude, 1.0), TOP - EARTH - 1)
    elevation = math.pi / 2 - (np.arange(HEIGHT) + 0.5) * math.pi / HEIGHT
    phi = math.pi - (np.arange(WIDTH) + 0.5) * 2 * math.pi / WIDTH
    sun_elevation, sun_phi = math.asin(min(max(sun[2], -1.0), 1.0)), math.atan2(sun[1], sun[0])
    grid = _grid(math.sin(sun_elevation), altitude, density)
    seen = elevation if zenith is None else np.maximum(elevation, 0)
    image = _lerp(grid, (np.sign(seen) * np.sqrt(np.abs(seen) * 2 / math.pi) + 1) / 2 * (ELEVATIONS - 1))
    around = np.abs((phi - sun_phi + math.pi) % (2 * math.pi) - math.pi)
    image = _lerp(image.swapaxes(0, 1), around / math.pi * (AZIMUTHS - 1)).swapaxes(0, 1)
    if zenith is not None:
        image *= zenith / max(grid[-1, 0, 1], 1e-9)
    if disc:
        _add_sun(image, elevation, phi, sun_elevation, sun_phi, *disc, altitude, density)
    return np.maximum(image @ np.array(to_rgb).T, 0).astype(np.float32)


def image_file(sun, to_rgb, altitude=0.0, density=(1.0, 1.0, 1.0), disc=None, zenith=None):
    """Path of the sky's image, computed unless it is in the cache; None if it can't be written.
    sun: unit vector to the sun; to_rgb: rows of the XYZ -> scene linear matrix; altitude: m above sea level; density:
    of air, dust and ozone; disc: (angular size, intensity) to show the sun; zenith: the luminance to scale the sky to,
    which also continues the horizon's colour below it, like Cycles' analytic skies."""
    args = tuple(map(float, sun)), to_rgb, float(altitude), tuple(map(float, density)), disc, zenith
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
