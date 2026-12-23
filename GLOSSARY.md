# MoonRay for Blender, Houdini and Maya

DreamWorks' path tracer as a renderer on Windows inside three applications. The project sits between the vocabularies of MoonRay (RDL2), USD / Hydra, and each application, which often use one word for different things. This file fixes which word we use. Words shared with hdCycles mean the same there.

## Language

### Project and code

**Core**:
MoonRay itself without any Hydra code: scene, renderer, shaders and `moonray.exe`. It is built once, for all applications.

**Port**:
Our changes to the OpenMoonRay repositories, kept as the mailboxes in `patches/`. They hold the Windows support and our fixes and features.
_Avoid_: fork

**Upstream**:
DreamWorks' OpenMoonRay repositories, which the **Port** follows.

**Delegate**:
hdMoonray, the Hydra render delegate that turns USD prims into a MoonRay scene. It is built once per **Host**, against that host's USD.
_Avoid_: plugin (alone)

**Host**:
The application a render runs in: Blender, Houdini (also husk and hython) or Maya. In the extension's `host.py`, `Host` is something narrower: what one render engine has told its **Delegate**.
_Avoid_: DCC (except in paths)

**Extension**:
The Python side in Blender, `moonray_hydra`: render engine, panels, shader nodes and **Translator**.
_Avoid_: add-on, plugin

**Runtime layout**:
Where a **Host** finds the **Core**, the **Delegate** and their DLLs, written to `paths.json`. An installed and a packaged copy have different ones (`scripts/runtime_layout.py`).

### Scenes and materials

**Translator**:
The code that turns a Blender node tree into a **Material network** (`export.py`), one function for each kind of node.
_Avoid_: exporter

**Material network**:
The MoonRay shaders of one material with their connections, sent to the **Delegate** as JSON. It replaces the network that the host's own export made.
_Avoid_: node tree (that is Blender's)

**Override**:
What the **Extension** sends about one prim or setting beyond Blender's own Hydra export. The **Delegate** applies it on top of that export.
_Avoid_: material override (that is Blender's view layer option)

**Scene variable**:
A render setting of MoonRay's own, held by RDL2's `SceneVariables` object.

**Execution mode**:
How MoonRay runs a frame: scalar, vectorized, XPU (with the GPU), or auto.

**Sampler record**:
What one object does while the shutter is open: its transforms, points, instances and hair (`ObjectMotion` in `motion.py`). The motion sampler makes one per object that moves.

**Resync**:
The **Delegate** reading prims again on its own account, because something other than those prims changed.
_Avoid_: restart, refresh

### Lights

**World**:
Blender's surroundings of the scene. It becomes one light: an EnvLight, or a MeshLight dome if its colour is computed by a node tree.
_Avoid_: background

**Light linking**:
Choosing which objects a light illuminates.

**Shadow linking**:
Choosing which objects block a light.

**Category**:
Hydra's name for the objects one light or light filter is linked to. Lights name theirs, and objects list the ones they belong to.

**Light link set**:
The lights, the lights without shadow, or the light filters that one object gets: an RDL2 `LightSet`, `ShadowSet` or `LightFilterSet`. Objects with the same members share one.
_Avoid_: light group

**Light group**:
A name shared by lights and emissive materials whose light goes into an image of its own. In MoonRay it is their label.
_Avoid_: light set

### Images

**AOV**:
An image a render produces besides the beauty, whatever its source is.
_Avoid_: channel

**Render pass**:
Blender's name for an image of a view layer. The **Extension** fills each one from an **AOV**.
_Avoid_: AOV (for Blender's side)

**Render var**:
The USD prim that asks for one output image and names its source.
_Avoid_: AOV (for the prim)

**Light path expression (LPE)**:
A pattern that selects light by the path it took. It is the source of an **AOV**, not an output by itself.

**Display filter**:
A MoonRay shader that computes an image from other **AOVs** after sampling.
_Avoid_: light filter

**Checkpoint**:
A file with the samples of an unfinished frame, from which a later render can go on.

**Share**:
One machine's part of the samples of a frame that is split between machines. It is a whole image, only noisier.
_Avoid_: tile

### Testing

**Recording**:
Every setting the **Extension** sends while the Blender scripts run, saved by `tests/run.py --record`. Two recordings show what a change did.
