"""MoonRay's parameters and LOPs in Houdini (dcc/houdini, made by scripts/gen_houdini_ui.py), and a small render with them.

  hython tests/houdini_lops.py OUT_DIR

Run scripts/stage_houdini.py first: it tests what is staged, with the package of the environment, as tests/run.py does."""
import gc
import json
import re
import sys
from pathlib import Path

import hou
import numpy as np
from pxr import Sdf, UsdLux, UsdRender

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from husk_checks import Rdla

OUT = Path(sys.argv[1]).resolve()
OUT.mkdir(parents=True, exist_ok=True)
SOURCE = HERE.parent / 'dcc/houdini'
STAGED = Path(hou.findFile('toolbar/moonray.shelf')).parents[1]
CORE = Path(hou.text.expandString('$MOONRAY_CLASS_PATH'))
# Read by hdMoonray, but not of a MoonRay class. They must be in its DLLs as text.
DLLS = b''.join(p.read_bytes() for p in STAGED.parents[1].rglob('*moonray*.dll'))
# Attributes hdMoonray ignores, writes itself or can't convert (docs in scripts/gen_houdini_ui.py's classes)
REFUSED = {
    'SceneVariables': {
        'camera', 'motion_steps', 'enable_motion_blur', 'layer', 'image_width', 'image_height', 'frame', 'log_debug',
        'log_info', 'dicing_camera', 'exr_header_attributes', 'primary_aov', 'res', 'aperture_window', 'region_window',
        'sub_viewport', 'checkpoint_active', 'resumable_output', 'resume_render', 'checkpoint_bg_write', 'two_stage_output',
        'output_file', 'tmp_dir', 'deep_id_attribute_names'},
    'light': {'on', 'node_xform', 'intensity', 'geometry', 'light_filters', 'map_shader', 'light', 'parts'},
    'geometry': {'node_xform', 'is_subd', 'subd_scheme', 'subd_boundary', 'subd_fvar_linear', 'orientation', 'curve_type',
                 'dicing_camera', 'references', 'primitive_attributes'},
    'RenderOutput': {'camera', 'display_filter', 'exr_header_attributes', 'file_name', 'channel_name', 'checkpoint_file_name'},
    'camera': {'node_xform', 'dof', 'dof_aperture', 'dof_focus_distance', 'medium_material', 'medium_geometry', 'geometry'},
}
CLASSES = {
    'light': ('SphereLight', 'RectLight', 'DiskLight', 'DistantLight', 'CylinderLight', 'EnvLight', 'SpotLight'),
    'camera': ('PerspectiveCamera', 'OrthographicCamera', 'SphericalCamera', 'FisheyeCamera', 'DomeMaster3DCamera'),
    'geometry': ('RdlMeshGeometry', 'RdlCurveGeometry', 'RdlPointGeometry', 'VdbGeometry'),
    'SceneVariables': ('SceneVariables',), 'RenderOutput': ('RenderOutput',)}
# tab: (its attributes' prefix, of which classes)
TABS = {'Global': ('moonray:sceneVariable:', 'SceneVariables'), 'Viewport': ('sceneVariable_', 'SceneVariables'),
        'Aov': ('parameters:moonray:', 'RenderOutput'), 'Light': ('moonray:', 'light'), 'Camera': ('moonray:', 'camera'),
        'Geometry': ('primvars:moonray:', 'geometry')}
USD_TYPES = {'Bool': {'bool'}, 'Int': {'int'}, 'Float': {'float'}, 'String': {'string', 'asset'}, 'Rgb': {'color3f'},
             'Vec2f': {'float2'}, 'Vec3f': {'vector3f'}}
OUTSIDE = {'createprims', 'primtype', 'apischema'}  # parameters of Houdini's LOPs that conditions look at
failed = []


def check(what, ok, found=''):
    if not ok:
        failed.append(what)
        print(f'FAIL {what}: found {found}')


def attributes(group):
    out = {}
    for cls in CLASSES.get(group, (group,)):
        for name, a in json.loads((CORE / f'{cls}.json').read_text(encoding='utf8'))['scene_classes'][cls]['attributes'].items():
            out.setdefault(name, a)
    return out


