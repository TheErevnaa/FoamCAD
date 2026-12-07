# SPDX-License-Identifier: LGPL-2.1-or-later

# ***************************************************************************
# *                                                                         *
# *   Copyright (c) 2024 Yorik van Havre <yorik@uncreated.net>              *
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

"""BIM Roof command"""

import FoamApp
import FoamGui

QT_TRANSLATE_NOOP = FoamApp.Qt.QT_TRANSLATE_NOOP
translate = FoamApp.Qt.translate

PARAMS = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/BIM")


class Arch_Roof:
    """the Arch Roof command definition"""

    def GetResources(self):
        return {
            "Pixmap": "Arch_Roof",
            "MenuText": QT_TRANSLATE_NOOP("Arch_Roof", "Roof"),
            "Accel": "R, F",
            "ToolTip": QT_TRANSLATE_NOOP(
                "Arch_Roof", "Creates a roof object from the selected wire."
            ),
        }

    def IsActive(self):
        v = hasattr(FoamGui.getMainWindow().getActiveWindow(), "getSceneGraph")
        return v

    def Activated(self):
        import ArchComponent

        sel = FoamGui.Selection.getSelectionEx()
        if sel:
            sel = sel[0]
            obj = sel.Object
            FoamGui.Control.closeDialog()
            if sel.HasSubObjects:
                if "Face" in sel.SubElementNames[0]:
                    i = int(sel.SubElementNames[0][4:])
                    FoamApp.ActiveDocument.openTransaction(translate("Arch", "Create Roof"))
                    FoamGui.addModule("Arch")
                    FoamGui.doCommand(
                        "obj = Arch.makeRoof(FoamApp.ActiveDocument."
                        + obj.Name
                        + ","
                        + str(i)
                        + ")"
                    )
                    FoamGui.addModule("Draft")
                    FoamGui.doCommand("Draft.autogroup(obj)")
                    FoamApp.ActiveDocument.commitTransaction()
                    FoamApp.ActiveDocument.recompute()
                    return
            if hasattr(obj, "Shape"):
                if obj.Shape.Wires:
                    FoamApp.ActiveDocument.openTransaction(translate("Arch", "Create Roof"))
                    FoamGui.addModule("Arch")
                    FoamGui.doCommand(
                        "obj = Arch.makeRoof(FoamApp.ActiveDocument." + obj.Name + ")"
                    )
                    FoamGui.addModule("Draft")
                    FoamGui.doCommand("Draft.autogroup(obj)")
                    FoamApp.ActiveDocument.commitTransaction()
                    FoamApp.ActiveDocument.recompute()
                    return
            else:
                FoamApp.Console.PrintMessage(translate("Arch", "Unable to create a roof"))
        else:
            FoamApp.Console.PrintMessage(translate("Arch", "Please select a base object") + "\n")
            FoamGui.Control.showDialog(ArchComponent.SelectionTaskPanel())
            FoamApp.ArchObserver = ArchComponent.ArchSelectionObserver(nextCommand="Arch_Roof")
            FoamGui.Selection.addObserver(FoamApp.ArchObserver)


FoamGui.addCommand("Arch_Roof", Arch_Roof())
