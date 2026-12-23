# SPDX-License-Identifier: Apache-2.0
"""What mayaUSDExport leaves out or gets wrong for MoonRay: materials, lights, and how objects render.

Lights and objects are fixed in the exported stage. Materials become moonray:material:<path> render settings, networks
of MoonRay shaders as JSON (Material.cc), because USD drops shaders that aren't in its registry.

- Materials: MayaUSD skips Maya's default shaders (what every new object has), reduces standardSurface and openPBR to
  UsdPreviewSurface, and changes the color of some shaders but not of others. They become DwaBaseMaterial here. Shaders
  this module doesn't know keep MayaUSD's UsdPreviewSurface.
- The camera gets the frustum Maya gives it for the image: film fit and its offset, film offset, scales, pan and zoom.
- Textures become tiled, mip-mapped files in Maya's rendering space, in a cache folder. MoonRay reads no others.
- Objects: smooth mesh preview, render stats, templates, hidden display layers, materials of instances.
- Lights: MayaUSD writes no Arnold lights, exposure, penumbra or area light size. Intensities follow Arnold.

Colors in Maya's attributes are in the rendering space (ACEScg by default) and stay as they are, so the image is in it.
"""

import json
import os

import maya.api.OpenMaya as om
import maya.cmds as cmds
from pxr import Sdf, UsdGeom, UsdLux, UsdShade, Vt

import moonray_lights
import moonray_materials
from moonray_textures import Textures

TYPES = {bool: Sdf.ValueTypeNames.Bool, int: Sdf.ValueTypeNames.Int, float: Sdf.ValueTypeNames.Float,
         str: Sdf.ValueTypeNames.String, tuple: Sdf.ValueTypeNames.Color3f}


class Scene:
    """How the translation reads Maya's nodes. The tests have another, of dictionaries (tests/plain_maya.py)."""

    @staticmethod
    def warn(message):
        om.MGlobal.displayWarning('MoonRay: ' + message)

    @staticmethod
    def kind(node):
        return cmds.nodeType(node)

    @staticmethod
    def get(node, attribute, default=None):
        """An attribute's value: a tuple for colors and vectors. The default if the node has no such attribute."""
        if not cmds.attributeQuery(attribute, node=node, exists=True):
            return default
        value = cmds.getAttr(f'{node}.{attribute}')
        return tuple(value[0]) if isinstance(value, list) else value

    @staticmethod
    def source(node, attribute):
        """(node, attribute) that drives an attribute, or None."""
        if not cmds.attributeQuery(attribute, node=node, exists=True):
            return None
        found = cmds.listConnections(f'{node}.{attribute}', source=True, destination=False, plugs=True,
                                     skipConversionNodes=True)
        return tuple(found[0].split('.', 1)) if found else None

    @staticmethod
    def expand(path):
        """The full path of a file in Maya's project."""
        return cmds.workspace(expandName=os.path.expandvars(path))


def usd_name(name):
    """A Maya node name or DAG path as mayaUSDExport writes it."""
    return name.replace('|', '/').replace(':', '_')


def _prim(stage, shape):
    """The prim of a shape's DAG path, which mayaUSDExport merges into its transform where it can. For an instanced
    shape, the prim of the instance: those below it can't be edited."""
    prim = stage.GetPrimAtPath(usd_name(shape)) or stage.GetPrimAtPath(usd_name(shape.rpartition('|')[0]))
    while prim and prim.IsInstanceProxy():
        prim = prim.GetParent()
    return prim


def _set(prim, name, usd_type, value):
    attribute = prim.CreateAttribute(name, usd_type)
    attribute.Clear()  # the time samples of an animated attribute would win over the value
    attribute.Set(value)


# Materials

def _uv_sets(stage):
    """The primvar of each texture that isn't on its object's first UV set, by uvChooser."""
    # shortcut: the first object's name for the set serves all, and MoonRay gets no derivatives from it, so these
    # textures aren't filtered.
    sets = {}
    for chooser in cmds.ls(type='uvChooser') or ():
        plug = next(iter(cmds.listConnections(chooser + '.uvSets', plugs=True, shapes=True) or ()), None)
        prim = plug and _prim(stage, cmds.ls(plug.split('.')[0], long=True)[0])
        # MayaUSD renames UV sets, and keeps Maya's name as custom data.
        name = prim and next((p.GetPrimvarName() for p in UsdGeom.PrimvarsAPI(prim).GetPrimvars()
                              if p.GetAttr().GetCustomDataByKey('Maya:name') == cmds.getAttr(plug)), None)
        if not name or name == 'st':
            continue
        for place in cmds.listConnections(chooser, source=False, type='place2dTexture') or ():
            for node in cmds.listConnections(place, source=False, type='file') or ():
                sets[node] = name
    return sets


