# MoonRay for Blender: registers the hdMoonray Hydra delegate and exposes it as a render engine.
import json
import os
from pathlib import Path

import bpy
from bpy.props import EnumProperty, FloatProperty, IntProperty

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
    # Every property is named after the MoonRay SceneVariables attribute it sets (sample counts are square roots).
    sampling_mode: EnumProperty(name="Sampling", items=[('uniform', "Uniform", "Same samples for every pixel"),
                                                        ('adaptive', "Adaptive", "Stop pixels once they are clean")],
                                default='uniform')
    pixel_samples: IntProperty(name="Pixel Samples", description="Square root of camera samples per pixel "
                               "(8 = 64 samples)", default=8, min=1, soft_max=32)
    min_adaptive_samples: IntProperty(name="Min Samples", default=16, min=1, soft_max=1024)
    max_adaptive_samples: IntProperty(name="Max Samples", default=4096, min=1, soft_max=16384)
    target_adaptive_error: FloatProperty(name="Target Error", description="Lower is cleaner and slower",
                                         default=10.0, min=0.0, soft_max=100.0)
    light_samples: IntProperty(name="Light Samples", description="Square root of light samples per hit",
                               default=2, min=0, soft_max=16)
    bsdf_samples: IntProperty(name="BSDF Samples", description="Square root of material samples per hit",
                              default=2, min=0, soft_max=16)
    max_depth: IntProperty(name="Total", description="Maximum ray depth", default=5, min=0, soft_max=32)
    max_diffuse_depth: IntProperty(name="Diffuse", default=2, min=0, soft_max=32)
    max_glossy_depth: IntProperty(name="Glossy", default=2, min=0, soft_max=32)
    max_mirror_depth: IntProperty(name="Mirror", default=3, min=0, soft_max=32)
    sample_clamping_value: FloatProperty(name="Clamping", description="Clamp sample values to cut fireflies "
                                         "(0 disables)", default=10.0, min=0.0, soft_max=100.0)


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
        result = {f'moonray:sceneVariable:{k}': getattr(s, k) for k in MoonRaySettings.__annotations__}
        # Shows the world (a dome light) as background, like Cycles; Film > Transparent hides it.
        result['moonray:sceneVariable:lights_visible_in_camera'] = not scene.render.film_transparent
        if engine_type != 'VIEWPORT':
            # cameraDepth is linear Z like Blender's Z pass; hdMoonray's "depth" is remapped to GL clip space.
            result |= {'aovToken:Combined': "color", 'aovToken:Depth': "cameraDepth"}
        return result

    def update_render_passes(self, scene, render_layer):
        if render_layer.use_pass_combined:
            self.register_pass(scene, render_layer, 'Combined', 4, 'RGBA', 'COLOR')
        if render_layer.use_pass_z:
            self.register_pass(scene, render_layer, 'Depth', 1, 'Z', 'VALUE')


class Panel(bpy.types.Panel):
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = 'render'
    COMPAT_ENGINES = {MoonRayHydraRenderEngine.bl_idname}

    @classmethod
    def poll(cls, context):
        return context.engine in cls.COMPAT_ENGINES

    def setup(self):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        return layout


class MOONRAY_RENDER_PT_sampling(Panel):
    bl_label = "Sampling"

    def draw(self, context):
        layout, s = self.setup(), context.scene.moonray
        layout.prop(s, 'sampling_mode')
        col = layout.column(align=True)
        if s.sampling_mode == 'adaptive':
            col.prop(s, 'min_adaptive_samples')
            col.prop(s, 'max_adaptive_samples')
            col.prop(s, 'target_adaptive_error')
        else:
            col.prop(s, 'pixel_samples')
        col = layout.column(align=True)
        col.prop(s, 'light_samples')
        col.prop(s, 'bsdf_samples')


class MOONRAY_RENDER_PT_light_paths(Panel):
    bl_label = "Light Paths"

    def draw(self, context):
        layout, s = self.setup(), context.scene.moonray
        col = layout.column(align=True, heading="Max Bounces")
        for k in ('max_depth', 'max_diffuse_depth', 'max_glossy_depth', 'max_mirror_depth'):
            col.prop(s, k)
        layout.prop(s, 'sample_clamping_value')


