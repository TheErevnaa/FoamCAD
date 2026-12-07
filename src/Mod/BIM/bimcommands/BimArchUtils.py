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

"""Misc Arch util commands"""

import FoamApp
import FoamGui

QT_TRANSLATE_NOOP = FoamApp.Qt.QT_TRANSLATE_NOOP
translate = FoamApp.Qt.translate

PARAMS = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/BIM")


class Arch_Add:
    "the Arch Add command definition"

    def GetResources(self):
        return {
            "Pixmap": "Arch_Add",
            "MenuText": QT_TRANSLATE_NOOP("Arch_Add", "Add Component"),
            "ToolTip": QT_TRANSLATE_NOOP(
                "Arch_Add", "Adds the selected components to the active object"
            ),
        }

    def IsActive(self):
        v = hasattr(FoamGui.getMainWindow().getActiveWindow(), "getSceneGraph")
        return v and len(FoamGui.Selection.getSelection()) > 1

    def Activated(self):
        import Draft
        import Arch

        sel = FoamGui.Selection.getSelection()
        if Draft.getType(sel[-1]) == "Space":
            FoamApp.ActiveDocument.openTransaction(translate("Arch", "Add space boundary"))
            FoamGui.addModule("Arch")
            FoamGui.doCommand(
                "Arch.addSpaceBoundaries( FoamApp.ActiveDocument."
                + sel[-1].Name
                + ", FoamGui.Selection.getSelectionEx() )"
            )
        elif Draft.getType(sel[-1]).startswith("Ifc"):
            FoamGui.addModule("nativeifc.ifc_tools")
            for s in sel[:-1]:
                FoamGui.doCommand(
                    "nativeifc.ifc_tools.aggregate(FoamApp.ActiveDocument."
                    + s.Name
                    + ",FoamApp.ActiveDocument."
                    + sel[-1].Name
                    + ")"
                )
        else:
            FoamApp.ActiveDocument.openTransaction(translate("Arch", "Grouping"))
            if not Arch.mergeCells(sel):
                host = sel.pop()
                ss = "["
                for o in sel:
                    if len(ss) > 1:
                        ss += ","
                    ss += "FoamApp.ActiveDocument." + o.Name
                ss += "]"
                FoamGui.addModule("Arch")
                FoamGui.doCommand(
                    "Arch.addComponents(" + ss + ",FoamApp.ActiveDocument." + host.Name + ")"
                )
        FoamApp.ActiveDocument.commitTransaction()
        FoamApp.ActiveDocument.recompute()


class Arch_Remove:
    "the Arch Add command definition"

    def GetResources(self):
        return {
            "Pixmap": "Arch_Remove",
            "MenuText": QT_TRANSLATE_NOOP("Arch_Remove", "Remove Component"),
            "ToolTip": QT_TRANSLATE_NOOP(
                "Arch_Remove",
                "Removes the selected components from their parents, or creates a hole in a component",
            ),
        }

    def IsActive(self):
        v = hasattr(FoamGui.getMainWindow().getActiveWindow(), "getSceneGraph")
        return v and bool(FoamGui.Selection.getSelection())

    def Activated(self):
        import Draft

        sel = FoamGui.Selection.getSelection()
        if Draft.getType(sel[-1]) == "Space":
            FoamApp.ActiveDocument.openTransaction(translate("Arch", "Remove space boundary"))
            FoamGui.addModule("Arch")
            FoamGui.doCommand(
                "Arch.removeSpaceBoundaries( FoamApp.ActiveDocument."
                + sel[-1].Name
                + ", FoamGui.Selection.getSelection() )"
            )
        elif Draft.getType(sel[-1]).startswith("Ifc"):
            FoamGui.addModule("nativeifc.ifc_tools")
            for s in sel[:-1]:
                FoamGui.doCommand(
                    "nativeifc.ifc_tools.aggregate(FoamApp.ActiveDocument."
                    + s.Name
                    + ",FoamApp.ActiveDocument."
                    + sel[-1].Name
                    + ",mode='opening')"
                )
        else:
            FoamApp.ActiveDocument.openTransaction(translate("Arch", "Ungrouping"))
            if len(sel) > 1:
                host = sel.pop()
                ss = "["
                for o in sel:
                    if len(ss) > 1:
                        ss += ","
                    ss += "FoamApp.ActiveDocument." + o.Name
                ss += "]"
                FoamGui.addModule("Arch")
                FoamGui.doCommand(
                    "Arch.removeComponents(" + ss + ",FoamApp.ActiveDocument." + host.Name + ")"
                )
            else:
                FoamGui.addModule("Arch")
                FoamGui.doCommand(
                    "Arch.removeComponents(FoamApp.ActiveDocument." + sel[0].Name + ")"
                )
        FoamApp.ActiveDocument.commitTransaction()
        FoamApp.ActiveDocument.recompute()


