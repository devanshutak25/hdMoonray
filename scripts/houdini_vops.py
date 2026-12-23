r"""Give MoonRay's VOPs in Houdini organised panels, readable labels, help and a place in the Tab menu.

    rebuild(data)    an upstream VOP HDA as bytes (after stage_houdini.fix_hda) -> the HDA we ship
    python scripts/houdini_vops.py <folder>    rebuilds the upstream HDAs in a folder, in place

The panels come from the Blender extension's tables: shader_nodes.json (MoonRay's own metadata) and node_layout.py, merged
by catalogue.py. Only what differs in Houdini is here.

This edits the text sections of the HDAs and needs no Houdini. Don't save them from Houdini instead: with an Indie or
Apprentice license it marks what it writes as non-commercial.
Names of node types, parameters and connectors, and the parameters' defaults, stay: scenes and the USD they write depend on
them. Houdini doesn't write a parameter at its default, so another default would only show in the panel, not in the render.
Better values for new nodes are in the section StartingValues, which dcc/houdini/python3.13libs/moonray_vops.py applies when a
node is made from the Tab menu."""
import importlib
import json
import re
import struct
import sys
import types
from pathlib import Path
from xml.sax.saxutils import escape

EXTENSION = Path(__file__).resolve().parents[1] / 'dcc/blender/moonray_hydra'

# MoonRay has no such class any more. The nodes stay for the scenes that have them.
OBSOLETE = {'BaseMaterial', 'ColorCorrectNukeMap', 'GlitterFlakeMaterial_v2', 'MacroFlakeMaterial', 'NoiseMap',
            'NoiseWorleyMap'}
TITLES = {'LODMap': 'LOD Map', 'ListMap': 'List Map', 'OpMap': 'Math Map', 'OpSqrtMap': 'Square Root Map',
          'OpenVdbMap': 'OpenVDB Map', 'VdbVolume': 'VDB Volume', 'UVTransformMap': 'UV Transform Map',
          'ColorCorrectHsvMap': 'Color Correct HSV Map', 'ColorCorrectTMIMap': 'Color Correct TMI Map',
          'HsvToRgbMap': 'HSV to RGB Map', 'RgbToHsvMap': 'RGB to HSV Map', 'RgbToLabMap': 'RGB to Lab Map',
          'FloatToRgbMap': 'Float to RGB Map', 'RgbToFloatMap': 'RGB to Float Map', 'NormalToRgbMap': 'Normal to RGB Map',
          'RgbToNormalMap': 'RGB to Normal Map', 'MultiChannelToFloatMap': 'Multi Channel to Float Map',
          'NoiseWorleyMap': 'Worley Noise Map', 'ProjectTriplanarUdimMap': 'Project Triplanar UDIM Map',
          'ExtraAovMap': 'Extra AOV Map', 'SwitchMaterial': 'Switch Material (Any)',
          'RgbToFloatDisplayFilter': 'RGB to Float Display Filter', 'RgbToHsvDisplayFilter': 'RGB to HSV Display Filter',
          'DofDisplayFilter': 'Depth of Field Display Filter', 'OpDisplayFilter': 'Math Display Filter'}
# Attributes that name another object of the scene. hdMoonray takes no node path for them.
LINKS = {'camera', 'object', 'object_space', 'openvdb_geometry', 'projector', 'sss_trace_set'}

