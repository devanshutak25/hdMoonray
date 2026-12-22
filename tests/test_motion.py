# The paths MoonRay is given for motion blur (dcc/blender/moonray_hydra/motion.py) without Blender; needs numpy:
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
motion, objects = load('motion', 'objects')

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


def moved(points=None, **kw):
    return motion.ObjectMotion(motion.Time(3.0, (-0.5, 0.5), 10.0), points=points, **kw)


def path(ob, data, points, m):
    return m._path(ob, data, points)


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
    v = motion.hermite_velocities(*q[:3], frames)
    same(bezier(q[0], q[2], *v, frames, 0.3), q[3])
    same(bezier(q[0], q[2], *v, frames, 0.5), q[1])

# Two frames: a straight line; another topology: none, and it says so
start, middle, end = path(ob(), data(), P, moved(P + 1))
same(start, P), same(middle, None), same(end, P + 1)
with contextlib.redirect_stdout(io.StringIO()) as said:
    same(path(ob(), data(), P, moved(np.zeros((5, 3))))[2], P)
assert 'changes topology' in said.getvalue()

# A velocity: over the shutter's 0.1 s, and never added to the second frame's points
start, middle, end = path(ob(velocity_blur=True), data(velocity=V), P, moved(P + 100))
assert start is P
same(middle, None), same(end, P + 0.2)
same(path(ob(velocity_blur=True, velocity_scale=10), data(velocity=V), P, moved())[2], P + 2)
# Blender's liquids: right at 25 frames per second and a Time Scale of 1 only
fluid = [NS(type='FLUID', fluid_type='DOMAIN', domain_settings=NS(time_scale=0.5))]
same(path(ob(velocity_blur=True, modifiers=fluid), data(velocity=V), P, moved())[2], P + 0.2 * 2.5 * 0.5)
with contextlib.redirect_stdout(io.StringIO()) as said:
    same(path(ob(velocity_blur=True, modifiers=fluid), data(velocity=V * 0), P, moved(P + 1))[2], P)
assert 'Uni Cache' in said.getvalue()
# Of a cache from the whole frame before: 0.05 s to the shutter's opening
start, middle, end = path(ob(velocity_blur=True, velocity_whole_frames=True), data(velocity=V), P, moved())
same(start, P + 0.1), same(end, P + 0.3)
# Without the attribute, or one of another size: back to the two frames
for d in (data(), data(velocity=V[:1])):
    same(path(ob(velocity_blur=True), d, P, moved(P + 1))[2], P + 1)
# With an acceleration it curves, but not curves
start, middle, end = path(ob(velocity_blur=True), data(velocity=V, acceleration=A), P, moved())
same(middle, P + 0.1 + 2 * 0.05 ** 2), same(end, P + 0.2 + 2 * 0.1 ** 2)
assert path(ob('CURVES', velocity_blur=True), data(velocity=V, acceleration=A), P, moved())[1] is None

