# Handoff: MoonRay DCC plugins on Windows

Last session: 2026-12-20 (Blender feature parity with hcycles). Read this first, then `PLAN.md` (phases, risks, build commands).

## Goal

OpenMoonRay render plugins for Blender 5.3, Houdini 22.0.429 and Maya 2026 on Windows. Nuke is deferred by the user
(only Nuke 15.0v1 is installed, which can't host third-party Hydra delegates). Every plugin is the same Hydra
delegate (hdMoonray), built against that app's own USD, plus thin app integration.

## Status

| Piece | State |
|---|---|
| MoonRay core (scene_rdl2, moonray, moonshine, mcrt_denoise) | Builds with MSVC 2022, renders all `testdata/*.rdla`, clean exit |
| XPU (OptiX 8.0, CUDA 12.8) | Built into `win-core`. `-exec_mode xpu` uses the GPU in `moonray.exe`, Blender and husk, images match vectorized, clean exit, falls back to vectorized without a GPU. 1.4-1.55x faster than vectorized at 4 threads after the 2026-11-30 fixes; 32 threads and Blender/husk not re-measured (see Next steps) |
| hdMoonray for Houdini 22 (USD 26.05) | Built and installed in `install/houdini`. Headless verified: Solaris lists "Moonray", USD Render ROP -> husk -> MoonRay works, clean exit |
| Houdini GUI viewport / IPR | **Not verified.** Needs a manual test in the Houdini GUI (see "Try it") |
| hdMoonray for Blender 5.3 (USD 26.08) | Built and installed in `install/blender`, extension linked into the user's 5.3 profile (enable it in Preferences). Headless verified against Cycles: lights, HDRI/procedural/native worlds, cameras (DOF + bokeh, shift, ortho, equirect, fisheye), Blender shader nodes through the extension's own translator, MoonRay native shader nodes, render settings, passes and AOVs (`tests/blender_*.py`) |
| Blender GUI viewport | Verified by `tests/blender_viewport_gui.py` (drives the real GUI): renders, refines, re-syncs material/MoonRay node/world (incl. procedural dome)/transform/setting edits, vectorized and xpu, clean exit. Not yet tried by hand |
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
  `tools/blender_libs` is a sparse checkout of Blender's lib bundle (tag `v5.3.0`: `usd`, `python`, `tbb`,
  `opensubdiv`, `embree/include`), for USD headers and `usd_ms.lib`. The clone command is in `dcc/blender.cmake`.
- `ports/` holds vcpkg overlay ports (OIIO, OCIO, OpenVDB, Embree) that rename their DLLs with `_omr`. See
  `ports/README.md` and the DLL-clash gotcha below.
- `build/vcpkg_installed` holds the third-party deps. `build/core` is the MoonRay core build tree and
  `build/hd-<dcc>` the per-DCC delegate builds.
- `install/core` holds MoonRay: `bin/` (DLLs, `moonray.exe`), `rdl2dso/` (shader plugins, `*.so` names on purpose),
  `coredata/` and `lib/cmake/` (package configs).
- `install/houdini` holds the Houdini plugin: `bin/hydramoonray.dll`, `plugin/` (delegate DLLs + `pxr/`
  plugInfo files + `houdini/` with HDAs, soho params, `UsdRenderers.json`) and `packages/moonray.json`.
- `install/blender` holds the same delegate built against Blender's USD. It also holds `addon/moonray_hydra`, the Blender
  extension. Its sources are `dcc/blender/`. CMake writes `paths.json` next to the extension's `__init__.py` with
  this build's absolute DLL, plugin and shader paths.

## Rebuild from this state

Run the steps in order, in PowerShell:

```powershell
. D:\hdMoonray\scripts\env.ps1                       # toolchain + VS 2022 (v143) environment, every new shell
# MoonRay core (incremental):
cd D:\hdMoonray\build\core; ninja -j 30 install
# Houdini / Blender delegates (incremental):
cd D:\hdMoonray\build\hd-houdini; ninja -j 30 install
cd D:\hdMoonray\build\hd-blender; ninja -j 30 install      # also installs the extension + paths.json
# If CMake files changed: reconfigure first
cd D:\hdMoonray\src\openmoonray; cmake --preset win-core     # uses CMakeUserPresets.json (copy in scripts/)
cd D:\hdMoonray\dcc; cmake --preset houdini; cmake --preset blender
# vcpkg deps (from D:\hdMoonray). Always pass both overlays:
vcpkg install --triplet x64-windows --overlay-triplets=D:\hdMoonray\triplets --overlay-ports=D:\hdMoonray\ports `
  --x-install-root=D:\hdMoonray\build\vcpkg_installed
# After vcpkg renames a library, drop stale cached paths: cmake --preset win-core -U OpenVDB_LIBRARIES
# After any change to the moonray_dcc_plugins content:
python D:\hdMoonray\scripts\stage_houdini.py
# Tester zips (self-contained Blender extension + Houdini package) into build\dist, from an env.ps1 shell:
python D:\hdMoonray\scripts\package.py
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