# Slider ranges in place of MoonRay's own: (class, attribute) -> (min, max).
BETTER_RANGES = {('DwaMixMaterial', 'mix'): (0, 1)}  # MoonRay's 0 to 63 is for Remap Mix to Inputs off
# Slider ranges where neither MoonRay nor node_layout.py has one: the first pattern that matches the whole name. They only
# set the slider, any value can be typed.
RANGES = [(re.compile(p), r) for p, r in (
    (r'.*refractive_index|ior', (1, 3)),
    (r'.*(rotation|_angle)|angle|hue|hue_shift', (-180, 180)),
    (r'crease_threshold', (0, 180)),
    (r'.*(offset\d|_shift)|brightness|contrast|saturation|window_.*|height|zero_value|F\d|exposure', (-1, 1)),
    (r'mip_bias', (-1, 10)),
    (r'choice', (0, 63)),
    (r'random_seed', (0, 10000)),
    (r'.*seed', (0, 1000)),
    (r'max_level|lacunarity|minkowski_number|num_\w_tiles', (1, 10)),
    (r'bake_divisions', (1, 500)),
    (r'focal_length', (10, 200)),
    (r'tolerance|ink_.*', (0, 0.1)),
    (r'.*glitter_density', (0, 200)),
    (r'presence|.*_dial|.*(mult|scale_)\d|persistence|power|bound_padding|smoothstep_.*|clamp_.*|(input|output)_(min|max)|'
     r'input\d*|[RGB]|scalar_value|iridescence|fallback_glitter_.*|scattering_radius|start|stop|mix', (0, 1)),
)]
DEGREES = re.compile(r'.*(rotation|_angle)|angle|rotate|flow_angle')
LENGTHS = re.compile(r'.*scattering_radius|bake_voxel_size|bound_padding|.*glitter_size_[AB]')
# Houdini cuts labels longer than this in a narrow pane.
LABEL_LENGTH = 24
LABELS = [(re.compile(p), text) for p, text in (
    (r'.*record_reflected_cryptomatte', 'Reflected Cryptomatte'),
    (r'.*record_refracted_cryptomatte', 'Refracted Cryptomatte'),
    (r'diffuse_transmission_blending_behavior', 'Transmission Blending'),
    (r'resolve_self_intersections', 'Self Intersections'),
    (r'use_independent_.*_roughness', 'Own Roughness'),
    (r'independent_.*_roughness', 'Roughness'),
    (r'use_independent_transmission_refractive_index', 'Own Refractive Index'),
    (r'independent_transmission_refractive_index', 'Refractive Index'),
    (r'use_independent_weft_attributes', 'Own Weft Settings'),
    (r'use_independent_front_and_back_hair_color', 'Own Front and Back Color'),
    (r'glitter_color_(hue|saturation|value)_variation', r'\1 Variation'),
    (r'glitter_texture_orientation_randomness', 'Texture Rotation'),
    (r'glitter_approximate_for_secondary_rays', 'Approximate in Bounces'),
    (r'glitter_compensate_reference_space_deformation', 'Compensate Deformation'),
    (r'iridescence_ramp_interpolation_mode', 'Ramp Color Space'),
    (r'use_UVs_for_thread_direction', 'Threads Follow UVs'),
    (r'fallback_specular_model', 'Specular Model'),
    (r'fallback_outer_specular_model', 'Outer Specular Model'),
    (r'fallback_clearcoat_use_bending', 'Clearcoat Bending'),
    (r'fallback_prevent_light_culling', 'Prevent Light Culling'),
    (r'.*use_input_vectors_for_stretch', 'Stretch by Input U and V'),
    (r'.*enable_indirect_reflections', 'Indirect Reflections'),
    (r'.*indirect_reflections_(intensity|roughness)', r'Indirect \1'),
    (r'direct_transmission_saturation', 'Direct Saturation'),
    (r'show_primary_specular|show_secondary_specular', 'Enable Specular'),
    (r'enable_sss_input_normal', 'Use Normal Map'),
    (r'surface_opacity_threshold', 'Opacity Threshold'),
    (r'invert_attenuation_color', 'Invert Color'),
    (r'input_texture_coordinates', 'Input Coordinates'),
    (r'use_per_channel_.*', 'Per Channel'),
    (r'use_default_value_when_missing', 'Use Default Value'),
    (r'use_custom_window_coordinates', 'Custom Window'),
    (r'project_on_outward_surfaces', 'On Outward Surfaces'),
    (r'project_on_inward_surfaces', 'On Inward Surfaces'),
    (r'concatenate_instance_level_transforms', 'Concatenate Levels'),
)]
# Labels of menu entries that catalogue.nice() can't make out of MoonRay's word.
CHOICES = {'[0,1]': '0 to 1', '[-1,1]': '-1 to 1', 'dpds': 'dP/ds', 'dpdt': 'dP/dt', 'dnds': 'dN/ds', 'dndt': 'dN/dt',
           'dSdx/dSdy': 'dS/dx, dS/dy', 'dTdx/dTdy': 'dT/dx, dT/dy', 'vec2f': '2 Floats', 'vec3f': '3 Floats', 'int': 'Integer',
           'motionvec': 'Motion Vector', 'uxv': 'U x V', 'uxv_ramp': 'U x V Ramp', 'tbn': 'TBN', 'tnb': 'TNB',
           'P/N': 'Position and Normal', 'ref_P/ref_N': 'Reference (ref_P, ref_N)', 'TRS': 'Transform',
           'input_position/input_normal': 'Input Position and Normal', 'r': 'Red', 'g': 'Green', 'b': 'Blue',
           'abs': 'Absolute', 'acos': 'Arccosine', 'ceil': 'Round Up', 'floor': 'Round Down', 'op1': 'Operand 1',
           'op2': 'Operand 2', 'invert op1': 'Invert Operand 1', 'normalize op1': 'Normalize Operand 1', 'xor': 'Xor',
           'from OpenVdbGeometry': 'From OpenVDB Geometry', 'clearcoat/moisture specular': 'Clearcoat or Moisture'}
