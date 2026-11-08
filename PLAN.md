# MoonRay DCC plugins for Windows

Goal: render with OpenMoonRay from Blender, Houdini, Maya and Nuke on Windows.

## Architecture

OpenMoonRay already ships **hdMoonray**, a Hydra render delegate. All four DCCs can host Hydra delegates, so each
"plugin" is the same delegate compiled against that DCC's own USD build, plus a thin DCC-specific integration
(menus, render settings, packaging).

```
MoonRay core (scene_rdl2, moonray, moonshine shaders, mcrt_denoise)   <- built once, vcpkg deps
        |
hdMoonray (Hydra delegate)  <- built once per DCC, against that DCC's USD
        |
  Houdini 22 (USD 26.05)  Solaris render delegate + soho params + moonray_dcc_plugins HDAs (all upstream)
  Blender 5.2 (usd_ms)    Python add-on subclassing bpy.types.HydraRenderEngine
  Maya 2026 (USD 25.05)   MayaUSD export -> hdMoonray render; IPR later via maya-hydra
  Nuke                    New 3D System viewer / GeoRender, delegate found via PXR_PLUGINPATH_NAME
```

Upstream MoonRay supports Linux/macOS only. The Windows port starts from the community Moonraker port
(github.com/mnraker, `windows` branches), replayed onto current upstream.

## Phases

0. Portable toolchain in `tools/` (CMake 4.3.6, Ninja 1.13.2, ISPC 1.26.0, vcpkg, OIDN 2.3.3). **Done.**
1. Core port. Replay Moonraker patches (done, branch `win` in each submodule), build with vcpkg, and render
   an `.rdla` test scene with `moonray.exe`.
2. hdMoonray on Windows, in-process renderer (`hd_moonray_debug` / RndrRenderer). The default `hd_moonray`
   delegate renders out of process through Arras, and Arras is not ported to Windows yet.
3. Houdini 22: Houdini package JSON, `UsdRenderers.json`, soho parameters, upstream HDAs.
4. Blender 5.2: HydraRenderEngine add-on. Needs Blender's precompiled lib bundle for USD headers/import libs.
5. Maya 2026: build against MayaUSD's USD 25.05. Headers come from OpenUSD v25.05 source.
6. Nuke: **deferred by user (2026-11-09).** Third-party delegates need Nuke's New 3D System (Nuke 16+; GeoRender
   in 17.1). Only Nuke 15.0v1 is installed.

Deferred: GPU/XPU (OptiX), Arras distributed rendering, Qt apps (moonray_gui), tests.

## Known risks

- DLL name clashes inside DCC processes. Blender ships `openimageio.dll`, `openvdb.dll` and `tbb12.dll`; Maya ships
  `openvdb.dll` and `tbb12.dll`. If versions differ from ours, link those deps statically into MoonRay
  (custom vcpkg triplet) and keep only oneTBB shared, which stays backward compatible.
- grid_util's SysV shared memory, semaphores and NUMA are stubbed on Windows (`PosixCompatWin.h`, single-node
  NumaUtil). The shared-memory framebuffer and affinity tables are disabled; everything else in grid_util works.
- All deps and MoonRay must use the VS 2022 toolset (v143, `triplets/x64-windows.cmake`). VS 18 is also
  installed and vcpkg picks it by default.
- The static ISPC libs (`shading_eval_ispc`, `shading_ispc`) are copied privately into each consumer DLL on
  Windows. That's safe only while those ISPC files have no mutable globals.
- Windows `long` is 32-bit: serialized `size_t` values round-trip through 32 bits (scene_rdl2 ValueContainer).

## Layout

- `src/openmoonray`  upstream superproject. Submodules are on branch `win` (upstream + Windows patches).
- `scripts/`         `setup_tools.ps1`, `env.ps1` (dot-source per shell), `pick.sh` (patch replay helper)
- `vcpkg.json`       third-party deps (pinned baseline). Installed to `build/vcpkg_installed`.
- `build/`, `install/`  build trees and install output
- `src/openmoonray/CMakeUserPresets.json`  `win-core` preset
