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

"""The BIM Building part-related commands"""

# TODO: Refactor the Site code so it becomes a BuildingPart too


import FoamApp
import FoamGui

QT_TRANSLATE_NOOP = FoamApp.Qt.QT_TRANSLATE_NOOP
translate = FoamApp.Qt.translate

PARAMS = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/BIM")


class Arch_Site:
    "the Arch Site command definition"

    def GetResources(self):

        return {
            "Pixmap": "Arch_Site",
            "MenuText": QT_TRANSLATE_NOOP("Arch_Site", "Site"),
            "Accel": "S, I",
            "ToolTip": QT_TRANSLATE_NOOP("Arch_Site", "Creates a site including selected objects"),
        }

    def IsActive(self):

        v = hasattr(FoamGui.getMainWindow().getActiveWindow(), "getSceneGraph")
        return v

    def Activated(self):

        FoamApp.ActiveDocument.openTransaction(translate("Arch", "Create Site"))
        FoamGui.addModule("Arch")
        FoamGui.addModule("Draft")
        FoamGui.doCommand("obj = Arch.makeSite()")
        FoamGui.doCommand("Draft.autogroup(obj)")
        FoamApp.ActiveDocument.commitTransaction()
        FoamApp.ActiveDocument.recompute()


FoamGui.addCommand("Arch_Site", Arch_Site())
