**MoonRay 1.0.0 for Blender 5.3, Houdini 22 and Maya 2026 on Windows**: DreamWorks' OpenMoonRay path tracer, as a render engine in Blender, in Solaris and husk, and for final frames in Maya. Free, Apache License 2.0. This is an unofficial port.

![MoonRay's materials rendered in Blender](https://raw.githubusercontent.com/devanshutak25/hdMoonray/v1.0.0/docs/material_gallery.jpg)

### Highlights
- **Blender:** final, viewport and preview renders with Blender's own shader nodes or 113 of MoonRay's. Baking, passes, light groups, motion blur and checkpoints.
- **Houdini:** MoonRay's shader nodes with a material builder, and LOPs for render settings and light filters. Volumes straight from SOPs, also with Karma's pyro and volume materials. Light linking, deep images.
- **Maya:** final frames with Maya's and Arnold's standard surfaces, textures, lights, AOVs and light groups. New in this release.
- Cryptomatte and denoising in all three.
- The CPU does it all, or an NVIDIA RTX GPU traces the rays (XPU mode, in Blender and Houdini).

### Download
| File | For |
|---|---|
| `moonray_blender_1.0.0.zip` | Blender 5.3 only, not 5.4 |
| `moonray_houdini_1.0.0.zip` | Houdini 22.0 (tested with 22.0.429 and 22.0.508) |
| `moonray_maya_1.0.0.zip` | Maya 2026 with MayaUSD 0.34.5 |
| `SHA256SUMS.txt` | Checksums of the zips |

You need Windows 11 and a processor with AVX2. Houdini and Maya also need a recent [Visual C++ Redistributable](https://aka.ms/vs/17/release/vc_redist.x64.exe). For GPU rendering: an NVIDIA RTX GPU with driver 570 or newer; tested only on an RTX 4090.

### Install
**Blender:** don't unzip. Preferences > Get Extensions > **Install from Disk**, pick the zip, then choose **MoonRay** as the render engine.

**Houdini:** close it and unzip into `Documents\houdini22.0\packages`, so that `moonray.json` and the `moonray_houdini` folder are next to each other there. Choose **MoonRay** as the renderer in Solaris.

**Maya:** close it and unzip into `Documents\maya\2026\modules`, so that `moonray.mod` and the `moonray_maya` folder are next to each other there. Load `moonrayForMaya` in the Plug-in Manager, then choose **MoonRay** in Render Settings > Render Using.

[Install and first render](https://github.com/devanshutak25/hdMoonray/blob/v1.0.0/README.md#install) · [Known issues](https://github.com/devanshutak25/hdMoonray/blob/v1.0.0/README.md#known-issues) · [Changelog](https://github.com/devanshutak25/hdMoonray/blob/v1.0.0/CHANGELOG.md) · [Report a problem](https://github.com/devanshutak25/hdMoonray/issues)

### Good to know
- Houdini's viewport, and Maya's Render View, Render Sequence and Batch Render, are tested by scripts in the real windows.
- Houdini: motion blur in the viewport needs time samples, as with Karma: files with samples blur; for LOP or SOP animation add a Motion Blur LOP and set its Camera Prim, or have a Render Settings LOP before it.
- Houdini: with Karma's volume materials, noise nodes have no effect and fire's brightness differs from Karma's. Objects without a material are about twice as bright as in Karma.
- Blender: rendered viewports take turns, and have no motion blur.
- Maya: final frames only, always as EXR. There is no IPR or viewport renderer. A region render is black outside the region.
- One Cryptomatte type per render.
- The zips contain NVIDIA code under NVIDIA's terms: see `NOTICE` and `licenses` in each zip.

Based on [OpenMoonRay](https://github.com/OpenMoonRay/openmoonray) by DreamWorks Animation, and on the [Moonraker](https://github.com/mnraker) Windows port by Alex Fuller and Alex Santo. Not affiliated with or endorsed by DreamWorks Animation, the Blender Foundation, SideFX, Autodesk or NVIDIA.
