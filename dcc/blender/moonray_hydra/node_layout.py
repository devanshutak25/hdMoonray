# How MoonRay's shader nodes look in Blender, on top of the generated shader_nodes.json (which keeps MoonRay's own
# metadata): which inputs sit at the top of a node, the order and contents of its panels, and better starting values.
# catalogue.py applies this when it loads. Per class, all optional:
#   main      attributes above the panels, in order: what most users set
#   panels    [(title, [attributes first in it])] in order. A title that is a MoonRay group also keeps the group's
#             other attributes; groups not listed follow in MoonRay's order. Panels always start closed.
#   defaults  attribute -> starting value of new nodes (enums by MoonRay key). Nodes in saved files keep their values.
#   labels    attribute -> name shown
#   ranges    attribute -> (min, max) where MoonRay's metadata has none; 0-1 floats are sliders
#   help      attribute -> tooltip, where MoonRay's is missing or unhelpful
#   enable_if attribute -> {attribute: value} it needs, where MoonRay's metadata is wrong
LAYOUT = {}


# --- Surface materials. Panels are shared: each class lists the ones it has, in order of use.
SURFACE_DIFFUSE = ('Diffuse', ['show_diffuse', 'diffuse_roughness', 'diffuse_transmission_color',
                               'diffuse_transmission', 'diffuse_transmission_blending_behavior'])
SURFACE_SUBSURFACE = ('Subsurface', ['scattering_color', 'scattering_radius', 'bssrdf', 'crease_attenuation',
                                     'enable_sss_input_normal', 'resolve_self_intersections'])
SURFACE_SPECULAR = ['show_specular', 'specular', 'specular_model', 'anisotropy', 'shading_tangent']
SURFACE_TRANSMISSION = ['show_transmission', 'use_independent_transmission_roughness',
                        'independent_transmission_roughness', 'use_independent_transmission_refractive_index',
                        'independent_transmission_refractive_index', 'use_dispersion', 'dispersion_abbe_number']
SURFACE_CLEARCOAT = ('Clearcoat', ['show_clearcoat', 'clearcoat', 'clearcoat_roughness', 'clearcoat_refractive_index',
                                   'clearcoat_attenuation_color', 'clearcoat_thickness', 'clearcoat_model',
                                   'clearcoat_bending', 'use_independent_clearcoat_normal',
                                   'independent_clearcoat_normal', 'clearcoat_normal_dial'])
SURFACE_FUZZ = ('Fuzz', ['show_fuzz', 'fuzz_albedo', 'fuzz', 'fuzz_roughness', 'use_absorbing_fuzz_fibers',
                         'fuzz_normal', 'fuzz_normal_dial'])
SURFACE_EMISSION = ('Emission', ['show_emission', 'emission'])
SURFACE_GLITTER = [
    ('Glitter', ['show_glitter', 'glitter_color_A', 'glitter', 'glitter_size_A', 'glitter_density',
                 'glitter_roughness_A', 'glitter_randomness', 'glitter_jitter', 'glitter_color_hue_variation',
                 'glitter_color_saturation_variation', 'glitter_color_value_variation', 'glitter_layering_mode',
                 'glitter_space', 'glitter_seed']),
    ('Glitter Details', ['glitter_style_A_frequency', 'glitter_texture_A', 'glitter_style_B_frequency',
                         'glitter_color_B', 'glitter_size_B', 'glitter_roughness_B', 'glitter_texture_B',
                         'glitter_texture_orientation_randomness', 'glitter_LOD_quality',
                         'glitter_approximate_for_secondary_rays', 'glitter_compensate_reference_space_deformation',
                         'glitter_debug_mode'])]
SURFACE_IRIDESCENCE = ('Iridescence', [
    'iridescence', 'iridescence_apply_to', 'iridescence_color_control', 'iridescence_primary_color',
    'iridescence_secondary_color', 'iridescence_flip_hue_direction', 'iridescence_colors', 'iridescence_positions',
    'iridescence_interpolations', 'iridescence_ramp_interpolation_mode', 'iridescence_thickness',
    'iridescence_exponent', 'iridescence_at_0_incidence', 'iridescence_at_90_incidence'])
SURFACE_NORMAL = ('Normal', ['input_normal_dial', 'normal_AA_strategy', 'normal_AA_dial'])
SURFACE_ADVANCED = ('Advanced', ['thin_geometry', 'casts_caustics', 'priority'])
SURFACE_AOVS = ('AOVs', ['label', 'extra_aovs', 'record_reflected_cryptomatte', 'record_refracted_cryptomatte'])

SURFACE_DEFAULTS = {
    # MoonRay's white reflects all light: blown out, and bounces never die out. 0.8 is Principled BSDF's.
    'albedo': [0.8, 0.8, 0.8],
    'metallic_color': [0.8, 0.8, 0.8],
    'warp_color': [0.8, 0.8, 0.8],
    'weft_color': [0.8, 0.8, 0.8],
    # Reference space needs a ref_P mesh attribute, which Blender doesn't send: the object renders as an error.
    'glitter_space': 'object',
    # 1 cm flakes. MoonRay's density and size of 1 are flakes a metre wide.
    'glitter_density': 100.0,
    'glitter_size_A': 0.01,
    'glitter_size_B': 0.01,
}
SURFACE_LABELS = {
    'input_normal': 'normal', 'input_normal_dial': 'normal strength', 'normal_AA_strategy': 'anti-aliasing',
    'normal_AA_dial': 'anti-aliasing strength',
    'specular': 'weight', 'bssrdf': 'scattering model', 'enable_sss_input_normal': 'use normal map',
    'use_independent_transmission_roughness': 'use independent roughness',
    'independent_transmission_roughness': 'independent roughness',
    'use_independent_transmission_refractive_index': 'use independent refractive index',
    'independent_transmission_refractive_index': 'independent refractive index',
    'clearcoat': 'weight', 'use_independent_clearcoat_normal': 'use independent normal',
    'independent_clearcoat_normal': 'normal', 'clearcoat_normal_dial': 'normal strength',
    'fuzz': 'weight', 'fuzz_albedo': 'color', 'use_absorbing_fuzz_fibers': 'absorbing fibers',
    'fuzz_normal': 'normal', 'fuzz_normal_dial': 'normal strength',
    'glitter': 'weight', 'glitter_randomness': 'orientation randomness', 'glitter_LOD_quality': 'distant quality',
    'glitter_approximate_for_secondary_rays': 'approximate for secondary rays',
    'glitter_compensate_reference_space_deformation': 'compensate reference space deformation',
    'glitter_style_A_frequency': 'frequency A', 'glitter_texture_A': 'texture A',
    'glitter_style_B_frequency': 'frequency B', 'glitter_color_B': 'color B', 'glitter_size_B': 'size B',
    'glitter_roughness_B': 'roughness B', 'glitter_texture_B': 'texture B',
    'glitter_texture_orientation_randomness': 'texture orientation randomness', 'glitter_debug_mode': 'debug mode',
    'iridescence': 'weight', 'iridescence_colors': 'ramp colors', 'iridescence_positions': 'ramp positions',
    'iridescence_interpolations': 'ramp interpolations',
}
SURFACE_RANGES = {n: (0.0, 1.0) for n in (
    'metallic', 'transmission', 'diffuse_transmission', 'clearcoat', 'moisture_mask', 'moisture_roughness',
    'moisture_normal_dial', 'fuzz_normal_dial', 'normal_AA_dial', 'glitter_LOD_quality', 'iridescence',
    'iridescence_at_0_incidence', 'iridescence_at_90_incidence')}
