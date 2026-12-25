"""What MoonRay's LOPs do when they cook (otls/*.hda, whose parameters scripts/gen_houdini_ui.py writes). A parameter with
the tag moonray::attribute goes to that USD attribute as it is; the functions below do the rest."""
import math
from typing import NamedTuple


class Aov(NamedTuple):
    group: str
    name: str    # of the render var and of the channels in the image
    label: str
    source: str
    type: str    # raw or lpe
    format: str  # husk's
    help: str


# Expressions and material AOVs are those of Blender's passes (dcc/blender/moonray_hydra/passes.py), names Karma's.
_LIGHTS = '[<L.>O]'  # end of a light path: any light or emissive surface
AOVS = [
    Aov('Data', 'depth', "Depth", 'cameraDepth', 'raw', 'float', "Distance from the camera along its view, infinite where nothing is."),
    Aov('Data', 'P', "Position", 'Wp', 'raw', 'point3f', "Position in world space."),
    Aov('Data', 'N', "Normal", 'N', 'raw', 'normal3f', "Shading normal, in the space of the frame's camera."),
    Aov('Data', 'st', "UV", 'St', 'raw', 'float2', "Texture coordinates."),
    Aov('Data', 'motionvector', "Motion Vector", 'motionvec', 'raw', 'float2', "Motion on the image, in pixels."),
    Aov('Data', 'rendertime', "Render Time", 'heat_map', 'raw', 'float', "Time spent on each pixel."),
    Aov('Diffuse', 'directdiffuse', "Direct", f'C<RD>{_LIGHTS}', 'lpe', 'color3h', "Light from lights on diffuse surfaces."),
    Aov('Diffuse', 'indirectdiffuse', "Indirect", f'C<RD>.+{_LIGHTS}', 'lpe', 'color3h',
        "Light from other objects on diffuse surfaces."),
    Aov('Diffuse', 'diffusealbedo', "Albedo", 'shader:D.albedo', 'raw', 'color3h', "Diffuse color without light."),
    Aov('Glossy', 'directglossy', "Direct", f'C<R[GS]>{_LIGHTS}', 'lpe', 'color3h', "Lights in reflections."),
    Aov('Glossy', 'indirectglossy', "Indirect", f'C<R[GS]>.+{_LIGHTS}', 'lpe', 'color3h', "Other objects in reflections."),
    Aov('Glossy', 'glossyalbedo', "Albedo", 'shader:G.albedo', 'raw', 'color3h', "Reflection color without light."),
    Aov('Transmission', 'directtransmission', "Direct", f'C<T.>{_LIGHTS}', 'lpe', 'color3h', "Lights through surfaces."),
    Aov('Transmission', 'indirecttransmission', "Indirect", f'C<T.>.+{_LIGHTS}', 'lpe', 'color3h',
        "Other objects through surfaces."),
    Aov('Transmission', 'transmissionalbedo', "Albedo", 'shader:T.albedo', 'raw', 'color3h',
        "Transmission color without light."),
    Aov('Emission', 'emission', "Emission", 'CO', 'lpe', 'color3h', "Glowing surfaces that the camera sees."),
    Aov('Emission', 'environment', "Lights and Background", 'C<L.>', 'lpe', 'color3h',
        "Lights and dome lights that the camera sees."),
]
FORMATS = [  # husk's format, label, dataType
    ('color3h', "Color, 16-bit", 'color3f'), ('color3f', "Color, 32-bit", 'color3f'), ('float3', "Vector", 'float3'),
    ('float2', "Vector 2", 'float2'), ('float', "Float", 'float'), ('int', "Integer", 'int')]
PLACED = ('BarnDoorLightFilter', 'CookieLightFilter_v2', 'RodLightFilter', 'VdbLightFilter')  # filters with a transform


def camera_menu(node):
    from pxr import UsdGeom
    source = node.input(0)
    stage = source.stage() if source else None
    paths = [str(p.GetPath()) for p in stage.Traverse() if p.IsA(UsdGeom.Camera)] if stage else []
    return [text for path in paths for text in (path, path)]


