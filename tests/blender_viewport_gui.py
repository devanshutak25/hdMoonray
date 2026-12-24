# MoonRay in Blender's interactive viewport (GUI, not -b). Run from Blender's own folder (search path gotcha):
#   cd "C:\Program Files\Blender Foundation\Blender 5.3"
#   blender.exe --factory-startup --python tests\blender_viewport_gui.py -- <addon_parent> <out_dir>
# Switches the 3D viewport to Rendered shading, then edits materials (Blender and MoonRay nodes), the world (colour,
# HDRI, procedural dome), objects, the light, the camera and a MoonRay setting, screenshotting the viewport after each
# edit. Each check compares a screenshot with the one before the edit. Prints MOONRAY_TEST_OK or MOONRAY_TEST_FAIL,
# writes <out_dir>/results.json, then quits Blender (exit code 1 if a check failed).
import json
import math
import sys
import time
import traceback
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
import harness  # noqa: E402

out_dir, *_args = harness.start_in_dir()

scene = bpy.context.scene
scene.render.engine = 'HYDRA_MOONRAY'
scene.moonray.viewport_samples = 64  # slow enough to see progressive refinement
bpy.context.preferences.view.show_splash = False
cube, light, cam = bpy.data.objects['Cube'], bpy.data.objects['Light'], bpy.data.objects['Camera']
bpy.ops.mesh.primitive_plane_add(size=12, location=(0, 0, -1))
floor = bpy.context.object
floor.data.materials.append(bpy.data.materials.new('Floor'))
cube_mat = cube.active_material
cube_mat.node_tree.nodes['Principled BSDF'].inputs['Base Color'].default_value = (0.8, 0.8, 0.8, 1)
light.data.energy = 1500

results = []


def log(*a):
    print('MRGUI', *a, flush=True)


def view3d():
    for win in bpy.context.window_manager.windows:
        for area in win.screen.areas:
            if area.type == 'VIEW_3D':
                region = next(r for r in area.regions if r.type == 'WINDOW')
                return win, area, region
    raise RuntimeError("no 3D viewport")


def space():
    return view3d()[1].spaces.active


def shoot(name):
    win, area, region = view3d()
    path = str(out_dir / f'{name}.png')
    with bpy.context.temp_override(window=win, area=area, region=region):
        bpy.ops.screen.screenshot_area(filepath=path)
    img = bpy.data.images.load(path)
    w, h = img.size
    px = np.empty(w * h * 4, np.float32)
    img.pixels.foreach_get(px)
    bpy.data.images.remove(img)
    # Drop the header/toolbar strips: keep the inner 80%.
    a = px.reshape(h, w, 4)[:, :, :3]
    a = a[int(h * .1):int(h * .9), int(w * .1):int(w * .9)]
    return path, a


def stats(a):
    noise = float(np.abs(np.diff(a, axis=1)).mean())
    return {'mean': [round(float(c), 4) for c in a.reshape(-1, 3).mean(0)], 'std': round(float(a.std()), 4),
            'noise': round(noise, 5)}


def changed(before, after, thr=0.04):
    """Mask of pixels that changed, and the mean colour of those pixels after the change."""
    d = np.abs(after - before).max(axis=2) > thr
    frac = float(d.mean())
    col = after[d].mean(0).tolist() if d.any() else [0, 0, 0]
    return round(frac, 4), [round(c, 3) for c in col]


def check(name, ok, **info):
    results.append({'check': name, 'ok': bool(ok), **info})
    log('PASS' if ok else 'FAIL', name, json.dumps(info))


def redraw():
    view3d()[1].tag_redraw()


# --- edits -------------------------------------------------------------------------------------------------------

def set_principled_red():
    cube_mat.node_tree.nodes['Principled BSDF'].inputs['Base Color'].default_value = (0.8, 0.02, 0.02, 1)


def moonray_node_material():
    m = bpy.data.materials.new('MRNative')
    nt = m.node_tree
    for n in list(nt.nodes):
        if n.bl_idname != 'ShaderNodeOutputMaterial':
            nt.nodes.remove(n)
    dwa = nt.nodes.new('MoonRay_DwaBaseMaterial')
    dwa.sockets()['albedo'].default_value = (0.02, 0.8, 0.02, 1)
    nt.links.new(dwa.outputs[0], nt.nodes['Material Output'].inputs['Surface'])
    cube.material_slots[0].material = m


def moonray_node_edit():
    dwa = next(n for n in bpy.data.materials['MRNative'].node_tree.nodes if n.bl_idname == 'MoonRay_DwaBaseMaterial')
    dwa.sockets()['albedo'].default_value = (0.02, 0.02, 0.8, 1)


def world_color():
    bg = scene.world.node_tree.nodes['Background']
    bg.inputs['Color'].default_value = (0.05, 0.4, 0.05, 1)
    bg.inputs['Strength'].default_value = 1.0


_hdri = None


