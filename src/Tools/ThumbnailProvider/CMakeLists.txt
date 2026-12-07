# SPDX-License-Identifier: LGPL-2.1-or-later

# Built with the main tree on Windows (src/CMakeLists.txt); the Explorer thumbnail handler for .foamcad (BUG-4568).

add_definitions(-D_UNICODE -D_CRT_SECURE_NO_WARNINGS)

#=================================================
#                  zlib
#=================================================

find_package(ZLIB REQUIRED)

#=================================================
#                  FCStdThumbnail
#=================================================


include_directories(
    .
    ../../        # App/FoamCadContentKeys.h
    ../../3rdParty
)

include_directories(
    SYSTEM
    ${ZLIB_INCLUDE_DIR}
)

# Explorer loads the handler from bin\ alone, so zlib links statically when the static library exists.
find_library(ZLIB_STATIC_LIBRARY NAMES zlibstatic zlibstat)
if(ZLIB_STATIC_LIBRARY)
    set(THUMBS_ZLIB ${ZLIB_STATIC_LIBRARY})
else()
    set(THUMBS_ZLIB ${ZLIB_LIBRARIES})
endif()

set(THUMBS_LIBS
    Shlwapi.lib
    bcrypt.lib
    ${THUMBS_ZLIB}
)

set(zipios_DIR ../../3rdParty)
SET(zipios_SRCS
    ${zipios_DIR}/zipios++/backbuffer.h
    #${zipios_DIR}/zipios++/basicentry.cpp
    #${zipios_DIR}/zipios++/basicentry.h
    ${zipios_DIR}/zipios++/collcoll.cpp
    ${zipios_DIR}/zipios++/collcoll.h
    ${zipios_DIR}/zipios++/deflateoutputstreambuf.cpp
    ${zipios_DIR}/zipios++/deflateoutputstreambuf.h
    #${zipios_DIR}/zipios++/dircoll.cpp
    #${zipios_DIR}/zipios++/dircoll.h
    #${zipios_DIR}/zipios++/directory.cpp
    #${zipios_DIR}/zipios++/directory.h
    ${zipios_DIR}/zipios++/fcoll.cpp
    ${zipios_DIR}/zipios++/fcoll.h
    ${zipios_DIR}/zipios++/fcollexceptions.cpp
    ${zipios_DIR}/zipios++/fcollexceptions.h
    ${zipios_DIR}/zipios++/fileentry.cpp
    ${zipios_DIR}/zipios++/fileentry.h
    ${zipios_DIR}/zipios++/filepath.cpp
    ${zipios_DIR}/zipios++/filepath.h
    ${zipios_DIR}/zipios++/filterinputstreambuf.cpp
    ${zipios_DIR}/zipios++/filterinputstreambuf.h
    ${zipios_DIR}/zipios++/filteroutputstreambuf.cpp
    ${zipios_DIR}/zipios++/filteroutputstreambuf.h
    ${zipios_DIR}/zipios++/gzipoutputstream.cpp
    ${zipios_DIR}/zipios++/gzipoutputstream.h
    ${zipios_DIR}/zipios++/gzipoutputstreambuf.cpp
    ${zipios_DIR}/zipios++/gzipoutputstreambuf.h
    ${zipios_DIR}/zipios++/inflateinputstreambuf.cpp
    ${zipios_DIR}/zipios++/inflateinputstreambuf.h
    ${zipios_DIR}/zipios++/meta-iostreams.h
    ${zipios_DIR}/zipios++/outputstringstream.h
    ${zipios_DIR}/zipios++/simplesmartptr.h
    ${zipios_DIR}/zipios++/virtualseeker.h
    ${zipios_DIR}/zipios++/zipfile.cpp
    ${zipios_DIR}/zipios++/zipfile.h
    ${zipios_DIR}/zipios++/ziphead.cpp
    ${zipios_DIR}/zipios++/ziphead.h
    ${zipios_DIR}/zipios++/zipheadio.cpp
    ${zipios_DIR}/zipios++/zipheadio.h
    ${zipios_DIR}/zipios++/zipinputstream.cpp
    ${zipios_DIR}/zipios++/zipinputstream.h
    ${zipios_DIR}/zipios++/zipinputstreambuf.cpp
    ${zipios_DIR}/zipios++/zipinputstreambuf.h
    ${zipios_DIR}/zipios++/zipios_common.h
    ${zipios_DIR}/zipios++/zipios-config.h
    ${zipios_DIR}/zipios++/zipios_defs.h
    ${zipios_DIR}/zipios++/zipoutputstreambuf.cpp
    ${zipios_DIR}/zipios++/zipoutputstreambuf.h
    ${zipios_DIR}/zipios++/zipoutputstream.cpp
    ${zipios_DIR}/zipios++/zipoutputstream.h
)
SOURCE_GROUP("zipios++" FILES ${zipios_SRCS})

SET(THUMBS_SRCS
    ${zipios_SRCS}
    ClassFactory.cpp
    ClassFactory.h
    Common.h
    FCConfig.h
    Main.cpp
    ThumbnailProvider.cpp
    ThumbnailProvider.def
    ThumbnailProvider.h
)

add_library(FCStdThumbnail SHARED ${THUMBS_SRCS})
target_link_libraries(FCStdThumbnail ${THUMBS_LIBS})
# Built inside the main tree: zipios links statically here (BaseExport = export), wide-character Win32 API,
# and the provider's legacy goto cleanup needs the permissive conformance mode.
target_compile_definitions(FCStdThumbnail PRIVATE FoamCADBase_EXPORTS UNICODE)
target_compile_options(FCStdThumbnail PRIVATE /permissive)
set_target_properties(FCStdThumbnail PROPERTIES OUTPUT_NAME "FoamCADThumbnail"
    RUNTIME_OUTPUT_DIRECTORY ${CMAKE_BINARY_DIR}/bin)
install(TARGETS FCStdThumbnail RUNTIME DESTINATION bin)
