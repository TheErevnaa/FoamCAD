# SPDX-License-Identifier: LGPL-2.1-or-later
"""Hold Rebuild: edit several sketches, then rebuild the model once (BUG-083).

Closing a native Sketcher edit recomputes the whole document. With a loft
over eight propeller sections and booleans downstream, that is a 40 s rebuild
per section -- and the rebuilds in between loft mixed section topology, which
OCC does slowly. Hold Rebuild sets the document's stock "Skip recomputes"
flag (``RecomputesFrozen``, the same one the tree's context menu toggles):
each sketch still recomputes itself when its edit closes, so it shows its new
wire, but nothing downstream does. Clicking Hold Rebuild again clears the flag
and rebuilds once. Undo stays per sketch edit, as without the hold; the
status bar says the rebuild is held for as long as it is.

FoamCAD operations run while the hold is on still rebuild and validate the
model (`foamcad.cad.handlers._recompute` forces it); the agent and MCP route
to the same result is one CAD.SKETCH.GEOMETRY.REPLACE with ``replacements``.
"""

from __future__ import annotations

import time

import FoamApp
import FoamGui

try:
    from .icon_map import icon_path
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from icon_map import icon_path  # type: ignore[no-redef]
try:
    from .native_tasks import recompute_scheduled
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from native_tasks import recompute_scheduled  # type: ignore[no-redef]
try:  # BUG-2459: display text follows the interface language
    from .i18n import tr
except ImportError:  # pragma: no cover - FoamCAD's flat module path
    from i18n import tr  # type: ignore[no-redef]

NAME = "FoamCAD_HoldRebuild"
HOLD_TIP = ("Hold Rebuild: edit several sketches (loft sections, say) without rebuilding "
            "the model after each; click again to rebuild once")
HELD_STATUS = "Rebuild held: edit the sketches, then click Hold Rebuild again to rebuild once"

_OBSERVER = []


class _SketchCloseObserver:
    """While held, a sketch whose edit closes recomputes itself (and only itself)."""

    def slotResetEdit(self, view_provider):  # noqa: N802 - FoamCAD API
        obj = getattr(view_provider, "Object", None)
        doc = getattr(obj, "Document", None)
        if getattr(obj, "TypeId", "") != "Sketcher::SketchObject" or not getattr(doc, "RecomputesFrozen", False):
            return
        from PySide import QtCore  # noqa: PLC0415

        name, doc_name = obj.Name, doc.Name
        QtCore.QTimer.singleShot(0, lambda: _recompute_sketch(doc_name, name))


def _recompute_sketch(doc_name, name):
    try:
        obj = FoamApp.getDocument(doc_name).getObject(name)
        if obj is not None:
            obj.recompute()
    except Exception as exc:  # noqa: BLE001 - the release rebuild reports it
        FoamApp.Console.PrintWarning(f"[FoamCAD] Hold Rebuild: {name} did not recompute: {exc}\n")


def _status(text):
    try:  # the held message stays until the release replaces it
        from .statusbar import say  # noqa: PLC0415

        say(text, 0 if text == tr(HELD_STATUS) else 8000)
    except Exception:  # noqa: BLE001 - the status bar is a courtesy
        pass


def hold(doc) -> None:
    """Freeze downstream recomputes of `doc`."""
    doc.RecomputesFrozen = True
    if not _OBSERVER:
        _OBSERVER.append(_SketchCloseObserver())
        FoamGui.addDocumentObserver(_OBSERVER[0])
    _status(tr(HELD_STATUS))
    FoamApp.Console.PrintMessage(f"[FoamCAD] {HELD_STATUS} ({doc.Label})\n")


def release(doc) -> None:
    """Unfreeze `doc` and rebuild it once, as the facade op DOC.RECOMPUTE (PLAN-019 P7-NAT, NF-027).

    The rebuild runs in the pool; the status line and console report the time when its result is applied.
    """
    doc.RecomputesFrozen = False
    start = time.perf_counter()

    def done(result=None):
        if result is not None and not result.succeeded and not result.needs_review:
            return  # BUG-5010: not rebuilt; `invoke` has said why, and "Rebuilt" would hide it
        seconds = time.perf_counter() - start
        broken = [o.Label for o in doc.Objects if "Invalid" in (getattr(o, "State", None) or ())]
        _status(tr("Rebuilt {Label} once in {seconds:.1f} s").format(Label=doc.Label, seconds=seconds))
        FoamApp.Console.PrintMessage(f"[FoamCAD] Rebuilt {doc.Label} once in {seconds:.1f} s\n")
        if broken:
            FoamApp.Console.PrintWarning(f"[FoamCAD] Rebuild left invalid: {', '.join(broken)}\n")

    recompute_scheduled(doc, then=done)


class HoldRebuild:
    def GetResources(self):  # noqa: N802 - FoamCAD API
        # ForEdit: the hold is set and released from inside an open sketch too.
        return {"MenuText": tr("Hold Rebuild"), "ToolTip": HOLD_TIP, "Pixmap": icon_path("refresh"),
                "CmdType": "ForEdit"}

    def IsActive(self):  # noqa: N802 - FoamCAD API
        return FoamApp.ActiveDocument is not None

    def Activated(self):  # noqa: N802 - FoamCAD API
        doc = FoamApp.ActiveDocument
        if doc is None:
            return
        if not doc.RecomputesFrozen:
            hold(doc)  # an open sketch stays open; its Close will not rebuild
            return
        gui_doc = FoamGui.getDocument(doc.Name)
        in_edit = gui_doc.getInEdit() if gui_doc is not None else None
        if getattr(getattr(in_edit, "Object", None), "TypeId", "") == "Sketcher::SketchObject":
            # Keeps the edit, as Close does; still held, so it does not rebuild.
            FoamGui.runCommand("Sketcher_LeaveSketch")
        release(doc)


COMMANDS = {
    "FoamCAD_HoldRebuild": HoldRebuild,
}