class Arch_SplitMesh:
    "the Arch SplitMesh command definition"

    def GetResources(self):
        return {
            "Pixmap": "Arch_SplitMesh",
            "MenuText": QT_TRANSLATE_NOOP("Arch_SplitMesh", "Split Mesh"),
            "ToolTip": QT_TRANSLATE_NOOP(
                "Arch_SplitMesh", "Splits selected meshes into independent components"
            ),
        }

    def IsActive(self):
        v = hasattr(FoamGui.getMainWindow().getActiveWindow(), "getSceneGraph")
        return v and bool(FoamGui.Selection.getSelection())

    def Activated(self):
        import Arch

        if FoamGui.Selection.getSelection():
            sel = FoamGui.Selection.getSelection()
            FoamApp.ActiveDocument.openTransaction(translate("Arch", "Split Mesh"))
            for obj in sel:
                n = obj.Name
                nobjs = Arch.splitMesh(obj)
                if len(nobjs) > 1:
                    g = FoamApp.ActiveDocument.addObject("App::DocumentObjectGroup", n)
                    for o in nobjs:
                        g.addObject(o)
            FoamApp.ActiveDocument.commitTransaction()
            FoamApp.ActiveDocument.recompute()


class Arch_MeshToShape:
    "the Arch MeshToShape command definition"

    def GetResources(self):
        return {
            "Pixmap": "Arch_MeshToShape",
            "MenuText": QT_TRANSLATE_NOOP("Arch_MeshToShape", "Mesh to Shape"),
            "ToolTip": QT_TRANSLATE_NOOP(
                "Arch_MeshToShape", "Turns selected meshes into Part shape objects"
            ),
        }

    def IsActive(self):
        v = hasattr(FoamGui.getMainWindow().getActiveWindow(), "getSceneGraph")
        return v and bool(FoamGui.Selection.getSelection())

    def Activated(self):
        import Arch
        from draftutils import params

        if FoamGui.Selection.getSelection():
            f = FoamGui.Selection.getSelection()[0]
            g = None
            if f.isDerivedFrom("App::DocumentObjectGroup"):
                g = f
                FoamGui.Selection.clearSelection()
                for o in f.OutList:
                    FoamGui.Selection.addSelection(o)
            else:
                if f.InList:
                    if f.InList[0].isDerivedFrom("App::DocumentObjectGroup"):
                        g = f.InList[0]
            fast = params.get_param_arch("ConversionFast")
            tol = params.get_param_arch("ConversionTolerance")
            flat = params.get_param_arch("ConversionFlat")
            cut = params.get_param_arch("ConversionCut")
            FoamApp.ActiveDocument.openTransaction(translate("Arch", "Mesh to shape"))
            for obj in FoamGui.Selection.getSelection():
                newobj = Arch.meshToShape(obj, True, fast, tol, flat, cut)
                if g and newobj:
                    g.addObject(newobj)
            FoamApp.ActiveDocument.commitTransaction()


class Arch_SelectNonSolidMeshes:
    "the Arch SelectNonSolidMeshes command definition"

    def GetResources(self):
        return {
            "Pixmap": "Arch_SelectNonManifold.svg",
            "MenuText": QT_TRANSLATE_NOOP(
                "Arch_SelectNonSolidMeshes", "Select Non-Manifold Meshes"
            ),
            "ToolTip": QT_TRANSLATE_NOOP(
                "Arch_SelectNonSolidMeshes",
                "Selects all non-manifold meshes from the document or from the selected groups",
            ),
        }

    def IsActive(self):
        v = hasattr(FoamGui.getMainWindow().getActiveWindow(), "getSceneGraph")
        return v

    def Activated(self):
        msel = []
        if FoamGui.Selection.getSelection():
            for o in FoamGui.Selection.getSelection():
                if o.isDerivedFrom("App::DocumentObjectGroup"):
                    msel.extend(o.OutList)
        if not msel:
            msel = FoamApp.ActiveDocument.Objects
        sel = []
        for o in msel:
            if o.isDerivedFrom("Mesh::Feature"):
                if (not o.Mesh.isSolid()) or o.Mesh.hasNonManifolds():
                    sel.append(o)
        if sel:
            FoamGui.Selection.clearSelection()
            for o in sel:
                FoamGui.Selection.addSelection(o)


