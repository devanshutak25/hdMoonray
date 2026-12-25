# SPDX-License-Identifier: Apache-2.0
"""MoonRay final frames from Maya.

A frame takes three steps:
  1. this module exports the current frame and render layer to USD (mayaUSDExport);
  2. moonray_translate.py, in a mayapy process, loads that USD in the hdMoonray delegate, which writes it as RDL;
  3. moonray.exe renders the RDL to an EXR.
USD's Python has no way to give render settings to the delegate and also get the pixels back (usdrecord takes no
settings, UsdImagingGL.Engine gives no pixels), so the delegate translates and moonray.exe writes the image, like
hdMoonray's own hd_usd2rdl. None of MoonRay's DLLs load into Maya.
"""

import ctypes
import json
import os
import re
import shutil
import subprocess
import tempfile
import traceback
import _winapi

import maya.api.OpenMaya as om
import maya.cmds as cmds
import maya.mel as mel

from moonray_job import Job

NAME = 'moonray'
GLOBALS = 'defaultRenderGlobals'
RENDER_VIEW = 'renderView'
EXEC_MODES = ('auto', 'vectorized', 'scalar', 'xpu')
# MoonRay scene variable, label, default (MoonRay's own), minimum. Kept in defaultRenderGlobals, as moonray_<name>.
VARIABLES = (
    ('pixel_samples', 'Pixel Samples (squared)', 8, 1),
    ('light_samples', 'Light Samples (squared)', 2, 0),
    ('bsdf_samples', 'BSDF Samples (squared)', 2, 0),
    ('bssrdf_samples', 'BSSRDF Samples (squared)', 2, 0),
    ('max_depth', 'Max Depth', 5, 0),
    ('max_diffuse_depth', 'Max Diffuse Depth', 2, 0),
    ('max_glossy_depth', 'Max Glossy Depth', 2, 0),
    ('max_mirror_depth', 'Max Mirror Depth', 3, 0),
    ('max_volume_depth', 'Max Volume Depth', 1, 0),
    ('max_presence_depth', 'Max Presence Depth', 16, 0),
    ('max_hair_depth', 'Max Hair Depth', 5, 0),
    ('min_adaptive_samples', 'Adaptive: Min Samples', 16, 1),
    ('max_adaptive_samples', 'Adaptive: Max Samples', 4096, 1),
)
SAMPLING_MODES = 'uniform', 'adaptive'  # MoonRay's names
SWITCHES = (
    ('motion_blur', 'Motion Blur (camera Shutter Angle)'),
    ('aov_depth', 'Depth in the Image (Z)'),
    ('aov_normal', 'Normals in the Image (N, camera space)'),
    ('aov_lighting', 'Lighting Passes in the Image'),
    ('aov_light_groups', "Light Groups in the Image (Arnold's AOV Light Group)"),
    ('denoise', 'Denoise (Open Image Denoise)'),
)
CRYPTOMATTES = 'off', 'object', 'material'
MAX_MESSAGES = 10  # of a render process, in the Script Editor
_job = Job(kill_on_close=True)  # the render processes end with Maya, however it ends


class Cancelled(Exception):
    def __str__(self):
        return 'MoonRay: render cancelled'


# Settings

