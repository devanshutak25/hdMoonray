# Changelog

## 1.0.0

Changes since 0.2.1. There is now a zip for each of Blender 5.3, Houdini 22.0 and Maya 2026.

### All plug-ins

- The zips are self-contained and include the licences of everything in them.
- Scenes and textures load and save in folders with accents or other scripts in their names.

### Blender

- When a frame can't render, Blender says why. An animation stops there instead of writing black frames.
- Materials are closer to Cycles: maths nodes, muted nodes, coat tint, metals without specular, world-space displacement.
- The Diffuse and Glossy influence of a light takes any value, not only 0 and 1, and is in the Light panel. Cycles
  ignores both.
- Fog with a textured anisotropy stays, with a warning, instead of disappearing.

### Houdini

- Geometry lights give light, and light filters work.
- Volumes render straight from SOPs, from `.bgeo` files and from VDB sequences, with emission.
- Cryptomatte by object, material or asset, with the names in the file. Deep images.
- Light links work for single instances. The diffuse and specular multipliers of lights work.
- Periodic, pinned and Catmull-Rom curves have the right shape. More types of primvars reach the shaders.
- The camera's exposure works, and the render settings can turn depth of field off.
- Render vars keep the format they ask for: integers, half floats, 8 bits.
- Geometry subsets can be animated, and hiding an instancer hides its instances.
- Renders longer than the snapshot interval (5 minutes) no longer start again from zero. A frame that fails stops husk
  with an error.

### Maya

- New passes: diffuse, glossy, transmission, emission and environment, light groups, and Cryptomatte by object or
  material.
- New: denoising, adaptive sampling and render regions.
- Arnold's image node and mesh light render.
- What MoonRay reports shows in the Script Editor. Rendering ends with Maya, even if Maya is killed.

### Known limits

- One Cryptomatte type per render.
- husk sometimes ends with exit code 0xC0000409 after it has written its image. The image is fine.
- husk adds a light at the camera when it finds none in the scene, and may overlook geometry lights: use
  `--headlight none`.
- Linear curves look flat, and brighter than in Karma.
- Houdini's viewport and Maya's Render View have not been tried by hand.
- More: [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md#known-limitations).
