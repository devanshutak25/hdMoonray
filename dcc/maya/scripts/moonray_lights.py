# SPDX-License-Identifier: Apache-2.0
"""Maya's and Arnold's lights as USD attributes, without Maya: moonray_usd.py's Scene reads the nodes, or the
dictionaries of tests/plain_maya.py."""

import math

from moonray_materials import file_path

# What a light's texture has no equivalent for, with the values that do nothing.
PLAIN = dict(colorOffset=(0.0, 0.0, 0.0), invert=False, repeatUV=(1.0, 1.0), offset=(0.0, 0.0),
             translateFrame=(0.0, 0.0), rotateFrame=0.0, rotateUV=0.0, coverage=(1.0, 1.0), mirrorU=False,
             mirrorV=False, stagger=False)


def light(scene, textures, node):
    """(USD schema, attributes by name) of a light."""
    kind = scene.kind(node)
    schema, describe = LIGHTS[kind]
    inputs = describe(scene, node)
    exposure = scene.get(node, 'aiExposure', scene.get(node, 'exposure', 0.0))
    normalize = bool(scene.get(node, 'aiNormalize', scene.get(node, 'normalize', True)))
    if 0.0 in (inputs.get('radius'), inputs.get('angle')):
        normalize = True  # no size to give off light otherwise
    gain = {'pointLight': 4.0, 'spotLight': 4.0}.get(kind, 1.0) if normalize else 1.0
    color, tint = scene.get(node, 'color'), (1.0, 1.0, 1.0)
    source = scene.source(node, 'color')
    if source and scene.kind(source[0]) == 'file' and schema in ('DomeLight', 'RectLight'):
        path, tiles = file_path(scene, source[0])
        if tiles:
            scene.warn(f'{node}.color: UDIM tiles are not supported on a light, using one color')
        path = path and not tiles and textures.path(path, scene.get(source[0], 'colorSpace'))
        if path:
            color = (1.0, 1.0, 1.0)
            tint = tuple(x * 2.0 ** scene.get(source[0], 'exposure', 0.0) for x in scene.get(source[0], 'colorGain'))
            inputs['texture:file'] = path
            _warn_unsupported(scene, node, source[0])
    elif source:
        scene.warn(f'{node}.color: only file textures on dome and area lights are supported, using one color')
    if scene.get(node, 'aiUseColorTemperature'):  # instead of the color, like Arnold
        from pxr import UsdLux
        color = UsdLux.BlackbodyTemperatureAsRgb(scene.get(node, 'aiColorTemperature'))
        color = tuple(max(x, 0.0) / max(color) for x in color)
    color = tuple(x * y for x, y in zip(color, tint))
    inputs.update(intensity=scene.get(node, 'intensity') * 2.0 ** exposure * gain, normalize=normalize, color=color)
    attributes = {'inputs:' + name: value for name, value in inputs.items()}
    if kind == 'spotLight':
        # MoonRay's spot light is a disk, darker off its axis by the cosine. Arnold's gives the same light all over the
        # cone, so an image over the cone takes the cosine out. Its rim is at the tangent of the outer angle.
        rim, size = math.tan(math.radians(inputs['shaping:cone:angle'])), 256
        axis = [((i + 0.5) / size * 2 - 1) * rim for i in range(size)]
        attributes['moonray:texture'] = textures.generated(
            'spot', [[(math.sqrt(1 + x * x + y * y),) * 3 for x in axis] for y in axis])
        attributes['moonray:texture_filter'] = 1
    # Like Arnold: only sky domes show, unless their Camera is up.
    attributes['moonray:visible_in_camera'] = int(scene.get(node, 'camera', scene.get(node, 'aiCamera', 0.0)) > 0)
    return schema, attributes


def _warn_unsupported(scene, node, file):
    """Warn about what a file node does to its image, or a sky to its projection, that a light's texture can't."""
    ignored = [name for name, default in PLAIN.items() if scene.get(file, name, default) != default]
    if ignored:
        scene.warn(f"{file}: not supported on a light's texture: {', '.join(ignored)}")
    projection = {0: 'mirrored ball', 1: 'angular'}.get(scene.get(node, 'format'))
    if projection:
        scene.warn(f'{node}: the {projection} format is not supported, using the image as lat-long')


def _spot(scene, node):
    cone, penumbra = scene.get(node, 'coneAngle'), scene.get(node, 'penumbraAngle')
    outer = max(min(cone + 2 * max(penumbra, 0.0), 170.0), 0.1)
    inner = max(cone + 2 * min(penumbra, 0.0), 0.0)
    return {'radius': scene.get(node, 'aiRadius', 0.0), 'shaping:cone:angle': outer / 2,
            'shaping:cone:softness': 1 - min(inner / outer, 1.0)}


def _area(scene, node):
    return {'width': 2.0, 'height': 2.0}  # sized by its transform


# USD schema and inputs of the light types. Arnold's units for a normalized light: a distant light's intensity is its
# irradiance, a point light's is pi times the radiant intensity.
LIGHTS = {
    'directionalLight': ('DistantLight', lambda scene, node: {'angle': scene.get(node, 'aiAngle', 0.0)}),
    'pointLight': ('SphereLight', lambda scene, node: {'radius': scene.get(node, 'aiRadius', 0.0)}),
    'spotLight': ('SphereLight', _spot),
    'areaLight': ('RectLight', _area),
    'aiAreaLight': ('RectLight', _area),
    'aiSkyDomeLight': ('DomeLight', lambda scene, node: {}),
}
