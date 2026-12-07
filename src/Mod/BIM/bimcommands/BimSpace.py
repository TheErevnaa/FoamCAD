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

"""BIM Schedule command"""

import FoamApp
import FoamGui

QT_TRANSLATE_NOOP = FoamApp.Qt.QT_TRANSLATE_NOOP
translate = FoamApp.Qt.translate

PARAMS = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/BIM")


class Arch_Space:
    "the Arch Space command definition"

    def GetResources(self):

        return {
            "Pixmap": "Arch_Space",
            "MenuText": QT_TRANSLATE_NOOP("Arch_Space", "Space"),
            "Accel": "S, A",
            "ToolTip": QT_TRANSLATE_NOOP(
                "Arch_Space", "Creates a space object from selected boundary objects"
            ),
        }

    def IsActive(self):

        v = hasattr(FoamGui.getMainWindow().getActiveWindow(), "getSceneGraph")
        return v

    def Activated(self):

        import ArchComponent

        FoamApp.ActiveDocument.openTransaction(translate("Arch", "Create Space"))
        FoamGui.addModule("Arch")
        sel = FoamGui.Selection.getSelection()
        if sel:
            FoamGui.Control.closeDialog()
            FoamGui.doCommand("obj = Arch.makeSpace(FoamGui.Selection.getSelectionEx())")
            FoamGui.addModule("Draft")
            FoamGui.doCommand("Draft.autogroup(obj)")
            FoamApp.ActiveDocument.commitTransaction()
            FoamApp.ActiveDocument.recompute()
        else:
            FoamApp.Console.PrintMessage(translate("Arch", "Please select a base object") + "\n")
            FoamGui.Control.showDialog(ArchComponent.SelectionTaskPanel())
            FoamApp.ArchObserver = ArchComponent.ArchSelectionObserver(nextCommand="Arch_Space")
            FoamGui.Selection.addObserver(FoamApp.ArchObserver)


FoamGui.addCommand("Arch_Space", Arch_Space())