SURFACE_RANGES['anisotropy'] = (-1.0, 1.0)
SURFACE_HELP = {
    'metallic': "0 for dielectrics such as plastic, 1 for metals. Metals use Metallic Color instead of Albedo",
    'metallic_color': "Reflection color of the metallic part",
    'roughness': "Roughness of the reflection, and of the refraction unless it has an independent one. 0 is a mirror",
    'specular': "Amount of specular reflection; 1 is physically plausible",
    'transmission': "0 for opaque materials, 1 for clear ones such as glass and water",
    'clearcoat': "Amount of clearcoat; 1 is physically plausible",
    'glitter': "Amount of glitter; 1 is physically plausible",
    'bssrdf': "Normalized diffusion is the fastest and cleanest. Random walk is the most accurate in thin and detailed "
              "parts, noisier, and needs closed meshes",
    'scattering_color': "How far each color channel scatters, relative to Scattering Radius",
    'scattering_radius': "Distance light scatters beneath the surface, in scene units. 0 turns subsurface scattering "
                         "off",
    'glitter_density': "Flakes per scene unit; more density packs more flakes into the same space",
    'glitter_size_A': "Size of the flakes in scene units. Flakes cover the surface when it is about 1 / Density",
    'glitter_size_B': "Size of the flakes in scene units. Flakes cover the surface when it is about 1 / Density",
    'glitter_space': "Object: flakes stick to the object. Reference: flakes follow a deforming mesh; needs a ref_P "
                     "attribute, which Blender doesn't export, and renders as an error without it",
    'glitter_LOD_quality': "Number of flakes shaded one by one where a pixel covers hundreds of them; lower is "
                           "faster",
    'casts_caustics': "Keep this material's reflection and refraction for light bounced off diffuse surfaces. Off, it "
                      "looks black from them, so clear objects cast dark shadows; on, renders are noisier",
}


def _surface(main, panels, defaults={}, labels={}, ranges={}, help={}, enable_if={}):
    """A surface material's layout: the shared settings above for the attributes it lists, and its own on top."""
    attrs = {*main, *(n for _, names in panels for n in names)}

    def settings(shared, own):
        return {**{n: v for n, v in shared.items() if n in attrs}, **own}
    return {'main': main, 'panels': panels, 'defaults': settings(SURFACE_DEFAULTS, defaults),
            'labels': settings(SURFACE_LABELS, labels), 'ranges': settings(SURFACE_RANGES, ranges),
            'help': settings(SURFACE_HELP, help), 'enable_if': enable_if}


LAYOUT.update({
    'DwaBaseMaterial': _surface(
        ['albedo', 'metallic', 'metallic_color', 'roughness', 'refractive_index', 'transmission', 'input_normal',
         'presence'],
        [SURFACE_DIFFUSE, SURFACE_SUBSURFACE, ('Specular', SURFACE_SPECULAR + ['metallic_edge_color']),
         ('Transmission', ['transmission_color'] + SURFACE_TRANSMISSION), SURFACE_CLEARCOAT, SURFACE_FUZZ,
         SURFACE_EMISSION, *SURFACE_GLITTER, SURFACE_IRIDESCENCE, SURFACE_NORMAL, SURFACE_ADVANCED, SURFACE_AOVS]),
    'DwaMetalMaterial': _surface(
        ['metallic_color', 'metallic_edge_color', 'roughness', 'anisotropy', 'input_normal', 'presence'],
        [('Specular', ['show_specular', 'specular', 'specular_model', 'shading_tangent']), SURFACE_CLEARCOAT,
         SURFACE_FUZZ, SURFACE_EMISSION, *SURFACE_GLITTER, SURFACE_IRIDESCENCE, SURFACE_NORMAL, SURFACE_ADVANCED,
         SURFACE_AOVS]),
    'DwaRefractiveMaterial': _surface(
        ['transmission_color', 'roughness', 'refractive_index', 'input_normal', 'presence'],
        [('Transmission', SURFACE_TRANSMISSION), ('Specular', SURFACE_SPECULAR), SURFACE_CLEARCOAT, SURFACE_FUZZ,
         SURFACE_EMISSION, SURFACE_IRIDESCENCE, SURFACE_NORMAL, SURFACE_ADVANCED, SURFACE_AOVS],
        # Clear glass; 0.5 is dark, noisy frosted glass.
        defaults={'roughness': 0.0}),
    'DwaSolidDielectricMaterial': _surface(
        ['albedo', 'roughness', 'refractive_index', 'input_normal', 'presence'],
        [SURFACE_DIFFUSE, SURFACE_SUBSURFACE, ('Specular', SURFACE_SPECULAR), SURFACE_CLEARCOAT, SURFACE_FUZZ,
         SURFACE_EMISSION, *SURFACE_GLITTER, SURFACE_IRIDESCENCE, SURFACE_NORMAL, SURFACE_ADVANCED, SURFACE_AOVS]),
    'DwaSkinMaterial': _surface(
        ['albedo', 'scattering_color', 'scattering_radius', 'roughness', 'refractive_index', 'input_normal',
         'presence'],
        [('Subsurface', SURFACE_SUBSURFACE[1][2:]), SURFACE_DIFFUSE, ('Specular', SURFACE_SPECULAR),
         ('Moisture', ['show_moisture', 'moisture_mask', 'moisture_roughness', 'moisture_refractive_index',
                       'moisture_model', 'use_independent_moisture_normal', 'independent_moisture_normal',
                       'moisture_normal_dial']),
         SURFACE_FUZZ, SURFACE_EMISSION, *SURFACE_GLITTER, SURFACE_IRIDESCENCE, SURFACE_NORMAL, SURFACE_ADVANCED,
         SURFACE_AOVS],
        # MoonRay's radius 0 is no scattering at all. 1 cm, mostly red, is skin on a life-size character in metres.
        defaults={'albedo': [0.8, 0.55, 0.45], 'scattering_color': [1.0, 0.35, 0.15], 'scattering_radius': 0.01},
        labels={'use_independent_moisture_normal': 'use independent normal', 'independent_moisture_normal': 'normal',
                'moisture_normal_dial': 'normal strength'}),
    'DwaFabricMaterial': _surface(
        ['albedo', 'warp_color', 'warp_roughness', 'fabric_diffuse_scattering', 'input_normal', 'presence'],
        [('Fabric', ['show_specular', 'use_independent_weft_attributes', 'weft_color', 'weft_roughness',
                     'warp_thread_coverage', 'warp_thread_direction', 'warp_thread_elevation',
                     'use_UVs_for_thread_direction']),
         SURFACE_DIFFUSE, SURFACE_FUZZ, SURFACE_EMISSION, *SURFACE_GLITTER,
         ('Normal', ['input_normal_dial']), SURFACE_ADVANCED, SURFACE_AOVS],
        labels={'fabric_diffuse_scattering': 'diffuse amount'},
        ranges={'warp_thread_elevation': (-90.0, 90.0)},
        help={'fabric_diffuse_scattering': "0 is only the threads' highlights (Warp Color), 1 only diffuse (Albedo)"}),
    'DwaVelvetMaterial_v2': _surface(
        ['albedo', 'fuzz_albedo', 'fuzz_coverage', 'input_normal', 'presence'],
        [('Fuzz', ['show_fuzz', 'fuzz', 'use_absorbing_fuzz_fibers', 'fuzz_normal', 'fuzz_normal_dial']),
         SURFACE_DIFFUSE, SURFACE_EMISSION, *SURFACE_GLITTER, ('Normal', ['input_normal_dial']), SURFACE_ADVANCED,
         SURFACE_AOVS],
        labels={'fuzz_albedo': 'fuzz color'},
        ranges={'fuzz_coverage': (0.0, 1.0)}),
    'DwaToonMaterial': _surface(
        ['albedo', 'diffuse_model', 'specular_model', 'toon_specular_intensity', 'input_normal', 'presence'],
        [('Diffuse', ['show_diffuse', 'diffuse_roughness', 'terminator_shift', 'diffuse_flatness',
                      'diffuse_flatness_falloff'] + SURFACE_DIFFUSE[1][2:]),
         ('Diffuse Ramp', ['colors', 'positions', 'interpolations', 'ramp_input_scale', 'extend_ramp',
                           'prevent_light_culling']),
         ('Diffuse Ramp Adjustments', ['ramp_color_multiplier%d' % i for i in range(10)]
          + ['ramp_position_offset%d' % i for i in range(10)]),
         ('Specular', ['show_specular', 'specular', 'roughness', 'metallic', 'metallic_color', 'metallic_edge_color',
                       'refractive_index', 'anisotropy', 'shading_tangent']),
         ('Toon Specular', ['toon_specular_' + n for n in (
             'tint', 'fresnel_blend', 'values', 'positions', 'interpolations', 'ramp_input_scale',
             'stretch_u', 'stretch_v', 'use_input_vectors_for_stretch', 'input_U', 'input_V',
             'enable_indirect_reflections', 'indirect_reflections_intensity', 'indirect_reflections_roughness',
             'enable_input_normal', 'input_normal', 'input_normal_dial')]),
         ('Toon Specular Adjustments', ['toon_specular_mult%d' % i for i in range(10)]
          + ['toon_specular_offset%d' % i for i in range(10)]),
         SURFACE_SUBSURFACE, ('Transmission', ['transmission', 'transmission_color'] + SURFACE_TRANSMISSION),
         SURFACE_CLEARCOAT, SURFACE_FUZZ, SURFACE_EMISSION, *SURFACE_GLITTER, SURFACE_IRIDESCENCE, SURFACE_NORMAL,
         SURFACE_ADVANCED, SURFACE_AOVS],
        defaults={
            # The ramp starts where the surface faces the light: MoonRay's dark to light colors shade it inside out.
            'colors': [[1.0, 1.0, 1.0], [0.75, 0.75, 0.75], [0.25, 0.25, 0.25], [0.0, 0.0, 0.0]],
            # MoonRay's models are the realistic ones: the same look as DwaBaseMaterial.
            'diffuse_model': 'ramp', 'specular_model': 'Toon',
            # One crisp highlight; MoonRay's ramp covers the whole lit side.
            'toon_specular_values': [1.0, 0.0], 'toon_specular_positions': [0.0, 0.1],
            'toon_specular_interpolations': [0, 0]},
        labels={'toon_specular_intensity': 'specular intensity', 'positions': 'ramp positions',
                'colors': 'ramp colors', 'interpolations': 'ramp interpolations',
                **{'toon_specular_mult%d' % i: 'multiplier' for i in range(10)},
                **{'toon_specular_offset%d' % i: 'offset' for i in range(10)},
                **{'ramp_color_multiplier%d' % i: 'color multiplier' for i in range(10)},
                **{'ramp_position_offset%d' % i: 'position offset' for i in range(10)}},
        help={
            'colors': "Colors along the ramp, from where the surface faces the light to where it faces away, as "
                      "'r g b; r g b'. Multiplied by Albedo",
            'positions': "Position of each ramp color: 0 faces the light, 1 is the edge of the lit side. Up to 10",
            'toon_specular_values': "Brightness along the highlight's ramp, from its center outwards",
            'toon_specular_positions': "Position of each value: 0 is the highlight's center, 1 a quarter turn away. "
                                       "Up to 10",
            'toon_specular_tint': "Color of the highlight"},
        # MoonRay's also asks for prevent_light_culling, but the shader always uses it.
        enable_if={'ramp_input_scale': {'diffuse_model': '1', 'show_diffuse': 'true'}}),
    'DwaEmissiveMaterial': _surface(
        ['emission', 'presence'],
        [('Advanced', ['show_emission', 'priority']), SURFACE_AOVS]),
    'UsdPreviewSurface': {
        'main': ['diffuseColor', 'metallic', 'roughness', 'ior', 'opacity', 'normal', 'emissiveColor'],
        'panels': [('Clearcoat', ['clearcoat', 'clearcoatRoughness']),
                   ('Advanced', ['opacityThreshold', 'priority', 'useSpecularWorkflow', 'specularColor', 'displacement',
                                 'occlusion']),
                   SURFACE_AOVS],
        'labels': {'ior': 'refractive index', 'clearcoat': 'weight', 'useSpecularWorkflow': 'workflow'},
        'ranges': {n: (0.0, 1.0) for n in ('metallic', 'roughness', 'opacity', 'clearcoat', 'clearcoatRoughness',
                                           'opacityThreshold', 'occlusion')},
        'help': {'opacity': "Below 1 the surface turns into clear glass. For cut-outs, raise Opacity Threshold",
                 'useSpecularWorkflow': "MoonRay only supports the metalness workflow: the other has no reflection",
                 'specularColor': "Ignored by MoonRay", 'displacement': "Ignored by MoonRay"},
    },
})


