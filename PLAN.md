# MoonRay DCC plugins for Windows

Goal: render with OpenMoonRay from Blender, Houdini and Maya on Windows (Nuke deferred).

## Architecture

OpenMoonRay already ships **hdMoonray**, a Hydra render delegate. Every target DCC can host Hydra delegates, so each
"plugin" is the same delegate compiled against that DCC's own USD build, plus a thin DCC-specific integration
(menus, render settings, packaging).

```
MoonRay core (scene_rdl2, moonray, moonshine shaders, mcrt_denoise)   <- built once, vcpkg deps
        |
hdMoonray (Hydra delegate)  <- built once per DCC, against that DCC's USD
        |
  Houdini 22 (USD 26.05)  Solaris render delegate + soho params + moonray_dcc_plugins HDAs (all upstream)
  Blender 5.3 (usd_ms)    Python add-on subclassing bpy.types.HydraRenderEngine
  Maya 2026 (USD 25.05)   MayaUSD export -> hdMoonray render; IPR later via maya-hydra
```

Upstream MoonRay supports Linux/macOS only. The Windows port started from the community Moonraker port
(github.com/mnraker, `windows` branches), replayed onto current upstream and finished here.

## Phases

0. Portable toolchain in `tools/` (CMake 4.3.6, Ninja 1.13.2, ISPC 1.26.0, vcpkg, OIDN 2.3.3, winflexbison). **Done.**
1. Core port: MoonRay builds with MSVC 2022 and renders all `testdata/*.rdla` scenes (scalar and vector modes,
   32 threads). **Done 2026-11-09.**
2. hdMoonray on Windows: the in-process renderer (RndrRenderer), registered as `HdMoonrayRendererPlugin` /
   "Moonray" because the Arras-based delegate isn't ported. Built per DCC by `dcc/` (`cmake --preset <dcc>`).
   **Done for Houdini 22 (USD 26.05) 2026-11-09.**
3. Houdini 22: package `install/houdini/packages/moonray.json` (template in `dcc/houdini_package/`), upstream
   `UsdRenderers.json`, soho parameters and 126 shader HDAs (staged by `scripts/stage_houdini.py`). Verified
   headless: Solaris lists "Moonray", USD Render ROP -> husk -> MoonRay renders, clean exit. **Viewport/IPR in
   the Houdini GUI still needs a manual check.**
4. Blender 5.3: `moonray_hydra` extension (`dcc/blender/`, a bpy `HydraRenderEngine`) plus hdMoonray built against
   Blender's USD 26.08 (`pxrBlender_v26_08`), with headers and `usd_ms.lib` from Blender's lib bundle (tag v5.3.0).
   OIIO, OCIO, OpenVDB and Embree are renamed `*_omr` so Blender's own copies can't take their place. Verified
   headless against Cycles: all light types, HDRI, MaterialX (open_pbr/standard_surface and pbrlib BSDF
   graphs mapped onto MoonRay materials, 597 pattern nodes from `materialx_shaders`), automatic `.tx` textures,
   every render setting (generated from MoonRay metadata), passes and custom AOVs. **Done 2026-11-09; GUI
   viewport still needs a manual check.**
5. Maya 2026: build against MayaUSD's USD 25.05. Headers come from OpenUSD v25.05 source.
6. Nuke: **deferred by user (2026-11-09).** Third-party delegates need Nuke's New 3D System (Nuke 16+; GeoRender
   in 17.1). Only Nuke 15.0v1 is installed.

Deferred: Arras distributed rendering, Qt apps (moonray_gui), tests. XPU (OptiX 8.0 + CUDA 12.8) is in `win-core`
since 2026-11-29; the build needs the CUDA 12.8 toolkit and `tools\optix-8.0.0\include` (OptiX SDK headers).

## Build and run

```powershell
pwsh -File D:\hdMoonray\scripts\setup_tools.ps1           # once: portable toolchain
. D:\hdMoonray\scripts\env.ps1                              # per shell: toolchain + MSVC env
vcpkg install --triplet x64-windows --overlay-triplets=D:\hdMoonray\triplets --overlay-ports=D:\hdMoonray\ports `
  --x-install-root=D:\hdMoonray\build\vcpkg_installed       # from D:\hdMoonray, deps (~40 min)
pwsh -File D:\hdMoonray\scripts\fix_symlinks.ps1          # after every fresh checkout: git symlinks -> junctions
copy D:\hdMoonray\scripts\CMakeUserPresets.json D:\hdMoonray\src\openmoonray\
cmake --preset win-core; cmake --build --preset win-core     # from src\openmoonray
. D:\hdMoonray\scripts\moonray_env.ps1                     # runtime PATH + RDL2_DSO_PATH
moonray.exe -in scene.rdla -out out.exr
```

## Windows-specific behavior and risks

- DLL name clashes inside DCC processes. A loaded DLL with the same name wins process-wide. OIIO, OCIO, OpenVDB and
  Embree are built as `*_omr` DLLs through overlay ports (`ports/`) rather than per-port triplet settings, because
  any triplet change rebuilds every port. oneTBB is pinned to 2021.11 so our code runs on every DCC's `tbb12.dll`;
  OIDN and tbbmalloc are shared, as they're backward compatible.
- All deps and MoonRay must use the VS 2022 toolset (v143, `triplets/x64-windows.cmake`). VS 18 is also
  installed and vcpkg picks it by default.
- grid_util's SysV shared memory, semaphores and NUMA are stubbed (`PosixCompatWin.h`, single-node NumaUtil).
  The shared-memory framebuffer and affinity tables are disabled; everything else in grid_util works.
- rt<->pbr and pbr<->rndr link cycles are broken with load-time hooks (`GeometryManager::setDicingFrustumFn`,
  `pbr::setIsRenderCanceledFn`) instead of `/FORCE:UNRESOLVED`.
- ISPC/C++ shared layouts carry Windows-only padding (`Ray.hh`, `RayState.hh`) because MSVC never reuses base
  class tail padding. The layout validation at startup checks this.
- MSVC mangles `class` and `struct` differently: forward declarations must match definitions
  (`scripts/fix_fwd_decl_kind.py` lists candidates, but it ignores namespaces, so review before applying).
- The static ISPC libs (`shading_eval_ispc`, `shading_ispc`) are copied privately into each consumer DLL on
  Windows. That's safe only while those ISPC files have no mutable globals.
- Windows `long` is 32-bit: serialized `size_t` values round-trip through 32 bits (scene_rdl2 ValueContainer).
- Cosmetic: the "Loading Scene File(s)" message prefixes absolute Windows paths with the cwd.

## Upstream bugs found (not Windows-specific)

- `fb_util::PixelBuffer::init` lost its `AlignedDeleter` to a comma operator. Linux survives by luck.
- `class`/`struct` forward-declaration mismatches (`Ray`, `Tile`, `Viewport`).

## Layout

- `src/openmoonray`  upstream superproject, branch `win`. Submodules are on branch `win` (upstream + Windows patches).
- `scripts/`         toolchain/env scripts, `fix_symlinks.ps1`, `pick.sh` (patch replay), `CMakeUserPresets.json`
- `vcpkg.json`, `triplets/`  third-party deps (pinned baseline, v143, release-only)
- `build/`, `install/`  build trees and install output (ignored)