def leaves(templates):
    for t in templates:
        if isinstance(t, hou.FolderParmTemplate):
            yield t
            yield from leaves(t.parmTemplates())
        else:
            yield t


def check_attribute(where, name, usd, template, group, prefix):
    """The parameter writes something hdMoonray reads, with its type and its values"""
    if name == 'moonray:class':
        for cls in template.menuItems():
            check(f'{where}: the class {cls} exists', (CORE / f'{cls}.json').is_file())
        return
    if not name.startswith(prefix):
        text = {'moonray:denoise', 'moonray:checkpointFile', 'rdlOutput'}
        check(f'{where}: {name} is a setting of hdMoonray', name.encode() in DLLS)
        check(f'{where}: {name} is text', (usd == 'string') or name not in text, usd)  # not a token, see applySettings()
        return
    a = attributes(group).get(name[len(prefix):])
    check(f'{where}: MoonRay has {name}', a is not None)
    if a is None:
        return
    check(f'{where}: hdMoonray takes {name}', name[len(prefix):] not in REFUSED.get(group, ()))
    if 'enum' not in a:
        check(f'{where}: type of {name}', usd in USD_TYPES[a['attrType']], usd)
    elif usd == 'token':
        check(f'{where}: menu of {name}', set(template.menuItems()) == set(a['enum']), template.menuItems())
    else:  # an integer is a position in MoonRay's menu
        check(f'{where}: menu of {name}', template.menuItems() == tuple(map(str, range(len(a['enum'])))), template.menuItems())


def check_template(where, t, names):
    if t.type() == hou.parmTemplateType.Separator:
        return
    check(f'{where}: {t.name()} has a label', bool(t.label()))
    if not isinstance(t, hou.FolderParmTemplate):
        # Longer ones are cut off. A tab has less room, for the button with what to do; a switch has its label beside it.
        length = 18 if where in TABS else 26
        control = hou.text.decodeParm(t.name()).endswith('_control')
        check(f'{where}: the label {t.label()} fits',
              len(t.label()) <= length or control or t.type() == hou.parmTemplateType.Toggle)
        check(f'{where}: {t.name()} has help', bool(t.help()) or t.isHidden() or control)
    for condition in t.conditionals().values():
        for clause in re.findall(r'\{([^{}]*)\}', condition):
            for name in re.findall(r'(\S+) (?:==|!=|<|>)', clause):
                check(f'{where}: {name} in a condition of {t.name()} exists', name in names | OUTSIDE)


def test_staged():
    for path in SOURCE.rglob('*'):
        if path.is_file() and '__pycache__' not in path.parts:
            staged = STAGED / path.relative_to(SOURCE)
            check(f'{path.relative_to(SOURCE)} is staged: run scripts/stage_houdini.py',
                  staged.is_file() and staged.read_bytes() == path.read_bytes())


def test_tools():
    tools = hou.shelves.tools()
    check('MoonRay (Setup) is a tool', 'lop_moonray_setup' in tools)
    names = [n for shelf in (SOURCE / 'toolbar').glob('*.shelf') for n in re.findall('<tool name="([^"]+)"', shelf.read_text())]
    check('tools have different names', len(names) == len(set(names)), sorted(names))
    compile(tools['lop_moonray_setup'].script(), 'lop_moonray_setup', 'exec')
    for name in ('rendersettings', 'lightfilter'):
        kind = hou.lopNodeTypeCategory().nodeTypes()[f'moonray::{name}::1.0']
        check(f'{kind.description()} has a tool', 'moonray_lops.create' in kind.definition().sections()['Tools.shelf'].contents())


def test_renderer():
    renderer = json.loads(Path(hou.findFile('UsdRenderers.json')).read_text())['HdMoonrayRendererPlugin']
    check('husk skips its own cleanup, which can abort after the image is written', renderer.get('husk.fast-exit') == 1)


