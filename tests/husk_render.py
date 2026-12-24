"""Renders tests/scene_render.usda in husk, and in Hydra engines in hython, and checks pixels, names and files:

  python tests/husk_render.py CORE HOUDINI OUT_DIR [PART ...]

The arguments are husk_checks.py's; PART: only these of the functions named check_*."""
import json
import os
import re
import struct
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCENE = HERE / 'scene_render.usda'


# --- in hython: hython husk_render.py --engine NAME OUT_DIR ------------------------------------------------------
class Engine:
    """A Hydra engine of the scene, without a window."""

    def __init__(self, stage, w=96, h=64):
        from pxr import Gf, Usd, UsdImagingGL
        parameters = UsdImagingGL.Engine.Parameters()
        parameters.gpuEnabled = False
        self.stage, self.params = stage, UsdImagingGL.RenderParams()
        self.params.frame = Usd.TimeCode(1)
        self.engine = UsdImagingGL.Engine(parameters)
        self.engine.SetRendererPlugin('HdMoonrayRendererPlugin')
        self.engine.SetCameraPath('/camera')
        self.engine.SetRenderBufferSize(Gf.Vec2i(w, h))
        self.engine.SetRenderViewport((0, 0, w, h))

    def set(self, **settings):
        for name, value in settings.items():
            self.engine.SetRendererSetting(name.replace('__', ':'), value)

    def draw(self):
        self.engine.Render(self.stage.GetPseudoRoot(), self.params)
        return self.engine.IsConverged()

    def finish(self, seconds=60):
        end = time.time() + seconds
        while not self.draw():
            if time.time() > end:
                return False
            time.sleep(0.01)
        return True


def report(what, ok, found=''):
    print(f"RESULT {'ok  ' if ok else 'FAIL'} {what}{'' if ok else f': found {found}'}", flush=True)


def engine_checkpoints(stage, out):
    """Interrupted by another renderer, a frame goes on from its checkpoint; a finished frame writes a file again that
    its host took away."""
    import OpenImageIO as oiio

    def samples():
        for _ in range(100):  # MoonRay may be replacing it
            image = oiio.ImageInput.open(str(file))
            if image:
                n = image.spec().getattribute('progressCheckpointTileSamples')
                image.close()
                return n
            time.sleep(0.02)
        return 0

    file = out / 'checkpoint.exr'
    file.unlink(missing_ok=True)
    steps = {'moonray__sceneVariable__checkpoint_mode': 1, 'moonray__sceneVariable__checkpoint_quality_steps': 1}
    first = Engine(stage, 800, 600)
    first.set(moonray__checkpointFile=file.as_posix(), moonray__sceneVariable__pixel_samples=40, **steps)
    end = time.time() + 60
    while time.time() < end and not (file.is_file() and samples() >= 64 * 16):
        first.draw()
        time.sleep(0.05)
    before = samples()
    time.sleep(2.5)  # its host doesn't ask any more: another renderer may take the driver
    before = max(before, samples())
    second = Engine(stage)
    report('another renderer takes over', second.finish())
    stamp, after = file.stat().st_mtime_ns, 0
    while time.time() < end + 60 and not after:
        first.draw()
        if file.is_file() and file.stat().st_mtime_ns != stamp:
            after = samples()
        time.sleep(0.01)
    report('an interrupted frame goes on from its checkpoint', after > before > 0, (before, after))

    small = Engine(stage)
    small.set(moonray__checkpointFile=(out / 'small.exr').as_posix(), **steps)
    (out / 'small.exr').unlink(missing_ok=True)
    small.finish()
    wrote = (out / 'small.exr').is_file()
    (out / 'small.exr').replace(out / 'small.bak')
    small.finish()
    report('a checkpoint that was moved away is written again', wrote and (out / 'small.exr').is_file(), wrote)

    # Houdini's viewport gets the render settings of the final render, and would replace its file.
    kept = out / 'kept.exr'
    kept.write_bytes(b'of a final render')
    viewport = Engine(stage)
    viewport.set(houdini__interactive='normal', moonray__checkpointFile=kept.as_posix(), moonray__resumeRender=True, **steps)
    finished = viewport.finish()
    report("a viewport leaves the final render's checkpoint alone",
           finished and kept.read_bytes() == b'of a final render', (finished, kept.stat().st_size))


def engine_settings(stage, out):
    """Settings that MoonRay can't use change nothing."""
    engine, clock = Engine(stage, 1600, 1200), []
    engine.set(executionMode='nonsense', moonray__sceneVariable__pixel_samples=30)
    for value in (1, 2):
        engine.draw()
        time.sleep(1)
        engine.draw()
        clock.append(engine.engine.GetRenderStats().get('totalClockTime', 0))
        engine.set(another=value)
    report('an unknown execution mode starts no frame again', 0 < clock[0] < clock[1] - 0.9, clock)
    engine = Engine(stage)
    engine.set(rdlOutput=(out / 'no folder/scene.rdla').as_posix())
    report('a scene file that can\'t be written stops nothing', engine.finish())