def ensure_settings():
    """Add the MoonRay settings to the scene's render globals, where they save with it."""
    def missing(name):
        return not cmds.attributeQuery('moonray_' + name, node=GLOBALS, exists=True)
    for name, label, default, minimum in VARIABLES:
        if missing(name):
            cmds.addAttr(GLOBALS, longName='moonray_' + name, niceName=label, attributeType='long',
                         defaultValue=default, minValue=minimum)
    if missing('exec_mode'):
        cmds.addAttr(GLOBALS, longName='moonray_exec_mode', niceName='Execution Mode', attributeType='enum',
                     enumName=':'.join(EXEC_MODES))
    if missing('sampling_mode'):
        cmds.addAttr(GLOBALS, longName='moonray_sampling_mode', niceName='Sampling Mode', attributeType='enum',
                     enumName=':'.join(SAMPLING_MODES))
    if missing('target_adaptive_error'):
        cmds.addAttr(GLOBALS, longName='moonray_target_adaptive_error', niceName='Adaptive: Target Error',
                     attributeType='double', defaultValue=10.0, minValue=0.0)
    if missing('cryptomatte'):
        cmds.addAttr(GLOBALS, longName='moonray_cryptomatte', niceName='Cryptomatte', attributeType='enum',
                     enumName=':'.join(CRYPTOMATTES))
    if missing('threads'):
        cmds.addAttr(GLOBALS, longName='moonray_threads', niceName='Threads (0: all)', attributeType='long',
                     defaultValue=0, minValue=0)
    for name, label in SWITCHES:
        if missing(name):
            cmds.addAttr(GLOBALS, longName='moonray_' + name, niceName=label, attributeType='bool')


def _setting(name):
    return cmds.getAttr(f'{GLOBALS}.moonray_{name}')


def create_tab():
    ensure_settings()
    cmds.columnLayout(adjustableColumn=True)
    for name in ('exec_mode', 'threads', *(s[0] for s in SWITCHES), 'cryptomatte', 'sampling_mode',
                 'target_adaptive_error', *(v[0] for v in VARIABLES)):
        cmds.attrControlGrp(attribute=f'{GLOBALS}.moonray_{name}')
    cmds.text(label='Images are always written as OpenEXR.', align='left')
    cmds.setParent('..')


# Processes

HERE = os.path.dirname(os.path.abspath(__file__))


def _paths(here=HERE):
    """The runtime paths: absolute from dcc/CMakeLists.txt, relative to this folder from scripts/package.py."""
    with open(os.path.join(here, 'paths.json')) as f:
        paths = json.load(f)
    for key in ('plugin_dir', 'rdl2_dso_path', 'class_path', 'moonray'):
        paths[key] = os.path.normpath(os.path.join(here, paths[key]))
    paths['dll_dirs'] = [os.path.normpath(os.path.join(here, p)) for p in paths['dll_dirs']]
    return paths


def version():
    return _paths()['version']


def _usd(wanted):
    """The folder of the USD version the delegate was built against. MayaUSD installs several side by side, and Maya may
    run on another one of them."""
    cmds.loadPlugin('mayaUsdPlugin', quiet=True)
    plugin = cmds.pluginInfo('mayaUsdPlugin', query=True, path=True)
    folder = os.path.dirname(plugin)
    found = []
    while not found and folder != os.path.dirname(folder):
        folder = os.path.dirname(folder)
        found = sorted(name for name in os.listdir(folder) if re.fullmatch(r'USD_[\d.]+', name))
    if 'USD_' + wanted not in found:
        raise RuntimeError(f'MoonRay needs a MayaUSD that comes with USD {wanted}, such as 0.34.5. The loaded one '
                           f'({plugin}) has {", ".join(found) or "no USD_<version> folder"}')
    return f'{folder}/USD_{wanted}'.replace('\\', '/')


