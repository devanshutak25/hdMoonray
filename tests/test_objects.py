# Which prims a mesh becomes and which instances move (dcc/blender/moonray_hydra/objects.py, motion.py)
# without Blender; needs numpy:
#   python tests/test_objects.py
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


class Items(list):
    def foreach_get(self, attr, out):
        out[:] = np.array([getattr(x, attr) for x in self]).ravel()


def mesh(verts, *faces):
    """A mesh of (material index, vertices) faces, triangulated as fans."""
    corners, polygons, tris = [], [], []
    for i, (slot, vs) in enumerate(faces):
        first = len(corners)
        corners += [NS(vertex_index=v) for v in vs]
        polygons.append(NS(material_index=slot, loop_total=len(vs)))
        tris += [NS(loops=(first, first + k, first + k + 1), polygon_index=i) for k in range(1, len(vs) - 1)]
    return NS(vertices=range(verts), loops=Items(corners), polygons=Items(polygons), loop_triangles=Items(tris))


def prims(m, slots, polygons):
    return [tuple(x.tolist() for x in (s.verts, s.corners, s.faces, s.corner_faces))
            for s in objects.submeshes(m, slots, polygons)]


def slots_of(m, slots):
    return tuple(x.tolist() for x in objects.submesh_slots(m, slots))


# Two quads and a triangle on vertices 0-6; vertex 7 is loose. Corners: 0-3, 4-7, 8-10.
#   face 0: slot 2, vertices 3 2 1 0; face 1: slot 0, vertices 2 3 5 4; face 2: slot 2, vertices 6 5 0
m = mesh(8, (2, (3, 2, 1, 0)), (0, (2, 3, 5, 4)), (2, (6, 5, 0)))
# Slot 1 has no faces: no prim, and the numbers stay consecutive.
assert slots_of(m, 3) == ([0, 2], [1, 0, 1])
assert prims(m, 3, True) == [
    ([2, 3, 5, 4], [4, 5, 6, 7], [1], [1, 1, 1, 1]),
    ([3, 2, 1, 0, 6, 5], [0, 1, 2, 3, 8, 9, 10], [0, 2], [0, 0, 0, 0, 2, 2, 2])]
assert prims(m, 3, False) == [  # triangles 0 1 2, 0 2 3 of each quad
    ([2, 3, 5, 4], [4, 5, 6, 4, 6, 7], [1, 1], [1] * 6),
    ([3, 2, 1, 0, 6, 5], [0, 1, 2, 0, 2, 3, 8, 9, 10], [0, 0, 2], [0] * 6 + [2] * 3)]

# Out-of-range slots go to the last one; without slots there is one prim. The loose vertex keeps the order of first use
assert slots_of(m, 2) == ([0, 1], [1, 0, 1]) and [p[0] for p in prims(m, 2, True)] == [p[0] for p in prims(m, 3, True)]
for slots in (0, 1):
    assert slots_of(m, slots) == ([0], [0, 0, 0])
    assert prims(m, slots, True) == [
        ([3, 2, 1, 0, 5, 4, 6], list(range(11)), [0, 1, 2], [0] * 4 + [1] * 4 + [2] * 3)]

# One prim with every vertex: the mesh's own order. Two prims never have it, also if one uses every vertex
assert prims(mesh(3, (0, (2, 0, 1))), 1, True) == [([0, 1, 2], [0, 1, 2], [0], [0, 0, 0])]
assert [p[0] for p in prims(mesh(3, (0, (2, 0, 1)), (1, (1, 2, 0))), 2, True)] == [[2, 0, 1], [1, 2, 0]]
assert prims(mesh(3), 1, True) == [] and slots_of(mesh(3), 1) == ([], [])

# Instances: (emitter, instanced object, persistent ID): (transform, made by a particle system). Those that stay are
# left out, and the order doesn't matter
start = {(1, 7, (0,)): ('a', False), (1, 7, (1,)): ('b', False), (1, 8, (2,)): ('c', False), (2, 7, (0,)): ('d', False)}
end = {(2, 7, (0,)): ('D', False), (1, 8, (2,)): ('C', False), (1, 7, (1,)): ('B', False), (1, 7, (0,)): ('a', False)}
assert motion.match_instances(start, end) == {7: ['b', 'B', 'd', 'D'], 8: ['c', 'C']}
assert motion.match_instances(start, start) == motion.match_instances({}, end) == {}
# One more or one less: none of that emitter's is blurred, whatever it instances; other emitters' are
for a, b in ((start, {**end, (1, 7, (3,)): ('n', False)}), ({**start, (1, 7, (3,)): ('n', False)}, end),
             (start, {k: v for k, v in end.items() if k != (1, 8, (2,))}),
             (start, {(1, 9, k[2]) if k == (1, 8, (2,)) else k: v for k, v in end.items()})):
    assert motion.match_instances(a, b) == {7: ['d', 'D']}
# Particles keep their ID when others are born or die
assert motion.match_instances({(1, 7, (0,)): ('a', True), (1, 7, (1,)): ('b', True)},
                               {(1, 7, (1,)): ('B', True), (1, 7, (2,)): ('c', True)}) == {7: ['b', 'B']}

# The grid of a volume: the one the material that is rendered reads, which may be the view layer's override
objects._visibility = lambda ob: {}
objects._vdb_file = lambda volume: 'C:/smoke.vdb'
objects.export.density_grid = lambda material: material


class Anything:
    __getattr__ = lambda self, name: 0


cloud = Anything()
cloud.type, cloud.moonray, cloud.particle_systems = 'VOLUME', Anything(), ()
for slots, override, want in ((['smoke'], None, 'smoke'), (['smoke'], 'clay', 'clay'), ([None, 'smoke'], 'clay', 'clay'),
                              ([None], 'clay', 'density')):  # an empty slot shows no override
    cloud.material_slots = [NS(material=m) for m in slots]
    assert objects._object_params(cloud, override)['density_grid'] == want, (slots, override)

print('OBJECTS_OK')
