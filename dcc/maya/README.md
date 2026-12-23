# MoonRay for Maya 2026 (first stage)

Final frames only: Render View, render sequence, batch render. There is no viewport renderer yet.
Tested in batch, with small scenes compared to Arnold's image. The Render View and production scenes are untested: see
"Not verified".

## How a frame renders

1. Maya exports the current frame, render layer and camera to USD (`mayaUSDExport`). `moonray_usd.py` then adds what
   MayaUSD leaves out: materials, textures, lights, the camera's framing and how objects render (below).
2. A `mayapy` process loads that USD in the hdMoonray delegate, built against MayaUSD's USD 0.25.5. Settings go in as
   `moonray:sceneVariable:<name>` render settings, as in Solaris. The delegate writes the scene as RDL.
3. `moonray.exe` renders the RDL to an EXR.
4. `denoise.exe` and MayaUSD's `oiiotool.exe` finish the image, if it is denoised or has a Cryptomatte.

Why not `usdrecord`: MayaUSD ships it, but it has no way to pass render settings. `UsdImagingGL.Engine` takes settings
but gives Python no pixels. Rendering through RDL is what hdMoonray's own `hd_usd2rdl` is for.

The delegate and MoonRay never load into Maya, so Maya can stay on its default USD (0.24.11).

## Prerequisites

- Maya 2026 (`MAYA_ROOT`, default `D:/Program Files/Maya2026`).
- MayaUSD 0.34.5 (`MAYAUSD_ROOT`, default `C:/Program Files/Autodesk/MayaUSD/Maya2026/0.34.5/mayausd/USD_0.25.5`).
  Its `devkit.zip` has the USD headers and import libraries. Nothing needs downloading.
- MoonRay core built and installed in `install/core`.

## Build and install

```powershell
. D:\hdMoonray\scripts\env.ps1
cd D:\hdMoonray\dcc
cmake --preset maya
cmake --build --preset maya -j 4
```

This fills `install/maya`. Then point Maya at the module, in a shell or in `Maya.env`:

```powershell
$env:MAYA_MODULE_PATH = "D:\hdMoonray\install\maya\modules;$env:MAYA_MODULE_PATH"
```

Load `moonrayForMaya` in the Plug-in Manager and tick "Auto load": Maya's Batch Render starts another Maya, which needs
the plug-in too. Then pick Render Settings > Render Using > MoonRay.

Command line:

```powershell
& "D:\Program Files\Maya2026\bin\Render.exe" -r moonray -s 1 -e 10 -cam shot -samples 4 -threads 4 -rd D:\out scene.mb
```

`-help` after `-r moonray` lists the flags. A failed render gives a non-zero exit code. Several renderable cameras get a
folder each, unless the file name has `<Camera>`. Set `MOONRAY_MAYA_KEEP_FILES=1` to keep each frame's files.

What MoonRay reports goes to the Script Editor: `Error:` lines as warnings, `Fatal:` lines (such as a texture it can't
open, which renders magenta) as errors. The image is written all the same, and the exit code stays 0. The render
processes end with Maya, even if it is killed.

## Test

```powershell
cd D:\hdMoonray
python tests\run.py test_maya_lights test_maya_materials test_maya_outputs test_maya_processes    # without Maya
python tests\run.py -j 1 maya_render maya_scene maya_features    # small renders; maya_features needs MtoA
```

They test the working tree's scripts with the installed delegate, and have Maya preferences of their own. mayapy may
print a stack trace in the log while it shuts down.

## What renders

- **Color**: the image is in Maya's rendering space, linear (ACEScg by default), like Arnold's. Colors in attributes
  are in that space already. Textures are converted to it from the color space of their file node.
- **Materials**: standardSurface, openPBRSurface, aiStandardSurface, lambert, blinn, phong, phongE and surfaceShader
  become `DwaBaseMaterial`. Other shaders use the UsdPreviewSurface MayaUSD makes of them, or render grey, with a
  warning. As in Arnold, the specular weight of a standard surface leaves metal alone but for its edges. blinn and phong
  get a soft highlight without Arnold's sharp reflections.
- **Textures**: file nodes with place2dTexture (repeat, offset, rotate, frame), UV sets, UDIM tiles, color gain, offset,
  exposure and invert, alpha, single channels; aiImage with its scale, offset, flip, multiply and UDIM tiles; bump2d,
  aiBump2d and aiNormalMap. The first render converts each file to a mip-mapped `.tx` in `%TEMP%\moonray_tx`
  (`MOONRAY_TX_CACHE` changes the folder). If the folder's path isn't ASCII, MoonRay gets its short (8.3) path. On a
  drive without short paths textures can render magenta, with a warning: use an ASCII folder there.
- **Procedural textures and utility nodes** (ramp, checker, noise, multiplyDivide) are baked each frame, 1 to 2 s each,
  to an image of 1024x1024 over the UV square, which repeats outside it. It has 8 bits per channel: values above 1 are
  cut. Not baked, and one color with a warning: 3D textures, projections, and networks with a file texture that needs
  color conversion.
- **Displacement**: displacementShader, or a texture straight on the shading group, along the normal. Meshes need
  polygons for it: use smooth mesh preview, or Arnold's Catclark subdivision, which MoonRay follows too.
- **Lights**: directional, point, spot, area, aiAreaLight, aiMeshLight and aiSkyDomeLight, with the brightness Arnold gives them:
  exposure, normalize, size, penumbra, color temperature. Decay is always quadratic, and spot cones end at 170
  degrees. Maya's light links and shadow links apply (Arnold's default takes the light links for shadows too).