def engine_volumes(stage, out):
    """Makes the files of check_volumes(), then renders volumes straight from SOPs, as Solaris shows them."""
    import hou
    from pxr import Gf, Sdf, Usd, UsdAppUtils, UsdGeom, UsdLux, UsdShade, UsdVol
    from PIL import Image
    import numpy as np

    geo = hou.node('/obj').createNode('geo', 'volumes')

    def volume(name, code, vdb=False):
        """A box of 10 voxels a side from -1 to 1. code: VEX that sets its value from @P"""
        box = geo.createNode('volume')
        box.setParms({'name1': name, 'initialval1': 1, 'divsize': 2 / 24} if box.parm('name1') else
                     {'name': name, 'initialval1': 1, 'divsize': 2 / 24})
        box.parmTuple('size').set((2, 2, 2))
        wrangle = geo.createNode('volumewrangle')
        wrangle.setInput(0, box)
        wrangle.parm('snippet').set(f'@{name} = {code};')
        node = wrangle
        if vdb:
            node = geo.createNode('convertvdb')
            node.setInput(0, wrangle)
            node.parm('conversion').set('vdb')
        assert node.geometry().prims() and not node.errors(), node.errors()
        return node

    def define(stage, path, x, **fields):
        """Field: (file, SOP volume rather than VDB)"""
        prim = UsdVol.Volume.Define(stage, path)
        prim.AddTranslateOp().Set((x, 0, 0))
        for name, (file, native) in fields.items():
            at = prim.GetPath().AppendChild(name)
            field = stage.DefinePrim(at, 'HoudiniFieldAsset' if native else 'OpenVDBAsset')
            field.CreateAttribute('fieldName', Sdf.ValueTypeNames.Token).Set('density' if name == 'density' else 'heat')
            attribute = field.CreateAttribute('filePath', Sdf.ValueTypeNames.Asset)
            for time, value in file.items() if isinstance(file, dict) else [(Usd.TimeCode.Default(), file)]:
                attribute.Set(Sdf.AssetPath(value), time)
            prim.CreateFieldRelationship(name, at)
        UsdShade.MaterialBindingAPI.Apply(prim.GetPrim()).Bind(UsdShade.Material(stage.GetPrimAtPath('/glow')))

    def scene(stage):
        camera = UsdGeom.Camera.Define(stage, '/camera')
        camera.CreateFocalLengthAttr(25)
        camera.CreateClippingRangeAttr((0.1, 1000))
        camera.AddTranslateOp().Set((0, 0, 9))
        UsdLux.DistantLight.Define(stage, '/sun').CreateIntensityAttr(0.01)
        material = UsdShade.Material.Define(stage, '/glow')
        shader = UsdShade.Shader.Define(stage, '/glow/shader')
        shader.CreateIdAttr('BaseVolume')
        shader.CreateInput('emission_color', Sdf.ValueTypeNames.Color3f).Set((1, 1, 1))
        shader.CreateInput('emission_intensity', Sdf.ValueTypeNames.Float).Set(1)
        output = shader.CreateOutput('volume', Sdf.ValueTypeNames.Token)
        material.CreateVolumeOutput('moonray').ConnectToSource(output)

    dense, heat = volume('density', '3'), volume('heat', '@P.x < 0 ? 1 : 0')
    vdb, hot = volume('density', '3', True), volume('heat', '@P.x < 0 ? 1 : 0', True)
    half = volume('density', '@P.x < 0 ? 3 : 0', True)
    for node, name in ((dense, 'dense.bgeo.sc'), (heat, 'heat.bgeo.sc'), (vdb, 'dense.vdb'), (hot, 'heat.vdb'),
                       (half, 'half.vdb')):
        node.geometry().saveToFile((out / name).as_posix())

    warm, red = volume('temperature', '@P.x < 0 ? 1 : 0', True), volume('red', '@P.x < 0 ? 1 : 0.1', True)
    blue, smoke = volume('blue', '@P.x < 0 ? 0.1 : 1', True), volume('smoke', '3', True)
    for node, name in (warm, 'temperature'), (red, 'Cd_x'), (blue, 'Cd_z'), (smoke, 'smoke'), (hot, 'flame'):
        node.geometry().saveToFile((out / f'{name}.vdb').as_posix())

    # Shaders of Karma, as its nodes write them, and volumes without one of MoonRay
    library = hou.node('/stage').createNode('materiallibrary')
    for name, parms in {'orange': {'densityscale': 1, 'smokecolor': (0.9, 0.3, 0.1)},
                        'fire': {'enablesmoke': 0, 'enablefire': 1, 'fireintscale': 2},
                        'tint': {'densityscale': 1, 'tintwithcd': 1}}.items():
        node = library.createNode('kma_pyroshader', name)
        for parm, value in parms.items():
            node.parmTuple(parm).set(value if isinstance(value, tuple) else (value,))
        node.setMaterialFlag(True)
    node = library.createNode('kma_volume', 'fog')
    node.parmTuple('scattering').set((1, 1, 1))
    library.parm('fillmaterials').pressButton()
    stage = Usd.Stage.Open(library.stage().Flatten())
    scene(stage)
    UsdShade.Material.Define(stage, '/surface').CreateSurfaceOutput().ConnectToSource(
        UsdShade.Shader.Define(stage, '/surface/shader').CreateOutput('surface', Sdf.ValueTypeNames.Token))
    UsdShade.Shader.Get(stage, '/surface/shader').CreateIdAttr('UsdPreviewSurface')
    shader = UsdShade.Shader.Define(stage, '/vdb/shader')
    shader.CreateIdAttr('VdbVolume')
    UsdShade.Material.Define(stage, '/vdb').CreateVolumeOutput('moonray').ConnectToSource(
        shader.CreateOutput('volume', Sdf.ValueTypeNames.Token))
    for i, (name, material, fields) in enumerate((
            ('tint', '/materials/tint', ('density', 'Cd_x', 'Cd_z')), ('orange', '/materials/orange', ('density',)),
            ('fog', '/materials/fog', None), ('fire', '/materials/fire', ('density', 'temperature')),
            ('flame', '/glow', ('density', 'flame')), ('named', '/surface', ('smoke',)), ('dark', '/vdb', ('density',)),
            ('asked', '/glow', ('density', 'smoke', 'temperature')))):
        prim = UsdVol.Volume.Define(stage, f'/{name}') if fields else UsdGeom.Cube.Define(stage, f'/{name}')
        prim.AddTranslateOp().Set((i % 4 * 2 - 3, 1.2 if i < 4 else -1.2, 0))
        prim.AddScaleOp().Set((0.5, 0.5, 0.5))
        for field in fields or ():
            asset = UsdVol.OpenVDBAsset.Define(stage, prim.GetPath().AppendChild(field))
            asset.CreateFilePathAttr({'density': './dense.vdb'}.get(field, f'./{field}.vdb'))
            asset.CreateFieldNameAttr({'Cd_x': 'red', 'Cd_z': 'blue', 'flame': 'heat'}.get(field, field))
            prim.CreateFieldRelationship(field, asset.GetPath())
        UsdShade.MaterialBindingAPI.Apply(prim.GetPrim()).Bind(UsdShade.Material(stage.GetPrimAtPath(material)))
    primvars = UsdGeom.PrimvarsAPI(stage.GetPrimAtPath('/asked'))
    primvars.CreatePrimvar('moonray:density_grid', Sdf.ValueTypeNames.String).Set('smoke')
    primvars.CreatePrimvar('moonray:emission_grid', Sdf.ValueTypeNames.String).Set('temperature')
    stage.Export((out / 'karma.usda').as_posix())

    # Fields that don't fit together, and colours that somebody chose
    empty = geo.createNode('vdb')
    empty.setParms({'name1': 'empty'})
    empty.geometry().saveToFile((out / 'empty.vdb').as_posix())
    assert empty.geometry().prims()[0].activeVoxelCount() == 0
    coarse = volume('Cd', '1', True)
    coarse.input(0).input(0).setParms({'sizex': 1, 'tx': -0.5, 'samplediv': 4})  # only the left half has any
    infinite = volume('density', '@P.x < -0.4 && @P.x > -0.6 ? 1e38 * 1e38 : 3', True)
    for node, name in (coarse, 'coarse'), (infinite, 'infinite'), (volume('density', '@P.x < 0 ? 0 : 3', True), 'right'):
        node.geometry().saveToFile((out / f'{name}.vdb').as_posix())
    stage = Usd.Stage.CreateInMemory()
    scene(stage)

    def shader(path, shader_class, **inputs):
        """The output of a shader. Inputs: outputs, field names, or a colour"""
        made = UsdShade.Shader.Define(stage, path)
        made.CreateIdAttr(shader_class)
        for name, value in inputs.items():
            kind = {str: Sdf.ValueTypeNames.String, UsdShade.Output: Sdf.ValueTypeNames.Float}.get(
                type(value), Sdf.ValueTypeNames.Color3f)
            attribute = made.CreateInput(name, kind)
            attribute.ConnectToSource(value) if isinstance(value, UsdShade.Output) else attribute.Set(value)
        return made.CreateOutput('out', Sdf.ValueTypeNames.Token)

    def field(name, kind='float'):
        return shader(f'/karma/{name}', f'ND_geompropvalue_{kind}', geomprop=name)
    tinted = shader('/karma/tinted', 'ND_multiply_color3FA', in1=field('Cd', 'color3'), in2=field('density'))
    for name, context, output in (
            ('smoke', 'kma', shader('/karma/smoke', 'kma_volume', scattering=field('density'))),
            ('fire', 'kma', shader('/karma/fire', 'kma_volume', scattering=field('density'), emission=field('temperature'))),
            ('tinted', 'kma', shader('/karma/colour', 'kma_volume', absorption=field('density'), emission=tinted)),
            ('green', 'moonray', shader('/karma/green', 'VdbVolume', incandescence_gain_mult=(0, 3, 0)))):
        UsdShade.Material.Define(stage, f'/odd/{name}').CreateVolumeOutput(context).ConnectToSource(output)
    for i, (name, material, files) in enumerate((
            ('coarse', '/odd/tinted', {'density': 'dense', 'Cd': 'coarse'}),
            ('noCd', '/odd/tinted', {'density': 'dense', 'Cd': 'empty'}),
            ('infinite', '/odd/smoke', {'density': 'infinite'}),
            ('fire', '/odd/fire', {'density': 'right', 'temperature': 'temperature'}),
            ('noFlame', '/glow', {'density': 'dense', 'flame': 'empty'}), ('gain', '/odd/green', {'density': 'dense'}))):
        prim = UsdVol.Volume.Define(stage, f'/{name}')
        prim.AddTranslateOp().Set((i % 4 * 2 - 3, 1.2 if i < 4 else -1.2, 0))
        prim.AddScaleOp().Set((0.5, 0.5, 0.5))
        for relation, file in files.items():
            asset = UsdVol.OpenVDBAsset.Define(stage, prim.GetPath().AppendChild(relation))
            asset.CreateFilePathAttr(f'./{file}.vdb')
            asset.CreateFieldNameAttr({'coarse': 'Cd', 'empty': 'empty'}.get(file, relation))
            prim.CreateFieldRelationship(relation, asset.GetPath())
        UsdShade.MaterialBindingAPI.Apply(prim.GetPrim()).Bind(UsdShade.Material(stage.GetPrimAtPath(material)))
    stage.Export((out / 'odd.usda').as_posix())

    for old in 'volumes.usda', 'sequence.usda', 'partial.usda':
        (out / old).unlink(missing_ok=True)
    stage = Usd.Stage.CreateNew((out / 'volumes.usda').as_posix())
    scene(stage)
    define(stage, '/native', -2.2, density=('./dense.bgeo.sc', True), emission=('./heat.bgeo.sc', True))
    define(stage, '/split', 0.1, density=('./dense.vdb', False), emission=('./heat.vdb', False))
    define(stage, '/mixed', 2.4, density=('./dense.vdb', False), emission=('./heat.bgeo.sc', True))
    stage.Save()
    stage = Usd.Stage.CreateNew((out / 'sequence.usda').as_posix())
    scene(stage)
    define(stage, '/sequence', 0, density=({1: './dense.vdb', 2: './half.vdb'}, False))
    stage.Save()
    stage = Usd.Stage.CreateNew((out / 'partial.usda').as_posix())
    scene(stage)
    for name, x, fields in (('noGrid', -2.2, {'emission': './dense.vdb'}), ('noFile', 0.1, {'velocity': './none.vdb'}),
                            ('noDensity', 2.4, {'density': './none.vdb', 'emission': './heat.vdb'})):
        define(stage, f'/{name}', x, **{n: (f, False) for n, f in {'density': './dense.vdb', **fields}.items()})
    stage.Save()

    stage = Usd.Stage.CreateInMemory()
    scene(stage)
    imported = []  # Houdini lets go of the volumes of a stage that nobody uses
    for at, x, sops in (('/native', -1.5, (dense, heat)), ('/vdb', 1.5, (vdb, hot))):
        fields = {}
        for sop in sops:
            lop = hou.node('/stage').createNode('sopimport')
            lop.parm('soppath').set(sop.path())
            imported.append(lop.stage())
            for prim in imported[-1].Traverse():
                if prim.GetTypeName() in ('HoudiniFieldAsset', 'OpenVDBAsset'):
                    path = prim.GetAttribute('filePath').Get().path
                    fields['emission' if fields else 'density'] = path, prim.GetTypeName() == 'HoudiniFieldAsset'
        assert len(fields) == 2 and all(p.startswith('op:') for p, _ in fields.values()), fields
        define(stage, at, x, **fields)
    recorder = UsdAppUtils.FrameRecorder('HdMoonrayRendererPlugin', False)
    recorder.SetRendererPlugin('HdMoonrayRendererPlugin')
    recorder.SetImageWidth(320)
    recorder.SetCameraLightEnabled(False)
    recorder.Record(stage, UsdGeom.Camera.Get(stage, '/camera'), Usd.TimeCode(1), (out / 'live.png').as_posix())
    pixels = np.asarray(Image.open(out / 'live.png').convert('RGB')).astype(float)[..., 1]
    middle, unit = pixels.shape[0] // 2, 42.4
    for name, x in ('native', -1.5), ('vdb', 1.5):
        hot, cold = (pixels[middle, int(160 + unit * (x + dx))] for dx in (-0.5, 0.5))
        report(f'a {name} volume in memory, with emission', hot > 100 and hot > 3 * cold, (hot, cold))

    # Another class in the same prim, from the first frame on: what is only for VdbVolume must not stay, nor be missing.
    stage = Usd.Stage.CreateInMemory()
    scene(stage)
    define(stage, '/one', 0, density=((out / 'dense.vdb').as_posix(), False))
    glow = stage.GetPrimAtPath('/glow/shader')
    glow.GetAttribute('info:id').Set('VdbVolume')

    def shot(renderer):
        renderer.Record(stage, UsdGeom.Camera.Get(stage, '/camera'), Usd.TimeCode(1), (out / 'class.png').as_posix())
        return np.asarray(Image.open(out / 'class.png').convert('RGB')).astype(float)[..., 1].mean()

    def recorder_of_its_own():
        renderer = UsdAppUtils.FrameRecorder('HdMoonrayRendererPlugin', False)
        renderer.SetRendererPlugin('HdMoonrayRendererPlugin')
        renderer.SetImageWidth(64)
        renderer.SetCameraLightEnabled(False)
        return renderer
    running, found = recorder_of_its_own(), []
    for shader_class in 'VdbVolume', 'BaseVolume', 'VdbVolume':
        glow.GetAttribute('info:id').Set(shader_class)
        found.append((shot(running), shot(recorder_of_its_own())))
    report('a volume shader of another class in the same prim', all(abs(a - b) < 1 for a, b in found) and
           found[1][0] > found[0][0] + 5, found)

    # Of two files, so of a temporary one: MoonRay must not look for it when it is gone (see check_volumes()).
    stage = Usd.Stage.CreateInMemory()
    scene(stage)
    define(stage, '/split', 0, density=((out / 'dense.vdb').as_posix(), False),
           emission=((out / 'heat.vdb').as_posix(), False))
    deleting = Engine(stage)
    before = deleting.finish()
    stage.RemovePrim('/split')
    report('a volume of two files is deleted', before and deleting.finish())


