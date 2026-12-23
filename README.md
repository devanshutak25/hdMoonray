# MoonRay for Blender, Houdini and Maya on Windows

DreamWorks' [OpenMoonRay](https://github.com/OpenMoonRay/openmoonray) path tracer running natively on Windows, as a
render engine in Blender 5.3, a Hydra render delegate in Houdini 22 (Solaris and husk) and a final-frame renderer in
Maya 2026. Blender and Houdini render on the CPU or on NVIDIA GPUs.

![MoonRay's materials rendered in Blender](docs/material_gallery.jpg)

> **Status: 1.0.0** ([changes](CHANGELOG.md)). This is an unofficial port, not affiliated with DreamWorks Animation.

| Piece | State |
|---|---|
| MoonRay core with MSVC 2022 | Builds, renders upstream's `testdata` scenes |
| XPU mode (CUDA / OptiX) | Works, falls back to the CPU without a GPU |
| Blender 5.3 | Final, viewport and preview renders, Blender and MoonRay shader nodes, physical skies, volumes, light filters, passes, light groups, Cryptomatte, motion blur, denoising, baking, checkpoints. Full list: [dcc/blender/README.md](dcc/blender/README.md) |
| Houdini 22.0.429, 22.0.508 | Renders from the USD Render ROP and husk: MoonRay shader nodes and a material builder, LOPs for render settings and light filters, light linking, geometry lights, light filters, displacement, curves, volumes (VDB files and Houdini's own, also straight from SOPs), AOVs from render vars, Cryptomatte with names, deep images, camera exposure, motion blur of objects, deforming meshes and instancers. Interactive edits pass scripted tests, but **the viewport has not been tried by hand** |
| Maya 2026 | Final frames only: Maya and Arnold standard surfaces, textures, displacement, lights, motion blur, AOVs, light groups, Cryptomatte, denoising. Tested on small scenes in batch, **not in the Render View or on production scenes**. See [dcc/maya/README.md](dcc/maya/README.md) |
| Nuke | Not started |

## How it fits together

This repository holds the build system, the Blender extension, the Houdini package, the Maya module, and the Windows
port as [patches](patches) on top of OpenMoonRay. A setup script downloads OpenMoonRay itself and applies them. How it
all works, known limitations and debugging notes: [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md).

## Build

You need:

- Windows 11, PowerShell 7 (`pwsh`), Git, Python 3.11 or newer
- Visual Studio 2022 or its Build Tools, with the C++ workload (v143 toolset)
- [CUDA Toolkit 12.8](https://developer.nvidia.com/cuda-toolkit-archive) in its default folder
- [OptiX SDK 8.0](https://developer.nvidia.com/designworks/optix/download): copy its `include` folder to
  `tools\optix-8.0.0\include`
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
`python scripts\package.py --install build\v1_final`, from an `env.ps1` shell, writes self-contained zips to
`build\dist`. Name `blender`, `houdini` or `maya` for only some. `python tests\run.py package_blender`
(`package_houdini`, `package_maya`) installs a zip in a new folder and renders with it.

## Tests

`python tests\run.py` checks the three plugins against the installed builds, and skips those that aren't there. More:
[docs/DEVELOPMENT.md](docs/DEVELOPMENT.md#test-commands).

## Credits and license

- [OpenMoonRay](https://github.com/OpenMoonRay/openmoonray) by DreamWorks Animation.
- The Windows port builds on the [Moonraker](https://github.com/mnraker) port by Alex Fuller and Alex Santo.

[Apache License 2.0](LICENSE), like OpenMoonRay. The vcpkg ports in `ports/` are MIT. See [NOTICE](NOTICE).
