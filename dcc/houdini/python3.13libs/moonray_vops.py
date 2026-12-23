"""What the Tab menu's MoonRay tools in material networks do (toolbar/MoonRayTools.shelf, and the tool in each MoonRay VOP).

Better values than MoonRay's defaults are set here, when somebody makes a node. They are not the defaults of the parameters:
Houdini doesn't write those to USD, and nodes in saved scenes would change. Pasted, duplicated and loaded nodes don't come
through here, nor do nodes made by scripts."""
import json

import hou
import voptoolutils

# Node names and keywords for the Tab menu in a builder: MoonRay's nodes, the MaterialX nodes that hdMoonray renders, and what
# a subnet needs. ^ leaves a name out. Houdini doesn't ask any mask about tools that belong to no node type, so some of Karma's
# and Labs' still show, as in SideFX's own builders.
MASK = ' '.join((
    'moonray ^hmtlx* ^mtlxLama* ^mtlxUsd* ^mtlx*_bsdf ^mtlx*_edf ^mtlx*_vdf ^mtlx*_bsdf_* ^mtlx*light ^mtlxgltf* ^mtlxdisney* '
    '^mtlxflake* ^mtlx*hair* ^mtlxstandard_surface_to_* ^mtlxopen_pbr_surface_to_* ^mtlxopen_pbr_anisotropy ^mtlxsurface* '
    '^mtlxvolume* ^mtlxthin_surface ^mtlxgooch_shade ^mtlxdisplacement ^mtlxlayer ^mtlxartistic_ior ^mtlxblackbody ^mtlxramp '
    '^mtlxramp_gradient ^mtlxfract ^mtlxfractal2d ^mtlxfacingratio ^mtlxviewdirection ^mtlxlatlongimage '
    '^mtlxtriplanarprojection ^mtlxcurveadjust ^mtlxcreatematrix* ^mtlxarrayappend ^mtlxand ^mtlxor ^mtlxxor ^mtlxnot '
    '^mtlxif*bool ^mtlxgeompropvalueuniform ^mtlxdot ^mtlxseparate*',
    voptoolutils.MTLX_TAB_MASK))


def set_starting_values(node):
    """Sets the better values for new nodes that scripts/houdini_vops.py put in the asset."""
    section = node.type().definition().sections().get('StartingValues')
    for name, value in json.loads(section.contents() if section else '{}').items():
        parm = node.parmTuple(name)
        if parm.parmTemplate().type() == hou.parmTemplateType.Ramp:
            keys, values = zip(*value)
            parm[0].set(hou.Ramp([hou.rampBasis.Constant] * len(keys), keys, values))
        else:
            parm.set(value if isinstance(value, list) else [value])


def prepare(node):
    set_starting_values(node)
    node.setInputGroupExpanded(None, False)
    if '' in node.inputGroupNames():  # the inputs outside folders, the most used ones: in a group of their own, "Other"
        node.setInputGroupExpanded('', True)
    return node


def create(kwargs, node_type):
    """A new node, for a tool."""
    return prepare(voptoolutils.genericTool(kwargs, node_type))


def create_material(kwargs, node_type):
    """A new node that is a material by itself, next to the builders of a Material Library."""
    node = create(kwargs, node_type)
    node.setMaterialFlag(True)
    return node


def create_builder(kwargs, root='Vop::DW_MOONRAY::DwaBaseMaterial::1', name='moonraymaterial'):
    """A new subnet for a MoonRay material, with a first shader, for a tool."""
    return build(voptoolutils.genericTool(kwargs, 'subnet', name), root)


def build(subnet, root='Vop::DW_MOONRAY::DwaBaseMaterial::1'):
    """Turns a new subnet into a MoonRay Material Builder: a surface, a displacement and a volume output, and a new node of
    type root connected to its output."""
    voptoolutils._addMtlSubnetParms(subnet, MASK, 'moonray', 'MoonRay Material Builder')
    subnet.node('suboutput1').destroy()
    subnet.node('subinput1').setName('inputs')
    subnet.node('inputs').setPosition(hou.Vector2(-5, 0))
    shader = prepare(subnet.createNode(root))
    shader.setPosition(hou.Vector2(0, 0))
    for i, (terminal, data_type, color) in enumerate((('surface', 'surface', (0.89, 0.69, 0.6)),
                                                      ('displacement', 'displacement', (0.6, 0.69, 0.89)),
                                                      ('volume', 'atmosphere', (0.69, 0.89, 0.6)))):
        output = subnet.createNode('subnetconnector', f'{terminal}_output')
        types = output.parm('parmtype')
        output.setParms({'parmname': terminal, 'parmlabel': terminal.title(), 'connectorkind': 1, 'useasparmdefiner': 0,
                         'parmtype': types.menuItems().index(data_type)})
        output.setColor(hou.Color(color))
        output.setPosition(hou.Vector2(4, -1.5 * i))
        if terminal == shader.outputNames()[0]:
            output.setInput(0, shader)
    subnet.setMaterialFlag(True)
    return subnet
