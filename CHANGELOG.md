# Changelog

## 1.0.0

Changes since 0.2.1. There is now a zip for each of Blender 5.3, Houdini 22.0 and Maya 2026.

### All plug-ins

- The zips are self-contained and include the licences of everything in them, NVIDIA's too.
  `SHA256SUMS.txt` has their checksums.
- They need Windows 11 and a processor with AVX2. Blender and Maya refuse to load MoonRay without it, with a message.
- Scenes and textures load and save in folders with accents or other scripts in their names.

### Blender

- When a frame can't render, Blender says why. An animation stops there instead of writing black frames.
- Materials are closer to Cycles: maths nodes, muted nodes, coat tint, metals without specular, world-space displacement.
- The Diffuse and Glossy influence of a light takes any value, not only 0 and 1, and is in the Light panel. Cycles
  ignores both.
- Material Preview shading works with MoonRay as the render engine.
- Fog with a textured anisotropy stays, with a warning, instead of disappearing.

### Houdini

- New LOPs. MoonRay Render Settings makes the settings, the image file and its AOVs in one node. MoonRay Light Filter
  puts barn doors, gobos, blockers, decay and more on lights. MoonRay (Setup) in the Tab menu adds the render settings
  with a USD Render ROP.
- The MoonRay tabs of Solaris' own LOPs are reorganised, without the parameters that did nothing: render settings,
  lights, geometry and AOVs. Cameras have one too: panorama, fisheye, bokeh, stereo.
- Adaptive sampling works in the viewport's options. A Denoiser menu there and in the render settings: OpenImageDenoise
  or OptiX.
- The Tab menu of a Material Library has a MoonRay Material Builder and MoonRay's materials. The library's default Tab
  Menu Mask hid them.
- MoonRay's shader nodes have folders, readable names, help and slider ranges. Nodes made from the Tab menu start with
  better values; saved scenes and nodes made by scripts keep theirs.
- Scenes with MoonRay shader nodes load without the error "Bad node type found: suboutput".
- Geometry lights give light, and light filters work.
- Volumes render straight from SOPs, from `.bgeo` files and from VDB sequences, with emission.
- Volumes render with Karma's pyro and volume materials, including fire, and so does the Karma Fog Box. Fire edges are
  smooth.
- With MoonRay's own volume shaders, `primvars:moonray:density_grid` and `moonray:emission_grid` name fields other than
  density and emission. VdbVolume no longer glows without an emission field, and negative density no longer crashes.
- The viewport leaves the checkpoints and deep files of final renders alone. The interface no longer waits for a frame that
  is stopping.
- Cryptomatte by object, material or asset, with the names in the file. Deep images.
- Light links work for single instances. The diffuse and specular multipliers of lights work.
- Periodic, pinned and Catmull-Rom curves have the right shape. More types of primvars reach the shaders.
- The camera's exposure works, and the render settings can turn depth of field off.
- Render vars keep the format they ask for: integers, half floats, 8 bits.
- Geometry subsets can be animated, and hiding an instancer hides its instances.
- Dome lights show as background with Visible in Camera (light) or Lights Visible in Camera (render settings).
- husk exits fast after a render, as with Karma. That should avoid the exit code 0xC0000409 it sometimes ended with after
  writing its image, but the crash was too rare to prove it.
- The viewport is tested by a script in Houdini's real window.
- Renders longer than the snapshot interval (5 minutes) no longer start again from zero. A frame that fails stops husk
  with an error.

### Maya

- New passes: diffuse, glossy, transmission, emission and environment, light groups, and Cryptomatte by object or
  material.
- New: denoising, adaptive sampling and render regions.
- Arnold's image node and mesh light render.
- Particle instancers, sphere particles and smooth NURBS curves render. Unsupported objects are left out with a warning.
- The Render View, Render Sequence and Batch Render are tested in Maya's window.
- The module works from folders with accents.
- What MoonRay reports shows in the Script Editor. Rendering ends with Maya, even if Maya is killed.

### Known limits

- One Cryptomatte type per render.
- husk adds a light at the camera when it finds none in the scene, and may overlook geometry lights: use
  `--headlight none`.
- Linear curves look flat, and brighter than in Karma.
- Houdini: ramps use at most 10 points. MoonRay's display filter nodes have no effect and are not in the Tab menu.
  Spheres look faceted in the viewport.
- Houdini: motion blur in the viewport needs time samples, as with Karma: files with samples blur; for LOP or SOP
  animation add a Motion Blur LOP and set its Camera Prim, or have a Render Settings LOP before it.
- Houdini's volumes: noise nodes in Karma's volume shaders count as 1, with a warning. Fire is brighter than in Karma, or
  darker in very dense smoke. No motion blur.
- Houdini: objects without a material are about twice as bright as in Karma.
- Houdini's interface may stutter while the viewport renders: MoonRay uses every logical processor but one.
- Blender: rendered viewports take turns, and have no motion blur.
- Maya: no IPR. A region render is black outside the region.
- More: [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md#known-limitations).