```powershell
# Blender, headless: registers the extension from install\blender\addon, renders the factory cube (.exr or .png):
& "C:\Program Files\Blender Foundation\Blender 5.3\blender.exe" -b --factory-startup `
  --python D:\hdMoonray\tests\blender_render.py -- D:\hdMoonray\install\blender\addon D:\hdMoonray\build\blender_cube.exr
# Expect MOONRAY_TEST_OK; max about 0.51 on the lit faces.
# Debug: $env:HDMOONRAY_RDLA_OUTPUT='D:/hdMoonray/build/blender_scene.rdla'; $env:HDM_LOG_FILE='stdout' (prim syncs)
```

Parity tests against Cycles (all take `-- D:\hdMoonray\install\blender\addon <out>`; most write `*_moonray.png` /
`*_cycles.png` pairs to compare by eye):

| Test | Checks |
|---|---|
| `blender_materials.py` | one sphere per material feature |
| `blender_node_sweep.py` | every Math / Vector Math op and texture node: scalar vs vectorized vs Cycles, fails on mismatch |
| `blender_moonray_nodes.py` | creates and exports all 113 MoonRay shader nodes, renders a DwaMix of them |
| `blender_material_gallery.py` | every MoonRay material node (surface, layering, hair on Curves) plus BaseVolume, labelled; writes `material_gallery.png` and `.blend` to `<out_dir>`, fails if a material class has no sample |
| `blender_cameras.py` | DOF + bokeh, lens shift, ortho, equirect, fisheye (equidistant, equisolid) |
| `blender_world.py` | constant, HDRI, Mapping-rotated HDRI, procedural (dome), Sky, MoonRay Environment node |
| `blender_lights.py`, `blender_cornell.py`, `blender_aovs.py` | lights, a Cornell box, every pass and custom AOVs |
| `blender_bump.py` | Bump (noise, image, invert, strength, chained into Normal Map / Bump) vs Cycles, by eye |
| `blender_spaces.py` | world/object/render-space vectors (normals, normal maps, Incoming, Reflection, Fresnel) from a rotated camera, per pixel vs Cycles |
| `blender_translator_gaps.py` | Camera/Window coords, Camera Data, Vector Transform, HSL, Voronoi features, Add Shader, Light Path switch, Preetham sky, fisheye fov, generated/packed images |
| `blender_cryptomatte.py`, `blender_lightgroups.py` | Cryptomatte (object/material/asset; compositor matte) and light groups (sum to Combined); lightgroups takes an optional exec mode 3rd arg |
| `blender_objects.py` | ray visibility, light/shadow linking, attributes, subdivision, motion blur (object, deform, camera), light filters, denoising, deep EXR, RDLA, material override, baking, curves, instances, on pixels (17 tests, ~1 min). Optional test names after `<out_dir>` |
| `blender_ui.py` | **opens a Blender window**: screenshots of every Properties tab and some nodes, to review the layout (`open` as 3rd arg expands the panels) |
| `blender_preview.py` | material and world previews (black world fails) |
| `blender_viewport_gui.py` | **opens a Blender window**: viewport checks by screenshot. Optional args: step names, `pre:<step>`. Prints `MOONRAY_GUI_OK n/n` |

`blender -b --python` exits 0 even when the script raises: check the log for `Traceback` or the `*_OK`/`*_DONE` marker.

Blender logs `io.materialx | WARNING Unsupported node: <MoonRay node>` on every sync: its own MaterialX export runs on
every material and can't read Python nodes. It's harmless (the extension's JSON replaces that network) and there's no
Python API to filter it; start Blender with `--log-level error` to hide it. `bl_use_materialx = False` doesn't stop it.

Exit code 0 is clean. 0xC0000409 means a MoonRay `Fatal:` assertion or abort; read the log tail. Blender writes its
logs as UTF-16 when redirected from PowerShell.

## Try it in Houdini (for the user)

Copy `D:\hdMoonray\install\houdini\packages\moonray.json` to `%USERPROFILE%\Documents\houdini22.0\packages\`, then
start Houdini and pick "Moonray" in the Solaris viewport renderer menu. The package points at `D:\hdMoonray\build`
and `tools` for runtime DLLs, so it isn't redistributable yet.

## Try it in Blender (for the user)

Link the installed extension into Blender's user extension repo, then enable it:

```powershell
cmd /c mklink /J "$env:APPDATA\Blender Foundation\Blender\5.3\extensions\user_default\moonray_hydra" `
  D:\hdMoonray\install\blender\addon\moonray_hydra
```

Start Blender and turn on "MoonRay" under Preferences > Add-ons. Then pick "MoonRay" as the render engine.

