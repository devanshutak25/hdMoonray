# Houdini 22 USD for hdMoonray (see CMakeLists.txt). Include from the wrapper project only.
set(HOUDINI_ROOT "C:/Program Files/Side Effects Software/Houdini 22.0.429" CACHE PATH "Houdini install")
set(_tk "${HOUDINI_ROOT}/toolkit/include")
if(NOT EXISTS "${_tk}/pxr/pxr.h")
    message(FATAL_ERROR "Houdini toolkit headers not found under ${HOUDINI_ROOT}")
endif()

# toolkit/include also carries Houdini's OIIO, OpenVDB, OCIO, Imath... Expose only what USD's headers need,
# so MoonRay headers keep resolving to the vcpkg versions MoonRay core was built with.
set(_stage "${CMAKE_BINARY_DIR}/dcc_include")
file(MAKE_DIRECTORY "${_stage}")
foreach(_d pxr tbb oneapi opensubdiv)
    if(EXISTS "${_tk}/${_d}")
        omr_link_dir("${_tk}/${_d}" "${_stage}/${_d}")
    endif()
endforeach()

file(STRINGS "${_tk}/pxr/pxr.h" _ver REGEX "#define PXR_VERSION [0-9]+")
string(REGEX REPLACE ".*PXR_VERSION ([0-9]+).*" "\\1" PXR_VERSION "${_ver}")

file(GLOB _pxr_libs "${HOUDINI_ROOT}/custom/houdini/dsolib/libpxr_*.lib")
set(_py_root "${HOUDINI_ROOT}/python313")

foreach(_t hd usdImaging)
    add_library(${_t} INTERFACE IMPORTED GLOBAL)
    target_include_directories(${_t} INTERFACE "${_stage}" "${_py_root}/include")
    target_link_libraries(${_t} INTERFACE ${_pxr_libs} "${HOUDINI_ROOT}/custom/houdini/dsolib/tbb12.lib"
                                          "${_py_root}/libs/python313.lib")
    # Houdini's USD is built with Python support; NOMINMAX/_USE_MATH_DEFINES match its headers' expectations.
    target_compile_definitions(${_t} INTERFACE NOMINMAX _USE_MATH_DEFINES)
endforeach()

# USD's TBB headers must win over vcpkg's for the pxr types' layouts: put them first for every target.
include_directories(BEFORE "${_stage}")

set(pxr_FOUND TRUE)
set(Python_ROOT_DIR "${_py_root}" CACHE PATH "Houdini Python")
set(Python_FIND_REGISTRY NEVER)
message(STATUS "hdMoonray for Houdini: USD ${PXR_VERSION}, ${HOUDINI_ROOT}")
