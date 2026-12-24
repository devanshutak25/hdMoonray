# MoonRay for Blender

MoonRay as a render engine in Blender 5.3 on Windows: final frames, animations, the viewport, previews and baking.

## Install

Needs Blender 5.3 (the libraries are built for its version of USD) and a processor with AVX2. The GPU mode needs an NVIDIA
RTX GPU; without one, MoonRay renders on the CPU.

1. Get `moonray_blender_1.0.0.zip`, and don't unzip it.
2. In Blender: Edit > Preferences > Get Extensions, open the menu at the top right (the arrow), **Install from Disk...**,
   and pick the zip.
3. If it isn't on yet, turn on **MoonRay** under Preferences > Add-ons.
4. In Render Properties, set Render Engine to **MoonRay** and press F12. **Device**, below it, picks the CPU or
   **GPU + CPU (XPU)**.

- **Update:** install the new zip over the old one, then restart Blender: until then it goes on with the old libraries.
- **Uninstall:** Preferences > Add-ons > MoonRay > Uninstall. If MoonRay has rendered since Blender started, Blender deletes
  its libraries (530 MB) at the next start.
- Files saved with MoonRay open without the add-on, with another render engine. Their MoonRay nodes need the add-on.

## Good to know

- Any file made for Cycles or EEVEE renders after you change the render engine. What MoonRay can't do is approximated or
  left out, with a message in the console (Window > Toggle System Console). When a frame can't render, Blender says why.
- MoonRay's own shaders are in the shader editor under Add > MoonRay. Other render engines, and the Material Preview
  shading of the viewport (EEVEE's), don't show them.
- MoonRay renders one image at a time. With several rendered viewports, or a final render next to one, each waits for its
  turn and may stay empty or unchanged until then.
- To build the add-on from source: [README](../../README.md#build).

## Features

"Tested" means that a test renders and checks it (`tests/blender_*.py`).

| Area | State | Where |
|---|---|---|
| Final, viewport and preview renders; CPU (vectorized, scalar) and GPU (XPU) | Tested | Render > Device |
| Denoising: OpenImageDenoise, OptiX; render (on by default) and viewport | Tested | Render > Sampling > Denoising |
| Viewport samples apart from the render's | Tested | Render > Sampling > Viewport |
| Depth of field, panoramas (equirectangular, fisheye) | Tested | Camera |
| Blender shader nodes, 113 MoonRay nodes, displacement, bump | Tested, with approximations (printed on the console) | Shader editor |
| Color attributes, named attributes, extra UV maps, object properties, Object Info | Tested | Attribute, Color Attribute, UV Map nodes |
| Subdivision while rendering, with creases | Tested; Adaptive Error not tested | Object > Subdivision |
| Curves as ribbons or tubes | Tested | Object > Curves |
| Ray visibility per object and light | Camera tested | Object > Ray Visibility |
| Light and shadow linking, lights without shadow | Tested | Object > Shading |
| Light filters: gobo, barn doors, blocker, decay, color by distance, intensity | Tested | Light > Light Filters |
| Diffuse and glossy influence (Cycles ignores it) | Tested | Light |
| Light textures, spread, two-sided, shadow distances | Built, not tested | Light |
| Motion blur: object, deformation, camera | Tested | Render > Motion Blur |
| Motion blur: instances, particle hair | Tested | Render > Motion Blur |
| Custom bokeh image; one stereo eye per render, also for equirectangular | Tested | Camera |
| Camera inside a medium: refraction only, scalar mode only | Tested | Camera > Medium |
| Sample map: an image that scales samples per pixel, uniform sampling only | Tested | Camera > Sampling |
| Checkpoints and resume; one frame split across machines, and merging | Tested | Render > Partial Renders |
| Velocity blur, curved and rotating motion paths, blur regions | Tested | Object > Motion Blur |
| Display filters, each into its own pass; final renders only | Tested | View Layer > Passes |
| Light visibility AOV; position, normal, UV and color per Cryptomatte id | Tested | View Layer > Passes |
| Volume light filter (OpenVDB), clear radius | Tested | Light |
| Ignore Shadows From: a collection that casts no shadows on an object | Tested | Object > Shading |
| Light portals; the world then only lights through them | Tested | Light |
| World volume with constant values | Tested | World |
| Physical sky, single and multiple scattering | Tested: within 5% and 10% of Cycles; Hosek / Wilkie is an approximation (a tenth off up to turbidity 4) | World > Sky Texture |
| Volume objects (OpenVDB, sequences): one density grid, no temperature or color grids | Tested | Material > Volume |
| Pointiness | Tested | Geometry node |
| Motion blur: lights, curves | Built, not tested | Render > Motion Blur |
| Passes, LPE/material/primvar AOVs with presets, Cryptomatte, light groups, one group per light | Tested | View Layer |
| Baking: combined, emission, diffuse color, normal (tangent, world), position, ambient occlusion | Tested against Cycles, texel by texel | Render > Bake |
| Deep EXR, RDLA export | Tested | Render > Extra Files |
| Material override (clay renders) | Tested | View Layer > Override |
| Reload textures | Built, not tested | Render > Performance > Textures |

## Defaults

New nodes and settings start from values that suit Blender, not always MoonRay's own (which assume centimetres and Y up).
Nodes: `node_layout.py`, each change with its reason. Render settings: `DEFAULTS` in `settings.py`.

- Nodes in saved files keep their values. Render settings that were never changed in a file take the new defaults: more
  bounces (8 in all, 3 diffuse, 3 glossy, 6 mirror), transparent shadows for Alpha/Presence, denoised final renders and
  8x8 viewport samples. For the old look: 5, 2, 2, 3, Transparent Shadows off, Denoise > Render off, viewport samples 0.

## What it doesn't do

Compared with [hcycles](https://github.com/devanshutak25/hcycles) (Cycles for Houdini):

- **MoonRay has no equivalent:** shadow catcher, holdout, per-light bounce limits, OSL, path guiding, DLSS, shadow colors.
- **Blender's Hydra export doesn't send it:** point clouds, per-instance attributes.
- **Not done:** motion blur of volumes; motion blur in the viewport, where Blender sends one time sample and lets
  engines change the frame only in final renders (Cycles' has none either); textured world volumes; baking from selected
  to active; resuming a stopped render; choosing GPU devices; stopping farm renders on missing textures.
