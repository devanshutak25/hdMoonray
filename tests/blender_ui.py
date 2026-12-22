# Draws the add-on's Properties editor tabs in a real Blender window and screenshots them, to review the layout:
#   cd "C:\Program Files\Blender Foundation\Blender 5.3"
#   blender.exe --factory-startup --python tests\blender_ui.py -- <addon_parent> <out_dir> [open]
# "open" starts every MoonRay panel expanded (panels are DEFAULT_CLOSED otherwise). Also shows a few shader nodes as they
# are when added. Writes one PNG per tab, prints MOONRAY_TEST_OK; errors in a panel's draw show up as a Traceback.
import sys
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).parent))
import harness  # noqa: E402

out, *args = harness.start_in_dir(register=False)  # the panels are changed first
import moonray_hydra  # noqa: E402
from moonray_hydra import settings  # noqa: E402

shown = {n for p in settings.PANELS if not callable(p[3]) for n in p[3]} | {  # and the draw functions' own
    'sampling_mode', 'pixel_samples', 'target_adaptive_error', 'min_adaptive_samples', 'max_adaptive_samples',
    'pixel_filter', 'pixel_filter_width', 'slerp_xforms', 'texture_cache_size', 'texture_file_handles', 'texture_blur',
    'cryptomatte_multi_presence', 'deep_format', 'deep_curvature_tolerance', 'deep_z_tolerance',
    'deep_vol_compression_res'}
print('MISSING FROM THE PANELS', sorted(settings.SCENE_VARIABLES.keys() - shown))

ours = [c for c in (*moonray_hydra._classes, *settings.CLASSES) if issubclass(c, bpy.types.Panel)]
if 'open' in args:
    for c in ours:
        c.bl_options = set(getattr(c, 'bl_options', ())) - {'DEFAULT_CLOSED'}
moonray_hydra.register()

scene = bpy.context.scene
scene.render.engine = 'HYDRA_MOONRAY'
scene.render.use_motion_blur = True
bpy.context.preferences.view.show_splash = False
cube, light, cam = (bpy.data.objects[n] for n in ('Cube', 'Light', 'Camera'))
cam.data.dof.use_dof = True
for kind in ('GOBO', 'BLOCKER'):
    f = light.data.moonray.filters.add()
    f.type = kind
light.data.moonray.filter_index = 1
scene.view_layers[0].use_pass_cryptomatte_object = scene.view_layers[0].use_pass_cryptomatte_material = True
curves = bpy.data.objects.new('Curves', bpy.data.hair_curves.new('Curves'))
scene.collection.objects.link(curves)

NODES = ('DwaBaseMaterial', 'DwaSkinMaterial', 'DwaMixMaterial', 'HairMaterial_v3', 'ImageMap', 'NoiseMap_v2', 'RampMap',
         'EnvLight', 'BaseVolume', 'NormalDisplacement')


def area():
    win = bpy.context.window_manager.windows[0]
    return win, max(win.screen.areas, key=lambda a: a.width * a.height)


def properties(context):
    def go():
        area()[1].spaces.active.context = context
    return go


def select(ob):  # a step of its own: the tabs it has are only known after a redraw
    def go():
        bpy.context.view_layer.objects.active = ob
    return go


def mode(**values):
    return lambda: [setattr(scene.moonray, k, v) for k, v in values.items()]


def pano():
    cam.data.type = 'PANO'


def node_editor():
    a = area()[1]
    a.ui_type = 'ShaderNodeTree'
    bpy.context.view_layer.objects.active = cube
    nt = cube.active_material.node_tree
    nt.nodes.clear()
    for i, c in enumerate(NODES):
        n = nt.nodes.new('MoonRay_' + c)
        n.location, n.select = (i % 4 * 290, -(i // 4) * 480), False


def view_nodes():
    win, a = area()
    region = next(r for r in a.regions if r.type == 'WINDOW')
    with bpy.context.temp_override(window=win, area=a, region=region):
        bpy.ops.node.view_all()


STEPS = [('render', properties('RENDER')), ('render_adaptive', mode(sampling_mode='adaptive', viewport_samples=0)),
         ('view_layer', properties('VIEW_LAYER')), ('world', properties('WORLD')),
         (None, select(cube)), ('object_mesh', properties('OBJECT')), ('material', properties('MATERIAL')),
         (None, select(curves)), ('object_curves', properties('OBJECT')),
         (None, select(light)), ('object_light', properties('OBJECT')), ('light', properties('DATA')),
         (None, select(cam)), ('camera', properties('DATA')), ('camera_pano', pano),
         (None, node_editor), ('nodes', view_nodes)]


def run():
    win, a = area()
    if run.shot:
        region = next(r for r in a.regions if r.type == 'WINDOW')
        with bpy.context.temp_override(window=win, area=a, region=region):
            bpy.ops.screen.screenshot_area(filepath=str(out / f'{run.shot}.png'))
    if not STEPS:
        print('MOONRAY_TEST_OK', flush=True)
        bpy.ops.wm.quit_blender()
        return None
    run.shot, action = STEPS.pop(0)
    action()
    a.tag_redraw()
    return 1.2


def start():
    area()[1].ui_type = 'PROPERTIES'
    run.shot = None


bpy.app.timers.register(start, first_interval=1.5)
bpy.app.timers.register(run, first_interval=2.5)