- **Objects**: smooth mesh preview and creases, instances, references, templates, display layers, the visibility and
  shadow switches under Render Stats. NURBS curves only with Arnold's Render Curve on.
- **Camera**: the framing Maya gives, with film fit, film offset, camera scale, squeeze, pan and zoom, orthographic
  cameras and depth of field (as a real lens; Hardware 2 blurs less).
- **Motion blur**: off by default. The MoonRay tab's Motion Blur (`-motionBlur 1`) blurs moving and deforming objects
  and cameras along straight lines, over the camera's Shutter Angle, centered on the
  frame. The scene is evaluated at three times for it.
- **AOVs**: switches on the MoonRay tab, all in the same EXR:

  | Setting | Flag | Channels |
  |---|---|---|
  | Depth | `-depthAov 1` | `Z`, the distance from the camera's plane in centimeters (infinite without an object) |
  | Normals | `-normalAov 1` | `N.X`, `N.Y`, `N.Z`, in camera space |
  | Lighting Passes | `-lightingPasses 1` | `Diffuse Direct`, `Diffuse Indirect`, `Diffuse Color`, the same three for `Glossy` and `Transmission`, `Emission`, `Environment`, each with `.R`, `.G`, `.B`. Without the `Color` ones they add up to the image |
  | Light Groups | `-lightGroups 1` | `Combined_<name>.R`, `.G`, `.B` for each of Arnold's AOV Light Groups but `default` |
  | Cryptomatte | `-cryptomatte 1` (object) or `2` (material) | `CryptoObject00` to `02` or `CryptoMaterial00` to `02`, with the names in the header |

- **Denoise** (`-denoise 1`): Open Image Denoise on the image itself, not on the AOVs.
- **Adaptive sampling** (`-samplingMode 1`): between Min and Max Samples (`-minSamples`, `-maxSamples`), until the Target
  Error (`-targetError`).
- **Render region**: Maya's, black outside it.

A scene of 400 spheres (a million faces) takes 10 s for a frame of 480x270 with 2 samples: 2.5 s to export, 3 s to
translate, 4.5 s in MoonRay. The translation doesn't start a render of its own (`HDMOONRAY_DISABLE_RENDER`).

## Limits

- Output is always EXR, whatever the image format setting says. No AOVs of your own.
- One Cryptomatte per render. Scenes of about 700 objects or more get no names in its header; the mattes work.
- No vector displacement or light filters. No mirror, stagger or coverage of place2dTexture. Rotate UV with a different
  repeat in U and V is approximate. aiImage without Swap ST, Single Channel, UV Set and wrap modes other than periodic.
- Textures on lights: area lights and sky domes only, with color gain (aiImage: multiply) and exposure, but no offset,
  invert or placement. UDIM tiles, and textures on other lights, give white. Sky domes are lat-long: the angular and
  mirrored ball formats are used as if they were. All with a warning.
- Mesh lights: Arnold's Mesh Light only, not the old translator on a mesh, on a mesh that isn't instanced, with one
  color. They give light from the front of their faces.
- No photometric, ambient or volume lights. A scene without lights renders black.
- Pre Scale, Post Scale, Film Translate and Film Roll of the camera are ignored, with a warning.
- Square pixels only. Pre/post frame MEL and Maya's frame renumbering are ignored.
- The Render View shows the finished image, not progress. Esc cancels, but not while textures convert.
- Each frame starts two processes and translates the whole scene.
- Render layers follow Maya's mode: it doesn't open legacy layers in Render Setup mode without an error message.
- Maya itself can't handle paths with characters outside the Windows code page.

## DLL clashes to check

The risk is in the `mayapy` translation process, which holds Maya's, MayaUSD's and MoonRay's DLLs. `moonray.exe` finds
MoonRay's own first. Check the symbols before looking into any crash:

```powershell
. D:\hdMoonray\scripts\env.ps1
$usd = "C:\Program Files\Autodesk\MayaUSD\Maya2026\0.34.5\mayausd\USD_0.25.5"
python D:\hdMoonray\scripts\dll_clash_check.py "D:\Program Files\Maya2026\bin" -v
python D:\hdMoonray\scripts\dll_clash_check.py "$usd\bin" "$usd\lib" "$usd\plugin\usd" -v
```

Same-named files found by listing the folders (symbols not compared):

| DLL | Who wins in `mayapy` | Risk |
|---|---|---|
| `tbb12`, `tbbmalloc`, `tbbmalloc_proxy` | Maya (its `bin` is searched first) | Low: Maya has 2021.12, MoonRay is built for 2021.11 |
| `libpng16`, `zlib1`, `libcrypto-3-x64`, `libssl-3-x64` | Maya | Check: MoonRay's OIIO reads PNG textures through it |
| `tiff`, `jpeg62`, `turbojpeg` | MoonRay (first on `PATH`) | Check: MayaUSD's OIIO would get MoonRay's |

OpenVDB, OIIO, OCIO and Embree don't clash: MoonRay's are named `*_omr`. OpenEXR and Imath have other versions in their
names.

## Not verified

- The Render View: that Load Image reads EXR, and how it color manages it.
- Production scenes; XGen, MASH, nCloth, fluids and GPU caches.
- Hosts where MayaUSD's `oiiotool.exe`, which converts the textures, is missing.
