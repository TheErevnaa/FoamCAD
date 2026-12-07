# SPDX-License-Identifier: LGPL-2.1-or-later

# FoamCAD init script of the Mesh module
# (c) 2004 Werner Mayer LGPL

import FoamApp

# Append the open handler
FoamApp.addImportType("STL Mesh (*.stl *.STL *.ast *.AST)", "Mesh")
FoamApp.addImportType("Binary Mesh (*.bms *.BMS)", "Mesh")
FoamApp.addImportType("Alias Mesh (*.obj *.OBJ)", "Mesh")
FoamApp.addImportType("Object File Format Mesh (*.off *.OFF)", "Mesh")
FoamApp.addImportType("Stanford Triangle Mesh (*.ply *.PLY)", "Mesh")
FoamApp.addImportType("Simple Model Format (*.smf *.SMF)", "Mesh")
FoamApp.addImportType("3D Manufacturing Format (*.3mf *.3MF)", "Mesh")

FoamApp.addExportType("STL Mesh (*.stl *.ast)", "Mesh")
FoamApp.addExportType("Binary Mesh (*.bms)", "Mesh")
FoamApp.addExportType("Alias Mesh (*.obj)", "Mesh")
FoamApp.addExportType("Object File Format Mesh (*.off)", "Mesh")
FoamApp.addExportType("Stanford Triangle Mesh (*.ply)", "Mesh")
FoamApp.addExportType("Additive Manufacturing Format (*.amf)", "Mesh")
FoamApp.addExportType("Simple Model Format (*.smf)", "Mesh")
FoamApp.addExportType("3D Manufacturing Format (*.3mf)", "Mesh")

FoamApp.__unit_test__ += ["MeshTestsApp"]
