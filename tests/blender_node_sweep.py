# Translator check, per Blender Math / Vector Math operation and texture node: an emission plane rendered by MoonRay
# (scalar and vectorized) and Cycles, compared by min/max/trimmed mean of |value|.
#   blender.exe -b --factory-startup --python D:\hdMoonray\tests\blender_node_sweep.py -- <addon_parent> <out_prefix> [op...]
# Writes <out_prefix>_sweep.txt. Fails if scalar and vectorized MoonRay disagree, or a trimmed mean is off Cycles' by more
# than 2% + 0.02 (12% for ops with singularities; Gabor is approximated and only reported). Voronoi features use MoonRay's
# own random points, so only their statistics can match (Scale 40: about 1600 cells in view).
import sys, bpy
addon_parent, out = sys.argv[sys.argv.index('--') + 1:][:2]
sys.path.insert(0, addon_parent)
import moonray_hydra; moonray_hydra.register()
s = bpy.context.scene
bpy.ops.object.select_all(action='SELECT'); bpy.ops.object.delete()
bpy.ops.mesh.primitive_plane_add(size=2); plane = bpy.context.object
m = bpy.data.materials.new('P'); plane.data.materials.append(m)
bpy.ops.object.camera_add(location=(0, 0, 3)); s.camera = bpy.context.object
s.camera.data.type = 'ORTHO'; s.camera.data.ortho_scale = 2
w = bpy.data.worlds.new('W'); w.node_tree.nodes['Background'].inputs['Color'].default_value = (0, 0, 0, 1); s.world = w
s.render.resolution_x = s.render.resolution_y = 48
s.render.image_settings.file_format = 'OPEN_EXR'; s.view_settings.view_transform = 'Standard'
s.moonray.pixel_samples = 1; s.moonray.denoise = False; s.cycles.samples = 4; s.cycles.use_denoising = False
nt = m.node_tree
def build(kind, op):
    for n in list(nt.nodes):
        if n.bl_idname != 'ShaderNodeOutputMaterial': nt.nodes.remove(n)
    em0 = nt.nodes.new('ShaderNodeEmission'); nt.links.new(em0.outputs[0], nt.nodes['Material Output'].inputs['Surface'])
    ab = nt.nodes.new('ShaderNodeVectorMath'); ab.operation = 'ABSOLUTE'; nt.links.new(ab.outputs[0], em0.inputs['Color'])
    class _E: inputs = {'Color': ab.inputs[0]}
    em = _E
    tc = nt.nodes.new('ShaderNodeTexCoord')
    sc = nt.nodes.new('ShaderNodeVectorMath'); sc.operation = 'MULTIPLY_ADD'
    nt.links.new(tc.outputs['Generated'], sc.inputs[0]); sc.inputs[1].default_value = (4, 3, 2); sc.inputs[2].default_value = (-2, -1, 0.5)
    p = sc.outputs[0]
    if kind == 'math':
        sep = nt.nodes.new('ShaderNodeSeparateXYZ'); nt.links.new(p, sep.inputs[0])
        n = nt.nodes.new('ShaderNodeMath'); n.operation = op
        nt.links.new(sep.outputs['X'], n.inputs[0]); nt.links.new(sep.outputs['Y'], n.inputs[1]); n.inputs[2].default_value = 0.7
        nt.links.new(n.outputs[0], em.inputs['Color'])
    elif kind == 'vec':
        n = nt.nodes.new('ShaderNodeVectorMath'); n.operation = op
        nt.links.new(p, n.inputs[0]); n.inputs[1].default_value = (1.5, -0.5, 2.0); n.inputs[2].default_value = (0.3, 0.6, 0.9)
        n.inputs[3].default_value = 1.7
        o = n.outputs['Vector'] if op not in ('DOT_PRODUCT', 'DISTANCE', 'LENGTH') else n.outputs['Value']
        nt.links.new(o, em.inputs['Color'])
    elif kind == 'sep':  # Separate Color in a mode, back to a vector
        n = nt.nodes.new('ShaderNodeSeparateColor'); n.mode = op; nt.links.new(tc.outputs['Generated'], n.inputs[0])
        cx = nt.nodes.new('ShaderNodeCombineXYZ')
        for i in range(3): nt.links.new(n.outputs[i], cx.inputs[i])
        nt.links.new(cx.outputs[0], em.inputs['Color'])
    elif kind == 'comb':  # Combine Color in a mode, from the coordinates
        sep = nt.nodes.new('ShaderNodeSeparateXYZ'); nt.links.new(tc.outputs['Generated'], sep.inputs[0])
        n = nt.nodes.new('ShaderNodeCombineColor'); n.mode = op
        for i in range(3): nt.links.new(sep.outputs[i], n.inputs[i])
        nt.links.new(n.outputs[0], em.inputs['Color'])
    elif kind == 'ramp':  # translators built on RampMap, over x of the coordinates
        sep = nt.nodes.new('ShaderNodeSeparateXYZ'); nt.links.new(tc.outputs['Generated'], sep.inputs[0])
        x = sep.outputs['X']
        n = nt.nodes.new(op)
        if op == 'ShaderNodeFloatCurve':
            n.mapping.curves[0].points.new(0.3, 0.8); n.mapping.curves[0].points.new(0.7, 0.1); n.mapping.update()
            nt.links.new(x, n.inputs['Value'])
        elif op == 'ShaderNodeRGBCurve':
            n.mapping.curves[3].points.new(0.4, 0.75); n.mapping.curves[0].points.new(0.6, 0.2); n.mapping.update()
            nt.links.new(tc.outputs['Generated'], n.inputs['Color'])
        elif op == 'ShaderNodeValToRGB':
            els = n.color_ramp.elements
            for i in range(10): els.new(0.05 + i * 0.09)
            for i, e in enumerate(els): e.color = ((i * 0.37) % 1, (i * 0.61) % 1, (i * 0.13) % 1, 1)
            nt.links.new(x, n.inputs['Fac'])
        else:
            lo, span = (1000, 11000) if op == 'ShaderNodeBlackbody' else (380, 400)
            mul = nt.nodes.new('ShaderNodeMath'); mul.operation = 'MULTIPLY_ADD'
            nt.links.new(x, mul.inputs[0]); mul.inputs[1].default_value = span; mul.inputs[2].default_value = lo
            nt.links.new(mul.outputs[0], n.inputs[0])
        nt.links.new(n.outputs[0], em.inputs['Color'])
    elif kind == 'voronoi':  # feature:output[:metric]
        feature, output, *metric = op.split(':')
        n = nt.nodes.new('ShaderNodeTexVoronoi'); n.feature = feature; n.inputs['Scale'].default_value = 40
        if metric: n.distance = metric[0]
        nt.links.new(tc.outputs['Generated'], n.inputs['Vector'])
        nt.links.new(n.outputs[output], em.inputs['Color'])
    else:
        n = nt.nodes.new(op)
        if 'Vector' in n.inputs: nt.links.new(tc.outputs['Generated'], n.inputs['Vector'])
        o = n.outputs['Color'] if 'Color' in n.outputs else n.outputs[0]
        nt.links.new(o, em.inputs['Color'])
