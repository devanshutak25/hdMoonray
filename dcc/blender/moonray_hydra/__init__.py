# MoonRay for Blender: registers the hdMoonray Hydra delegate and exposes it as a render engine.
import json
import os
from pathlib import Path

import bpy

DELEGATE_ID = 'HdMoonrayRendererPlugin'


def _setup_runtime():
    # paths.json is written by the CMake install (dcc/blender/paths.json.in) with this build's absolute paths.
    paths = json.loads((Path(__file__).parent / 'paths.json').read_text())
    # USD loads the delegate with LoadLibraryEx(LOAD_WITH_ALTERED_SEARCH_PATH), so its MoonRay/vcpkg dependencies
    # resolve through PATH.
    os.environ['PATH'] = os.pathsep.join(paths['dll_dirs'] + [os.environ.get('PATH', '')])
    os.environ.setdefault('RDL2_DSO_PATH', paths['rdl2_dso_path'])
    os.environ.setdefault('MOONRAY_CLASS_PATH', paths['class_path'])

    from pxr import Plug
    Plug.Registry().RegisterPlugins([paths['plugin_dir']])


class MoonRaySettings(bpy.types.PropertyGroup):
    # Both map to MoonRay SceneVariables (square roots: 8 pixel samples = 64 samples per pixel).
    pixel_samples: bpy.props.IntProperty(name="Pixel Samples", description="Square root of camera samples per pixel",
                                         default=8, min=1, soft_max=32)
    max_depth: bpy.props.IntProperty(name="Max Depth", description="Maximum ray depth", default=5, min=0, soft_max=32)


class MoonRayHydraRenderEngine(bpy.types.HydraRenderEngine):
    bl_idname = 'HYDRA_MOONRAY'
    bl_label = "MoonRay"
    bl_info = "MoonRay path tracer"

    bl_use_preview = False
    bl_use_gpu_context = False
    # hdMoonray reads UsdPreviewSurface networks; Blender's MaterialX export would need MaterialX shader support.
    bl_use_materialx = False

    bl_delegate_id = DELEGATE_ID

    def get_render_settings(self, engine_type):
        scene = bpy.context.scene
        s = scene.moonray
        result = {
            'moonray:sceneVariable:pixel_samples': s.pixel_samples,
            'moonray:sceneVariable:max_depth': s.max_depth,
            # Shows the world (a dome light) as background, like Cycles; Film > Transparent hides it.
            'moonray:sceneVariable:lights_visible_in_camera': not scene.render.film_transparent,
        }
        if engine_type != 'VIEWPORT':
            # cameraDepth is linear Z like Blender's Z pass; hdMoonray's "depth" is remapped to GL clip space.
            result |= {'aovToken:Combined': "color", 'aovToken:Depth': "cameraDepth"}
        return result

    def update_render_passes(self, scene, render_layer):
        if render_layer.use_pass_combined:
            self.register_pass(scene, render_layer, 'Combined', 4, 'RGBA', 'COLOR')
        if render_layer.use_pass_z:
            self.register_pass(scene, render_layer, 'Depth', 1, 'Z', 'VALUE')


class MOONRAY_RENDER_PT_sampling(bpy.types.Panel):
    bl_label = "Sampling"
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = 'render'
    COMPAT_ENGINES = {MoonRayHydraRenderEngine.bl_idname}

    @classmethod
    def poll(cls, context):
        return context.engine in cls.COMPAT_ENGINES

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        layout.prop(context.scene.moonray, 'pixel_samples')
        layout.prop(context.scene.moonray, 'max_depth')


def _generic_panels():
    # Engine-agnostic built-in panels (output, color management, light basics...) opt in via 'BLENDER_RENDER'.
    return [p for p in bpy.types.Panel.__subclasses__() if 'BLENDER_RENDER' in getattr(p, 'COMPAT_ENGINES', ())]


_classes = (MoonRaySettings, MoonRayHydraRenderEngine, MOONRAY_RENDER_PT_sampling)


def register():
    _setup_runtime()
    for c in _classes:
        bpy.utils.register_class(c)
    bpy.types.Scene.moonray = bpy.props.PointerProperty(type=MoonRaySettings)
    for p in _generic_panels():
        p.COMPAT_ENGINES.add(MoonRayHydraRenderEngine.bl_idname)


def unregister():
    for p in _generic_panels():
        p.COMPAT_ENGINES.discard(MoonRayHydraRenderEngine.bl_idname)
    del bpy.types.Scene.moonray
    for c in reversed(_classes):
        bpy.utils.unregister_class(c)