# --- Layering and hair materials, volumes, displacements, environment ---
_LAYER_AOVS = ("AOVs", ["label", "extra_aovs", "record_reflected_cryptomatte", "record_refracted_cryptomatte"])
_LAYER_FALLBACKS = [("Glitter Fallback", []), ("Advanced", ["blend_color_space", "priority"]), _LAYER_AOVS]
_LAYER_GLITTER_LABELS = {f"fallback_glitter_{n}": n for n in (
    "seed", "space", "randomness", "style_A_frequency", "texture_A", "style_B_frequency", "texture_B",
    "LOD_quality", "layering_mode", "debug_mode")}


def _layer_slots(kind):
    """Panels for slots 4-63 of the mix and switch nodes."""
    return [(f"{kind.capitalize()}s {a}-{b}", [f"{kind}{i}" for i in range(a, b + 1)])
            for a, b in ((4, 15), (16, 31), (32, 47), (48, 63))]


_LAYER_CORRECT_PANELS = [("TMI", ["TMI_enabled", "TMI"]), ("Advanced", ["on", "priority"]), _LAYER_AOVS]
_LAYER_CORRECT = {
    "labels": {"on": "Enable Corrections"},
    "ranges": {"saturation": (0.0, 4.0)},  # MoonRay's UI stops at 1, though higher values saturate
}

# Pure white hair absorbs nothing: it looks like glowing plastic and needs the most bounces.
_LAYER_HAIR_COLOR = [0.25, 0.1, 0.04]
_LAYER_FRONT_BACK = ("Front and Back Color", ["use_independent_front_and_back_hair_color", "front_hair_color",
                                              "back_hair_color"])
_LAYER_HAIR_SSS = ("Subsurface", ["scattering_radius", "scattering_color", "subsurface_blend", "bssrdf"])
_LAYER_HAIR_COLORS = {"hair_color": _LAYER_HAIR_COLOR, "front_hair_color": _LAYER_HAIR_COLOR,
                      "back_hair_color": _LAYER_HAIR_COLOR}


def _layer_toon_specular(k):
    p = f"specular_{k}_"
    return [
        (f"Specular {k}", [p + n for n in (
            "show", "model", "tint", "intensity", "roughness", "fresnel_blend", "positions", "values",
            "interpolations", "ramp_input_scale", "enable_indirect_reflections", "indirect_reflections_intensity",
            "indirect_reflections_roughness", "enable_input_normal", "input_normal", "input_normal_dial",
            "stretch_u", "stretch_v")]),
        (f"Specular {k} Ramp Points", [f"{p}{n}{i}" for i in range(10) for n in ("mult", "offset")]),
    ]


_LAYER_TOON_LABELS = {f"specular_{k}_{n}{i}": f"{label} {i}" for k in (1, 2, 3) for i in range(10)
                      for n, label in (("mult", "Multiplier"), ("offset", "Offset"))}

_LAYER_BAKING = ("Volume Baking", ["bake_resolution_mode", "bake_divisions", "bake_voxel_size"])
_LAYER_VOLUME_PANELS = [_LAYER_BAKING, ("Advanced", ["surface_opacity_threshold"]), ("AOVs", ["label"])]
_LAYER_VOXEL = {"bake_voxel_size": 0.05}  # MoonRay's 10 is for centimetres: one voxel for most Blender objects
_LAYER_RAMP_LABELS = {f"{ramp}_{n}": n for ramp in ("diffuse", "attenuation", "density") for n in (
    "colors", "distances", "interpolations", "min_depth", "max_depth") if (ramp, n) != ("density", "colors")}