class _Author:
    """Writes attributes; those of parameters that change over time as a sample at the current frame."""

    def __init__(self, node, prim):
        self.node, self.prim = node, prim

    def set(self, name, usd, value, animated=False, custom=True):
        import hou
        from pxr import Sdf, Usd
        attribute = self.prim.CreateAttribute(name, getattr(Sdf.ValueTypeNames, usd[0].upper() + usd[1:]), custom)
        attribute.Clear()  # samples of a node before this one would win over a value without a time
        attribute.Set(value, Usd.TimeCode(hou.frame()) if animated else Usd.TimeCode.Default())

    def parm(self, name, attribute, usd, custom=True, convert=lambda v: v):
        parms = self.node.parmTuple(name)
        self.set(attribute, usd, convert(_value(parms, usd)), any(p.isTimeDependent() for p in parms), custom)

    def tagged(self, wanted=lambda name: True):
        for parms in self.node.parmTuples():
            attribute = parms.parmTemplate().tags().get('moonray::attribute')
            if attribute and wanted(parms.name()):
                self.parm(parms.name(), attribute, parms.parmTemplate().tags()['usdvaluetype'])


def _value(parms, usd):
    from pxr import Gf, Sdf
    value = parms.eval()
    if len(value) == 1:
        return bool(value[0]) if usd == 'bool' else Sdf.AssetPath(value[0]) if usd == 'asset' else value[0]
    return {'int2': Gf.Vec2i, 'float2': Gf.Vec2f}.get(usd, Gf.Vec3f)(*value)


def _prim_path(node):
    """The Primitive Path. Raises an error if a prim can't be there."""
    import hou
    from pxr import Sdf
    text = node.evalParm('primpath').strip()
    if not Sdf.Path.IsValidPathString(text) or not Sdf.Path(text).IsAbsolutePath() or not Sdf.Path(text).IsPrimPath():
        raise hou.NodeError(f'Primitive Path "{text}" is not the full path of a primitive, like /Render/main')
    return text


def _define(stage, path, kind):
    """A new prim, instead of one that another node has made there"""
    import hou
    old = stage.GetPrimAtPath(path)
    if old and old.GetTypeName() not in ('', kind):
        raise hou.NodeError(f'{path} is taken by a {old.GetTypeName()}')
    if old and old.GetTypeName():
        stage.RemovePrim(path)
    return stage.DefinePrim(path, kind)


def _unique(name, used):
    """A name for a prim, that isn't in used"""
    from pxr import Tf
    name = Tf.MakeValidIdentifier(name)
    unique = next(n for n in (name, *(f'{name}_{i}' for i in range(2, len(used) + 3))) if n not in used)
    used.add(unique)
    return unique


def _render_var(stage, path, name, source, source_type, usd_format, data_type, parameters=()):
    """parameters: (RenderOutput attribute, USD type, value)"""
    from pxr import Sdf, UsdRender
    var = UsdRender.Var(_define(stage, path, 'RenderVar'))
    var.CreateDataTypeAttr(data_type)
    var.CreateSourceNameAttr(source)
    var.CreateSourceTypeAttr(source_type)
    prim, types = var.GetPrim(), Sdf.ValueTypeNames
    prim.CreateAttribute('driver:parameters:aov:husk:name', types.String).Set(name)
    prim.CreateAttribute('driver:parameters:aov:husk:format', types.Token).Set(usd_format)
    for attribute, usd, value in parameters:
        prim.CreateAttribute(f'parameters:moonray:{attribute}', getattr(types, usd)).Set(value)
    return path


def _light_groups(stage):
    """Names of the light groups of the lights, as hdMoonray reads them: MoonRay's label, or Karma's tag."""
    names = set()
    for prim in stage.Traverse():
        if prim.HasAttribute('inputs:intensity'):  # lights of all kinds, also meshes that are lights
            for attribute in ('moonray:label', 'karma:light:lpetag'):
                label = prim.GetAttribute(attribute).Get() if prim.HasAttribute(attribute) else None
                if label:
                    names.add(str(label))
                    break
    return names