def engine_grids(stage, out):
    """Scalar emission becomes a colour with the same voxels, in every volume. Threads that shared an OpenVDB accessor
    mixed them up, and crashed now and then."""
    import tempfile
    import hou
    import numpy as np
    from pxr import Sdf, Usd, UsdGeom, UsdLux, UsdVol
    size = 64
    box = hou.node('/obj').createNode('geo', 'grids').createNode('volume')
    box.setParms({'name': 'heat', 'initialval1': 1, 'divsize': 2 / size})
    box.parmTuple('size').set((2, 2, 2))
    values = box.parent().createNode('volumewrangle')
    values.setInput(0, box)
    values.parm('snippet').set('@heat = 1 + @ix + 1000 * @iy + 0.001 * @iz;')
    vdb = box.parent().createNode('convertvdb')
    vdb.setInput(0, values)
    vdb.parm('conversion').set('vdb')
    source = (out / 'grid.vdb').as_posix()
    vdb.geometry().saveToFile(source)
    voxels = hou.BoundingBox(0, 0, 0, size - 1, size - 1, size - 1)
    expected = np.array(vdb.geometry().prims()[0].voxelRange(voxels))
    temporary = Path(tempfile.gettempdir(), 'moonray_volumes', str(os.getpid()))
    wrong = []
    for _ in range(5):
        stage = Usd.Stage.CreateInMemory()
        UsdGeom.Camera.Define(stage, '/camera').AddTranslateOp().Set((0, 0, 9))
        UsdLux.DistantLight.Define(stage, '/sun')
        for i in range(2):
            volume = UsdVol.Volume.Define(stage, f'/volume{i}')
            for name in 'density', 'emission':
                field = UsdVol.OpenVDBAsset.Define(stage, f'/volume{i}/{name}')
                field.CreateFilePathAttr(Sdf.AssetPath(source))
                field.CreateFieldNameAttr('heat')
                volume.CreateFieldRelationship(name, field.GetPath())
        engine = Engine(stage, 16, 16)
        engine.finish()
        for file in temporary.glob('*.vdb'):
            geometry = hou.Geometry()
            geometry.loadFromFile(str(file))
            grid = next(p for p in geometry.prims() if p.attribValue('name') == 'emission_grid')
            wrong.append(int((np.array(grid.voxelRange(voxels))[:, 0] != expected).sum()))
        del engine
    report('scalar emission keeps its voxels', len(wrong) == 10 and not any(wrong), wrong)


