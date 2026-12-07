# SPDX-License-Identifier: LGPL-2.1-or-later
"""IO-5: File > Pack and Go and Missing References (the panel is ``pack_and_go_dialog``).

The work is ``DOC.PACK_AND_GO``, ``DOC.REFERENCES.QUERY`` and ``DOC.REFERENCES.LOCATE`` through the facade.
Both are available once the document has a file: the planner reads the saved file and its linked files.
"""

from __future__ import annotations

import FoamApp

try:
    from Gui.commands import _FoamCADCommand
except ImportError:  # pragma: no cover - depends on how FoamCAD loaded us
    from commands import _FoamCADCommand  # type: ignore[no-redef]


def _has_file() -> bool:
    doc = FoamApp.ActiveDocument
    return doc is not None and bool(getattr(doc, "FileName", ""))


class PackAndGo(_FoamCADCommand):
    operation_id = "DOC.PACK_AND_GO"
    menu_text = "Pack and Go..."
    tool_tip = ("Copy this document and every document it links into one folder, with the links rewritten so the "
                "folder can be moved or sent. Needs a saved document; the originals are not changed")
    icon_key = "packandgo"

    def IsActive(self):  # noqa: N802 - FoamCAD API
        return _has_file()

    def Activated(self):  # noqa: N802 - FoamCAD API  # pragma: no cover - GUI
        try:
            from . import pack_and_go_dialog
        except ImportError:
            import pack_and_go_dialog  # type: ignore[no-redef]
        pack_and_go_dialog.open_pack_dialog()


class MissingReferences(_FoamCADCommand):
    operation_id = "DOC.REFERENCES.QUERY"
    menu_text = "Missing References..."
    tool_tip = ("List the linked files this document cannot find and re-point each to the right file "
                "(Locate...) or find them all in a folder. Needs a saved document")
    icon_key = "missingrefs"

    def IsActive(self):  # noqa: N802 - FoamCAD API
        return _has_file()

    def Activated(self):  # noqa: N802 - FoamCAD API  # pragma: no cover - GUI
        try:
            from . import pack_and_go_dialog
        except ImportError:
            import pack_and_go_dialog  # type: ignore[no-redef]
        pack_and_go_dialog.open_missing_dialog()


COMMANDS = {"FoamCAD_PackAndGo": PackAndGo, "FoamCAD_MissingReferences": MissingReferences}
