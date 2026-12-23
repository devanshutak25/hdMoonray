# SPDX-License-Identifier: Apache-2.0
"""Maya's and Arnold's lights as USD attributes, without Maya: moonray_usd.py's Scene reads the nodes, or the
dictionaries of tests/plain_maya.py."""

import math
import re

from moonray_materials import FILE, FILES, file_attributes, file_path

# What a light's texture has no equivalent for.
UNSUPPORTED = ('colorOffset', 'invert', 'repeatUV', 'offset', 'translateFrame', 'rotateFrame', 'rotateUV', 'coverage',
               'mirrorU', 'mirrorV', 'stagger')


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
    if source and scene.kind(source[0]) in FILES:
        file = file_attributes(scene, source[0])
        path, tiles = file_path(scene, source[0], file) if kind in TEXTURED else (None, None)
        if kind not in TEXTURED or tiles:
            scene.warn(f"{node}.color: {'UDIM tiles' if tiles else 'textures'} are not supported on this light, using "
                       'white')
            color = (1.0, 1.0, 1.0)  # Maya's own value of a file node is black here
        elif path and (path := textures.path(path, file['colorSpace'])):
            color = (1.0, 1.0, 1.0)
            tint = tuple(x * 2.0 ** file['exposure'] for x in file['colorGain'])
            inputs['texture:file'] = path
            _warn_unsupported(scene, node, source[0], file)
    elif source:
        scene.warn(f'{node}.color: only file textures are supported, using one color')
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
    if kind == 'aiMeshLight':
        attributes['moonray:class'] = 'MeshLight'
    # Like Arnold: only sky domes show, unless their Camera is up, or a mesh light's Light Visible is on.
    camera = scene.get(node, 'camera', scene.get(node, 'aiCamera', scene.get(node, 'lightVisible', 0.0)))
    attributes['moonray:visible_in_camera'] = int(camera > 0)
    # Arnold's light group, for a pass of what the light gives.
    group = scene.get(node, 'aiAov', '')
    if group and group != 'default':
        attributes['moonray:label'] = re.sub(r'[^\w.-]', '_', group)
    return schema, attributes


def _warn_unsupported(scene, node, file_node, file):
    """Warn about what a file node does to its image, or a sky to its projection, that a light's texture can't."""
    ignored = [name for name in UNSUPPORTED if file[name] != FILE[name]]
    if ignored:
        scene.warn(f"{file_node}: not supported on a light's texture: {', '.join(ignored)}")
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
    # moonray:class makes it a MeshLight; moonray_usd.py names its mesh.
    'aiMeshLight': ('RectLight', lambda scene, node: {}),
}
TEXTURED = 'areaLight', 'aiAreaLight', 'aiSkyDomeLight'