def in_hython(name, out):
    from pxr import Usd
    stage = Usd.Stage.Open(SCENE.as_posix())
    globals()[f'engine_{name}'](stage, Path(out))
    print('ENGINE_DONE', flush=True)


# --- the checks -------------------------------------------------------------------------------------------------
def engine(name, seconds=300):
    """Runs an engine_* function in hython, and reports its results."""
    log = OUT / f'engine_{name}.log'
    with open(log, 'wb') as f:
        code = subprocess.run([Path(HUSK).with_name('hython.exe'), __file__, '--engine', name, OUT],
                              env={**environment(HOUDINI, CORE), 'HOUDINI_MAXTHREADS': '8'}, stdin=subprocess.DEVNULL,
                              stdout=f, stderr=subprocess.STDOUT, timeout=seconds).returncode
    text = log.read_text('utf-8', 'replace')
    for ok, what, found in re.findall(r'^RESULT (ok  |FAIL) (.*?)(?:: found (.*))?$', text, re.M):
        check(what, ok == 'ok  ', f'{found} ({log})')
    check(f'engine {name} ends', code == 0 and 'ENGINE_DONE' in text, f'exit code {code}, {log}')


def husk(name, settings, *args, scene=SCENE, seconds=200):
    """(exit code, {channel: pixels}, log) of a render with /Render/<settings>"""
    image = OUT / f'{name}.exr'
    for old in image, image.with_suffix('.rdla'):
        old.unlink(missing_ok=True)
    env = {**environment(HOUDINI, CORE), 'HDMOONRAY_RDLA_OUTPUT': image.with_suffix('.rdla').as_posix()}
    settings = ['-s', f'/Render/{settings}'] if settings else []
    if '-o' not in args:
        args = *args, '-o', str(image)
    if '-n' not in args:
        args = *args, '-n', '1'
    with open(image.with_suffix('.log'), 'wb') as log:
        try:
            code = subprocess.run([HUSK, '-R', 'HdMoonrayRendererPlugin', *settings, '-f', '1', '--threads',
                                   '8', *args, str(scene)], env=env, stdin=subprocess.DEVNULL,
                                  stdout=log, stderr=subprocess.STDOUT, timeout=seconds).returncode
        except subprocess.TimeoutExpired:
            code = 'timeout'
    pixels = read(image) if image.is_file() else {}
    # husk leaves the name of the first render var out, and OpenImageIO divides integers by their maximum.
    pixels = {**{f'beauty.{c}': pixels[c] for c in 'RGBA' if c in pixels}, **pixels}
    return code, pixels, image.with_suffix('.log').read_text('utf-8', 'replace').replace('\0', '')