def world_hdri():
    global _hdri
    W, H = 64, 32
    img = bpy.data.images.new("gui_hdri", W, H, float_buffer=True)
    img.colorspace_settings.is_data = True
    px = np.zeros((H, W, 4), np.float32)
    px[..., 3] = 1
    px[:, :, 0] = 0.6  # magenta-ish everywhere
    px[:, :, 2] = 0.6
    img.pixels.foreach_set(px.ravel())
    img.filepath_raw = str(out_dir / 'gui_hdri.exr')
    img.file_format = 'OPEN_EXR'
    img.save()
    nt = scene.world.node_tree
    env = nt.nodes.new('ShaderNodeTexEnvironment')
    env.image = img
    nt.links.new(env.outputs['Color'], nt.nodes['Background'].inputs['Color'])
    _hdri = env


def world_procedural():
    nt = scene.world.node_tree
    tc, sep, ramp = (nt.nodes.new(t) for t in ('ShaderNodeTexCoord', 'ShaderNodeSeparateXYZ', 'ShaderNodeValToRGB'))
    nt.links.new(tc.outputs['Generated'], sep.inputs[0])
    nt.links.new(sep.outputs['Z'], ramp.inputs['Fac'])
    ramp.color_ramp.elements[0].color = (0.8, 0.5, 0.1, 1)
    ramp.color_ramp.elements[1].color = (0.8, 0.5, 0.1, 1)
    nt.links.new(ramp.outputs['Color'], nt.nodes['Background'].inputs['Color'])


def world_procedural_edit():
    for e in scene.world.node_tree.nodes['Color Ramp'].color_ramp.elements:
        e.color = (0.1, 0.2, 0.9, 1)


def move_cube():
    cube.location.x += 1.5


def move_light():
    light.location = (-4, -1, 3)


def move_camera():
    cam.location.z += 2.0
    cam.rotation_euler.x -= math.radians(15)


def setting_shadows():
    scene.moonray.enable_shadowing = False


def light_energy():
    light.data.energy = 6000


def link_light_excluding_cube():
    c = bpy.data.collections.new('Receivers')
    c.objects.link(cube)
    c.collection_objects[0].light_linking.link_state = 'EXCLUDE'
    light.light_linking.receiver_collection = c


def unlink_light():
    light.light_linking.receiver_collection = None


def hide_cube_from_camera():
    cube.visible_camera = not cube.visible_camera


def subdivide_cube():
    cube.moonray.subdivision = 'CATMULL_CLARK' if cube.moonray.subdivision == 'NONE' else 'NONE'


def paint_cube():
    """A colour attribute feeding the material: sent beside Blender's Hydra data."""
    a = cube.data.color_attributes.new('Paint', 'FLOAT_COLOR', 'CORNER')
    for d in a.data:
        d.color = 0.9, 0.9, 0.02, 1
    m = bpy.data.materials.new('Painted')
    nt = m.node_tree
    n = nt.nodes.new('ShaderNodeVertexColor')
    n.layer_name = 'Paint'
    nt.links.new(n.outputs['Color'], nt.nodes['Principled BSDF'].inputs['Base Color'])
    cube.material_slots[0].material = m


def light_filter():
    f = light.data.moonray.filters.add()
    f.type, f.color = 'INTENSITY', (1, 0.05, 0.05)


def light_filter_remove():
    light.data.moonray.filters.clear()


def denoise():
    scene.moonray.viewport_denoise = True


def object_color():
    cube.moonray.ray_epsilon = 0.0
    cube.color = 0.02, 0.02, 0.9, 1


def use_object_color():
    nt = cube.active_material.node_tree
    n = nt.nodes.new('ShaderNodeObjectInfo')
    nt.links.new(n.outputs['Color'], nt.nodes['Principled BSDF'].inputs['Base Color'])


# Each step: (name, edit, seconds to wait, check(before, after) -> (ok, info)).
def expect_hue(channel):
    def f(before, after):
        frac, col = changed(before, after)
        others = [c for i, c in enumerate(col) if i != channel]
        return frac > 0.003 and col[channel] > 1.2 * max(others), {'changed': frac, 'changed_color': col}
    return f


def expect_change(min_frac=0.003):
    def f(before, after):
        frac, col = changed(before, after)
        return frac > min_frac, {'changed': frac, 'changed_color': col}
    return f


def expect_lit_change(before, after):
    """Changed, and not to black: a MeshLight dome that didn't build renders the background (and its light) black."""
    frac, col = changed(before, after)
    return frac > 0.003 and min(col) > 0.35, {'changed': frac, 'changed_color': col}


def expect_brighter(before, after):
    frac, col = changed(before, after)
    return frac > 0.003 and after.mean() > before.mean(), {'changed': frac, 'mean_before': float(before.mean()),
                                                          'mean_after': float(after.mean())}


