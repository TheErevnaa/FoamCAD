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

"""BIM Frame command"""

import FoamApp
import FoamGui

QT_TRANSLATE_NOOP = FoamApp.Qt.QT_TRANSLATE_NOOP
translate = FoamApp.Qt.translate

PARAMS = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/BIM")


class Arch_Frame:
    "the Arch Frame command definition"

    def GetResources(self):

        return {
            "Pixmap": "Arch_Frame",
            "MenuText": QT_TRANSLATE_NOOP("Arch_Frame", "Frame"),
            "Accel": "F, R",
            "ToolTip": QT_TRANSLATE_NOOP(
                "Arch_Frame",
                "Creates a frame object from a planar 2D object (the extrusion path(s)) and a profile. Make sure objects are selected in that order.",
            ),
        }

    def IsActive(self):

        v = hasattr(FoamGui.getMainWindow().getActiveWindow(), "getSceneGraph")
        return v

    def Activated(self):

        s = FoamGui.Selection.getSelection()
        if len(s) == 2:
            FoamApp.ActiveDocument.openTransaction(translate("Arch", "Create Frame"))
            FoamGui.addModule("Arch")
            FoamGui.addModule("Draft")
            FoamGui.doCommand(
                "obj = Arch.makeFrame(FoamApp.ActiveDocument."
                + s[0].Name
                + ",FoamApp.ActiveDocument."
                + s[1].Name
                + ")"
            )
            FoamGui.doCommand("Draft.autogroup(obj)")
            FoamApp.ActiveDocument.commitTransaction()
            FoamApp.ActiveDocument.recompute()


FoamGui.addCommand("Arch_Frame", Arch_Frame())