def _environment(paths):
    """Environment of the render processes: MoonRay and MayaUSD's USD 0.25.5, whichever USD this Maya runs on."""
    usd = paths['usd'] = _usd(paths['usd_version'])
    maya_bin = os.path.join(os.environ['MAYA_LOCATION'], 'bin')
    usd_dlls = [usd + '/bin', usd + '/lib', usd + '/plugin/usd']
    env = dict(os.environ)
    env.update({
        # MoonRay's folders first: USD's bin has other builds of tiff.dll, jpeg62.dll and turbojpeg.dll.
        'PATH': os.pathsep.join([*paths['dll_dirs'], *usd_dlls, maya_bin, env.get('PATH', '')]),
        'PYTHONPATH': os.pathsep.join([usd + '/lib/python', usd + '/python']),
        'PXR_USD_WINDOWS_DLL_PATH': os.pathsep.join(usd_dlls),
        'PXR_PLUGINPATH_NAME': paths['plugin_dir'],
        'PXR_MTLX_STDLIB_SEARCH_PATHS': usd + '/libraries',
        # mayapy reads mayausd.mod, which picks the USD folder with this.
        'MULTI_USD_VERSION': os.path.basename(usd).replace('USD_', ''),
        # hdMoonray reads the frame time from the UsdImagingDelegate, which scene indices replace.
        'USDIMAGINGGL_ENGINE_ENABLE_SCENE_INDEX': '0',
        'HDMOONRAY_DISABLE_RENDER': '1',  # the delegate only writes RDL
        'RDL2_DSO_PATH': paths['rdl2_dso_path'],
        'MOONRAY_CLASS_PATH': paths['class_path'],
    })
    return env


def _report(output):
    """Show what a process that ended well has to say. A Fatal: is an object or texture MoonRay gave up on."""
    messages = dict.fromkeys(re.findall(r'\b(?:Fatal|Error|MoonRay): [^\n]*', re.sub(r'\x1b\[\d*m', '', output)))
    messages = sorted(messages, key=lambda m: not m.startswith('Fatal'))
    for message in messages[:MAX_MESSAGES]:
        if message.startswith('Fatal'):
            om.MGlobal.displayError(f'MoonRay: the render failed in part, its image is wrong. {message}')
        else:
            om.MGlobal.displayWarning('MoonRay: ' + message.removeprefix('MoonRay: '))
    if len(messages) > MAX_MESSAGES:
        om.MGlobal.displayWarning(f'MoonRay: {len(messages) - MAX_MESSAGES} more messages. MOONRAY_MAYA_KEEP_FILES=1 '
                                  'keeps the logs')


def _run(command, env, log, cancelled):
    """Run a process, polling cancelled(). Its output goes to the file log: an error quotes its end."""
    with open(log, 'w') as out:
        process = subprocess.Popen(command, env=env, cwd=os.path.dirname(log), stdin=subprocess.DEVNULL, stdout=out,
                                   stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW)
        _job.add(process)
        while True:
            try:
                code = process.wait(0.2)
                break
            except subprocess.TimeoutExpired:
                if cancelled():
                    process.kill()
                    process.wait()
                    raise Cancelled
    with open(log, encoding='utf-8', errors='replace') as f:
        output = f.read().replace('\0', '')  # mayapy writes some lines as UTF-16
    if code:
        tail = '\n'.join(output.splitlines()[-30:])
        raise RuntimeError(f'MoonRay: {os.path.basename(command[0])} failed (exit code {code}):\n{tail}')
    _report(output)


# Frames

def _transform(camera):
    camera = cmds.ls(camera, long=True)[0]
    return cmds.listRelatives(camera, parent=True, fullPath=True)[0] if cmds.nodeType(camera) == 'camera' else camera


def _layer_members(layer):
    """The transforms of a render layer. The default layer holds everything: None."""
    if layer == 'defaultRenderLayer':
        return None
    members = cmds.editRenderLayerMembers(layer, query=True, fullNames=True)
    nodes = cmds.ls(members, type='dagNode', long=True) if members else []
    return [cmds.listRelatives(n, parent=True, fullPath=True)[0] if cmds.objectType(n, isAType='shape') else n
            for n in nodes]


def _aovs():
    """The AOVs of the settings, as moonray_outputs.py names them."""
    import moonray_outputs
    aovs = [name for name in ('depth', 'normal') if _setting('aov_' + name)]
    if _setting('aov_lighting'):
        aovs += [name for name in moonray_outputs.AOVS if name not in ('depth', 'normal')]
    if _setting('aov_light_groups'):
        aovs.append(moonray_outputs.LIGHT_GROUPS)
    if _setting('cryptomatte'):
        aovs.append(moonray_outputs.CRYPTOMATTES[_setting('cryptomatte') - 1])
    return aovs


