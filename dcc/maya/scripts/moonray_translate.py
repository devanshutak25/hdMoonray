# SPDX-License-Identifier: Apache-2.0
"""USD to RDL through the hdMoonray delegate: mayapy moonray_translate.py job.json (moonray_maya.py writes the job).

Writes <rdl>.rdla, <rdl>.rdlb and <rdl>_outputs.rdla, for moonray.exe in that order. With AOVs also
<rdl>_image.json, for moonray_outputs.finish().
"""

import ctypes
import json
import re
import sys
import traceback

from pxr import CameraUtil, Gf, Usd, UsdGeom, UsdImagingGL, UsdShade

import moonray_outputs

RENDERER = 'HdMoonrayRendererPlugin'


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


def mesh_lights(stage, scene):
    """The meshes of the mesh lights (moonray_usd.py), as .rdla: the delegate only takes them from a light adapter that
    USD has no prim type for. scene: the .rdla the delegate wrote."""
    text = ''
    for prim in stage.Traverse():
        for mesh in prim.GetRelationship('moonray:geometry').GetTargets() if prim.HasRelationship(
                'moonray:geometry') else ():
            if f'\nRdlMeshGeometry("{mesh}") {{' in scene and f'\nMeshLight("{prim.GetPath()}") {{' in scene:
                text += f'MeshLight("{prim.GetPath()}") {{\n    ["geometry"] = RdlMeshGeometry("{mesh}"),\n}}\n'
            else:
                print(f'MoonRay: the mesh light {prim.GetPath()} gives no light: its mesh {mesh} is not in the scene')
    return text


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
    crypto = moonray_outputs.cryptomatte(job['aovs'])
    names = json.loads(stage.GetRootLayer().customLayerData['moonray'])[crypto] if crypto else {}
    if crypto:
        engine.SetRendererSetting('moonray:sceneVariable:deep_id_attribute_names', moonray_outputs.CRYPTO_ID)
        for path, name in names.items():
            engine.SetRendererSetting('moonray:cryptomatte:' + path, moonray_outputs.crypto_id(name))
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
        scene = f.read()
    outputs = re.findall(r'^RenderOutput\("((?:[^"\\]|\\.)*)"\)', scene, re.M)
    with open(job['rdl'] + '_outputs.rdla', 'w', encoding='utf-8') as f:
        f.writelines(f'RenderOutput("{name}") {{\n    ["active"] = false,\n}}\n' for name in outputs)
        f.write(mesh_lights(stage, scene))
        denoise = job.get('denoise')
        if job['aovs'] or denoise:
            # Two-stage output writes to /tmp first, which Windows doesn't have.
            f.write('SceneVariables {\n    ["two_stage_output"] = false,\n}\n')
        if denoise:
            f.write(moonray_outputs.denoiser_outputs())
        if job['aovs']:
            labels = {p.GetAttribute('moonray:label').Get() for p in stage.Traverse()
                      if p.HasAttribute('moonray:label')}
            text, image = moonray_outputs.outputs(job['aovs'], sorted(labels), names.values())
            f.write(text)
            with open(job['rdl'] + '_image.json', 'w') as g:
                json.dump(image, g)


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