class Arch_RemoveShape:
    "the Arch RemoveShape command definition"

    def GetResources(self):
        return {
            "Pixmap": "Arch_RemoveShape",
            "MenuText": QT_TRANSLATE_NOOP("Arch_RemoveShape", "Remove Shape From BIM"),
            "ToolTip": QT_TRANSLATE_NOOP(
                "Arch_RemoveShape", "Removes cubic shapes from BIM components"
            ),
        }

    def IsActive(self):
        v = hasattr(FoamGui.getMainWindow().getActiveWindow(), "getSceneGraph")
        return v and bool(FoamGui.Selection.getSelection())

    def Activated(self):
        import Arch

        sel = FoamGui.Selection.getSelection()
        if sel:
            FoamApp.ActiveDocument.openTransaction(translate("Arch", "Remove shape"))
            Arch.removeShape(sel)
            FoamApp.ActiveDocument.commitTransaction()
            # Clear the selection to deselect the base line if a wall is created:
            FoamGui.Selection.clearSelection()
            FoamApp.ActiveDocument.recompute()


class Arch_CloseHoles:
    "the Arch CloseHoles command definition"

    def GetResources(self):
        return {
            "Pixmap": "Arch_CloseHoles",
            "MenuText": QT_TRANSLATE_NOOP("Arch_CloseHoles", "Close Holes"),
            "ToolTip": QT_TRANSLATE_NOOP(
                "Arch_CloseHoles", "Closes holes in open shapes, turning them into solids"
            ),
        }

    def IsActive(self):
        v = hasattr(FoamGui.getMainWindow().getActiveWindow(), "getSceneGraph")
        return v and bool(FoamGui.Selection.getSelection())

    def Activated(self):
        import Arch

        for o in FoamGui.Selection.getSelection():
            s = Arch.closeHole(o.Shape)
            if s:
                o.Shape = s


class Arch_Check:
    "the Arch Check command definition"

    def GetResources(self):
        return {
            "Pixmap": "Arch_Check",
            "MenuText": QT_TRANSLATE_NOOP("Arch_Check", "Check"),
            "ToolTip": QT_TRANSLATE_NOOP("Arch_Check", "Checks the selected objects for problems"),
        }

    def IsActive(self):
        v = hasattr(FoamGui.getMainWindow().getActiveWindow(), "getSceneGraph")
        return v and bool(FoamGui.Selection.getSelection())

    def Activated(self):
        import Arch

        result = Arch.check(FoamGui.Selection.getSelection())
        if not result:
            FoamApp.Console.PrintMessage(str(translate("Arch", "No problems found!")))
        else:
            FoamGui.Selection.clearSelection()
            for i in result:
                FoamApp.Console.PrintWarning(
                    "Object " + i[0].Name + " (" + i[0].Label + ") " + i[1]
                )
                FoamGui.Selection.addSelection(i[0])


class Arch_Survey:
    "the Arch Survey command definition"

    def GetResources(self):
        return {
            "Pixmap": "Arch_Survey",
            "MenuText": QT_TRANSLATE_NOOP("Arch_Survey", "Survey"),
            "ToolTip": QT_TRANSLATE_NOOP("Arch_Survey", "Starts survey"),
        }

    def IsActive(self):
        v = hasattr(FoamGui.getMainWindow().getActiveWindow(), "getSceneGraph")
        return v

    def Activated(self):
        FoamGui.addModule("Arch")
        FoamGui.doCommandGui("Arch.survey()")


class Arch_ToggleIfcBrepFlag:
    "the Toggle IFC B-rep flag command definition"

    def GetResources(self):
        return {
            "Pixmap": "Arch_ToggleIfcBrepFlag",
            "MenuText": QT_TRANSLATE_NOOP("Arch_ToggleIfcBrepFlag", "Toggle IFC B-Rep Flag"),
            "ToolTip": QT_TRANSLATE_NOOP(
                "Arch_ToggleIfcBrepFlag", "Forces an object to be exported as B-rep or not"
            ),
        }

    def IsActive(self):
        v = hasattr(FoamGui.getMainWindow().getActiveWindow(), "getSceneGraph")
        return v and bool(FoamGui.Selection.getSelection())

    def Activated(self):
        import Arch

        for o in FoamGui.Selection.getSelection():
            Arch.toggleIfcBrepFlag(o)