def test_tabs():
    for tab, (prefix, group) in TABS.items():
        ptg = hou.ParmTemplateGroup()
        ptg.setToDialogScript((STAGED / f'soho/parameters/HdMoonrayRendererPlugin_{tab}.ds').read_text(encoding='utf8'))
        check(f'{tab}: label', ptg.label() == 'MoonRay', ptg.label())
        templates = list(leaves(ptg.entries()))
        names = {t.name() for t in templates}
        for t in templates:
            check_template(tab, t, names)
            name = hou.text.decodeParm(t.name())
            if isinstance(t, hou.FolderParmTemplate) or name == 'moonray:class' and tab == 'Light':
                continue
            if name.endswith('_control'):
                check(f'{tab}: {name} starts at Do Nothing', t.defaultValue() == ('none',) or t.isHidden(), t.defaultValue())
                continue
            check_attribute(tab, name, t.tags()['usdvaluetype'], t, group, prefix)
            if tab != 'Viewport':
                check(f'{tab}: {name} has a control', hou.text.encodeParm(name + '_control') in names)
                a = attributes(group).get(name[len(prefix):]) if name.startswith(prefix) else None
                if a and 'enum' not in a and a['attrType'] in ('Int', 'Float', 'Bool'):  # what counts while it isn't set
                    value = t.defaultValue()
                    value = value[0] if isinstance(value, tuple) else value
                    of = [json.loads((CORE / f'{c}.json').read_text(encoding='utf8'))['scene_classes'][c]['attributes']
                          .get(name[len(prefix):], a)['default'] for c in CLASSES[group]]
                    check(f'{tab}: default of {name}', any(abs(value - d) <= 1e-5 * max(1, abs(d)) for d in of), value)


def node(kind, source=None, **parms):
    n = hou.node('/stage').createNode(kind)
    if source is not None:
        n.setInput(0, source)
    for name, value in parms.items():
        (n.parmTuple(name) if isinstance(value, tuple) else n.parm(name)).set(value)
    return n


def cooked(n, warnings=0):
    n.cook(force=True)
    check(f'{n.type().name()} cooks', not n.errors() and len(n.warnings()) == warnings, n.errors() + n.warnings())
    return n.stage()


def values_of(n, prefixes):
    """{attribute: its parameters} of the MoonRay tab of a LOP"""
    names = [hou.text.decodeParm(t.name()) for t in n.parmTuples()]
    return {name[:-len('_control')]: n.parmTuple(hou.text.encodeParm(name[:-len('_control')])) for name in names
            if name.startswith(prefixes) and name.endswith('_control')}


def conditional(values):
    """Whether something can disable or hide a parameter besides its own control"""
    for t in (values.parmTemplate(), *(values.node().parmTemplateGroup().containingFolder(values.name()),)):
        for condition in t.conditionals().values():
            if re.search(r'!=|&&', condition) or 'none } {' in condition:
                return True
    return False


