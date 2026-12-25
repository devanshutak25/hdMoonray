# Panels and operators for objects, lights, cameras and passes. The Render tab's are in settings.py.
import re
from itertools import groupby, takewhile

import bpy
from bpy.props import (BoolProperty, CollectionProperty, EnumProperty, FloatProperty, FloatVectorProperty, IntProperty,
                       StringProperty)

from . import bake, catalogue, display_filters, objects, passes
from .passes import LIGHTS

ENGINE_ID = 'HYDRA_MOONRAY'
texture_reloads = 0  # raised by "Reload Textures"; hdMoonray reloads when it changes


class Panel(bpy.types.Panel):
    bl_space_type = 'PROPERTIES'
    bl_region_type = 'WINDOW'
    bl_context = 'render'
    COMPAT_ENGINES = {ENGINE_ID}

    @classmethod
    def poll(cls, context):
        return context.engine in cls.COMPAT_ENGINES

    def setup(self):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        return layout


# --- render --------------------------------------------------------------------------------------------------

class MOONRAY_OT_reload_textures(bpy.types.Operator):
    bl_idname = 'moonray.reload_textures'
    bl_label = "Reload Textures"
    bl_description = "Read image files changed on disk again, in the viewport too"

    def execute(self, context):
        global texture_reloads
        texture_reloads += 1
        for image in bpy.data.images:
            if image.source in {'FILE', 'SEQUENCE', 'TILED'} and not image.packed_file:
                image.reload()
        for material in bpy.data.materials:
            material.update_tag()
        return {'FINISHED'}


# --- view layer ----------------------------------------------------------------------------------------------

class MoonRayAOV(bpy.types.PropertyGroup):
    name: StringProperty(name="Name", default="AOV", description="Render pass name")
    kind: EnumProperty(name="Type", default='lpe', description="Where the pass gets its values", items=[
        ('lpe', "Light Path", "Light path expression (OSL syntax), e.g. C<RD>L or CG[<L.>O]"),
        ('shader', "Material", "Material AOV, e.g. albedo, D.color, R.albedo, emission"),
        ('primvars', "Primvar", "Primitive attribute (geometry primvar) by name, as color"),
        ('state', "State Variable", "Shading state: position, normals, UVs, derivatives, depth, motion"),
        ('visibility', "Light Visibility", "How much of the light reaches the surface, 0 (in shadow) to 1, "
                                           "for the light paths of an expression, e.g. C<R[DG]>[LO]")])
    expression: StringProperty(name="Expression", description="The light path expression, material AOV or primvar name")
    state_variable: EnumProperty(name="Variable", description="The shading state to write", items=[
        (k, k, f"{v} channel(s)") for k, v in passes.STATE_VARIABLES.items()])


class MOONRAY_RENDER_PT_passes(Panel):
    bl_label = "Passes"
    bl_context = 'view_layer'

    def draw(self, context):
        layout, layer = self.setup(), context.view_layer
        for heading, group in groupby(passes.BUILTIN_PASSES, key=lambda p: p[-1]):
            col = layout.column(heading=heading, align=True)
            for flag, *_ in group:
                col.prop(layer, flag)


class MOONRAY_RENDER_PT_cryptomatte(Panel):
    bl_label = "Cryptomatte"
    bl_parent_id = 'MOONRAY_RENDER_PT_passes'
    bl_context = 'view_layer'
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout, layer = self.setup(), context.view_layer
        col = layout.column(heading="Include", align=True)
        for flag, name in passes.CRYPTO_TYPES:
            col.prop(layer, flag, text=name.removeprefix('Crypto'))
        kind = passes.crypto_type(layer)
        if sum(getattr(layer, flag) for flag, _ in passes.CRYPTO_TYPES) > 1:
            layout.label(text=f"MoonRay renders one type: {kind.removeprefix('Crypto')}", icon='INFO')
        col = layout.column()
        col.active = kind is not None
        col.prop(layer, 'pass_cryptomatte_depth', text="Levels")
        col.prop(context.scene.moonray, 'cryptomatte_multi_presence')
        col.prop(layer, 'moonray_crypto_data')


