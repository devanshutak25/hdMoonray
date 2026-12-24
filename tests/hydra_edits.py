# Edits a stage between renders of one Hydra engine and compares each image with a new engine's: stale images, crashes,
# renders that never end. No window. Run it in hython with the environment of scripts/houdini_env.ps1:
#   hython tests/hydra_edits.py OUT_DIR
# HDMOONRAY_EXEC_MODE picks the mode. An error Hydra reports fails it too.
import ctypes
import os
import sys
import time

import hou
import numpy as np
from PIL import Image
from pxr import Gf, Plug, Sdf, Usd, UsdAppUtils, UsdGeom, UsdImagingGL, UsdLux, UsdShade, UsdVol, Vt

RENDERER = 'HdMoonrayRendererPlugin'
OUT = sys.argv[1]
os.makedirs(OUT, exist_ok=True)

stage = Usd.Stage.CreateInMemory()
camera = UsdGeom.Camera.Define(stage, '/camera')
camera.CreateClippingRangeAttr((0.1, 1000))
camera.CreateHorizontalApertureAttr(36)
camera.CreateVerticalApertureAttr(27)
camera.AddTranslateOp().Set((0, 1, 9))


def cube(name, at, size=(1, 1, 1), color=(0.7, 0.7, 0.7)):
    c = UsdGeom.Cube.Define(stage, name)
    c.CreateSizeAttr(1)
    c.CreateDisplayColorAttr([color])
    c.AddTranslateOp().Set(at)
    c.AddScaleOp().Set(size)
    return c


def light(name, x, color=(1, 1, 1), intensity=150):
    s = UsdLux.SphereLight.Define(stage, name)
    s.CreateNormalizeAttr(True)
    s.CreateIntensityAttr(intensity)
    s.CreateColorAttr(color)
    s.AddTranslateOp().Set((x, 4, 3))
    return UsdLux.LightAPI(s)


def instances(count):
    instancer.GetProtoIndicesAttr().Set([0] * count)
    instancer.GetPositionsAttr().Set([(i - 2, 2, 0) for i in range(count)])


def link(target):
    links = red.GetLightLinkCollectionAPI()
    links.CreateIncludeRootAttr(not target)
    links.CreateIncludesRel().SetTargets([target] if target else [])


def surface(shader_class, **inputs):
    shader.CreateIdAttr(shader_class)
    for name, value in inputs.items():
        kind = Sdf.ValueTypeNames.Float if isinstance(value, float) else Sdf.ValueTypeNames.Color3f
        shader.CreateInput(name, kind).Set(value)


def creases(indices):
    blob.CreateCreaseIndicesAttr(indices)
    blob.CreateCreaseLengthsAttr([len(indices)] if indices else [])
    blob.CreateCreaseSharpnessesAttr([10] if indices else [])


def corners(indices):
    blob.CreateCornerIndicesAttr(indices)
    blob.CreateCornerSharpnessesAttr([10] * len(indices))


def glow(color):
    glowing.CreateInput('emissiveColor', Sdf.ValueTypeNames.Color3f).Set(color)


def lamp():
    """A mesh that is a light, seen with its glowing material"""
    mesh = UsdGeom.Mesh.Define(stage, '/world/lamp')
    mesh.CreatePointsAttr([(-2, 0, 0), (2, 0, 0), (2, 2, 0), (-2, 2, 0)])
    mesh.CreateFaceVertexCountsAttr([4])
    mesh.CreateFaceVertexIndicesAttr([0, 1, 2, 3])
    mesh.CreateDoubleSidedAttr(True)
    mesh.CreateSubdivisionSchemeAttr('none')
    mesh.AddTranslateOp().Set((0, -0.8, -1))
    # An object's own setting, which its glow must not overwrite: the floor doesn't reflect it.
    UsdGeom.PrimvarsAPI(mesh).CreatePrimvar('moonray:visible_diffuse_reflection', Sdf.ValueTypeNames.Bool).Set(False)
    UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(UsdShade.Material(stage.GetPrimAtPath('/materials/glowing')))
    lamp_light()


def lamp_light():
    prim = stage.GetPrimAtPath('/world/lamp')
    UsdLux.MeshLightAPI.Apply(prim)
    UsdLux.LightAPI(prim).CreateIntensityAttr(3)