ORDER = re.compile(r'(?=.*x)(?=.*y)(?=.*z)[xyz]{3}|(?=.*t)(?=.*r)(?=.*s)[trs]{3}')
HELP = {
    'AttributeMap': {'map_type': 'What to read: a primitive attribute by its name, or a value of the shading point'},
    'CheckerboardMap': {'color_A': 'Color of the first tile, and of every second one',
                        'color_B': 'Color of the tiles between those of Color A'},
    'ColorCorrectLegacyMap': {'input': 'Color to correct'},
    'DebugMap': {'input_normal': 'Normal map to show', 'map_type': 'Value of the shading point to show as a color',
                 'checkerboard': 'Show a checkerboard over it',
                 'input_normal_dial': 'Strength of the normal map: 0 ignores it, 1 uses it in full'},
    'DistortNormalMap': {'input_texture_coordinates': 'Texture coordinates of the noise, used when Texture Space is set to '
                                                      'input coordinates'},
    'HairDiffuseMaterial': {'hair_color': 'Color of the hair'},
    'HairMaterial_v3': {'fresnel_type': 'How reflection grows towards grazing angles',
                        'cuticle_layer_thickness': 'Thickness of the scales around the hair'},
    'HairToonMaterial': {'hair_color': 'Color of the hair',
                         **{f'specular_{k}_tint': f'Color of highlight {k}' for k in (1, 2, 3)}},
    'ImageMap': {'texture': "Image file. MoonRay reads tiled, mip-mapped images: others are converted in a cache before the "
                            "render. <UDIM> in the name becomes the number of the tile; Scale, Offset and Wrap Around have "
                            "no effect then"},
    'MultiChannelToFloatMap': {'input': 'Color or vector to take one channel of'},
    'OpSqrtMap': {'input': 'Value to take the square root of, for each channel'},
    'WireframeMap': {'line_color': 'Color of the lines', 'fill_color': 'Color between the lines'},
}
# Conditions MoonRay's metadata lacks: (attributes, the attribute and value they need, op: != is needed, == is excluded).
# They apply in every class that has the other attribute.
NEEDS = [(re.compile(p), other, op, value) for p, other, op, value in (
    (r'default_color', 'use_default_color_when_missing', '!=', '1'),
    (r'default_value', 'use_default_value_when_missing', '!=', '1'),
    (r'input_texture_coordinates', 'texture_coordinates', '!=', '"input texture coordinates"'),
    (r'space', 'texture_coordinates', '!=', '"default state coordinates"'),
    (r'input', 'ramp_type', '!=', 'input'),
    (r'custom_kernel', 'kernel_type', '!=', 'custom'),
    (r'kernel_size', 'kernel_type', '==', 'custom'),
    (r'smoothstep', 'use_smoothstep', '!=', '1'),
    (r'clamp_(min|max)', 'clamp', '!=', '1'),
    (r'clamp_(min|max)_RGB', 'clamp_RGB', '!=', '1'),
    (r'primitive_attribute_(name|type)', 'map_type', '!=', '"primitive attribute"'),
    (r'bake_divisions', 'bake_resolution_mode', '!=', 'divisions'),
    (r'bake_voxel_size', 'bake_resolution_mode', '!=', '"voxel size"'),
    # The first textures of +X, +Y, +Z, -X, -Y, -Z, as many as there are (TriplanarTexture.cc).
    (r'positive_[yz]_.*', 'number_of_textures', '==', 'one'),
    (r'negative_[xyz]_.*', 'number_of_textures', '!=', 'six'),
)]
GLITTER_SPACE = ('Object: flakes stick to the object. Reference: flakes follow a deforming mesh; needs a ref_P attribute on '
                 'it, and renders as an error without one')