def _vars(node):
    """(name, source, source type, format, data type, parameters) of every image but the beauty"""
    data_types = {f: d for f, _, d in FORMATS}
    for a in AOVS:
        if node.evalParm(f'aov_{a.name}'):
            yield a.name, a.source, a.type, a.format, data_types.get(a.format, a.format), []
    if node.evalParm('light_groups'):
        for group in sorted(_light_groups(node.editableStage()) | set(node.evalParm('light_group_names').split())):
            if "'" in group:
                node.addWarning(f"Light group {group} has no AOV: MoonRay can't take names with an apostrophe.")
            else:
                yield f'Combined_{group}', f'Combined_{group}', 'raw', 'color3h', 'color3f', []
    kind = node.evalParm('cryptomatte')
    if kind:
        levels = node.evalParm('cryptomatte_levels')
        for i in range((levels + 1) // 2):
            name = f'Crypto{kind}{i:02}'
            yield name, name, 'raw', 'color4f', 'color4f', [('cryptomatte_depth', 'Int', levels)]
    for i in range(1, node.evalParm('extra_aovs') + 1):
        name, source, kind, usd_format, pixel_filter = (
            node.evalParm(f'extra_{p}{i}') for p in ('name', 'source', 'type', 'format', 'filter'))
        if not name or not source:
            node.addWarning(f'Extra AOV {i} has no {"source" if name else "name"}: it is left out.')
            continue
        prefix = '' if kind in ('raw', 'lpe') else kind + ':'
        yield (name, prefix + source, 'lpe' if kind == 'lpe' else 'raw', usd_format, data_types[usd_format],
               [('math_filter', 'Token', pixel_filter)])


def rendersettings(node):
    from pxr import Sdf, UsdGeom, UsdRender
    stage = node.editableStage()
    path = _prim_path(node)
    camera = node.evalParm('camera').strip()
    if not camera.startswith('/') or not Sdf.Path.IsValidPathString(camera) or not UsdGeom.Camera(stage.GetPrimAtPath(camera)):
        node.addWarning(f'There is no camera "{camera}": MoonRay takes the first one in the scene.')
        camera = ''

    settings = UsdRender.Settings.Define(stage, path)
    prim = settings.GetPrim()
    author = _Author(node, prim)
    author.tagged()

    # Off is an empty text for these. They are always written, as a renderer that runs keeps what it was told last.
    for toggle, attribute in (('use_denoiser', 'moonray:denoise'), ('use_checkpoint', 'moonray:checkpointFile'),
                              ('use_scene_file', 'rdlOutput')):
        if not node.evalParm(toggle):
            prim.GetAttribute(attribute).Clear()
            author.set(attribute, 'string', '')
    if not node.evalParm('use_checkpoint'):
        prim.GetAttribute('moonray:resumeRender').Clear()
        author.set('moonray:resumeRender', 'bool', False)
    author.parm('motion_blur', 'disableMotionBlur', 'bool', custom=False, convert=lambda on: not on)
    author.parm('depth_of_field', 'disableDepthOfField', 'bool', custom=False, convert=lambda on: not on)

    author.parm('resolution', 'resolution', 'int2', custom=False)
    author.parm('pixel_aspect', 'pixelAspectRatio', 'float', custom=False)
    settings.CreateCameraRel().SetTargets([camera] if camera else [])

    beauty_format = node.evalParm('beauty_format')
    beauty = _render_var(stage, f'{path}/Vars/Beauty', 'C', 'C.*[LO]', 'lpe', beauty_format, 'color4f')
    names, prims, targets = {'C'}, {'Beauty'}, [beauty]
    for name, *rest in _vars(node):
        if name in names:
            node.addWarning(f'Two AOVs are called {name}: the second one is left out.')
            continue
        names.add(name)
        targets.append(_render_var(stage, f'{path}/Vars/{_unique(name, prims)}', name, *rest))

    products = [('Image', 'raster', 'picture', targets)]
    if node.evalParm('use_deep'):
        if node.evalParm('use_checkpoint'):
            node.addWarning("MoonRay can't write a deep image while it writes checkpoints: there will be none.")
        else:
            products.append(('Deep', 'deepRaster', 'deep_file', [beauty]))
    for name, kind, parm, variables in products:
        product = UsdRender.Product(_define(stage, f'{path}/Products/{name}', 'RenderProduct'))
        product.CreateProductTypeAttr(kind)
        product.CreateOrderedVarsRel().SetTargets(variables)
        _Author(node, product.GetPrim()).parm(parm, 'productName', 'token', custom=False)
    settings.CreateProductsRel().SetTargets([f'{path}/Products/{p[0]}' for p in products])


# --- light filters -------------------------------------------------------------------------------------------

_PREFIXES = {'BarnDoorLightFilter': 'barn_', 'CookieLightFilter_v2': 'gobo_', 'RodLightFilter': 'blocker_',
             'DecayLightFilter': 'decay_', 'ColorRampLightFilter': 'ramp_', 'IntensityLightFilter': 'intensity_',
             'VdbLightFilter': 'volume_', 'CombineLightFilter': 'combine_'}


def _filter_values(node, kind):
    """{attribute: (USD type, value)} of what isn't a parameter of its own, as the Blender extension does it (objects.py)"""
    from pxr import Gf, Vt

    def value(name):
        return node.evalParm(name)

    if kind == 'CookieLightFilter_v2':
        film = 24.0
        # Never 0: MoonRay then leaves the blur's random numbers unset, and its vectorized filter turns them into NaN.
        blur = max(value('gobo_blur'), 1e-4)
        return {'projector_film_width_aperture': ('float', film),
                'projector_focal': ('float', film / 2 / math.tan(math.radians(value('gobo_angle')) / 2)),
                **{f'blur_{place}_value': ('float', blur) for place in ('near', 'mid', 'far')}}
    if kind == 'ColorRampLightFilter':
        colors = [Gf.Vec3f(*node.parmTuple(p).eval()) for p in ('ramp_near_color', 'ramp_far_color')]
        return {'colors': ('color3fArray', Vt.Vec3fArray(colors)), 'distances': ('floatArray', Vt.FloatArray([0, 1])),
                'interpolation_types': ('intArray', Vt.IntArray([1, 1]))}
    if kind == 'VdbLightFilter':
        # The remap also inverts: MoonRay's invert_density is 1 - density, wrong for densities above 1.
        density, empty = value('volume_density'), value('volume_empty')
        ends = [1, 1 - density] if value('volume_invert') else [1 - density, 1]
        return {'vdb_interpolation_type': ('token', 'box'),
                'density_remap_inputs': ('floatArray', Vt.FloatArray([empty, max(value('volume_dense'), empty + 1e-4)])),
                'density_remap_outputs': ('floatArray', Vt.FloatArray(ends)),
                'density_remap_interpolation_types': ('intArray', Vt.IntArray([1, 1]))}
    return {}


def _paths(stage, pattern):
    import hou
    rule = hou.LopSelectionRule()
    rule.setPathPattern(pattern)
    return [str(p) for p in rule.expandedPaths(None, False, False, stage)] if pattern.strip() else []


def _place(node, prim, kind):
    import hou
    from pxr import Gf, UsdGeom
    t, r, s = (node.parmTuple(p) for p in 'trs')
    scale = s.eval() if kind in ('RodLightFilter', 'VdbLightFilter') else (1, 1, 1)
    matrix = hou.hmath.buildTransform({'translate': t.eval(), 'rotate': r.eval(), 'scale': scale})
    author = _Author(node, prim)
    animated = any(p.isTimeDependent() for parms in (t, r, s) for p in parms)
    op = UsdGeom.Xformable(prim).MakeMatrixXform()
    author.set(op.GetName(), 'matrix4d', Gf.Matrix4d(*matrix.asTuple()), animated, custom=False)


def lightfilter(node):
    import hou
    from pxr import Sdf, UsdLux
    stage = node.editableStage()
    kind, path = node.evalParm('type'), _prim_path(node)
    lights = _paths(stage, node.evalParm('lights'))
    not_lights = [p for p in lights if not (stage.GetPrimAtPath(p).HasAPI(UsdLux.LightAPI))]
    if not_lights:
        node.addWarning(f'Not lights, and left out: {", ".join(not_lights)}')
        lights = [p for p in lights if p not in not_lights]
    needed = {'CookieLightFilter_v2': ('gobo_texture', 'an Image'), 'VdbLightFilter': ('volume_vdb_map', 'an OpenVDB File'),
              'CombineLightFilter': ('combine_filters', 'Filters')}.get(kind)
    if needed and not node.evalParm(needed[0]).strip():
        node.addWarning(f'The filter needs {needed[1]}: without, the lights stay as they are.')
        return
    if not lights:
        if node.evalParm('lights').strip():
            node.addWarning('No light has this name: the filter does nothing.')
        elif kind == 'CombineLightFilter':
            node.addWarning('The filter has no Lights: it does nothing.')
        else:  # fine for a part of a Combine filter
            node.addMessage('The filter has no Lights: it does nothing unless a Combine filter uses it.')

    with_light = lights and node.evalParm('placement') == 'light' and kind != 'CombineLightFilter'
    if with_light:
        places = {f'{light}/{Sdf.Path(path).name}': [light] for light in lights}
    else:
        places = {path: lights}
    for place, targets in places.items():
        prim = _define(stage, place, 'PluginLightFilter')
        author = _Author(node, prim)
        author.tagged(lambda name: name in ('type', 'enabled') or name.startswith(_PREFIXES[kind]))
        for name, (usd, value) in _filter_values(node, kind).items():
            animated = any(p.isTimeDependent() for p in node.parms() if p.name().startswith(_PREFIXES[kind]))
            author.set(f'moonray:{name}', usd, value, animated)
        if kind in PLACED:
            _place(node, prim, kind)
        # These two take the light's place by themselves otherwise.
        if kind == 'BarnDoorLightFilter':
            author.set('moonray:use_light_xform', 'bool', False)
        elif kind == 'ColorRampLightFilter':
            author.set('moonray:use_xform', 'bool', False)
        elif kind == 'CombineLightFilter':
            found = _paths(stage, node.evalParm('combine_filters'))
            parts = [p for p in found if p != place and stage.GetPrimAtPath(p).GetTypeName().endswith('LightFilter')]
            if not parts:
                node.addWarning('Filters names no light filter: this one does nothing.')
            prim.CreateRelationship('moonray:light_filters').SetTargets(parts)
        for light in targets:
            UsdLux.LightAPI(stage.GetPrimAtPath(light)).CreateFiltersRel().AddTarget(place)


def create(kwargs, node_type):
    """A new LOP, for a tool. From the viewer's Tab menu Houdini would ask for a place in the scene and move the node there:
    render settings have none, and light filters start at their light."""
    import loptoolutils
    node = loptoolutils.genericTool(kwargs, node_type, clicktoplace=False)
    for name in ('t', 'r'):
        if node.parmTuple(name):
            node.parmTuple(name).revertToDefaults()
    return node


def connect_rop(rop, settings):
    """Makes a USD Render ROP render a MoonRay Render Settings LOP. For the MoonRay (Setup) tool (toolbar/moonray.shelf)."""
    rop.parm('renderer').set('HdMoonrayRendererPlugin')
    rop.parm('rendersettings').setExpression(f'chs("../{settings.name()}/primpath")')
    rop.parm('husk_instantshutter').setExpression(f'1 - ch("../{settings.name()}/motion_blur")')
