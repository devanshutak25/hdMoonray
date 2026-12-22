# Motion blur (final renders): moves the depsgraph through the shutter and records what each object does meanwhile, as
# one ObjectMotion each, which objects.py turns into settings. Hydra gets a single time sample, at shutter open.
import math
from typing import NamedTuple

import bpy
import numpy as np

from . import objects

# MoonRay's velocities are per second of the scene variable fps, which nobody sets.
MOONRAY_FPS = 24.0


def velocity_path(points, velocity, acceleration, times):
    """Where points with a velocity (and an acceleration, or None) are at each of the times, in seconds."""
    return [points + t * velocity + (0 if acceleration is None else t * t / 2 * acceleration) for t in times]


def hermite_velocities(start, middle, end, frames):
    """velocity_list_0 and velocity_list_1 that make MoonRay's cubic the parabola through three positions, at shutter
    open, half way and at close."""
    rate = MOONRAY_FPS / frames
    return (4 * middle - 3 * start - end) * rate, (start - 4 * middle + 3 * end) * rate


def shutter(scene):
    """(open, close) in frames relative to the current frame, or None without motion blur."""
    r = scene.render
    if not r.use_motion_blur or r.motion_blur_shutter <= 0:
        return None
    start = {'START': 0.0, 'CENTER': -0.5, 'END': -1.0}[r.motion_blur_position] * r.motion_blur_shutter
    return start, start + r.motion_blur_shutter


def frame_set(engine, frame):
    whole = math.floor(frame)
    engine.frame_set(whole, frame - whole)


class Time(NamedTuple):
    frame: float  # the frame being rendered
    interval: tuple  # shutter open and close, relative to it
    fps: float


class ObjectMotion(NamedTuple):
    """What an object with motion blur does while the shutter is open. The defaults: nothing."""
    time: Time
    xform: list = None  # its transform at close, if that changes
    points: np.ndarray = None  # its points at close, if they change
    curved: bool = False  # its points go through half way: along a curve
    half: np.ndarray = None  # its points half way, if it deforms
    turns: list = None  # its transforms half way and at close as 4x4 arrays, relative to the one at open, for its points
    regions: dict = {}  # region_params()
    instances: list = ()  # if it is instanced: [an instance's transform at open, at close, the next's...]
    hair: dict = {}  # {particle system address: (points at open, at close)}

    def moves_points(self, ob):
        """False if point_arrays() is sure to be empty."""
        return bool(self.regions or ob.moonray.velocity_blur or self.curved or self.points is not None)

    def point_arrays(self, ob, data, points):
        """{attribute: array} that move an object's points, numbered like points: the second sample alone, or with
        others that replace Hydra's data. Empty if they stay."""
        start, middle, end = self._path(ob, data, points)
        arrays = {}
        if start is not points:
            arrays['vertex_list_0'] = start
        # With regions MoonRay drops an object's own motion too, unless there are two samples of its points.
        if self.regions or not np.array_equal(start, end) or middle is not None and not np.array_equal(start, middle):
            arrays['vertex_list_1'] = end
            if self.regions:
                arrays['vertex_list_0'] = start
            if middle is not None:
                velocities = hermite_velocities(start, middle, end, self.time.interval[1] - self.time.interval[0])
                if self.regions:  # it moves the points to world space, but not these
                    world = np.array(ob.matrix_world.to_3x3()).T
                    velocities = [v @ world for v in velocities]
                arrays['velocity_list_0'], arrays['velocity_list_1'] = velocities
        return arrays

    def _path(self, ob, data, points):
        """An object's points at shutter open, half way (None: on the straight line) and at close, all in its space at
        shutter open. points: the depsgraph's. The motion comes from one source, the velocities or the other samples."""
        s, time = ob.moonray, self.time
        start = end = points
        middle = None
        velocity = _point_vectors(data, 'velocity', len(points)) if s.velocity_blur else None
        if velocity is not None:
            # Seconds since the moment the points are from. Alembic caches and Cycles have units per second too.
            frame = time.frame + time.interval[0]
            begin = (frame - math.floor(frame)) / time.fps if s.velocity_whole_frames else 0.0
            length = (time.interval[1] - time.interval[0]) / time.fps
            acceleration = _point_vectors(data, 'acceleration', len(points))
            # The scale is one of time, so that Frames Per Second makes seconds of frames for both attributes.
            scale = s.velocity_scale * _velocity_unit(ob, velocity, time.fps)
            start, middle, end = velocity_path(points, velocity, acceleration, [
                t * scale for t in (begin, begin + length / 2, begin + length)])
            if begin == 0:
                start = points
            if acceleration is None and not self.curved:
                middle = None
        else:
            if self.points is not None and len(self.points) != len(points):
                print(f"MoonRay: '{ob.name}' changes topology during the shutter: no deformation blur (Velocity Blur, "
                      "in its Motion Blur panel, needs a velocity attribute)")
            elif self.points is not None:
                end = self.points
            if self.curved:
                middle = self.half if self.half is not None and len(self.half) == len(points) else (start + end) / 2
        if self.turns:
            middle, end = (p @ m[:3, :3].T + m[:3, 3] for p, m in zip((middle, end), self.turns))
        # shortcut: no curved paths for curves, XPU mode builds them with two samples (createRoundCurvesGAS).
        return start, None if ob.type == 'CURVES' else middle, end


