macro(InitializeFoamCADBuildOptions)
    # ==============================================================================
    # =================   All the options for the build process    =================
    # ==============================================================================

    option(BUILD_FORCE_DIRECTORY "The build directory must be different to the source directory." OFF)
    option(BUILD_GUI "Build FoamCAD Gui. Otherwise you have only the command line and the Python import module." ON)
    option(FOAMCAD_USE_EXTERNAL_ZIPIOS "Use system installed zipios++ instead of the bundled." OFF)
    option(FOAMCAD_USE_EXTERNAL_KDL "Use system installed orocos-kdl instead of the bundled." OFF)
    option(FOAMCAD_USE_EXTERNAL_FMT "Use system installed fmt library if available instead of fetching the source." ON)
    option(FOAMCAD_USE_EXTERNAL_ONDSELSOLVER "Use system installed OndselSolver instead of git submodule." OFF)
    option(FOAMCAD_USE_EXTERNAL_E57FORMAT "Use system installed libE57Format instead of the bundled." OFF)
    option(FOAMCAD_USE_EXTERNAL_GTEST "Use system installed Google Test and Google Mock" OFF)
    option(FOAMCAD_USE_EXTERNAL_PYCXX "Use system installed PyCXX, located using pkgconfig" OFF)
    option(FOAMCAD_USE_FREETYPE "Builds the features using FreeType libs" ON)
    option(FOAMCAD_BUILD_DEBIAN "Prepare for a build of a Debian package" OFF)
    option(FOAMCAD_CHECK_PIVY "Check for pivy version using Python at build time" ON)
    option(FOAMCAD_PARALLEL_COMPILE_JOBS "Compilation jobs pool size to fit memory limitations.")
    option(FOAMCAD_PARALLEL_LINK_JOBS "Linkage jobs pool size to fit memory limitations.")
    option(BUILD_WITH_CONDA "Set ON if you build FoamCAD with conda" OFF)
    option(BUILD_DYNAMIC_LINK_PYTHON "If OFF extension-modules do not link against python-libraries" ON)
    option(BUILD_TRACY_FRAME_PROFILER "If ON then enables support for the Tracy frame profiler" OFF)

    option(INSTALL_TO_SITEPACKAGES "If ON the foamext root namespace (python) is installed into python's site-packages" ON)
    option(INSTALL_PREFER_SYMLINKS "If ON then fc_copy_sources macro will create symlinks instead of copying files" OFF)
    option(OCCT_CMAKE_FALLBACK "disable usage of occt-config files" OFF)
    option(FOAMCAD_USE_QT_DIALOGS "Use Qt's dialogs instead of the native one." OFF)

    # == Win32 is default behaviour use the LibPack copied in Source tree ==========
    if(MSVC)
        option(FOAMCAD_RELEASE_PDB "Create PDB files for Release version." ON)
        option(FOAMCAD_RELEASE_SEH "Enable Structured Exception Handling for Release version." ON)
        option(FOAMCAD_LIBPACK_USE "Use the LibPack to Build FoamCAD (only Win32 so far)." ON)
        option(FOAMCAD_USE_PCH "Activate precompiled headers where it's used." ON)

        if (DEFINED ENV{FOAMCAD_LIBPACK_DIR})
            set(FOAMCAD_LIBPACK_DIR $ENV{FOAMCAD_LIBPACK_DIR} CACHE PATH  "Directory of the FoamCAD LibPack")
            message(STATUS "Found libpack env variable: ${FOAMCAD_LIBPACK_DIR}")
        else()
            set(FOAMCAD_LIBPACK_DIR ${CMAKE_SOURCE_DIR} CACHE PATH  "Directory of the FoamCAD LibPack")
        endif()

        set(LIBPACK_FOUND OFF )
        if (EXISTS ${FOAMCAD_LIBPACK_DIR}/plugins/imageformats/qsvg.dll)
            set(LIBPACK_FOUND ON )
            set(COPY_LIBPACK_BIN_TO_BUILD OFF )
            # Create install commands for dependencies for INSTALL target in FoamCAD solution
            option(FOAMCAD_INSTALL_DEPEND_DIRS "Create install dependency commands for the INSTALL target found
                in the FoamCAD solution." ON)
            # Copy libpack smaller dependency folders to build folder per user request - if non-existent at destination
            if (NOT EXISTS ${CMAKE_BINARY_DIR}/bin/imageformats/qsvg.dll)
                option(FOAMCAD_COPY_DEPEND_DIRS_TO_BUILD "Copy smaller libpack dependency directories to build directory." OFF)
            endif()
            # Copy libpack 'bin' directory contents to build 'bin' per user request - only IF NOT EXISTS already
            if (NOT EXISTS ${CMAKE_BINARY_DIR}/bin/DLLs)
                set(COPY_LIBPACK_BIN_TO_BUILD ON )
                option(FOAMCAD_COPY_LIBPACK_BIN_TO_BUILD "Copy larger libpack dependency 'bin' folder to the build directory." OFF)
                # Copy only the minimum number of files to get a working application
                option(FOAMCAD_COPY_PLUGINS_BIN_TO_BUILD "Copy plugins to the build directory." OFF)
            endif()
        else()
            message(WARNING Could not locate ${FOAMCAD_LIBPACK_DIR}/plugins/imageformats/qsvg.dll)
            message("Libpack NOT found.\nIf you intend to use a Windows libpack, set the FOAMCAD_LIBPACK_DIR to the libpack directory.")
        endif()
    elseif(CMAKE_COMPILER_IS_GNUCXX OR CMAKE_COMPILER_IS_CLANGXX)
        option(FOAMCAD_WARN_ERROR "Make all warnings into errors. " OFF)
    else(MSVC)
        option(FOAMCAD_LIBPACK_USE "Use the LibPack to Build FoamCAD (only Win32 so far)." OFF)
        set(FOAMCAD_LIBPACK_DIR ""  CACHE PATH  "Directory of the FoamCAD LibPack")
    endif(MSVC)

    ChooseQtVersion()

    option(BUILD_DESIGNER_PLUGIN "Build and install the designer plugin" OFF)

    if(APPLE)
        option(FOAMCAD_CREATE_MAC_APP "Create app bundle on install" OFF)

        if(FOAMCAD_CREATE_MAC_APP)
            install(
                DIRECTORY ${CMAKE_SOURCE_DIR}/src/MacAppBundle/FoamCAD.app/
                DESTINATION ${CMAKE_INSTALL_PREFIX}/${PROJECT_NAME}.app
            )

            # It should be safe to assume we've got sed on OSX...
            install(CODE "
                execute_process(COMMAND
                    sed -i \"\" -e s/VERSION_STRING_FROM_CMAKE/${PACKAGE_VERSION}/
                    -e s/NAME_STRING_FROM_CMAKE/${PROJECT_NAME}/
                    ${CMAKE_INSTALL_PREFIX}/${PROJECT_NAME}.app/Contents/Info.plist)
                   ")

            set(CMAKE_INSTALL_PREFIX
                ${CMAKE_INSTALL_PREFIX}/${PROJECT_NAME}.app/Contents)
            set(CMAKE_INSTALL_LIBDIR ${CMAKE_INSTALL_PREFIX}/lib )
        endif(FOAMCAD_CREATE_MAC_APP)
        set(CMAKE_MACOSX_RPATH TRUE )
    endif(APPLE)

    option(BUILD_BIM "Build the FoamCAD BIM module" ON)
    option(BUILD_DRAFT "Build the FoamCAD draft module" ON)
    option(BUILD_DRAWING "Build the FoamCAD drawing module" OFF)
    option(BUILD_IMPORT "Build the FoamCAD import module" ON)
    option(BUILD_MATERIAL "Build the FoamCAD material module" ON)
    option(BUILD_MATERIAL_EXTERNAL "Build the FoamCAD material external interface module" OFF)
    option(BUILD_MESH "Build the FoamCAD mesh module" ON)
    option(BUILD_MESH_PART "Build the FoamCAD mesh part module" ON)
    option(BUILD_FLAT_MESH "Build the FoamCAD flat mesh module" ON)
    option(BUILD_PART "Build the FoamCAD part module" ON)
    option(BUILD_PART_DESIGN "Build the FoamCAD part design module" ON)
    option(BUILD_ASSEMBLY "Build the FoamCAD Assembly module" ON)
    option(BUILD_SHOW "Build the FoamCAD Show module (helper module for visibility automation)" ON)
    option(BUILD_SKETCHER "Build the FoamCAD sketcher module" ON)
    option(BUILD_FOAMCAD "Build the FoamCAD module (downstream distribution)" ON)
    option(BUILD_SPREADSHEET "Build the FoamCAD spreadsheet module" ON)
    option(BUILD_START "Build the FoamCAD start module" ON)
    option(BUILD_TEST "Build the FoamCAD test module" ON)
    option(BUILD_MEASURE "Build the FoamCAD Measure module" ON)
    option(BUILD_TECHDRAW "Build the FoamCAD Technical Drawing module" ON)
    option(BUILD_TUX "Build the FoamCAD Tux module" ON)
    option(BUILD_SURFACE "Build the FoamCAD surface module" ON)
    option(BUILD_VR "Build the FoamCAD Oculus Rift support (need Oculus SDK 4.x or higher)" OFF)
    option(ENABLE_DEVELOPER_TESTS "Build the FoamCAD unit tests suit" ON)

    if(MSVC OR APPLE)
        set(FOAMCAD_3DCONNEXION_SUPPORT "NavLib" CACHE STRING "Select version of the 3Dconnexion device integration")
        set_property(CACHE FOAMCAD_3DCONNEXION_SUPPORT PROPERTY STRINGS "None" "NavLib" "Legacy" "Both")
    else(MSVC OR APPLE)
        option(FOAMCAD_USE_3DCONNEXION_LEGACY "Enable support for 3Dconnexion devices." ON)
    endif(MSVC OR APPLE)

    if(FOAMCAD_3DCONNEXION_SUPPORT STREQUAL "NavLib")
        set(FOAMCAD_USE_3DCONNEXION_NAVLIB ON)
    elseif(FOAMCAD_3DCONNEXION_SUPPORT STREQUAL "Both")
        set(FOAMCAD_USE_3DCONNEXION_NAVLIB ON)
        set(FOAMCAD_USE_3DCONNEXION_LEGACY ON)
    elseif(FOAMCAD_3DCONNEXION_SUPPORT STREQUAL "Legacy")
        set(FOAMCAD_USE_3DCONNEXION_LEGACY ON)
    elseif(FOAMCAD_3DCONNEXION_SUPPORT STREQUAL "None")
        set(FOAMCAD_USE_3DCONNEXION_NAVLIB OFF)
        set(FOAMCAD_USE_3DCONNEXION_LEGACY OFF)
    endif()

    if(APPLE AND FOAMCAD_USE_3DCONNEXION_LEGACY)
        find_library(3DCONNEXIONCLIENT_FRAMEWORK 3DconnexionClient)
        if(NOT (IS_DIRECTORY ${3DCONNEXIONCLIENT_FRAMEWORK}))
            set(FOAMCAD_USE_3DCONNEXION_LEGACY OFF)
        endif()
    endif()

    option(FOAMCAD_USE_PCL "Build the features that use PCL libs" OFF)

    # FoamCAD does not mesh (FoamMesh does): SMESH, NETGEN and the FEM module are gone.
    # Force them off so a stale cache or command line cannot bring them back.
    set(BUILD_FEM_NETGEN OFF)
    set(FOAMCAD_USE_SMESH OFF)
    set(BUILD_SMESH OFF)

    if (BUILD_FLAT_MESH)
        set(FOAMCAD_USE_PYBIND11 ON)
    endif()

    # force build directory to be different to source directory
    if (BUILD_FORCE_DIRECTORY)
        if(${CMAKE_SOURCE_DIR} STREQUAL ${CMAKE_BINARY_DIR})
            message(FATAL_ERROR "The build directory (${CMAKE_BINARY_DIR}) must be different to the source directory (${CMAKE_SOURCE_DIR}).\n"
                                "Please choose another build directory! Or disable the option BUILD_FORCE_DIRECTORY.")
        endif()
    endif()

    if(FOAMCAD_PARALLEL_COMPILE_JOBS)
        if(CMAKE_GENERATOR MATCHES "Ninja")
            set_property(GLOBAL APPEND PROPERTY JOB_POOLS compile_job_pool=${FOAMCAD_PARALLEL_COMPILE_JOBS})
            set(CMAKE_JOB_POOL_COMPILE compile_job_pool)
        else()
            message(WARNING "Job pooling is only available with Ninja generators.")
        endif()
    endif()

    if(FOAMCAD_PARALLEL_LINK_JOBS)
        if(CMAKE_GENERATOR MATCHES "Ninja")
            set_property(GLOBAL APPEND PROPERTY JOB_POOLS link_job_pool=${FOAMCAD_PARALLEL_LINK_JOBS})
            set(CMAKE_JOB_POOL_LINK link_job_pool)
        else()
            message(WARNING "Job pooling is only available with Ninja generators.")
        endif()
    endif()
endmacro(InitializeFoamCADBuildOptions)