class MOONRAY_RENDER_PT_override(Panel):
    bl_label = "Override"
    bl_context = 'view_layer'
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        self.setup().prop(context.view_layer, 'material_override')


class MOONRAY_UL_aovs(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname):
        row = layout.row(align=True)
        row.prop(item, 'name', text="", emboss=False)
        row.label(text=item.bl_rna.properties['kind'].enum_items[item.kind].name)


class MOONRAY_OT_aov_add(bpy.types.Operator):
    bl_idname = 'moonray.aov_add'
    bl_label = "Add AOV"
    bl_description = "Add a render pass with an expression, material AOV, primvar or state variable of MoonRay"
    bl_options = {'UNDO'}

    def execute(self, context):
        layer = context.view_layer
        layer.moonray_aovs.add().name = f"AOV{len(layer.moonray_aovs)}"
        layer.moonray_aov_index = len(layer.moonray_aovs) - 1
        return {'FINISHED'}


class MOONRAY_OT_aov_remove(bpy.types.Operator):
    bl_idname = 'moonray.aov_remove'
    bl_label = "Remove AOV"
    bl_description = "Remove the selected render pass"
    bl_options = {'UNDO'}

    def execute(self, context):
        layer = context.view_layer
        if layer.moonray_aovs:
            layer.moonray_aovs.remove(layer.moonray_aov_index)
            layer.moonray_aov_index = max(0, min(layer.moonray_aov_index, len(layer.moonray_aovs) - 1))
        return {'FINISHED'}


class MOONRAY_RENDER_PT_aovs(Panel):
    bl_label = "MoonRay AOVs"
    bl_parent_id = 'MOONRAY_RENDER_PT_passes'
    bl_context = 'view_layer'
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout, layer = self.layout, context.view_layer
        row = layout.row()
        row.template_list('MOONRAY_UL_aovs', "", layer, 'moonray_aovs', layer, 'moonray_aov_index', rows=3)
        col = row.column(align=True)
        col.operator('moonray.aov_add', icon='ADD', text="")
        col.operator('moonray.aov_remove', icon='REMOVE', text="")
        col.operator_menu_enum('moonray.aov_preset', 'preset', icon='PRESET', text="")
        if 0 <= layer.moonray_aov_index < len(layer.moonray_aovs):
            aov = layer.moonray_aovs[layer.moonray_aov_index]
            col = self.setup().column()
            col.prop(aov, 'kind')
            col.prop(aov, 'state_variable' if aov.kind == 'state' else 'expression')


def _filter_inputs(self, context, text):
    layer = context.view_layer
    above = [f.name for f, spec, _ in takewhile(lambda r: r[0] != self, passes.filters(layer)) if spec]
    return above + list(passes.filter_sources(layer))


def _filter_prop(a):
    kw = dict(name=catalogue.nice(a['label']), description=a['comment'])
    if 'socket' in a:
        return StringProperty(default=display_filters.INPUTS.get(a['name'], ""), search=_filter_inputs, **kw)
    kw['default'] = catalogue.default(a)
    if 'enum' in a:
        return EnumProperty(items=[(k, name, "") for k, name in catalogue.enum_items(a)], **kw)
    if a['type'] in catalogue.ARRAY_TYPES or a['type'] == 'String':
        return StringProperty(subtype='FILE_PATH' if a.get('filename') else 'NONE', **kw)
    if a['type'] == 'Rgb':
        return FloatVectorProperty(size=3, subtype='COLOR', soft_min=0.0, soft_max=1.0, **kw)
    if a['type'] == 'Bool':
        return BoolProperty(**kw)
    kw.update({k: a[k] for k in ('min', 'max') if k in a})
    return IntProperty(**kw) if a['type'] == 'Int' else FloatProperty(precision=3, **kw)