def light_filter(name, shader_class, **inputs):
    """A light filter of this class with these settings only: those of its last class go."""
    prim = stage.DefinePrim(f'/lights/{name}', 'PluginLightFilter')
    for a in prim.GetAuthoredAttributes():
        prim.RemoveProperty(a.GetName())
    prim.CreateAttribute('moonray:class', Sdf.ValueTypeNames.Token).Set(shader_class)
    for n, value in inputs.items():
        kind = {bool: Sdf.ValueTypeNames.Bool, float: Sdf.ValueTypeNames.Float}.get(type(value), Sdf.ValueTypeNames.Color3f)
        prim.CreateAttribute(f'moonray:{n}', kind).Set(value)


def filter_red(*names):
    red.CreateFiltersRel().SetTargets([f'/lights/{n}' for n in names])


def combine(*names):
    light_filter('both', 'CombineLightFilter')
    stage.GetPrimAtPath('/lights/both').CreateRelationship('moonray:light_filters').SetTargets(
        [f'/lights/{n}' for n in names])
    filter_red('both')


def smoke():
    """A volume with a shader of Karma, which hdMoonray evaluates for each voxel: its colour is that of a field"""
    global smoke_scale, smoke_at, smoke_glow, smoke_vdb
    path = os.path.join(OUT, 'smoke.vdb').replace('\\', '/')
    geo = hou.node('/obj').createNode('geo')
    merged = geo.createNode('merge')
    # The density is negative in the corners, as noise often makes it: that crashed.
    for i, (name, code) in enumerate({'density': '1 - length(@P)', 'Cd.x': '@P.x < 0 ? 1 : 0.1', 'Cd.y': '0.3',
                                      'Cd.z': '@P.x < 0 ? 0.1 : 1'}.items()):
        box, values = geo.createNode('volume'), geo.createNode('volumewrangle')
        box.setParms({'name': name, 'divsize': 0.1})
        box.parmTuple('size').set((2, 2, 2))
        values.setInput(0, box)
        values.parm('snippet').set(f'@density = {code};')
        values.parm('bindeach').set(1)
        merged.setInput(i, values)
    vdb = geo.createNode('convertvdb')
    vdb.setInput(0, merged)
    vdb.parm('conversion').set('vdb')
    vdb.geometry().saveToFile(path)

    volume = UsdVol.Volume.Define(stage, '/world/smoke')
    smoke_at = volume.AddTranslateOp()
    smoke_at.Set((-0.5, 1.2, 2))
    for name in 'density', 'Cd_x', 'Cd_y', 'Cd_z':
        field = UsdVol.OpenVDBAsset.Define(stage, f'/world/smoke/{name}')
        field.CreateFilePathAttr(path)
        field.CreateFieldNameAttr(name.replace('_', '.'))
        volume.CreateFieldRelationship(name, field.GetPath())

    def node(name, shader_class, **inputs):
        shader = UsdShade.Shader.Define(stage, f'/materials/smoke/{name}')
        shader.CreateIdAttr(shader_class)
        for n, value in inputs.items():
            kind = {str: Sdf.ValueTypeNames.String, float: Sdf.ValueTypeNames.Float}.get(
                type(value), Sdf.ValueTypeNames.Color3f)
            made = shader.CreateInput(n, kind)
            made.ConnectToSource(value) if isinstance(value, UsdShade.Output) else made.Set(value)
        return shader.CreateOutput('out', Sdf.ValueTypeNames.Token)

    material = UsdShade.Material.Define(stage, '/materials/smoke')
    density = node('scale', 'ND_multiply_float', in2=2.0,
                   in1=node('density', 'ND_geompropvalue_float', geomprop='density', default=0.0))
    colour = node('colour', 'ND_multiply_color3FA', in2=density, in1=node('Cd', 'ND_geompropvalue_color3', geomprop='Cd'))
    material.CreateVolumeOutput('kma').ConnectToSource(node('volume', 'kma_volume', scattering=colour, emission=(0, 0, 0)))
    smoke_scale = stage.GetPrimAtPath('/materials/smoke/scale').GetAttribute('inputs:in2')
    smoke_glow = stage.GetPrimAtPath('/materials/smoke/volume').GetAttribute('inputs:emission')
    for name, shader_class in ('smoke_of_moonray', 'BaseVolume'), ('smoke_of_vdb', 'VdbVolume'):
        other = UsdShade.Shader.Define(stage, f'/materials/{name}/shader')
        other.CreateIdAttr(shader_class)
        UsdShade.Material.Define(stage, f'/materials/{name}').CreateVolumeOutput('moonray').ConnectToSource(
            other.CreateOutput('volume', Sdf.ValueTypeNames.Token))
    smoke_vdb = other.GetPrim()
    other = UsdShade.Shader.Get(stage, '/materials/smoke_of_moonray/shader')
    other.CreateInput('diffuse_color', Sdf.ValueTypeNames.Color3f).Set((0.1, 0.9, 0.9))
    smoke_material('/materials/smoke')


