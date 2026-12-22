# Builds hdMoonray (the MoonRay Hydra delegate) against one DCC's USD.
#   cd dcc; cmake --preset <houdini|blender|maya>; cmake --build --preset <houdini|blender|maya>
# MoonRay core comes from the installed win-core build (CMAKE_PREFIX_PATH); USD, Python and TBB headers come
# from the DCC, so the delegate is ABI-compatible with the host application.
cmake_minimum_required(VERSION 3.23.1)
project(hdMoonrayDcc LANGUAGES CXX C)

set(DCC "" CACHE STRING "Target DCC: houdini, blender or maya")
set_property(CACHE DCC PROPERTY STRINGS houdini blender maya)
if(NOT EXISTS "${CMAKE_CURRENT_LIST_DIR}/${DCC}.cmake")
    message(FATAL_ERROR "Set -DDCC=<houdini|blender|maya> (got '${DCC}')")
endif()

get_filename_component(HDM_ROOT "${CMAKE_CURRENT_LIST_DIR}/.." ABSOLUTE)
set(OMR_SRC "${HDM_ROOT}/src/openmoonray" CACHE PATH "OpenMoonRay superproject checkout")
list(APPEND CMAKE_MODULE_PATH "${OMR_SRC}/cmake_modules/cmake")
include(OMR_Platform)

# DCC shim: defines imported targets `hd` and `usdImaging`, PXR_VERSION, pxr_FOUND and Python hints.
include("${CMAKE_CURRENT_LIST_DIR}/${DCC}.cmake")

# MoonRay core (installed). TBB_ROOT points at the vcpkg TBB used to build it.
find_package(TBB REQUIRED)
find_package(SceneRdl2 REQUIRED)
find_package(Moonray REQUIRED)
find_package(Moonshine REQUIRED)

# Windows: in-process delegate only (Arras isn't ported); no hd_render/hd_usd2rdl (they need Boost.Python
# built against the DCC's Python).
set(HDMOONRAY_BUILD_ARRAS_DELEGATE OFF CACHE BOOL "" FORCE)
set(HDMOONRAY_BUILD_CMD OFF CACHE BOOL "" FORCE)
set(HDMOONRAY_FIND_VULKAN OFF CACHE BOOL "" FORCE)

add_subdirectory("${OMR_SRC}/moonray/hydra/hdMoonray" hdMoonray)

get_filename_component(MOONRAY_CORE "${Moonray_DIR}/../../.." ABSOLUTE)
if(DCC STREQUAL "houdini")
    # Houdini package file with this build's absolute runtime paths.
    configure_file(houdini_package/moonray.json.in "${CMAKE_BINARY_DIR}/moonray.json" @ONLY)
    install(FILES "${CMAKE_BINARY_DIR}/moonray.json" DESTINATION packages)
elseif(DCC STREQUAL "blender")
    # Blender extension folder, plus this build's absolute runtime paths for it to load MoonRay from.
    configure_file(blender/paths.json.in "${CMAKE_BINARY_DIR}/paths.json" @ONLY)
    install(DIRECTORY blender/moonray_hydra DESTINATION addon)
    install(FILES "${CMAKE_BINARY_DIR}/paths.json" DESTINATION addon/moonray_hydra)
elseif(DCC STREQUAL "maya")
    # Maya module: its file (add install/maya/modules to MAYA_MODULE_PATH), the plug-in, and this build's absolute
    # runtime paths for the render processes.
    configure_file(maya/moonray.mod.in "${CMAKE_BINARY_DIR}/moonray.mod" @ONLY)
    configure_file(maya/paths.json.in "${CMAKE_BINARY_DIR}/paths.json" @ONLY)
    install(FILES "${CMAKE_BINARY_DIR}/moonray.mod" DESTINATION modules)
    install(DIRECTORY maya/plug-ins maya/scripts maya/renderDesc DESTINATION . PATTERN __pycache__ EXCLUDE)
    install(FILES "${CMAKE_BINARY_DIR}/paths.json" DESTINATION scripts)
endif()
