# Handoff: MoonRay DCC plugins on Windows

Last session: 2026-11-09. Read this first, then `PLAN.md` (phases, risks, build commands).

## Goal

OpenMoonRay render plugins for Blender 5.2, Houdini 22.0.429 and Maya 2026 on Windows. Nuke is deferred by the user
(only Nuke 15.0v1 is installed, which can't host third-party Hydra delegates). Every plugin is the same Hydra
delegate (hdMoonray), built against that app's own USD, plus thin app integration.

## Status

| Piece | State |
|---|---|
| MoonRay core (scene_rdl2, moonray, moonshine, mcrt_denoise) | Builds with MSVC 2022, renders all `testdata/*.rdla`, clean exit |
| hdMoonray for Houdini 22 (USD 26.05) | Built and installed in `install/houdini`. Headless verified: Solaris lists "Moonray", USD Render ROP -> husk -> MoonRay works, clean exit |
| Houdini GUI viewport / IPR | **Not verified.** Needs a manual test in the Houdini GUI (see "Try it") |
| Blender 5.2 | Not started. Next up |
| Maya 2026 | Not started |
| Nuke | Deferred by user |

## Layout

- `D:\hdMoonray` is its own small git repo (branch `main`) holding scripts, `vcpkg.json`, `triplets/`, `dcc/`,
  `tests/`, `PLAN.md` and this file. `src/`, `build/`, `install/` and `tools/` are git-ignored.
- `src/openmoonray` is the upstream superproject, on branch `win`. Every submodule we touched is on its own
  branch `win`: cmake_modules, scene_rdl2, moonray, moonshine, mcrt_denoise, hdMoonray, moonshine_usd,
  materialx_shaders, arras4_core, arras_render, arras4_node, mcrt_computation, mcrt_dataio, mcrt_messages.
  All commits are local; nothing has been pushed.
- `tools/` holds the portable toolchain: CMake 4.3.6, Ninja 1.13.2, ISPC 1.26.0, vcpkg, OIDN 2.3.3 and winflexbison.
- `build/vcpkg_installed` holds the third-party deps. `build/core` is the MoonRay core build tree and
  `build/hd-<dcc>` the per-DCC delegate builds.
- `install/core` holds MoonRay: `bin/` (DLLs, `moonray.exe`), `rdl2dso/` (shader plugins, `*.so` names on purpose),
  `coredata/` and `lib/cmake/` (package configs).
- `install/houdini` holds the Houdini plugin: `bin/hydramoonray.dll`, `plugin/` (delegate DLLs + `pxr/`
  plugInfo files + `houdini/` with HDAs, soho params, `UsdRenderers.json`) and `packages/moonray.json`.

## Rebuild from this state

Run the steps in order, in PowerShell:

```powershell
. D:\hdMoonray\scripts\env.ps1                       # toolchain + VS 2022 (v143) environment, every new shell
# MoonRay core (incremental):
cd D:\hdMoonray\build\core; ninja -j 30 install
# Houdini delegate (incremental):
cd D:\hdMoonray\build\hd-houdini; ninja -j 30 install
# If CMake files changed: reconfigure first
cd D:\hdMoonray\src\openmoonray; cmake --preset win-core     # uses CMakeUserPresets.json (copy in scripts/)
cd D:\hdMoonray\dcc; cmake --preset houdini
# After any change to the moonray_dcc_plugins content:
python D:\hdMoonray\scripts\stage_houdini.py
```

A full rebuild from a clean machine is in `PLAN.md` ("Build and run"). vcpkg deps take about 40 minutes and
the core takes about 30.

## Test commands

```powershell
. D:\hdMoonray\scripts\moonray_env.ps1               # runtime PATH, RDL2_DSO_PATH, MOONRAY_CLASS_PATH
moonray.exe -in D:\hdMoonray\src\openmoonray\testdata\box.rdla -out D:\hdMoonray\build\box.exr

. D:\hdMoonray\scripts\houdini_env.ps1               # adds install/houdini to PATH and PXR_PLUGINPATH_NAME
& "C:\Program Files\Side Effects Software\Houdini 22.0.429\bin\husk.exe" --renderer HdMoonrayRendererPlugin `
  --camera /cam --res 640 480 -o D:\hdMoonray\build\out.exr D:\hdMoonray\tests\scene_basic.usda

# Full Solaris path, using only the package file (no manual env):
$env:HOUDINI_PACKAGE_DIR='D:\hdMoonray\install\houdini\packages'; $env:MOONRAY_TEST_OUT='D:/hdMoonray/build/solaris.exr'
& "C:\Program Files\Side Effects Software\Houdini 22.0.429\bin\hython.exe" D:\hdMoonray\tests\solaris_render.py

# Look at results (EXR -> sRGB PNG, stats):
$oiio='D:\hdMoonray\build\vcpkg_installed\x64-windows\tools\openimageio\oiiotool.exe'
& $oiio out.exr --ch R,G,B --colorconvert linear sRGB -o out.png;  & $oiio --stats out.exr
```

Exit code 0 is clean. 0xC0000409 means a MoonRay `Fatal:` assertion or abort; read the log tail.

## Try it in Houdini (for the user)

Copy `D:\hdMoonray\install\houdini\packages\moonray.json` to `%USERPROFILE%\Documents\houdini22.0\packages\`, then
start Houdini and pick "Moonray" in the Solaris viewport renderer menu. The package points at `D:\hdMoonray\build`
and `tools` for runtime DLLs, so it isn't redistributable yet.

## Next steps

1. **Blender 5.2.** Blender bundles a monolithic `usd_ms.dll` and ships no USD headers or import libs. Get the
   matching precompiled lib bundle (projects.blender.org/blender/lib-windows_x64, for the Blender 5.2 release
   branch) and write `dcc/blender.cmake`, modeled on `dcc/houdini.cmake`. The add-on subclasses
   `bpy.types.HydraRenderEngine` with `bl_delegate_id = "HdMoonrayRendererPlugin"` and registers the plugin path.
   - Watch for DLL name clashes. Blender ships `openimageio.dll`, `openvdb.dll` and `tbb12.dll` (2022.3), and
     whichever copy loads first wins process-wide. Compare versions with ours (OIIO 3.0.9, OpenVDB 12.0.1). If they
     differ, link those deps statically into MoonRay (custom vcpkg triplet with per-port linkage) or build against
     Blender's libs.
2. **Maya 2026.** Maya is installed at `D:\Program Files\Maya2026`. MayaUSD is at
   `C:\Program Files\Autodesk\MayaUSD\Maya2026\0.34.5\mayausd`, with binaries only under `USD_0.25.5`. Headers have
   to come from OpenUSD v25.05 source, with `pxr.h` generated to match (namespace `pxrInternal_v0_25_5__pxrReserved__`,
   Python on). Maya ships `openvdb.dll` and `tbb12.dll` (2021.12; ours is pinned to 2021.11 for this reason).
   mayaHydra is not installed, so start with final-frame rendering (MayaUSD export, then the delegate).
3. **Houdini polish.**
   - The dome light is not visible to the camera.
   - Check render times against Linux.
   - Make a self-contained distribution: copy the vcpkg and OIDN DLLs next to the plugin and drop the build paths
     from the package file.
4. **Core leftovers.**
   - The "Loading Scene File(s)" message prefixes absolute Windows paths with the cwd (cosmetic).
   - Unit tests are off.
   - XPU/OptiX and Arras are not ported.

## Gotchas learned the hard way

- **Use the toolset v143 only.** VS 18 Build Tools are also installed, and vcpkg picks them by default.
  `triplets/x64-windows.cmake` pins v143. Pass `--overlay-triplets=D:\hdMoonray\triplets` to every
  `vcpkg install`, or the deps get rebuilt with VS 18 and break the link (`__std_rotate`) and the DCC runtimes.
- **TBB is pinned to 2021.11** because `tbb12.dll` is only backward compatible and Maya ships 2021.12.
- **Git symlinks become junctions.** They check out as text files (`core.symlinks=false`, and creating symlinks
  needs admin). `scripts/fix_symlinks.ps1` turns them into junctions, sets skip-worktree and adds
  `info/exclude` entries. Run it after any fresh checkout. **Never `git add -A` in a repo with junctions** without
  those excludes: git walks into the junction and commits copies of the whole target (happened once; fixed).
- **CMake creates links with `omr_link_dir()`**, which makes junctions on Windows. ISPC header dirs use
  `${OMR_ISPC_HEADER_ROOT}${relBinDir}`: the upstream `/rel` form lands at the drive root on Windows.
- **`OMR_MsvcPrelude.h` is force-included into every MSVC C++ file.** It provides the transitive std headers, the
  glibc `uint`, POSIX fd macros, `__PRETTY_FUNCTION__`, `__builtin_expect` and `_ENABLE_EXTENDED_ALIGNED_STORAGE`.
  Add portability shims there rather than editing many files.
- **MSVC mangles `class` and `struct` differently.** A mismatched forward declaration links fine on Linux and
  fails with LNK2019 here. `scripts/fix_fwd_decl_kind.py` lists candidates but ignores namespaces, so most hits are
  false positives (`namespace ispc` mirrors, pimpl `Impl`). Fix only what the linker reports.
- **ISPC/C++ shared layouts.** MSVC doesn't reuse base-class tail padding, so `Ray.hh` and `RayState.hh` carry
  Windows-only pads. MoonRay validates these layouts at startup and aborts on a mismatch, printing both layouts.
  ISPC sees `__WIN32__`, not `_MSC_VER`.
- **No `/FORCE:UNRESOLVED`.** The rt->pbr and pbr->rndr cycles are broken with load-time hooks
  (`rt::GeometryManager::setDicingFrustumFn`, `pbr::setIsRenderCanceledFn`). A call into an unresolved symbol shows
  up as a jump to `__ImageBase`.
- **Data globals exported across DLLs need `__declspec(dllimport)`** at the consumer (see `MCRT_COMMON_DATA_API`).
  CMake's export-all covers only the export side.
- **`long` is 32-bit on Windows.** Use `int64_t` where code meant 64 bits (USD int64 values, rdl2 `Long`).
- **Process exit.** Windows kills other threads before DLL static destructors run. `~RenderDriver` checks
  `RtlDllShutdownInProgress` and skips the thread handshake.
- **`_aligned_malloc` memory needs `_aligned_free`.** Two bugs came from this: a `posix_memalign`-style error check,
  and `shared_ptr::reset` without the deleter in `PixelBuffer`.
- **Houdini specifics.**
  - `dcc/houdini.cmake` exposes only `pxr`, `tbb`, `oneapi` and `opensubdiv` from the toolkit through a junction
    include dir. The rest of `toolkit/include` (Houdini's OIIO, OpenVDB…) would shadow the vcpkg headers MoonRay was
    built against.
  - USD 26.05 made `IsSupported(HdRendererCreateArgs const&, std::string*)` pure virtual.
  - Hydra 2.0 drops implicit prims unless the delegate registers `HdsiImplicitSurfaceSceneIndex`; see
    `hd_moonray_debug/ImplicitSurfaceSceneIndexPlugin.cc`.
  - Without Arras, `hd_moonray_debug` registers as `HdMoonrayRendererPlugin` / "Moonray", so upstream Houdini files
    apply unchanged.
  - `moonray_dcc_plugins` can't be checked out on Windows (HDA names contain `::`).
    `scripts/stage_houdini.py` exports them from git objects with `_`.
- **Line endings.** `core.autocrlf=true` is global, so the CRLF warnings on commit are noise. Scripted edits
  write LF; git normalizes.

## Debugging kit

- **cdb** (WinDbg, installed with winget; remove with `winget uninstall Microsoft.WinDbg`):
  `C:\Program Files\WindowsApps\Microsoft.WinDbg_1.2611.4001.0_x64__8wekyb3d8bbwe\amd64\cdb.exe`.
  - Break on the first C++ throw: `cdb -G -lines -c "sxe -c \"kn 30; q\" eh; g" <exe> <args>`
  - Access violation: `sxe -c "kn 12; q" av`
  - Don't pass `-g`, or the initial command never runs.
- **PDBs.** Everything links with `/DEBUG:FULL /OPT:REF /OPT:NOICF`. Keep NOICF while debugging: ICF folds
  functions and stack names lie.
- **Bisecting scene objects.** Write one-object `.rdla` files and run `moonray.exe` on each. That's how the
  material creation bug was found.
- **Image checks.** Use `oiiotool --stats` (from vcpkg OIIO tools). Houdini's `iconvert` ignores the requested
  output format for some extensions.

## Repo hygiene notes

- `src/openmoonray` submodules `moonray_dcc_plugins`, `moonray_gui`, `render_profile_viewer` and `rats` show
  staged deletions. Their checkouts are empty or partial (invalid Windows file names, or never needed). They aren't
  used by the build; leave them alone.
- `src/openmoonray/CMakeUserPresets.json` is untracked on purpose; the master copy is `scripts/CMakeUserPresets.json`.
- Memory: `C:\Users\Devanshu\.claude\projects\D--hdMoonray\memory\` (project pointer).
