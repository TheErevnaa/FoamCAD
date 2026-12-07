# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1001: the BIM tab's journaled creation commands (one per ``CAD.BIM.*`` tool, options panel in ``bim_panel``).

Unlike the stock Arch buttons next to them these are facade operations: one undo step, a journal entry and an MCP
tool each. The panel's fields and parameters are the table in ``bim_panel.TOOLS``.
"""

from __future__ import annotations

try:  # pragma: no cover - whichever layout the runtime uses
    from .commands import _FoamCADCommand
except ImportError:  # pragma: no cover
    from commands import _FoamCADCommand  # type: ignore[no-redef]


def _register_edits():  # PLAN-021 A5-27 / A5-35: Edit Feature on a committed item opens its edit form
    try:
        from .bim_panel import register_edits
    except ImportError:  # pragma: no cover - a session without the GUI side
        return
    register_edits()


_register_edits()


class _BimCreate(_FoamCADCommand):
    tool_id = ""

    def Activated(self):  # pragma: no cover - requires a GUI session
        try:
            from .bim_panel import show_bim_panel  # noqa: PLC0415
        except ImportError:
            from bim_panel import show_bim_panel  # type: ignore  # noqa: PLC0415
        show_bim_panel(self.tool_id)


class BimLevel(_BimCreate):
    operation_id = "CAD.BIM.LEVEL"
    tool_id = "Level"
    icon_key = "bimlevel"
    menu_text = "Level"
    tool_tip = "Create a building storey at an elevation (journaled: one undo step, also available to MCP)"


class BimWall(_BimCreate):
    operation_id = "CAD.BIM.WALL"
    tool_id = "Wall"
    icon_key = "bimwall"
    menu_text = "Wall"
    tool_tip = "Create a straight wall from start and end points (journaled: one undo step, also available to MCP)"


class BimColumn(_BimCreate):
    operation_id = "CAD.BIM.STRUCTURE"
    tool_id = "Column"
    icon_key = "bimcolumn"
    menu_text = "Column"
    tool_tip = "Create a column (journaled: one undo step, also available to MCP)"


class BimBeam(_BimCreate):
    operation_id = "CAD.BIM.STRUCTURE"
    tool_id = "Beam"
    icon_key = "bimbeam"
    menu_text = "Beam"
    tool_tip = "Create a beam between two points (journaled: one undo step, also available to MCP)"


class BimSlab(_BimCreate):
    operation_id = "CAD.BIM.STRUCTURE"
    tool_id = "Slab"
    icon_key = "bimslab"
    menu_text = "Slab"
    tool_tip = "Create a floor slab (journaled: one undo step, also available to MCP)"


class BimWindow(_BimCreate):
    operation_id = "CAD.BIM.OPENING"
    tool_id = "Window"
    icon_key = "bimwindow"
    menu_text = "Window"
    tool_tip = "Set a window into a straight wall (journaled: one undo step, also available to MCP)"


class BimDoor(_BimCreate):
    operation_id = "CAD.BIM.OPENING"
    tool_id = "Door"
    icon_key = "bimdoor"
    menu_text = "Door"
    tool_tip = "Set a door into a straight wall (journaled: one undo step, also available to MCP)"


class BimSpace(_BimCreate):
    operation_id = "CAD.BIM.SPACE"
    tool_id = "Space"
    icon_key = "bimspace"
    menu_text = "Space"
    tool_tip = "Create a room volume bounded by walls and slabs (journaled: one undo step, also available to MCP)"


class BimRoof(_BimCreate):
    operation_id = "CAD.BIM.ROOF"
    tool_id = "Roof"
    icon_key = "bimroof"
    menu_text = "Roof"
    tool_tip = "Create a sloped roof over a closed outline (journaled: one undo step, also available to MCP)"


class BimStairs(_BimCreate):
    operation_id = "CAD.BIM.STAIRS"
    tool_id = "Stairs"
    icon_key = "bimstairs"
    menu_text = "Stairs"
    tool_tip = "Create a straight flight of stairs (journaled: one undo step, also available to MCP)"


class BimSectionPlane(_BimCreate):
    operation_id = "CAD.BIM.SECTION_PLANE"
    tool_id = "SectionPlane"
    icon_key = "bimsection"
    menu_text = "Section Plane"
    tool_tip = "Create a section plane (journaled: one undo step, also available to MCP)"


class BimProject(_BimCreate):
    operation_id = "CAD.BIM.HIERARCHY"
    tool_id = "Project"
    icon_key = "bimproject"
    menu_text = "Project"
    tool_tip = "Create a project container (journaled: one undo step, also available to MCP)"


class BimSite(_BimCreate):
    operation_id = "CAD.BIM.HIERARCHY"
    tool_id = "Site"
    icon_key = "bimsite"
    menu_text = "Site"
    tool_tip = "Create a site container (journaled: one undo step, also available to MCP)"


class BimBuilding(_BimCreate):
    operation_id = "CAD.BIM.HIERARCHY"
    tool_id = "Building"
    icon_key = "bimbuilding"
    menu_text = "Building"
    tool_tip = "Create a building container (journaled: one undo step, also available to MCP)"


class BimGrid(_BimCreate):
    operation_id = "CAD.BIM.GRID"
    tool_id = "Grid"
    icon_key = "bimgrid"
    menu_text = "Grid"
    tool_tip = "Create an orthogonal structural grid (journaled: one undo step, also available to MCP)"


COMMANDS: dict[str, type] = {
    "FoamCAD_BimLevel": BimLevel,
    "FoamCAD_BimWall": BimWall,
    "FoamCAD_BimColumn": BimColumn,
    "FoamCAD_BimBeam": BimBeam,
    "FoamCAD_BimSlab": BimSlab,
    "FoamCAD_BimWindow": BimWindow,
    "FoamCAD_BimDoor": BimDoor,
    "FoamCAD_BimSpace": BimSpace,
    "FoamCAD_BimRoof": BimRoof,
    "FoamCAD_BimStairs": BimStairs,
    "FoamCAD_BimSectionPlane": BimSectionPlane,
    "FoamCAD_BimProject": BimProject,
    "FoamCAD_BimSite": BimSite,
    "FoamCAD_BimBuilding": BimBuilding,
    "FoamCAD_BimGrid": BimGrid,
}
