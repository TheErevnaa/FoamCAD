# SPDX-License-Identifier: LGPL-2.1-or-later
"""CR-07 / Q06: the Master Layout commands (Parameters tab, Master Layout group).

Each command is one ``CAD.LAYOUT.*`` operation; the work is ``panel_layout`` (dock and dialogs) through
``commands.invoke``. Update runs the operation directly: one press, one undo step.
"""

from __future__ import annotations

try:
    from Gui.commands import _FoamCADCommand
except ImportError:  # pragma: no cover - depends on how FoamCAD loaded us
    from commands import _FoamCADCommand  # type: ignore[no-redef]


def _panel():
    try:
        from . import panel_layout
    except ImportError:  # pragma: no cover
        import panel_layout  # type: ignore[no-redef]
    return panel_layout


class _LayoutCommand(_FoamCADCommand):
    entry_point = ""

    def Activated(self):  # pragma: no cover - GUI
        _panel().entry_points()[self.entry_point]()


class LayoutPublish(_LayoutCommand):
    operation_id = "CAD.LAYOUT.PUBLISH"
    menu_text = "Publish Interface..."
    tool_tip = ("Publish the selected datum plane, datum point, sketch curves or a parameter under a name "
                "so parts in other documents can use it")
    icon_key = "layoutpublish"
    entry_point = "publish"


class LayoutUnpublish(_LayoutCommand):
    operation_id = "CAD.LAYOUT.UNPUBLISH"
    menu_text = "Unpublish Interface"
    tool_tip = "Withdraw a published interface; parts that use it keep their geometry and are flagged missing"
    icon_key = "layoutunpublish"
    entry_point = "unpublish"


class LayoutConsume(_LayoutCommand):
    operation_id = "CAD.LAYOUT.CONSUME"
    menu_text = "Use Master Interface..."
    tool_tip = "Take a published interface from a saved master document into this part"
    icon_key = "layoutconsume"
    entry_point = "consume"


class LayoutUpdate(_LayoutCommand):
    operation_id = "CAD.LAYOUT.UPDATE"
    menu_text = "Update from Master"
    tool_tip = ("Re-read the master documents: automatic links follow them, manual and frozen links are left "
                "as they are; a missing or cyclic source keeps its last geometry and is flagged")
    icon_key = "layoutupdate"
    entry_point = "update"


class LayoutMode(_LayoutCommand):
    operation_id = "CAD.LAYOUT.UPDATE_MODE"
    menu_text = "Update Mode..."
    tool_tip = "Set the selected link to automatic, manual or frozen"
    icon_key = "layoutmode"
    entry_point = "mode"


class LayoutWhereUsed(_LayoutCommand):
    operation_id = "CAD.LAYOUT.WHERE_USED"
    menu_text = "Master Layout Panel"
    tool_tip = "Show what this document publishes, who uses it, and the state of every link it consumes"
    icon_key = "layoutpanel"
    entry_point = "where_used"  # PLAN-024 W3-H (BUG-2981): the Search form, then the facade's answer


class LayoutRepair(_LayoutCommand):
    operation_id = "CAD.LAYOUT.REPAIR"
    menu_text = "Repair Link..."
    tool_tip = "Locate a moved master, re-point a link at another file or interface, or break it"
    icon_key = "layoutrepair"
    entry_point = "repair"


COMMANDS = {
    "FoamCAD_LayoutPublish": LayoutPublish,
    "FoamCAD_LayoutUnpublish": LayoutUnpublish,
    "FoamCAD_LayoutConsume": LayoutConsume,
    "FoamCAD_LayoutUpdate": LayoutUpdate,
    "FoamCAD_LayoutMode": LayoutMode,
    "FoamCAD_LayoutWhereUsed": LayoutWhereUsed,
    "FoamCAD_LayoutRepair": LayoutRepair,
}


# --------------------------------------------------- automatic links on open (BUG-701)

_OPEN_REFRESH = []


def refresh_opened(document) -> list:  # pragma: no cover - GUI
    """Refresh the automatic layout links of a just-opened document whose master changed (CAD.LAYOUT.UPDATE).

    Read first (``layout.stale_links``), so a document with nothing stale is not touched and stays clean.
    Returns the stale link names sent for refresh; the refresh itself may still be running in a worker (2D.2).
    """
    from foamcad.cad import layout  # noqa: PLC0415

    try:
        stale = layout.stale_links(document)
    except Exception as exc:  # noqa: BLE001 - an unreadable master must never block opening a document
        import FoamApp  # noqa: PLC0415

        FoamApp.Console.PrintWarning("[FoamCAD] %s: cannot check layout links: %s\n" % (document.Name, exc))
        return []
    if not stale:
        return []
    import FoamApp  # noqa: PLC0415

    def done(result):   # 2D.2: once its worker ends
        if getattr(result, "succeeded", False):
            FoamApp.Console.PrintMessage("[FoamCAD] %s: %d automatic layout link(s) refreshed from their masters: "
                                         "%s\n" % (document.Name, len(stale), ", ".join(stale)))

    previous = FoamApp.ActiveDocument
    FoamApp.setActiveDocument(document.Name)
    try:
        _panel().invoke("CAD.LAYOUT.UPDATE", then=done)
    finally:
        if previous is not None and previous.Name in FoamApp.listDocuments():
            FoamApp.setActiveDocument(previous.Name)
    return stale


class _OpenRefresh:  # pragma: no cover - GUI
    """Gui observer: the first time a document is activated (the Python observer has no finish-restore slot).

    Each document is looked at once per open; closing it forgets it, so the next open looks again.
    """

    def __init__(self):
        self.seen = set()

    def slotActivateDocument(self, view_document):  # noqa: N802 - FoamCAD API
        try:
            name = view_document.Document.Name
        except (AttributeError, RuntimeError):
            return
        if name in self.seen:
            return
        self.seen.add(name)
        try:
            from PySide6 import QtCore  # noqa: PLC0415
        except ImportError:
            from PySide import QtCore  # type: ignore  # noqa: PLC0415

        def later():
            import FoamApp  # noqa: PLC0415

            doc = FoamApp.listDocuments().get(name)
            if doc is not None:
                try:
                    refresh_opened(doc)
                except Exception as exc:  # noqa: BLE001 - never break opening a document, but say why
                    FoamApp.Console.PrintWarning("[FoamCAD] %s: layout refresh on open failed: %s\n" % (name, exc))

        QtCore.QTimer.singleShot(0, later)

    def slotDeletedDocument(self, view_document):  # noqa: N802 - FoamCAD API
        try:
            self.seen.discard(view_document.Document.Name)
        except (AttributeError, RuntimeError):
            pass


def install_open_refresh() -> None:  # pragma: no cover - GUI
    """Observe document activation so automatic links follow their master on open, not only on Update."""
    if _OPEN_REFRESH:
        return
    import FoamGui  # noqa: PLC0415

    _OPEN_REFRESH.append(_OpenRefresh())
    FoamGui.addDocumentObserver(_OPEN_REFRESH[0])