RAMP_HELP = 'Values along the ramp'
LINK_HELP = 'Not used from Houdini: hdMoonray takes no node path here'

# --- values for new nodes ---
# node_layout.py's defaults that are for Blender's Z axis up, or not wanted here.
NOT_STARTING = {'AxisAngleMap': {'rotation_axis'}, 'DirectionalMap': {'custom_direction'}, 'GradientMap': {'start', 'end'},
                'ProjectSphericalMap': {'rotate', 'scale'}, 'VdbVolume': {'incandescence_gain_mult'}}
ALL_NOT_STARTING = {'rotate'}
# Ramps: [position, value] for each point. shortcut: as many points as MoonRay's default, because hdMoonray can't read the
# interpolation Houdini writes and MoonRay refuses a ramp whose lists differ in length; free once Material.cc reads it.
STARTING_RAMPS = {'DwaToonMaterial': {
    'ramp': [[0, [1, 1, 1]], [0.25, [0.75] * 3], [0.75, [0.25] * 3], [1, [0, 0, 0]]],
    'toon_specular_ramp': [[0, 1], [0.1, 0], [0.5, 0], [1, 0]]}}


# --- an HDA file: an index of named sections, then the sections. An operator is a section that is such a file itself ---
def read_sections(data):
    if data[:12] != b'INDX' + bytes(8):
        raise ValueError('not an HDA')
    count, at, found = struct.unpack_from('>I', data, 12)[0], 16, []
    for _ in range(count):
        n = struct.unpack_from('>I', data, at)[0]
        found.append((data[at + 4:at + 4 + n].decode(), *struct.unpack_from('>III', data, at + 4 + n)))
        at += 16 + n
    return [[name, data[at + start:at + start + size], time] for name, start, size, time in found]


def write_sections(sections):
    index, at = [b'INDX' + bytes(8) + struct.pack('>I', len(sections))], 0
    for name, data, time in sections:
        index.append(struct.pack('>I', len(name)) + name.encode() + struct.pack('>III', at, len(data), time))
        at += len(data)
    return b''.join(index + [data for _, data, _ in sections])


# --- a dialog script: Houdini writes one item a line, and closes a block at the indent it opened it ---
def quoted(text):
    return '"' + text.replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\n') + '"'


def blocks(lines):
    """[(keyword, lines inside)] of the blocks in lines; lines outside blocks are left out."""
    found, i = [], 0
    while i < len(lines):
        m = re.fullmatch(r'(\s*)(\w+)\s*\{', lines[i])
        if not m:
            i += 1
            continue
        end = next(j for j in range(i + 1, len(lines)) if lines[j] == m[1] + '}')
        found.append((m[2], lines[i + 1:end]))
        i = end + 1
    return found