def test_standard_lops():
    """Every parameter of the tabs arrives with its name and type, and none until it is set. Houdini leaves out those that
    are disabled or hidden, so also with other values of the menus and switches that others depend on."""
    cube = node('cube')
    projections = [{'moonray:class': c} for c in CLASSES['camera']]
    reached, known = {}, {}
    for tab, kind, prefixes, source, variants in (
            ('Global', 'rendersettings', ('moonray:', 'executionMode', 'rdlOutput', 'forcePolygon', 'doubleSided',
                                          'decodeNormals', 'disableLighting', 'info', 'debug'), None, [{}]),
            ('Aov', 'rendervar::2.0', ('parameters:moonray:',), None, [{}]),
            ('Camera', 'camera', ('moonray:',), None, projections),
            ('Light', 'light::2.0', ('moonray:',), None, [{'lighttype': i} for i in range(6)]),
            ('Light', 'distantlight::2.0', ('moonray:',), None, [{}]), ('Light', 'domelight::3.0', ('moonray:',), None, [{}]),
            ('Light', 'geometrylight', ('moonray:',), cube, [{}]),
            ('Geometry', 'rendergeometrysettings', ('primvars:moonray:',), cube, [{}])):
        n = node(kind, source)
        path = None if source is None else '/' + cube.name()
        if path:
            n.parm('primpattern').set(path)

        def authored():
            prim = cooked(n).GetPrimAtPath(path or str(n.lastModifiedPrims()[0]))
            return {a.GetName(): str(a.GetTypeName()) for a in prim.GetAuthoredAttributes() if a.GetName().startswith(prefixes)}
        labels = [t.label() for t in n.parmTemplateGroup().entries() if isinstance(t, hou.FolderParmTemplate)]
        check(f'{kind} has a MoonRay tab', 'MoonRay' in labels, labels)
        check(f'{kind} writes nothing by itself', not authored().keys() - {'moonray:class'}, authored())
        parms = values_of(n, prefixes)
        check(f'{kind} has parameters', parms)
        for name in parms:
            n.parm(hou.text.encodeParm(name + '_control')).set('set')
        for switched in (False, True):
            for name, values in parms.items():
                template = values.parmTemplate()
                if switched and template.type() == hou.parmTemplateType.Toggle:
                    values.set((1,))
                elif switched and template.type() == hou.parmTemplateType.String and template.menuItems():
                    values.set(template.menuItems()[-1:])
                elif switched and name.endswith(('falloff_distance', 'volume_depth')):
                    values.set((2,))
            for variant in variants:
                for name, value in variant.items():
                    (n.parm(name) or n.parm(hou.text.encodeParm(name))).set(value)
                found = authored()
                for name, values in parms.items():
                    if name != 'moonray:class' or tab != 'Light':
                        known.setdefault(tab, set()).add(name)
                    if name in found:
                        reached.setdefault(tab, set()).add(name)
                        usd = values.parmTemplate().tags()['usdvaluetype']
                        check(f'{kind} writes {name} as {usd}', found[name] == usd, found[name])
                    else:
                        check(f'{kind} leaves out {name}', conditional(values), variant)
                if kind == 'geometrylight':
                    useless = [a for a in found if a.removeprefix('moonray:') not in {'class', *attributes('MeshLight')}]
                    check('a geometry light has nothing that MeshLight lacks', not useless, useless)
        n.destroy()
    for tab, names in known.items():
        check(f'{tab}: all parameters can be set', names <= reached[tab], names - reached[tab])
    cube.destroy()


def fails(n, text):
    try:
        n.cook(force=True)
    except hou.OperationFailed:
        pass
    check(f'{n.type().name()}: an error', any(text in e for e in n.errors()) and 'Traceback' not in ''.join(n.errors()),
          n.errors())


def check_node(kind, group_of):
    n = node(kind)
    ptg = n.parmTemplateGroup()
    templates = list(leaves(ptg.entries()))
    names = {t.name() for t in templates}
    for t in templates:
        check_template(kind, t, names)
        attribute = t.tags().get('moonray::attribute')
        if attribute:
            prefix, group = group_of(t.name())
            check_attribute(kind, attribute, t.tags()['usdvaluetype'], t, group, prefix)
    n.destroy()


