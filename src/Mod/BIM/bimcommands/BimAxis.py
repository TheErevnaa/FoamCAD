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

"""The BIM Axis-related commands"""

import FoamApp
import FoamGui

QT_TRANSLATE_NOOP = FoamApp.Qt.QT_TRANSLATE_NOOP
translate = FoamApp.Qt.translate

PARAMS = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/BIM")


class Arch_Axis:
    "the Arch Axis command definition"

    def GetResources(self):

        return {
            "Pixmap": "Arch_Axis",
            "MenuText": QT_TRANSLATE_NOOP("Arch_Axis", "Axis"),
            "Accel": "A, X",
            "ToolTip": QT_TRANSLATE_NOOP("Arch_Axis", "Creates a set of axes"),
        }

    def Activated(self):

        FoamApp.ActiveDocument.openTransaction(translate("Arch", "Create Axis"))
        FoamGui.addModule("Arch")

        FoamGui.doCommand("Arch.makeAxis()")
        FoamApp.ActiveDocument.commitTransaction()

    def IsActive(self):

        v = hasattr(FoamGui.getMainWindow().getActiveWindow(), "getSceneGraph")
        return v


class Arch_AxisSystem:
    "the Arch Axis System command definition"

    def GetResources(self):

        return {
            "Pixmap": "Arch_Axis_System",
            "MenuText": QT_TRANSLATE_NOOP("Arch_AxisSystem", "Axis System"),
            "Accel": "X, S",
            "ToolTip": QT_TRANSLATE_NOOP(
                "Arch_AxisSystem", "Creates an axis system from a set of axes"
            ),
        }

    def Activated(self):

        import Draft

        if FoamGui.Selection.getSelection():
            s = "["
            for o in FoamGui.Selection.getSelection():
                if Draft.getType(o) != "Axis":
                    FoamApp.Console.PrintError(
                        translate("Arch", "Only axes must be selected") + "\n"
                    )
                    return
                s += "FoamApp.ActiveDocument." + o.Name + ","
            s += "]"
            FoamApp.ActiveDocument.openTransaction(translate("Arch", "Create Axis System"))
            FoamGui.addModule("Arch")
            FoamGui.doCommand("Arch.makeAxisSystem(" + s + ")")
            FoamApp.ActiveDocument.commitTransaction()
        else:
            FoamApp.Console.PrintError(translate("Arch", "Select at least one axis") + "\n")

    def IsActive(self):

        v = hasattr(FoamGui.getMainWindow().getActiveWindow(), "getSceneGraph")
        return v


class Arch_Grid:
    "the Arch Grid command definition"

    def GetResources(self):

        return {
            "Pixmap": "Arch_Grid",
            "MenuText": QT_TRANSLATE_NOOP("Arch_Grid", "Grid"),
            "Accel": "A, X",
            "ToolTip": QT_TRANSLATE_NOOP("Arch_Grid", "Creates a customizable grid object"),
        }

    def Activated(self):

        FoamApp.ActiveDocument.openTransaction(translate("Arch", "Create Grid"))
        FoamGui.addModule("Arch")

        FoamGui.doCommand("Arch.makeGrid()")
        FoamApp.ActiveDocument.commitTransaction()

    def IsActive(self):

        v = hasattr(FoamGui.getMainWindow().getActiveWindow(), "getSceneGraph")
        return v


class Arch_AxisTools:
    """The Axis tools group command"""

    def GetCommands(self):
        return tuple(["Arch_Axis", "Arch_AxisSystem", "Arch_Grid"])

    def GetResources(self):
        return {
            "MenuText": QT_TRANSLATE_NOOP("Arch_AxisTools", "Axis Tools"),
            "ToolTip": QT_TRANSLATE_NOOP("Arch_AxisTools", "Axis tools"),
        }

    def IsActive(self):
        v = hasattr(FoamGui.getMainWindow().getActiveWindow(), "getSceneGraph")
        return v


FoamGui.addCommand("Arch_Axis", Arch_Axis())
FoamGui.addCommand("Arch_AxisSystem", Arch_AxisSystem())
FoamGui.addCommand("Arch_Grid", Arch_Grid())
FoamGui.addCommand("Arch_AxisTools", Arch_AxisTools())
