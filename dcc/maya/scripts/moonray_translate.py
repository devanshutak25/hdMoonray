# SPDX-License-Identifier: Apache-2.0
"""USD to RDL through the hdMoonray delegate: mayapy moonray_translate.py job.json (moonray_maya.py writes the job).

Writes <rdl>.rdla, <rdl>.rdlb and <rdl>_outputs.rdla, for moonray.exe in that order.
"""

import ctypes
import json
import re
import sys
import traceback

from pxr import CameraUtil, Gf, Usd, UsdGeom, UsdImagingGL, UsdShade

RENDERER = 'HdMoonrayRendererPlugin'
# Channels of an image with AOVs, which has its own copy of the beauty.
BEAUTY = {'beauty': '["result"] = "beauty"', 'alpha': '["result"] = "alpha", ["channel_name"] = "A"'}
AOVS = {
    'depth': '["result"] = "depth", ["channel_name"] = "Z", ["math_filter"] = "min"',
    'normal': '["result"] = "state variable", ["state_variable"] = "N", ["channel_name"] = "N", '
              '["channel_suffix_mode"] = "xyz"',
}


def find_camera(stage, path):
    prim = stage.GetPrimAtPath(path)
    # A transform with several shapes keeps the camera below it.
    for p in Usd.PrimRange(prim) if prim else ():
        if p.IsA(UsdGeom.Camera):
            return p
    raise RuntimeError(f'No camera {path} in the exported USD, only: '
                       f'{[str(p.GetPath()) for p in stage.Traverse() if p.IsA(UsdGeom.Camera)]}')


def drop_empty_materials(stage):
    """Maya exports what it can't convert without a shader. MoonRay would show its magenta
    error material on what is bound to them; unbound, it is the default grey."""
    empty = {p.GetPath() for p in stage.Traverse() if p.IsA(UsdShade.Material) and not any(
        output.HasConnectedSource() for output in UsdShade.Material(p).GetOutputs())}
    for prim in stage.Traverse():
        binding = UsdShade.MaterialBindingAPI(prim).GetDirectBindingRel()
        if binding and empty.intersection(binding.GetTargets()):
            print(f'MoonRay: the material of {prim.GetPath()} has no shader MoonRay can use: rendered grey')
            binding.SetTargets([])


def translate(job):
    stage = Usd.Stage.Open(job['usd'])
    drop_empty_materials(stage)
    camera = find_camera(stage, job['camera'])
    width, height = job['size']

    options = UsdImagingGL.Engine.Parameters()
    options.rendererPluginId = RENDERER
    options.gpuEnabled = False  # no OpenGL context here
    engine = UsdImagingGL.Engine(options)
    if not engine.SetRendererPlugin(RENDERER) or not engine.SetRendererAov('color'):
        raise RuntimeError(f'{RENDERER} did not load; found: {engine.GetRendererPlugins()}')
    for name, value in job['settings'].items():
        engine.SetRendererSetting(name, value)
    engine.SetRendererSetting('enableMotionBlur', job['motion_blur'])
    # No extension: large arrays go to a binary .rdlb, the rest to a readable .rdla.
    engine.SetRendererSetting('rdlOutput', job['rdl'])

    engine.SetRenderBufferSize(Gf.Vec2i(width, height))
    engine.SetFraming(CameraUtil.Framing(Gf.Range2f(Gf.Vec2f(0, 0), Gf.Vec2f(width, height)),
                                         Gf.Rect2i(Gf.Vec2i(0, 0), width, height)))
    engine.SetCameraPath(camera.GetPath())

    params = UsdImagingGL.RenderParams()
    params.frame = Usd.TimeCode(job['frame'])
    params.complexity = 1.2  # subdivision level 2, for meshes that Maya shows smoothed
    params.showProxy = False
    params.showRender = True
    # The first pass writes the RDL. HDMOONRAY_DISABLE_RENDER keeps the delegate from starting to render too.
    engine.Render(stage.GetPseudoRoot(), params)

    # Hydra's extra AOVs (depth, ids) came along as RenderOutputs; moonray.exe would write each to its own file.
    with open(job['rdl'] + '.rdla', encoding='utf-8', errors='replace') as f:
        outputs = re.findall(r'^RenderOutput\("((?:[^"\\]|\\.)*)"\)', f.read(), re.M)
    with open(job['rdl'] + '_outputs.rdla', 'w', encoding='utf-8') as f:
        f.writelines(f'RenderOutput("{name}") {{\n    ["active"] = false,\n}}\n' for name in outputs)
        if job['aovs']:
            # Two-stage output writes to /tmp first, which Windows doesn't have.
            f.write('SceneVariables {\n    ["two_stage_output"] = false,\n}\n')
            for name, attributes in {**BEAUTY, **{a: AOVS[a] for a in job['aovs']}}.items():
                f.write(f'RenderOutput("maya_{name}") {{\n    ["file_name"] = "aovs.exr", '
                        f'["channel_format"] = "float", {attributes},\n}}\n')


if __name__ == '__main__':
    code = 1
    try:
        with open(sys.argv[1]) as f:
            translate(json.load(f))
        code = 0
    except Exception:
        traceback.print_exc()
    sys.stdout.flush()
    sys.stderr.flush()
    # Not a normal exit: that would wait for MoonRay's running threads. -1 is this process.
    ctypes.windll.kernel32.TerminateProcess(ctypes.c_void_p(-1), code)