def _region(width, height):
    """moonray.exe's arguments for Maya's render region: its pixels, from the bottom left, the last ones included."""
    if not cmds.getAttr(GLOBALS + '.useRenderRegion'):
        return []
    left, right, bottom, top = (cmds.getAttr(f'{GLOBALS}.{side}') for side in (
        'leftRegion', 'rightRegion', 'bottomRegion', 'topRegion'))
    left, bottom, right, top = max(left, 0), max(bottom, 0), min(right + 1, width), min(top + 1, height)
    if left >= right or bottom >= top:
        raise RuntimeError(f'MoonRay: the render region is outside the image of {width}x{height}. Draw it again')
    return ['-sub_viewport', *map(str, (left, bottom, right, top))]


def _finish(work, paths, env, aovs, denoise, cancelled):
    """The name of the finished image: denoised, and with what a Cryptomatte needs."""
    import moonray_outputs
    if denoise:
        _run([os.path.join(os.path.dirname(paths['moonray']), 'denoise.exe'), '-mode', 'oidn', '-in', 'image.exr',
              '-albedo', 'albedo.exr', '-normals', 'normals.exr', '-out', 'denoised.exr'], env,
             os.path.join(work, 'denoise.log'), cancelled)
    if not aovs:
        return 'denoised.exr' if denoise else 'image.exr'
    with open(os.path.join(work, 'scene_image.json')) as f:
        command = moonray_outputs.finish(paths['usd'] + '/bin/oiiotool.exe', json.load(f), denoise)
    if not command:
        return 'aovs.exr'
    _run(command, env, os.path.join(work, 'oiiotool.log'), cancelled)
    return 'finished.exr'


def _shutter(camera):
    """Half the time the camera's shutter is open, in frames, centered on the frame. 0 without motion blur."""
    return cmds.camera(camera, query=True, shutterAngle=True) / 720 if _setting('motion_blur') else 0.0


def _export(path, camera, aspect, paths, env):
    """Export the current frame and render layer, as it would render, with this camera. Returns render settings."""
    frame, shutter = cmds.currentTime(query=True), _shutter(camera)
    options = {
        'file': path,
        # MoonRay blurs along a line between the ends of the shutter. What can't blur, like visibility, is taken from
        # the frame itself.
        'frameRange': (frame - shutter, frame + shutter),
        'frameStride': shutter or 1.0,
        'shadingMode': 'useRegistry',
        # For shaders moonray_usd.py doesn't know.
        'convertMaterialsTo': ['UsdPreviewSurface'],
        # MayaUSD's default is catmullClark, which would smooth every polygon mesh. moonray_usd.py picks them.
        'defaultMeshScheme': 'none',
        'defaultCameras': True,  # persp and friends are cameras to render too
        'renderLayerMode': 'currentLayer',
        'exportComponentTags': False,  # one GeomSubset each
    }
    members = _layer_members(cmds.editRenderLayerGlobals(query=True, currentRenderLayer=True))
    if members is None:
        cmds.mayaUSDExport(**options)
    else:
        selected = cmds.ls(selection=True, long=True)
        try:
            cmds.select([*members, camera], replace=True)
            cmds.mayaUSDExport(selection=True, **options)
        finally:
            cmds.select(selected, replace=True) if selected else cmds.select(clear=True)
    # Imported here: USD's Python comes with mayaUsdPlugin.
    import moonray_usd
    from pxr import Usd
    stage = Usd.Stage.Open(path)
    settings = moonray_usd.complete(stage, camera, aspect, shutter, paths['usd'] + '/bin/oiiotool.exe', env)
    stage.Save()
    return settings


