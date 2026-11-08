# Blender 5.2 USD for hdMoonray (see CMakeLists.txt). Include from the wrapper project only.
# Blender ships usd_ms.dll (USD 26.03, namespace pxrBlender_v26_03) but no headers or import libs. Those come from
# Blender's precompiled lib bundle at the release tag, sparse-checked-out into tools/blender_libs:
#   git clone --depth 1 --branch v5.2.3 --filter=blob:none --no-checkout \
#       https://projects.blender.org/blender/lib-windows_x64.git tools/blender_libs
#   cd tools/blender_libs; git sparse-checkout set --no-cone /usd/ /python/ /tbb/ /opensubdiv/; git checkout
set(BLENDER_LIBS "${HDM_ROOT}/tools/blender_libs" CACHE PATH "Blender lib-windows_x64 checkout (release tag)")
if(NOT EXISTS "${BLENDER_LIBS}/usd/include/pxr/pxr.h")
    message(FATAL_ERROR "Blender USD headers not found under ${BLENDER_LIBS}/usd (see dcc/blender.cmake)")
endif()

file(STRINGS "${BLENDER_LIBS}/usd/include/pxr/pxr.h" _ver REGEX "#define PXR_VERSION [0-9]+")
string(REGEX REPLACE ".*PXR_VERSION ([0-9]+).*" "\\1" PXR_VERSION "${_ver}")

set(_py_root "${BLENDER_LIBS}/python/313")
# Each lib-bundle include dir holds only its own package, so nothing here shadows the vcpkg headers MoonRay uses.
set(_incs "${BLENDER_LIBS}/usd/include" "${BLENDER_LIBS}/tbb/include" "${BLENDER_LIBS}/opensubdiv/include"
          "${_py_root}/include")

foreach(_t hd usdImaging)
    add_library(${_t} INTERFACE IMPORTED GLOBAL)
    target_include_directories(${_t} INTERFACE ${_incs})
    target_link_libraries(${_t} INTERFACE "${BLENDER_LIBS}/usd/lib/usd_ms.lib" "${BLENDER_LIBS}/tbb/lib/tbb12.lib"
                                          "${_py_root}/libs/python313.lib")
    target_compile_definitions(${_t} INTERFACE NOMINMAX _USE_MATH_DEFINES)
endforeach()

# USD's TBB/OpenSubdiv headers must win over vcpkg's for the pxr types' layouts: put them first for every target.
include_directories(BEFORE ${_incs})

set(pxr_FOUND TRUE)
set(Python_ROOT_DIR "${_py_root}" CACHE PATH "Blender Python")
set(Python_EXECUTABLE "${_py_root}/bin/python.exe" CACHE FILEPATH "Blender Python")
set(Python_FIND_REGISTRY NEVER)
message(STATUS "hdMoonray for Blender: USD ${PXR_VERSION}, ${BLENDER_LIBS}")