- Render tab: every MoonRay render setting, laid out like Cycles (Device, Sampling, Light Paths, Volumes, Features,
  Motion Blur, Film, Performance, Bake, Extra Files). `settings.py` holds the layout (`PANELS`), labels, limits and the
  defaults that differ from MoonRay's; names and tooltips come from `scene_variables.json`. After rerunning
  `scripts\gen_blender_settings.py`, add new SceneVariables to `PANELS` (`tests\blender_ui.py` lists missing ones).
- Shader node layout (2026-12-20): `node_layout.py` has, per class, the inputs above the panels, panel order, starting
  values, labels and ranges, applied over `shader_nodes.json` by `nodes._apply_layout`. Panels always start closed.
  Editing it changes the tree's version: saved nodes are rebuilt on load and keep their values.
- View Layer tab: Cycles-style passes (data, diffuse/glossy/transmission direct/indirect/color, emission,
  environment) and a list of custom AOVs (light path expression, material AOV, primvar or state variable).
  Cryptomatte (Blender's own options; only the first enabled type renders, MoonRay keeps one id per render) and
  Light Groups (list under Passes; Light Group fields on Object and World tabs).
- Material previews are on (8 px samples, ~1 s each). World previews work.
- Material and World tabs reuse EEVEE's node-based panels. Shift+A > MoonRay adds MoonRay's own shaders (113:
  materials, maps, normal maps, displacements, volumes, and the EnvLight as "World > Env Light"), generated from
  MoonRay's class metadata into `shader_nodes.json` by `scripts\gen_blender_settings.py`. The menu is split like
  Blender's (Surface, Hair, Layering / Input, Texture, Color, Vector, Converter, Utilities / Normal, Displacement,
  Volume, World / Legacy for classes with a newer `_vN`); `CATEGORIES` in `nodes.py` maps class-name prefixes.
  Since 2026-11-30 each node is a `ShaderNodeCustomGroup` (`MoonRay_<class>`) over a generated hidden tree
  `.MoonRay <class>`: every attribute is a socket inside a native panel per MoonRay group (like Principled BSDF),
  show_* switches are panel toggles, enums are menu sockets (inner Menu Switch), arrays are string sockets. Inputs
  MoonRay ignores ("enable if" and "disable when" metadata) are greyed by Blender's socket usage inference: inner
  Switch / Index Switch / Compare nodes route every input into a Combine Bundle on a hidden "Usage" output. The
  tree's version is `TREE_VERSION` + a CRC of the class JSON; outdated trees and old `MoonRay<class>` nodes are
  migrated on load (`load_post`, values/links/open panels kept; "Update MoonRay Nodes" operator for appended ones).
  Labels use proper casing (AOVs, SSS, GGX), numbered names ("Material 5"), MoonRay min/max as socket limits, and
  the ungrouped Dwa AOV/Cryptomatte inputs sit in a trailing "AOVs" section. `tests\blender_node_layout.py` checks
  all 113 classes. Metadata audit tools: `build\agent_audit\audit.py`, `assemble.py`.
  - Plain Python nodes can't put sockets in panels (sockets always draw after `draw_buttons`; `layout.panel()` is
    refused in node bodies). Shader trees in 5.3 do support panels, panel toggles, menu sockets, Menu/Index Switch
    and bundles. `socket.enabled` on group nodes is lost on reload: use usage inference. An unconnected group input
    counts as unused (greyed), so every input must reach a group output.
  - Scripts set values with `node.sockets()[attr].default_value` (enums by display name; `nodes._assign` takes
    MoonRay keys); the `mr_*` properties are gone. Menu sockets have no items until a node uses the tree.
  - Bump `TREE_VERSION` when changing `_build_tree`. Mat4d attributes and object/camera references are not exposed.
  - Limits: unused inputs grey out (not hidden); long labels on colour/menu rows still truncate (sidebar shows them);
    Tab into the generated tree is possible and edits are lost; old nodes in linked libraries aren't migrated.
- Light properties use the add-on's own panel: spread, two-sided, texture, shadow distances, light filters.
- 2026-12-20, after hcycles (`D:\hdCycles`); the full comparison is in `dcc/blender/README.md`. New files:
  `objects.py` (per-object/light data, motion), `bake.py`, `panels.py` (their UI).
- Done 2026-11-17: the extension is linked into the user's Blender 5.3 profile (junction), but not yet enabled there.
  Because it's a junction, `ninja install` in `build\hd-blender` updates the extension in place. Like the Houdini
  package, it loads DLLs from `D:\hdMoonray\install`, `build` and `tools`, so it isn't redistributable yet.

How the extension gets around Blender's Hydra export (all render settings, from `get_render_settings`):

- **Materials** (`export.py`): Blender's MaterialX export drops many nodes and knows nothing of MoonRay nodes, so the
  extension translates every material itself: shader nodes become MoonRay materials (DwaBase, DwaMix, DwaToon,
  HairMaterial_v3, DwaEmissive, BaseVolume, displacements), patterns become MaterialX `ND_*` nodes or MoonRay maps
  (ImageMap, RampMap, NoiseWorleyMap_v3...). Constants fold in Python. The network goes as JSON in
  `moonray:material:/scene/M_<evaluated ID address>`, and `Material.cc` uses it in place of Blender's network per
  terminal. A material that fails to translate falls back to Blender's export (message on the console).
