macro(FoamCADLibpackChecks)
    # ==============================================================================

    if(FOAMCAD_LIBPACK_USE)

        # checking for a unique file in LibPack location to make sure the right version of the LibPack is there
        find_file(FOAMCAD_LIBPACK_CHECKFILE_CLBUNDLER MANIFEST.db PATHS ${FOAMCAD_LIBPACK_DIR} NO_DEFAULT_PATH NO_CACHE)
        find_file(FOAMCAD_LIBPACK_CHECKFILE_VERSION FOAMCAD_LIBPACK_VERSION PATHS ${FOAMCAD_LIBPACK_DIR} NO_DEFAULT_PATH NO_CACHE)

        # don't show them in the GUI
        set(FOAMCAD_LIBPACK_CHECKFILE_CLBUNDLER "${FOAMCAD_LIBPACK_CHECKFILE_CLBUNDLER}" CACHE INTERNAL "Find libpack")
        set(FOAMCAD_LIBPACK_CHECKFILE_VERSION "${FOAMCAD_LIBPACK_CHECKFILE_VERSION}" CACHE INTERNAL "Find libpack v3+")

        if (FOAMCAD_LIBPACK_CHECKFILE_CLBUNDLER)
            set(FOAMCAD_LIBPACK_VERSION "CLbundler" CACHE STRING "Displays if the libpack has been found" FORCE)
            message("Found LibPack v2 (CLBundler) via ${FOAMCAD_LIBPACK_CHECKFILE_CLBUNDLER}")
            include(cMake/UseLibPackCLbundler.cmake)
        elseif (FOAMCAD_LIBPACK_CHECKFILE_VERSION)
            file(READ ${FOAMCAD_LIBPACK_CHECKFILE_VERSION} FOAMCAD_LIBPACK_VERSION)
            set(FOAMCAD_LIBPACK_VERSION "${FOAMCAD_LIBPACK_VERSION}" CACHE STRING "Version of the LibPack, if found" FORCE)
            message("Found LibPack " ${FOAMCAD_LIBPACK_VERSION})
            include(cMake/UseLibPack3.cmake)
        else(FOAMCAD_LIBPACK_CHECKFILE_CLBUNDLER)
            set(FOAMCAD_LIBPACK_VERSION "NOTFOUND" CACHE STRING "Displays if the libpack has been found" FORCE)
            message(SEND_ERROR  "Could not find LibPack in specified location:" ${FOAMCAD_LIBPACK_DIR})
        endif(FOAMCAD_LIBPACK_CHECKFILE_CLBUNDLER)
# -------------------------------- PyCXX --------------------------------

        find_package(PyCXX REQUIRED)

# -------------------------------- Swig ----------------------------------

        find_package(SWIG)

        if(NOT SWIG_FOUND)
            message("==================================================\n"
                    "SWIG not found, don't build SWIG binding for pivy.\n"
                    "==================================================\n")
        endif(NOT SWIG_FOUND)

    endif(FOAMCAD_LIBPACK_USE)

endmacro(FoamCADLibpackChecks)