def check_checkpoints():
    engine('checkpoints')
    import OpenImageIO as oiio

    def samples():
        image = oiio.ImageInput.open(str(file)) if file.is_file() else None
        return image.spec().getattribute('progressCheckpointTileSamples') if image else None

    file, scene, found = OUT / 'husk_checkpoint.exr', OUT / 'husk_checkpoint.usda', []
    file.unlink(missing_ok=True)
    for resume, n in ((False, 4), (True, 8)):
        scene.write_text(f'''#usda 1.0
(
    subLayers = [@{SCENE.as_posix()}@]
)
over "Render"
{{
    over "plain"
    {{
        string moonray:checkpointFile = "{file.as_posix()}"
        bool moonray:resumeRender = {int(resume)}
        int moonray:sceneVariable:pixel_samples = {n}
    }}
}}
''')
        code, pixels, log = husk(f'husk_checkpoint_{n}', 'plain', scene=scene)
        found.append((code, samples(), float(pixels['beauty.G'].mean()) if pixels else None))
        if not resume and file.is_file():  # its samples made black: a quarter of those of the resumed render
            source = oiio.ImageBuf(str(file))
            black = oiio.ImageBufAlgo.mul(source, [0.0 if c.startswith('checkpoint_beauty') else 1.0
                                                   for c in source.spec().channelnames])
            black.copy_metadata(source)
            black.write(str(file), oiio.FLOAT)
    (first, written, light), (second, more, part) = found
    check('husk writes a checkpoint, and goes on from it', (first, written, second, more) == (0, 64 * 16, 0, 64 * 64)
          and abs(part / light - 0.75) < 0.05, found)