# A third frame, and the object's transform in the points
turn = [np.array([[c, -s, 0, 1], [s, c, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]) for c, s in ((0.6, 0.8), (0, 1))]
start, middle, end = path(ob(), data(), P, moved(curved=True, turns=turn))
same(middle[1], [0.6 - 1.6 + 1, 0.8 + 1.2, 3]), same(end[1], [-2 + 1, 1, 3])
start, middle, end = path(ob(), data(), P, moved(P + 2, curved=True, half=P + 3))
same(middle, P + 3), same(end, P + 2)
same(path(ob(), data(), P, moved(P + 2, curved=True, half=P[:1]))[1], P + 1)  # half way is unusable: straight

# What is sent: as before without the new options, everything otherwise, and once more after that to put it back
ob_, store = ob(), objects.Store()
arrays = lambda m: store.motion_arrays(ob_, data(), P, m)
assert arrays(moved()) == {} and not store.moved
assert list(arrays(moved(P + 1))) == ['vertex_list_1'] and store.moved == {7}
full = arrays(moved(P + 1, curved=True, half=P + 3))
assert set(full) == {'vertex_list_0', 'vertex_list_1', 'velocity_list_0', 'velocity_list_1'}
assert not any(a is None for a in full.values()) and store.moved == {7}
assert store.moves(ob_, None)
back = arrays(None)
assert back.pop('vertex_list_0') is P and set(back.values()) == {None} and len(back) == 3 and not store.moved
assert not store.moves(ob_, None) and not store.moves(ob_, moved())
assert arrays(moved()) == {}
# Regions need the second sample of points that don't move
r = arrays(moved(regions={'use_local_motion_blur': True}))
assert r['vertex_list_1'] is P and r['velocity_list_0'] is None

# Regions: quaternions x y z w; no hard edge; those without a size are left out
got = motion.region_params([((1, 2, 3), (0.5, 0.1, 0.2, 0.3), (1, 2, 1), 2, 0.25, 0.4),
                             ((0, 0, 0), (1, 0, 0, 0), (1, 0, 1), 1, 0.5, 0),
                             ((0, 0, 0), (1, 0, 0, 0), (1, 1, 1), 0, 0, 0),
                             ((4, 5, 6), (1, 0, 0, 0), (1, 1, 1), 1, 0, 0)])
values = {k: v['v'] for k, v in got.items() if k != 'use_local_motion_blur'}
assert values == {'local_motion_blur_position_list': [[1, 2, 3], [4, 5, 6]],
                  'local_motion_blur_orient_list': [[0.1, 0.2, 0.3, 0.5], [0, 0, 0, 1]],
                  'local_motion_blur_scale_list': [[1, 2, 1], [1, 1, 1]], 'local_motion_blur_radius_list': [2, 1],
                  'local_motion_blur_inner_radius_list': [1.5, 0.999], 'local_motion_blur_multiplier_list': [0.4, 0]}
assert motion.region_params([]) == {}



# --- sampling: a scene whose objects are where the frame says --------------------------------------------------
class Matrix:
    """What the sampler asks of a matrix: a move along x, or a turn around z as well."""
    def __init__(self, x, turn=0.0):
        c, s = np.cos(turn), np.sin(turn)
        self.m = np.array([[c, -s, 0, x], [s, c, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]])

    __getitem__ = lambda self, i: self.m[i].tolist()
    __len__ = lambda self: 4
    __eq__ = lambda self, other: np.array_equal(self.m, other.m)
    copy = normalized = lambda self: self

    def inverted_safe(self):
        out = Matrix(0)
        out.m = np.linalg.inv(self.m)
        return out


class Scene:
    """A depsgraph and its engine. Objects: name -> function of the frame giving an object's attributes; instances:
    function of the frame giving (emitter, source, ID, x). Every frame has new objects at the same addresses."""

    def __init__(self, make, instances=lambda frame: (), camera=lambda frame: 0.0):
        self.make, self.source, self.at_camera, self.frames = make, instances, camera, []
        self.scene = NS(camera=NS(evaluated_get=lambda depsgraph: NS(matrix_world=Matrix(self.at_camera(self.now)))))
        self.scene_eval = NS(frame_current=10, frame_subframe=0.0, render=NS(
            use_motion_blur=True, motion_blur_shutter=1.0, motion_blur_position='CENTER', fps=24, fps_base=1.0))
        self.frame_set(10, 0.0)

    def frame_set(self, whole, sub):
        self.now = whole + sub
        self.frames.append(self.now)
        self.found = {}
        for i, (name, at) in enumerate(self.make.items()):
            o = bpy.types.Object()
            at = {'type': 'MESH', 'x': 0.0, 'points': P, 'deforms': False, 'curved': False, 'blur': True,
                  **at(self.now)}
            o.__dict__.update(
                name=name, type=at['type'], as_pointer=lambda i=i: i, matrix_world=Matrix(at['x'], at.get('turn', 0.0)),
                modifiers=[1] if at['deforms'] else [], particle_systems=at.get('hair', ()),
                data=NS(vertices=Points(at['points']), shape_keys=None, original=NS(animation_data=None)),
                moonray=NS(motion_blur=at['blur'], motion_path='CURVED' if at['curved'] else 'LINEAR',
                           blur_regions=at.get('regions'), velocity_blur=False))
            self.found[name] = o
        self.ids = [NS(name='not an object'), *self.found.values()]
        self.object_instances = [NS(is_instance=False)] + [
            NS(is_instance=True, parent=self.found[e], instance_object=self.found[s], persistent_id=[k],
               matrix_world=Matrix(x), particle_system=None) for e, s, k, x in self.source(self.now)]


class Points(list):
    def foreach_get(self, attr, out):
        out[:] = np.array(self, np.float32).ravel()


bpy.types.Object = type('Object', (), {})
motion._regions = lambda ob, depsgraph: {'at': depsgraph.now}
strands = lambda x: [NS(settings=NS(type='HAIR', render_type='PATH', render_step=0), particles=[1, 2],
                        co_hair=lambda ob, particle_no, step: (particle_no + x, 0, 0), as_pointer=lambda: 'psys')]


def sampled(**kw):
    instances, camera = kw.pop('instances', lambda frame: ()), kw.pop('camera', lambda frame: 0.0)
    s = Scene(kw, instances, camera)
    m = motion.sample(s, s)
    return s, m, {name: m.of(o) for name, o in s.found.items()}


# Close, then open, where the render is; half way only if something has a curved path
s, m, found = sampled(
    still=lambda f: {}, goes=lambda f: {'x': f}, lamp=lambda f: {'type': 'LIGHT', 'x': f},
    off=lambda f: {'x': f, 'blur': False},
    bends=lambda f: {'deforms': True, 'points': P + f}, idle=lambda f: {'deforms': True},
    grows=lambda f: {'deforms': True, 'points': P if f < 10 else P[:1]}, hairy=lambda f: {'hair': strands(f)},
    bald=lambda f: {'hair': strands(0)}, empty=lambda f: {'type': 'EMPTY', 'x': f}, camera=lambda frame: frame)
assert s.frames == [10, 10.5, 9.5] and m.time == (10, (-0.5, 0.5), 24)
assert m.camera == objects.matrix(Matrix(10.5))
nothing = motion.ObjectMotion(m.time)
assert found['still'] == found['idle'] == found['bald'] == nothing and found['off'] is found['empty'] is None
assert found['goes'] == found['lamp'] == nothing._replace(xform=objects.matrix(Matrix(10.5)))
same(found['bends'].points, P + 10.5)
assert found['bends'].xform is None and not found['bends'].curved and len(found['grows'].points) == 1
(start, end), = found['hairy'].hair.values()
same(start[:, 0], [9.5, 9.5, 10.5, 10.5]), same(end[:, 0], start[:, 0] + 1)

# Curved: the transforms relative to the one at open go into the points, but only of an object with a place of its own
s, m, found = sampled(
    turns=lambda f: {'curved': True, 'x': f, 'turn': f - 9.5},
    bends=lambda f: {'curved': True, 'deforms': True, 'points': P + f},
    still=lambda f: {'curved': True}, back=lambda f: {'curved': True, 'x': 1.0 * (f == 10)},
    leaf=lambda f: {'curved': True, 'x': f, 'regions': [1]}, regional=lambda f: {'regions': [1]}, tree=lambda f: {},
    instances=lambda f: [('tree', 'leaf', 0, f), ('tree', 'leaf', 1, 0.0)])
assert s.frames == [10, 10.5, 10, 9.5]
s.frames.clear()
s.scene_eval.render.motion_blur_position = 'START'
assert motion.sample(s, s).time.interval == (0, 1) and s.frames == [11, 10.5, 10]
t = found['turns']
assert t.curved and t.half is None and t.xform == objects.matrix(Matrix(10.5, 1.0))
for got, x, turn in zip(t.turns, (0.5, 1.0), (0.5, 1.0)):
    same(got, Matrix(x, turn).m)
assert found['back'].turns and found['back'].xform is None and found['still'] == nothing
same(found['bends'].half, P + 10), same(found['bends'].points, P + 10.5)
assert found['bends'].curved and found['bends'].turns is None
assert found['regional'].regions == {'at': 10.5}  # at close
leaf = found['leaf']
assert not leaf.curved and leaf.turns is None and leaf.regions == {}
assert [x.m[0, 3] for x in leaf.instances] == [9.5, 10.5] and not found['tree'].instances

# An object that only is there at open has no other sample, but may have velocities
s = Scene({'late': lambda f: {'blur': f < 10}})
assert motion.sample(s, s).of(s.found['late']) == nothing
# Nothing to do; and an error leaves the depsgraph where it was
s.scene_eval.render.use_motion_blur = False
assert motion.sample(s, s) is None and motion.overrides(None) == {'render': {'motionSteps': None}}
s = Scene({'broken': lambda f: {'points': P[:1 // (f != 9.5)]}})
try:
    motion.sample(s, s)
except ZeroDivisionError:
    assert s.now == 10
else:
    raise AssertionError('no error')

print('MOTION_OK')
