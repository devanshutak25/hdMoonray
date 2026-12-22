# MoonRay for Maya 2026 (first stage)

Final frames only: Render View, render sequence, batch render. There is no viewport renderer yet.
Built, and `tests/maya_render.py` (batch, two frames of a small scene) passes. The Render View and real scenes are
untested: see "Not verified".

## How a frame renders

1. Maya exports the current frame, render layer and camera to USD (`mayaUSDExport`).
2. A `mayapy` process loads that USD in the hdMoonray delegate, built against MayaUSD's USD 0.25.5. Settings go in as
   `moonray:sceneVariable:<name>` render settings, as in Solaris. The delegate writes the scene as RDL.
3. `moonray.exe` renders the RDL to an EXR.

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

`-help` after `-r moonray` lists the flags. Set `MOONRAY_MAYA_KEEP_FILES=1` to keep each frame's USD, RDL and logs.

## Test

```powershell
$env:MAYA_MODULE_PATH = "D:\hdMoonray\install\maya\modules;$env:MAYA_MODULE_PATH"
$env:MOONRAY_TEST_OUT = "D:\hdMoonray\build\maya"
& "D:\Program Files\Maya2026\bin\mayapy.exe" D:\hdMoonray\tests\maya_render.py    # prints MOONRAY_TEST_OK
```

## Limits

- Output is always EXR, whatever the image format setting says. Beauty only: no AOVs, denoising or render regions.
- Materials are reduced to UsdPreviewSurface. Arnold shaders and most Maya procedural textures don't export.
- Colors are taken as linear Rec. 709. Maya's default rendering space is ACEScg, so scenes set up for it will look off.
- Lights are what MayaUSD exports: directional, point, spot, area. No sky dome. A scene without lights renders black.
- No motion blur. Square pixels only. Pre/post frame MEL and Maya's frame renumbering are ignored.
- The Render View shows the finished image, not progress. Esc cancels.
- Each frame starts two processes and builds the geometry twice. The translation process ignores the Threads setting:
  it briefly uses all cores.
- Paths with characters outside the Windows code page may fail in `moonray.exe`.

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

- The Render View, `Render.exe`, and anything beyond the test scene.
- That an RDL written by the delegate renders the same in `moonray.exe` as inside the delegate.
- `mayaUSDExport` with a selection (render layers other than the default one): that parent transforms are kept.
- That the Render View's Load Image reads EXR, and how it color manages it.
- That Maya's film fit modes match the USD window policies used here.
