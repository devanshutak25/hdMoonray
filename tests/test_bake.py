# The maths of baking (dcc/blender/moonray_hydra/bake.py) and of Pointiness (objects.py) without Blender; needs numpy:
#   python tests/test_bake.py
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
bake, objects = load('bake', 'objects')


def close(a, b, tolerance=1e-6):
    assert np.shape(a) == np.shape(b) and np.allclose(a, b, atol=tolerance), (a, b)


def unit(v):
    v = np.array(v, float)
    return v / np.linalg.norm(v, axis=-1, keepdims=True)


# --- rasterize: values at texel centres, rows bottom-up --------------------------------------------------------
W, H = 6, 4
y, x = np.mgrid[:H, :W]
centres = np.stack([(x + 0.5) / W, (y + 0.5) / H], axis=-1)
quad = np.array([[(0, 0), (1, 0), (1, 1)], [(0, 0), (1, 1), (0, 1)]], float)
for uvs in (quad, quad[:, ::-1]):  # either winding
    image, covered = bake.rasterize(uvs, uvs, W, H)
    assert covered.all()
    close(image, centres)
left = quad * (0.5, 1)
image, covered = bake.rasterize(left, left, W, H)
assert (covered == (x < W / 2)).all() and not image[~covered].any()
# Beyond the image, without area, between texel centres
bigger = quad * 3 - 1
image, covered = bake.rasterize(bigger, bigger, W, H)
assert covered.all()
close(image, centres)
for uvs in (quad + 1, quad * (0, 1), quad * 0.01):
    assert not bake.rasterize(uvs, uvs, W, H)[1].any(), uvs

# Many small triangles (done together) give what two large ones do
n = 40
j, i = (g.ravel() for g in np.mgrid[:n, :n])
corners = np.array([[(0, 0), (1, 0), (1, 1)], [(0, 0), (1, 1), (0, 1)]], float)
fine = (np.stack([i, j], axis=1)[:, None, None] + corners).reshape(-1, 3, 2) / n
values = lambda uvs: np.concatenate([uvs, 1 - uvs[..., :1] * 2], axis=2)
(image, covered), (wanted, _) = (bake.rasterize(uvs, values(uvs), 130, 70) for uvs in (fine, corners))
assert covered.all()
close(image, wanted)

# --- to_tangent: the inverse of what a normal map shader does ---------------------------------------------------
# Rows of tangent-space normals, as a shader decodes them: x * tangent + y * sign * cross(normal, tangent) + z * normal.
wanted = unit([(0, 0, 1), (0.5, 0, 1), (0, 0.5, 1), (-0.3, 0.6, 0.4)])
turn = np.linalg.qr(np.random.default_rng(1).normal(size=(3, 3)))[0]
for sign in (1, -1):
    for n, t in (((0, 0, 1), (1, 0, 0)), ((0.1, 0.2, 0.8), (0.7, 0.3, -0.1))):
        # The second frame is as interpolation leaves them: neither unit length nor perpendicular
        n, t = np.array(n, float), np.array(t, float)
        local = wanted @ np.stack([t, sign * np.cross(n, t), n])
        frames = np.tile(np.concatenate([n, t, [sign]]), (len(wanted), 1))
        for scale in ((1, 1, 1), (2, 0.5, 3), (-1, 1, 1), (-2, -0.5, -3)):
            world = turn @ np.diag(scale)
            normals = unit(local @ np.linalg.inv(world))  # the inverse transposed, on rows
            close(bake.to_tangent(normals, frames, world), wanted)
            close(bake.to_tangent(-normals, frames, world), wanted)  # seen from the back
# +Y is up the V axis of a plane whose U and V are its X and Y (OpenGL); no normal is a flat one
flat = np.array([[0, 0, 1, 1, 0, 0, 1]], float)
close(bake.to_tangent(unit([(0, 1, 1)]), flat, np.eye(3)), unit([(0, 1, 1)]))
close(bake.to_tangent(np.zeros((1, 3)), flat, np.eye(3)), np.array([(0.0, 0.0, 1.0)]))

# --- the white materials of the AO bake -------------------------------------------------------------------------
surface = {'nodes': [{'path': '/n', 'type': 'RgbToNormalMap', 'params': {}},
                     {'path': '/p', 'type': 'DwaBaseMaterial', 'params': {'presence': 0.5, 'metallic': 1.0}}],
           'connections': [['/c', 'out', '/n', 'input'], ['/n', 'out', '/p', 'input_normal'],
                           ['/c', 'out', '/p', 'albedo']]}
white = bake._diffuse(surface, '/w')
assert white['connections'] == [['/c', 'out', '/n', 'input'], ['/n', 'out', '/w', 'input_normal']], white
assert white['nodes'][0] == surface['nodes'][0] and white['nodes'][1] == {
    'path': '/w', 'type': 'DwaBaseMaterial',
    'params': {'presence': 0.5, 'albedo': [1.0] * 3, 'show_specular': False, 'specular': 0.0}}, white
assert surface['nodes'][1]['params']['metallic'] == 1.0  # the original stays
assert len(bake._diffuse(None, '/w')['nodes']) == 1
empty = {'nodes': [], 'connections': []}  # a volume without a surface stays one
assert bake._diffuse(empty, '/w') == empty

# --- pointiness: Cycles' values ---------------------------------------------------------------------------------
# An octahedron: every edge leaves its corner 45 degrees below the tangent plane, 135 degrees from the normal
co = np.concatenate([np.eye(3), -np.eye(3)]).astype(np.float32)
edges = np.array([(i, j) for i in range(6) for j in range(i) if i - j != 3])
close(objects.pointiness(co, co, edges), np.full(6, 0.75))
close(objects.pointiness(co, -co, edges), np.full(6, 0.25))  # inside out: concave
# The same with separate faces: corners at one place count as one
faces = np.array([(a, b, c) for a in (0, 3) for b in (1, 4) for c in (2, 5)])
split, normals = co[faces].reshape(-1, 3), np.repeat(unit(co[faces].sum(axis=1)), 3, axis=0)
corners = np.arange(24).reshape(-1, 3)
close(objects.pointiness(split, normals, np.concatenate([corners[:, [0, 1]], corners[:, [1, 2]], corners[:, [2, 0]]])),
      np.full(24, 0.75))
# Flat is 0.5, a vertex without edges 0; one bump among flat vertices spreads to its neighbours only
grid = np.array([(i, j, 0) for j in range(5) for i in range(5)] + [(9, 9, 9)], np.float32)
up = np.tile(np.array([0, 0, 1], np.float32), (26, 1))
lines = np.array([(k, k + d) for k in range(25) for d in (1, 5) if (d == 5 and k < 20) or (d == 1 and k % 5 < 4)])
close(objects.pointiness(grid, up, lines), np.array([0.5] * 25 + [0.0]))
grid[12, 2] = 1
p = objects.pointiness(grid, up, lines)
assert p[12] > 0.5 and abs(p[0] - 0.5) < 1e-6, p[:25].reshape(5, 5)

print('BAKE_OK')