_LAYER_RAMP_HELP = {
    "colors": "Ramp colors: red green blue for each point, with ; between points",
    "distances": "Position of each ramp point, 0 (minimum depth) to 1 (maximum depth), separated by spaces",
    "interpolations": "Interpolation after each ramp point: 0 none, 1 linear, 2 exponential up, 3 exponential down, "
                      "4 smooth, 5 Catmull-Rom, 6 monotone cubic",
}

LAYOUT.update({
    "DwaMixMaterial": {
        "main": ["material0", "material1", "material2", "material3", "mix", "mix_interpolation",
                 "remap_mix_to_inputs"],
        "panels": _layer_slots("material") + _LAYER_FALLBACKS,
        "labels": _LAYER_GLITTER_LABELS,
        "defaults": {"mix": 0.5},  # as Blender's Mix Shader: at 0 the second material doesn't show
        "help": {"mix": "With Remap Mix to Inputs, 0 is the first connected material and 1 the last. Without it, the "
                        "number of the material to use. Values in between mix the two nearest materials"},
    },
    "DwaLayerMaterial": {
        "main": ["material_A", "material_B", "mask"],
        "panels": _LAYER_FALLBACKS,
        "labels": _LAYER_GLITTER_LABELS,
        "defaults": {"mask": 0.5},  # at 1 material B doesn't show until a mask is connected
        "ranges": {"mask": (0.0, 1.0)},
    },
    "DwaSwitchMaterial": {
        "main": ["choice", "material0", "material1", "material2", "material3"],
        "panels": _layer_slots("material") + [("Advanced", ["priority"]), _LAYER_AOVS],
        "ranges": {"choice": (0, 63)},
    },
    "SwitchMaterial": {
        "main": ["choice", "material0", "material1", "material2", "material3"],
        "panels": _layer_slots("material") + [("Advanced", ["priority"]), _LAYER_AOVS],
        "ranges": {"choice": (0, 63)},
    },
    "DwaTwoSidedMaterial": {
        "main": ["front_material", "back_material"],
        "panels": [("Advanced", ["priority"]), _LAYER_AOVS],
    },
    "RaySwitchMaterial": {
        "main": ["default_material", "camera_ray_material", "indirect_mirror_ray_material",
                 "indirect_glossy_ray_material", "indirect_diffuse_ray_material", "cutout_camera_rays"],
        "panels": [("Advanced", ["priority"]), _LAYER_AOVS],
    },
    "DwaAdjustMaterial": {
        "main": ["input_material", "mix", "disable_diffuse", "disable_specular", "disable_clearcoat"],
        "panels": [
            ("Emission", ["emission_mode", "emission"]),
            ("Override", ["casts_caustics", "thin_geometry"]),
            ("From Mesh Attributes", ["adjust_color", "adjust_roughness", "adjust_specular", "adjust_presence"]),
            ("Advanced", ["on", "priority"]),
            _LAYER_AOVS,
        ],
        "labels": {"on": "Enable Adjustments"},
        "help": {
            "adjust_color": "Adjust colors by the mesh attributes color_hue_shift, color_saturation and color_gain, "
                            "where the mesh has them",
            "adjust_roughness": "Adjust roughness by the mesh attributes roughness_set, roughness_set_blend, "
                                "roughness_mult and roughness_remap_in_min, _in_max, _out_min, _out_max, where the "
                                "mesh has them",
            "adjust_specular": "Adjust specular by the mesh attributes specular_set, specular_set_blend and "
                               "specular_mult, where the mesh has them",
            "adjust_presence": "Adjust presence by the mesh attributes presence_set, presence_set_blend and "
                               "presence_mult, where the mesh has them",
        },
    },
    "DwaColorCorrectMaterial": {
        "main": ["input_material", "mix", "hue_shift", "saturation", "gain"],
        "panels": _LAYER_CORRECT_PANELS,
        **_LAYER_CORRECT,
    },
    "HairColorCorrectMaterial": {
        "main": ["input_hair_material", "mix", "hue_shift", "saturation", "gain"],
        "panels": _LAYER_CORRECT_PANELS,
        **_LAYER_CORRECT,
    },
    "HairLayerMaterial": {
        "main": ["hair_material_A", "hair_material_B", "mask"],
        "panels": [("Advanced", ["blend_color_space", "priority"]), _LAYER_AOVS],
        "defaults": {"mask": 0.5},  # see DwaLayerMaterial
    },
    "HairMaterial_v3": {
        "main": ["hair_color", "primary_specular_roughness", "refractive_index", "presence"],
        "panels": [
            ("Primary Specular", ["show_primary_specular", "primary_specular_tint"]),
            ("Secondary Specular", ["show_secondary_specular", "secondary_specular_tint"]),
            ("Transmission", ["show_transmission", "transmission_tint", "transmission_azimuthal_roughness"]),
            ("Glint", ["show_hair_glint", "glint_roughness", "glint_saturation", "glint_eccentricity",
                       "glint_min_twists", "glint_max_twists"]),
            ("Emission", []),
            ("Fresnel", []),
            ("Advanced", ["show_multiple_scattering", "use_optimized_sampling", "casts_caustics", "priority"]),
            _LAYER_AOVS,
        ],
        # 1.55 is human hair, says MoonRay's own comment; the translation of Blender's hair nodes uses it too.
        "defaults": {"hair_color": _LAYER_HAIR_COLOR, "refractive_index": 1.55},
        "labels": {"primary_specular_roughness": "Roughness",
                   "use_independent_secondary_specular_roughness": "Use Independent Roughness",
                   "independent_secondary_specular_roughness": "Roughness",
                   "use_independent_transmission_roughness": "Use Independent Roughness",
                   "independent_transmission_roughness": "Roughness"},
        "ranges": {"presence": (0.0, 1.0)},
        "help": {"hair_color": "Color of the hair after light has scattered through many strands"},
    },
    "HairDiffuseMaterial": {
        "main": ["hair_color", "presence"],
        "panels": [_LAYER_HAIR_SSS, _LAYER_FRONT_BACK, ("Emission", []), ("Advanced", ["casts_caustics", "priority"]),
                   _LAYER_AOVS],
        "defaults": _LAYER_HAIR_COLORS,
        "ranges": {"presence": (0.0, 1.0)},
    },
    "HairToonMaterial": {
        "main": ["hair_color", "presence"],
        "panels": [("Diffuse", []), *_layer_toon_specular(1), *_layer_toon_specular(2), *_layer_toon_specular(3),
                   _LAYER_HAIR_SSS, _LAYER_FRONT_BACK, ("Emission", []), ("Advanced", ["priority"]), _LAYER_AOVS],
        # The second ramp ends at 1 in MoonRay, unlike the others: a typo that lights the far side.
        "defaults": {**_LAYER_HAIR_COLORS, "specular_2_values": [1.0, 0.75, 0.25, 0.0]},
        "labels": _LAYER_TOON_LABELS,
        "ranges": {"presence": (0.0, 1.0)},
    },
    "BaseVolume": {
        "main": ["diffuse_color", "attenuation_color", "attenuation_intensity", "anisotropy", "emission_color",
                 "emission_intensity"],
        "panels": [
            ("Attenuation", ["attenuation_factor", "match_diffuse", "invert_attenuation_color"]),
            ("Diffuse Ramp", ["use_diffuse_ramp", "diffuse_colors", "diffuse_distances", "diffuse_interpolations",
                              "diffuse_min_depth", "diffuse_max_depth"]),
            ("Attenuation Ramp", ["use_attenuation_ramp", "attenuation_colors", "attenuation_distances",
                                  "attenuation_interpolations", "attenuation_min_depth", "attenuation_max_depth"]),
            ("Density Ramp", ["densities", "density_distances", "density_interpolations", "density_min_depth",
                              "density_max_depth"]),
            *_LAYER_VOLUME_PANELS,
        ],
        # Albedo 1 never absorbs light. Ramps span an object about 2 m deep instead of only its second metre.
        "defaults": {"diffuse_color": [0.8, 0.8, 0.8], "diffuse_min_depth": 0.0, "attenuation_min_depth": 0.0,
                     "density_min_depth": 0.0, **_LAYER_VOXEL},
        "labels": _LAYER_RAMP_LABELS,
        "ranges": {"anisotropy": (-1.0, 1.0), "surface_opacity_threshold": (0.0, 1.0)},
        "help": {
            "attenuation_intensity": "Density: how much light the volume blocks per metre",
            "attenuation_color": "Which colors the volume blocks, as a multiplier of the intensity: a red value makes "
                                 "what is behind the volume look cyan",
            "densities": "Density multiplier at each ramp point, separated by spaces",
            **{f"{ramp}_{n}": text for ramp in ("diffuse", "attenuation") for n, text in _LAYER_RAMP_HELP.items()},
            **{f"density_{n}": _LAYER_RAMP_HELP[n] for n in ("distances", "interpolations")},
        },
    },
    "VdbVolume": {
        "main": ["color_mult", "opacity_gain_mult", "incandescence_gain_mult", "anisotropy"],
        "panels": _LAYER_VOLUME_PANELS,
        # White incandescence makes any mesh this is used on glow: it has no emission grid to multiply.
        "defaults": {"color_mult": [0.8, 0.8, 0.8], "incandescence_gain_mult": [0.0, 0.0, 0.0], **_LAYER_VOXEL},
        "labels": {"color_mult": "Color", "opacity_gain_mult": "Opacity Gain",
                   "incandescence_gain_mult": "Incandescence Gain"},
        "ranges": {"anisotropy": (-1.0, 1.0), "surface_opacity_threshold": (0.0, 1.0)},
    },
    "CutoutVolume": {
        "main": ["indirect_volume"],
        "panels": _LAYER_VOLUME_PANELS,
        "defaults": _LAYER_VOXEL,
        "ranges": {"surface_opacity_threshold": (0.0, 1.0)},
    },
    "NormalDisplacement": {
        "main": ["height", "height_multiplier", "zero_value", "bound_padding"],
        # In metres: an unconnected height of 1 would inflate the object by a metre, and so would a white texture.
        "defaults": {"height": 0.0, "height_multiplier": 0.1},
        "help": {"height": "Distance to move the surface along its normal, before Height Multiplier",
                 "height_multiplier": "Multiplies the height: the distance in metres that a white height map moves the "
                                      "surface",
                 "zero_value": "Height map value that leaves the surface in place, such as 0.5. Only used with a map "
                               "connected to Height"},
    },
    "VectorDisplacement": {
        "main": ["vector", "factor", "source_space", "tangent_space_style", "bound_padding"],
        "help": {"tangent_space_style": "Which channel of a tangent space map is the surface normal: green for tnb, "
                                        "blue for tbn"},
    },
    "CombineDisplacement": {
        "main": ["operation", "input_1", "scale_1", "input_2", "scale_2", "bound_padding"],
    },
    "SwitchDisplacement": {
        "main": ["choice", "displacement0", "displacement1", "displacement2", "displacement3"],
        "panels": _layer_slots("displacement") + [("Advanced", ["bound_padding"])],
        "labels": {f"displacement{i}": f"displacement {i}" for i in range(64)},
    },
    "EnvLight": {
        "main": ["texture", "color", "intensity", "exposure", "texture_rotation", "texture_filter"],
        "panels": [
            ("Color Correction", ["saturation", "contrast", "gamma", "gain", "offset", "temperature"]),
            ("Texture", ["texture_translation", "texture_coverage", "texture_reps_u", "texture_reps_v",
                         "texture_mirror_u", "texture_mirror_v", "texture_border_color"]),
            ("Visibility", ["visible_in_camera", "visible_diffuse_reflection", "visible_diffuse_transmission",
                            "visible_glossy_reflection", "visible_glossy_transmission", "visible_mirror_reflection",
                            "visible_mirror_transmission"]),
            ("Shadows", ["presence_shadows", "max_shadow_distance", "min_shadow_distance"]),
            ("Advanced", ["sample_upper_hemisphere_only", "ray_termination"]),
            ("AOVs", ["label"]),
        ],
        "defaults": {"texture_filter": "bilinear"},  # nearest shows the pixels of the environment in the background
        "labels": {"texture_rotation": "Rotation", "texture_reps_u": "Repeats U", "texture_reps_v": "Repeats V"},
        "help": {"texture_rotation": "Turns the environment around the vertical axis, in degrees",
                 "sample_upper_hemisphere_only": "Light the scene only from above the horizon"},
    },
})


