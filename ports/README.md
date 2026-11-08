# vcpkg overlay ports

Copies of the ports pinned by `vcpkg.json`'s baseline. They are changed only to give their DLLs distinct names:
`OpenImageIO_omr.dll`, `OpenImageIO_Util_omr.dll`, `OpenColorIO_omr_2_5.dll`, `openvdb_omr.dll` and `embree4_omr.dll`.

Why: Blender 5.2 loads its own `openimageio.dll` (3.1), `opencolorio_2_5.dll` (2.5.0), `openvdb.dll` (13) and
`embree4.dll` (built with curve/sphere backface culling) into the process. When a DLL with the same name is already
loaded, Windows uses it for every later import of that name.

- OIIO and OpenVDB use versioned namespaces, so our imports would fail to resolve.
- OCIO 2.5.0 vs our 2.5.1 resolved but corrupted the heap once OIIO loaded the built-in ACES config. The crash went
  away with the rename.
- Embree would load but behave differently from upstream MoonRay.

Pass `--overlay-ports=D:\hdMoonray\ports` to every `vcpkg install`.

The embree port also sets `EMBREE_IGNORE_INVALID_RAYS=ON`, as upstream MoonRay does (`building/Rocky9`). Ray masks
come from the `ray-mask` feature in `vcpkg.json`.

To refresh after a baseline bump, run `git -c core.autocrlf=false archive <git-tree> | tar -x -C ports/<port>`. Take
the git-tree from `versions/<x>-/<port>.json`. Then re-add the lines marked `hdMoonray:` in `portfile.cmake`.
`ports/.gitattributes` keeps the patch files byte-exact.
