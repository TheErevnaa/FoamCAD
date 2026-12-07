# SPDX-License-Identifier: LGPL-2.1-or-later

# ***************************************************************************
# *                                                                         *
# *   Copyright (c) 2022 Yorik van Havre <yorik@uncreated.net>              *
# *                                                                         *
# *   This file is part of FreeCAD.                                         *
# *                                                                         *
# *   FreeCAD is free software: you can redistribute it and/or modify it    *
# *   under the terms of the GNU Lesser General Public License as           *
# *   published by the Free Software Foundation, either version 2.1 of the  *
# *   License, or (at your option) any later version.                       *
# *                                                                         *
# *   FreeCAD is distributed in the hope that it will be useful, but        *
# *   WITHOUT ANY WARRANTY; without even the implied warranty of            *
# *   MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the GNU      *
# *   Lesser General Public License for more details.                       *
# *                                                                         *
# *   You should have received a copy of the GNU Lesser General Public      *
# *   License along with FreeCAD. If not, see                               *
# *   <https://www.gnu.org/licenses/>.                                      *
# *                                                                         *
# ***************************************************************************

# add import/export types

FoamApp.addExportType("Industry Foundation Classes (*.ifc)", "importers.exportIFC")
# FoamApp.addImportType("Industry Foundation Classes (*.ifc)","importIFC")
FoamApp.addImportType("Industry Foundation Classes (*.ifc)", "nativeifc.ifc_import")
FoamApp.addExportType("Industry Foundation Classes - IFCJSON (*.ifcJSON)", "importers.exportIFC")
FoamApp.addImportType("Wavefront OBJ - Arch module (*.obj *.OBJ)", "importers.importOBJ")
FoamApp.addExportType("Wavefront OBJ - Arch module (*.obj)", "importers.importOBJ")
FoamApp.addExportType("WebGL file (*.html)", "importers.importWebGL")
FoamApp.addExportType("JavaScript Object Notation (*.json)", "importers.importJSON")
FoamApp.addImportType("Collada (*.dae *.DAE)", "importers.importDAE")
FoamApp.addExportType("Collada (*.dae)", "importers.importDAE")
FoamApp.addImportType("3D Studio mesh (*.3ds *.3DS)", "importers.import3DS")
FoamApp.addImportType("SweetHome3D (*.sh3d)", "importers.importSH3D")
FoamApp.addImportType("Shapefile (*.shp *.SHP)", "importers.importSHP")

FoamApp.__unit_test__ += ["TestArch"]
