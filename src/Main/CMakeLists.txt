# SPDX-License-Identifier: LGPL-2.1-or-later

# Windows file properties (Details tab, Task Manager) and the embedded icon.
# FoamCAD builds carry the FoamCAD identity; LegalCopyright and the in-app
# CopyrightInfo keep the upstream attribution the LGPL requires.
if(BUILD_FOAMCAD)
    set(MAIN_PRODUCT_NAME "FoamCAD")
    set(MAIN_COMPANY_NAME "FoamCAD contributors")
    set(MAIN_LEGAL_COPYRIGHT "Based on FreeCAD, (C) FreeCAD contributors, LGPL-2.1-or-later")
    set(MAIN_EXE_FILENAME "FoamCAD.exe")
    set(MAIN_CMD_FILENAME "FoamCADCmd.exe")
    set(MAIN_ICON_SOURCE "${CMAKE_SOURCE_DIR}/src/Mod/FoamCAD/Resources/branding/foamcad.ico")
else()
    set(MAIN_PRODUCT_NAME "${PROJECT_NAME}")
    set(MAIN_COMPANY_NAME "${PROJECT_NAME} Team")
    set(MAIN_LEGAL_COPYRIGHT "Copyright (C) 2022")
    set(MAIN_EXE_FILENAME "FoamCAD.exe")
    set(MAIN_CMD_FILENAME "FoamCADCmd.exe")
    set(MAIN_ICON_SOURCE "${CMAKE_CURRENT_SOURCE_DIR}/icon.ico")
endif()

configure_file(foamcad.rc.cmake ${CMAKE_CURRENT_BINARY_DIR}/foamcad.rc)
configure_file(foamcadCmd.rc.cmake ${CMAKE_CURRENT_BINARY_DIR}/foamcadCmd.rc)
configure_file(${MAIN_ICON_SOURCE} ${CMAKE_CURRENT_BINARY_DIR}/icon.ico COPYONLY)

######################## FoamCADMain ########################
if(BUILD_GUI)

    SET(FoamCAD_SRCS
        ${CMAKE_CURRENT_BINARY_DIR}/foamcad.rc
        icon.ico
        MainGui.cpp
    )
    if(WIN32)
        # The segment heap returns freed memory to the OS; the default NT heap
        # kept about 30 MB committed per closed 2000-part document.
        list(APPEND FoamCAD_SRCS segmentheap.manifest)
        # FoamCAD (BUG-224): long paths where Windows allows them.
        list(APPEND FoamCAD_SRCS longpathaware.manifest)
    endif()

    SET(FoamCAD_LIBS
        FoamCADGui
    )

    if(NOT BUILD_DYNAMIC_LINK_PYTHON)
        # executables have to be linked against python libraries,
        # because extension modules are not.
        list(APPEND FoamCAD_LIBS
            ${Python3_LIBRARIES}
        )
    endif(NOT BUILD_DYNAMIC_LINK_PYTHON)

    add_executable(FoamCADMain WIN32 ${FoamCAD_SRCS})
    target_link_libraries(FoamCADMain ${FoamCAD_LIBS})
    if (FOAMCAD_WARN_ERROR)
        target_compile_warn_error(FoamCADMain)
    endif()

    if(BUILD_FOAMCAD)
        # Keep the product identity reproducible in a clean build. Renaming a
        # developer copy after linking is insufficient for launch discovery.
        SET_BIN_DIR(FoamCADMain FoamCAD)
    else()
        SET_BIN_DIR(FoamCADMain FoamCAD)
    endif()

    if(WIN32)
        INSTALL(TARGETS FoamCADMain
            RUNTIME DESTINATION ${CMAKE_INSTALL_BINDIR}
            LIBRARY DESTINATION ${CMAKE_INSTALL_LIBDIR}
        )
    elseif(APPLE AND NOT BUILD_WITH_CONDA)
        INSTALL(TARGETS FoamCADMain
        RUNTIME DESTINATION MacOS
            LIBRARY DESTINATION ${CMAKE_INSTALL_LIBDIR}
        )
    else()
        INSTALL(TARGETS FoamCADMain
            RUNTIME DESTINATION ${CMAKE_INSTALL_BINDIR}
        )
    endif()
