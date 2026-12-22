# The paths MoonRay is given for motion blur (dcc/blender/moonray_hydra/objects.py) without Blender; needs numpy:
#   python tests/test_motion.py
import contextlib
import io
import sys
import types
from types import SimpleNamespace as NS

import numpy as np
from plain import load

bpy, bpy.props, bpy.types = (types.ModuleType(n) for n in ('bpy', 'bpy.props', 'bpy.types'))
bpy.props.__getattr__ = lambda name: lambda **kw: NS(function=name, keywords=kw)
bpy.types.__getattr__ = lambda name: type(name, (), {})
bpy.app = types.ModuleType('bpy.app')
bpy.app.handlers = types.ModuleType('bpy.app.handlers')
bpy.app.handlers.persistent = lambda fn: fn
sys.modules.update({'bpy': bpy, 'bpy.app': bpy.app, 'bpy.app.handlers': bpy.app.handlers})
objects, = load('objects')

P = np.array([[0, 0, 0], [1, 2, 3]], np.float32)
V, A = np.full_like(P, 2), np.full_like(P, 4)


class Values(list):
    def foreach_get(self, attr, out):
        out[:] = np.array(self).ravel()


def ob(kind='MESH', modifiers=(), **settings):
    s = dict(velocity_blur=False, velocity_scale=1.0, velocity_whole_frames=False)
    return NS(name='Ob', type=kind, moonray=NS(**{**s, **settings}), modifiers=modifiers, as_pointer=lambda: 7)


def data(**attributes):
    return NS(attributes={
        k: NS(domain='POINT', data_type='FLOAT_VECTOR', data=Values(v)) for k, v in attributes.items()})


def motion(points=None, curved=None, interval=(-0.5, 0.5), fps=10.0, regions=None):
    return objects.Motion(3.0, interval, {7: (None, points)}, None, {}, {}, fps, {} if curved is None else {7: curved},
                          {7: regions} if regions else {})


def path(*args):
    return objects._path(*args)


def same(a, b):
    assert (a is None) == (b is None) and (a is None or np.allclose(a, b, atol=1e-5)), (a, b)


def bezier(start, end, v0, v1, frames, t):
    """MoonRay's cubic (Primitive.h, generateBezierPolygons): velocities per second of 24 frames."""
    third = frames / 24 / 3
    a, b = start + third * v0, end - third * v1
    return (1 - t) ** 3 * start + 3 * t * (1 - t) ** 2 * a + 3 * t * t * (1 - t) * b + t ** 3 * end


# The cubic is the parabola through the three points, whatever the shutter
for frames in (0.5, 1.0, 2.0):
    q = [P + V * t + A * t * t for t in (0, 0.5, 1, 0.3)]
    v = objects.hermite_velocities(*q[:3], frames)
    same(bezier(q[0], q[2], *v, frames, 0.3), q[3])
    same(bezier(q[0], q[2], *v, frames, 0.5), q[1])

# Two frames: a straight line; another topology: none, and it says so
start, middle, end = path(ob(), data(), P, motion(P + 1))
same(start, P), same(middle, None), same(end, P + 1)
with contextlib.redirect_stdout(io.StringIO()) as said:
    same(path(ob(), data(), P, motion(np.zeros((5, 3))))[2], P)
assert 'changes topology' in said.getvalue()

# A velocity: over the shutter's 0.1 s, and never added to the second frame's points
start, middle, end = path(ob(velocity_blur=True), data(velocity=V), P, motion(P + 100))
assert start is P
same(middle, None), same(end, P + 0.2)
same(path(ob(velocity_blur=True, velocity_scale=10), data(velocity=V), P, motion())[2], P + 2)
# Blender's liquids: right at 25 frames per second and a Time Scale of 1 only
fluid = [NS(type='FLUID', fluid_type='DOMAIN', domain_settings=NS(time_scale=0.5))]
same(path(ob(velocity_blur=True, modifiers=fluid), data(velocity=V), P, motion())[2], P + 0.2 * 2.5 * 0.5)
with contextlib.redirect_stdout(io.StringIO()) as said:
    same(path(ob(velocity_blur=True, modifiers=fluid), data(velocity=V * 0), P, motion(P + 1))[2], P)
