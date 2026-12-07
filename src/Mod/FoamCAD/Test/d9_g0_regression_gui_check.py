# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: G0 regressions that no earlier live check covers (wave D9).

    python Distribution/gui_evidence.py --script Test/d9_g0_regression_gui_check.py

BUG-274  File > Revert keeps the attached agent session (it used to stop it and drop the facade)
BUG-355  Revert is disabled on a never-saved document and says why; enabled once it has a file
BUG-343  the autosave tick skips a document that has not changed since its last checkpoint
BUG-342  a checkpoint that held the GUI thread is not repeated inside its time budget
BUG-1100 the first Esc on a Move card cancels the tool (it used to undo the tool's own seeded position first)
BUG-350  the viewport menu's Show All is the FoamCAD command (no consumed operand comes back)
"""
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtTest, QtWidgets

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    def settle(seconds=0.5):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.01)

    def confirm_dialogs():
        """Answer a modal question with Yes while a command runs."""
        modal = app.activeModalWidget()
        if isinstance(modal, QtWidgets.QMessageBox):
            seen.append(modal.windowTitle() + ": " + modal.text())
            for kind in (QtWidgets.QMessageBox.Yes, QtWidgets.QMessageBox.Ok):
                button = modal.button(kind)
                if button is not None:
                    button.click()
                    return
            modal.accept()

    seen = []
    ticker = QtCore.QTimer()
    ticker.setInterval(100)
    ticker.timeout.connect(confirm_dialogs)
    ticker.start()

    for name in list(FoamApp.listDocuments()):
        FoamApp.closeDocument(name)
    settle(1.0)

    from Gui.commands import _SESSIONS, session
    from Gui.history_observer import install as install_history
    from Gui import agent_session

    # ---- C4.1: time from the first ribbon click of the session to the Options card -------------------
    cold = FoamApp.newDocument("D9Cold")
    FoamApp.setActiveDocument(cold.Name)
    box0 = cold.addObject("Part::Box", "Box")
    cold.recompute()
    settle(1.0)
    FoamGui.Selection.clearSelection()
    FoamGui.Selection.addSelection(cold.Name, "Box", "Face6")
    settle(0.5)
    ribbon = window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_FoamCAD_Pull")
    timings = []
    for label in ("first", "second"):
        t0 = time.perf_counter()
        ribbon.click()
        shown = False
        while time.perf_counter() - t0 < 20.0:
            app.processEvents()
            dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
            if dock is not None and dock.isVisible():
                shown = True
                break
            time.sleep(0.005)
        timings.append(time.perf_counter() - t0)
        check("C4.1: the %s ribbon click of the session shows the Pull card in %.3f s" % (label, timings[-1]), shown)
        if shown:
            dock._foamcad_close()
        settle(0.5)
    print("C41 first Pull click to card %.3f s, second %.3f s" % tuple(timings), flush=True)
    check("C4.1: first-command latency under 2 s (BUG-114 had 5.6-9.3 s)", timings[0] < 2.0)
    # R5-T4: a live redraw-time number for the small fixture (the large-model figure needs an idle machine)
    view = FoamGui.activeDocument().activeView()
    samples = []
    for _ in range(30):
        t0 = time.perf_counter()
        view.redraw()
        app.processEvents()
        samples.append(time.perf_counter() - t0)
    samples.sort()
    print("T4 redraw of the fixture: median %.1f ms, p90 %.1f ms (30 redraws, box)"
          % (samples[15] * 1000, samples[27] * 1000), flush=True)
    check("R5-T4: a redraw of the fixture measures (median %.1f ms)" % (samples[15] * 1000),
          samples[15] < 1.0)
    FoamApp.closeDocument("D9Cold")
    settle()

    # ---- BUG-1100: first Esc on the Move cards -------------------------------------------------
    esc_doc = FoamApp.newDocument("D9MoveEsc")
    FoamApp.setActiveDocument(esc_doc.Name)
    esc_doc.addObject("Part::Box", "Box")
    esc_doc.recompute()
    settle(1.0)
    for action in ("FoamCAD_DirectMoveBody", "FoamCAD_DirectMoveComponent"):
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(esc_doc.Name, "Box")
        settle(0.4)
        FoamGui.runCommand(action, 0)
        settle(1.0)
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        opened = dock is not None and dock.isVisible()
        field = next((w for _n, (w, _u) in dock._foamcad_fields.items() if w.isEnabled()), None) if opened else None
        if field is not None:
            field.setFocus()
            QtTest.QTest.keyClick(field, QtCore.Qt.Key_Escape)
            settle(1.0)
        dock = window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")
        check("BUG-1100: one Esc in the %s card's first field closes it" % action[len("FoamCAD_DirectMove"):],
              opened and (dock is None or not dock.isVisible()))
        if dock is not None and dock.isVisible():
            dock._foamcad_close()
        settle(0.4)
    FoamApp.closeDocument(esc_doc.Name)
    settle()

    # ---- BUG-355 / BUG-274: Revert -------------------------------------------------------------
    doc = FoamApp.newDocument("D9Revert")
    FoamApp.setActiveDocument(doc.Name)
    box = doc.addObject("Part::Box", "Box")
    doc.recompute()
    session(doc)
    install_history().reconcile(doc, "fixture")
    settle()
    revert = FoamGui.Command.get("FoamCAD_Revert")
    check("BUG-355: Revert is inactive on a never-saved document", not revert.isActive())

    path = os.path.join(tempfile.mkdtemp(prefix="d9revert_"), "d9revert.FCStd")
    doc.saveAs(path)
    settle()
    check("BUG-355: Revert is active once the document has a file", revert.isActive())

    facade = session(doc)
    live = agent_session.start_live_agent_session(facade)
    sid = live.session_id
    check("BUG-274: a live agent session is attached before Revert (%s)" % sid,
          agent_session._LIVE.get(doc.Name) is live and live.started)

    length = box.Length.Value
    box.Length = length + 7.0
    doc.recompute()
    settle()
    check("fixture: the box was edited after the save", abs(box.Length.Value - (length + 7.0)) < 1e-9)

    FoamGui.runCommand("FoamCAD_Revert", 0)
    settle(2.0)
    doc = FoamApp.listDocuments().get("D9Revert")
    check("BUG-274: Revert asked for confirmation (%s)" % (seen[-1] if seen else "no dialog"), bool(seen))
    check("BUG-274: the document is back to the saved length",
          doc is not None and abs(doc.getObject("Box").Length.Value - length) < 1e-9)
    check("BUG-274: the same live agent session survives Revert",
          agent_session._LIVE.get("D9Revert") is live and live.started and live.session_id == sid)
    check("BUG-274: the facade is still the document's facade", _SESSIONS.get("D9Revert") is facade)
    check("BUG-274: the session still answers a read (document is the reverted one)",
          getattr(facade, "document", None) is doc)
    agent_session.stop_live_agent_session("D9Revert")
    FoamApp.closeDocument("D9Revert")
    settle()

    # The red reproduction: the stock command the ribbon button used to run still ends the session.
    doc = FoamApp.newDocument("D9Stock")
    FoamApp.setActiveDocument(doc.Name)
    doc.addObject("Part::Box", "Box")
    doc.recompute()
    path = os.path.join(tempfile.mkdtemp(prefix="d9stock_"), "d9stock.FCStd")
    doc.saveAs(path)
    stock_facade = session(doc)
    stock_live = agent_session.start_live_agent_session(stock_facade)
    FoamGui.runCommand("Std_Revert", 0)
    settle(2.0)
    check("BUG-274 root cause: stock Std_Revert ends the attached session (why the ribbon no longer uses it)",
          agent_session._LIVE.get("D9Stock") is not stock_live)
    agent_session.stop_live_agent_session("D9Stock")
    for name in list(FoamApp.listDocuments()):
        FoamApp.closeDocument(name)
    settle()

    # ---- BUG-343 / BUG-342: autosave -----------------------------------------------------------
    from Gui import autosave

    class Store:
        def __init__(self):
            self.checkpointed = []

        def checkpoint_async(self, document, on_done=None):
            self.checkpointed.append(document.Name)
            return True

    class Tracker:
        def __init__(self):
            self.dirty = set()

        def unsaved_changes(self, document):
            return document.Name in self.dirty

        def mark_checkpointed(self, document):
            self.dirty.discard(document.Name)

        def mark_changed(self, document):
            self.dirty.add(document.Name)

        def interacting(self):
            return False

    store, tracker = Store(), Tracker()
    saved_store, saved_tracker = autosave._STORE[0], autosave._TRACKER[0]
    saved_clock, saved_last = autosave._clock, dict(autosave._LAST)
    autosave._STORE[0], autosave._TRACKER[0] = store, tracker
    autosave._LAST.clear()
    # BUG-2349 r5 made sliced checkpoints the default; this section drives the unsliced route with a fake store.
    saved_sliced = os.environ.get("FOAMCAD_AUTOSAVE_SLICED")
    os.environ["FOAMCAD_AUTOSAVE_SLICED"] = "0"
    try:
        for name in list(FoamApp.listDocuments()):
            FoamApp.closeDocument(name)
        a = FoamApp.newDocument("D9AutoA")
        b = FoamApp.newDocument("D9AutoB")
        tracker.dirty.add("D9AutoB")
        started = autosave.checkpoint_modified_documents()
        check("BUG-343: only the changed document is checkpointed (%s)" % store.checkpointed,
              store.checkpointed == ["D9AutoB"] and started == 1)
        store.checkpointed.clear()
        started = autosave.checkpoint_modified_documents()
        check("BUG-343: nothing is written when nothing changed since the last checkpoint",
              store.checkpointed == [] and started == 0)

        now = [1000.0]
        autosave._clock = lambda: now[0]
        autosave._LAST["D9AutoB"] = (2.0, now[0])     # a 2 s GUI-thread checkpoint just finished
        tracker.dirty.add("D9AutoB")
        autosave.checkpoint_modified_documents()
        check("BUG-342: a 2 s checkpoint is not repeated 10 s later (budget %.0f s)"
              % (2.0 / autosave._GUI_TIME_BUDGET), store.checkpointed == [])
        now[0] += 2.0 / autosave._GUI_TIME_BUDGET + 1
        autosave.checkpoint_modified_documents()
        check("BUG-342: it runs again once the budget has elapsed", store.checkpointed == ["D9AutoB"])
        FoamApp.closeDocument(a.Name)
        FoamApp.closeDocument(b.Name)
    finally:
        autosave._STORE[0], autosave._TRACKER[0] = saved_store, saved_tracker
        autosave._clock = saved_clock
        autosave._LAST.clear()
        autosave._LAST.update(saved_last)
        if saved_sliced is None:
            os.environ.pop("FOAMCAD_AUTOSAVE_SLICED", None)
        else:
            os.environ["FOAMCAD_AUTOSAVE_SLICED"] = saved_sliced

    # ---- BUG-350: viewport Show All ------------------------------------------------------------
    from Gui import gestures
    source = Path(gestures.__file__).read_text(encoding="utf-8")
    check("BUG-350: the viewport menu's Show All is FoamCAD_ShowAll",
          ('rows.append(("Show all", "FoamCAD_ShowAll"))' in source))

    ticker.stop()
    print("D9 G0 GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "d9_g0_regression_gui_check"):
    sys.exit(main())
