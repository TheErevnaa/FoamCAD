# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live-Qt evidence for A6-03 (PLAN-021 lane 3E): Name Surface is a pick / type / Enter loop.

Fixture: a 10 mm box, nothing selected. Driven with the registered command and real key events:

  N1  FoamCAD_NameSurface opens with nothing selected (it used to refuse) and its Faces box is picking;
  N2  a pick of Box.Face1 lands in the Faces box; typing Inlet in Display name and pressing Return creates
      the region Inlet on Box.Face1 (one undo step);
  N3  the form stayed open (2B loop tool, reset=True) with an empty Faces box and cleared names;
  N4  picking Box.Face2, typing Outlet + Return creates the second region without reopening anything;
  N5  the Lock after review box is enabled;
  N6  no modal dialog opened;
  N7  (A6-01) picking Box.Face3 and typing Top without Enter, then switching to Split Region, creates Top.

Run:  python Distribution/gui_evidence.py --script Test/name_surface_loop_gui_check.py
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import FoamApp  # noqa: E402
import FoamGui  # noqa: E402
import Part  # noqa: E402
from job_wait import wait_idle  # noqa: E402
from PySide6 import QtCore, QtTest, QtWidgets  # noqa: E402

Q = QtCore.Qt
_failures = []
_modal_seen = []


def check(condition, description):
    print("  [%s] %s" % ("PASS" if condition else "FAIL", description), flush=True)
    if not condition:
        _failures.append(description)
    return bool(condition)


def settle(seconds=0.5):
    app = QtWidgets.QApplication.instance()
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        modal = app.activeModalWidget()
        if modal is not None:
            _modal_seen.append(modal.windowTitle())
        time.sleep(0.02)
    wait_idle()


def form():
    for dock in FoamGui.getMainWindow().findChildren(QtWidgets.QDockWidget, "FoamCADOptions"):
        if dock.isVisible() and getattr(dock, "_foamcad_tool_id", "") == "Name Surface":
            return dock
    return None


def pick_box(dock):
    return dock.findChild(QtWidgets.QWidget, "FoamCADPickBox_members") if dock is not None else None


def box_text(dock):
    box = pick_box(dock)
    if box is None:
        return None
    text = getattr(box, "text", None) or getattr(box, "toPlainText", None)
    return str(text()) if text is not None else ""


def name_and_enter(dock, text):
    edit = dock._foamcad_fields["name"][0]
    edit.setFocus()
    edit.selectAll()
    QtTest.QTest.keyClicks(edit, text)
    QtTest.QTest.keyClick(edit, Q.Key_Return)
    settle(1.0)


def main():
    from Gui.commands import session

    doc = FoamApp.newDocument("NameSurfaceLoop")
    box = doc.addObject("Part::Feature", "Box")
    box.Shape = Part.makeBox(10, 10, 10)
    doc.recompute()
    settle(0.3)

    def regions():
        return {r["display_name"]: sorted(m.split("#", 1)[-1] for m in r.get("members", ()))
                for r in session(doc).named_regions()}

    FoamGui.Selection.clearSelection()
    from Gui import options_host as _od1
    _od1.launched(True)  # OD-1: as started by a double click, to go on
    FoamGui.runCommand("FoamCAD_NameSurface", 0)
    settle(0.6)
    dock = form()
    check(dock is not None, "N1 Name Surface opens with nothing selected")
    if dock is None:
        return finish(doc)
    check(pick_box(dock) is not None, "N1 the form has a Faces pick box (FoamCADPickBox_members)")
    lock = dock._foamcad_fields.get("lock_after_review", (None,))[0]
    check(lock is not None and lock.isEnabled(), "N5 Lock after review is enabled")

    FoamGui.Selection.addSelection(doc.Name, "Box", "Face1")
    settle(0.4)
    check("Box.Face1" in (box_text(dock) or ""), "N2 the view pick lands in the Faces box: %r" % box_text(dock))
    undo = doc.UndoCount
    name_and_enter(dock, "Inlet")
    check(regions().get("Inlet") == ["Box.Face1"], "N2 Enter creates Inlet on Box.Face1: %s" % regions())
    check(doc.UndoCount == undo + 1, "N2 one undo step (%d -> %d)" % (undo, doc.UndoCount))

    dock = form()
    check(dock is not None, "N3 the tool is open again for the next region")
    if dock is None:
        return finish(doc)
    name = dock._foamcad_fields["name"][0].text()
    export = dock._foamcad_fields["export_name"][0].text()
    check(not (box_text(dock) or "").strip(), "N3 the Faces box starts empty: %r" % box_text(dock))
    check(name == "" and export == "", "N3 the names are cleared (empty names it Surface N): %r %r" % (name, export))

    FoamGui.Selection.addSelection(doc.Name, "Box", "Face2")
    settle(0.4)
    name_and_enter(dock, "Outlet")
    check(regions().get("Outlet") == ["Box.Face2"], "N4 the second region Outlet is on Box.Face2: %s" % regions())
    check(form() is not None, "N4 the loop is still open")

    # A6-01: a typed value is applied when the user leaves the tool, not only on Enter.
    dock = form()
    if dock is not None:
        FoamGui.Selection.addSelection(doc.Name, "Box", "Face3")
        settle(0.4)
        edit = dock._foamcad_fields["name"][0]
        edit.setFocus()
        edit.selectAll()
        QtTest.QTest.keyClicks(edit, "Top")
        settle(0.3)
        FoamGui.runCommand("FoamCAD_SplitRegion", 0)  # switching tools leaves Name Surface
        settle(1.0)
        check(regions().get("Top") == ["Box.Face3"], "N7 switching tools applies the typed name (A6-01): %s"
              % regions())
        for other in FoamGui.getMainWindow().findChildren(QtWidgets.QDockWidget, "FoamCADOptions"):
            if other.isVisible() and getattr(other, "_foamcad_tool_id", "") != "Name Surface":
                QtTest.QTest.keyClick(other, Q.Key_Escape)
                settle(0.3)
    return finish(doc)


def finish(doc):
    check(not _modal_seen, "N6 no modal dialog opened: %s" % sorted(set(_modal_seen)))
    dock = form()
    if dock is not None:
        QtTest.QTest.keyClick(dock, Q.Key_Escape)
        settle(0.3)
    FoamApp.closeDocument(doc.Name)
    print()
    print("NAME SURFACE LOOP GUI CHECK: %s" % ("FAILED (%d)" % len(_failures) if _failures else "ALL CHECKS PASSED"))
    return 1 if _failures else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    _code = main()
    if __name__ == "__main__":
        raise SystemExit(_code)
