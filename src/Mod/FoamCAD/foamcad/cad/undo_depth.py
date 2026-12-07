# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-242: give a Facade-driven document the user's undo depth.

A GUI document reads the stock ``MaxUndoSize`` preference when it is created;
a console (headless or agent) document stayed at 20 steps. Lives in the
``cad`` adapter package because it reads a FoamCAD preference (3.2 boundary).
Needs the FoamCAD core's ``MaxUndoStackSize`` binding; without it, or without
a FoamCAD runtime, nothing changes.

FoamCAD's default depth (100) is not a fallback here: `support.defaults`
seeds ``MaxUndoSize`` at startup when the user has no value, so the GUI
document, this console path and the Preferences spin box all read the same
stored number. The fallback stays FoamCAD's 20, the one `Gui::Document` uses.
"""

from __future__ import annotations


def apply_undo_depth(document) -> None:
    if not hasattr(document, "MaxUndoStackSize"):
        return
    try:
        import FoamApp
    except ImportError:
        return
    depth = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Document").GetInt("MaxUndoSize", 20)
    if depth >= 1:
        document.MaxUndoStackSize = depth