endif(BUILD_GUI)
######################## FoamCADMainCmd ########################

SET(FoamCADMainCmd_SRCS
    ${CMAKE_CURRENT_BINARY_DIR}/foamcadCmd.rc
    icon.ico
    MainCmd.cpp
)

if(WIN32)
    # FoamCAD (BUG-1484/1675): the headless runner and the pool workers keep the freed pages of a closed
    # document committed under the default NT heap (+2.24 MiB/cycle on the airliner, live heap flat);
    # the segment heap, already used by FoamCAD.exe, returns them to the OS.
    list(APPEND FoamCADMainCmd_SRCS segmentheap.manifest)
    # FoamCAD (BUG-224): long paths where Windows allows them.
    list(APPEND FoamCADMainCmd_SRCS longpathaware.manifest)
endif()

add_executable(FoamCADMainCmd ${FoamCADMainCmd_SRCS})

SET(FoamCADMainCmd_LIBS
    FoamCADApp
    ${QtCore_LIBRARIES}
    ${QtXml_LIBRARIES}
)

if(NOT BUILD_DYNAMIC_LINK_PYTHON)
    # executables have to be linked against python libraries,
    # because extension modules are not.
    list(APPEND FoamCADMainCmd_LIBS
        ${Python3_LIBRARIES}
    )
endif(NOT BUILD_DYNAMIC_LINK_PYTHON)

target_link_libraries(FoamCADMainCmd
    ${FoamCADMainCmd_LIBS}
)
if (FOAMCAD_WARN_ERROR)
    target_compile_warn_error(FoamCADMainCmd)
endif()

SET_BIN_DIR(FoamCADMainCmd FoamCADCmd)

if(WIN32)
    INSTALL(TARGETS FoamCADMainCmd
        RUNTIME DESTINATION ${CMAKE_INSTALL_BINDIR}
        LIBRARY DESTINATION ${CMAKE_INSTALL_LIBDIR}
    )
elseif(APPLE AND NOT BUILD_WITH_CONDA)
    INSTALL(TARGETS FoamCADMainCmd
        RUNTIME DESTINATION MacOS
        LIBRARY DESTINATION ${CMAKE_INSTALL_LIBDIR}
    )
else()
    INSTALL(TARGETS FoamCADMainCmd
        RUNTIME DESTINATION ${CMAKE_INSTALL_BINDIR}
    )
endif()

######################## FoamCADMainPy ########################

SET(FoamCADMainPy_SRCS
    MainPy.cpp
)

add_library(FoamCADMainPy SHARED ${FoamCADMainPy_SRCS})

target_link_libraries(FoamCADMainPy FoamCADApp)
if (FOAMCAD_WARN_ERROR)
    target_compile_warn_error(FoamCADMainPy)
endif()

SET_BIN_DIR(FoamCADMainPy FoamApp)
SET_PYTHON_PREFIX_SUFFIX(FoamCADMainPy)

if(WIN32)
    INSTALL(TARGETS FoamCADMainPy
        RUNTIME DESTINATION ${CMAKE_INSTALL_BINDIR}
        LIBRARY DESTINATION ${CMAKE_INSTALL_LIBDIR}
    )
else(WIN32)
    INSTALL(TARGETS FoamCADMainPy
        LIBRARY DESTINATION ${CMAKE_INSTALL_LIBDIR}
    )
endif(WIN32)