def test_render_settings_parameters():
    check_node('moonray::rendersettings::1.0', lambda name: ('moonray:sceneVariable:', 'SceneVariables'))
    camera = node('camera')
    n = node('moonray::rendersettings::1.0', camera, primpath='/Render/main', camera='/cameras/' + camera.name(),
             picture='$HIP/$OS.$F4.exr')
    stage = cooked(n)
    prim = stage.GetPrimAtPath('/Render/main')
    settings = UsdRender.Settings(prim)
    check('camera', settings.GetCameraRel().GetTargets() == [Sdf.Path('/cameras/' + camera.name())])
    check('resolution', tuple(settings.GetResolutionAttr().Get()) == (1920, 1080))

    def value(name):
        return prim.GetAttribute(name).Get()
    for t in leaves(n.parmTemplateGroup().entries()):
        a, usd = t.tags().get('moonray::attribute'), t.tags().get('usdvaluetype')
        if a:
            check(f'{a} is written as {usd}', str(prim.GetAttribute(a).GetTypeName()) == usd, prim.GetAttribute(a).GetTypeName())
    for name, expected in {
            'moonray:denoise': 'oidn', 'executionMode': 'auto', 'moonray:sceneVariable:sampling_mode': 'uniform',
            'moonray:sceneVariable:pixel_samples': 8, 'moonray:sceneVariable:max_depth': 8,
            'moonray:sceneVariable:max_diffuse_depth': 3, 'moonray:sceneVariable:max_glossy_depth': 3,
            'moonray:sceneVariable:max_mirror_depth': 6, 'moonray:sceneVariable:enable_presence_shadows': True,
            'moonray:checkpointFile': '', 'moonray:resumeRender': False, 'rdlOutput': '', 'disableMotionBlur': False,
            'disableDepthOfField': False}.items():
        check(f'default of {name}', value(name) == expected, value(name))
    products = settings.GetProductsRel().GetTargets()
    check('one product', len(products) == 1, products)
    product = UsdRender.Product(stage.GetPrimAtPath(products[0]))
    check('only the beauty', len(product.GetOrderedVarsRel().GetTargets()) == 1)
    # $F4 changes with time: the name is a sample of the frame
    check('the picture is a sample', product.GetProductNameAttr().GetTimeSamples() == [hou.frame()],
          product.GetProductNameAttr().GetTimeSamples())
    check('fixed settings are none', not prim.GetAttribute('moonray:sceneVariable:pixel_samples').GetTimeSamples())

    # Everything on
    for t in n.parmTuples():
        if t.name().startswith('aov_') or t.name() in ('use_deep', 'light_groups', 'use_scene_file'):
            t[0].set(1)
    n.setParms({'cryptomatte': 'Material', 'cryptomatte_levels': 5, 'light_group_names': 'lamp lava', 'use_denoiser': 0,
                'motion_blur': 0, 'extra_aovs': 2, 'extra_name1': 'spec', 'extra_type1': 'shader',
                'extra_source1': 'G.albedo', 'extra_name2': 'spec', 'extra_source2': 'C.*L'})
    stage = cooked(n, warnings=1)  # spec twice
    prim = stage.GetPrimAtPath('/Render/main')
    check('denoiser off', value('moonray:denoise') == '', value('moonray:denoise'))
    check('motion blur off', value('disableMotionBlur') is True)
    products = [UsdRender.Product(stage.GetPrimAtPath(p)) for p in UsdRender.Settings(prim).GetProductsRel().GetTargets()]
    check('a deep product', [p.GetProductTypeAttr().Get() for p in products] == ['raster', 'deepRaster'])
    names = {stage.GetPrimAtPath(v).GetAttribute('driver:parameters:aov:husk:name').Get()
             for v in products[0].GetOrderedVarsRel().GetTargets()}
    import moonray_lops
    expected = {'C', 'spec', 'Combined_lamp', 'Combined_lava', *(f'CryptoMaterial{i:02}' for i in range(3)),
                *(a.name for a in moonray_lops.AOVS)}
    check('the AOVs', names == expected, names ^ expected)
    n.setParms({'use_checkpoint': 1, 'camera': '/nowhere', 'extra_aovs': 0})
    cooked(n, warnings=2)  # no camera, no deep image with checkpoints
    n.destroy()
    camera.destroy()


def test_render_settings_chained():
    """The last node on a path wins, also over samples of the first, and AOVs keep their images whatever their names"""
    lop = 'moonray::rendersettings::1.0'
    camera = node('camera')
    first = node(lop, camera, primpath='/Render/main', camera='/cameras/' + camera.name(), cryptomatte='Object',
                 cryptomatte_levels=4)
    for name in ('pixel_samples', 'resolutionx', 'use_denoiser'):
        first.parm(name).setExpression('$F')
    n = node(lop, first, primpath='/Render/main', camera='/cameras/' + camera.name(), picture='/tmp/B.exr', pixel_samples=5)
    stage = cooked(n)
    prim = stage.GetPrimAtPath('/Render/main')
    now = hou.frame()
    check('the last picture', stage.GetPrimAtPath('/Render/main/Products/Image').GetAttribute('productName').Get(now) ==
          '/tmp/B.exr')
    check('the last samples', prim.GetAttribute('moonray:sceneVariable:pixel_samples').Get(now) == 5)
    check('the last resolution', tuple(prim.GetAttribute('resolution').Get(now)) == (1920, 1080))
    check('the last denoiser', prim.GetAttribute('moonray:denoise').Get(now) == 'oidn')
    first.parm('pixel_samples').deleteAllKeyframes()
    n.parm('pixel_samples').setExpression('$F + 1')
    check('a last sample', cooked(n).GetPrimAtPath('/Render/main').GetAttribute('moonray:sceneVariable:pixel_samples')
          .Get(now) == now + 1)

    names = 'Beauty', 'beauty', 'a.b', 'a_b', 'CryptoObject00'
    n.setParms({'extra_aovs': len(names), 'light_groups': 1, 'light_group_names': 'k.1 k_1'})
    for i, name in enumerate(names, 1):
        n.setParms({f'extra_name{i}': name, f'extra_source{i}': 'albedo', f'extra_type{i}': 'shader'})
    stage = cooked(n)
    found = {}
    for path in stage.GetPrimAtPath('/Render/main/Products/Image').GetRelationship('orderedVars').GetTargets():
        var = stage.GetPrimAtPath(path)
        found[var.GetAttribute('driver:parameters:aov:husk:name').Get()] = var
    check('all AOVs with their names', found.keys() == {'C', *names, 'Combined_k.1', 'Combined_k_1'}, found.keys())
    check('the beauty stays', found['C'].GetAttribute('sourceName').Get() == 'C.*[LO]')
    check('nothing of the first node', not found['CryptoObject00'].GetAttribute('parameters:moonray:cryptomatte_depth'))
    for path in ('Render/main', '', '/', '/Render/a b', '/cameras/x.y'):
        n.parm('primpath').set(path)
        fails(n, 'Primitive Path')
    n.parm('primpath').set('/Render/main')
    n.parm('camera').set('cameras/' + camera.name())
    cooked(n, warnings=1)
    for x in (n, first, camera):
        x.destroy()