- **World** (`world.py`): `moonray:light:/scene/World` JSON overrides the dome's attributes (`Light.cc`). A constant
  colour or an equirect HDRI (optionally rotation-only Mapping, which Blender's export already bakes into the dome)
  stays an EnvLight; anything else becomes a MeshLight dome (inward sphere, radius 1e4) whose `map_shader` is the
  translated world graph. The user chose not to bake worlds to images.
- **Camera** (`camera.py`): `moonray:camera:<attr>` and `moonray:camera:class` settings (`Camera.cc`).
- A volume-only material (Surface unlinked) sends an empty `surface` terminal, which removes Blender's default surface
  (`networkFromJson`): MoonRay wants no material on a volume container. Presence 0 isn't enough: camera rays skip the
  volume too.
- `moonray:opaqueBackground`: alpha 1 where the camera sees the environment, like Cycles (`RenderBuffer.cc`).
- **Vector spaces** (`export.py`): translated vectors stay in world space like Cycles; `Builder.to_render`/`to_world`
  (one TransformSpaceMap render<->world, memoized so a round trip costs nothing) convert at sinks that want render
  space (`input_normal`, `ND_bump` normal) and from nodes that return it (`ND_normalmap`, `ND_bump`, AttributeMap
  observer/shading normal).
- **Bump**: `ND_bump_vector3` (materialx_shaders) is a real bump now (Cycles' `svm_node_set_bump`: height re-evaluated
  at states offset by the pixel footprint). Strength blends like Cycles in the translator.
- **Images**: packed images write their bytes, generated/painted images write EXR (float) or PNG (byte) through OIIO,
  to `%TEMP%\moonray_blender_images`, named by content hash.
- **Cryptomatte**: the extension hashes names like Cycles (MurmurHash3) and sends `moonray:cryptomatte:<prim>`;
  `Mesh.cc` makes `cryptomatte_id` user data; `CryptoXxxNN` passes are `cryptomatte:<n>` slices resolved by
  `RndrRenderer::resolveCryptomatte`; manifest goes in through `stamp_data_add_field`.
- **Light groups**: `Combined_<name>` passes with `lpe:C.*[<L.'g'><O.'g'>]`; labels go as
  `moonray:light:/scene/O_<addr>` `{"params":{"label":g}}` (applies to every light now, not only the dome).
  Emissive meshes are labelled per material (only when all its objects share a group).
- **Objects** (`objects.py`, `GeometryMixin.cc`): `moonray:object:/scene/O_<addr>` JSON (and `.../SM_<n>` per submesh,
  `/scene/Instancer/O_<addr>` for instanced sources) with `params`, `arrays` (raw files), `primvars`, `xform1`,
  `categories`. `submeshes()` reproduces the vertex order of Blender's `io/usd/hydra/mesh.cc`: **recheck it when
  Blender changes** (`attributes_per_material` and `motion_deform` catch a mismatch).
- **Changed settings without a dirty prim**: `RenderDelegate::applyHostOverrides()` runs in every `_Execute` and
  re-applies the JSON that changed. A property that *replaces* Hydra data (subdivision) tags the mesh instead, so that
  Blender sends the original again.
- **Light linking**: `lightLink`/`shadowLink` in the light's JSON name a category; objects list theirs. Light sets are
  cached by a hash of their contents, so a changed link drops the cache and relinks every geometry.
- **Motion blur** (final renders): the engine moves the depsgraph to shutter close (`RenderEngine.frame_set`), records
  transforms and points, then renders at shutter open. Shading is therefore evaluated at shutter open, not mid-frame.
- **Denoising**: `moonray:denoise` in `RndrRenderer.cc` (`mcrt_denoise`, OIDN or OptiX), with albedo and normal guides.

## Next steps

1. **Blender polish** (done 2026-11-29: viewport, bump, spaces, translator gaps, images, previews, Cryptomatte,
   light groups, XPU option, RDLA dump escaping, Windows render stats).
   - Try the viewport by hand once (the GUI test drives it, a person hasn't).
   - **XPU speed (2026-11-30).** The GPU isn't the bottleneck (OptiX launch ~38 us per 16k rays, mostly idle).
     XPU lost at 32 threads because CPU stages run on huge per-thread batches (16k rays / 32k occlusion rays) and
     spill caches; at 4 threads it already won. Fixed: pinned ray/param staging (WDDM made pageable async copies
     synchronous), 1024-ray chunked post-intersect routing, dead RayState copy removed. Now at `-res 4 -threads 4`:
     box 17.4 s vs 25.5 s vectorized, curves 27.2 vs 42.2, sphere2 24.0 vs 34.4, multi-level-instances 26.0 vs 37.8
     (xpu 1.43-1.55x faster); images match within noise. Before the fixes at 32 threads (box `-res 2`): xpu
     35-37 s vs vectorized 23 s.
     **Deferred heavy tests** (user asked to keep load low; run when the machine is free), scripts in
     `build\agent_xpuperf\`:
     - `& D:\hdMoonray\build\agent_xpuperf\run.ps1 -Scene box -Mode xpu -Res 2 -Tag t32_after` and the same with
       `-Mode vectorized`, twice each (32 threads); then `-Res 1`; optionally curves and sphere2 at `-Res 2`.
     - Blender: `blender.exe -b --factory-startup --python D:\hdMoonray\tests\blender_lightgroups.py --
       D:\hdMoonray\install\blender\addon D:\hdMoonray\build\agent_xpuperf\bl_xpu.exr xpu`, then `bl_vec.exr
       vectorized`. husk: the HANDOFF husk command with `executionMode` xpu vs vectorized.
     - No hd-blender/hd-houdini rebuild needed (no installed header or ABI change).
     Next ideas if 32 threads still loses, by expected gain: aggregate GPU submissions across threads into one
     launch (root cause); scale queue sizes with thread count (4k/8k gave 36.6 -> 33.9 s before the fixes); chunk
     occlusion post-processing in `computeXPUOcclusionQueriesOnGPU`; try `cudaDeviceScheduleBlockingSync`/`Yield`
     (sync spins by default); double-buffered async launches.
   - Faint dark tile specks remain in the viewport after 20 s on a procedural world (not explained).
   - Translator approximations left (warned on the console): Add Shader of two non-emissive shaders is a 50/50 mix;
     Sky Texture other than Preetham is a gradient; Gabor is Perlin; Voronoi points differ from Cycles, 2D/4D are 3D,
     Detail is ignored, Smooth F1 Color/Position use the nearest cell; Light Path outputs are constants except
     ray-type -> Mix Shader -> Output (RaySwitchMaterial); Bevel, Pointiness, Shader to RGB, Holdout, Thin Film
     unsupported; Color Ramp HSV/HSL interpolation runs in RGB; equidistant fisheye on non-square images is circular;
     mirror ball, lens polynomial, central cylindrical render perspective; tangent normal maps assume non-mirrored
     UVs; Vector Displacement in World space is sent as object space (needs a world->object transform). Subsurface
     looks more saturated than Cycles' random walk; a Diffuse+Glossy mix is darker; Cycles' bump shadowing term is
     not reproduced.
   - Glitter in vectorized mode can be much slower than scalar with few large or extremely dense flakes (a four-sphere
     sheet with densities 4-1000: 375 s vs 82 s); equal at the defaults (density 100, size 0.01). Not looked into.
   - Checker Texture with Generated coordinates on a flat plane is speckled: rounding at a cell boundary.
   - `Rgb` sockets can't go below 0 (TMI, ImageMap offset); shader nodes can't reference objects, so the ProjectCamera*
     maps are left out of the Add menu (`nodes.UNLISTED`).
   - Only one Cryptomatte type per render. `RndrRenderer.cc` declares three `pbr::CryptomatteBuffer` methods itself
     (`Cryptomatte.h` isn't installed; `shortcut:` comment).
   - Emissive light group labels follow the material.
   - An unlinked light added to existing light sets leaves their hash keys stale (duplicate sets only).
   - No motion blur for instances, particle hair, volumes or the viewport; no shadow catcher or holdout (MoonRay has
     neither); see `dcc/blender/README.md`.
   - `build\core-xpu` and `install\core-xpu` are leftovers of the XPU port; safe to delete.
2. **Maya 2026.** Maya is installed at `D:\Program Files\Maya2026`. MayaUSD is at
   `C:\Program Files\Autodesk\MayaUSD\Maya2026\0.34.5\mayausd`, with binaries only under `USD_0.25.5`. Headers have
   to come from OpenUSD v25.05 source, with `pxr.h` generated to match (namespace `pxrInternal_v0_25_5__pxrReserved__`,
   Python on). Maya ships `openvdb.dll` (ours is now `openvdb_omr.dll`) and `tbb12.dll` (2021.12; ours is pinned
   to 2021.11 for this reason). Run the symbol-level clash check against Maya's `bin` before debugging crashes.
   mayaHydra is not installed, so start with final-frame rendering (MayaUSD export, then the delegate).
3. **Houdini polish.**
   - The dome light is not visible to the camera.
   - Check render times against Linux.
   - Make a self-contained distribution: copy the vcpkg and OIDN DLLs next to the plugin and drop the build paths
     from the package file.
4. **Core leftovers.**
   - The "Loading Scene File(s)" message prefixes absolute Windows paths with the cwd (cosmetic).
   - Unit tests are off.
   - Arras is not ported. XPU is (see Status).

## Gotchas learned the hard way

- **Found 2026-12-20.**
  - **Render threads get the host's stack size** (2 MB in Blender). `StochasticFlakesBsdfLobe_sample` (glitter) has a 2.8 MB
    frame, so it always overflowed. `ThreadPoolExecutor.cc` now reserves 8 MB, like Linux. An `EXCEPTION_STACK_OVERFLOW` in
    an ISPC function means a big frame: `kf` in cdb, and the `mov eax,<size>` before `__chkstk`.
  - **ISPC exports must not return structs**: ispc returns them in registers, MSVC expects a hidden pointer, and every
    argument shifts. `BsdfOneSamplerv_eval/sample` were the only two (emissive volumes crashed); they use an output
    parameter now.
  - `NoiseMap_v2::update()` skipped its noise tables when only `color` (or a map on `distortion`) changed: fixed.
  - `OrthographicCamera` turned ray directions like points, which broke camera motion blur; `BakeCamera` read an
    uninitialized texture handle (both fixed in moonray). `CookieLightFilter_v2` gives NaN in vectorized mode with a
    blur of exactly 0 (the addon sends at least 1e-4), and, like lights, must read plain images, not `.tx`.
  - A spot light with radius 0 (Blender's default) rendered black, like point lights did; fixed in `Light.cc`.
  - `depsgraph.scene.camera` is the original object: use `evaluated_get`.
  - Getting a writable scene object (`getSceneObject`, `createSceneObject`) stops the render: never every `_Execute`.
  - `ninja -n install` in `build\core` lists ~1600 steps that always run (ISPC directories). To rebuild one library:
    `ninja -j 4 rendering_pbr.dll`, then `cmake --install build\core\moonray\moonray\lib\rendering\pbr`.
- **XPU / CUDA (2026-11-29).**
  - CUDA 12.8 + OptiX 8.0 headers (`tools\optix-8.0.0`, from the OptiX SDK). `CUDA_PATH` points at 13.4: presets
    pass `CMAKE_CUDA_COMPILER`/`CUDAToolkit_ROOT` explicitly. With OptiX on, the installed `MoonrayConfig` needs CUDA
    and OptiX, so `dcc\CMakePresets.json` passes them too.
  - Changing `CMAKE_CUDA_COMPILER` on an existing cache makes CMake wipe the cache and drop preset values: delete
    `CMakeCache.txt` and run `cmake --preset` again.
  - cudart is static: no extra DLL; the driver supplies `nvcuda.dll`/`nvoptix.dll`. The PTX is found at
    `<prefix>\shaders\OptixGPUPrograms.ptx` relative to `rendering_rt.dll` (`REZ_MOONRAY_ROOT` overrides). First run
    after a driver change JITs it (cache in `%LOCALAPPDATA%\NVIDIA\OptixCache`).
  - Upstream is OptiX 7.6: OptiX 8 needs `optixModuleCreate`, 3-arg `optixUtilAccumulateStackSizes`, no `debugLevel`
    in link options, `denoiseAlpha` in `OptixDenoiserOptions`. Upstream reads `/sys/module/nvidia/version`, which
    always forced the CPU fallback on Windows.
  - husk takes the execution mode from a custom `executionMode` attribute on the RenderSettings prim.
    `HDMOONRAY_INFO=1` shows MoonRay's info log (GPU line included) inside hosts.
  - `moonray.exe -res N` is a divisor (2 = half size). XPU timing is very sensitive to CPU oversubscription and to
    `-threads` (vary it to separate GPU cost from CPU cache pressure). In XPU mode heat-map ticks cover only the GPU
    intersection.
  - `oiiotool --diff` passes almost anything at default tolerance: add `--fail 1e-6 --warn 1e-6` to see RMS. The
    vectorized-vs-vectorized noise floor at `-res 4` is ~0.0009 RMS.
  - Nsight Systems: `C:\Program Files\NVIDIA Corporation\Nsight Systems 2026.3.2\target-windows-x64\nsys.exe`;
    on Windows use `--trace=cuda --sample=none` (`osrt` is rejected).
  - Full core builds at `-j 16` ran out of paging file with another project building; `-j 12` works.
- **MoonRay core behaviour (2026-11-29).**
  - Lights exist only through layer assignments (`Scene::updateLightList`): a scene with no geometry renders no
    lights. The delegate adds a hidden placeholder assignment (`RenderDelegate::assignLightsPlaceholder`).
  - MeshLights used to be built on the first frame only; fixed in `RenderContext::renderPrep`. Blender's Hydra doesn't
    re-sync rprims after `MarkAllRprimsDirty` inside a light sync, so `Light.cc` adds unlinked lights to every light
    set itself.
  - Render space is the camera's full frame (`Scene::updateActiveCamera`: render2world = camera xform), rotation
    included. `ND_normal`/`ND_position` with space "world" really are world space.
  - `ND_normalmap` builds the bitangent as `cross(T, N)`; Cycles uses `cross(N, T)`: the translator flips green.
  - RampMap holds at most 10 knots (`RAMP_MAX_POINTS`); longer ramps overflowed a stack array. `_ramp` splits them.
  - Worley distance names are swapped: `'linear'` is squared, `'linear squared'` is Euclidean. Each vectorized
    Worley sample takes ~864 KB of shading arena; ~20 per shade crashes `common_noise.dll`.
  - ImageMap decodes sRGB only for 8-bit textures (`gamma: on` does nothing on an EXR).
  - ISPC `isZero(Vec3f)` uses an absolute epsilon: footprint-sized vectors vanish at high resolutions.
  - Offset shading states: copy `shading::Intersection`, `setP`/`setSt`, wrap in `State(&copy)`; ISPC:
    `varying State s = state; s.mP = ...`.
- **Blender 5.3 (2026-11-29).**
  - Multilayer EXRs are multi-part (one part per pass); OIIO `ImageBuf(path)` reads only part 0.
  - Vector Transform has a hidden `LightIndex` as `inputs[0]`: link sockets by name.
  - World previews look down -X, so a Gradient world is black there in any renderer.
  - `Image.pack()` on a generated image packs nothing: save it first. Bump's Distance defaults to 0.001.
  - `ninja install` in `build\hd-blender` fails with "Permission denied" while any Blender has `install\blender` DLLs
    loaded.
  - GUI tests: `screen.screenshot_area` with `temp_override(window, area, region)`; set
    `preferences.view.show_splash = False`.
  - Objects and lights are `/scene/O_<evaluated object address %016X>`; meshes `/scene/O_<addr>/SM_<n>`.
- **Symlink accident, second find.** `mcrt_denoise` and `moonshine_usd` had committed copies of their
  `include/<name>` junction targets (commit `276591d` in mcrt_denoise). Both are symlinks in the index again
  (skip-worktree + `info/exclude`). Check with: upstream root commit's mode-120000 paths vs `git ls-tree HEAD`.

- **Blender 5.3 Hydra quirks (found 2026-11-17).**
  - The camera f-stop arrives multiplied by 100; `camera.py` sends the real one as `moonray:camera:dof_aperture`.
  - Material prims are `/scene/M_<address of the evaluated Material ID, %016X>`; the extension reads the address from
    the depsgraph it stashes in `update`/`view_update`.
  - A world Blender can't read (no Background/Emission into the output) is still exported as `/scene/World`, but at
    intensity 0 and with an identity transform (normally an axis swap: +X to Y, +Y to Z, +Z to X).
  - Blender bakes a Mapping node's rotation into the dome transform; don't rotate again.
  - `img.save()` of a generated float image writes display-encoded values unless the image is non-colour data.
- **MoonRay bugs fixed 2026-11-17** (all invisible in single-scene `moonray.exe` runs):
  - `ProjectiveCamera`'s attribute keys were static, taken from the first camera class seen: an ortho render after a
    perspective one in the same process saw nothing.
  - `hdMoonray Camera.cc` scaled the vertical film offset by the aspect ratio (MOONRAY-4278 note); offsets are mm.
  - `Camera.cc`'s process-wide `pCamera` could match a new delegate's camera at a dead one's address.
  - ISPC `modulo` returned `y` for exact multiples (fast division); MaterialX modulo is also floored, not `fmod`.
  - `MeshLight` sampled its map at the shading point, not the hit on the light; meshes with no primitive
    attributes crashed `QuadMesh`/`TriMesh` attribute interpolation (mesh light geometry).
  - `SphericalCamera` treats exactly the default lat/long ranges as its legacy camera, rotated 90 degrees;
    `camera.py` nudges `max_longitude` by 1e-4.
  - Static `prevRdlaOutput` in `RenderPass` wrote the RDLA dump once per process; now per pass.
- **Search paths use ';' on Windows.** `util::findFile` split on ':', so `D:/...` DSO paths only resolved while the
  current drive was D:. Test DCCs started from their own folder (Start menu: `Blender 5.3\` on C:), not from
  `D:\hdMoonray`, or this class of bug hides.
- **ISPC includes aren't tracked by ninja.** Editing a shared `.ispc` (e.g. `two_operands.ispc`) doesn't rebuild the
  per-variant objects: touch the variants' `.ispc` files.
- **Float bindings average the map.** MoonRay binds a Float attribute as `value * avg(r, g, b)` of the map, and a value
  of 0 disables the binding. MaterialX float nodes output `(v, v, v)`, so that's fine; keep it in mind for maps.
- **DLL name clashes inside a DCC.** When a DLL with the same name is already loaded (or listed in Blender's
  `blender.shared` manifest), Windows uses it for every later import of that name, whatever the PATH says. Blender
  5.2 ships OIIO 3.1, OpenVDB 13, OCIO 2.5.0 and an Embree that culls curve/sphere backfaces. Our copies are renamed
  `*_omr` through `ports/`. Blender 5.3 has the same clash profile (checked). OCIO 2.5.0 vs our 2.5.1 linked fine but corrupted the heap: a free-list pointer read as
  `urn:ampa`, from OIIO loading the built-in ACES config. Check new hosts with `scripts\dll_clash_check.py
  <host DLL dirs>`, not just version numbers. TBB, OIDN and tbbmalloc are shared and backward compatible. The OIDN
  core/device "missing symbols" are internal to the OIDN family and harmless while the host's whole family loads.
- **Embree must have ray masks.** Upstream MoonRay builds Embree with `EMBREE_RAY_MASK=ON` and
  `EMBREE_IGNORE_INVALID_RAYS=ON`. vcpkg's default features leave ray masks off, which silently ignores MoonRay's
  visibility masks (`rtcSetGeometryMask`). Both flags are now set (`vcpkg.json` feature + `ports/embree`).
- **Blender specifics.**
  - Blender's `read_aov` calls `HdRenderBuffer::Map()` and never `Resolve()`, so `RenderBuffer::Map()` resolves
    first.
  - Python ints arrive as C `long`, a separate type from `int` and `int64_t` on Windows; `ValueConverter` converts it.
  - Lights come with `normalize = true`. MoonRay's legacy `apply_scene_scale` made them about 3183x too bright
    (1/(scene_scale² π)). The delegate now sets it false, which is USD semantics; `moonray:apply_scene_scale` still
    overrides.
  - A constant world color arrives as a 1x1 EXR dome texture. `ImageDistribution` used to skip every 1x1 level and
    then throw "Cannot seek into image file"; a 1x1 base level is now kept.
  - Blender's scene index returns empty `lightLink`/`shadowLink` values; `Light.cc` uses `GetWithDefault`.
  - Blender runs `tbbmalloc_proxy`, so all CRT heap traffic goes through tbbmalloc. Heap corruption shows up as an
    access violation in `tbbmalloc.dll` at thread exit (`ucrtbase!destroy_ptd`), far from the cause.
  - Blender builds prim paths from AOV names, so expressions (`lpe:C<RD>L`) crash it. The extension sends
    `mr_<pass>` aliases plus `moonray:aov:<alias>` render settings, which `RenderDelegate::resolveAovName` maps back.
    Every pass must be registered with exactly its AOV's channel count, because Blender `memcpy`s the buffer.
  - Spots arrive as a sphere light with `inputs:shaping:cone:*` (USD attribute names, not Hydra parameter names).
  - Blender asks the delegate for material render contexts. hdMoonray reports `moonray`, `mtlx`, so materials come as
    MaterialX (`bl_use_materialx = True`).
- **MaterialX in hdMoonray (`Material.cc`, `translateMaterialX`).**
  - Pattern nodes run on MoonRay's `materialx_shaders` (597 `ND_*` DSOs, `BUILD_MATERIALX_SHADERS=ON`).
  - Surfaces have no MoonRay implementation, so they are rewritten before node creation. `open_pbr_surface` and
    `standard_surface` become `DwaBaseMaterial`. pbrlib BSDF nodes become `DwaBaseMaterial`; `mix_bsdf` becomes
    `DwaMixMaterial`.
  - `ND_surface` collapses onto its BSDF's material. hdMoonray uses **the last node created** as the material, so the
    root is moved last and helper nodes go first.
  - Normals go through `RgbToNormalMap` into `input_normal`. `normalmap` nodes use the render-space frame.
  - `ND_image` files tagged `srgb_texture` become linearized half-float `.tx` files.
- **Textures are converted automatically.** `ValueConverter::textureForMoonray` turns any image that isn't
  tiled+mipmapped into a cached `.tx` (`MOONRAY_TX_CACHE`, default `%TEMP%\moonray_tx`). MoonRay's `TextureSampler`
  rejects anything else ("Unable to read texture file"). Lights keep plain images (ImageDistribution reads them).
- **`materialx_shaders` upstream bugs fixed here:**
  - Missing `UNIQUE_ID_*` for pair variants: undefined ids are 0 and matched the wrong `#elif` branch.
  - JSON typos (range/remap `color4`, `exp_vector4`, `constant_boolean`).
  - `ND_texcoord_vector2` returned `-v`.
  - The `heighttonormal` stub returned render-space N.
  - Linux's lazy `.so` linking had hidden all of them; Windows DLL links fail on unresolved symbols.

- **Use the toolset v143 only.** VS 18 Build Tools are also installed, and vcpkg picks them by default.
  `triplets/x64-windows.cmake` pins v143. Pass `--overlay-triplets=D:\hdMoonray\triplets` to every
  `vcpkg install`, or the deps get rebuilt with VS 18 and break the link (`__std_rotate`) and the DCC runtimes.
- **TBB is pinned to 2021.11** because `tbb12.dll` is only backward compatible and Maya ships 2021.12.
- **Overlay ports must stay byte-exact.** Export them with `git -c core.autocrlf=false archive`; CRLF patch files
  fail with "corrupt patch". `ports/.gitattributes` (`* -text`) keeps them exact in this repo.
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
