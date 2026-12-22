# MoonRay for Blender and Houdini on Windows

DreamWorks' [OpenMoonRay](https://github.com/OpenMoonRay/openmoonray) path tracer running natively on Windows, as a
render engine in Blender 5.3 and a Hydra render delegate in Houdini 22 (Solaris and husk), on the CPU and on NVIDIA GPUs.

![MoonRay's materials rendered in Blender](docs/material_gallery.jpg)

> **Status: work in progress.** This is an unofficial port, not affiliated with DreamWorks Animation.

| Piece | State |
|---|---|
| MoonRay core with MSVC 2022 | Builds, renders upstream's `testdata` scenes |
| XPU mode (CUDA / OptiX) | Works, falls back to the CPU without a GPU |
| Blender 5.3 | Final, viewport and preview renders, Blender and MoonRay shader nodes, passes, motion blur, denoising, baking. Full list: [dcc/blender/README.md](dcc/blender/README.md) |
| Houdini 22.0.429, 22.0.508 | Renders from the USD Render ROP and husk, with motion blur of objects and deforming meshes (not of instancers' velocities). **The interactive viewport has not been tested** |
| Maya 2026 | Final frames only, first stage: a small test scene renders. See [dcc/maya/README.md](dcc/maya/README.md) |
| Nuke | Not started |

## How it fits together

This repository holds the build system, the Blender extension, the Houdini package, and the Windows port as
[patches](patches) on top of OpenMoonRay. A setup script downloads OpenMoonRay itself and applies them. How it all works,
known limitations and debugging notes: [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md).

## Build

You need:

- Windows 11, PowerShell 7 (`pwsh`), Git, Python 3.11 or newer
- Visual Studio 2022 or its Build Tools, with the C++ workload (v143 toolset)
- [CUDA Toolkit 12.8](https://developer.nvidia.com/cuda-toolkit-archive) in its default folder
- [OptiX SDK 8.0](https://developer.nvidia.com/designworks/optix/download): copy its `include` folder to
  `tools\optix-8.0.0\include`
- Blender 5.3 and/or Houdini 22.0.429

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
python scripts\stage_houdini.py        # shader HDAs and render settings
```

Copy `install\houdini\packages\moonray.json` to `Documents\houdini22.0\packages\`, then pick **Moonray** as the
renderer in Solaris.

### Zips for other machines

`python scripts\package.py`, from an `env.ps1` shell with both plugins built, writes self-contained zips to `build\dist`.

## Credits and license

- [OpenMoonRay](https://github.com/OpenMoonRay/openmoonray) by DreamWorks Animation.
- The Windows port builds on the [Moonraker](https://github.com/mnraker) port by Alex Fuller and Alex Santo.

[Apache License 2.0](LICENSE), like OpenMoonRay. The vcpkg ports in `ports/` are MIT. See [NOTICE](NOTICE).