class Motion(NamedTuple):
    time: Time
    camera: list  # the camera's transform at shutter close
    objects: dict  # {address: ObjectMotion} of the objects with motion blur

    def of(self, ob):
        """The ObjectMotion of an object or light, None if it isn't blurred."""
        return self.objects.get(ob.as_pointer())


def overrides(motion):
    if motion is None:
        return {'render': {'motionSteps': None}}
    start, close = motion.time.interval
    return {'render': {'motionSteps': motion.time.interval},
            'camera': {'xform1': motion.camera, 'mb_shutter_open': start, 'mb_shutter_close': close}}


def region_params(regions):
    """MoonRay's local motion blur from (position, quaternion as w x y z, scale, radius, softness, strength) tuples in
    world space."""
    def array(kind, values):
        return {'t': f'{kind}[]', 'v': values}

    def floats(values):
        return [float(x) for x in values]

    # A region without a size has no inverse.
    regions = [r for r in regions if r[3] > 0 and all(abs(x) > 1e-6 for x in r[2])]
    if not regions:
        return {}
    return {'use_local_motion_blur': True,
            'local_motion_blur_position_list': array('vec3', [floats(r[0]) for r in regions]),
            'local_motion_blur_orient_list': array('vec4', [floats((*r[1][1:], r[1][0])) for r in regions]),
            'local_motion_blur_scale_list': array('vec3', [floats(r[2]) for r in regions]),
            'local_motion_blur_radius_list': array('float', floats(r[3] for r in regions)),
            # Never the whole radius: MoonRay divides by the difference.
            'local_motion_blur_inner_radius_list': array('float', floats(
                r[3] * min(1 - r[4], 0.999) for r in regions)),
            'local_motion_blur_multiplier_list': array('float', floats(r[5] for r in regions))}


def _regions(ob, depsgraph):
    """region_params() of the empties in an object's Blur Regions, where they are now."""
    found = []
    for empty in ob.moonray.blur_regions.all_objects:
        if empty.type == 'EMPTY':
            empty = empty.evaluated_get(depsgraph)
            s = empty.moonray
            found.append((*empty.matrix_world.decompose(), empty.empty_display_size, s.region_softness,
                          s.region_strength))
    return region_params(found)


def _point_vectors(data, name, count):
    """A vector attribute of the points of a mesh or curves, None without one."""
    attr = data.attributes.get(name)
    if attr is None or attr.domain != 'POINT' or attr.data_type != 'FLOAT_VECTOR' or len(attr.data) != count:
        return None
    return objects._get(attr.data, 'vector', np.float32, 3)


def _velocity_unit(ob, velocity, fps):
    """What makes units per second of an object's velocities: 1, but for Mantaflow's liquids. Blender 5.3 ignores Time
    Scale there and is only right at 25 frames per second, in Cycles too (measured: tests/blender_velocity.py)."""
    domain = next((m.domain_settings for m in ob.modifiers if m.type == 'FLUID' and m.fluid_type == 'DOMAIN'), None)
    if domain is None:
        return 1.0
    if not velocity.any():
        print(f"MoonRay: '{ob.name}' has no velocities in its cache, so no blur: bake the mesh again with Speed "
              "Vectors on and the cache's Format set to Uni Cache (Blender 5.3 doesn't write them to OpenVDB)")
    return 25.0 / fps * domain.time_scale


# --- sampling -------------------------------------------------------------------------------------------------

def sample(engine, depsgraph):
    """The Motion of a render, None without motion blur. Leaves the depsgraph at shutter open."""
    scene = depsgraph.scene_eval
    # Not frame_current_final: frame_set() applies Time Stretching itself.
    interval, frame = shutter(scene), scene.frame_current + scene.frame_subframe
    if interval is None:
        return None
    try:
        return _sample(engine, depsgraph, Time(frame, interval, scene.render.fps / scene.render.fps_base))
    except Exception:
        frame_set(engine, frame)
        raise


def _instances(depsgraph):
    """{(emitter, instanced object, persistent ID): (transform, made by a particle system)}"""
    out = {}
    for inst in depsgraph.object_instances:
        if not inst.is_instance:
            continue
        source, emitter = inst.instance_object, inst.parent
        # Lights and volumes get a prim per instance, without a second transform.
        if source.type in objects.MESH_TYPES | {'CURVES'} and source.moonray.motion_blur and emitter.moonray.motion_blur:
            out[emitter.as_pointer(), source.as_pointer(), tuple(inst.persistent_id)] = (
                inst.matrix_world.copy(), inst.particle_system is not None)
    return out