# --- Maps and normal maps ---
MAPS_0_1 = (0.0, 1.0)
MAPS_TRS = ['TRS_order', 'rotation_order', 'projection_mode']
# The other projection modes take an object or a matrix, which Blender can't set yet: without one they project nothing.
MAPS_PROJECT = {'projection_mode': 'TRS'}
# Their axis is Y, MoonRay's up; this turns it to Blender's Z.
MAPS_Z_UP = {**MAPS_PROJECT, 'rotate': [90.0, 0.0, 0.0]}
MAPS_PROJECT_LABELS = {'translate': 'Location', 'rotate': 'Rotation', 'TRS_order': 'Transform Order'}
MAPS_PROJECT_HELP = {'translate': "Location of the projection in the world. It doesn't follow the object",
                     'rotate': "Rotation of the projection in degrees",
                     'scale': "Size of the projection"}


def maps_slots(prefix, count, first=(), title='Inputs'):
    """Layout of a class with count numbered inputs: the first four outside panels, the rest in panels of up to 16."""
    names = [f'{prefix}{i}' for i in range(count)]
    starts = [4] + list(range(16, count, 16)) + [count]
    return {
        'main': [*first, *names[:4]],
        'panels': [(f'{title} {a}-{b - 1}', names[a:b]) for a, b in zip(starts, starts[1:])],
        'labels': {n: f'{prefix} {i}' for i, n in enumerate(names)},
    }


def maps_per_channel(main, switch):
    """Layout of a single color correction: the per channel controls in a panel with their switch in its header."""
    return {
        'main': ['input', *main, 'mix', 'on'],
        'panels': [('Per Channel', [switch, *(f'{n}_{c}' for n in main for c in 'rgb')])],
    }


def maps_triplanar(main, advanced):
    """Layout of the ProjectTriplanar* classes. Each side's panel has its on/off switch in the header."""
    modifiers = ('scale', 'offset', 'rotation', 'rotation_center', 'invert_s', 'invert_t', 'swap_st', 'wrap_around')
    sides = []
    for sign in ('positive', 'negative'):
        for axis in 'xyz':
            texture = ['texture'] if sign == 'negative' else []  # the positive ones are outside
            sides.append((f'{sign} {axis}'.title(),
                          [f'{sign}_{axis}_{n}' for n in ('active', *texture, *modifiers)]))
    return {
        'main': ['number_of_textures', 'positive_x_texture', 'positive_y_texture', 'positive_z_texture', 'scale',
                 'transition_width', *main],
        'panels': [
            ('Projection', ['translate', 'rotate', *MAPS_TRS]),
            ('Randomize', ['randomize_offset', 'randomize_rotation', 'randomize_flip', 'random_seed']),
            *sides,
            ('Advanced', advanced),
        ],
        # One texture on all sides needs one file; with three, each empty one is an error.
        'defaults': {**MAPS_Z_UP, 'number_of_textures': 'one'},
        'labels': {**MAPS_PROJECT_LABELS, 'number_of_textures': 'Textures', 'transition_width': 'Blend Width'},
        'ranges': {'transition_width': MAPS_0_1},
        'help': {
            **MAPS_PROJECT_HELP,
            'positive_x_texture': "Texture of the X side, and of every side when Textures is One",
            'positive_y_texture': "Texture of the top (the projection's Y axis points up unless you rotate it). "
                                  "Not used when Textures is One",
            'positive_z_texture': "Texture of the front (the projection's Z axis points to -Y unless you rotate it). "
                                  "Not used when Textures is One",
            'scale': "Size of one tile of the texture in scene units",
        },
    }