class Arch_Component:
    "the Arch Component command definition"

    def GetResources(self):
        return {
            "Pixmap": "Arch_Component",
            "MenuText": QT_TRANSLATE_NOOP("Arch_Component", "Component"),
            "Accel": "C, M",
            "ToolTip": QT_TRANSLATE_NOOP(
                "Arch_Component", "Creates an undefined architectural component"
            ),
        }

    def IsActive(self):
        v = hasattr(FoamGui.getMainWindow().getActiveWindow(), "getSceneGraph")
        return v

    def Activated(self):
        sel = FoamGui.Selection.getSelection()
        if sel:
            FoamApp.ActiveDocument.openTransaction(translate("Arch", "Create Component"))
            FoamGui.addModule("Arch")
            FoamGui.addModule("Draft")
            FoamGui.Control.closeDialog()
            for o in sel:
                FoamGui.doCommand(
                    "obj = Arch.makeComponent(FoamApp.ActiveDocument." + o.Name + ")"
                )
                FoamGui.doCommand("Draft.autogroup(obj)")
            FoamApp.ActiveDocument.commitTransaction()
            FoamApp.ActiveDocument.recompute()


class Arch_CloneComponent:
    "the Arch Clone Component command definition"

    def GetResources(self):
        return {
            "Pixmap": "Arch_Component_Clone",
            "MenuText": QT_TRANSLATE_NOOP("Arch_CloneComponent", "Clone Component"),
            "Accel": "C, C",
            "ToolTip": QT_TRANSLATE_NOOP(
                "Arch_CloneComponent", "Clones an object as an undefined architectural component"
            ),
        }

    def IsActive(self):
        v = hasattr(FoamGui.getMainWindow().getActiveWindow(), "getSceneGraph")
        return v

    def Activated(self):
        sel = FoamGui.Selection.getSelection()
        if sel:
            FoamApp.ActiveDocument.openTransaction(translate("Arch", "Create Component"))
            FoamGui.addModule("Arch")
            FoamGui.addModule("Draft")
            FoamGui.Control.closeDialog()
            for o in sel:
                FoamGui.doCommand(
                    "obj = Arch.cloneComponent(FoamApp.ActiveDocument." + o.Name + ")"
                )
                FoamGui.doCommand("Draft.autogroup(obj)")
            FoamApp.ActiveDocument.commitTransaction()
            FoamApp.ActiveDocument.recompute()


class Arch_IfcSpreadsheet:
    "the Arch Schedule command definition"

    def GetResources(self):
        return {
            "Pixmap": "Arch_Schedule",
            "MenuText": QT_TRANSLATE_NOOP("Arch_IfcSpreadsheet", "New IFC Spreadsheet"),
            "Accel": "I, S",
            "ToolTip": QT_TRANSLATE_NOOP(
                "Arch_IfcSpreadsheet", "Creates a spreadsheet to store IFC properties of an object"
            ),
        }

    def IsActive(self):
        v = hasattr(FoamGui.getMainWindow().getActiveWindow(), "getSceneGraph")
        return v

    def Activated(self):
        sel = FoamGui.Selection.getSelection()
        FoamApp.ActiveDocument.openTransaction(
            translate("Arch", "Create IFC properties spreadsheet")
        )
        FoamGui.addModule("Arch")
        FoamGui.Control.closeDialog()
        if sel:
            for o in sel:
                FoamGui.doCommand(
                    "Arch.makeIfcSpreadsheet(FoamApp.ActiveDocument." + o.Name + ")"
                )
        else:
            FoamGui.doCommand("Arch.makeIfcSpreadsheet()")
        FoamApp.ActiveDocument.commitTransaction()
        FoamApp.ActiveDocument.recompute()


class Arch_ToggleSubs:
    "the ToggleSubs command definition"

    def GetResources(self):
        return {
            "Pixmap": "Arch_ToggleSubs",
            "Accel": "Ctrl+Space",
            "MenuText": QT_TRANSLATE_NOOP("Arch_ToggleSubs", "Toggle Subcomponents"),
            "ToolTip": QT_TRANSLATE_NOOP(
                "Arch_ToggleSubs", "Shows or hides the subcomponents of this object"
            ),
        }

    def IsActive(self):
        v = hasattr(FoamGui.getMainWindow().getActiveWindow(), "getSceneGraph")
        return v and bool(FoamGui.Selection.getSelection())

    def Activated(self):
        import Draft

        mode = None
        for obj in FoamGui.Selection.getSelection():
            if hasattr(obj, "Subtractions"):
                for sub in obj.Subtractions:
                    if not (Draft.getType(sub) in ["Window", "Roof"]):
                        if mode is None:
                            # take the first sub as base
                            mode = sub.ViewObject.isVisible()
                        if mode:
                            sub.ViewObject.hide()
                        else:
                            sub.ViewObject.show()