def test_light_filter_parameters():
    import moonray_lops
    kinds = moonray_lops._PREFIXES

    def group_of(name):
        return 'moonray:', next((k for k, p in kinds.items() if name.startswith(p)), 'BarnDoorLightFilter')
    check_node('moonray::lightfilter::1.0', group_of)
    a, b = node('light::2.0'), node('light::2.0')
    b.setInput(0, a)
    paths = [f'/lights/{a.name()}', f'/lights/{b.name()}']
    image = hou.text.expandString('$HFS/houdini/pic/Mandril.pic')
    n = node('moonray::lightfilter::1.0', b, lights=' '.join(paths), primpath='/lights/filters/door')
    first = node('moonray::lightfilter::1.0', b, type='IntensityLightFilter', placement='scene', primpath='/lights/filters/dim')
    for kind in kinds:
        n.setInput(0, first if kind == 'CombineLightFilter' else b)
        n.setParms({'type': kind, 'gobo_texture': image, 'volume_vdb_map': 'smoke.vdb', 'combine_filters': '/lights/filters/dim',
                    'tx': 2})
        for placement in ('light', 'scene'):
            n.parm('placement').set(placement)
            stage = cooked(n)
            below = placement == 'light' and kind != 'CombineLightFilter'
            places = [f'{p}/door' for p in paths] if below else ['/lights/filters/door'] * 2
            known = attributes(kind)
            for light, place in zip(paths, places):
                targets = UsdLux.LightAPI(stage.GetPrimAtPath(light)).GetFiltersRel().GetTargets()
                check(f'{kind} is on {light}', targets == [Sdf.Path(place)], targets)
                prim = stage.GetPrimAtPath(place)
                check(f'{kind} is a light filter', prim.GetTypeName() == 'PluginLightFilter', prim.GetTypeName())
                check(f'class of {kind}', prim.GetAttribute('moonray:class').Get() == kind)
                for p in prim.GetAuthoredProperties():
                    name = p.GetName().removeprefix('moonray:')
                    if p.GetName().startswith('moonray:') and name != 'class':
                        check(f'{kind} has {name}', name in known)
                moved = prim.GetAttribute('xformOp:transform')
                check(f'{kind} has a place', bool(moved) == (kind in moonray_lops.PLACED))
    n.setParms({'type': 'CookieLightFilter_v2', 'gobo_texture': ''})
    cooked(n, warnings=1)

    # Without lights: a part of a Combine filter
    n.setInput(0, b)
    n.setParms({'type': 'DecayLightFilter', 'lights': '', 'placement': 'light'})
    check('a filter without lights', cooked(n).GetPrimAtPath('/lights/filters/door').GetTypeName() == 'PluginLightFilter')
    check('it says so', len(n.messages()) == 1, n.messages())
    both = node('moonray::lightfilter::1.0', n, type='CombineLightFilter', combine_filters='/lights/filters/door',
                primpath='/lights/filters/both', lights=paths[0])
    parts = cooked(both).GetPrimAtPath('/lights/filters/both').GetRelationship('moonray:light_filters').GetTargets()
    check('Combine has its part', parts == [Sdf.Path('/lights/filters/door')], parts)
    both.parm('combine_filters').set(f'/nothing {paths[0]}')
    cooked(both, warnings=1)
    both.setParms({'combine_filters': '/lights/filters/door', 'lights': ''})
    cooked(both, warnings=1)
    n.parm('lights').set('/nothing')
    cooked(n, warnings=1)
    for path in ('lights/x', '/', '', '/lights/a b'):
        n.parm('primpath').set(path)
        fails(n, 'Primitive Path')
    n.parm('primpath').set(paths[0])  # the light itself
    fails(n, 'is taken by')

    # Another node on the same path replaces the filter, with its samples
    n.setParms({'primpath': '/lights/filters/door', 'lights': paths[0], 'placement': 'scene'})
    n.parm('decay_far_end').setExpression('$F')
    both.setParms({'type': 'IntensityLightFilter', 'lights': paths[0], 'placement': 'scene', 'primpath': '/lights/filters/door'})
    prim = cooked(both).GetPrimAtPath('/lights/filters/door')
    check('the last filter wins', prim.GetAttribute('moonray:class').Get() == 'IntensityLightFilter' and
          not prim.GetAttribute('moonray:far_end'))
    both.destroy()
    for x in (n, first, b, a):
        x.destroy()