class Parm:
    """A parameter's block, or a multiparm's with those in it."""

    def __init__(self, keyword, lines):
        self.keyword = keyword
        indent = min(len(line) - len(line.lstrip()) for line in lines if line.strip())
        self.lines = [line[indent:] for line in lines]
        self.name = self.value('name').strip('"')
        self.type = self.value('type')
        self.hidden = 'invisible' in self.lines

    def _find(self, *keys):
        """Index of the last line with one of these keys, not inside a multiparm's parameters; None if there's none."""
        return max((i for i, line in enumerate(self.lines) if re.match(rf'({"|".join(keys)})(\s|$)', line)), default=None)

    def value(self, key):
        i = self._find(key)
        return '' if i is None else self.lines[i][len(key):].strip()

    def set(self, key, text):
        new = f'{key:<8}{text}' if len(key) < 8 else f'{key} {text}'
        i = self._find(key)
        if i is None:
            self.lines.insert(self._find('name', 'label', 'type', 'size', 'default', 'help') + 1, new)
        else:
            self.lines[i] = new

    def drop(self, key):
        if (i := self._find(key)) is not None:
            del self.lines[i]

    def tag(self, name, value):
        self.lines.append(f'parmtag {{ "{name}" "{value}" }}')

    def label_choices(self):
        inside = False
        for i, line in enumerate(self.lines):
            inside = line == 'menu {' or inside and line != '}'
            if inside and (m := re.fullmatch(r'(    "([^"]*)"\s+)"[^"]*"', line)):
                self.lines[i] = m[1] + quoted(choice_label(m[2]))

    def hide(self):
        if not self.hidden:
            self.lines.insert(self._find('label', 'type') + 1, 'invisible')
            self.hidden = True

    def text(self, indent):
        pad = ' ' * indent
        return [f'{pad}{self.keyword} {{', *(f'{pad}    {line}' if line else '' for line in self.lines), pad + '}']


def folder_sets(lines):
    """Names of the parameters Houdini makes for the folders in lines: one for each row of tabs, one for a collapsible."""
    names, in_row = [], False
    for keyword, inner in blocks(lines):
        if keyword.startswith('group'):
            if keyword != 'group' or not in_row:
                names.append(Parm(keyword, inner).name)
            names += folder_sets(inner)
        in_row = keyword == 'group'
    return names


def parms(lines):
    """Every parameter in lines, without the folders they are in."""
    for keyword, inner in blocks(lines):
        if keyword.startswith('group'):
            yield from parms(inner)
        elif keyword in ('parm', 'multiparm'):
            yield Parm(keyword, inner)
        else:
            raise ValueError(f'dialog script: {keyword}?')


# --- the panels ---
def _catalogue():
    package = types.ModuleType('moonray_hydra')  # a stand-in: its real __init__.py registers with Blender
    package.__path__ = [str(EXTENSION)]
    sys.modules.setdefault('moonray_hydra', package)
    catalogue = importlib.import_module('moonray_hydra.catalogue')
    shaders = dict(catalogue.SHADERS)
    for raw in json.loads((EXTENSION / 'display_filters.json').read_text()):
        shaders[raw['class']] = catalogue.Shader({**raw, 'kind': 'map'}, set())
        shaders[raw['class']].kind = 'filter'
    return catalogue, shaders


catalogue, SHADERS = _catalogue()


def title(name):
    """Node label of a MoonRay class: DwaVelvetMaterial_v2 -> MoonRay Velvet Material."""
    base = re.sub(r'_v\d+$', '', name)
    text = TITLES.get(base) or re.sub(r'(?<=[a-z0-9])(?=[A-Z])', ' ', re.sub(r'^Dwa', '', base))
    legacy = name in SHADERS and SHADERS[name].legacy
    return f'MoonRay {text}' + (' (Obsolete)' if name in OBSOLETE else ' (Legacy)' if legacy else '')


def menu(name):
    """Tab submenu below MoonRay, None: not in the menu. hdMoonray reads display filters from AOVs only, so the nodes
    have no effect."""
    if name in OBSOLETE or SHADERS[name].kind == 'filter':
        return None
    if SHADERS[name].legacy:
        return 'Legacy'
    return 'Projection' if name.startswith('Project') and SHADERS[name].kind == 'map' else SHADERS[name].category


def condition(shader, name):
    """MoonRay's conditions on an attribute as Houdini's disablewhen. Menus here hold MoonRay's enum names."""
    clauses = []
    for clause in shader.conditions(name):
        terms = []
        for other, op, value in clause:
            c = shader.attrs[other]
            if 'enum' in c:
                value = next((k for k, n in c['enum'] if value in (k, str(n))), value)
                value = f'"{value}"' if ' ' in value else value
            elif c['type'] == 'Bool':
                value = '1' if value.lower() in ('1', 'true') else '0'
            terms.append(f'{other} {op} {value}')
        clauses.append('{ ' + ' '.join(terms) + ' }')
    for pattern, other, op, value in NEEDS:
        c = shader.attrs.get(other)
        if c and pattern.fullmatch(name) and (c['type'] == 'Bool' or value.strip('"') in dict(c['enum'])):
            clause = f'{{ {other} {op} {value} }}'
            clauses += [clause] if clause not in clauses else []
    for a in shader.attrs.values():  # "Enables 'gain' and 'offset_adjust' parameters"
        if a['type'] == 'Bool' and re.match("Enables '.*parameter", a['comment']) and f"'{name}'" in a['comment']:
            clauses.append(f"{{ {a['name']} != 1 }}")
    return ' '.join(clauses)