MAPS_PLANAR = {
    'panels': [('Advanced', [*MAPS_TRS, 'use_reference_space'])],
    'defaults': MAPS_PROJECT,
    'labels': MAPS_PROJECT_LABELS,
    'help': {**MAPS_PROJECT_HELP, 'scale': "Size of the projected image in scene units",
             'rotate': "Rotation of the projection in degrees. 0 projects along Z, 90 in X along Y"},
}
MAPS_WORLEY = {
    'main': ['color_A', 'color_B', 'output_mode', 'frequency', 'jitter', 'max_level', 'seed'],
    'panels': [
        ('Cells', ['distance_method', 'minkowski_number', 'F1', 'F2', 'F3', 'F4', 'cell_id', 'point_size']),
        ('Adjustment', ['remap', 'bias', 'gain', 'invert', 'use_smoothstep', 'smoothstep']),
        ('Coordinates', ['space', 'input_texture_coordinates', 'translation', 'rotation', 'scale', 'rotation_order',
                         'transformation_order']),
    ],
    # 1 gives a single cell per metre. World space slides over moving objects.
    'defaults': {'frequency': 5.0, 'space': 'object'},
    'labels': {'output_mode': 'Output', 'jitter': 'Randomness', 'max_level': 'Octaves', 'cell_id': 'Cell ID From',
               'F1': 'F1 Weight', 'F2': 'F2 Weight', 'F3': 'F3 Weight', 'F4': 'F4 Weight'},
    'ranges': {'bias': MAPS_0_1, 'gain': MAPS_0_1},
    'enable_if': {'input_texture_coordinates': {'space': 'input texture coordinates'}},  # MoonRay's says 'texture'
    'help': {'frequency': "Cells per unit of the chosen space: higher makes smaller cells"},
}
MAPS_LAYER = {
    'main': ['input_A', 'input_B', 'mask', 'mode'],
    'labels': {'input_A': 'Foreground', 'input_B': 'Background'},
    'ranges': {'mask': MAPS_0_1},
}
MAPS_VDB = {
    'main': ['texture', 'grid_name', 'interpolation', 'default_value', 'texture_coordinates',
             'input_texture_coordinates'],
    'panels': [('Advanced', ['vdb_source', 'show_active_field', 'show_warnings'])],
    'labels': {'texture': 'VDB File', 'grid_name': 'Grid Name'},
    'help': {'texture': "The .vdb file to read"},
}
MAPS_PRIMVAR = {'main': ['varname', 'fallback', 'warn_when_unavailable']}