def _short(path):
    """The 8.3 path of a folder whose name isn't ASCII (a user's name in %TEMP%): mayaUSDExport can't open others."""
    buffer = ctypes.create_unicode_buffer(1024)
    if not path.isascii() and ctypes.windll.kernel32.GetShortPathNameW(path, buffer, len(buffer)):
        return buffer.value
    return path


def _temp():
    """The folder for temporary files: %TEMP%, or one all users have if that has no path in ASCII."""
    folder = _short(tempfile.gettempdir())
    return folder if folder.isascii() else os.environ['ProgramData']


def _linked(work):
    """This folder, by a path in ASCII: mayapy and USD can't read others. The link is in the folder work."""
    if HERE.isascii():
        return HERE
    link = os.path.join(work, 'module')
    try:
        _winapi.CreateJunction(os.path.dirname(HERE), link)
    except OSError as e:
        raise RuntimeError(f"MoonRay can't render from {HERE}: move the module to a folder with only ASCII characters in "
                           f'its path ({e})')
    return os.path.join(link, os.path.basename(HERE))


def render_frame(camera, width, height, path, cancelled=lambda: False):
    """Render the current frame and render layer from a camera to an EXR file."""
    ensure_settings()
    camera = _transform(camera)
    _usd(_paths()['usd_version'])  # loads mayaUsdPlugin
    import moonray_usd  # here, as in _export
    # shortcut: every frame starts new processes and translates the whole scene; keep the translator alive when that
    # time matters.
    work = tempfile.mkdtemp(prefix='moonray_maya_', dir=_temp())
    partial = path[:-len('.exr')] + '.partial.exr'
    try:
        here = _linked(work)
        paths = _paths(here)
        env = _environment(paths)
        # The processes run in this folder and get names only: MoonRay can't open every path with non-ASCII characters.
        settings = _export(os.path.join(work, 'scene.usdc').replace('\\', '/'), camera, width / height, paths, env)
        settings.update({'moonray:sceneVariable:' + v[0]: _setting(v[0]) for v in VARIABLES})
        settings['moonray:sceneVariable:sampling_mode'] = SAMPLING_MODES[_setting('sampling_mode')]
        settings['moonray:sceneVariable:target_adaptive_error'] = _setting('target_adaptive_error')
        aovs, denoise = _aovs(), _setting('denoise')
        job = os.path.join(work, 'job.json')
        with open(job, 'w') as f:
            json.dump({
                'usd': 'scene.usdc',
                'rdl': 'scene',
                # mayaUSDExport's prim path of the camera, whose shape it merges into the transform.
                'camera': moonray_usd.usd_name(camera),
                'frame': cmds.currentTime(query=True),
                'size': [width, height],
                'motion_blur': _shutter(camera) > 0,
                'aovs': aovs,
                'denoise': denoise,
                'settings': settings,
            }, f)
        mayapy = os.path.join(os.environ['MAYA_LOCATION'], 'bin', 'mayapy.exe')
        _run([mayapy, os.path.join(here, 'moonray_translate.py'), job], env, os.path.join(work, 'translate.log'), cancelled)

        command = [paths['moonray'], '-in', 'scene.rdla', 'scene.rdlb', 'scene_outputs.rdla', '-out', 'image.exr',
                   '-exec_mode', EXEC_MODES[_setting('exec_mode')], *_region(width, height)]
        if _setting('threads'):
            command += ['-threads', str(_setting('threads'))]
        _run(command, env, os.path.join(work, 'moonray.log'), cancelled)
        image = os.path.join(work, _finish(work, paths, env, aovs, denoise, cancelled))
        if not os.path.exists(image):
            raise RuntimeError(f'MoonRay: no image written for {path}')
        os.makedirs(os.path.dirname(path), exist_ok=True)
        shutil.move(image, partial)
        os.replace(partial, path)  # an earlier image stays until its replacement is complete
    finally:
        if os.path.exists(partial):
            os.remove(partial)
        if os.environ.get('MOONRAY_MAYA_KEEP_FILES'):
            om.MGlobal.displayInfo(f'MoonRay: files kept in {work}')
        else:
            shutil.rmtree(work, ignore_errors=True)
    return path