def attribute_help(name, a):
    n = a['name']
    if n == 'glitter_space':
        return GLITTER_SPACE
    text = HELP.get(name, {}).get(n) or a['comment']
    if not text and re.fullmatch(r'input\d+', n):
        text = f'Used when Choice is {n[5:]}'
    text = re.sub(r'\s+', ' ', text).strip()
    if a['type'] in ('Float', 'Int', 'Vec3f', 'Vec3d') and 'enum' not in a:
        for pattern, unit in ((DEGREES, 'degrees'), (LENGTHS, 'scene units')):
            if pattern.fullmatch(n) and not re.search('degree|scene unit', text):
                text = f'{text.rstrip(".")}. In {unit}'
    return text[:1].upper() + text[1:]


def label(shader, a):
    n = a['name']
    for pattern, text in LABELS:
        if m := pattern.fullmatch(n):
            return catalogue.nice(m.expand(text)) if '\\' in text else text
    if n == 'gamma' and 'enum' in a:
        return 'Decode sRGB'
    text = shader.input_label(n)
    if a['type'] == 'Bool':
        text = re.sub(r'^Show ', 'Enable ', text) if n in shader.toggles.values() else text
        if text.endswith(' Enabled'):
            text = 'Enable ' + text[:-8]
    return text


def choice_label(key):
    """What a menu shows for one of MoonRay's enum names."""
    if key in CHOICES:
        return CHOICES[key]
    if ORDER.fullmatch(key):
        return key.upper()
    if re.fullmatch(r'(Scale|Rot|Trans)( (Scale|Rot|Trans)){2}', key):
        return key.replace(' ', ', ').replace('Rot', 'Rotate').replace('Trans', 'Translate')
    return re.sub(r'(?<= )(Of|To|By|Or|And)(?= )', lambda m: m[0].lower(), catalogue.nice(key))


def connector_label(shader, a):
    """The label with the name of its folder where MoonRay's name has it: inputs show without their folder."""
    text, i = shader.input_label(a['name']), shader.section_of[a['name']]
    if i >= 0:
        section = shader.sections[i]
        if section.lower() in a['name'].replace('_', ' ').lower() and section.lower() not in text.lower():
            text = f'{catalogue.nice(section)} {text}'
    return text


def merge_small_folders(shader, top, folders):
    """A folder that shows a single parameter is a click for nothing: that goes to Advanced, or outside folders."""
    single = lambda i: i in folders and sum(not p.hidden for p in folders[i]) == 1
    advanced, aovs = (shader.sections.index(t) if t in shader.sections else None for t in ('Advanced', 'AOVs'))
    if advanced in folders and aovs in folders and (single(advanced) or single(aovs)):
        folders[advanced] += folders.pop(aovs)
    for i in sorted(folders):
        if single(i):
            p = next(p for p in folders[i] if not p.hidden)
            a = shader.attrs.get(p.name)
            if a:
                text, section = p.value('label').strip('"'), catalogue.nice(shader.sections[i])
                if section.lower() in p.name.lower() and section.lower() not in text.lower():
                    p.set('label', quoted(f'{section} {text}'))
            (folders[advanced] if advanced in folders and advanced != i else top).extend(folders.pop(i))