######################## FoamCADGuiPy ########################
if(BUILD_GUI)

    SET(FoamCADGuiPy_SRCS
        FoamCADGuiPy.cpp
    )

    add_library(FoamCADGuiPy SHARED ${FoamCADGuiPy_SRCS})

    target_link_libraries(FoamCADGuiPy FoamCADGui)
    if (FOAMCAD_WARN_ERROR)
        target_compile_warn_error(FoamCADGuiPy)
    endif()

    SET_BIN_DIR(FoamCADGuiPy FoamGui)
    SET_PYTHON_PREFIX_SUFFIX(FoamCADGuiPy)
    if(WIN32)
        # Name clash with target "FoamCADGui"
        # Must be called "FoamCADGuiPy_d" and "FoamCADGuiPy" to work so override default
        set_target_properties(FoamCADGuiPy PROPERTIES PDB_NAME_DEBUG "FoamCADGuiPy_d")
        set_target_properties(FoamCADGuiPy PROPERTIES PDB_NAME_RELEASE "FoamCADGuiPy")
    endif(WIN32)

    if(WIN32)
        INSTALL(TARGETS FoamCADGuiPy
            RUNTIME DESTINATION ${CMAKE_INSTALL_BINDIR}
            LIBRARY DESTINATION ${CMAKE_INSTALL_LIBDIR}
        )
    else(WIN32)
        INSTALL(TARGETS FoamCADGuiPy
            LIBRARY DESTINATION ${CMAKE_INSTALL_LIBDIR}
        )
    endif(WIN32)
endif(BUILD_GUI)

######################## runtime OpenSSL beside the executables ########################
# FoamCAD (BUG-4450). FoamCADGui.dll links Qt6Network.dll, which imports libcrypto-3-x64.dll when the process
# starts, through the standard DLL search: the exe folder, System32, Windows, the working folder, then PATH. A
# libcrypto-3-x64.dll in System32 (another product's OpenSSL 3.1.1 on ERE-3) or in the working folder won over the
# runtime's, and _hashlib.pyd later bound to that module by name: 0xc0000139, hashlib without OpenSSL. The exe
# folder is searched first by both the start-up search and Python's extension loader, so the runtime's own OpenSSL
# DLLs are staged beside FoamCAD.exe / FoamCADCmd.exe (the package already puts them there). Copied on every build
# so they follow the runtime, never a stale copy.
if(WIN32)
    get_filename_component(_foamcad_python_root "${Python3_EXECUTABLE}" DIRECTORY)
    set(_foamcad_openssl_dirs "${_foamcad_python_root}/Library/bin")
    foreach(_prefix ${CMAKE_PREFIX_PATH})
        list(APPEND _foamcad_openssl_dirs "${_prefix}/bin")
    endforeach()
    set(_foamcad_openssl_files)
    foreach(_dir ${_foamcad_openssl_dirs})
        if(NOT _foamcad_openssl_files
           AND EXISTS "${_dir}/libcrypto-3-x64.dll" AND EXISTS "${_dir}/libssl-3-x64.dll")
            set(_foamcad_openssl_files "${_dir}/libcrypto-3-x64.dll" "${_dir}/libssl-3-x64.dll")
        endif()
    endforeach()
    if(_foamcad_openssl_files)
        add_custom_target(FoamCADRuntimeOpenSSL ALL
            COMMAND ${CMAKE_COMMAND} -E make_directory "${CMAKE_BINARY_DIR}/bin"
            COMMAND ${CMAKE_COMMAND} -E copy_if_different ${_foamcad_openssl_files} "${CMAKE_BINARY_DIR}/bin"
            COMMENT "Staging the runtime's OpenSSL DLLs beside the executables (BUG-4450)"
            VERBATIM
        )
        add_dependencies(FoamCADMainCmd FoamCADRuntimeOpenSSL)
        if(BUILD_GUI)
            add_dependencies(FoamCADMain FoamCADRuntimeOpenSSL)
        endif()
    else()
        message(WARNING "BUG-4450: the runtime's libcrypto-3-x64.dll/libssl-3-x64.dll were not found in "
                        "${_foamcad_openssl_dirs}; a foreign OpenSSL in System32 can break hashlib in the GUI")
    endif()
endif(WIN32)