def stats(f):
    img = bpy.data.images.load(f, check_existing=False); px = img.pixels[:]; bpy.data.images.remove(img)
    v = [px[i] + px[i+1] + px[i+2] for i in range(0, len(px), 4)]
    v.sort()
    k = len(v) // 20  # 5% trimmed mean: singular ops (tan, divide by ~0) blow up plain means
    return v[0], v[-1], sum(v[k:len(v) - k]) / (len(v) - 2 * k)
MATH = ['ADD','SUBTRACT','MULTIPLY','DIVIDE','MULTIPLY_ADD','POWER','LOGARITHM','SQRT','INVERSE_SQRT','ABSOLUTE','EXPONENT','MINIMUM','MAXIMUM','LESS_THAN','GREATER_THAN','SIGN','COMPARE','SMOOTH_MIN','SMOOTH_MAX','ROUND','FLOOR','CEIL','TRUNC','FRACT','MODULO','FLOORED_MODULO','WRAP','SNAP','PINGPONG','SINE','COSINE','TANGENT','ARCSINE','ARCCOSINE','ARCTANGENT','ARCTAN2','SINH','COSH','TANH','RADIANS','DEGREES']
VEC = ['ADD','SUBTRACT','MULTIPLY','DIVIDE','MULTIPLY_ADD','CROSS_PRODUCT','PROJECT','REFLECT','REFRACT','FACEFORWARD','DOT_PRODUCT','DISTANCE','LENGTH','SCALE','NORMALIZE','ABSOLUTE','POWER','SIGN','MINIMUM','MAXIMUM','FLOOR','CEIL','FRACTION','MODULO','WRAP','SNAP','SINE','COSINE','TANGENT']
TEX = ['ShaderNodeTexNoise','ShaderNodeTexVoronoi','ShaderNodeTexWave','ShaderNodeTexMagic','ShaderNodeTexBrick','ShaderNodeTexChecker','ShaderNodeTexGradient','ShaderNodeTexWhiteNoise','ShaderNodeTexGabor']
VORONOI = ['F1:Distance', 'F1:Color', 'F1:Position', 'F2:Distance', 'F2:Color', 'F2:Position', 'SMOOTH_F1:Distance',
           'DISTANCE_TO_EDGE:Distance', 'N_SPHERE_RADIUS:Radius', 'F1:Distance:MANHATTAN', 'F1:Position:MANHATTAN',
           'F2:Distance:CHEBYCHEV', 'F1:Position:MINKOWSKI']