# One group with every class's attributes: a filter keeps them when its type changes.
MoonRayDisplayFilter = type('MoonRayDisplayFilter', (bpy.types.PropertyGroup,), {'__annotations__': {
    'name': StringProperty(name="Name", description="Render pass name"),
    'type': EnumProperty(name="Type", description="What the filter does to the image",
                         items=[(cls, label, "") for cls, label in display_filters.LABELS.items()]),
    **{display_filters.prop(cls, n): _filter_prop(a)
       for cls, attrs in display_filters.FILTERS.items() for n, a in attrs.items()}}})


class MOONRAY_UL_display_filters(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname):
        row = layout.row(align=True)
        row.prop(item, 'name', text="", emboss=False)
        row.label(text=display_filters.LABELS[item.type])


class MOONRAY_OT_display_filter_add(bpy.types.Operator):
    bl_idname = 'moonray.display_filter_add'
    bl_label = "Add Display Filter"
    bl_description = "Add a filter of the finished image, rendered into a pass of its own"
    bl_options = {'UNDO'}
    type: EnumProperty(name="Type", items=[(cls, label, "") for cls, label in display_filters.LABELS.items()])

    def execute(self, context):
        layer = context.view_layer
        taken = {*passes.filter_sources(layer), *(f.name for f in layer.moonray_filters)}
        f = layer.moonray_filters.add()
        f.type, name, n = self.type, display_filters.LABELS[self.type], 1
        f.name = name
        while f.name in taken:
            n += 1
            f.name = f'{name} {n}'
        layer.moonray_filter_index = len(layer.moonray_filters) - 1
        return {'FINISHED'}


class MOONRAY_OT_display_filter_remove(bpy.types.Operator):
    bl_idname = 'moonray.display_filter_remove'
    bl_label = "Remove Display Filter"
    bl_description = "Remove the selected display filter"
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, context):
        return len(context.view_layer.moonray_filters) > 0

    def execute(self, context):
        layer = context.view_layer
        layer.moonray_filters.remove(layer.moonray_filter_index)
        layer.moonray_filter_index = max(0, min(layer.moonray_filter_index, len(layer.moonray_filters) - 1))
        return {'FINISHED'}


class MOONRAY_OT_display_filter_move(bpy.types.Operator):
    bl_idname = 'moonray.display_filter_move'
    bl_label = "Move Display Filter"
    bl_description = "A filter can take the results of those above it"
    bl_options = {'UNDO'}
    step: IntProperty(options={'HIDDEN'})

    def execute(self, context):
        layer = context.view_layer
        to = layer.moonray_filter_index + self.step
        if 0 <= to < len(layer.moonray_filters):
            layer.moonray_filters.move(layer.moonray_filter_index, to)
            layer.moonray_filter_index = to
        return {'FINISHED'}


class MOONRAY_RENDER_PT_display_filters(Panel):
    bl_label = "Display Filters"
    bl_parent_id = 'MOONRAY_RENDER_PT_passes'
    bl_context = 'view_layer'
    bl_options = {'DEFAULT_CLOSED'}

    def draw_header(self, context):
        self.layout.prop(context.view_layer, 'moonray_use_filters', text="")

    def draw(self, context):
        layout, layer = self.layout, context.view_layer
        layout.active = layer.moonray_use_filters
        row = layout.row()
        row.template_list('MOONRAY_UL_display_filters', "", layer, 'moonray_filters', layer, 'moonray_filter_index',
                          rows=4)
        col = row.column(align=True)
        col.operator_menu_enum('moonray.display_filter_add', 'type', icon='ADD', text="")
        col.operator('moonray.display_filter_remove', icon='REMOVE', text="")
        col.operator('moonray.display_filter_move', icon='TRIA_UP', text="").step = -1
        col.operator('moonray.display_filter_move', icon='TRIA_DOWN', text="").step = 1
        if 0 <= layer.moonray_filter_index < len(layer.moonray_filters):
            f, _, problem = passes.filters(layer)[layer.moonray_filter_index]
            col = self.setup().column()
            col.prop(f, 'type')
            if problem:
                col.label(text=problem, icon='ERROR')
            for n in display_filters.FILTERS[f.type]:
                sub = col.column()
                sub.active = display_filters.enabled(f, n)
                sub.prop(f, display_filters.prop(f.type, n))