def match_instances(start, end):
    """{instanced object's address: ObjectMotion.instances} from _instances() at shutter open and close. If an emitter's
    instances aren't the same ones at both, none of them is blurred: persistent IDs can be plain numbers, which then
    belong to other instances. Particles keep theirs when others are born or die."""
    changed = {key[0] for key in start.keys() ^ end.keys() if not (start.get(key) or end[key])[1]}
    out = {}
    for key, (xform, particle) in start.items():
        if key in end and (particle or key[0] not in changed) and end[key][0] != xform:
            out.setdefault(key[1], []).extend((xform, end[key][0]))
    return out


def _hair(ob):
    """{particle system index: object-space points of its hair}, in the order of Blender's Hydra export
    (io/usd/hydra/curves.cc, build_hair_data): hair by hair, without the children. GeometryMixin.cc compares them with
    the exported ones."""
    out = {}
    for i, psys in enumerate(ob.particle_systems):
        part = psys.settings
        if part.type != 'HAIR' or part.render_type != 'PATH' or not len(psys.particles):
            continue
        # shortcut: a Python call per point, seconds for a million; use a bulk accessor if Blender gets one.
        world = np.array([psys.co_hair(ob, particle_no=hair, step=step) for hair in range(len(psys.particles))
                          for step in range(2 ** part.render_step + 1)])
        inverse = np.array(ob.matrix_world.inverted_safe())
        out[i] = world @ inverse[:3, :3].T + inverse[:3, 3]
    return out


def _deforms(ob):
    return ob.type in ('MESH', 'CURVES') and (ob.modifiers or getattr(ob.data, 'shape_keys', None) or
                                              ob.data.original.animation_data)


def _state(ob):
    """An object's transform, and its points if something deforms them, else None."""
    return objects.matrix(ob.matrix_world), objects._points(ob) if _deforms(ob) else None


def _blurred(depsgraph):
    return {ob.as_pointer(): ob for ob in depsgraph.ids if isinstance(ob, bpy.types.Object) and (
        ob.type in objects.GEOMETRY_TYPES or ob.type == 'LIGHT') and ob.moonray.motion_blur}


def _sample(engine, depsgraph, time):
    start, close = time.interval
    frame_set(engine, time.frame + close)
    found, camera = _blurred(depsgraph), depsgraph.scene.camera
    end = {ptr: (*_state(ob), _hair(ob)) for ptr, ob in found.items()}
    curved = {ptr for ptr, ob in found.items() if ob.type in objects.MESH_TYPES and ob.moonray.motion_path == 'CURVED'}
    regions = {ptr: _regions(ob, depsgraph) for ptr, ob in found.items()  # MoonRay compares them with points at close
               if ob.type in objects.MESH_TYPES | {'CURVES'} and ob.moonray.blur_regions}
    camera = camera.evaluated_get(depsgraph) if camera is not None else None  # RNA gives the original
    camera_closed = objects.matrix(camera.matrix_world.normalized()) if camera is not None else None
    # Prototypes have no place of their own: neither a path nor regions can apply to them.
    instanced = {i.instance_object.as_pointer() for i in depsgraph.object_instances if i.is_instance} if (
        curved or regions) else set()
    instances = _instances(depsgraph)
    half = {}
    if curved:
        frame_set(engine, time.frame + (start + close) / 2)
        half = {ptr: _state(ob) for ptr, ob in _blurred(depsgraph).items() if ptr in curved}
    frame_set(engine, time.frame + start)
    instances = match_instances(_instances(depsgraph), instances)
    out = {}
    for ptr, ob in _blurred(depsgraph).items():
        if ptr not in end:
            out[ptr] = ObjectMotion(time)
            continue
        own = ptr not in instanced
        out[ptr] = _object_motion(time, ob, half.get(ptr), *end[ptr], own)._replace(
            regions=regions.get(ptr, {}) if own else {}, instances=instances.get(ptr, ()))
    return Motion(time, camera_closed, out)


def _object_motion(time, ob, half, xform, points, hair, own):
    """The ObjectMotion of an object at shutter open, from its _state() half way (None: no curved path) and its _state()
    and _hair() at close. own: it has a place of its own, which its points can go along."""
    now = objects.matrix(ob.matrix_world)
    if points is not None and np.array_equal(objects._points(ob), points):
        points = None
    half_xform, half_points = half or (now, None)
    turns = None
    if half and own and (half_xform != now or xform != now):
        inverse = np.array(ob.matrix_world.inverted_safe())
        turns = [inverse @ np.array(m).reshape(4, 4).T for m in (half_xform, xform)]
    # By index: frame_set() may have replaced the evaluated particle systems.
    moved = {ob.particle_systems[i].as_pointer(): (start, hair[i]) for i, start in _hair(ob).items()
             if i in hair and len(start) == len(hair[i]) and not np.array_equal(start, hair[i])}
    return ObjectMotion(time, xform if xform != now else None, points, turns is not None or half_points is not None,
                        half_points, turns, hair=moved)