def smoke_material(path):
    UsdShade.MaterialBindingAPI.Apply(stage.GetPrimAtPath('/world/smoke')).Bind(UsdShade.Material.Get(stage, path))


def curves(basis, counts, points):
    c = UsdGeom.BasisCurves.Define(stage, '/world/curves')
    c.CreateTypeAttr('cubic')
    c.CreateBasisAttr(basis)
    c.CreateCurveVertexCountsAttr(counts)
    c.CreatePointsAttr(points)
    c.CreateWidthsAttr([0.4])
    c.SetWidthsInterpolation('constant')


cube('/world/floor', (0, -1, 0), (12, 0.2, 8))
left, right = cube('/world/left', (-2, 0, 0)), cube('/world/right', (2, 0, 0))
instancer = UsdGeom.PointInstancer.Define(stage, '/world/instancer')
cube('/world/instancer/cube', (0, 0, 0), (0.4, 0.4, 0.4), (0.2, 0.8, 0.4))
instancer.CreatePrototypesRel().SetTargets(['/world/instancer/cube'])
instancer.CreateProtoIndicesAttr()
instancer.CreatePositionsAttr()
instances(3)
# A cube that is a subdivision surface, with a material
blob = UsdGeom.Mesh.Define(stage, '/world/blob')
blob.CreatePointsAttr([(x, y, z) for z in (-1, 1) for y in (-1, 1) for x in (-1, 1)])
blob.CreateFaceVertexCountsAttr([4] * 6)
blob.CreateFaceVertexIndicesAttr([0, 2, 3, 1, 4, 5, 7, 6, 0, 1, 5, 4, 2, 6, 7, 3, 0, 4, 6, 2, 1, 3, 7, 5])
blob.AddTranslateOp().Set((0, 0.6, 1.5))
material = UsdShade.Material.Define(stage, '/materials/skin')
shader = UsdShade.Shader.Define(stage, '/materials/skin/shader')
surface('UsdPreviewSurface', diffuseColor=(0.8, 0.6, 0.2))
material.CreateSurfaceOutput().ConnectToSource(shader.CreateOutput('surface', Sdf.ValueTypeNames.Token))
material.CreateDisplacementOutput().ConnectToSource(shader.CreateOutput('displacement', Sdf.ValueTypeNames.Token))
UsdShade.MaterialBindingAPI.Apply(blob.GetPrim()).Bind(material)
glowing = UsdShade.Shader.Define(stage, '/materials/glowing/shader')
glowing.CreateIdAttr('UsdPreviewSurface')
glowing.CreateInput('diffuseColor', Sdf.ValueTypeNames.Color3f).Set((0.9, 0.1, 0.1))
UsdShade.Material.Define(stage, '/materials/glowing').CreateSurfaceOutput().ConnectToSource(
    glowing.CreateOutput('surface', Sdf.ValueTypeNames.Token))
glow((0.2, 1, 0.2))
WAVE = [(-3, 2, 1), (-1, 3, 1), (1, 1, 1), (3, 2, 1)]
light('/lights/key', 3)
red = light('/lights/red', -3, (1, 0.1, 0.1))

