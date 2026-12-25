# MoonRay for Blender, Houdini and Maya on Windows

DreamWorks' [OpenMoonRay](https://github.com/OpenMoonRay/openmoonray) path tracer running natively on Windows: a render
engine in Blender 5.3, a Hydra render delegate in Houdini 22 (Solaris and husk) and a final-frame renderer in Maya 2026.
Free, Apache License 2.0. This is an unofficial port, not affiliated with DreamWorks Animation.

![MoonRay's materials rendered in Blender](docs/material_gallery.jpg)

**[Download version 1.0.0](https://github.com/devanshutak25/hdMoonray/releases/tag/v1.0.0)**, or [build it](#build).
Read the [known issues](#known-issues) first. What changed: [CHANGELOG.md](CHANGELOG.md).

**Will it work for you?**

| | |
|---|---|
| System | Windows 11 (64-bit). Not tested on Windows 10. No Linux or macOS builds here |
| Processor | Any with AVX2: Intel from 2013 (Haswell), AMD from 2015 (Excavator) and all Ryzen. AVX-512 isn't needed |
| GPU | Optional. XPU mode traces rays on an NVIDIA RTX GPU and shades on the CPU. Use driver 570 or newer; tested only on an RTX 4090. Without a usable GPU, MoonRay renders on the CPU and says so in its log |
| Blender | 5.3 only, not 5.4 |
| Houdini | 22.0, tested in 22.0.429 and 22.0.508. Not 21 or 22.5 |
| Maya | 2026, with MayaUSD that has USD 0.25.5, such as 0.34.5 |
| Runtime | [Visual C++ Redistributable](https://aka.ms/vs/17/release/vc_redist.x64.exe), a recent version, for Houdini and Maya. Blender brings its own |

## Install

Each zip holds everything it needs, about 280 MB, 530 MB unpacked. `SHA256SUMS.txt` in the release has their checksums:
compare with `Get-FileHash <zip>` in PowerShell.

### Blender

1. Don't unzip `moonray_blender_1.0.0.zip`. In Blender, open Edit > Preferences > Get Extensions, then **Install from Disk**
   in the menu at the top right, and pick the zip.
2. If it isn't on yet, turn on **MoonRay** under Preferences > Add-ons.
3. **First render:** in Render Properties, set Render Engine to **MoonRay** and press F12. For the GPU, set
   Device to **GPU + CPU (XPU)**.

Update: install the new zip over the old one, then restart Blender. Uninstall: Preferences > Add-ons > MoonRay > Uninstall.
It works while MoonRay is loaded; Blender deletes the remaining files at the next start.

### Houdini

1. Close Houdini. Unzip `moonray_houdini_1.0.0.zip` into `Documents\houdini22.0\packages` (create the folder if it doesn't
   exist), so that `moonray.json` and the folder `moonray_houdini` are next to each other there.
2. **First render:** start Houdini, go to Solaris, and pick **MoonRay** as the renderer of the viewport or of a USD
   Render ROP. With husk: `husk -R HdMoonrayRendererPlugin -c /cameras/camera1 -o out.exr scene.usd`.
3. In the Tab menu, **MoonRay (Setup)** adds render settings and a USD Render ROP; inside a Material Library, start with
   **MoonRay Material Builder**.

Uninstall or update: close Houdini and delete `moonray.json` and `moonray_houdini`.

### Maya

1. Close Maya. Unzip `moonray_maya_1.0.0.zip` into `Documents\maya\2026\modules` (create the folder if it doesn't exist), so
   that `moonray.mod` and the folder `moonray_maya` are next to each other there.
2. Start Maya. In Windows > Settings/Preferences > Plug-in Manager, load `moonrayForMaya` and tick "Auto load".
3. **First render:** pick **MoonRay** in Render Settings > Render Using, add a light, and render a frame. The images are EXR
   files.

Uninstall or update: close Maya and delete `moonray.mod` and `moonray_maya`.

## What works

| Host | State |
|---|---|
| Blender | Final, viewport and preview renders, Material Preview shading, Blender and MoonRay shader nodes, physical skies, volumes, light filters, passes, light groups, Cryptomatte, motion blur, denoising, baking, checkpoints. Full list: [dcc/blender/README.md](dcc/blender/README.md) |
| Houdini | Renders in the Solaris viewport, from the USD Render ROP and in husk: MoonRay shader nodes and a material builder, LOPs for render settings and light filters, light linking, geometry lights, light filters, displacement, curves, volumes (VDB files and Houdini's own, also straight from SOPs, with MoonRay's shaders or Karma's pyro and volume materials), AOVs from render vars, Cryptomatte with names, deep images, camera exposure, motion blur of objects, deforming meshes and instancers. The viewport is tested by a script in Houdini's real window |
| Maya | Final frames only: Maya and Arnold standard surfaces, textures, displacement, lights, motion blur, AOVs, light groups, Cryptomatte, denoising, particle instancers, sphere particles, smooth NURBS curves. The Render View, Render Sequence and Batch Render are tested in Maya's window, on small scenes, **not on those of a real production**. See [dcc/maya/README.md](dcc/maya/README.md) |

## Known issues

The ones most likely to matter. All: [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md#known-limitations) and
[Maya's limits](dcc/maya/README.md#limits).

- **Processor without AVX2:** Blender and Maya say that MoonRay can't load. Houdini itself needs AVX2.
- **Cryptomatte:** one type (object, material or asset) per render.
- **Blender:** no shadow catcher or holdout; some shader nodes are approximated, with a message on the console. No
  motion blur in the viewport. Rendered viewports take turns.
- **Houdini:** Motion blur in the viewport needs time samples, as with Karma: files with samples blur; for LOP or SOP
  animation add a Motion Blur LOP and set its Camera Prim, or have a Render Settings LOP before it. husk may add a light
  at the camera when it overlooks geometry lights: use `--headlight none`. Ramps use at most 10 points. Spheres look
  faceted in the viewport. The interface may stutter while the viewport renders. Volumes with Karma's materials: noise
  nodes have no effect, and fire's brightness differs.
- **Maya:** no IPR or viewport renderer; output is always EXR. A region render is black outside the region. Unsupported
  objects are left out with a warning.

## Report a problem

Open an [issue](https://github.com/devanshutak25/hdMoonray/issues) with the host and its version, your GPU and driver, what
you did, and the message from the console (Blender: Window > Toggle System Console), husk's output or Maya's Script Editor.
A small scene helps most. Please don't report problems of this port to OpenMoonRay.

## How it fits together

This repository holds the build system, the Blender extension, the Houdini package, the Maya module, and the Windows
port as [patches](patches) on top of OpenMoonRay. A setup script downloads OpenMoonRay itself and applies them. How it
all works, known limitations and debugging notes: [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md).

## Build

You need:

- Windows 11, PowerShell 7 (`pwsh`), Git, Python 3.11 or newer
- Visual Studio 2022 or its Build Tools, with the C++ workload (v143 toolset)
- [CUDA Toolkit 12.8](https://developer.nvidia.com/cuda-toolkit-archive) in its default folder
- The headers and licence of OptiX SDK 8.0, by NVIDIA's terms:
  `git clone --depth 1 --branch v8.0.0 https://github.com/NVIDIA/optix-dev tools\optix-8.0.0`
- Any of Blender 5.3, Houdini 22.0.429 (its build also runs in 22.0.508), and Maya 2026 with MayaUSD 0.34.5

Use a short path without spaces for the checkout. Run everything from the repository root:

```powershell
pwsh -File scripts\setup_tools.ps1     # CMake, Ninja, ISPC, OIDN, winflexbison and vcpkg into tools\
pwsh -File scripts\setup_source.ps1    # OpenMoonRay plus the Windows port into src\openmoonray
. scripts\env.ps1                      # build environment, in every new shell

# Third-party libraries (about 40 minutes)
vcpkg install --triplet x64-windows --overlay-triplets=triplets --overlay-ports=ports `
  --x-install-root=build\vcpkg_installed

# MoonRay core (about 30 minutes)
pushd src\openmoonray; cmake --preset win-core; cmake --build --preset win-core; popd
```

When you update, rebuild the core and every plugin together: a plugin needs the core it was built with. Close the
applications first, as they lock the files.

### Blender

```powershell
# USD headers and libraries matching Blender's
git clone --depth 1 --branch v5.3.0 --filter=blob:none --no-checkout `
  https://projects.blender.org/blender/lib-windows_x64.git tools\blender_libs
git -C tools\blender_libs sparse-checkout set --no-cone /usd/ /python/ /tbb/ /opensubdiv/
git -C tools\blender_libs checkout

pushd dcc; cmake --preset blender; cmake --build --preset blender; popd

# Link the extension into Blender
cmd /c mklink /J "$env:APPDATA\Blender Foundation\Blender\5.3\extensions\user_default\moonray_hydra" `
  "$PWD\install\blender\addon\moonray_hydra"
```

Turn on **MoonRay** in Preferences > Add-ons, then pick it as the render engine.

### Houdini

If Houdini isn't in its default folder, add `-DHOUDINI_ROOT=<folder>` to `cmake --preset houdini`.

```powershell
pushd dcc; cmake --preset houdini; cmake --build --preset houdini; popd
python scripts\stage_houdini.py        # shader nodes, LOPs and MoonRay's tabs: repeat it after every build
```

Copy `install\houdini\packages\moonray.json` to `Documents\houdini22.0\packages\`, then pick **MoonRay** as the
renderer in Solaris. In the Tab menu, **MoonRay (Setup)** adds render settings and a USD Render ROP; inside a Material
Library, start with **MoonRay Material Builder**.

### Maya

If they aren't in the folders that [dcc/maya/README.md](dcc/maya/README.md#prerequisites) names, add
`-DMAYA_ROOT=<folder>` or `-DMAYAUSD_ROOT=<folder>` to `cmake --preset maya`.

```powershell
pushd dcc; cmake --preset maya; cmake --build --preset maya; popd
```

Add `install\maya\modules` to `MAYA_MODULE_PATH`, in a shell or in `Maya.env`. Load `moonrayForMaya` in the Plug-in
Manager with "Auto load" on, then pick **MoonRay** in Render Settings > Render Using.

### Zips for other machines

`pwsh -File scripts\build_release.ps1` builds the core and all three plugins into `build\v1_final`. Then
`python scripts\package.py --install build\v1_final`, from an `env.ps1` shell, writes self-contained zips and `SHA256SUMS.txt` to
`build\dist`. Name `blender`, `houdini` or `maya` for only some. `python tests\run.py package_blender`
(`package_houdini`, `package_maya`) installs a zip in a new folder and renders with it.

## Tests

`python tests\run.py` checks the three plugins against the installed builds, and skips those that aren't there. More:
[docs/DEVELOPMENT.md](docs/DEVELOPMENT.md#test-commands).

## Credits and license

- [OpenMoonRay](https://github.com/OpenMoonRay/openmoonray) by DreamWorks Animation.
- The Windows port builds on the [Moonraker](https://github.com/mnraker) port by Alex Fuller and Alex Santo.

[Apache License 2.0](LICENSE), like OpenMoonRay. The vcpkg ports in `ports/` are MIT. See [NOTICE](NOTICE). The zips also
contain third-party libraries and NVIDIA code under their own terms, in the folder `licenses` of each zip.

Not affiliated with or endorsed by DreamWorks Animation, the Blender Foundation, SideFX, Autodesk or NVIDIA.