class MOONRAY_RENDER_PT_lightgroups(Panel):
    bl_label = "Light Groups"
    bl_parent_id = 'MOONRAY_RENDER_PT_passes'
    bl_context = 'view_layer'
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layer, row = context.view_layer, self.layout.row()
        row.template_list('UI_UL_list', 'lightgroups', layer, 'lightgroups', layer, 'active_lightgroup_index', rows=3)
        col = row.column(align=True)
        col.operator('scene.view_layer_add_lightgroup', icon='ADD', text="")
        col.operator('scene.view_layer_remove_lightgroup', icon='REMOVE', text="")
        self.layout.operator('moonray.lightgroup_per_light')


# Ready-made AOVs: name, kind, expression or state variable.
AOV_PRESETS = {
    'ALBEDO': ("Albedo", 'shader', 'albedo'), 'ROUGHNESS': ("Roughness", 'shader', 'roughness'),
    'SHADING_NORMAL': ("Shading Normal", 'shader', 'normal'), 'EMISSION': ("Material Emission", 'shader', 'emission'),
    'DIRECT': ("Direct Light", 'lpe', 'C<..>' + LIGHTS), 'INDIRECT': ("Indirect Light", 'lpe', 'C<..>.+' + LIGHTS),
    'CAUSTICS': ("Caustics", 'lpe', 'C<RD><.[GS]>+' + LIGHTS), 'MOTION': ("Motion Vector", 'state', 'motionvec'),
    'WORLD_POSITION': ("World Position", 'state', 'Wp'),
    'LIGHT_VISIBILITY': ("Light Visibility", 'visibility', 'C[<T.><RS>]*[<R[DG]><TD>][LO]')}  # MoonRay's default


class MOONRAY_OT_aov_preset(bpy.types.Operator):
    bl_idname = 'moonray.aov_preset'
    bl_label = "Add AOV Preset"
    bl_description = "Add a ready-made render pass"
    bl_options = {'UNDO'}
    preset: EnumProperty(name="Preset", items=[(k, v[0], v[2]) for k, v in AOV_PRESETS.items()])

    def execute(self, context):
        layer = context.view_layer
        name, kind, value = AOV_PRESETS[self.preset]
        aov = layer.moonray_aovs.add()
        aov.name, aov.kind = name, kind
        setattr(aov, 'state_variable' if kind == 'state' else 'expression', value)
        layer.moonray_aov_index = len(layer.moonray_aovs) - 1
        return {'FINISHED'}


class MOONRAY_OT_lightgroup_per_light(bpy.types.Operator):
    bl_idname = 'moonray.lightgroup_per_light'
    bl_label = "Light Group per Light"
    bl_description = "Give every light without a light group its own, named after it"
    bl_options = {'REGISTER', 'UNDO'}

    def execute(self, context):
        layer, added = context.view_layer, 0
        for ob in layer.objects:
            if ob.type == 'LIGHT' and not ob.lightgroup:
                name = re.sub(r'[^\w ]', '_', ob.name)  # "." separates layer, pass and channel names
                if name not in layer.lightgroups:
                    layer.lightgroups.add(name=name)
                ob.lightgroup = name
                added += 1
        self.report({'INFO'}, f"{added} light(s) got a light group")
        return {'FINISHED'}


def _lightgroup_panel(context_name, data):
    def draw(self, context):
        self.setup().prop_search(getattr(context, data), 'lightgroup', context.view_layer, 'lightgroups',
                                 text="Light Group")

    return type(f'MOONRAY_{context_name.upper()}_PT_lightgroup', (Panel,), {
        'bl_label': "Light Group", 'bl_context': context_name, 'bl_options': {'DEFAULT_CLOSED'}, 'draw': draw,
        'poll': classmethod(lambda cls, context: Panel.poll.__func__(cls, context) and getattr(context, data))})