LAYOUT.update({
    'AttributeMap': {
        'main': ['map_type', 'primitive_attribute_name', 'primitive_attribute_type', 'color', 'default_value',
                 'warn_when_unavailable'],
        'labels': {'map_type': 'Attribute', 'primitive_attribute_name': 'Name', 'primitive_attribute_type': 'Type',
                   'color': 'Map Color'},
    },
    'AxisAngleMap': {
        'main': ['input_vector', 'angle', 'rotation_axis', 'axis_space', 'input_space', 'output_space'],
        'defaults': {'rotation_axis': [0.0, 0.0, 1.0]},  # up in Blender
    },
    'BlendMap': {
        'main': ['color_A', 'color_B', 'blend_amount', 'blend_type', 'threshold_min', 'threshold_max'],
        'defaults': {'color_A': [0.0, 0.0, 0.0]},  # both were white, so a mask in Blend Amount showed nothing
        'ranges': {'blend_amount': MAPS_0_1},
    },
    'CheckerboardMap': {
        'labels': {'num_u_tiles': 'U Tiles', 'num_v_tiles': 'V Tiles'},
    },
    'ColorCorrectContrastMap': maps_per_channel(['contrast'], 'use_per_channel_contrast'),
    'ColorCorrectGainOffsetMap': {
        **maps_per_channel(['gain', 'offset'], 'use_per_channel_gain_offset'),
        # 1 turned the image white as soon as Per Channel was on
        'defaults': {'offset_r': 0.0, 'offset_g': 0.0, 'offset_b': 0.0},
    },
    'ColorCorrectGammaMap': maps_per_channel(['gamma'], 'use_per_channel_gamma'),
    'ColorCorrectHsvMap': {
        'main': ['input', 'hue_shift', 'saturation_factor', 'value_factor', 'clamp', 'on'],
        'panels': [('Contrast and Shift', ['saturation_contrast', 'saturation_shift', 'value_contrast',
                                           'value_shift'])],
        'labels': {'saturation_factor': 'Saturation', 'value_factor': 'Value'},
        'ranges': {'saturation_contrast': (-1.0, 1.0), 'value_contrast': (-1.0, 1.0)},
        'help': {'hue_shift': "Turns the hue of the input, in degrees"},
    },
    'ColorCorrectHueShiftMap': {'main': ['input', 'hue_shift', 'mix', 'on']},
    'ColorCorrectLegacyMap': {
        'main': ['input', 'brightness', 'contrast', 'hue', 'saturation', 'multiplier', 'mask'],
        'panels': [('More', ['invert', 'monochrome', 'clamp', 'on'])],
        'ranges': {'mask': MAPS_0_1},
        'help': {
            'brightness': "Added to the color, where 255 adds 1",
            'contrast': "-100 is flat grey, 0 leaves the input as it is, 100 is the strongest contrast",
            'hue': "Turns the hue, in degrees",
            'saturation': "-100 is grey, 0 leaves the input as it is, 100 doubles the saturation",
            'invert': "Inverts the color",
            'monochrome': "Turns the color into a grey value taken from one of these",
            'multiplier': "Multiplies the color",
            'mask': "How much of the color correction to mix in",
            'clamp': "Limits the output to 0-1",
            'on': "Turns the whole color correction on or off",
        },
    },
    'ColorCorrectMap': {
        # All sliders at hand; each correction's switch is the header of its panel of per channel controls.
        'main': ['input', 'hue_shift', 'saturation', 'contrast', 'gamma', 'gain', 'offset', 'mix'],
        'panels': [
            ('Temperature and Tint', ['TMI_enabled', 'TMI']),
            ('Saturation', ['saturation_enabled', 'use_per_channel_saturation', 'saturation_r', 'saturation_g',
                            'saturation_b']),
            ('Contrast', ['contrast_enabled', 'use_per_channel_contrast', 'contrast_r', 'contrast_g', 'contrast_b']),
            ('Gamma', ['gamma_enabled', 'use_per_channel_gamma', 'gamma_r', 'gamma_g', 'gamma_b']),
            ('Gain and Offset', ['gain_offset_enabled', 'use_per_channel_gain_offset', 'gain_r', 'gain_g', 'gain_b',
                                 'offset_r', 'offset_g', 'offset_b']),
            ('Clamp', ['clamp', 'clamp_min', 'clamp_max']),
            ('Advanced', ['on', 'hue_shift_enabled']),
        ],
        # 1 turned the image white as soon as per channel gain and offset was on
        'defaults': {'offset_r': 0.0, 'offset_g': 0.0, 'offset_b': 0.0},
        'labels': {n: 'Per Channel' for n in ('use_per_channel_saturation', 'use_per_channel_contrast',
                                              'use_per_channel_gamma', 'use_per_channel_gain_offset')},
    },
    'ColorCorrectSaturationMap': maps_per_channel(['saturation'], 'use_per_channel_saturation'),
    'ColorCorrectTMIMap': {'main': ['input', 'TMI', 'mix', 'on']},
    'CombineNormalMap': {
        'main': ['input_1', 'normal_map_1_dial', 'input_2', 'normal_map_2_dial'],
        'labels': {'input_1': 'Normal 1', 'normal_map_1_dial': 'Strength 1', 'input_2': 'Normal 2',
                   'normal_map_2_dial': 'Strength 2'},
        'help': {'input_2': "Second normal map to combine; usually the detail on top of the base map"},
    },
    'CurvatureMap': {
        'main': ['mode', 'scale', 'power', 'invert'],
        # The shader compares the surface with itself pushed out by 1 unit. That was 1 cm; at 1 m every curve is past
        # the limit and the whole object white. Convex is the usual edge mask; All packs three masks in one color.
        'defaults': {'mode': 'convex', 'scale': 0.01},
        'help': {'mode': "Convex: edges and bumps. Concave: cavities. Composite: both as grey, 0.5 where flat. "
                         "All: concave in red, convex in green, composite in blue"},
    },
    'DebugMap': {
        'main': ['map_type', 'primitive_attribute_name', 'primitive_attribute_type', 'checkerboard', 'input_normal',
                 'input_normal_dial', 'input_normal_space'],
        'labels': {'map_type': 'Show', 'primitive_attribute_name': 'Attribute Name',
                   'primitive_attribute_type': 'Attribute Type'},
    },
    'DirectionalMap': {
        'main': ['color_a', 'color_b', 'input_normal', 'prime_direction', 'custom_direction', 'object_axis', 'bias'],
        'panels': [
            ('Adjustment', ['polarity', 'clamping_behavior', 'falloff_type', 'use_smoothstep', 'smoothstep_start',
                            'smoothstep_end']),
            ('Advanced', ['input_normal_dial', 'use_reference_space']),
        ],
        'defaults': {'custom_direction': [0.0, 0.0, 1.0]},  # up in Blender
        'labels': {'prime_direction': 'Direction', 'input_normal_dial': 'Normal Strength'},
        'ranges': {'bias': MAPS_0_1},
    },
    'DistortNormalMap': {
        'main': ['input_normals', 'amplitude_U', 'amplitude_V', 'frequency_U', 'frequency_V', 'seed'],
        'panels': [('Coordinates', ['noise_space', 'input_texture_coordinates', 'use_input_vectors', 'input_U',
                                    'input_V'])],
        # Gentler and finer than MoonRay's 1 and 1, which are two or three dents turned by up to 90 degrees.
        'defaults': {'amplitude_U': 0.4, 'amplitude_V': 0.4, 'frequency_U': [5.0, 5.0, 5.0],
                     'frequency_V': [5.0, 5.0, 5.0]},
        'labels': {'input_normals': 'Normal'},
    },
    'GradientMap': {
        'main': ['color_A', 'color_B', 'start', 'end', 'space', 'falloff_type', 'falloff_bias'],
        'panels': [
            ('Falloff', ['falloff_start', 'falloff_end', 'falloff_exponent', 'falloff_end_intensity']),
            ('Symmetric', ['symmetric', 'symmetric_center']),
        ],
        # Bottom to top of a 2 m object, and moving with it: render space swims with the camera. The natural falloff
        # (like a light's) is nearly all color B.
        'defaults': {'space': 'object', 'start': [0.0, 0.0, -1.0], 'end': [0.0, 0.0, 1.0], 'falloff_type': 'linear'},
        'labels': {'falloff_type': 'Falloff', 'falloff_bias': 'Bias'},
        'ranges': {'falloff_start': MAPS_0_1, 'falloff_end': MAPS_0_1, 'falloff_end_intensity': MAPS_0_1,
                   'falloff_bias': MAPS_0_1, 'symmetric_center': MAPS_0_1},
    },
    'HairMap': {
        'labels': {'column_uv_color': 'Multiply Color'},
        'ranges': {'bias': MAPS_0_1, 'gain': MAPS_0_1},
        'help': {'column_uv_color': "Multiplies the result. For an image with one color per hair, connect an ImageMap "
                                    "that has a HairColumnMap in its input texture coordinates"},
    },
    'ImageMap': {
        'main': ['texture', 'input_texture_coordinates', 'texture_coordinates', 'scale', 'offset', 'rotation_angle',
                 'gamma'],
        'panels': [
            ('Mapping', ['wrap_around', 'rotation_center', 'mip_bias', 'alpha_only']),
            ('Color Correction', []),
            ('Missing UDIMs', ['use_default_color_when_missing', 'default_color']),
        ],
        'labels': {'input_texture_coordinates': 'Coordinates', 'texture_coordinates': 'Coordinates From',
                   'rotation_angle': 'Rotation', 'gamma': 'Decode sRGB', 'mip_bias': 'Blur',
                   'use_default_color_when_missing': 'Use Default Color'},
        'help': {'input_texture_coordinates': "UV coordinates from another node, such as a projection. Only used when "
                                              "Coordinates From is Input Texture Coordinates"},
    },
    'ImageNormalMap': {
        'main': ['tangent_space_normal_texture', 'input_texture_coordinates', 'texture_coordinates', 'scale', 'offset',
                 'rotation_angle'],
        'panels': [
            ('Mapping', ['wrap_around', 'rotation_center', 'normal_encoding']),
            ('Missing UDIMs', ['use_default_value_when_missing', 'default_value']),
        ],
        'labels': {'tangent_space_normal_texture': 'Normal Texture', 'input_texture_coordinates': 'Coordinates',
                   'texture_coordinates': 'Coordinates From', 'rotation_angle': 'Rotation'},
    },
    'LODMap': {
        'main': ['near_value', 'far_value', 'mode', 'start', 'stop'],
        'help': {'start': "Where the blend from near to far value starts: the width of a pixel on the surface, or the "
                          "distance to the camera, in scene units",
                 'stop': "Where the blend from near to far value ends, in scene units"},
    },
    'LayerMap': MAPS_LAYER,
    'LayerMap_v2': MAPS_LAYER,
    'ListMap': maps_slots('map', 20, title='Maps'),
    'NoiseMap_v2': {
        'main': ['color_A', 'color_B', 'frequency_multiplier', 'max_level', 'persistence', 'distortion', 'color',
                 'seed'],
        'panels': [
            ('Adjustment', ['bias', 'gain', 'amplitude', 'invert', 'use_smoothstep', 'smoothstep']),
            ('Coordinates', ['space', 'input_texture_coordinates', 'translation', 'rotation', 'scale',
                             'rotation_order', 'transformation_order']),
            ('4D Noise', ['use_4D_noise', 'time']),
            ('Noise Type', ['noise_type', 'flow_angle', 'flow_advection_rate', 'lacunarity',
                            'distortion_noise_type']),
        ],
        # 1 is a barely visible gradient over a 2 m object. Octaves add detail, the gain contrast: Perlin noise stays
        # close to grey.
        'defaults': {'frequency_multiplier': 5.0, 'max_level': 3.0, 'gain': 0.7},
        'labels': {'frequency_multiplier': 'Frequency', 'max_level': 'Octaves', 'persistence': 'Roughness',
                   'color': 'RGB Noise', 'noise_type': 'Type'},
        'ranges': {'bias': MAPS_0_1, 'gain': MAPS_0_1},
        'help': {'frequency_multiplier': "Waves per unit of the chosen space: higher makes smaller detail",
                 'color': "Outputs a random color instead of a blend of color A and B"},
    },
    'NoiseWorleyMap_v2': MAPS_WORLEY,
    'NoiseWorleyMap_v3': MAPS_WORLEY,
    'OpMap': {
        'main': ['operation', 'op1', 'op2', 'op1_factor', 'op2_factor', 'clamp', 'tolerance'],
        'defaults': {'operation': 'multiply'},  # Add with the white op2 made everything brighter than white
    },
    'OpenVdbMap': MAPS_VDB,
    'OpenVdbMap_v2': MAPS_VDB,
    'ProjectCameraMap': {
        'main': ['black_outside_projection', 'project_on_back_faces'],
        'panels': [
            ('Window', ['use_custom_window_coordinates', 'window_x_min', 'window_x_max', 'window_y_min',
                        'window_y_max']),
            ('Advanced', ['use_reference_space']),
        ],
    },
    'ProjectCameraMap_v2': {
        'main': ['texture', 'black_outside_projection', 'project_on_back_faces', 'aspect_ratio_source',
                 'custom_aspect_ratio'],
        'panels': [('Advanced', ['gamma', 'alpha_only', 'unpremultiply', 'use_reference_space'])],
        'labels': {'gamma': 'Decode sRGB'},
    },
    'ProjectCameraNormalMap': {
        'main': ['texture', 'project_on_back_faces', 'aspect_ratio_source', 'custom_aspect_ratio', 'normal_encoding',
                 'use_reference_space'],
    },
    'ProjectCylindricalMap': {
        'main': ['translate', 'rotate', 'scale', 'black_outside_projection'],
        'panels': [('Advanced', ['project_on_outward_surfaces', 'project_on_inward_surfaces', *MAPS_TRS,
                                 'use_reference_space'])],
        'defaults': {**MAPS_Z_UP, 'scale': [2.0, 2.0, 2.0]},  # 1 covered only the middle half of a 2 m object
        'labels': MAPS_PROJECT_LABELS,
        'help': {**MAPS_PROJECT_HELP, 'scale': "Size of the projection in scene units: Y is its height"},
    },
    'ProjectPlanarMap': {
        'main': ['translate', 'rotate', 'scale', 'black_outside_projection', 'project_on_back_faces'],
        **MAPS_PLANAR,
    },
    'ProjectPlanarNormalMap': {
        'main': ['texture', 'translate', 'rotate', 'scale', 'wrap_around', 'normal_encoding'],
        **MAPS_PLANAR,
    },
    'ProjectSphericalMap': {
        'main': ['translate', 'rotate', 'scale'],
        'panels': [('Advanced', [*MAPS_TRS, 'use_reference_space'])],
        'defaults': {**MAPS_Z_UP, 'scale': [1.0, -1.0, 1.0]},  # its V runs downwards: images were upside down
        'labels': MAPS_PROJECT_LABELS,
        'help': {**MAPS_PROJECT_HELP, 'scale': "Only its proportions and signs matter: -1 in Y puts images upright"},
    },
    'ProjectTriplanarMap': maps_triplanar(['gamma'], ['use_reference_space', 'debug_mode']),
    'ProjectTriplanarMap_v2': maps_triplanar(['gamma'], ['input_position_source', 'input_position', 'input_normal']),
    'ProjectTriplanarNormalMap': maps_triplanar(['normal_encoding'], ['use_reference_space']),
    'ProjectTriplanarNormalMap_v2': maps_triplanar(
        ['normal_encoding'], ['input_position_source', 'input_position', 'input_normal']),
    'ProjectTriplanarUdimMap': {
        'main': ['translate', 'rotate', 'scale', 'use_correct_uv'],
        'panels': [
            *((a.upper(), [f'{a}_{n}' for n in ('scale', 'offset', 'rotation', 'rotation_center')]) for a in 'xyz'),
            ('Advanced', [*MAPS_TRS, 'use_reference_space']),
        ],
        'defaults': MAPS_Z_UP,
        'labels': MAPS_PROJECT_LABELS,
        'help': MAPS_PROJECT_HELP,
    },
    'RampMap': {
        'main': ['colors', 'positions', 'interpolations', 'ramp_type', 'input', 'space', 'uv_repeat'],
        'panels': [('Advanced', ['texture_coordinates', 'input_texture_coordinates', 'wrap_type', 'uv_wave',
                                 'color_space'])],
        # 0 gave hard steps instead of a ramp; render space swims with the camera.
        'defaults': {'interpolations': [1, 1, 1, 1], 'space': 'texture'},
        'labels': {'ramp_type': 'Shape', 'uv_repeat': 'Repeat', 'uv_wave': 'Wave', 'wrap_type': 'Wrap'},
        'help': {'colors': "Colors of the ramp's knots, as 'r g b; r g b; ...'",
                 'positions': "Position of each knot, 0 to 1, separated by spaces: one per color"},
    },
    'RemapMap': {
        'main': ['input', 'input_min', 'input_max', 'output_min', 'output_max', 'midpoint_bias', 'remap_method'],
        'panels': [
            ('Clamp', ['clamp', 'clamp_min', 'clamp_max']),
            ('RGB', ['input_min_RGB', 'input_max_RGB', 'output_min_RGB', 'output_max_RGB', 'midpoint_bias_RGB',
                     'clamp_RGB', 'clamp_min_RGB', 'clamp_max_RGB']),
        ],
        'ranges': {'midpoint_bias': MAPS_0_1},
    },
    'SwitchColorMap': maps_slots('input', 64, ['choice']),
    'SwitchFloatMap': maps_slots('input', 64, ['choice']),
    'SwitchNormalMap': maps_slots('input', 64, ['choice']),
    'ToonMap': {
        'main': ['fill_color', 'outline_color', 'crease_color', 'mode', 'outline_scale', 'crease_scale',
                 'crease_threshold', 'outline_threshold'],
        # Ink on paper; it was a black object with white outlines and red creases.
        'defaults': {'fill_color': [1.0, 1.0, 1.0], 'outline_color': [0.0, 0.0, 0.0],
                     'crease_color': [0.0, 0.0, 0.0]},
        'labels': {'outline_scale': 'Outline Width', 'crease_scale': 'Crease Width',
                   'crease_threshold': 'Crease Angle'},
    },
    'TransformNormalMap': {'main': ['input_normal', 'transform', 'decode_input_normal']},
    'TransformSpaceMap': {
        'main': ['input', 'input_type', 'from_space', 'to_space'],
        'panels': [('Advanced', ['concatenate_instance_level_transforms', 'use_custom_window_coordinates',
                                 'window_x_min', 'window_x_max', 'window_y_min', 'window_y_max'])],
    },
    'UVTransformMap': {
        'main': ['scale', 'offset', 'rotation_angle', 'rotation_center', 'space', 'rotation_axis'],
        'labels': {'rotation_angle': 'Rotation'},
    },
    'UsdPrimvarReader_float': MAPS_PRIMVAR,
    'UsdPrimvarReader_float2': MAPS_PRIMVAR,
    'UsdPrimvarReader_float3': MAPS_PRIMVAR,
    'UsdPrimvarReader_int': MAPS_PRIMVAR,
    'UsdPrimvarReader_normal': MAPS_PRIMVAR,
    'UsdPrimvarReader_point': MAPS_PRIMVAR,
    'UsdPrimvarReader_vector': MAPS_PRIMVAR,
    'UsdUVTexture': {
        'main': ['file', 'st', 'output_mode', 'sourceColorSpace', 'wrapS', 'wrapT', 'scale', 'bias', 'fallback'],
        'labels': {'st': 'UV', 'output_mode': 'Output', 'wrapS': 'Wrap U', 'wrapT': 'Wrap V'},
        'help': {'st': "UV coordinates to read the texture at. Connect a node: without one the whole object gets a "
                       "single texel. ImageMap reads the mesh's UVs by itself"},
    },
    'WireframeMap': {
        'main': ['line_color', 'fill_color', 'line_width', 'raster'],
        'labels': {'raster': 'Width in Pixels'},
        'help': {'raster': "On: the line width is in pixels. Off: in scene units (try 0.01)",
                 'line_width': "Width of the lines, in pixels or scene units"},
    },
})
