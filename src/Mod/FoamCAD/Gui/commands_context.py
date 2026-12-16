# SPDX-License-Identifier: LGPL-2.1-or-later
"""B8 / AS-10: the Edit in Context commands (Assembly tab, In context group).

The work is ``context_edit`` (session, bar, card, panel) through ``commands.invoke`` on ``CAD.CONTEXT.*``.
Edit in Context toggles: pressed on the part being edited it returns to the assembly.
"""

from __future__ import annotations

import FoamApp

try:
    from Gui.commands import _FoamCADCommand
except ImportError:  # pragma: no cover - depends on how FoamCAD loaded us
    from commands import _FoamCADCommand  # type: ignore[no-redef]


def _ui():
    try:
        from . import context_edit
    except ImportError:  # pragma: no cover
        import context_edit  # type: ignore[no-redef]
    return context_edit


def _open_part():
    try:
        from . import open_part
    except ImportError:  # pragma: no cover
        import open_part  # type: ignore[no-redef]
    return open_part


class _ContextCommand(_FoamCADCommand):
    def IsActive(self):
        return FoamApp.ActiveDocument is not None


class ContextEdit(_ContextCommand):
    operation_id = ""
    menu_text = "Edit in Context"
    tool_tip = ("Edit the selected part in place inside its assembly: siblings are shown ghosted and may be "
                "referenced only through controlled references. Esc returns to the assembly.")
    icon_key = "ctxedit"

    def Activated(self):  # pragma: no cover - GUI
        ui = _ui()
        if ui.active() is not None and ui.selected_occurrence() in (None, ui.host_object()):
            ui.exit_context()
        else:
            ui.enter()


class OpenPart(_ContextCommand):
    operation_id = ""
    menu_text = "Open Part"
    tool_tip = ("Open the file the selected component's part is stored in, in its own tab. Save it and return: the "
                "assembly and every copy of the part are updated.")
    icon_key = "openpart"  # PLAN-035 A3: its own icon

    def IsActive(self):  # pragma: no cover - GUI
        if FoamApp.ActiveDocument is None:
            return False
        part = _open_part()
        link = part.selected_component()
        return link is not None and part.external(link)

    def Activated(self):  # pragma: no cover - GUI
        part = _open_part()
        part.open_component(part.selected_component())


class ContextExit(_ContextCommand):
    operation_id = ""
    menu_text = "Exit Context"
    tool_tip = "Return to the assembly (Esc)"
    icon_key = "ctxexit"

    def Activated(self):  # pragma: no cover - GUI
        _ui().exit_context()


class ContextReference(_ContextCommand):
    operation_id = "CAD.CONTEXT.REFERENCE"
    menu_text = "Reference Sibling Face…"
    tool_tip = ("Take the picked face of another occurrence into the part being edited, as a controlled "
                "reference with a version and an update mode; optionally start a sketch on it")
    icon_key = "ctxref"

    def Activated(self):  # pragma: no cover - GUI
        _ui().reference_card()


class ContextUpdate(_ContextCommand):
    operation_id = "CAD.CONTEXT.UPDATE"
    menu_text = "Update Context References"
    tool_tip = ("Re-read the siblings: automatic references follow them, manual and frozen ones are left as "
                "they are; a deleted sibling or lost face keeps the last geometry and is flagged")
    icon_key = "ctxupdate"

    def Activated(self):  # pragma: no cover - GUI
        _ui().update_form()  # BUG-2988: names and force are on its form


class ContextPanel(_ContextCommand):
    operation_id = "CAD.CONTEXT.WHERE_USED"
    menu_text = "Context References"
    tool_tip = "Show every in-context reference with its state and update mode"
    icon_key = "ctxpanel"

    def Activated(self):  # pragma: no cover - GUI
        _ui().show_panel()


COMMANDS = {
    "FoamCAD_ContextEdit": ContextEdit,
    "FoamCAD_OpenPart": OpenPart,
    "FoamCAD_ContextExit": ContextExit,
    "FoamCAD_ContextReference": ContextReference,
    "FoamCAD_ContextUpdate": ContextUpdate,
    "FoamCAD_ContextPanel": ContextPanel,
}