def image_path(camera, temporary=False):
    """The file of the current frame by Maya's render settings, as EXR whatever their image format is."""
    # shortcut: a fractional frame gets its rounded number, so sub-frame steps overwrite each other; use Maya's
    # renumbering settings if someone renders those.
    number = '%0*d' % (cmds.getAttr(GLOBALS + '.extensionPadding'), round(cmds.currentTime(query=True)))
    path = cmds.renderSettings(genericFrameImageName=number, camera=camera,
                               layer=cmds.editRenderLayerGlobals(query=True, currentRenderLayer=True),
                               **{'fullPathTemp' if temporary else 'fullPath': True})[0]
    # Render Sequence's Alternate Output File Location, which it leaves to the renderer.
    folder = temporary and cmds.optionVar(query='OverrideFileOutputDirectory')
    if folder:
        images = cmds.workspace(expandName=cmds.workspace(fileRuleEntry='images')) + '/tmp'
        path = folder.replace('\\', '/').rstrip('/') + path.removeprefix(images)
    if cmds.getAttr(GLOBALS + '.outFormatControl') == 1:  # no extension
        return path + '.exr'
    # Maya's names can also end in the frame number, its default: name.png.0001 becomes name.0001.exr.
    root, extension, number = re.fullmatch(r'(.*?)(\.[^\W\d]\w*)?([._]?-?\d+)?', path).groups()
    return root + (number or '') + '.exr' if extension else path + '.exr'


# Batch: Render -r moonray, and Maya's Batch Render

def _frames():
    if not cmds.getAttr(GLOBALS + '.animation'):
        return [cmds.currentTime(query=True)]
    start, end, step = (cmds.getAttr(f'{GLOBALS}.{a}') for a in ('startFrame', 'endFrame', 'byFrameStep'))
    if step <= 0:
        raise RuntimeError('MoonRay: By Frame must be above 0')
    return [start + i * step for i in range(int((end - start) / step + 1e-6) + 1)] if end >= start else []


def batch_render():
    """The frames of the render settings from every renderable camera. mayaBatchRenderProcedure calls this once per
    render layer, with that layer current."""
    cameras = [_transform(c) for c in cmds.ls(type='camera', long=True) if cmds.getAttr(c + '.renderable')]
    if not cameras:
        raise RuntimeError('MoonRay: no renderable camera')
    size = cmds.getAttr('defaultResolution.width'), cmds.getAttr('defaultResolution.height')
    if abs(cmds.getAttr('defaultResolution.pixelAspect') - 1) > 1e-3:
        om.MGlobal.displayWarning('MoonRay: pixels are always square, the pixel aspect ratio is ignored')
    if cmds.getAttr(GLOBALS + '.modifyExtension'):
        om.MGlobal.displayWarning("MoonRay: Renumber Frames is not supported, files have the frame's own number")
    for frame in _frames():
        cmds.currentTime(frame)
        paths = [image_path(camera) for camera in cameras]
        for camera, path in zip(cameras, paths):
            if paths.count(path) > 1:  # no <Camera> in the name: a folder each, or they'd replace each other
                folder, name = os.path.split(path)
                path = f"{folder}/{camera.strip('|').replace('|', '_').replace(':', '_')}/{name}"
            if cmds.getAttr(GLOBALS + '.skipExistingFrames') and os.path.exists(path):
                om.MGlobal.displayInfo(f'MoonRay: skipped, exists: {path}')
                continue
            mel.eval(cmds.getAttr(GLOBALS + '.preRenderMel') or '')
            render_frame(camera, *size, path)
            mel.eval(cmds.getAttr(GLOBALS + '.postRenderMel') or '')
            om.MGlobal.displayInfo(f'MoonRay: wrote {path}')


# Render View