EDITS = {  # name: (edit, whether the image has to change)
    'link': (lambda: link('/world/left'), True),
    'link other': (lambda: link('/world/right'), True),
    'unlink': (lambda: link(None), True),
    'add light': (lambda: light('/lights/third', 0, (0.1, 0.1, 1)), True),
    'intensity': (lambda: UsdLux.LightAPI(stage.GetPrimAtPath('/lights/key')).GetIntensityAttr().Set(20), True),
    'remove light': (lambda: stage.RemovePrim('/lights/third'), True),
    'more instances': (lambda: instances(5), True),
    'no instances': (lambda: instances(0), True),
    'instances again': (lambda: instances(2), True),
    'move': (lambda: left.GetOrderedXformOps()[0].Set((-2, 1, 1)), True),
    'hide': (lambda: UsdGeom.Imageable(right).MakeInvisible(), True),
    'show': (lambda: UsdGeom.Imageable(right).MakeVisible(), True),
    'color': (lambda: right.GetDisplayColorAttr().Set([(1, 0.5, 0)]), True),
    'material color': (lambda: surface('UsdPreviewSurface', diffuseColor=(0.1, 0.3, 0.9)), True),
    'displacement': (lambda: surface('UsdPreviewSurface', displacement=0.4), True),
    'more displacement': (lambda: surface('UsdPreviewSurface', displacement=0.7), True),
    'no displacement': (lambda: surface('UsdPreviewSurface', displacement=0.0), True),
    'other shader class': (lambda: surface('DwaBaseMaterial', albedo=(0.1, 0.9, 0.1)), True),
    'other shader': (lambda: surface('DwaBaseMaterial', albedo=(0.9, 0.1, 0.9)), True),
    'first shader class': (lambda: surface('UsdPreviewSurface'), True),
    'crease': (lambda: creases([0, 1, 3, 2, 0]), True),
    'no crease': (lambda: creases([]), True),
    'corner': (lambda: corners([5, 7]), True),
    'no corner': (lambda: corners([]), True),
    'unbind': (lambda: UsdShade.MaterialBindingAPI(blob).UnbindAllBindings(), True),
    'bind': (lambda: UsdShade.MaterialBindingAPI(blob).Bind(material), True),
    'delete': (lambda: stage.RemovePrim('/world/blob'), True),
    'material without geometry': (lambda: surface('UsdPreviewSurface', diffuseColor=(1.0, 1.0, 1.0)), False),
    'lamp': (lamp, True),
    'hide lamp': (lambda: UsdGeom.Imageable(stage.GetPrimAtPath('/world/lamp')).MakeInvisible(), True),
    'show lamp': (lambda: UsdGeom.Imageable(stage.GetPrimAtPath('/world/lamp')).MakeVisible(), True),
    'no glow': (lambda: glow((0, 0, 0)), True),
    'glow': (lambda: glow((0.2, 1, 0.2)), True),
    'only a mesh': (lambda: stage.GetPrimAtPath('/world/lamp').RemoveAPI(UsdLux.MeshLightAPI), True),
    'lamp again': (lamp_light, True),
    'remove lamp': (lambda: stage.RemovePrim('/world/lamp'), True),
    'no curves': (lambda: curves('catmullRom', [0], []), False),
    'first curve': (lambda: curves('catmullRom', [4], WAVE), True),
    'no curves again': (lambda: curves('catmullRom', [], []), True),
    'other curve': (lambda: curves('bspline', [4], WAVE), True),
    'remove curves': (lambda: stage.RemovePrim('/world/curves'), True),
    # An rdl2 object can't change class: another one takes its place in the lights and combined filters
    'filter': (lambda: (light_filter('filter', 'IntensityLightFilter', color=(0.1, 1.0, 0.1)), filter_red('filter')), True),
    'other filter class': (lambda: light_filter('filter', 'DecayLightFilter', falloff_far=True, far_start=4.0,
                                                far_end=7.0), True),
    'third filter class': (lambda: light_filter('filter', 'BarnDoorLightFilter', projector_width=0.3), True),
    'first filter class': (lambda: light_filter('filter', 'IntensityLightFilter', intensity=0.3), True),
    'no such filter class': (lambda: light_filter('filter', 'NoSuchLightFilter'), True),
    'filter class again': (lambda: light_filter('filter', 'IntensityLightFilter', intensity=2.0), True),
    'combined filter': (lambda: (light_filter('part', 'IntensityLightFilter', intensity=0.5),
                                 combine('filter', 'part')), True),
    'other class in a combined filter': (lambda: light_filter('filter', 'DecayLightFilter', falloff_far=True,
                                                              far_start=4.0, far_end=7.0), True),
    'combined filter without parts': (lambda: light_filter('both', 'IntensityLightFilter', intensity=3.0), True),
    'combined filter again': (lambda: combine('part'), True),
    'two lobes': (lambda: red.CreateSpecularAttr(4.0), True),
    'other class with two lobes': (lambda: light_filter('both', 'IntensityLightFilter', intensity=0.2), True),
    'no filter': (lambda: filter_red(), True),
    'smoke': (smoke, True),
    'thicker smoke': (lambda: smoke_scale.Set(4), True),
    'move smoke': (lambda: smoke_at.Set((0.5, 1.5, 2)), True),  # a map in its shader has to follow
    'glowing smoke': (lambda: smoke_glow.Set((0, 1.5, 0)), True),
    'other field': (lambda: stage.GetPrimAtPath('/world/smoke/Cd_x').GetAttribute('fieldName').Set('Cd.z'), True),
    'smoke of MoonRay': (lambda: smoke_material('/materials/smoke_of_moonray'), True),
    # The default glow of VdbVolume doesn't count without an emission field, but that is a rule for this class only
    'smoke of VdbVolume': (lambda: smoke_material('/materials/smoke_of_vdb'), True),
    'BaseVolume in place': (lambda: (smoke_vdb.GetAttribute('info:id').Set('BaseVolume'), smoke_vdb.CreateAttribute(
        'inputs:emission_color', Sdf.ValueTypeNames.Color3f).Set((1, 0, 0))), True),
    'VdbVolume in place': (lambda: smoke_vdb.GetAttribute('info:id').Set('VdbVolume'), True),
    'VdbVolume with a glow': (lambda: smoke_vdb.CreateAttribute('inputs:incandescence_gain_mult',
                                                                Sdf.ValueTypeNames.Color3f).Set((0, 2, 0)), True),
    'VdbVolume without it': (lambda: smoke_vdb.RemoveProperty('inputs:incandescence_gain_mult'), True),
    'smoke of Karma': (lambda: smoke_material('/materials/smoke'), True),
    'smoke without material': (lambda: UsdShade.MaterialBindingAPI(stage.GetPrimAtPath('/world/smoke')).UnbindAllBindings(),
                               True),
    'smoke of Karma again': (lambda: smoke_material('/materials/smoke'), True),
    'hide smoke': (lambda: UsdGeom.Imageable(stage.GetPrimAtPath('/world/smoke')).MakeInvisible(), True),
    'show smoke': (lambda: UsdGeom.Imageable(stage.GetPrimAtPath('/world/smoke')).MakeVisible(), True),
    'remove smoke': (lambda: stage.RemovePrim('/world/smoke'), True),
    'shutter': (lambda: (camera.CreateShutterOpenAttr(0), camera.CreateShutterCloseAttr(1)), False),
    'camera': (lambda: camera.GetOrderedXformOps()[0].Set((2, 2, 8)), True),
    'no lights': (lambda: [stage.RemovePrim(p) for p in ('/lights/key', '/lights/red')], True),
    'light again': (lambda: light('/lights/new', 1), True),
}


