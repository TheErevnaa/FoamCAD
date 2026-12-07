# SPDX-License-Identifier: LGPL-2.1-or-later

# ***************************************************************************
# *                                                                         *
# *   Copyright (c) 2017 Yorik van Havre <yorik@uncreated.net>              *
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

"""The BIM Slab command"""

import FoamApp
import FoamGui

QT_TRANSLATE_NOOP = FoamApp.Qt.QT_TRANSLATE_NOOP
translate = FoamApp.Qt.translate


class BIM_Slab:

    def __init__(self):
        self.callback = None
        self.view = None

    def GetResources(self):
        return {
            "Pixmap": "BIM_Slab",
            "MenuText": QT_TRANSLATE_NOOP("BIM_Slab", "Slab"),
            "ToolTip": QT_TRANSLATE_NOOP("BIM_Slab", "Creates a slab from a planar shape"),
            "Accel": "S,B",
        }

    def IsActive(self):
        v = hasattr(FoamGui.getMainWindow().getActiveWindow(), "getSceneGraph")
        return v

    def Activated(self):
        import DraftTools

        self.removeCallback()
        sel = FoamGui.Selection.getSelection()
        if sel:
            self.proceed()
        else:
            if hasattr(FoamGui, "draftToolBar"):
                FoamGui.draftToolBar.selectUi()
            FoamApp.Console.PrintMessage(translate("BIM", "Select a planar object") + "\n")
            FoamApp.activeDraftCommand = self
            self.view = FoamGui.ActiveDocument.ActiveView
            self.callback = self.view.addEventCallback("SoEvent", DraftTools.selectObject)

    def proceed(self):
        self.removeCallback()
        sel = FoamGui.Selection.getSelection()
        if len(sel) == 1:
            FoamGui.addModule("Arch")
            FoamApp.ActiveDocument.openTransaction("Create Slab")
            FoamGui.doCommand(
                "s = Arch.makeStructure(FoamApp.ActiveDocument." + sel[0].Name + ",height=200)"
            )
            FoamGui.doCommand("s.Label = " + repr(translate("BIM", "Slab")))
            FoamGui.doCommand('s.IfcType = "Slab"')
            FoamGui.doCommand("s.Normal = FoamApp.Vector(0,0,-1)")
            FoamApp.ActiveDocument.commitTransaction()
            FoamApp.ActiveDocument.recompute()
        self.finish()

    def removeCallback(self):
        if self.callback:
            try:
                self.view.removeEventCallback("SoEvent", self.callback)
            except RuntimeError:
                pass
            self.callback = None

    def finish(self):
        self.removeCallback()
        if hasattr(FoamGui, "draftToolBar"):
            FoamGui.draftToolBar.offUi()


FoamGui.addCommand("BIM_Slab", BIM_Slab())