def check_settings():
    engine('settings')


def check_layers():
    """The delegate stops a frame when interactive Houdini reads a buffer twice without asking whether it is finished.
    Two buffers of one output, which husk reads for a snapshot, are no such sign."""
    code, pixels, _ = husk('layers', 'layers', '--snapshot', '1', seconds=100)
    check('a frame with two layers of a Cryptomatte ends', code == 0 and pixels and pixels['beauty.A'][A] == 1, code)


def metadata(name):
    import OpenImageIO as oiio
    return {a.name: a.value for a in oiio.ImageBuf(str(OUT / f'{name}.exr')).spec().extra_attribs}


def mattes(name, layer):
    """{name in the manifest: float id} of a render's Cryptomatte"""
    found = {k.rsplit('/', 1)[-1]: v for k, v in metadata(name).items() if k.startswith('cryptomatte/')}
    check(f"{name}: a Cryptomatte's metadata", found.get('name') == layer and found.get('hash') == 'MurmurHash3_32' and
          found.get('conversion') == 'uint32_to_float32', found)
    return {n: struct.unpack('>f', bytes.fromhex(h))[0] for n, h in json.loads(found.get('manifest', '{}')).items()}


# Pixels in the middle of each object: a unit is 42.4 pixels.
A, B_RED, B_GREEN, BALL, HAIR = (120, 75), (120, 139), (120, 181), (99, 232), (52, 160)


def check_cryptomatte():
    for settings, layer, expected in (
            ('objects', 'CryptoObject', {A: '/World/a', B_RED: '/World/b', B_GREEN: '/World/b', HAIR: '/World/hair'}),
            ('materials', 'CryptoMaterial', {A: '/Materials/red', B_RED: '/Materials/red',
                                             B_GREEN: '/Materials/green', HAIR: 'default'}),
            ('assets', 'CryptoAsset', {A: '/World', B_GREEN: '/World'})):
        code, pixels, _ = husk(settings, settings)
        check(f'{settings} renders', code == 0 and pixels, code)
        if not pixels:
            continue
        ids = mattes(settings, layer)
        for at, name in expected.items():
            value = pixels[f'{layer}00.R'][at]
            found = [n for n, i in ids.items() if i == value]
            check(f'{layer} at {at}', found == [name], (found, float(value)))
        known = np.isin(pixels[f'{layer}00.R'], [0, *ids.values()])
        check(f'every id of {layer} has a name', known.all(), f'{1 - known.mean():.1%} without')
        if settings == 'materials':
            check('a second Cryptomatte is black', not any(pixels[f'CryptoAsset00.{c}'].any() for c in 'RGBA'))
    ball = pixels['CryptoAsset00.R'][BALL]
    check('instances have ids', ball != 0, float(ball))