def test_render():
    """AOVs and Cryptomatte of MoonRay Render Settings in the image, its settings and the light filters in MoonRay's scene"""
    import OpenImageIO as oiio

    import moonray_lops
    from husk_compare import read
    grid = node('cube', s=(6, 0.1, 6), ty=-1)
    sphere = node('sphere', grid)
    shape = node('rendergeometrysettings', sphere)
    shape.parm('primpattern').set('/' + sphere.name())
    for name, value in (('primvars:moonray:label', 'ball'), ('primvars:moonray:visible_shadow', 0)):
        shape.parm(hou.text.encodeParm(name + '_control')).set('set')
        shape.parm(hou.text.encodeParm(name)).set(value)
    camera = node('camera', shape, tz=6, fStop=2.8)
    for name, value in (('moonray:bokeh', 1), ('moonray:bokeh_sides', 6)):
        camera.parm(hou.text.encodeParm(name + '_control')).set('set')
        camera.parm(hou.text.encodeParm(name)).set(value)
    light = node('light::2.0', camera, ty=4, rx=-90)
    light.setParms({'lighttype': 4, hou.text.encodeParm('inputs:intensity'): 5})
    for name, value in (('moonray:label', 'key'), ('moonray:spread', 0.5)):
        light.parm(hou.text.encodeParm(name + '_control')).set('set')
        light.parm(hou.text.encodeParm(name)).set(value)
    last = light
    for kind in ('BarnDoorLightFilter', 'IntensityLightFilter', 'RodLightFilter'):
        last = node('moonray::lightfilter::1.0', last, lights='/lights/' + light.name(), type=kind, primpath=f'/x/{kind}',
                    intensity_intensity=0.5, blocker_width=0.5, tx=0.25)
    settings = node('moonray::rendersettings::1.0', last, camera='/cameras/' + camera.name(), resolution=(96, 64),
                    sampling_mode='adaptive', max_adaptive_samples=32, max_depth=4, cryptomatte='Object',
                    light_groups=1, aov_depth=1, aov_N=1, aov_directdiffuse=1, aov_diffusealbedo=1, extra_aovs=1,
                    extra_name1='ball', extra_type1='shader', extra_source1="'ball'...albedo", use_scene_file=1)
    settings.setParms({'picture': (OUT / 'lops.exr').as_posix(), 'scene_file': (OUT / 'lops.rdla').as_posix()})
    cooked(settings)
    rop = node('usdrender_rop', settings)
    moonray_lops.connect_rop(rop, settings)
    check('the ROP knows MoonRay', rop.evalParm('rendersettings') == settings.evalParm('primpath') and
          'MoonRay' in rop.parm('renderer').menuLabels(), rop.parm('renderer').menuLabels())
    for name in ('lops.exr', 'lops.rdla'):
        (OUT / name).unlink(missing_ok=True)
    rop.render(verbose=True, output_progress=False)
    check('an image', (OUT / 'lops.exr').is_file())
    check('no messages of the ROP', not rop.errors() and not rop.warnings(), rop.errors() + rop.warnings())

    pixels = read(OUT / 'lops.exr')
    print('channels:', ' '.join(sorted(pixels)))
    for name in ('R', 'G', 'B', 'A', 'depth', 'N', 'directdiffuse', 'diffusealbedo', 'ball', 'Combined_key',
                 'CryptoObject00', 'CryptoObject01', 'CryptoObject02'):
        found = [c for c in pixels if c == name or c.startswith(name + '.')]
        check(f'{name} in the image', found, sorted(pixels))
        if name not in ('CryptoObject01', 'CryptoObject02'):  # for a third object in a pixel
            check(f'{name} is not empty', any(np.abs(pixels[c]).max() > 0 for c in found))
    # The depth of the background is infinite.
    check('no broken pixels', all(np.isfinite(p).all() or name == 'depth.Z' and not np.isnan(p).any()
                                  for name, p in pixels.items()))
    lit = np.stack([pixels[f'Combined_key.{c}'] for c in 'RGB' if f'Combined_key.{c}' in pixels] or [np.zeros(1)])
    check('the key light lights something', lit.max() > 0.01, lit.max())
    metadata = {a.name: a.value for a in oiio.ImageInput.open(str(OUT / 'lops.exr')).spec().extra_attribs}
    names = ' '.join(str(v) for k, v in metadata.items() if k.startswith('cryptomatte/') and k.endswith('manifest'))
    check('names of the objects', sphere.name() in names, names or sorted(metadata))

    rdla = Rdla(OUT / 'lops.rdla')
    for cls, part, name, expected in (
            ('SceneVariables', '', 'sampling_mode', '"adaptive"'), ('SceneVariables', '', 'max_adaptive_samples', '32'),
            ('SceneVariables', '', 'max_depth', '4'), ('SceneVariables', '', 'max_diffuse_depth', '3'),
            ('SceneVariables', '', 'enable_presence_shadows', 'true'), ('SceneVariables', '', 'texture_cache_size', None),
            ('PerspectiveCamera', 'primary', 'bokeh_sides', '6'), ('RenderOutput', 'denoise_albedo', 'result', '"material aov"'),
            ('RdlMeshGeometry', sphere.name(), 'label', '"ball"'), ('RdlMeshGeometry', sphere.name(), 'visible_shadow', 'false'),
            ('RectLight', light.name(), 'label', '"key"'), ('RectLight', light.name(), 'spread', '0.5'),
            ('IntensityLightFilter', '', 'intensity', '0.5'), ('RodLightFilter', '', 'width', '0.5')):
        found = rdla.get(cls, part).get(name)
        check(f'{cls}.{name} in MoonRay', found == expected, found)
    used = rdla.get('RectLight', light.name()).get('light_filters', '')
    check('the light has its filters', all(k in used for k in ('BarnDoor', 'Intensity', 'Rod')), used)
    place = [float(x) for x in re.findall(r'-?[\d.]+(?:e-?\d+)?', rdla.get('RodLightFilter').get('node_xform', '')[5:])]
    # below the light, which looks down from 4: a quarter to its right
    check('the blocker moves with the light', len(place) == 16 and np.allclose(place[12:15], (0.25, 4, 0), atol=1e-4), place)


for test in (test_staged, test_tools, test_renderer, test_tabs, test_standard_lops, test_render_settings_parameters,
             test_render_settings_chained, test_light_filter_parameters, test_render):
    test()
    print('done', test.__name__)
print(hou.applicationVersionString(), f'{len(failed)} failed' if failed else 'MOONRAY_TEST_OK')
# Before the program ends: USD would free the stages through TBB after that has ended, which aborts it.
hou.hipFile.clear(suppress_save_prompt=True)
gc.collect()
sys.exit(bool(failed))