def materials(stage, scene, textures):
    """The render settings of the stage's materials, and their paths by shading group."""
    settings, paths = {}, {}
    groups = {usd_name(g): g for g in cmds.ls(type='shadingEngine')}
    uv_sets = _uv_sets(stage)
    for prim in [p for p in stage.Traverse() if p.IsA(UsdShade.Material)]:
        group = groups.get(prim.GetName())
        if group:
            paths[group] = prim.GetPath()
        # Arnold's own slot of the shading group wins, as in Arnold.
        source = group and (scene.source(group, 'aiSurfaceShader') or scene.source(group, 'surfaceShader'))
        if not source:
            continue
        shader = source[0]
        terminals = moonray_materials.material(scene, textures, uv_sets, str(prim.GetPath()), shader, group)
        if not terminals:
            scene.warn(f'{shader}: {scene.kind(shader)} is not supported' + (
                ', using the UsdPreviewSurface MayaUSD makes of it' if prim.GetChildren() else ': rendered grey'))
            continue
        settings[f'moonray:material:{prim.GetPath()}'] = json.dumps(terminals)
        material = UsdShade.Material(prim)
        if not material.GetSurfaceOutput().HasConnectedSource():
            # USD hands an empty material to no renderer, and the setting would have nothing to apply to.
            preview = UsdShade.Shader.Define(stage, prim.GetPath().AppendChild('preview'))
            preview.SetShaderId('UsdPreviewSurface')
            material.CreateSurfaceOutput().ConnectToSource(preview.ConnectableAPI(), 'surface')
    return settings, paths


# Objects

RENDER_STATS = {
    'primaryVisibility': ('visible_in_camera',),
    'castsShadows': ('visible_shadow',),
    'visibleInReflections': ('visible_glossy_reflection', 'visible_mirror_reflection'),
    'visibleInRefractions': ('visible_glossy_transmission', 'visible_mirror_transmission'),
}


def write_objects(stage, scene, materials):
    """materials: shading group to material path."""
    for node in cmds.ls(dagObjects=True, allPaths=True, long=True):
        if cmds.getAttr(node + '.template') or cmds.getAttr(node + '.overrideEnabled') and (
                not cmds.getAttr(node + '.overrideVisibility') or cmds.getAttr(node + '.overrideDisplayType') == 1):
            prim = _prim(stage, node) if cmds.objectType(node, isAType='shape') else \
                stage.GetPrimAtPath(usd_name(node))
            if prim and prim.IsA(UsdGeom.Imageable):
                _set(prim, 'visibility', Sdf.ValueTypeNames.Token, 'invisible')
    for curve in cmds.ls(type='nurbsCurve', allPaths=True, long=True) or ():
        prim = _prim(stage, curve)
        if prim and scene.get(curve, 'aiRenderCurve'):
            UsdGeom.PrimvarsAPI(prim).CreatePrimvar('widths', Sdf.ValueTypeNames.FloatArray, 'constant').Set(
                Vt.FloatArray([scene.get(curve, 'aiCurveWidth', 0.01)]))
        elif prim and prim.IsA(UsdGeom.Curves):
            prim.SetTypeName('Xform')  # not hidden: geometry can be below it, as with rig controls
    for shape in cmds.ls(type=('mesh', 'nurbsSurface'), allPaths=True, long=True, noIntermediate=True) or ():
        prim = _prim(stage, shape)
        if not prim:
            continue
        if prim.IsInstance():
            # MayaUSD leaves an instance's material out. A material each, but none for single faces.
            group = next(iter(cmds.listSets(object=shape, type=1) or ()), None)
            if group in materials:
                UsdShade.MaterialBindingAPI.Apply(prim).Bind(UsdShade.Material.Get(stage, materials[group]))
            prim = next((p for spec in prim.GetPrimStack() for p in stage.GetPrimAtPath(spec.path).GetAllChildren()
                         if not spec.path.HasPrefix(prim.GetPath()) and p.IsA(UsdGeom.Gprim)), None)
            if not prim:
                continue
        primvars = UsdGeom.PrimvarsAPI(prim)
        for stat, names in RENDER_STATS.items():
            if not cmds.getAttr(f'{shape}.{stat}'):
                for name in names:
                    primvars.CreatePrimvar('moonray:' + name, Sdf.ValueTypeNames.Bool, 'constant').Set(False)
        if cmds.nodeType(shape) == 'mesh' and (cmds.getAttr(shape + '.displaySmoothMesh') or
                                               scene.get(shape, 'aiSubdivType') == 1):
            _smooth(prim, scene, shape, primvars)