assert 'Uni Cache' in said.getvalue()
# Of a cache from the whole frame before: 0.05 s to the shutter's opening
start, middle, end = path(ob(velocity_blur=True, velocity_whole_frames=True), data(velocity=V), P, motion())
same(start, P + 0.1), same(end, P + 0.3)
# Without the attribute, or one of another size: back to the two frames
for d in (data(), data(velocity=V[:1])):
    same(path(ob(velocity_blur=True), d, P, motion(P + 1))[2], P + 1)
# With an acceleration it curves, but not curves
start, middle, end = path(ob(velocity_blur=True), data(velocity=V, acceleration=A), P, motion())
same(middle, P + 0.1 + 2 * 0.05 ** 2), same(end, P + 0.2 + 2 * 0.1 ** 2)
assert path(ob('CURVES', velocity_blur=True), data(velocity=V, acceleration=A), P, motion())[1] is None

# A third frame, and the object's transform in the points
turn = [np.array([[c, -s, 0, 1], [s, c, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]) for c, s in ((0.6, 0.8), (0, 1))]
start, middle, end = path(ob(), data(), P, motion(curved=(None, turn)))
same(middle[1], [0.6 - 1.6 + 1, 0.8 + 1.2, 3]), same(end[1], [-2 + 1, 1, 3])
start, middle, end = path(ob(), data(), P, motion(P + 2, (P + 3, None)))
same(middle, P + 3), same(end, P + 2)
same(path(ob(), data(), P, motion(P + 2, (P[:1], None)))[1], P + 1)  # half way is unusable: straight

# What is sent: as before without the new options, everything otherwise, and once more after that to put it back
ob_, store = ob(), NS(moved=set())
arrays = lambda m: objects._motion_arrays(store, ob_, data(), P, m)
assert arrays(motion()) == {} and not store.moved
assert list(arrays(motion(P + 1))) == ['vertex_list_1'] and store.moved == {7}
full = arrays(motion(P + 1, (P + 3, None)))
assert set(full) == {'vertex_list_0', 'vertex_list_1', 'velocity_list_0', 'velocity_list_1'}
assert not any(a is None for a in full.values()) and store.moved == {7}
back = arrays(None)
assert back.pop('vertex_list_0') is P and set(back.values()) == {None} and len(back) == 3 and not store.moved
assert arrays(motion()) == {}
# Regions need the second sample of points that don't move
r = arrays(motion(regions={'use_local_motion_blur': True}))
assert r['vertex_list_1'] is P and r['velocity_list_0'] is None

# Regions: quaternions x y z w; no hard edge; those without a size are left out
got = objects.region_params([((1, 2, 3), (0.5, 0.1, 0.2, 0.3), (1, 2, 1), 2, 0.25, 0.4),
                             ((0, 0, 0), (1, 0, 0, 0), (1, 0, 1), 1, 0.5, 0),
                             ((0, 0, 0), (1, 0, 0, 0), (1, 1, 1), 0, 0, 0),
                             ((4, 5, 6), (1, 0, 0, 0), (1, 1, 1), 1, 0, 0)])
values = {k: v['v'] for k, v in got.items() if k != 'use_local_motion_blur'}
assert values == {'local_motion_blur_position_list': [[1, 2, 3], [4, 5, 6]],
                  'local_motion_blur_orient_list': [[0.1, 0.2, 0.3, 0.5], [0, 0, 0, 1]],
                  'local_motion_blur_scale_list': [[1, 2, 1], [1, 1, 1]], 'local_motion_blur_radius_list': [2, 1],
                  'local_motion_blur_inner_radius_list': [1.5, 0.999], 'local_motion_blur_multiplier_list': [0.4, 0]}
assert objects.region_params([]) == {}

print('MOTION_OK')