class MOONRAY_RENDER_PT_film(Panel):
    bl_label = "Film"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        self.setup().prop(context.scene.render, 'film_transparent', text="Transparent Background")


class MOONRAY_RENDER_PT_passes(Panel):
    bl_label = "Passes"
    bl_context = 'view_layer'

    def draw(self, context):
        col = self.setup().column(heading="Include", align=True)
        col.prop(context.view_layer, 'use_pass_combined')
        col.prop(context.view_layer, 'use_pass_z')


class MOONRAY_LIGHT_PT_light(Panel):
    bl_label = "Light"
    bl_context = 'data'

    @classmethod
    def poll(cls, context):
        return super().poll(context) and context.light

    def draw(self, context):
        light = context.light
        self.layout.prop(light, 'type', expand=True)
        col = self.setup().column()
        row = col.row(align=True, heading="Temperature")
        row.prop(light, 'use_temperature', text="")
        sub = row.row()
        sub.active = light.use_temperature
        sub.prop(light, 'temperature', text="")
        col.prop(light, 'color', text="Tint" if light.use_temperature else "Color")
        col.prop(light, 'energy')
        col.prop(light, 'exposure')
        col.prop(light, 'normalize')
        col.separator()
        if light.type == 'POINT':
            col.prop(light, 'shadow_soft_size', text="Radius")
        elif light.type == 'SPOT':
            col.prop(light, 'shadow_soft_size', text="Radius")
            sub = col.column(align=True)
            sub.prop(light, 'spot_size', text="Angle", slider=True)
            sub.prop(light, 'spot_blend', slider=True)
            col.prop(light, 'show_cone')
        elif light.type == 'SUN':
            col.prop(light, 'angle')
        elif light.type == 'AREA':
            col.prop(light, 'shape')
            sub = col.column(align=True)
            if light.shape in {'RECTANGLE', 'ELLIPSE'}:
                sub.prop(light, 'size', text="Size X")
                sub.prop(light, 'size_y', text="Y")
            else:
                sub.prop(light, 'size')


# Built-in panels: everything engine-agnostic ('BLENDER_RENDER'), minus what Hydra ignores or our own panels replace,
# plus EEVEE's node-based material and world panels (Blender exports those node trees to Hydra).
_EXCLUDE = {'RENDER_PT_stamp', 'DATA_PT_light', 'DATA_PT_spot', 'NODE_DATA_PT_light', 'DATA_PT_falloff_curve',
            'RENDER_PT_post_processing', 'RENDER_PT_simplify', 'SCENE_PT_audio', 'RENDER_PT_freestyle'}
_INCLUDE_EEVEE = {'EEVEE_MATERIAL_PT_context_material', 'EEVEE_MATERIAL_PT_surface', 'EEVEE_WORLD_PT_surface'}


def _builtin_panels():
    for p in bpy.types.Panel.__subclasses__():
        ce = getattr(p, 'COMPAT_ENGINES', None)
        if ce is not None and (('BLENDER_RENDER' in ce and p.__name__ not in _EXCLUDE) or
                               ('BLENDER_EEVEE' in ce and p.__name__ in _INCLUDE_EEVEE)):
            yield p


_classes = (MoonRaySettings, MoonRayHydraRenderEngine, MOONRAY_RENDER_PT_sampling, MOONRAY_RENDER_PT_light_paths,
            MOONRAY_RENDER_PT_film, MOONRAY_RENDER_PT_passes, MOONRAY_LIGHT_PT_light)


def register():
    _setup_runtime()
    for c in _classes:
        bpy.utils.register_class(c)
    bpy.types.Scene.moonray = bpy.props.PointerProperty(type=MoonRaySettings)
    for p in _builtin_panels():
        p.COMPAT_ENGINES.add(MoonRayHydraRenderEngine.bl_idname)


def unregister():
    for p in _builtin_panels():
        p.COMPAT_ENGINES.discard(MoonRayHydraRenderEngine.bl_idname)
    del bpy.types.Scene.moonray
    for c in reversed(_classes):
        bpy.utils.unregister_class(c)