STEPS = [
    ('material_principled', set_principled_red, 5, expect_hue(0)),
    ('moonray_node_assign', moonray_node_material, 6, expect_hue(1)),
    ('moonray_node_edit', moonray_node_edit, 5, expect_hue(2)),
    ('world_color', world_color, 5, expect_hue(1)),
    ('world_hdri', world_hdri, 6, expect_change()),
    ('world_procedural', world_procedural, 6, expect_lit_change),
    ('world_procedural_edit', world_procedural_edit, 6, expect_hue(2)),
    ('move_object', move_cube, 5, expect_change()),
    ('move_light', move_light, 5, expect_change()),
    ('light_energy', light_energy, 5, expect_brighter),
    ('move_camera', move_camera, 5, expect_change()),
    ('paint_attribute', paint_cube, 6, expect_change()),
    ('object_color_node', use_object_color, 5, expect_change()),
    ('object_color_edit', object_color, 5, expect_hue(2)),
    ('light_link', link_light_excluding_cube, 5, expect_change()),
    ('light_unlink', unlink_light, 5, expect_change()),
    ('hide_from_camera', hide_cube_from_camera, 5, expect_change()),
    ('show_to_camera', hide_cube_from_camera, 5, expect_change()),
    ('subdivide', subdivide_cube, 5, expect_change()),
    ('unsubdivide', subdivide_cube, 5, expect_change()),
    ('light_filter', light_filter, 5, lambda b, a: (a[..., 1].mean() < 0.9 * b[..., 1].mean() and abs(a[..., 0].mean() - b[..., 0].mean()) < 0.02, {'mean_before': stats(b)['mean'], 'mean_after': stats(a)['mean']})),
    ('light_filter_remove', light_filter_remove, 5, expect_change()),
    ('denoise', denoise, 5, lambda b, a: (stats(a)['noise'] <= stats(b)['noise'] * 1.05 and a.mean() > 0.5 * b.mean(),
                                          {'noise': [stats(b)['noise'], stats(a)['noise']]})),
    ('render_setting', setting_shadows, 5, expect_change()),
]


# Optional step names after <out_dir> run only those steps; "pre:<step>" applies a step before Rendered mode starts.
for a in _args:
    if a.startswith('pre:'):
        next(s for s in STEPS if s[0] == a[4:])[1]()
_only = [a for a in _args if not a.startswith('pre:')]
if _only:
    STEPS = [s for s in STEPS if s[0] in _only]


def run():
    """Generator driven by a timer: yields seconds to wait."""
    win, area, region = view3d()
    sp = area.spaces.active
    sp.overlay.show_overlays = False
    sp.show_gizmo = False
    sp.region_3d.view_perspective = 'CAMERA'
    sp.shading.type = 'RENDERED'
    redraw()
    t0 = time.time()
    shots = []
    for t in (0.5, 2, 8):
        yield t0 + t - time.time()
        path, a = shoot(f'00_start_{t}s')
        shots.append((path, a, stats(a)))
        log('start', t, shots[-1][2])
    s = shots[-1][2]
    check('viewport_shows_render', s['std'] > 0.02 and max(s['mean']) > 0.02, **s, shot=shots[-1][0])
    check('progressive_refinement', shots[0][2]['noise'] > shots[-1][2]['noise'] or
          float(np.abs(shots[0][1] - shots[-1][1]).max()) > 0.02,
          noise=[x[2]['noise'] for x in shots], shots=[x[0] for x in shots])
    # Fewer samples from here on, so every edit converges within its wait: unchanged pixels then match exactly.
    scene.moonray.viewport_samples = 8
    redraw()
    yield 5
    last = shoot('00_baseline')[1]
    for i, (name, edit, wait, test) in enumerate(STEPS, 1):
        try:
            edit()
        except Exception:
            traceback.print_exc()
            check(name, False, error='edit raised')
            continue
        redraw()
        yield 0.2  # timers count from before a slow edit (generating a MoonRay node's tree takes seconds)
        yield wait
        path, a = shoot(f'{i:02d}_{name}')
        ok, info = test(last, a)
        check(name, ok, shot=path, **info)
        last = a
    # Material Preview is EEVEE's, with every engine.
    sp.shading.type = 'MATERIAL'
    yield 10  # it may compile its shaders
    path, a = shoot('89_material_preview')
    check('material_preview', a.std() > 0.02, shot=path, **stats(a))
    # Solid and back, then toggle quickly.
    sp.shading.type = 'SOLID'
    yield 1.5
    shoot('90_solid')
    for k in range(6):
        sp.shading.type = 'RENDERED' if k % 2 == 0 else 'SOLID'
        redraw()
        yield 0.4
    sp.shading.type = 'RENDERED'
    redraw()
    yield 5
    path, a = shoot('91_rendered_again')
    s = stats(a)
    check('rendered_after_toggling', s['std'] > 0.02, shot=path, **s)
    yield 0.5


_gen = run()


def tick():
    try:
        wait = next(_gen)
        return max(0.05, wait)
    except StopIteration:
        pass
    except Exception:
        traceback.print_exc()
        check('script', False, error=traceback.format_exc())
    ok = all(r['ok'] for r in results)
    (out_dir / 'results.json').write_text(json.dumps(results, indent=1))
    log('MOONRAY_TEST_OK' if ok else 'MOONRAY_TEST_FAIL', sum(r['ok'] for r in results), '/', len(results))
    if not ok:
        harness.failed()
    bpy.ops.wm.quit_blender()
    return None


bpy.app.timers.register(tick, first_interval=2.0)