# --- lights --------------------------------------------------------------------------------------------------

class _LightPanel(Panel):
    bl_context = 'data'

    @classmethod
    def poll(cls, context):
        return super().poll(context) and context.light


class MOONRAY_LIGHT_PT_light(_LightPanel):
    bl_label = "Light"

    def draw(self, context):
        light = context.light
        self.layout.prop(light, 'type', expand=True)
        portal = objects.is_portal(light)
        layout = self.setup()
        col = layout.column()
        col.active = not portal  # a portal passes the world's light on unchanged
        row = col.row(align=True, heading="Temperature")
        row.prop(light, 'use_temperature', text="")
        sub = row.row()
        sub.active = light.use_temperature
        sub.prop(light, 'temperature', text="")
        col.prop(light, 'color', text="Tint" if light.use_temperature else "Color")
        col.prop(light, 'energy')
        col.prop(light, 'exposure')
        col.prop(light, 'normalize')
        sub = col.column(align=True)  # Blender's own panel for these is EEVEE's
        sub.prop(light, 'diffuse_factor', text="Influence Diffuse")
        sub.prop(light, 'specular_factor', text="Glossy")
        if light.type != 'SUN':
            col.template_ID(light.moonray, 'texture', open='image.open', text="Texture")
        col = layout.column()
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
            col.prop(light.moonray, 'portal')
            sub = col.column()
            sub.active = not portal
            if light.shape in {'SQUARE', 'RECTANGLE'}:
                sub.prop(light, 'spread')
            sub.prop(light.moonray, 'two_sided')


class MOONRAY_LIGHT_PT_shadow(_LightPanel):
    bl_label = "Shadow"

    def draw_header(self, context):
        self.layout.prop(context.light, 'use_shadow', text="")

    def draw(self, context):
        col, s = self.setup().column(), context.light.moonray
        col.active = context.light.use_shadow
        col.prop(s, 'min_shadow_distance')
        col.prop(s, 'max_shadow_distance')
        if context.light.type != 'SUN':
            sub = col.column()
            # Measured from the world, not from the portal.
            sub.active = not objects.is_portal(context.light)
            sub.prop(s, 'clear_radius')
            sub.prop(s, 'clear_radius_falloff')
            if s.clear_radius_falloff:
                sub.prop(s, 'clear_radius_interpolation')
        col.prop(s, 'ray_termination')


class MOONRAY_UL_light_filters(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname):
        row = layout.row(align=True)
        row.prop(item, 'enabled', text="")
        row.prop(item, 'name', text="", emboss=False)
        row.label(text=item.bl_rna.properties['type'].enum_items[item.type].name)


class MOONRAY_OT_light_filter_add(bpy.types.Operator):
    bl_idname = 'moonray.light_filter_add'
    bl_label = "Add Light Filter"
    bl_description = "Add a filter that shapes, dims or tints this light"
    bl_options = {'UNDO'}
    type: EnumProperty(name="Type", items=objects.FILTER_TYPES)

    @classmethod
    def poll(cls, context):
        return getattr(context, 'light', None) is not None

    def execute(self, context):
        s = context.light.moonray
        f = s.filters.add()
        f.type = self.type
        f.name = f.bl_rna.properties['type'].enum_items[f.type].name
        s.filter_index = len(s.filters) - 1
        return {'FINISHED'}


class MOONRAY_OT_light_filter_remove(bpy.types.Operator):
    bl_idname = 'moonray.light_filter_remove'
    bl_label = "Remove Light Filter"
    bl_description = "Remove the selected light filter"
    bl_options = {'UNDO'}

    @classmethod
    def poll(cls, context):
        return getattr(context, 'light', None) is not None and len(context.light.moonray.filters) > 0

    def execute(self, context):
        s = context.light.moonray
        s.filters.remove(s.filter_index)
        context.light.update_tag()  # removing doesn't
        s.filter_index = max(0, min(s.filter_index, len(s.filters) - 1))
        return {'FINISHED'}