def render_view(width, height, camera):
    """Render the current frame into the Render View. Returns the image path, "" if cancelled (Esc) or failed."""
    bar = None if cmds.about(batch=True) else mel.eval('$tmp = $gMainProgressBar')
    shown = False

    def cancelled():
        nonlocal shown
        if bar and not shown:  # not before: mayaUSDExport uses the same bar
            shown = True
            cmds.progressBar(bar, edit=True, beginProgress=True, isInterruptable=True, status='MoonRay: rendering')
        return shown and cmds.progressBar(bar, query=True, isCancelled=True)

    if not cmds.getAttr(GLOBALS + '.renderAll'):
        om.MGlobal.displayWarning('MoonRay: "Render Selected Objects Only" is not supported, rendering all')
    try:
        path = render_frame(camera, width, height, image_path(camera, temporary=True), cancelled)
    except Exception as e:
        # An error is what stops Maya's Render Sequence. The Render View would leave its region in the render settings.
        if cmds.optionVar(exists='OverrideFileOutputDirectory'):  # set by Render Sequence while it runs
            raise
        if isinstance(e, Cancelled):
            om.MGlobal.displayWarning(str(e))
        else:
            om.MGlobal.displayError(str(e) if isinstance(e, RuntimeError) else traceback.format_exc())
        return ''
    finally:
        if shown:
            cmds.progressBar(bar, edit=True, endProgress=True)
    if cmds.renderWindowEditor(RENDER_VIEW, exists=True):
        cmds.renderWindowEditor(RENDER_VIEW, edit=True, loadImage=path)
    return path


# The Maya renderer. Its callbacks must be MEL procedures.

MEL = '''
global proc string moonrayRender(int $width, int $height, int $doShadows, int $doGlow, string $camera, string $option)
{
    python("import moonray_maya");
    return python("moonray_maya.render_view(" + $width + ", " + $height + ", '" + $camera + "')");
}
global proc moonrayBatchRender(string $option)
{
    python("import moonray_maya; moonray_maya.batch_render()");
}
global proc moonrayCreateTab()
{
    python("import moonray_maya; moonray_maya.create_tab()");
}
global proc moonrayUpdateTab()
{
}
'''


def register():
    if not ctypes.windll.kernel32.IsProcessorFeaturePresent(40):  # PF_AVX2_INSTRUCTIONS_AVAILABLE
        raise RuntimeError('MoonRay needs a processor with AVX2, and this one has none')
    mel.eval(MEL)
    if cmds.renderer(NAME, exists=True):
        cmds.renderer(NAME, unregisterRenderer=True)
    cmds.renderer(NAME, rendererUIName='MoonRay',
                  renderProcedure='moonrayRender',
                  renderRegionProcedure='mayaRenderRegion',
                  renderSequenceProcedure='mayaRenderSequence',
                  commandRenderProcedure='moonrayBatchRender',
                  batchRenderProcedure='moonrayBatchRender',
                  cancelBatchRenderProcedure='batchRender',
                  showBatchRenderProcedure='batchRender -showImage true')
    cmds.renderer(NAME, edit=True, addGlobalsTab=('Common', 'createMayaSoftwareCommonGlobalsTab',
                                                  'updateMayaSoftwareCommonGlobalsTab'))
    cmds.renderer(NAME, edit=True, addGlobalsTab=('MoonRay', 'moonrayCreateTab', 'moonrayUpdateTab'))
    cmds.renderer(NAME, edit=True, addGlobalsNode=GLOBALS)
    cmds.renderer(NAME, edit=True, addGlobalsNode='defaultResolution')


def deregister():
    if cmds.renderer(NAME, exists=True):
        if cmds.getAttr(GLOBALS + '.currentRenderer') == NAME:
            cmds.setAttr(GLOBALS + '.currentRenderer', 'mayaHardware2', type='string')
        cmds.renderer(NAME, unregisterRenderer=True)
