# What the camera sends to MoonRay (dcc/blender/moonray_hydra/camera.py) without Blender; needs numpy:
#   python tests/test_camera.py
import math
import sys
import types
from types import SimpleNamespace as NS

import numpy as np
from plain import Block, load


class Object(Block):
    pass


bpy, bpy.props, bpy.types = (types.ModuleType(n) for n in ('bpy', 'bpy.props', 'bpy.types'))
bpy.props.__getattr__ = lambda name: lambda **kw: NS(function=name, keywords=kw)
bpy.types.__getattr__ = lambda name: type(name, (), {})
bpy.types.Object = Object
bpy.app = types.ModuleType('bpy.app')
bpy.app.handlers = types.ModuleType('bpy.app.handlers')
bpy.app.handlers.persistent = lambda fn: fn
sys.modules.update({'bpy': bpy, 'bpy.app': bpy.app, 'bpy.app.handlers': bpy.app.handlers})
camera, = load('camera')
camera.images = NS(texture=lambda image, warn: image and {'asset': image})


class Polygons(list):
    def foreach_get(self, attr, out):
        out[:] = self


settings = NS(bokeh_image=None, sample_map=None, stereo_eye='CENTER', medium=None, medium_partly=False)
cam = NS(name='Cam', type='PERSP', panorama_type='EQUIRECTANGULAR', moonray=settings,
         dof=NS(use_dof=False, aperture_fstop=2.8, aperture_blades=0, aperture_rotation=0.0),
         stereo=NS(interocular_distance=0.07, convergence_distance=3.0),
         latitude_min=-math.pi / 2, latitude_max=math.pi / 2, longitude_min=-math.pi, longitude_max=math.pi)
scene = NS(camera=NS(type='CAMERA', data=cam), render=NS(use_border=False),
           moonray=NS(sampling_mode='uniform', pixel_samples=8))
depsgraph = NS(scene_eval=scene, ids=[])


def sent(engine_type='FINAL', context=None, materials=None):
    out = camera.camera_overrides(depsgraph, engine_type, context, {'material': materials or {}})
    return out['camera'], out['render']


# --- nothing set: only the f-stop ---
assert sent() == ({'dof_aperture': 2.8}, {})

# --- bokeh image: with depth of field, before the blades ---
settings.bokeh_image, cam.dof.aperture_blades = 'heart.png', 5
assert 'bokeh' not in sent()[0]
cam.dof.use_dof = True
assert sent()[0] == {'dof_aperture': 2.8, 'bokeh': True, 'bokeh_image': 'heart.png'}
settings.bokeh_image = None
assert sent()[0]['bokeh_sides'] == 5
cam.dof.use_dof = False

# --- stereo ---
settings.stereo_eye = 'LEFT'
eye = {'stereo_view': 'left view', 'stereo_interocular_distance': 0.07, 'stereo_convergence_distance': 3.0}
assert sent()[0] == {'dof_aperture': 2.8, **eye}
free = NS(region_data=NS(view_perspective='PERSP'))
assert sent('VIEWPORT', free)[0] == {'dof_aperture': 2.8}  # not looking through the camera
cam.type = 'PANO'
dome = sent()[0]
assert dome['class'] == 'DomeMaster3DCamera' and eye.items() <= dome.items()
assert math.isclose(dome['FOV_horizontal_angle'], 360) and math.isclose(dome['FOV_vertical_angle'], 180)
settings.stereo_eye = 'CENTER'
assert sent()[0]['class'] == 'SphericalCamera'
cam.type = 'PERSP'

# --- sample map ---
settings.sample_map, brightest = __file__, 1.0  # any file that exists
camera._brightest = lambda path, mtime: brightest
assert sent()[0]['pixel_sample_map'] == __file__
assert 'pixel_sample_map' not in sent('PREVIEW')[0]
for brightest, used in ((1 / 64, True), (1 / 65, False), (0.0, False), (None, False)):
    assert bool(sent()[0]['pixel_sample_map']) == used
brightest = 1.0
for ob, name, value, usual in ((scene.render, 'use_border', True, False),
                               (scene.moonray, 'sampling_mode', 'adaptive', 'uniform'),
                               (settings, 'sample_map', 'missing.png', None)):
    setattr(ob, name, value)
    assert sent()[0]['pixel_sample_map'] == ''
    setattr(ob, name, usual)

# --- medium: the object's first material, which gets a priority ---
water, floor = Block('Water', 0xC, 'MATERIAL'), Block('Floor', 0xD, 'MATERIAL')
original = Object('Pool', 0xA)
original.original = original
pool = Object('Pool', 0xB, type='MESH', original=original, data=NS(polygons=Polygons([1, 1])),
              material_slots=[NS(material=floor), NS(material=water)])
settings.medium = original
networks = lambda **params: {water: {'surface': {'nodes': [{'path': 'a'}, {'path': 'b', 'params': params}]}}}  # noqa: E731
assert sent(materials=networks()) == ({'dof_aperture': 2.8}, {})  # not in the render
depsgraph.ids = [water, pool]
materials = networks(refractive_index=1.33)
attributes, render = sent(materials=materials)
assert attributes == {'dof_aperture': 2.8, 'mediumMaterial': '/scene/M_000000000000000C'}
assert render == {'executionMode': 'scalar'}
assert materials[water]['surface']['nodes'][-1]['params'] == {'refractive_index': 1.33, 'priority': 1}
settings.medium_partly, materials = True, networks(priority=3)
assert sent(materials=materials)[0]['mediumGeometry'] == '/scene/O_000000000000000B/SM_0000'
assert materials[water]['surface']['nodes'][-1]['params'] == {'priority': 3}  # the user's own
for nothing in ({}, {water: None}, {water: {'surface': {'nodes': []}}}):
    assert sent(materials=nothing) == ({'dof_aperture': 2.8}, {})
pool.material_slots = []
assert sent(materials=networks()) == ({'dof_aperture': 2.8}, {})

print('CAMERA_OK')
