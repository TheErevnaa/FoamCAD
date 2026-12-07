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

"""The BIM DrawingView command"""

import FoamApp
import FoamGui

QT_TRANSLATE_NOOP = FoamApp.Qt.QT_TRANSLATE_NOOP
translate = FoamApp.Qt.translate

PARAMS = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/BIM")


class BIM_DrawingView:
    """The command definition for the Drawing View command"""

    def GetResources(self):

        return {
            "Pixmap": "BIM_ArchView",
            "MenuText": QT_TRANSLATE_NOOP("BIM_DrawingView", "2D Drawing"),
            "Accel": "V, D",
            "ToolTip": QT_TRANSLATE_NOOP(
                "BIM_DrawingView", "Creates a drawing container to contain elements of a 2D view"
            ),
        }

    def IsActive(self):

        v = hasattr(FoamGui.getMainWindow().getActiveWindow(), "getSceneGraph")
        return v

    def Activated(self):

        import Draft

        FoamApp.ActiveDocument.openTransaction(translate("Arch", "Create 2D View"))
        FoamGui.addModule("Arch")
        FoamGui.addModule("Draft")
        FoamGui.addModule("WorkingPlane")
        FoamGui.doCommand("obj = Arch.make2DDrawing()")
        FoamGui.doCommand("Draft.autogroup(obj)")
        s = FoamGui.Selection.getSelection()
        if len(s) == 1:
            s = s[0]
            if Draft.getType(s) == "SectionPlane":
                FoamGui.doCommand(
                    "vobj = Draft.make_shape2dview(FoamApp.ActiveDocument." + s.Name + ")"
                )
                FoamGui.doCommand("vobj.Label = " + repr(translate("BIM", "Viewed lines")))
                FoamGui.doCommand("vobj.InPlace = False")
                FoamGui.doCommand("obj.addObject(vobj)")
                bb = FoamApp.BoundBox()
                for so in s.Objects:
                    if hasattr(so, "Shape"):
                        bb.add(so.Shape.BoundBox)
                if bb.isInside(s.Shape.CenterOfMass):
                    FoamGui.doCommand(
                        "cobj = Draft.make_shape2dview(FoamApp.ActiveDocument." + s.Name + ")"
                    )
                    FoamGui.doCommand("cobj.Label = " + repr(translate("BIM", "Cut lines")))
                    FoamGui.doCommand("cobj.InPlace = False")
                    FoamGui.doCommand('cobj.ProjectionMode = "Cutfaces"')
                    FoamGui.doCommand("obj.addObject(cobj)")
        FoamApp.ActiveDocument.commitTransaction()
        FoamApp.ActiveDocument.recompute()


FoamGui.addCommand("BIM_DrawingView", BIM_DrawingView())