cases = [('math', o) for o in MATH] + [('vec', o) for o in VEC] + [('tex', t) for t in TEX] +     [(k, m) for k in ('sep', 'comb') for m in ('RGB', 'HSV', 'HSL')] + [('voronoi', v) for v in VORONOI] +     [('ramp', r) for r in ('ShaderNodeFloatCurve', 'ShaderNodeRGBCurve', 'ShaderNodeValToRGB', 'ShaderNodeBlackbody',
                           'ShaderNodeWavelength')]
only = sys.argv[sys.argv.index('--') + 3:]
APPROX = {'ShaderNodeTexGabor'}  # approximated by Perlin noise
SINGULAR = {'DIVIDE', 'POWER', 'LOGARITHM', 'INVERSE_SQRT', 'TANGENT'}  # a few huge pixels: looser tolerance
lines, bad = [], []
for kind, op in cases:
    if only and op not in only and kind not in only: continue
    build(kind, op)
    r = {}
    for eng, mode in (('HYDRA_MOONRAY', 'scalar'), ('HYDRA_MOONRAY', 'vectorized'), ('CYCLES', 'cycles')):
        s.render.engine = eng
        if eng == 'HYDRA_MOONRAY': s.moonray.execution_mode = mode
        f = f'{out}_{mode}.exr'; s.render.filepath = f; bpy.ops.render.render(write_still=True)
        r[mode] = stats(f)
    tol = lambda a, b: all(abs(x - y) <= 0.02 * max(1.0, abs(y)) + 0.02 for x, y in zip(a, b))
    flag = ('OK ' if tol(r['scalar'], r['vectorized']) else 'VEC') + (' ' if tol(r['scalar'], r['cycles']) else ' CYC')
    line = f"{flag} {kind}:{op:<22} " + '  '.join(f"{k[:3]} {a:8.3f} {b:8.3f} {c:8.3f}" for k, (a, b, c) in r.items())
    lines.append(line)
    # Means only: MoonRay's edge pixels make min/max noisy.
    rel = 0.12 if op in SINGULAR else 0.02
    mean_off = abs(r['scalar'][2] - r['cycles'][2]) > rel * max(1.0, abs(r['cycles'][2])) + 0.02
    if flag.startswith('VEC') or (mean_off and op not in APPROX):
        bad.append(line)
open(out + '_sweep.txt', 'w').write('\n'.join(lines))
print('\n'.join(bad))
print('SWEEP_DONE', len(lines), 'cases,', len(bad), 'failing')
if bad:
    sys.exit(1)
print('MOONRAY_TEST_OK')