def check_vars():
    code, pixels, log = husk('vars', 'vars')
    check('vars renders', code == 0 and pixels, code)
    if not pixels:
        return
    at = {n: [float(pixels[c][A]) for c in sorted(pixels) if c == n or c.startswith(n + '.')] for n in
          ('Peye', 'Neye', 'Unknown', 'beauty')}
    ints = {n: np.round(next(p for c, p in pixels.items() if c == n or c.startswith(n + '.')).astype(float) * 0xffffffff)
            for n in ('ints', 'int_A')}
    found = [float(ints['ints'][p]) for p in (A, B_RED, B_GREEN, (0, 0))]
    check('integers of a primvar', found == [7, 8, 9, 0], found)
    check('an average as integers', set(np.unique(ints['int_A'])) == {0, 1}, np.unique(ints['int_A'])[:9])

    def rgb(name):
        return np.stack([pixels[f'{name}.{c}'] for c in 'RGB'], -1)

    beauty, key, fill = rgb('beauty'), rgb('light_key'), rgb('light_fill')
    check('a light has its own expression', key.mean() > 0.001 and fill.mean() > 0.001 and
          fill[A][2] > fill[A][0] and key[A][0] > key[A][2], (key[A], fill[A]))
    off = np.abs(key + fill - beauty).mean() / beauty.mean()
    check('the lights add up to the beauty', off < 0.01, off)
    for one, other in ('same_a', key), ('same_b', fill), ('Combined_key', key), ('Combined_fill', fill):
        off = np.abs(rgb(one) - other).max()
        check(f'{one} is its light', off < 1e-3, off)
    check('Peye', husk_checks.near(at['Peye'], [-2.0, 0, -9], 0.05), at['Peye'])
    check('Neye', husk_checks.near(at['Neye'], [0, 0, 1]), at['Neye'])
    check('an unknown source is reported and holds the beauty', "'foo:bar'" in log and
          np.abs(rgb('Unknown') - beauty).max() < 1e-3, [line for line in log.splitlines() if 'AOV' in line])


def check_cameras():
    def image(name, settings, *args):
        code, pixels, log = husk(name, settings, *args)
        check(f'{name} renders', code == 0 and pixels, code)
        return pixels or {f'{n}.{c}': np.zeros((240, 320)) for n, cs in (('beauty', 'RGBA'), ('N', 'xyz')) for c in cs}, log

    plain, _ = image('plain', 'plain')

    def off(other, channel='beauty.G'):
        return float(np.abs(other[channel] - plain[channel]).mean() / plain[channel].mean())

    blurred, _ = image('blurred', 'plain', '-c', '/lens')
    sharp, _ = image('sharp', 'noDof')
    check('depth of field', off(blurred) > 0.1, off(blurred))
    check('disableDepthOfField', off(sharp) < 0.02, off(sharp))
    exposed, _ = image('exposed', 'plain', '-c', '/exposed')
    scale = exposed['beauty.G'].mean() / plain['beauty.G'].mean()
    check('exposure', abs(scale - 4) < 0.05, scale)
    check('exposure leaves alpha and normals', off(exposed, 'beauty.A') < 0.01 and off(exposed, 'N.z') < 0.01)
    for name in 'near', 'far':
        cut, _ = image(name, 'plain', '-c', f'/{name}')
        check(f'the {name} clipping plane', cut['beauty.A'][A] == 0, cut['beauty.A'][A])
    for name in 'noCamera', 'wrongCamera':  # husk gives none for the second
        first, log = image(name, name)
        check(f'{name}: the first camera', off(first) < 0.02, log[-300:])
    code, pixels, log = husk('badCamera', 'plain', '-c', '/nothing')
    check('a --camera that is not there is an error', code != 0 and not pixels and '/nothing' in log, (code, log))


def check_deep():
    deep = OUT / 'deep_product.exr'
    deep.unlink(missing_ok=True)
    code, pixels, log = husk('deep', 'deep', '-o', f'{(OUT / "deep.exr").as_posix()},{deep.as_posix()}')
    check('deep renders', code == 0 and pixels, code)
    check('a deep product is written', deep.is_file() and isDeep(deep), deep)


def check_grids():
    engine('grids', 1200)  # reads 20 million voxels in Python: minutes on a busy machine


