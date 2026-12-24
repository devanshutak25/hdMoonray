# Developer notes

How the Windows port and the DCC integrations work, how to test them, and the traps found on the way. Build steps are in
the [README](../README.md#build). Paths are relative to the repository root.

## Architecture

OpenMoonRay already ships **hdMoonray**, a Hydra render delegate. Every target DCC can host Hydra delegates, so each
"plugin" is the same delegate compiled against that DCC's own USD build, plus a thin DCC-specific integration
(menus, render settings, packaging).

```
MoonRay core (scene_rdl2, moonray, moonshine shaders, mcrt_denoise)   <- built once, vcpkg deps
        |
hdMoonray (Hydra delegate)  <- built once per DCC, against that DCC's USD
        |
  Houdini 22 (USD 26.05)  Solaris render delegate + upstream's VOPs, rebuilt + our LOPs and tabs (dcc/houdini)
  Blender 5.3 (usd_ms)    Python add-on subclassing bpy.types.HydraRenderEngine
  Maya 2026 (USD 0.25.5)  MayaUSD export -> hdMoonray render; IPR later via maya-hydra
```

Upstream MoonRay supports Linux/macOS only. The Windows port started from the community Moonraker port
(github.com/mnraker, `windows` branches), replayed onto current upstream and finished here.

## Layout

| Path | Contents |
|---|---|
| `patches/` | The Windows port: one mailbox of commits per OpenMoonRay repository, against the commit in `patches/UPSTREAM` |
| `scripts/` | Toolchain, source checkout, environment, packaging and metadata scripts |
| `ports/`, `triplets/`, `vcpkg.json` | Third-party dependencies ([ports/README.md](../ports/README.md)) |
| `dcc/` | hdMoonray built per DCC, the Blender extension, the Houdini package, the Maya module |
| `tests/` | Tests: plain Python, and renders in Blender, Houdini and Maya |
| `src/`, `tools/`, `build/`, `install/` | Generated, ignored by git |

### Changing the MoonRay sources

`scripts\setup_source.ps1` puts `src\openmoonray` and every ported submodule on a branch `win`. Commit there, then run
`pwsh -File scripts\export_patches.ps1` and commit the changed files in `patches/`.

### Release build

```powershell
pwsh -File scripts\build_release.ps1 -Jobs 8    # core, houdini, blender, maya and Houdini's node files into build\v1_final
. scripts\env.ps1
python scripts\package.py --install build\v1_final                      # three zips and SHA256SUMS.txt into build\dist
python tests\run.py --install build\v1_final --core build\v1_final\core
```

`build_release.ps1` builds everything from `src\openmoonray` in folders of its own (`build\rel`), so
`build\core` and `install` stay as they are. A second run builds only what changed; delete
`build\rel` after changes in shared `.ispc` files. `package.py` stops if a delegate DLL is older than the newest
commit of hdMoonray: commit first, then build. It also stops if a DLL has no licence text or a file holds the path of your
user folder. DLLs still name their build folder (`D:\hdMoonray`) in assertions and debug entries; only libcrypto would look
for files there, so `package.py` points it to `C:\Program Files\Common Files\SSL`.

## Test commands

Run from the repository root. `tests/run.py` needs plain Python, and for each host its program and installed delegate;
it lists what it skips. `HDMOONRAY_BLENDER`, `HDMOONRAY_HUSK` and `HDMOONRAY_MAYA` name another `blender.exe`,
`husk.exe` (with its `hython.exe`) and `mayapy.exe`. `maya_features` needs MtoA too:

```powershell
python tests\run.py                      # everything that checks itself: minutes, longer on a busy machine
python tests\run.py test_host blender_objects
python tests\run.py -j 1 maya_render maya_scene maya_features
python tests\run.py -j 1 --threads 8    # one script at a time, on 8 processors
python tests\run.py --core build\stage\core moonray_unicode moonray_normal_maps
python tests\run.py --install build\stage      # other delegates than install\blender, houdini and maya; --core: MoonRay
python tests\run.py --addon build\dist\stage   # an installed or packaged copy (the folder that holds moonray_hydra)
python tests\run.py --record before      # then edit, record again and compare
python tests\run.py --record after
python tests\run.py --compare before after
```

It copies the Blender extension and the Maya module from the working tree into `build\tests`, each with the installed
`paths.json`, so edits are tested without installing. Images and logs go to `build\tests\run` (`run2` if another run is
using it), emptied by each run. `-j N` sets how many scripts run at a time. `--threads N` keeps each script, with all it
starts, on N of the machine's processors, whatever the host. Without it they share all of them: MoonRay in Blender and
Houdini starts a thread for nearly every one, and `blender -t` doesn't change that. A script that takes an hour is stopped, with
all it started, and fails.

A recording holds every setting the extension sends to Hydra, per script and output file, so a refactoring should give 0
differences. Renders take 1 sample then: a script's own checks may fail, which is noted, not counted as a failure.

`moonray_*.py` run the programs of the core that `--core` names, in the environment of `scripts\moonray_env.ps1`:
`moonray_unicode` (files in folders that aren't ASCII) and `moonray_normal_maps` (normal maps on mirrored UVs).

`test_*.py` need no Blender or Maya (`tests/plain.py` loads the extension's modules, `tests/plain_maya.py` stands in for
Maya). `tests/nd_classes.txt` lists MoonRay's `ND_*` classes: `test_nd_classes.py` compares it with the installed core,
and says when it is out of date. The Blender scripts share `tests/harness.py`; the comment at the top of each says what
it checks. Only when named:

- judged by eye, mostly `*_moonray.png` / `*_cycles.png` pairs: `blender_bump`, `blender_cameras`, `blender_cornell`,
  `blender_lights`, `blender_material_gallery`, `blender_materials`, `blender_showcase`, `blender_world`;
- opening a Blender window: `blender_ui` (screenshots of the Properties tabs and some nodes, to review the layout) and
  `blender_viewport_gui` (checks the viewport by screenshot);
- opening Houdini or Maya: `houdini_viewport_gui` and `maya_render_view`. Don't run other Houdini tests beside the first:
  hython and husk waited until Houdini closed;
- needing the zips of `scripts\package.py` in `build\dist`: `package_blender`, `package_houdini`, `package_maya`. Each
  installs one in a new folder, renders with it and checks where the DLLs came from.

Some scripts take extra arguments (a test or case name, a Cryptomatte type, an execution mode). Run those directly; all
have the same command line, with absolute paths:

```powershell
& "C:\Program Files\Blender Foundation\Blender 5.3\blender.exe" -b --factory-startup --python-exit-code 1 `
  --python $PWD\tests\blender_objects.py -- $PWD\install\blender\addon $PWD\build\objects instances
# after `--`: <addon_parent> <out_dir> [extra...]
# Debug: $env:HDMOONRAY_RDLA_OUTPUT='build/blender_scene.rdla'; $env:HDM_LOG_FILE='stdout' (prim syncs)
```

MoonRay itself, and Houdini:

```powershell
. scripts\moonray_env.ps1               # runtime PATH, RDL2_DSO_PATH, MOONRAY_CLASS_PATH
moonray.exe -in src\openmoonray\testdata\box.rdla -out build\box.exr

. scripts\houdini_env.ps1               # adds install/houdini to PATH and PXR_PLUGINPATH_NAME
& "C:\Program Files\Side Effects Software\Houdini 22.0.429\bin\husk.exe" --renderer HdMoonrayRendererPlugin `
  --camera /cam --res 640 480 -o build\out.exr tests\scene_basic.usda

# Full Solaris path, using only the package file (no manual env). Fails if no image is written:
$env:HOUDINI_PACKAGE_DIR="$PWD\install\houdini\packages"; $env:MOONRAY_TEST_OUT="$PWD\build\solaris.exr".Replace('\','/')
& "C:\Program Files\Side Effects Software\Houdini 22.0.429\bin\hython.exe" tests\solaris_render.py

# What MoonRay gets from husk: motion, links, light units, displacement, tessellation (3 small renders)
python tests\husk_checks.py install\core install\houdini build\husk_checks
# One engine through many edits against new engines (needs houdini_env.ps1)
& "C:\Program Files\Side Effects Software\Houdini 22.0.429\bin\hython.exe" tests\hydra_edits.py build\hydra_edits

# Look at results (EXR -> sRGB PNG, stats):
$oiio='build\vcpkg_installed\x64-windows\tools\openimageio\oiiotool.exe'
& $oiio out.exr --ch R,G,B --colorconvert linear sRGB -o out.png;  & $oiio --stats out.exr
```

Blender logs `io.materialx | WARNING Unsupported node: <MoonRay node>` on every sync: its own MaterialX export runs on
every material and can't read Python nodes. It's harmless (the extension's JSON replaces that network) and there's no
Python API to filter it; start Blender with `--log-level error` to hide it. `bl_use_materialx = False` doesn't stop it.

Exit code 0 is clean. 0xC0000409 means a MoonRay `Fatal:` assertion or abort; read the log tail. Blender writes its
logs as UTF-16 when redirected from PowerShell.

## Blender extension internals

How the extension gets around Blender's Hydra export (all render settings, from `get_render_settings`):

- **Host settings** (`host.py`): the other modules return overrides as plain data, `{kind: {target: value}}` (kinds: top
  of the file). `Host.settings` turns a frame's overrides into settings: prim addresses (instanced prims too), names,
  JSON, light group labels, and resets, because Hydra keeps settings it was given. A new kind of setting needs a value
  hdMoonray reads as "not set": `""`, or an entry in `_RESETS` or `_KEPT`. The delegate reads the JSON kinds with
  `HostOverride` (`HostOverride.h`). The engine's state is all in `MoonRayHydraRenderEngine.__init__`; Blender also
  makes engines that never render, so keep that cheap.
- **Materials** (`export.py`): Blender's MaterialX export drops many nodes and knows nothing of MoonRay nodes, so the
  extension translates every material itself: shader nodes become MoonRay materials (DwaBase, DwaMix, DwaToon,
  HairMaterial_v3, DwaEmissive, BaseVolume, displacements), patterns become MaterialX `ND_*` nodes or MoonRay maps
  (ImageMap, RampMap, NoiseWorleyMap_v3...). Constants fold in Python. Each `Builder` records the
  attributes its nodes read (`reads`), which `objects.py` sends as primvars, with those of primvar AOVs. The network goes as JSON in
  `moonray:material:/scene/M_<evaluated ID address>`, and `Material.cc` uses it in place of Blender's network per
  terminal. A material that fails to translate falls back to Blender's export (message on the console).
- **World** (`world.py`): `moonray:light:/scene/World` JSON overrides the dome's attributes (`Light.cc`). A constant
  colour or an equirect HDRI (optionally rotation-only Mapping, which Blender's export already bakes into the dome)
  stays an EnvLight; anything else becomes a MeshLight dome (inward sphere, radius 1e4) whose `map_shader` is the
  translated world graph. Worlds are not baked to images, except a Sky Texture other than Preetham: `sky.py` computes it
  (single or multiple scattering, 1024x512 EXR in the image cache, half a second). Its models are Cycles', down to the
  integration steps; the dust of the second is fitted to Cycles' images. `tests/blender_cycles_parity.py` compares them.
- **World volume**: `moonray:world:volume` JSON is a BaseVolume network with constant values;
  `RenderDelegate::syncWorldVolume` puts it on a cube of half size 1e6 around the scene.
- **Light portals**: `moonray.portal` on an area light sends `"portal": true`, and `Light.cc`
  makes a PortalLight that `Light::linkPortals` points at the world's EnvLight. MoonRay then turns the EnvLight itself
  off, so the world is only seen and only lights through portals; Cycles' own portal switch is ignored for that reason.
  Needs the `Scene.cc` patch in core (a portal without its light crashed). No effect with a procedural world.
- **Camera** (`camera.py`): `moonray:camera:<attr>` and `moonray:camera:class` settings (`Camera.cc`); their
  defaults are in `host.py`.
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
- **Images** (`images.py`): packed images write their bytes, generated/painted images write EXR (float) or PNG (byte)
  through OIIO, to `%TEMP%\moonray_blender_images`, named by content hash.
- **Cryptomatte** (`passes.py`): the extension hashes names like Cycles (MurmurHash3; an instance has its source's
  name) and sends `moonray:cryptomatte:<prim>`; `GeometryMixin.cc` makes it user data; `CryptoXxxNN`
  passes are `cryptomatte:<n>` slices resolved by `RndrRenderer::resolveCryptomatte`; manifest goes in through
  `stamp_data_add_field`.
- **Light groups** (`passes.py`): `Combined_<name>` passes with `lpe:C.*[<L.'g'><O.'g'>]`; labels go as
  `moonray:light:/scene/O_<addr>` `{"params":{"label":g}}` (applies to every light now, not only the dome).
  Emissive meshes are labelled per material (only when all its objects share a group).
- **Objects** (`objects.py`, `GeometryMixin.cc`): `moonray:object:/scene/O_<addr>` JSON (and `.../SM_<n>` per submesh,
  `/scene/Instancer/O_<addr>` for instanced sources) with `params`, `arrays` (raw files), `primvars`, `xform1`,
  `categories`. `submesh_slots()` is the one place that holds Blender's numbering of a mesh's prims, `submeshes()` adds
  their vertex order, both from `io/usd/hydra/mesh.cc`: **recheck them when Blender changes** (`attributes_per_material`
  and `motion_deform` catch a mismatch).
- **Evaluated or original data**: `depsgraph.scene` and `depsgraph.view_layer` are the originals; read `scene_eval` and
  `view_layer_eval`, only they have the frame's animation. The same for the add-on's own properties. Blender copies an
  assignment from Python to the evaluated ID only if the property has an update callback: `objects.tagged` gives every
  property one. Adding or removing collection items (light filters) in Python needs `update_tag()` on the ID.
- **Errors**: Blender shows none of the delegate's. When a frame doesn't start, `render()` and `view_draw()` get the reason
  from `hdMoonray_lastRenderError` (`RndrRenderer.cc`) through ctypes: a report, or text in the viewport's corner.
- **Changed settings without a dirty prim**: `RenderDelegate::applyHostOverrides()` runs in every `_Execute` and
  re-applies the JSON that changed. A property that *replaces* Hydra data (subdivision) tags the mesh instead, so that
  Blender sends the original again.
- **Light linking**: `lightLink`/`shadowLink` in the light's JSON name a category; objects list theirs. Light sets are
  found by their contents (`LightLinks.cc`), and a changed link relinks every geometry.
- **Motion blur** (final renders, `motion.py`): the engine moves the depsgraph to shutter close
  (`RenderEngine.frame_set`), records transforms and points, then renders at shutter open. Shading is therefore evaluated at shutter open, not mid-frame.
  Instances (along straight lines, also when they turn) and particle hair: instances are matched by emitter, source and persistent ID and
  go to `xform_list_1`, an attribute our core patch adds to RdlInstancerGeometry: **build core and delegate together**.
- **Denoising**: `moonray:denoise` in `RndrRenderer.cc` (`mcrt_denoise`, OIDN or OptiX), with albedo and normal guides.

- **Motion in Houdini and Maya**: scene delegates made of scene indices (husk's) only give motion samples for an interval
  they are asked for. Cameras tell `RenderDelegate::setShutter` theirs, and prims sample the render camera's through
  `sampleTransform` / `samplePrimvar`. Houdini names that camera beforehand (setting `renderCameraPath`); for other hosts
  the first sync uses an interval around all shutters, and `RenderDelegate::resync` corrects it. MoonRay takes two
  samples: a turn within the shutter blurs along straight lines.
- **Never mark prims dirty in Hydra's change tracker**: `UsdImagingGLEngine` (USD 26) reports an error, and in husk it
  does nothing to prims from scene indices. `RenderDelegate::markAllRprimsDirty` and `resync` sync them directly.
- **AOVs in Houdini 22** are named after their render var (the node); `sourceAovName` in `RenderBuffer.cc` takes the
  source instead. Husk reads the format it asked for (the LOP's default is one channel), so `Resolve` converts.
  Cryptomatte: render vars with the source `CryptoObject00` (then 01, 02), `CryptoMaterial00` or `CryptoAsset00` and
  `color4f`; the file gets the names. `cryptomatte:0` is a layer of the ids that `deep_id_attribute_names` in the render
  settings names, without names.
- **An AOV without pixels loses the whole file**: husk stops with "Unable to write image data - is disk full?" and leaves
  a black image. `bind` must give every AOV a buffer, whatever its source is.
- **Nothing per process in the delegate**: a static camera pointer made two viewers restart each other for ever.
- **Light linking in Houdini** needs `LightLinkingSceneIndexPlugin.cc`: scene indices give collections, not categories.

Features on top of MoonRay's own renderer:

- **Velocity and curved blur** (`motion.py`): both become point samples plus `velocity_list_0/1` (MoonRay's Hermite
  mode), scaled for the scene variable `fps` = 24, which nobody sets. Setting it breaks curved paths.
- **Velocities**: Blender's `velocity` attribute is in units per second, in Cycles too, and right for Alembic caches. Liquid
  meshes have it times (frame rate / 25) without the domain's Time Scale (`motion._velocity_unit` corrects it, Cycles
  doesn't), and all zeros unless the cache format is Uni Cache. Points only change at whole frames when the topology does.
- **Checkpoints** (`partial.py`, `RndrRenderer::setCheckpoint`): core's render driver writes and reads them. Background and
  two-stage writing stay off (a use after free on cancel, an unlink Windows refuses). A changed scene can't be detected.
- **Split frames** (`partial.merge`): a share is a whole image with fewer samples; the merge is a mean weighted by the
  `Samples` pass. It is wrong for non-mean AOVs, display filters and the data kept per Cryptomatte id.
- **Display filters** (`display_filters.py`, `RenderBuffer::filterOutput`): the filter's JSON is the AOV name.
  `resolve()` rejects settings that make MoonRay read out of bounds.
- **Camera medium** (`Camera::updateMedium`): forces scalar mode, the only integrator that has it.
- **Ignore Shadows From** (`objects.shadow_exclusions`): receiver labels on geometry; needs the `accumulateRayPresence`
  patch in core, or it does nothing with transparent shadows on.
- Stubs in MoonRay, so not offered: bokeh weighting (`ProjectiveCamera.cc` drops the weight), ND_ambientocclusion.

### Settings and nodes

- Render tab: every MoonRay render setting, laid out like Cycles (Device, Sampling, Light Paths, Volumes, Features,
  Motion Blur, Film, Performance, Bake, Extra Files). `settings.py` holds the layout (`PANELS`), labels, limits and the
  defaults that differ from MoonRay's; names and tooltips come from `scene_variables.json`. After rerunning
  `scripts\gen_blender_settings.py`, add new SceneVariables to `PANELS` (`tests\blender_ui.py` lists missing ones).
- Shader node layout (2026-12-20): `node_layout.py` has, per class, the inputs above the panels, panel order, starting
  values, labels and ranges, applied over `shader_nodes.json` by `catalogue.py`. Panels always start closed.
  Editing it changes the tree's version: saved nodes are rebuilt on load and keep their values.
- View Layer tab (`passes.py`): Cycles-style passes (data, diffuse/glossy/transmission direct/indirect/color, emission,
  environment) and a list of custom AOVs (light path expression, material AOV, primvar or state variable).
  Cryptomatte (Blender's own options; only the first enabled type renders, MoonRay keeps one id per render) and
  Light Groups (list under Passes; Light Group fields on Object and World tabs).
- Material previews are on (8 px samples, ~1 s each). World previews work.
- Material and World tabs reuse EEVEE's node-based panels. Shift+A > MoonRay adds MoonRay's own shaders (113:
  materials, maps, normal maps, displacements, volumes, and the EnvLight as "World > Env Light"), generated from
  MoonRay's class metadata into `shader_nodes.json` by `scripts\gen_blender_settings.py`. The menu is split like
  Blender's (Surface, Hair, Layering / Input, Texture, Color, Vector, Converter, Utilities / Normal, Displacement,
  Volume, World / Legacy for classes with a newer `_vN`); `CATEGORIES` in `catalogue.py` maps class-name prefixes.
  Since 2026-11-30 each node is a `ShaderNodeCustomGroup` (`MoonRay_<class>`) over a generated hidden tree
  `.MoonRay <class>`: every attribute is a socket inside a native panel per MoonRay group (like Principled BSDF),
  show_* switches are panel toggles, enums are menu sockets (inner Menu Switch), arrays are string sockets. Inputs
  MoonRay ignores ("enable if" and "disable when" metadata) are greyed by Blender's socket usage inference: inner
  Switch / Index Switch / Compare nodes route every input into a Combine Bundle on a hidden "Usage" output. The
  tree's version is `TREE_VERSION` + a CRC of the class JSON; outdated trees and old `MoonRay<class>` nodes are
  migrated on load (`load_post`, values/links/open panels kept; "Update MoonRay Nodes" operator for appended ones).
  Labels use proper casing (AOVs, SSS, GGX), numbered names ("Material 5"), MoonRay min/max as socket limits, and
  the ungrouped Dwa AOV/Cryptomatte inputs sit in a trailing "AOVs" section. `tests\blender_node_layout.py` checks
  all 113 classes.
  - Plain Python nodes can't put sockets in panels (sockets always draw after `draw_buttons`; `layout.panel()` is
    refused in node bodies). Shader trees in 5.3 do support panels, panel toggles, menu sockets, Menu/Index Switch
    and bundles. `socket.enabled` on group nodes is lost on reload: use usage inference. An unconnected group input
    counts as unused (greyed), so every input must reach a group output.
  - Scripts set values with `node.sockets()[attr].default_value` (enums by display name; `nodes._assign` takes
    MoonRay keys); the `mr_*` properties are gone. Menu sockets have no items until a node uses the tree.
  - Bump `TREE_VERSION` when changing `_build_tree`. Mat4d attributes and object/camera references are not exposed.
  - Limits: unused inputs grey out (not hidden); long labels on colour/menu rows still truncate (sidebar shows them);
    Tab into the generated tree is possible and edits are lost; old nodes in linked libraries aren't migrated.

## Upstream

Compared on 2026-12-22 with `origin/main` (moonray is 33 commits behind, hdMoonray 14).

- Don't merge hdMoonray: upstream rewrote it for Hydra 2.0. 28 files conflict, and its result has file names that differ
  only in case, which Windows can't check out. moonray has 7 conflicts, all in CMake files.
- Worth picking into moonray, all apply cleanly: `beedb8f` (light filter NaN, the reason for our minimum gobo blur),
  `9a1f389` then `3803eb6` (endless volume march), `18e99b8` (abort with extra TBB threads), `118b0e1` (emissive VDB
  overflow), `4c7a5bd` (visible lights in vectorized and XPU mode). They change hair and fabric looks: `da0e1ad`,
  `c959418`, `999bfca`.
- Bugs we fixed that upstream still has (worth reporting): display filters skip the last tile and index buffers by thread
  slot; `isVisibilityAov` gets the wrong index; a portal without its light crashes; presence shadows ignore shadow
  receivers, and instanced casters their exclusions; light statistics are written past the end when lights are added; a
  Cryptomatte race counts samples twice; an adaptive resume makes later frames in the process skip samples; volume state
  of a frame with the camera inside a volume crashes the next one without volumes; a scalar frame before a vectorized one
  loses materials' shade queues; `DeepBuffer` keeps a freed AOV schema; the film compares outputs by channel count only;
  `AdaptiveRegions::updateAll` reads unused regions; a finished frame can be shown with unsampled pixels filled in; in vectorized
  and XPU mode the beauty and alpha AOVs (display filter inputs) can miss a sample when threads finish one pixel at once
  (`Film::addBeautyAndAlphaSamplesToBuffer`); resumed
  frames whose size isn't a multiple of 8 end early; emission is overestimated in dense volume grids; `BVHHandle` outlives
  its Embree scene.

## Known limitations

- Translator approximations left (warned on the console): Add Shader of two non-emissive shaders is a 50/50 mix
  (MoonRay mixes parameters, not lobes, and clamps colours at 1, so doubling the colours doesn't undo the half);
  Hosek / Wilkie skies are multiple scattering with fitted dust; Gabor is Perlin; Voronoi points differ from Cycles,
  1D/2D/4D are 3D, Detail is ignored, Smooth F1 Color/Position use the nearest cell; Light Path outputs are constants
  except ray-type -> Mix Shader -> Output (RaySwitchMaterial); Bevel, Ambient Occlusion, Shader to RGB, Thin Film
  unsupported; Holdout is transparent; equidistant fisheye on non-square images is circular (Cycles' is an
  ellipse; `FisheyeCamera` has one scale for both axes);
  mirror ball, lens polynomial, central cylindrical and cubemap face cameras render perspective;
  tangent normal maps are a little off on unevenly scaled objects (the tangent frame is in world space).
  Subsurface looks more saturated than Cycles' random walk; a Diffuse+Glossy mix is darker; Cycles' bump shadowing term is not reproduced.
- Blender, seen next to Cycles: ellipse area lights are disks (Blender's export makes them so), the edge of a spot
  light is softer, equisolid fisheyes aren't cut off at their field of view, and objects without a material are darker
  and glossy.
- Glitter in vectorized mode can be much slower than scalar with few large or extremely dense flakes (a four-sphere
  sheet with densities 4-1000: 375 s vs 82 s); equal at the defaults (density 100, size 0.01). Not looked into.
- `Rgb` sockets can't go below 0 (TMI, ImageMap offset); shader nodes can't reference objects, so the ProjectCamera*
  maps are left out of the Add menu (`nodes.UNLISTED`).
- Only one Cryptomatte type (object, material or asset) per render, in every host: MoonRay keeps one id per sample. The
  render vars of a second type are black. `RndrRenderer.cc` declares three `pbr::CryptomatteBuffer` methods itself
  (`Cryptomatte.h` isn't installed; `shortcut:` comment).
- Emissive light group labels follow the material: it gets none if its objects are in different groups.
- No motion blur for volumes; no shadow catcher or holdout (MoonRay has neither); see `dcc/blender/README.md`.
- No motion blur in Blender's viewport: Blender sends one time sample and lets engines change the frame only in final
  renders. Cycles' viewport has none either.
- Houdini: motion blur in the viewport needs time samples, as with Karma: files with samples blur; for LOP or SOP
  animation add a Motion Blur LOP and set its Camera Prim, or have a Render Settings LOP before it.
- Houdini: spheres (UsdGeomSphere) look faceted in the viewport: refine level 1, where Karma draws a smooth one.
- Arras distributed rendering and the Qt apps are not ported. Unit tests are off.
- Houdini: dome lights show as background with Visible in Camera (light) or Lights Visible in Camera (render settings).
- Houdini's ramps use at most 10 points (`RAMP_MAX_POINTS`), with one interpolation for all of them.
- Display filter VOPs have no effect in Houdini: the delegate reads display filters from AOVs only. They are not in the
  Tab menu.
- VOP parameters that name another object are hidden, as the delegate takes no node path: `projector`, `sss_trace_set`,
  `camera`, `object`, `object_space` and `openvdb_geometry`.
- Houdini's Depth AOV is infinite where nothing is.
- Material AOVs of labelled objects need three dots: `'name'...albedo`.
- Nodes in scenes from before may keep their old "Moonray" tab until they are made again.
- Checkpoints are for final renders: Houdini's viewport neither writes nor reads them, nor writes deep files. No deep image
  is written with checkpoints.
- MoonRay's volume shaders read the fields density and emission. `primvars:moonray:density_grid` and
  `primvars:moonray:emission_grid` on the volume name others. Without those, a shader that glows takes flame, heat or
  temperature for its emission, and a volume without density takes another field for it.
- VdbVolume: a white `incandescence_gain_mult` (1, 1, 1) counts as the default, also when it is authored. It stays dark
  without an emission field.
- Fire outside the smoke is missing with MoonRay's own shaders, and with Karma's when temperature and density have
  different voxel sizes.
- Karma's volume shaders (`kma_pyroshader`, `kma_pyropreview`, `kma_volume`, `ND_volume`) are evaluated for each voxel
  (`VolumeNetwork.cc`, `VolumeFile::bake()`), again on every edit of the material. They need more memory: 2.2 GB for a
  constant grid of 512^3, against 1.1 GB with MoonRay's shaders.
  - Nodes it doesn't know, such as noise, count as 1, with a warning. Karma's shadow colour is ignored.
  - Instanced volumes get the average colour if it varies.
  - Fire is 16 to 25 % brighter than Karma's at normal density, and 39 % darker in very dense smoke.
- Houdini: objects without a material are about twice as bright as in Karma, whose default material reflects about 0.4 of
  displayColor. Explicit materials match within 1 %.
- Houdini's interface may stutter while the viewport renders and the CPU is full: MoonRay uses every logical processor but
  one.
- Mesh lights (MeshLightAPI, GeometryLight): a light the camera sees is added to what is behind it, instead of hiding it.
  Instanced meshes give no light, with a warning. One material per lamp: geometry subsets don't tint the light.
- Lights with different `inputs:diffuse` and `inputs:specular` (Blender: Influence) become two lights in MoonRay. Volumes
  get the light of both. Cycles ignores these factors.
- `inputs:shaping:focus` and IES profiles only give a warning.
- Light links per instance work for native instances, not for point instancers and nested instances: those get the links
  of the whole instancer. Each distinct set of links copies the prototype mesh, so time and memory grow with the
  number of different sets.
- `vec4` primvars lose their fourth component.
- Loop subdivision becomes Catmull-Clark, with a warning.
- Linear curves are shaded as flat ribbons and come out brighter than in Karma.
- husk lights a scene without lights by itself, from the camera. It can miss geometry lights and add that light to them:
  `--headlight none` turns it off.
- husk sometimes aborted when it ended, with exit code 0xC0000409, after its image was written: USD frees its cached
  stages through TBB, too late. It now exits fast, as with Karma (`husk.fast-exit` in `UsdRenderers.json`), which skips
  that. This is by design, not measured: the abort didn't come back in 20 renders without it either.
- Displacement on a polygon mesh without normals is stepped, as it goes along the faces' normals; Karma smooths them.
  Give the mesh normals or subdivide it.
- Creased edges of subdivision surfaces have a thin dark line (a pixel wide, wider on instances of dense meshes seen
  close up): MoonRay shares normals between faces.
- Instanced meshes aren't tessellated adaptively: above complexity level 3 each gets at most 131072 quads, or level 3.
- Two renderers in one process: a finished frame that its host doesn't read within about 2 s is lost when the other wants
  MoonRay's driver, and renders again.
- Several renderers in one process take turns (`RndrRenderer`, `sDriverMutex`), as MoonRay has one render driver. A viewport
  gives way to final renders and previews, then starts again; a preview waits for a running final render; after a
  cancelled render the next one can wait 2 s. Tested with nested previews, two Hydra engines, and two viewers in
  Houdini's window.
- With Persistent Data: passes that are turned off go on rendering until the engine is
  freed; a moved camera loads geometry and shaders again, so that Normal and Position stay in camera space.
- Orbiting a viewport doesn't do that: Normal and Position stay in the space of its first camera.
- A frame that fails to start is black in Blender, or the previous image with Persistent Data. Blender reports why,
  and an animation stops there without writing that frame.
- World volumes hide the sky, so light portals give no light in them.
- Two-stage EXR output of `moonray.exe` writes to `/tmp` and fails: set `two_stage_output` to false.

## Windows-specific behavior and risks

- **`long` has 32 bits.** Casts of `size_t` or `time_t` storage to `long` broke reading every `.rdlb` file
  (`ValueContainerDeq.h`) and crashed checkpoint metadata (`TimeUtil.h`). Look for this first in code from upstream.
- DLL name clashes inside DCC processes. A loaded DLL with the same name wins process-wide. OIIO, OCIO, OpenVDB and
  Embree are built as `*_omr` DLLs through overlay ports (`ports/`) rather than per-port triplet settings, because
  any triplet change rebuilds every port. oneTBB is pinned to 2021.11 so our code runs on every DCC's `tbb12.dll`;
  OIDN and tbbmalloc are shared, as they're backward compatible.
- All deps and MoonRay must use the VS 2022 toolset (v143, `triplets/x64-windows.cmake`). vcpkg picks the
  newest installed Visual Studio by default.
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
  - CUDA 12.8 + OptiX 8.0 headers (`tools\optix-8.0.0`, from the OptiX SDK). `CUDA_PATH` may point at another version: presets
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
  - Nsight Systems (`nsys.exe`):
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
- **Found against Cycles (2026-12-22).**
  - A mirroring transform (negative scale) shaded meshes black: `Mesh.cc` turns `orientation`. It also made a volume's step
    size negative, which crashed (`VdbVolume.cc`, `VolumeAssignmentTable.cc`).
  - MoonRay normalizes a distant light to the irradiance pi, UsdLux and Karma to 1; a sphere light that becomes a SpotLight
    was four times too bright (a disk has a quarter of a sphere's area). Blender's Hydra export sends a sun's strength
    divided by 4 and half its angle; `objects.py` replaces both.
  - Heights that a Bump node gets from primvars are flat: only the state's own P and st are offset. So `uv_map()` takes the
    state's st when the named map is the active one, and `ND_texcoord_vector2` returns it.
  - `hdMoonray` drops `normal`, `tangent` and `bitangent` connections of `ND_normalmap`.
  - `BakeCamera` starts its rays at `bias` above the surface, by default relative to the distance from the camera: 0.9 at 300.
    It interpolates positions between texels, so less than a texel misses curved surfaces.
  - MoonRay ignored a volume shader's emission on an OpenVDB file without an emission grid, for the camera
    (`VdbVolume.cc`) and as a light (`GeometryManager.cc`). Its marching also gave dense grids too much emission, 1.3 times
    for an optical depth of 0.8 per step (`emittingLength()` in `PathIntegratorVolume.cc`). Emission can't
    follow a scalar grid: MoonRay wants an RGB one.
    Cycles pads a volume by a few voxels, where uniform emission shows and density doesn't: compare inside it.
  - Without any light the delegate adds a white dome (`setDefaultLight`), unless `moonray:noDefaultLight` is set: the
    Blender extension always sends it, as such a scene is black in Cycles.
  - Objects that are only referenced by the add-on's properties and disabled in renders aren't updated with Persistent Data.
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
  the repository root, or this class of bug hides.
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

- **Use the toolset v143 only.** vcpkg picks the newest installed Visual Studio by default.
  `triplets/x64-windows.cmake` pins v143. Pass `--overlay-triplets=triplets` to every
  `vcpkg install`, or the deps get rebuilt with the newer toolset and break the link (`__std_rotate`) and the DCC runtimes.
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
    apply unchanged. `dcc/houdini/UsdRenderers.json` names it "MoonRay" in Solaris' menus.
  - `moonray_dcc_plugins` can't be checked out on Windows (HDA names contain `::`).
    `scripts/stage_houdini.py` exports them from git objects with `_`, rebuilds them and copies `dcc/houdini` on top.
- **Line endings.** `core.autocrlf=true` is global, so the CRLF warnings on commit are noise. Scripted edits
  write LF; git normalizes.

## Debugging kit

- **cdb** (from WinDbg):
  - Break on the first C++ throw: `cdb -G -lines -c "sxe -c \"kn 30; q\" eh; g" <exe> <args>`
  - Access violation: `sxe -c "kn 12; q" av`
  - Don't pass `-g`, or the initial command never runs.
- **PDBs.** Everything links with `/DEBUG:FULL /OPT:REF /OPT:NOICF`. Keep NOICF while debugging: ICF folds
  functions and stack names lie.
- **Bisecting scene objects.** Write one-object `.rdla` files and run `moonray.exe` on each. That's how the
  material creation bug was found.
- **Image checks.** Use `oiiotool --stats` (from vcpkg OIIO tools). Houdini's `iconvert` ignores the requested
  output format for some extensions.