class MOONRAY_LIGHT_PT_filters(_LightPanel):
    bl_label = "Light Filters"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        s, row = context.light.moonray, self.layout.row()
        row.template_list('MOONRAY_UL_light_filters', "", s, 'filters', s, 'filter_index', rows=3)
        col = row.column(align=True)
        col.operator_menu_enum('moonray.light_filter_add', 'type', icon='ADD', text="")
        col.operator('moonray.light_filter_remove', icon='REMOVE', text="")
        if 0 <= s.filter_index < len(s.filters):
            f, col = s.filters[s.filter_index], self.setup().column()
            col.prop(f, 'type')
            if f.type == 'BLOCKER' and not f.target:
                col.label(text="Pick an object to place it", icon='INFO')
            elif f.type == 'GOBO' and not f.image:
                col.label(text="Pick an image to project", icon='INFO')
            volume = f.type == 'VOLUME' and f.target and f.target.type == 'VOLUME'
            if f.type == 'VOLUME' and not volume and not f.vdb_file:
                col.label(text="Pick a volume object or a file", icon='INFO')
            for field in objects.FILTER_FIELDS[f.type]:
                if field == 'image':
                    col.template_ID(f, 'image', open='image.open')
                elif field == 'vdb_file' and volume:
                    continue  # the object's own
                elif field != 'angle' or context.light.type != 'SPOT':
                    col.prop(f, field)


# --- objects -------------------------------------------------------------------------------------------------

class MOONRAY_OBJECT_PT_visibility(Panel):
    bl_label = "Ray Visibility"
    bl_context = 'object'
    bl_options = {'DEFAULT_CLOSED'}

    @classmethod
    def poll(cls, context):
        ob = context.object
        return super().poll(context) and ob and (ob.type in objects.GEOMETRY_TYPES or ob.type == 'LIGHT')

    def draw(self, context):
        col, ob = self.setup().column(), context.object
        for name in ('camera', 'diffuse', 'glossy', 'transmission', 'volume_scatter', 'shadow'):
            if ob.type != 'LIGHT' or name not in ('volume_scatter', 'shadow'):
                # Its RNA icon would draw visible_camera as a button.
                col.prop(ob, f'visible_{name}', text=name.replace('_', ' ').title(), icon='NONE', toggle=False)


class _GeometryPanel(Panel):
    bl_context = 'object'
    bl_options = {'DEFAULT_CLOSED'}

    @classmethod
    def poll(cls, context):
        return super().poll(context) and context.object and context.object.type in objects.GEOMETRY_TYPES


class MOONRAY_OBJECT_PT_subdivision(_GeometryPanel):
    bl_label = "Subdivision"

    @classmethod
    def poll(cls, context):
        return super().poll(context) and context.object.type in objects.MESH_TYPES

    def draw(self, context):
        col, s = self.setup().column(), context.object.moonray
        col.prop(s, 'subdivision', text="Type")
        sub = col.column()
        sub.active = s.subdivision != 'NONE'
        sub.prop(s, 'subdivision_resolution')
        sub.prop(s, 'adaptive_error')


class MOONRAY_OBJECT_PT_curves(_GeometryPanel):
    bl_label = "Curves"

    @classmethod
    def poll(cls, context):
        return super().poll(context) and (context.object.type == 'CURVES' or len(context.object.particle_systems))

    def draw(self, context):
        col, s = self.setup().column(), context.object.moonray
        col.prop(s, 'curve_shape', text="Shape")
        col.prop(s, 'curve_tessellation', text="Subdivisions")