def recorder():
    r = UsdAppUtils.FrameRecorder(RENDERER, False)
    r.SetRendererPlugin(RENDERER)
    r.SetImageWidth(96)
    r.SetCameraLightEnabled(False)
    r.SetComplexity(1.2)  # subdivision surfaces
    return r


def image(r, name):
    path = os.path.join(OUT, name.replace(' ', '_') + '.png')
    r.Record(stage, camera, Usd.TimeCode(1), path)  # raises if anything in Hydra reported an error
    return np.asarray(Image.open(path).convert('RGB')).astype(float) / 255


failed = 0
engine = recorder()
last = image(engine, 'start')
for name, (edit, changes) in EDITS.items():
    edit()
    edited, fresh = image(engine, name), image(recorder(), name + ' new')
    stale, step = np.abs(edited - fresh).mean(), np.abs(fresh - last).mean()
    ok = stale < 0.0005 and (step > 0.0005 or not changes)
    failed += not ok
    print(f"{'ok  ' if ok else 'FAIL'} {name}: {stale:.4f} from a new engine's image, {step:.4f} from the last one",
          flush=True)
    last = fresh

# Settings and AOVs, whose images Python can't read: they only have to end. Another AOV reloads the geometry, which used
# to crash or hang with instances.
parameters = UsdImagingGL.Engine.Parameters()
parameters.gpuEnabled = False
engine = UsdImagingGL.Engine(parameters)
engine.SetRendererPlugin(RENDERER)
engine.SetCameraPath('/camera')
render = UsdImagingGL.RenderParams()
render.frame = Usd.TimeCode(1)