def _smooth(prim, scene, shape, primvars):
    """The smooth mesh preview, or Arnold's Catclark subdivision, as a subdivision surface."""
    mesh = UsdGeom.Mesh(prim)
    mesh.CreateSubdivisionSchemeAttr().Set('catmullClark')
    if not cmds.getAttr(shape + '.displaySmoothMesh'):
        level = scene.get(shape, 'aiSubdivIterations')
    elif cmds.getAttr(shape + '.useSmoothPreviewForRender'):
        level = cmds.getAttr(shape + '.smoothLevel')
    else:
        level = cmds.getAttr(shape + '.renderSmoothLevel')
    level = min(level, 7)
    primvars.CreatePrimvar('moonray:mesh_resolution', Sdf.ValueTypeNames.Float, 'constant').Set(float(2 ** level))
    selection = om.MSelectionList()
    selection.add(shape)
    function = om.MFnMesh(selection.getDagPath(0))

    def values(read):
        try:
            return read()
        except RuntimeError:  # none on this mesh
            return (), ()

    edges, creases = values(function.getCreaseEdges)
    if len(edges):
        mesh.CreateCreaseIndicesAttr().Set(Vt.IntArray([v for e in edges for v in function.getEdgeVertices(e)]))
        mesh.CreateCreaseLengthsAttr().Set(Vt.IntArray([2] * len(edges)))
        mesh.CreateCreaseSharpnessesAttr().Set(Vt.FloatArray(list(creases)))
    vertices, corners = values(function.getCreaseVertices)
    if len(vertices):
        mesh.CreateCornerIndicesAttr().Set(Vt.IntArray(list(vertices)))
        mesh.CreateCornerSharpnessesAttr().Set(Vt.FloatArray(list(corners)))


def write_names(stage, scene, materials):
    """Maya's names of the objects and materials by prim path, for Cryptomatte (moonray_translate.py)."""
    objects = {}
    for shape in cmds.ls(type=('mesh', 'nurbsSurface', 'nurbsCurve'), allPaths=True, long=True,
                         noIntermediate=True) or ():
        prim = _prim(stage, shape)
        if prim:
            objects[str(prim.GetPath())] = cmds.ls(shape.rpartition('|')[0])[0]  # the shortest unique name
    shaders = {path: scene.source(group, 'aiSurfaceShader') or scene.source(group, 'surfaceShader')
               for group, path in materials.items()}
    shaders = {path: usd_name(shader[0]) for path, shader in shaders.items() if shader}
    layer = stage.GetRootLayer()
    # The delegate's id of faces with their own material is the name of their subset.
    for subset in [p for p in stage.TraverseAll() if p.IsA(UsdGeom.Subset)]:
        name = shaders.get(UsdShade.MaterialBindingAPI(subset).GetDirectBinding().GetMaterialPath())
        path = name and subset.GetPath().ReplaceName(name)
        if path and not stage.GetPrimAtPath(path):
            edit = Sdf.BatchNamespaceEdit()
            edit.Add(subset.GetPath(), path)
            layer.Apply(edit)
    layer.customLayerData = {**layer.customLayerData, 'moonray': json.dumps({
        'CryptoObject': objects, 'CryptoMaterial': {str(path): name for path, name in shaders.items()}})}


# Lights

def write_lights(stage, scene, textures):
    known = set(cmds.allNodeTypes())
    geometry = set(cmds.ls(geometry=True, allPaths=True, long=True, noIntermediate=True) or ())
    for mesh in cmds.ls(type='mesh', long=True, noIntermediate=True) or ():
        if scene.get(mesh, 'aiTranslator') == 'mesh_light':
            scene.warn(f"{mesh}: the Arnold translator mesh_light is not supported, use Arnold's Mesh Light")
    for shape in cmds.ls(type=[t for t in moonray_lights.LIGHTS if t in known], long=True) or ():
        prim = _mesh_light(stage, scene, shape) if cmds.nodeType(shape) == 'aiMeshLight' else _prim(stage, shape)
        if prim:
            _light(prim, *moonray_lights.light(scene, textures, shape))
            light = UsdLux.LightAPI(prim)
            _link(stage, light.GetLightLinkCollectionAPI(), shape, geometry, shadow=False)
            _link(stage, light.GetShadowLinkCollectionAPI(), shape, geometry, shadow=True)


