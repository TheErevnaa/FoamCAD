include(GNUInstallDirs)

if(NOT DEFINED APPDATA_RELEASE_DATE)
    if(EXISTS "${CMAKE_SOURCE_DIR}/.git")
        execute_process(COMMAND git log -1 --pretty=%cd --date=short
            OUTPUT_VARIABLE APPDATA_RELEASE_DATE
            WORKING_DIRECTORY "${CMAKE_SOURCE_DIR}"
            OUTPUT_STRIP_TRAILING_WHITESPACE)
    else()
        string(TIMESTAMP APPDATA_RELEASE_DATE "%Y-%m-%d")
    endif()
endif()

configure_file(
    org.foamcad.FoamCAD.metainfo.xml.in
    ${CMAKE_BINARY_DIR}/org.foamcad.FoamCAD.metainfo.xml
)
install(
    FILES ${CMAKE_BINARY_DIR}/org.foamcad.FoamCAD.metainfo.xml
    DESTINATION ${CMAKE_INSTALL_DATAROOTDIR}/metainfo
)

install(
    FILES org.foamcad.FoamCAD.desktop
    DESTINATION ${CMAKE_INSTALL_DATAROOTDIR}/applications
)

install(
    FILES org.foamcad.FoamCAD.xml
    DESTINATION ${CMAKE_INSTALL_DATAROOTDIR}/mime/packages
)

configure_file(
    FoamCAD.thumbnailer.in
    ${CMAKE_BINARY_DIR}/FoamCAD.thumbnailer
)
install(
    FILES ${CMAKE_BINARY_DIR}/FoamCAD.thumbnailer
    DESTINATION ${CMAKE_INSTALL_DATAROOTDIR}/thumbnailers
)

configure_file(
    ${CMAKE_SOURCE_DIR}/src/Tools/foamcad-thumbnailer.in
    ${CMAKE_BINARY_DIR}/foamcad-thumbnailer
)
install(
    PROGRAMS ${CMAKE_BINARY_DIR}/foamcad-thumbnailer
    TYPE BIN
)
