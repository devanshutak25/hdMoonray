# Draws the add-on's Properties editor tabs in a real Blender window and screenshots them, to review the layout:
#   cd "C:\Program Files\Blender Foundation\Blender 5.3"
#   blender.exe --factory-startup --python tests\blender_ui.py -- <addon_parent> <out_dir> [open]
# "open" starts every MoonRay panel expanded (panels are DEFAULT_CLOSED otherwise). Also shows a few shader nodes as they
# are when added. Writes one PNG per tab, then draws the expanded panels for every kind of light, filter, camera, object
# and pass. Prints MOONRAY_TEST_OK; an error in a panel's draw shows up as a Traceback, and Blender exits with code 1.
import sys
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).parent))
import harness  # noqa: E402

out, *args = harness.start_in_dir(register=False)  # the panels are changed first
import moonray_hydra  # noqa: E402
from moonray_hydra import panels, settings  # noqa: E402

shown = {n for p in settings.PANELS if not callable(p[3]) for n in p[3]} | {  # and the draw functions' own
    'sampling_mode', 'pixel_samples', 'target_adaptive_error', 'min_adaptive_samples', 'max_adaptive_samples',
    'pixel_filter', 'pixel_filter_width', 'slerp_xforms', 'texture_cache_size', 'texture_file_handles', 'texture_blur',
    'cryptomatte_multi_presence', 'deep_format', 'deep_curvature_tolerance', 'deep_z_tolerance',
    'deep_vol_compression_res', 'fast_geometry_update'}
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


def VARIANTS():
    """Steps that only draw: every state of the panels."""
    if 'open' not in args:
        return []
    s, layer, data = scene.moonray, scene.view_layers[0], bpy.data
    curve, text, volume = data.curves.new('C', 'CURVE'), data.curves.new('T', 'FONT'), data.volumes.new('V')
    others = [data.objects.new(d.name if d else 'E', d) for d in (curve, text, volume, None)]
    for ob in others:
        scene.collection.objects.link(ob)
    cube.modifiers.new('Hair', 'PARTICLE_SYSTEM')

    def tab(ob, context):
        return [(None, select(ob)), (None, properties(context))]

    def values(block, **values):
        return None, lambda: [setattr(block, k, v) for k, v in values.items()]

    def kinds(block, name):
        return [i.identifier for i in block.bl_rna.properties[name].enum_items]

    def light_filter(kind):
        def go():
            light.data.moonray.filters[1].type = kind
        return None, go

    def display_filter(kind):
        return None, lambda: bpy.ops.moonray.display_filter_add(type=kind)

    steps = [(None, lambda: setattr(area()[1], 'ui_type', 'PROPERTIES')), *tab(light, 'DATA')]
    for kind in ('POINT', 'SPOT', 'SUN', 'AREA'):
        steps += [(None, lambda kind=kind: setattr(light.data, 'type', kind)),
                  *([light_filter(k) for k in kinds(light.data.moonray.filters[0], 'type')])]
    for shape in ('SQUARE', 'RECTANGLE', 'DISK', 'ELLIPSE'):
        steps.append((None, lambda shape=shape: setattr(light.data, 'shape', shape)))
    m = light.data.moonray
    steps += [values(m, portal=True), values(m, portal=False, clear_radius_falloff=1.0),
              values(light.data, use_shadow=False)]
    steps += tab(cam, 'DATA') + [values(cam.data, type=t) for t in ('ORTHO', 'PERSP', 'PANO')]
    steps += [values(cam.data, panorama_type=t) for t in kinds(cam.data, 'panorama_type')]
    steps += [values(scene.render, use_multiview=True), values(scene.render, use_multiview=False)]
    for ob in (*others, cube, curves):
        steps += tab(ob, 'OBJECT')
    steps += tab(cube, 'OBJECT') + [values(cube.moonray, subdivision='SIMPLE', motion_path='CURVED', velocity_blur=True),
                                    values(scene.render, use_motion_blur=False)]
    for context in ('PARTICLES', 'PHYSICS', 'MODIFIER', 'SCENE', 'OUTPUT', 'WORLD', 'MATERIAL', 'DATA'):
        steps.append((None, properties(context)))
    steps += tab(others[2], 'DATA') + [(None, properties('RENDER')), values(s, use_deep=True, use_checkpoint=True),
                                       values(s, use_split=True, split_machine=5), values(s, bake_type='AO')]
    steps += [(None, properties('VIEW_LAYER'))] + [display_filter(k) for k in panels.display_filters.FILTERS]
    steps += [(None, lambda k=k: bpy.ops.moonray.aov_preset(preset=k)) for k in panels.AOV_PRESETS]
    steps += [(None, lambda: setattr(layer, 'moonray_use_filters', False)), (None, lambda: None)]
    return steps


def run():
    win, a = area()
    if not STEPS and not run.varied:
        run.varied = True
        STEPS.extend(VARIANTS())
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
    return 0.15 if run.varied else 1.2


def start():
    area()[1].ui_type = 'PROPERTIES'
    run.shot, run.varied = None, False


bpy.app.timers.register(start, first_interval=1.5)
bpy.app.timers.register(run, first_interval=2.5)