def _link(stage, collection, light, geometry, shadow):
    """Maya's light or shadow links, unless the light has all the geometry."""
    linked = cmds.lightlink(query=True, light=light, shadow=shadow) or ()
    linked = geometry.intersection(cmds.ls(linked, long=True, allPaths=True) if linked else ())
    if linked == geometry:
        return
    targets = {prim.GetPath() for prim in (_prim(stage, shape) for shape in linked) if prim}
    collection.CreateIncludeRootAttr(False)
    collection.CreateIncludesRel().SetTargets(sorted(targets))


def _mesh_light(stage, scene, shape):
    """A prim for an aiMeshLight, which MayaUSD leaves out, with its mesh as moonray:geometry (moonray_translate.py)."""
    mesh = scene.source(shape, 'inMesh')
    target = mesh and cmds.nodeType(mesh[0]) == 'mesh' and _prim(stage, cmds.ls(mesh[0], long=True)[0])
    selection = om.MSelectionList()
    selection.add(shape)
    if not selection.getDagPath(0).isVisible():
        return None
    if not target or target.IsInstance():
        scene.warn(f'{shape}: a mesh light needs a mesh of its own, not an instance')
        return None
    if UsdGeom.Imageable(target).ComputeVisibility() != 'invisible':
        # MoonRay takes no mesh that renders too. Arnold's mesh lights hide theirs unless told not to.
        path = target.GetPath().ReplaceName(target.GetName() + '_moonray_light')
        Sdf.CopySpec(stage.GetRootLayer(), target.GetPath(), stage.GetRootLayer(), path)
        target = stage.GetPrimAtPath(path)
        _set(target, 'visibility', Sdf.ValueTypeNames.Token, 'invisible')
    # At the root: the mesh has the transform.
    prim = stage.DefinePrim('/moonray_' + usd_name(shape)[1:].replace('/', '_'))
    prim.CreateRelationship('moonray:geometry').SetTargets([target.GetPath()])
    return prim


def _light(prim, schema, attributes):
    prim.SetTypeName(schema)
    for name, value in attributes.items():
        if name == 'inputs:texture:file':
            _set(prim, name, Sdf.ValueTypeNames.Asset, Sdf.AssetPath(value))
        elif name == 'moonray:class':
            _set(prim, name, Sdf.ValueTypeNames.Token, value)
        else:
            _set(prim, name, TYPES[type(value)], value)


# Camera

def write_camera(stage, scene, camera, aspect, shutter):
    shape = next(c for c in [camera, *(cmds.listRelatives(camera, shapes=True, fullPath=True) or ())]
                 if cmds.nodeType(c) == 'camera')
    selection = om.MSelectionList()
    selection.add(shape)
    function = om.MFnCamera(selection.getDagPath(0))
    if any(cmds.getAttr(f'{shape}.{a}') != v for a, v in (
            ('preScale', 1), ('postScale', 1), ('filmTranslateH', 0), ('filmTranslateV', 0), ('filmRollValue', 0))):
        scene.warn(f'{shape}: Pre Scale, Post Scale, Film Translate and Film Roll are not supported')
    pan_zoom = function.panZoomEnabled and function.renderPanZoom
    # Tenths of a scene unit, as USD has them, at the focal length.
    scale = 10.0
    if not function.isOrtho():
        scale = function.focalLength / function.nearClippingPlane
    left, right, bottom, top = (x * scale for x in function.getViewingFrustum(aspect, False, True, pan_zoom))
    prim = _prim(stage, shape)
    for name, value in (('horizontalAperture', right - left), ('horizontalApertureOffset', (left + right) / 2),
                        ('verticalAperture', top - bottom), ('verticalApertureOffset', (bottom + top) / 2)):
        _set(prim, name, Sdf.ValueTypeNames.Float, value)
    for name, value in (('shutter:open', -shutter), ('shutter:close', shutter)):
        _set(prim, name, Sdf.ValueTypeNames.Double, value)


def complete(stage, camera, aspect, shutter, oiiotool, env):
    """Fix a stage mayaUSDExport made of the current scene. Returns the render settings that belong to it."""
    scene = Scene()
    textures = Textures(scene, oiiotool, env)
    settings, paths = materials(stage, scene, textures)
    write_objects(stage, scene, paths)
    write_names(stage, scene, paths)
    write_lights(stage, scene, textures)
    write_camera(stage, scene, camera, aspect, shutter)
    textures.write()
    return settings