def check_volumes():
    engine('volumes')
    log = (OUT / 'engine_volumes.log').read_text('utf-8', 'replace').replace('\0', '')
    check('no deleted file of a volume is read again', 'IoError' not in log,
          [line for line in log.splitlines() if 'IoError' in line])
    if not (OUT / 'sequence.usda').is_file():
        return check('volume files', False)
    code, pixels, _ = husk('volumes', None, '-c', '/camera', '-r', '320', '240', scene=OUT / 'volumes.usda')
    check('volumes render', code == 0 and pixels, code)
    for name, x in ('native', -2.2), ('split', 0.1), ('mixed', 2.4):
        hot, cold = (float(pixels['G'][120, int(160 + 42.4 * (x + dx))]) for dx in (-0.5, 0.5)) if pixels else (0, 0)
        check(f'{name}: density and emission of two files', hot > 0.2 and hot > 5 * cold, (hot, cold))
    code, pixels, log = husk('karma', None, '-c', '/camera', '-r', '320', '240', scene=OUT / 'karma.usda')
    check('volumes with materials of Karma render', code == 0 and pixels, code)
    if pixels:
        def at(name, dx=0.0):
            """The colour and alpha of a volume in the middle, or dx beside it"""
            i = ('tint', 'orange', 'fog', 'fire', 'flame', 'named', 'dark', 'asked').index(name)
            x, y = int(160 + 42.4 * (i % 4 * 2 - 3 + dx)), 120 - 51 if i < 4 else 120 + 51
            return [float(pixels[c][y - 3:y + 4, x - 3:x + 4].mean()) for c in 'RGBA']
        for name, depth in ('orange', 3), ('tint', 3), ('fog', 1), ('flame', 3), ('named', 3), ('dark', 3), ('asked', 3):
            check(f'{name}: density', abs(at(name, 0.2)[3] - (1 - np.exp(-depth))) < 0.03, at(name, 0.2))
        r, g, b, _ = at('orange')
        check("orange: the pyro shader's smoke colour", r > 1.5 * g > 2 * b, (r, g, b))
        hot, cold = at('fire', -0.25), at('fire', 0.25)
        check('fire: the emission of the pyro shader', hot[0] > 1 and hot[0] > 2 * hot[1] > 4 * hot[2] and
              cold[0] < 0.1 * hot[0], (hot, cold))
        left, right = at('tint', -0.25), at('tint', 0.25)
        check('tint: a colour of three fields', left[0] > 3 * left[2] and right[2] > 3 * right[0], (left, right))
        for name in 'flame', 'asked':
            hot, cold = at(name, -0.25)[1], at(name, 0.25)[1]
            check(f'{name}: the field that glows', hot > 0.2 and hot > 5 * cold, (hot, cold))
        check("dark: VdbVolume's default doesn't glow", at('dark')[1] < 0.05, at('dark'))
        check('a warning for a material without a volume shader', 'has no volume shader' in log)
    code, pixels, log = husk('odd', None, '-c', '/camera', '-r', '320', '240', scene=OUT / 'odd.usda')
    check('volumes with odd fields render', code == 0 and pixels, code)
    if pixels:
        def odd(name, dx):
            i = ('coarse', 'noCd', 'infinite', 'fire', 'noFlame', 'gain').index(name)
            x, y = int(160 + 42.4 * (i % 4 * 2 - 3 + dx)), 120 - 51 if i < 4 else 120 + 51
            return [float(pixels[c][y - 3:y + 4, x - 3:x + 4].mean()) for c in 'RGBA']
        for name in 'coarse', 'noCd', 'infinite', 'noFlame', 'gain':
            check(f'{name}: density', odd(name, 0.25)[3] > 0.9, odd(name, 0.25))
        check('coarse: the colour where it is', odd('coarse', -0.25)[1] > 5 * odd('coarse', 0.25)[1],
              (odd('coarse', -0.25), odd('coarse', 0.25)))
        check('an infinite density gives no NaN', all(np.isfinite(pixels[c]).all() for c in 'RGBA'))
        check('fire beside smoke', odd('fire', -0.25)[1] > 0.5 and odd('fire', 0.25)[3] > 0.9,
              (odd('fire', -0.25), odd('fire', 0.25)))
        check('no glow from an empty field', odd('noFlame', 0)[1] < 0.05, odd('noFlame', 0))
        check("VdbVolume: a chosen glow stays", odd('gain', 0)[1] > 0.5, odd('gain', 0))
    for _ in range(3):  # OpenVDB's own messages may land in the middle of another thread's
        code, pixels, log = husk('partial', None, '-c', '/camera', '-r', '320', '240', scene=OUT / 'partial.usda')
        warned = "can't read its emission" in log and "can't read its velocity" in log
        if warned:
            break
    alpha = [float(pixels['A'][120, int(160 + 42.4 * x)]) if pixels else -1 for x in (-2.2, 0.1, 2.4)]
    check('a volume without the fields that can not be read', code == 0 and alpha[0] > 0.9 and alpha[1] > 0.9 and
          alpha[2] == 0, (code, alpha))
    check('a warning for each such field', warned, [line for line in log.splitlines() if 'read' in line])
    code, _, _ = husk('frames.$F', None, '-c', '/camera', '-r', '320', '240', '-n', '2', scene=OUT / 'sequence.usda')
    sides = []
    for frame in 1, 2:
        file = OUT / f'frames.{frame}.exr'
        sides += [float(read(file)['A'][120, 160 + dx] > 0.5) for dx in (-21, 21)] if file.is_file() else [None]
    check('a VDB sequence changes with the frame', sides == [1, 1, 1, 0], (code, sides))


def isDeep(path):
    import OpenImageIO as oiio
    return oiio.ImageInput.open(str(path)).spec().deep


def main():
    parts = sys.argv[4:] or [n.removeprefix('check_') for n in globals() if n.startswith('check_')]
    for part in parts:
        globals()[f'check_{part}']()
    print('MOONRAY_TEST_OK' if not husk_checks.failed else f'{husk_checks.failed} failures')
    return not husk_checks.failed


if __name__ == '__main__':
    if sys.argv[1] == '--engine':
        in_hython(*sys.argv[2:4])
        sys.exit()
    import husk_checks
    import numpy as np
    from husk_checks import check
    from husk_compare import HUSK, environment, read
    CORE, HOUDINI, OUT = (Path(p).resolve() for p in sys.argv[1:4])
    OUT.mkdir(parents=True, exist_ok=True)
    sys.exit(not main())