class MOONRAY_OBJECT_PT_motion_blur(_GeometryPanel):
    bl_label = "Motion Blur"

    def draw_header(self, context):
        self.layout.prop(context.object.moonray, 'motion_blur', text="")

    def draw(self, context):
        if not context.scene.render.use_motion_blur:
            self.layout.label(text="Off for the whole scene (Render > Motion Blur)", icon='INFO')
        ob, s = context.object, context.object.moonray
        if ob.type == 'VOLUME':
            return
        col = self.setup().column()
        col.active = s.motion_blur and context.scene.render.use_motion_blur
        col.prop(s, 'motion_path')
        if s.motion_path == 'CURVED' or s.velocity_blur:
            col.prop(s, 'motion_samples')
        if ob.type in ('MESH', 'CURVES'):
            col.prop(s, 'velocity_blur')
            sub = col.column()
            sub.active = s.velocity_blur
            sub.prop(s, 'velocity_scale')
            sub.prop(s, 'velocity_whole_frames')
        col.prop(s, 'blur_regions')


class MOONRAY_OBJECT_PT_blur_region(Panel):
    bl_label = "Motion Blur Region"
    bl_context = 'object'
    bl_options = {'DEFAULT_CLOSED'}

    @classmethod
    def poll(cls, context):
        return super().poll(context) and context.object and context.object.type == 'EMPTY'

    def draw(self, context):
        col, s = self.setup().column(), context.object.moonray
        col.label(text="For objects with this empty in their Blur Regions")
        col.prop(s, 'region_strength')
        col.prop(s, 'region_softness')


class MOONRAY_OBJECT_PT_shadow_receiving(_GeometryPanel):
    bl_label = "Shadow Receiving"
    bl_parent_id = 'OBJECT_PT_shading'  # next to Light and Shadow Linking

    def draw(self, context):
        self.setup().prop(context.object.moonray, 'ignore_shadows_from')


class MOONRAY_OBJECT_PT_offsets(_GeometryPanel):
    bl_label = "Ray Offsets"

    def draw(self, context):
        col, s = self.setup().column(align=True), context.object.moonray
        col.prop(s, 'ray_epsilon')
        col.prop(s, 'shadow_ray_epsilon')


# --- camera --------------------------------------------------------------------------------------------------

class _CameraPanel(Panel):
    bl_context = 'data'

    @classmethod
    def poll(cls, context):
        return super().poll(context) and context.camera


class MOONRAY_CAMERA_PT_panorama(_CameraPanel):
    """Blender's Lens panel shows panorama settings for its own engines only."""
    bl_label = "Panorama"
    bl_parent_id = 'DATA_PT_lens'

    @classmethod
    def poll(cls, context):
        return super().poll(context) and context.camera.type == 'PANO'

    def draw(self, context):
        col, cam = self.setup().column(), context.camera
        t = cam.panorama_type
        col.prop(cam, 'panorama_type')
        if t == 'EQUIRECTANGULAR':
            for a in ('latitude', 'longitude'):
                sub = col.column(align=True)
                sub.prop(cam, f'{a}_min', text=f"{a.title()} Min")
                sub.prop(cam, f'{a}_max', text="Max")
        elif t == 'FISHEYE_EQUIDISTANT':
            col.prop(cam, 'fisheye_fov')
        elif t == 'FISHEYE_EQUISOLID':
            col.prop(cam, 'fisheye_lens', text="Lens")
        else:
            col.label(text="Not supported by MoonRay: renders as perspective", icon='ERROR')


class MOONRAY_CAMERA_PT_aperture(_CameraPanel):
    bl_label = "Aperture"
    bl_parent_id = 'DATA_PT_camera_dof'

    def draw(self, context):
        col, dof = self.setup().column(), context.camera.dof
        col.active = dof.use_dof
        col.prop(dof, 'aperture_fstop')
        sub = col.column()
        sub.active = context.camera.moonray.bokeh_image is None
        sub.prop(dof, 'aperture_blades')
        sub.prop(dof, 'aperture_rotation')
        col.template_ID(context.camera.moonray, 'bokeh_image', open='image.open', text="Bokeh Image")


