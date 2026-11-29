# Material and world previews through the MoonRay engine (bl_use_preview), headless:
#   blender.exe -b --factory-startup --python D:\hdMoonray\tests\blender_preview.py -- <addon_parent> <out_dir>
# The user's scene asks for a fisheye camera with depth of field and 1024 samples, which previews must ignore.
# Renders every preview twice (crash and hang check), prints the time of each, fails on a black preview or one slower
# than 30 s. Writes <out_dir>/previews.png (one tile per material, then the worlds).
# A world preview hides every object: hdMoonray then gives the lights an invisible placeholder geometry
# (RenderDelegate::assignLightsPlaceholder), since MoonRay only renders lights some geometry is assigned to.
import sys
import time
from pathlib import Path

import bpy

addon_parent, out_dir = sys.argv[sys.argv.index('--') + 1:][:2]
out_dir = Path(out_dir)
out_dir.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, addon_parent)
import moonray_hydra  # noqa: E402
moonray_hydra.register()

s = bpy.context.scene
s.render.engine = 'HYDRA_MOONRAY'
s.moonray.pixel_samples = 1024
s.camera.data.type, s.camera.data.panorama_type = 'PANO', 'FISHEYE_EQUIDISTANT'
s.camera.data.dof.use_dof, s.camera.data.dof.aperture_fstop = True, 0.1


def principled(name, **inputs):
    m = bpy.data.materials.new(name)
    bsdf = m.node_tree.nodes['Principled BSDF']
    for k, v in inputs.items():
        bsdf.inputs[k].default_value = v
    return m, m.node_tree, bsdf


red, nt, bsdf = principled('VoronoiRed', **{'Base Color': (0.9, 0.1, 0.1, 1)})
nt.links.new(nt.nodes.new('ShaderNodeTexVoronoi').outputs['Color'], bsdf.inputs['Base Color'])
metal = principled('Metal', Metallic=1.0, Roughness=0.2)[0]
glass = principled('Glass', **{'Transmission Weight': 1.0, 'Roughness': 0.0})[0]
emit, nt, bsdf = principled('Emission', **{'Emission Color': (0.2, 0.5, 1.0, 1), 'Emission Strength': 2.0})
toon = bpy.data.materials.new('MoonRayToon')  # a MoonRay node
nt = toon.node_tree
nt.nodes.remove(nt.nodes['Principled BSDF'])
node = nt.nodes.new('MoonRay_DwaToonMaterial')
nt.links.new(node.outputs[0], nt.nodes['Material Output'].inputs['Surface'])
# A procedural world (a MoonRay MeshLight dome) and a constant one (an EnvLight). Not a Gradient texture: the preview
# camera looks down -X, where it is 0 (black in Cycles too).
world = bpy.data.worlds.new('Noise')
noise = world.node_tree.nodes.new('ShaderNodeTexNoise')
world.node_tree.links.new(noise.outputs['Color'], world.node_tree.nodes['Background'].inputs['Color'])
const = bpy.data.worlds.new('Constant')
const.node_tree.nodes['Background'].inputs['Color'].default_value = (0.2, 0.4, 0.8, 1)

ids = [red, metal, glass, emit, toon, world, const]
tiles, bad = [], []
for rep in range(2):
    for idb in ids:
        t0 = time.time()
        idb.asset_generate_preview()
        dt = time.time() - t0
        p = idb.preview
        w, h = p.image_size
        px = p.image_pixels_float[:]
        mean = sum(px[i] + px[i + 1] + px[i + 2] for i in range(0, len(px), 4)) / max(1, len(px) // 4)
        line = f"preview {idb.name:<12} pass {rep}: {dt:5.2f} s {w}x{h} mean {mean:.3f}"
        print(line, flush=True)
        if not w or dt > 30 or mean < 0.01:
            bad.append(line)
        if rep == 1:
            img = bpy.data.images.new(f'tile_{idb.name}', w, h)
            img.pixels.foreach_set(px)
            img.filepath_raw, img.file_format = str(out_dir / f'preview_{idb.name}.png'), 'PNG'
            img.save()
            tiles.append(img.filepath_raw)

try:
    import OpenImageIO as oiio
    bufs = [oiio.ImageBuf(t) for t in tiles]
    w = bufs[0].spec().width
    mosaic = oiio.ImageBuf(oiio.ImageSpec(w * len(bufs), bufs[0].spec().height, bufs[0].spec().nchannels, oiio.UINT8))
    for i, buf in enumerate(bufs):
        oiio.ImageBufAlgo.paste(mosaic, w * i, 0, 0, 0, buf)
    mosaic.write(str(out_dir / 'previews.png'))
except Exception as e:  # the tiles are there anyway
    print('no mosaic:', e)
print('PREVIEW_DONE', len(bad), 'failing')
if bad:
    print('\n'.join(bad))
    sys.exit(1)
print('MOONRAY_TEST_OK')
