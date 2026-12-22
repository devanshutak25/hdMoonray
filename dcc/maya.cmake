# Maya 2026 USD for hdMoonray (see CMakeLists.txt). Include from the wrapper project only.
# MayaUSD's USD 0.25.5 ships its headers (with the generated pxr.h) and import libs in devkit.zip, so no OpenUSD
# source is needed. Only the delegate's translation process loads this USD; Maya itself can run on either of
# MayaUSD's USD versions (see maya/README.md).
set(MAYA_ROOT "D:/Program Files/Maya2026" CACHE PATH "Maya install")
set(MAYAUSD_ROOT "C:/Program Files/Autodesk/MayaUSD/Maya2026/0.34.5/mayausd/USD_0.25.5" CACHE PATH
    "USD folder of the MayaUSD install (holds devkit.zip)")
if(NOT EXISTS "${MAYAUSD_ROOT}/devkit.zip")
    message(FATAL_ERROR "No devkit.zip under MAYAUSD_ROOT (${MAYAUSD_ROOT}): install MayaUSD for Maya with its devkit")
endif()
if(NOT EXISTS "${MAYA_ROOT}/include/Python311/Python/Python.h")
    message(FATAL_ERROR "Maya's Python headers not found under MAYA_ROOT (${MAYA_ROOT})")
endif()

# The devkit also carries MayaUSD's OIIO, OpenEXR, Imath, boost... Extract only what USD's headers need, so MoonRay
# headers keep resolving to the vcpkg versions MoonRay core was built with.
set(_devkit "${CMAKE_BINARY_DIR}/mayausd_devkit")
if(NOT EXISTS "${_devkit}/extracted.txt")
    file(ARCHIVE_EXTRACT INPUT "${MAYAUSD_ROOT}/devkit.zip" DESTINATION "${_devkit}"
         PATTERNS include/pxr include/tbb include/oneapi include/opensubdiv lib/usd_*.lib lib/tbb12.lib)
    file(WRITE "${_devkit}/extracted.txt" "${MAYAUSD_ROOT}")
endif()

file(STRINGS "${_devkit}/include/pxr/pxr.h" _ver REGEX "#define PXR_VERSION [0-9]+")
string(REGEX REPLACE ".*PXR_VERSION ([0-9]+).*" "\\1" PXR_VERSION "${_ver}")
# For paths.json and moonray.mod: MayaUSD names its USD folders like this (2505: 0.25.5), and all three plug-ins have
# the version of the Blender extension.
math(EXPR _minor "${PXR_VERSION} / 100")
math(EXPR _patch "${PXR_VERSION} % 100")
set(USD_VERSION "0.${_minor}.${_patch}")
set(_manifest "${HDM_ROOT}/dcc/blender/moonray_hydra/blender_manifest.toml")
set_property(DIRECTORY APPEND PROPERTY CMAKE_CONFIGURE_DEPENDS "${_manifest}")
file(STRINGS "${_manifest}" PLUGIN_VERSION REGEX "^version = ")
string(REGEX REPLACE ".*\"(.*)\".*" "\\1" PLUGIN_VERSION "${PLUGIN_VERSION}")
set(MODULE_PATH "..")  # from modules/moonray.mod

file(GLOB _pxr_libs "${_devkit}/lib/usd_*.lib")
set(_incs "${_devkit}/include" "${MAYA_ROOT}/include/Python311/Python")

foreach(_t hd usdImaging)
    add_library(${_t} INTERFACE IMPORTED GLOBAL)
    target_include_directories(${_t} INTERFACE ${_incs})
    target_link_libraries(${_t} INTERFACE ${_pxr_libs} "${_devkit}/lib/tbb12.lib" "${MAYA_ROOT}/lib/python311.lib")
    target_compile_definitions(${_t} INTERFACE NOMINMAX _USE_MATH_DEFINES)
endforeach()

# USD's TBB/OpenSubdiv headers must win over vcpkg's for the pxr types' layouts: put them first for every target.
include_directories(BEFORE "${_devkit}/include")

set(pxr_FOUND TRUE)
# Maya's Python folders don't have the layout FindPython searches: name the pieces, like MayaUSD's pxrConfig.cmake.
set(Python_EXECUTABLE "${MAYA_ROOT}/bin/mayapy.exe" CACHE FILEPATH "Maya Python")
set(Python_INCLUDE_DIR "${MAYA_ROOT}/include/Python311/Python" CACHE PATH "Maya Python headers")
set(Python_LIBRARY "${MAYA_ROOT}/lib/python311.lib" CACHE FILEPATH "Maya Python import library")
set(Python_FIND_REGISTRY NEVER)
message(STATUS "hdMoonray for Maya: USD ${PXR_VERSION}, ${MAYAUSD_ROOT}")