def panel(name, found, output):
    """(lines of the parameters in their folders, attribute -> connector label)."""
    shader = SHADERS[name]
    by_name = {p.name: p for p in found}
    top, folders, connectors, done = [], {}, {}, set()
    for a in shader.ordered():
        n = a['name']
        connectors[n] = connector_label(shader, a)
        p = by_name.get(n)
        if p is None:  # one of a ramp's three lists: the ramp has the tags with their names
            p = next((q for q in found if any(line.startswith('parmtag { "ramp') and line.endswith(f' "{n}" }}')
                                              for line in q.lines)), None)
            if p is None:
                raise ValueError(f'{name}.{n}: not in the HDA')
            if p.name in done:
                continue
            section = shader.sections[shader.section_of[n]] if shader.section_of[n] >= 0 else ''
            text = catalogue.nice(p.name)
            p.set('label', quoted(text[len(section) + 1:] if section and text.startswith(section + ' ') else text))
            p.set('help', quoted(RAMP_HELP))
        else:
            p.set('label', quoted(label(shader, a)))
            if p.keyword == 'parm':  # a multiparm's help is that of the parameter in it
                p.set('help', quoted(attribute_help(name, a)))
            if a.get('filename'):
                p.tag('filechooser_mode', 'read')
            p.label_choices()
            if a['type'] in ('Float', 'Int') and 'enum' not in a:
                low, high = next((r for pattern, r in RANGES if pattern.fullmatch(n)), (None, None))
                low, high = BETTER_RANGES.get((name, n), (a.get('min', low), a.get('max', high)))
                if low is not None or high is not None:
                    low = 0 if low is None else low
                    high = max(10, low + 10) if high is None else high
                    p.set('range', f'{{ {low:g} {high:g} }}')
        done.add(p.name)
        when = condition(shader, n)
        p.set('disablewhen', quoted(when)) if when else p.drop('disablewhen')
        i = shader.section_of[n]
        (folders.setdefault(i, []) if i >= 0 else top).append(p)
    for p in found:
        if p.name in done:
            continue
        if p.name == 'projection_matrix':  # a type the catalogue leaves out; MoonRay's own help and condition are good
            i = shader.section_of['projection_mode']
            (folders.setdefault(i, []) if i >= 0 else top).append(p)
            continue
        if p.name in LINKS:
            p.hide()
            if p.keyword == 'parm':
                p.set('help', quoted(LINK_HELP))
        elif p.name != output:
            raise ValueError(f'{name}.{p.name}: not in shader_nodes.json')
        top.append(p)
    merge_small_folders(shader, top, folders)
    lines = [line for p in top for line in p.text(4)]
    if all(p.hidden for p in top) and not any(not p.hidden for inside in folders.values() for p in inside):
        lines += Parm('parm', ['name    "moonray_note"', 'label   "Settings"', 'type    label',
                               'default { "None: this node only has inputs" }',
                               'parmtag { "sidefx::shader_isparm" "0" }']).text(4)
    for i, section in enumerate(shader.sections):
        inside = folders.get(i, [])
        if inside:
            lines += ['', '    groupcollapsible {', f'        name    "moonray_{re.sub(r"[^a-z0-9]+", "_", section.lower())}"',
                      f'        label   {quoted(catalogue.nice(section))}']
            if all(p.hidden for p in inside):  # only connectors: the folder groups them on the node
                lines.append('        invisibletab')
            lines += ['', *(line for p in inside for line in p.text(8)), '    }']
    return lines, connectors


def starting_values(name):
    """Values for new nodes: node_layout.py's defaults, enums by name, ramps as [[position, value], ...]."""
    shader = SHADERS.get(name)
    if not shader:
        return {}
    skip = NOT_STARTING.get(name, set()) | ALL_NOT_STARTING
    values = {}
    for n, a in shader.attrs.items():
        if 'moonray_default' in a and n not in skip and a['type'] not in catalogue.ARRAY_TYPES:
            values[n] = next(k for k, v in a['enum'] if v == a['default']) if 'enum' in a else a['default']
    return {**values, **STARTING_RAMPS.get(name, {})}


def tool(name):
    submenu = None if name in OBSOLETE else menu(name)
    # Without a context the tool is in no menu. Without a tool, Houdini would list the node under Digital Assets.
    context = '' if not submenu else f"""
    <toolMenuContext name="network">
      <contextOpType>$HDA_TABLE_AND_NAME</contextOpType>
    </toolMenuContext>
    <toolSubmenu>MoonRay/{escape(submenu)}</toolSubmenu>"""
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<shelfDocument>
  <tool name="$HDA_DEFAULT_TOOL" label="$HDA_LABEL" icon="$HDA_ICON">{context}
    <script scriptType="python"><![CDATA[import moonray_vops

moonray_vops.create(kwargs, '$HDA_NAME')]]></script>
    <keywordList>
      <keyword>moonray</keyword>
      <keyword>{escape(name)}</keyword>
    </keywordList>
  </tool>