def size(w, h):
    engine.SetRenderBufferSize(Gf.Vec2i(w, h))
    engine.SetRenderViewport((0, 0, w, h))


size(96, 64)
steps = [(engine.SetRendererAov, (aov,)) for aov in ('color', 'depth', 'primId', 'color', 'normal', 'primId', 'color')]
steps += [(engine.SetRendererSetting, setting) for setting in (
    ('disableLighting', True), ('disableLighting', False), ('doubleSided', False), ('forcePolygon', True),
    ('enableMotionBlur', False), ('executionMode', 'scalar'), ('executionMode', 'vectorized'),
    ('executionMode', 'scalar'), ('executionMode', 'vectorized'))]
steps += [(size, s) for s in ((33, 17), (200, 120), (1, 1), (96, 64))]


def during(*calls):
    size(640, 480)  # enough to be still rendering at the calls
    engine.Render(stage.GetPseudoRoot(), render)
    for call in calls:
        getattr(engine, call)()


steps += [(during, calls) for calls in (('ResumeRenderer',), ('PauseRenderer', 'ResumeRenderer'))]
for function, args in steps:
    function(*args)
    end = time.time() + 30
    engine.Render(stage.GetPseudoRoot(), render)
    while not engine.IsConverged() and time.time() < end:
        time.sleep(0.01)
        engine.Render(stage.GetPseudoRoot(), render)
    ok = engine.IsConverged()
    failed += not ok
    print(f"{'ok  ' if ok else 'FAIL'} {function.__name__}{args}", flush=True)

# husk changes a setting before it reads a partial image: that must not start the frame again.
size(1600, 1200)
clock = []
for value in (1, 2):
    engine.Render(stage.GetPseudoRoot(), render)
    time.sleep(1)
    engine.Render(stage.GetPseudoRoot(), render)
    clock.append(engine.GetRenderStats().get('totalClockTime', 0))  # only while it renders
    engine.SetRendererSetting('husk:snapshot', value)
ok = 0 < clock[0] < clock[1] - 0.9
failed += not ok
print(f"{'ok  ' if ok else 'FAIL'} a setting that isn't MoonRay's: {clock} s after the frame's start")

# A frame that can't start (MoonRay takes 6 of these names) tells a host why, until the next one starts.
plugin = ctypes.CDLL(Plug.Registry().GetPluginWithName('hd_moonray_debug').path)


def error():
    text = ctypes.create_string_buffer(200)
    return plugin.hdMoonray_lastRenderError(0, text, len(text)), text.value.decode()


size(96, 64)
errors = []
for names in ('abcdefg', 'a'):
    engine.SetRendererSetting('moonray:sceneVariable:deep_id_attribute_names', Vt.StringArray(list(names)))
    end = time.time() + 30
    engine.Render(stage.GetPseudoRoot(), render)
    while not engine.IsConverged() and time.time() < end:
        engine.Render(stage.GetPseudoRoot(), render)
    errors.append(error())
ok = 'deep ID' in errors[0][1] and errors[0][0] == len(errors[0][1]) and errors[1] == (0, '')
failed += not ok
print(f"{'ok  ' if ok else 'FAIL'} the error of a frame that can't start: {errors}")

# Two viewers drawing in turns, which share MoonRay's render driver: they restarted each other for ever.
other = UsdImagingGL.Engine(parameters)
other.SetRendererPlugin(RENDERER)
other.SetCameraPath('/camera')
other.SetRenderBufferSize(Gf.Vec2i(96, 64))
other.SetRenderViewport((0, 0, 96, 64))
left.GetOrderedXformOps()[0].Set((-2, 0, 1))
waiting, end = [engine, other], time.time() + 30
while waiting and time.time() < end:
    for e in list(waiting):
        e.Render(stage.GetPseudoRoot(), render)
        if e.IsConverged():
            waiting.remove(e)
    time.sleep(0.01)
failed += bool(waiting)
print(f"{'FAIL' if waiting else 'ok  '} two engines at once")
print('MOONRAY_TEST_OK' if not failed else f'{failed} failures')
sys.exit(bool(failed))
