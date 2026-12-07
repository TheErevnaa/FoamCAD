# SPDX-License-Identifier: LGPL-2.1-or-later

project(MyPlugin)
cmake_minimum_required(VERSION 3.5)

# Qt5
find_package(Qt5Widgets REQUIRED)
find_package(Qt5Gui REQUIRED)

# Boost
find_package(Boost COMPONENTS signals REQUIRED)

# Coin3d
#find_package(Coin3D REQUIRED)

# Python
find_package(PythonInterp REQUIRED)
set(Python_ADDITIONAL_VERSIONS ${Python3_VERSION_MAJOR}.${Python3_VERSION_MINOR})
IF (NOT DEFINED Python3_VERSION)
    find_package(PythonLibs REQUIRED)
ELSE (NOT DEFINED Python3_VERSION)
    find_package(PythonLibs ${Python3_VERSION} EXACT)
ENDIF(NOT DEFINED Python3_VERSION)

# FoamCAD
set(FOAMCAD_SRC_DIR ${CMAKE_SOURCE_DIR}/../../../.. CACHE PATH  "FoamCAD sources")
set(FOAMCAD_BIN_DIR ${CMAKE_SOURCE_DIR}/../../../.. CACHE PATH  "FoamCAD binaries")
set(FOAMCAD_LIBPACK_DIR ${CMAKE_SOURCE_DIR} CACHE PATH  "Directory of the FoamCAD LibPack")

# -----------------------------------------------------------------------------

add_definitions(-DBOOST_ALL_DYN_LINK)

include_directories(
    ${FOAMCAD_SRC_DIR}
)

include_directories(
    SYSTEM
    ${Boost_INCLUDE_DIRS}
    #${COIN3D_INCLUDE_DIRS}
    ${PYCXX_INCLUDE_DIR}
    ${Python3_INCLUDE_DIRS}
    ${Qt5Core_INCLUDE_DIRS}
    ${Qt5Gui_INCLUDE_DIRS}
    ${Qt5Widgets_INCLUDE_DIRS}
    "${FOAMCAD_LIBPACK_DIR}/include"
)

link_directories(${FOAMCAD_LIBPACK_DIR}/lib)
link_directories(${FOAMCAD_BIN_DIR})

# -----------------------------------------------------------------------------

set(MyPlugin_SRCS
    main.cpp
)

set(MyPlugin_LIBS
    ${Boost_LIBRARIES}
    #${COIN3D_LIBRARIES}
    ${Python3_LIBRARIES}
    ${Qt5Core_LIBRARIES}
    ${Qt5Gui_LIBRARIES}
    ${Qt5Widgets_LIBRARIES}
)

add_executable(MyPlugin WIN32 ${MyPlugin_SRCS})
target_link_libraries(MyPlugin ${MyPlugin_LIBS})

# -----------------------------------------------------------------------------

set(FoamCADPlugin_SRCS
    plugin.cpp
)

set(FoamCADPlugin_LIBS
    ${Boost_LIBRARIES}
    #${COIN3D_LIBRARIES}
    ${Python3_LIBRARIES}
    ${Qt5Core_LIBRARIES}
    ${Qt5Gui_LIBRARIES}
    ${Qt5Widgets_LIBRARIES}
)

if (MSVC)
    set(FoamCADPlugin_LIBS
        ${FoamCADPlugin_LIBS}
        debug FoamCADApp_d
        debug FoamCADBase_d
        debug FoamCADGui_d
        #debug Mesh_d
        optimized FoamCADApp
        optimized FoamCADBase
        optimized FoamCADGui
        #optimized Mesh
    )
else()
    set(FoamCADPlugin_LIBS
        ${FoamCADPlugin_LIBS}
        FoamCADApp
        FoamCADBase
        FoamCADGui
        #Mesh
    )
endif()

add_library(FoamCADPlugin SHARED ${FoamCADPlugin_SRCS})
target_link_libraries(FoamCADPlugin ${FoamCADPlugin_LIBS})

if (MSVC)
    target_compile_options(FoamCADPlugin PRIVATE /wd4251)
endif()
