# MoonRay for Blender: features

Compared with [hcycles](https://github.com/devanshutak25/hcycles) (Cycles for Houdini). "Tested" means a render checks
it (`tests/blender_*.py`).

| Area | State | Where |
|---|---|---|
| Final, viewport and preview renders; CPU (vectorized, scalar) and GPU (XPU) | Tested | Render > Performance |
| Denoising: OpenImageDenoise, OptiX; render and viewport | Tested | Render > Denoising |
| Viewport samples apart from the render's | Built, not tested | Render > Performance |
| Blender shader nodes, 113 MoonRay nodes, displacement, bump | Tested, with approximations (printed on the console) | Shader editor |
| Color attributes, named attributes, extra UV maps, object properties, Object Info | Tested | Attribute, Color Attribute, UV Map nodes |
| Subdivision while rendering, with creases | Tested; Adaptive Error not tested | Object > MoonRay Geometry |
| Curves as ribbons or tubes | Tested | Object > MoonRay Geometry |
| Ray visibility per object and light | Camera tested | Object > Ray Visibility |
| Light and shadow linking, lights without shadow | Tested | Object > Shading |
| Light filters: gobo, barn doors, blocker, decay, color by distance, intensity | Tested | Light > Light Filters |
| Light textures, spread, two-sided, shadow distances | Built, not tested | Light |
| Motion blur: object, deformation, camera | Tested | Render > Motion Blur |
| Motion blur: lights, curves | Built, not tested | Render > Motion Blur |
| Passes, LPE/material/primvar AOVs with presets, Cryptomatte, light groups, one group per light | Tested | View Layer |
| Baking: combined, emission, normal (combined, emission and normal tested), diffuse color, position | Active image node | Render > Bake |
| Deep EXR, RDLA export | Tested | Render > Extra Files |
| Material override (clay renders) | Tested | View Layer > Override |
| Reload textures | Built, not tested | Render > Performance |

## What hcycles has and this doesn't

- **MoonRay has no equivalent:** shadow catcher, holdout, per-light bounce limits, fractional diffuse/specular light
  influence (0 works), OSL, path guiding, DLSS, shadow colors.
- **Blender's Hydra export doesn't send it:** point clouds, per-instance attributes.
- **Not done:** motion blur of instances, particle hair and volumes, and in the viewport; physical sky other than
  Preetham; world volumes; baking from selected to active, ambient occlusion and tangent-space normals; resuming a
  stopped render; choosing GPU devices; stopping farm renders on missing textures.