class MOONRAY_CAMERA_PT_stereo(_CameraPanel):
    bl_label = "Stereo"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        layout, cam = self.setup(), context.camera
        if context.scene.render.use_multiview:
            # Blender's Hydra engine renders once, from the scene's camera, for all views.
            layout.label(text="Stereoscopy gives the same image for all views", icon='ERROR')
            layout.label(text="Render each eye on its own instead")
        col = layout.column()
        if cam.type == 'ORTHO' or (cam.type == 'PANO' and cam.panorama_type != 'EQUIRECTANGULAR'):
            col.active = False
            col.label(text="Only for perspective and equirectangular cameras")
        col.row().prop(cam.moonray, 'stereo_eye', expand=True)
        sub = col.column()
        sub.active = cam.moonray.stereo_eye != 'CENTER'
        sub.prop(cam.stereo, 'interocular_distance')
        sub.prop(cam.stereo, 'convergence_distance')


class MOONRAY_CAMERA_PT_medium(_CameraPanel):
    bl_label = "Medium"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        col, s = self.setup().column(), context.camera.moonray
        col.prop(s, 'medium')
        sub = col.column()
        sub.active = s.medium is not None
        sub.prop(s, 'medium_partly')


class MOONRAY_CAMERA_PT_sampling(_CameraPanel):
    bl_label = "Sampling"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        col = self.setup().column()
        col.active = context.scene.moonray.sampling_mode == 'uniform'
        col.template_ID(context.camera.moonray, 'sample_map', open='image.open', text="Sample Map")
        if not col.active:
            col.label(text="Needs uniform sampling (Render tab)")


# Properties of view layers.
VIEW_LAYER = {
    'moonray_aovs': CollectionProperty(type=MoonRayAOV), 'moonray_aov_index': IntProperty(),
    'moonray_filters': CollectionProperty(type=MoonRayDisplayFilter), 'moonray_filter_index': IntProperty(),
    'moonray_use_filters': BoolProperty(name="Display Filters", default=True,
                                        description="Render the display filters, each into a pass of its own"),
    'moonray_crypto_data': EnumProperty(
        name="Data", options={'ENUM_FLAG'}, items=[(d[0], d[1], d[-1]) for d in passes.CRYPTO_DATA],
        description="More passes for every level of the cryptomatte: what is where that object or material is seen")}

CLASSES = (MoonRayAOV, MoonRayDisplayFilter,
           MOONRAY_RENDER_PT_passes, MOONRAY_UL_aovs, MOONRAY_OT_aov_add, MOONRAY_OT_aov_remove,
           MOONRAY_RENDER_PT_cryptomatte, MOONRAY_RENDER_PT_lightgroups, MOONRAY_RENDER_PT_aovs,
           MOONRAY_UL_display_filters, MOONRAY_OT_display_filter_add, MOONRAY_OT_display_filter_remove,
           MOONRAY_OT_display_filter_move, MOONRAY_RENDER_PT_display_filters,
           MOONRAY_RENDER_PT_override, MOONRAY_LIGHT_PT_light,
           MOONRAY_OT_reload_textures, bake.MOONRAY_OT_bake, MOONRAY_OT_aov_preset, MOONRAY_OT_lightgroup_per_light,
           MOONRAY_LIGHT_PT_shadow, MOONRAY_UL_light_filters, MOONRAY_OT_light_filter_add,
           MOONRAY_OT_light_filter_remove, MOONRAY_LIGHT_PT_filters, MOONRAY_OBJECT_PT_visibility,
           MOONRAY_OBJECT_PT_subdivision, MOONRAY_OBJECT_PT_curves, MOONRAY_OBJECT_PT_motion_blur,
           MOONRAY_OBJECT_PT_blur_region,
           MOONRAY_OBJECT_PT_shadow_receiving, MOONRAY_OBJECT_PT_offsets, MOONRAY_CAMERA_PT_panorama,
           MOONRAY_CAMERA_PT_aperture, MOONRAY_CAMERA_PT_stereo, MOONRAY_CAMERA_PT_medium,
           MOONRAY_CAMERA_PT_sampling,
           _lightgroup_panel('object', 'object'), _lightgroup_panel('world', 'world'))