</shelfDocument>
"""


def node_help(name, node_type):
    shader = SHADERS.get(name)
    if name in OBSOLETE:
        text = 'MoonRay no longer has this shader: it renders nothing. The node stays so that old scenes load.'
    elif shader.kind == 'filter':
        text = 'This node has no effect in Houdini: MoonRay gets display filters from AOVs, not from materials.'
    elif shader.legacy:
        text = 'An older version, for scenes that use it. New scenes: take the one without (Legacy).'
    else:
        text = {'material': 'A MoonRay material.', 'map': 'A MoonRay map: a texture or a value for the inputs of other '
                'shaders.', 'normal': 'A MoonRay normal map, for the Normal input of materials.',
                'displacement': "A MoonRay displacement, for a material builder's displacement output.",
                'volume': "A MoonRay volume shader, for a material builder's volume output."}[shader.kind]
    return f"""= {title(name)} =

#type: node
#context: vop
#internal: {node_type}

\"\"\"{text}\"\"\"

MoonRay class: `{name}`. The names of the parameters are those of its attributes.
"""


def rebuild(data):
    outer = read_sections(data)
    index = next(s for s in outer if s[0] == 'INDEX_SECTION')
    operator = outer[-1]
    sections = read_sections(operator[1])
    script = next(s for s in sections if s[0] == 'DialogScript')
    lines = script[1].decode().split('\n')
    node_type = re.search(r'^\s*name\s+(\S+)$', script[1].decode(), re.M)[1]
    _, _, base, version = node_type.split('::')
    name = base if version == '1' else f'{base}_v{version}'
    old_label = next(line for line in lines if line.startswith('    label\t"'))[11:-1]
    lines[lines.index(f'    label\t"{old_label}"')] = f'    label\t{quoted(title(name))}'
    old = struct.pack('>I', len(old_label)) + old_label.encode()
    if index[1].count(old) != 1:
        raise ValueError(f'{node_type}: no label {old_label!r} in the index')
    index[1] = index[1].replace(old, struct.pack('>I', len(title(name))) + title(name).encode())

    if name not in OBSOLETE:
        first = next(i for i, line in enumerate(lines) if re.fullmatch(r'    (parm|multiparm|group\w*) \{', line))
        last = max(i for i, line in enumerate(lines) if line == '}')
        output = next(line for line in lines if line.startswith('    output\t')).split('\t')[2]
        found = list(parms(lines[first:last]))
        body, connectors = panel(name, found, output)
        for i, line in enumerate(lines[:first]):
            m = re.fullmatch(r'(\tinput\t\S+\t(\w+)\t).*', line)
            if m and m[2] in connectors:
                lines[i] = m[1] + quoted(connectors[m[2]])
        # Which tab was open, in old scenes. Without a parameter to load it into, Houdini warns about every node.
        for old in folder_sets(lines[first:last]):
            body += ['', '    groupcollapsible {', f'        name    "{old}"', '        label   ""', '        invisibletab',
                     '    }']
        lines = lines[:first] + body + lines[last:]
    script[1] = '\n'.join(lines).encode()
    ours = {'Help': node_help(name, node_type), 'Tools.shelf': tool(name),
            'StartingValues': json.dumps(starting_values(name))}
    # Contents.gz has the inside of a network, which these nodes aren't (see fix_hda): with it, scenes load with an error for
    # each node.
    sections = [s for s in sections if s[0] not in {*ours, 'Contents.gz'}] + [[s, text.encode(), script[2]] for s, text in ours.items()]
    operator[1] = write_sections(sections)
    return write_sections(outer)


if __name__ == '__main__':
    for path in sorted(Path(sys.argv[1]).glob('Vop_DW_MOONRAY_*.hda')):
        path.write_bytes(rebuild(path.read_bytes()))