class Arch_MergeWalls:
    """The command definition for the Arch workbench's gui tool, Arch MergeWalls.

    A tool for merging walls.

    Join two or more walls by using the ArchWall.joinWalls() function.

    """

    def GetResources(self):
        """Returns a dictionary with the visual aspects of the Arch MergeWalls tool."""

        return {
            "Pixmap": "Arch_MergeWalls",
            "MenuText": QT_TRANSLATE_NOOP("Arch_MergeWalls", "Merge Walls"),
            "ToolTip": QT_TRANSLATE_NOOP(
                "Arch_MergeWalls", "Merges the selected walls, if possible"
            ),
        }

    def IsActive(self):
        """Determines whether or not the Arch MergeWalls tool is active.

        Inactive commands are indicated by a greyed-out icon in the menus and
        toolbars.
        """

        v = hasattr(FoamGui.getMainWindow().getActiveWindow(), "getSceneGraph")
        return v and bool(FoamGui.Selection.getSelection())

    def Activated(self):
        """Executed when Arch MergeWalls is called.

        Call ArchWall.joinWalls() on walls selected by the user, with the
        delete option enabled. If the user has selected a single wall, check to
        see if the wall has any Additions that are walls. If so, merges these
        additions to the wall, deleting the additions.
        """

        import Draft
        import ArchWall

        walls = FoamGui.Selection.getSelection()
        if len(walls) == 1:
            if Draft.getType(walls[0]) == "Wall":
                ostr = "FoamApp.ActiveDocument." + walls[0].Name
                ok = False
                for o in walls[0].Additions:
                    if Draft.getType(o) == "Wall":
                        ostr += ",FoamApp.ActiveDocument." + o.Name
                        ok = True
                if ok:
                    FoamApp.ActiveDocument.openTransaction(translate("Arch", "Merge Walls"))
                    FoamGui.addModule("Arch")
                    FoamGui.doCommand("Arch.joinWalls([" + ostr + "],delete=True)")
                    FoamApp.ActiveDocument.commitTransaction()
                    return
                else:
                    FoamApp.Console.PrintWarning(
                        translate("Arch", "The selected wall contains no subwalls to merge")
                    )
                    return
            else:
                FoamApp.Console.PrintWarning(translate("Arch", "Select only wall objects"))
                return
        for w in walls:
            if Draft.getType(w) != "Wall":
                FoamApp.Console.PrintMessage(translate("Arch", "Select only wall objects"))
                return
        if not ArchWall.areSameWallTypes(walls):
            FoamApp.Console.PrintMessage(
                translate(
                    "Arch",
                    "Walls with different 'Width', 'Height' and 'Align' properties cannot be merged",
                )
            )
            return
        FoamApp.ActiveDocument.openTransaction(translate("Arch", "Merge Walls"))
        FoamGui.addModule("Arch")
        FoamGui.doCommand("Arch.joinWalls(FoamGui.Selection.getSelection(),delete=True)")
        FoamApp.ActiveDocument.commitTransaction()


FoamGui.addCommand("Arch_Add", Arch_Add())
FoamGui.addCommand("Arch_Remove", Arch_Remove())
FoamGui.addCommand("Arch_SplitMesh", Arch_SplitMesh())
FoamGui.addCommand("Arch_MeshToShape", Arch_MeshToShape())
FoamGui.addCommand("Arch_SelectNonSolidMeshes", Arch_SelectNonSolidMeshes())
FoamGui.addCommand("Arch_RemoveShape", Arch_RemoveShape())
FoamGui.addCommand("Arch_CloseHoles", Arch_CloseHoles())
FoamGui.addCommand("Arch_Check", Arch_Check())
FoamGui.addCommand("Arch_Survey", Arch_Survey())
FoamGui.addCommand("Arch_ToggleIfcBrepFlag", Arch_ToggleIfcBrepFlag())
FoamGui.addCommand("Arch_Component", Arch_Component())
FoamGui.addCommand("Arch_CloneComponent", Arch_CloneComponent())
FoamGui.addCommand("Arch_IfcSpreadsheet", Arch_IfcSpreadsheet())
FoamGui.addCommand("Arch_ToggleSubs", Arch_ToggleSubs())
FoamGui.addCommand("Arch_MergeWalls", Arch_MergeWalls())
