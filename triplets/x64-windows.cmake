# Overlay of vcpkg's x64-windows triplet.
# Pin the VS 2022 toolset (v143): Houdini 22, Maya 2026 and Blender 5.2 ship VS 2022-era MSVC runtimes, and
# MoonRay itself builds with v143. Without this, vcpkg picks the newest installed VS (18), whose static libs
# reference STL symbols (__std_rotate) the v143 runtime lacks.
set(VCPKG_TARGET_ARCHITECTURE x64)
set(VCPKG_CRT_LINKAGE dynamic)
set(VCPKG_LIBRARY_LINKAGE dynamic)
set(VCPKG_PLATFORM_TOOLSET v143)
# Only Release is built downstream.
set(VCPKG_BUILD_TYPE release)
