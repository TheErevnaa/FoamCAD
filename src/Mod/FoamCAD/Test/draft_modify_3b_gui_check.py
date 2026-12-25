# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 A3-23 / A3-24 / A3-25: quick Trim/Extend, the Draft Fillet card and grips on selection (live GUI).

    python Distribution/gui_evidence.py --script Test/draft_modify_3b_gui_check.py --json <out>

A3-23: with nothing selected, Draft_Trimex is started; a click near the end of line A (0,0)-(10,0) trims it to
the crossing with line C at x=6 (one undo step), the tool stays armed, and a second click extends A to line B at
x=16. A3-24: Draft_Fillet starts with nothing selected and opens the Options card; two edges picked in the view
fill its Edges box, the ghost is drawn, Done makes one Fillet object in one undo step, the originals stay
("Delete original objects" off). A3-25 as amended by BUG-2938 (PLAN-024 W1-B): selecting a Draft line starts no
tool, on the Drafting tab or any other (the auto-started Edit blocked Hatch, OrthoArray and Add to Layer); Edit runs
from its button or a double-click. The old assertion "selecting starts Draft_Edit" was reversed on purpose.
Whether the product installed each patch (not this check) is recorded and checked.
"""

import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import importlib.util
import time
from pathlib import Path

import FoamApp
import FoamGui
from FoamApp import Vector as V
import shiboken6
from PySide6 import QtCore, QtTest, QtWidgets

from job_wait import wait_idle

_THIS = Path(__file__).resolve().parent
_failures = []


def check(condition, text):
    condition = bool(condition)
    print("  [%s] %s" % ("PASS" if condition else "FAIL", text), flush=True)
    if not condition:
        _failures.append(text)
    return condition


def wait(ms=250):
    QtTest.QTest.qWait(ms)


def settled(ms=300):
    """BUG-2604: DRAFT.MODIFY is scheduled (PLAN-019 P3): read the model once its job has ended, not after a fixed
    time (b8: the trim landed after the 1.5 s wait, so the extend click met the untrimmed line)."""
    wait(ms)
    check(wait_idle(120.0), "the scheduled edit ended")


def _live():
    spec = importlib.util.spec_from_file_location("a3_live_pointer", str(_THIS / "live_pointer_drag_check.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def click(live, view, vp, world):
    pos = live.to_qt(view, vp, world)
    live.send(vp, QtCore.QEvent.MouseMove, pos, QtCore.Qt.NoButton)
    wait(150)
    live.press(vp, pos)
    live.release(vp, pos)
    wait(300)


def active_name():
    command = getattr(FoamApp, "activeDraftCommand", None)
    return getattr(command, "featureName", None) if command is not None else None


def armed_within(name, ms=5000):
    """The re-arm after a quick trim is posted once the job's result is in (`_rearm_trim`, a 0 ms timer): wait for it,
    events running, instead of reading the moment the scheduler is idle. The active tool's name at the end."""
    deadline = time.monotonic() + ms / 1000.0
    while active_name() != name and time.monotonic() < deadline:
        wait(50)
    return active_name()


def end_x(obj):
    return round(obj.Placement.multVec(obj.Points[-1]).x, 4)


def options_dock():
    return FoamGui.getMainWindow().findChild(QtWidgets.QDockWidget, "FoamCADOptions")


def main():
    live = _live()
    FoamGui.getMainWindow().resize(1600, 1000)
    record = {}
    doc = FoamApp.newDocument("A3DraftModify")
    try:
        wait(2500)  # the ribbon imports DraftTools about a second after the first document (D-09)
        if "Draft_Trimex" not in FoamGui.listCommands():
            import DraftTools  # noqa: F401
        import Draft
        import WorkingPlane
        from draftguitools import gui_fillets, gui_layers, gui_trimex
        from draftutils import params

        record["installed"] = {
            "quick_trim": bool(getattr(gui_trimex.Trimex, "_foamcad_quick_installed", False)),
            "fillet_card": bool(getattr(gui_fillets.Fillet, "_foamcad_routed", False)),
            "layer_name_step": bool(getattr(gui_layers.Layer, "_foamcad_routed", False)),
        }
        check(all(record["installed"].values()), "the product installed the Draft patches (%s)" % record["installed"])
        if not all(record["installed"].values()):
            from Gui.commands_drafting import install_draft_helpers
            install_draft_helpers()
        WorkingPlane.get_working_plane().set_to_top()
        line_a = Draft.make_line(V(0, 0, 0), V(10, 0, 0))
        Draft.make_line(V(6, -5, 0), V(6, 5, 0))
        Draft.make_line(V(16, -5, 0), V(16, 5, 0))
        side_d = Draft.make_line(V(0, 30, 0), V(10, 30, 0))
        side_e = Draft.make_line(V(10, 30, 0), V(10, 40, 0))
        doc.recompute()
        view = FoamGui.activeDocument().activeView()
        view.viewTop()
        view.fitAll()
        wait(600)
        _gv, vp = live.viewport()
        if not check(vp is not None, "3D viewport is available"):
            return 1

        # A3-23 quick trim / extend
        FoamGui.Selection.clearSelection()
        undo0 = len(doc.UndoNames)
        from Gui import options_host as _od1
        _od1.launched(True)  # OD-1: as started by a double click, to go on
        FoamGui.runCommand("Draft_Trimex", 0)
        wait(500)
        click(live, view, vp, (9.0, 0.0, 0.0))
        settled()
        record["trim"] = {"end_x": end_x(line_a), "undo": list(doc.UndoNames[:3]), "active": active_name()}
        check(abs(end_x(line_a) - 6.0) < 1e-3, "one click trimmed A to the crossing at x=6 (end x %s)" % end_x(line_a))
        check(len(doc.UndoNames) - undo0 == 1, "the trim is one undo step (%s)" % doc.UndoNames[:3])
        armed = armed_within("Trimex")
        check(armed == "Trimex", "Trim/Extend is armed again (%s)" % armed)
        click(live, view, vp, (5.0, 0.0, 0.0))
        settled()
        record["extend"] = {"end_x": end_x(line_a), "undo": list(doc.UndoNames[:3])}
        check(abs(end_x(line_a) - 16.0) < 1e-3, "a second click extended A to the line at x=16 (end x %s)" % end_x(line_a))
        check(len(doc.UndoNames) - undo0 == 2, "the extend is one more undo step (%s)" % doc.UndoNames[:3])
        QtTest.QTest.keyClick(vp, QtCore.Qt.Key_Escape)
        wait(400)
        check(active_name() is None, "Esc ends Trim/Extend (%s)" % active_name())

        # A3-24 the Fillet card
        params.set_param("FilletRadius", 2.0)
        FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/FoamCAD").SetBool("DraftFilletReplaces", False)
        FoamGui.Selection.clearSelection()
        undo1 = len(doc.UndoNames)
        before = {o.Name for o in doc.Objects}
        FoamGui.runCommand("Draft_Fillet", 0)
        wait(600)
        dock = options_dock()
        check(dock is not None and dock.isVisible(), "Fillet with nothing selected opens the Options card")
        box = dock.findChild(QtWidgets.QLineEdit, "FoamCADPickBox_edges") if dock is not None else None
        check(box is not None, "the card has an Edges pick box")
        # BUG-2604: a bool field's check box carries no text; its row label is its accessible name
        checks = [w.text() or w.accessibleName() for w in dock.findChildren(QtWidgets.QCheckBox)] if dock is not None else []
        record["fillet_checkboxes"] = checks
        check(any("Delete original" in t for t in checks), "the card offers Delete original objects (%s)" % checks)
        click(live, view, vp, (4.0, 30.0, 0.0))
        click(live, view, vp, (10.0, 36.0, 0.0))
        wait(600)
        record["fillet_picks"] = box.text() if box is not None else None
        check(box is not None and box.text().count("Edge") == 2, "two edges were picked in the view (%s)" % record["fillet_picks"])
        from Gui import sketch_tools
        check(sketch_tools._GHOST["node"] is not None, "the fillet ghost is drawn before Done")
        done = [b for b in dock.findChildren(QtWidgets.QPushButton) if b.text() == "Done"] if dock is not None else []
        if check(bool(done), "the card has Done"):
            done[0].click()
            settled()
        new = [o for o in doc.Objects if o.Name not in before]
        record["fillet_new"] = [(o.Name, getattr(getattr(o, "Proxy", None), "Type", "")) for o in new]
        check([t for _n, t in record["fillet_new"]] == ["Fillet"], "Done made one Fillet (%s)" % record["fillet_new"])
        check(len(doc.UndoNames) - undo1 == 1, "the fillet is one undo step (%s)" % doc.UndoNames[:3])
        check(doc.getObject(side_d.Name) is not None and doc.getObject(side_e.Name) is not None,
              "the originals stay with Delete original objects off")
        check(sketch_tools._GHOST["node"] is None, "the ghost is gone after Done")
        # BUG-2604: Done closes the card, and the dock may be deleted with it
        if dock is not None and shiboken6.isValid(dock) and dock.isVisible():
            QtTest.QTest.keyClick(dock, QtCore.Qt.Key_Escape)
            wait(300)

        # A3-25 grips on selection
        from Gui.commands_drafting import select_drafting_tab
        record["drafting_tab"] = select_drafting_tab()
        wait(400)
        FoamGui.Selection.clearSelection()
        wait(300)
        FoamGui.Selection.addSelection(doc.Name, line_a.Name)
        wait(800)
        record["grips"] = {"active": active_name(), "selection": [o.Name for o in FoamGui.Selection.getSelection()]}
        # BUG-2938 (PLAN-024 W1-B): reversed from "starts its handles"; a selection must not start Draft_Edit
        check(active_name() is None, "selecting one line on the Drafting tab starts no tool (%s)" % active_name())
        check(record["grips"]["selection"] == [line_a.Name], "the line stays selected (%s)" % record["grips"]["selection"])
        FoamGui.Selection.clearSelection()
        wait(800)
        tabs = FoamGui.getMainWindow().findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")
        if tabs is not None:
            tabs.setCurrentIndex(0)
            wait(400)
        FoamGui.Selection.addSelection(doc.Name, line_a.Name)
        wait(800)
        check(active_name() is None, "on another tab a selection starts no handles (%s)" % active_name())
        FoamGui.Selection.clearSelection()

        # A3-13 / A3-22 the Layer Manager in the Options dock: modeless, Make Current, Cancel and Esc release it
        from Gui import commands_drafting
        walls = Draft.make_layer("Walls")
        doc.recompute()
        for way_out in ("Cancel", "Esc"):
            FoamGui.runCommand("Draft_LayerManager", 0)
            wait(800)
            dock = options_dock()
            hosted = commands_drafting._HOSTED.get("LayerManager")
            tree = dock.findChild(QtWidgets.QTreeView, "tree") if dock is not None else None
            record["layer_manager_" + way_out] = {
                "dock": dock is not None and dock.isVisible(), "hosted": hosted is not None, "tree": tree is not None,
                "modal": QtWidgets.QApplication.activeModalWidget() is not None,
                "rows": _qt_live.view_model(tree).rowCount() if tree is not None and _qt_live.view_model(tree) is not None else None}
            check(dock is not None and dock.isVisible() and tree is not None and tree.isVisible(),
                  "the Layer Manager opens in the Options dock (%s)" % record["layer_manager_" + way_out])
            check(QtWidgets.QApplication.activeModalWidget() is None, "no modal window blocks the view")
            check(dock is not None and dock.findChild(QtWidgets.QPushButton, "FoamCADLayerMakeCurrent") is not None,
                  "the Layer Manager has Make Current")
            if way_out == "Cancel":
                cancel = dock.findChild(QtWidgets.QPushButton, "buttonCancel") if dock is not None else None
                if check(cancel is not None, "the Layer Manager has Cancel"):
                    cancel.click()
            elif dock is not None:
                QtTest.QTest.keyClick(tree or dock, QtCore.Qt.Key_Escape)
            wait(600)
            gone = options_dock()
            check("LayerManager" not in commands_drafting._HOSTED and (gone is None or not gone.isVisible()),
                  "%s releases the Layer Manager from the dock" % way_out)

        # Layer lock: Lock / Unlock in the Layer Manager, the stock lock icon, a locked line cannot be picked or moved
        walls.Proxy.addObject(walls, side_d)
        doc.recompute()
        FoamGui.runCommand("Draft_LayerManager", 0)
        wait(800)
        dock = options_dock()
        tree = dock.findChild(QtWidgets.QTreeView, "tree") if dock is not None else None
        lock = dock.findChild(QtWidgets.QPushButton, "FoamCADLayerLock") if dock is not None else None
        if check(tree is not None and lock is not None, "the Layer Manager has Lock / Unlock"):
            model = _qt_live.view_model(tree)
            rows = [r for r in range(model.rowCount())
                    if model.item(r, 1) is not None and model.item(r, 1).toolTip() == walls.Name]
            if check(bool(rows), "the Walls layer has a row"):
                tree.setCurrentIndex(model.index(rows[0], 1))
                undo2 = len(doc.UndoNames)
                lock.click()
                settled()
                record["lock"] = {"locked": getattr(walls, "Locked", None), "undo": list(doc.UndoNames[:2]),
                                  "selectable": side_d.ViewObject.Selectable,
                                  "icon": not model.item(rows[0], 1).icon().isNull()}
                check(getattr(walls, "Locked", None) is True, "Lock locked the layer (%s)" % record["lock"])
                check(len(doc.UndoNames) - undo2 == 1, "the lock is one undo step (%s)" % doc.UndoNames[:2])
                check(record["lock"]["icon"], "the locked row shows the stock lock icon")
                check(side_d.ViewObject.Selectable is False, "the locked line is not pickable in the view")
            cancel = dock.findChild(QtWidgets.QPushButton, "buttonCancel")
            if cancel is not None:
                cancel.click()
                wait(600)
        FoamGui.Selection.clearSelection()
        click(live, view, vp, (5.0, 30.0, 0.0))
        check(side_d.Name not in [o.Name for o in FoamGui.Selection.getSelection()],
              "a click on the locked line picks nothing")
        FoamGui.Selection.addSelection(doc.Name, side_d.Name)  # what a tree click does
        wait(600)
        check(side_d.Name not in [o.Name for o in FoamGui.Selection.getSelection()],
              "a tree pick of the locked line is dropped from the selection")
        FoamGui.getDocument(doc.Name).setEdit(side_d.Name)  # what a tree double-click does
        wait(800)
        check(FoamGui.getDocument(doc.Name).getInEdit() is None, "an edit of the locked line is left at once")
        from Gui.commands import invoke
        from foamcad.facade import Quantity
        results = []
        invoke("DRAFT.MODIFY", then=results.append, action="move", objects=[side_d.Name],
               delta=[Quantity(v, "mm") for v in (0, 5, 0)])  # BUG-2604: lengths, as DRAFT.MODIFY requires
        for _ in range(20):
            if results:
                break
            wait(200)
        moved = results[0] if results else None
        record["locked_move"] = getattr(moved, "message", repr(moved))
        check(moved is not None and not moved.succeeded and "locked layer" in str(record["locked_move"]),
              "DRAFT.MODIFY move refuses the locked line (%s)" % record["locked_move"])
        FoamGui.runCommand("Draft_LayerManager", 0)
        wait(800)
        dock = options_dock()
        tree = dock.findChild(QtWidgets.QTreeView, "tree") if dock is not None else None
        lock = dock.findChild(QtWidgets.QPushButton, "FoamCADLayerLock") if dock is not None else None
        if tree is not None and lock is not None:
            model = _qt_live.view_model(tree)
            for r in range(model.rowCount()):
                if model.item(r, 1) is not None and model.item(r, 1).toolTip() == walls.Name:
                    tree.setCurrentIndex(model.index(r, 1))
            lock.click()
            settled()
        check(getattr(walls, "Locked", None) is False and side_d.ViewObject.Selectable is True,
              "Unlock makes the line pickable again")
        cancel = dock.findChild(QtWidgets.QPushButton, "buttonCancel") if dock is not None else None
        if cancel is not None:
            cancel.click()
            wait(600)
    finally:
        try:
            if getattr(FoamApp, "activeDraftCommand", None) is not None:
                FoamApp.activeDraftCommand.finish()
            FoamGui.Control.closeDialog()
        except Exception:  # noqa: BLE001
            pass
        wait(300)
        FoamApp.closeDocument(doc.Name)
        wait(300)
    print("  record: %s" % record, flush=True)
    print("\n  %d checks failed" % len(_failures), flush=True)
    return 1 if _failures else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
