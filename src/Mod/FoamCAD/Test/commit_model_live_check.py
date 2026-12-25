# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-021 2B, one commit model for Pull (A1-01..A1-06, BUG-2343).

Drives planar Pull on a 20 mm box through the Options host with real Qt input, once per row of the plan's
event table, in both start orders: selection first (pick the top face, then Pull) and tool first (Pull with
nothing selected, then click the face). Each case runs in a fresh document and prints one ``RECORD`` line
(what happened: undo steps, top height, whether the tool is still open, the field value, the status text),
then the ``[PASS]``/``[FAIL]`` lines of the behaviour the plan asks for after 2B:

| Event | Expected |
|---|---|
| Enter in the field / in the in-canvas box | one commit, then the tool ends |
| Click on empty space | the pending value commits |
| Pick another face | commit on the old target, then the tool ends |
| Release a dragged handle | the value fills the box, no commit (D9); a click on empty space then commits it |
| Start another tool | commit, then the other tool is open |
| Esc | one Esc closes the tool, nothing committed (D9, owner 2026-11-19) |
| A commit fails | tool stays open with its value and a reason |

Before 2B the failures of this check are the "today" record. W7-X24: the drag-release and Esc rows follow the owner's
D9 contract (PLAN-024 INTERACTION-CONTRACT.md), which replaced 2B's "release commits" and "two-press Esc".
Pull is started by one click here, so it works once (OD-1, BUG-4737); 2B had it stay open after a commit.
Another document stays open beside each case's own, as after other checks in the session.
"""
import json
import sys
import time
import traceback
from pathlib import Path

PULL = 5.0      # mm, the typed pull
FAILING = -25.0  # mm, pulls the top face through the whole 20 mm box


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtGui, QtTest, QtWidgets

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    sys.path.insert(0, str(Path(__file__).resolve().parent))  # live_pointer_drag_check helpers
    from Gui import options_host, toolmode
    from Gui.commands import invoke, session
    from Gui.history_observer import install as install_history
    from foamcad.facade import Quantity

    window = FoamGui.getMainWindow()
    app = QtWidgets.QApplication.instance()
    Q = QtCore.Qt
    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    def settle(ms=60):
        end = time.time() + ms / 1000.0
        while time.time() < end:
            app.processEvents()
            time.sleep(0.005)

    def dock():
        found = options_host._find()
        return found if found is not None and found.isVisible() else None

    def pill_of(form):
        handle = getattr(form, "_foamcad_handle", None) if form is not None else None
        return getattr(handle, "pill", None)

    def top_z(doc):
        solids = [o for o in doc.Objects if hasattr(o, "Shape") and o.Shape.Solids
                  and getattr(getattr(o, "ViewObject", None), "Visibility", True)]
        return max((o.Shape.BoundBox.ZMax for o in solids), default=float("nan"))

    def screen_point(view, canvas, point):
        x, y = view.getPointOnScreen(point)
        ratio = canvas.devicePixelRatioF()
        return QtCore.QPoint(int(x / ratio), int((view.getSize()[1] - y - 1) / ratio))

    def face_index(body, test):
        return next(i for i, f in enumerate(body.Shape.Faces, 1) if test(f.normalAt(0, 0)))

    def wait_commit(doc, before, ms=15000):
        """Seconds until the undo step landed (None when it did not within *ms*); a routed commit runs in a
        worker, so the wait is longer than the GUI turn (2D.2)."""
        start = time.time()
        end = start + ms / 1000.0
        while time.time() < end and doc.UndoCount == before:
            settle(50)
        took = round(time.time() - start, 2) if doc.UndoCount != before else None
        settle(400)  # a stay-open re-open runs after the commit lands
        return took

    def iso_view(view):
        """BUG-2242 (W7-X24): one animated turn right after a new document can be stopped before its first frame
        (camera left in top view, Pull axis end-on: "drag axis degenerate on screen"); turn until it has turned."""
        top = (0.0, 0.0, 0.0, 1.0)
        for _attempt in range(3):
            view.viewIsometric()
            for _ in range(15):
                settle(100)
                if tuple(round(v, 3) for v in view.getCameraOrientation().Q) != top:
                    settle(600)
                    return

    def ribbon_button(command):
        return next((w for w in window.findChildren(QtWidgets.QToolButton, "FoamCADRibbon_" + command)
                     if w.isVisible()), None)

    def state(doc, undo0, z0):
        form = dock()
        snap = options_host.lifecycle_snapshot()
        value = None
        if form is not None and "distance" in getattr(form, "_foamcad_fields", {}):
            value = form._foamcad_fields["distance"][0].value()
        pill = pill_of(form)
        return {
            "undo": doc.UndoCount - undo0,
            "dz": round(top_z(doc) - z0, 6),
            "open": form is not None,
            "tool": snap.get("tool_id", ""),
            "armed": snap.get("armed", ""),
            "phase": snap.get("phase", ""),
            "distance": value,
            "keep_open": snap.get("keep_open"),
            "status": snap.get("status", ""),
            "target": snap.get("target", ""),
            "pill_text": (pill.line_edit.text() if pill is not None and pill.line_edit is not None
                          and pill.widget is not None and pill.widget.isVisible() else None),
        }

    FOCUS = []

    def in_front():
        """Whose window has the foreground of the desktop: "FoamCAD, this one", or the other program and its id."""
        import ctypes
        import os
        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        user32.GetForegroundWindow.restype = kernel32.OpenProcess.restype = ctypes.c_void_p
        pid, size = ctypes.c_ulong(), ctypes.c_ulong(512)
        user32.GetWindowThreadProcessId(ctypes.c_void_p(user32.GetForegroundWindow()), ctypes.byref(pid))
        if pid.value == os.getpid():
            return "FoamCAD, this one"
        path = ctypes.create_unicode_buffer(512)
        process = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
        kernel32.QueryFullProcessImageNameW(ctypes.c_void_p(process), 0, path, ctypes.byref(size))
        kernel32.CloseHandle(ctypes.c_void_p(process))
        return "%s, process %d" % ("\\".join(path.value.split("\\")[-5:]), pid.value)

    def type_in_field(form, value):
        field = form._foamcad_fields["distance"][0]
        editor = field.lineEdit()
        if QtWidgets.QApplication.activeWindow() is None:
            # on a shared desktop another program may hold the foreground, so ask for it back first; Windows may refuse
            window.raise_()
            window.activateWindow()
            settle(400)
        QtTest.QTest.mouseClick(editor, Q.LeftButton, Q.NoModifier, editor.rect().center())
        settle(150)
        QtTest.QTest.keyClick(editor, Q.Key_A, Q.ControlModifier)
        QtTest.QTest.keyClicks(editor, ("%g" % value))
        FOCUS.append({"field": field.hasFocus(), "active": QtWidgets.QApplication.activeWindow() is not None,
                      "in_front": in_front()})
        settle(900)  # the preview lands
        return editor

    def open_pull(flow, doc, body, view, canvas):
        top = face_index(body, lambda n: n.z > 0.9)
        FoamGui.Selection.clearSelection()
        settle(150)
        if flow == "selection_first":
            FoamGui.Selection.addSelection(doc.Name, body.Name, "Face%d" % top)
            settle(100)
            FoamGui.runCommand("FoamCAD_Pull")
        else:
            button = ribbon_button("FoamCAD_Pull")
            if button is not None:
                QtTest.QTest.mouseClick(button, Q.LeftButton)
            else:
                FoamGui.runCommand("FoamCAD_Pull")
            settle(300)
            point = screen_point(view, canvas, body.Shape.Faces[top - 1].CenterOfMass)
            QtTest.QTest.mouseMove(canvas, point)
            settle(150)
            QtTest.QTest.mouseClick(canvas, Q.LeftButton, Q.NoModifier, point)
        settle(1500)
        return dock()

    # ---------------------------------------------------------------- cases
    def case_enter_field(ctx):
        editor = type_in_field(ctx["form"], PULL)
        QtTest.QTest.keyClick(editor, Q.Key_Return)
        ctx["extra"]["commit_s"] = wait_commit(ctx["doc"], ctx["undo0"])

    def case_enter_box(ctx):
        canvas = ctx["canvas"]
        canvas.setFocus(Q.OtherFocusReason)
        settle(100)
        QtTest.QTest.keyClicks(canvas, "%g" % PULL)
        settle(300)
        pill = pill_of(ctx["form"])
        ctx["extra"]["pill_shown"] = bool(pill is not None and pill.widget is not None and pill.widget.isVisible())
        ctx["extra"]["pill_focus"] = bool(pill is not None and pill.line_edit is not None
                                          and pill.line_edit.hasFocus())
        target = pill.line_edit if pill is not None and pill.line_edit is not None else canvas
        QtTest.QTest.keyClick(target, Q.Key_Return)  # one Enter
        ctx["extra"]["commit_s"] = wait_commit(ctx["doc"], ctx["undo0"])

    def case_empty_click(ctx):
        type_in_field(ctx["form"], PULL)
        corner = QtCore.QPoint(12, 12)
        QtTest.QTest.mouseMove(ctx["canvas"], corner)
        settle(100)
        del options_host.CANVAS_TRACE[:]
        QtTest.QTest.mouseClick(ctx["canvas"], Q.LeftButton, Q.NoModifier, corner)
        wait_commit(ctx["doc"], ctx["undo0"])
        ctx["extra"]["canvas_trace"] = list(options_host.CANVAS_TRACE)

    def case_next_pick(ctx):
        body, view, canvas = ctx["body"], ctx["view"], ctx["canvas"]
        side = face_index(body, lambda n: n.x > 0.9)
        point = screen_point(view, canvas, body.Shape.Faces[side - 1].CenterOfMass)
        type_in_field(ctx["form"], PULL)
        QtTest.QTest.mouseMove(canvas, point)
        settle(100)
        QtTest.QTest.mouseClick(canvas, Q.LeftButton, Q.NoModifier, point)
        wait_commit(ctx["doc"], ctx["undo0"])
        settle(600)
        ctx["extra"]["selection"] = [list(e.SubElementNames) for e in FoamGui.Selection.getSelectionEx()]

    def case_drag_release(ctx):
        import live_pointer_drag_check as drag  # helpers only: the import does not run that check
        form = ctx["form"]
        handle = getattr(form, "_foamcad_handle", None)
        vp = ctx["canvas"]
        if handle is None:
            ctx["extra"]["drag"] = "no handle"
            return
        widget = form._foamcad_fields["distance"][0]
        moved, before, after, error = drag.drag_once(ctx["view"], vp, handle, widget, 60)
        ctx["extra"]["drag"] = {"moved": moved, "before": before, "after": after, "error": error}
        wait_commit(ctx["doc"], ctx["undo0"], ms=2500)   # D9: nothing may land
        ctx["extra"]["after_release"] = state(ctx["doc"], ctx["undo0"], ctx["z0"])
        corner = QtCore.QPoint(12, 12)   # D9: a click on empty space commits the value in the box
        QtTest.QTest.mouseMove(ctx["canvas"], corner)
        settle(100)
        QtTest.QTest.mouseClick(ctx["canvas"], Q.LeftButton, Q.NoModifier, corner)
        wait_commit(ctx["doc"], ctx["undo0"])

    def case_tool_switch(ctx):
        type_in_field(ctx["form"], PULL)
        button = ribbon_button("FoamCAD_MoveFace")
        if button is not None:
            QtTest.QTest.mouseClick(button, Q.LeftButton)
        else:
            FoamGui.runCommand("FoamCAD_MoveFace")
        wait_commit(ctx["doc"], ctx["undo0"])

    def case_escape(ctx):
        editor = type_in_field(ctx["form"], PULL)
        QtTest.QTest.keyClick(editor, Q.Key_Escape)   # D9: one press
        wait_commit(ctx["doc"], ctx["undo0"], ms=1500)

    def case_failing(ctx):
        editor = type_in_field(ctx["form"], FAILING)
        settle(800)
        QtTest.QTest.keyClick(editor, Q.Key_Return)
        wait_commit(ctx["doc"], ctx["undo0"], ms=2500)

    cases = (
        ("enter_field", case_enter_field), ("enter_box", case_enter_box),
        ("empty_click", case_empty_click), ("next_pick", case_next_pick),
        ("drag_release", case_drag_release), ("tool_switch", case_tool_switch),
        ("escape", case_escape), ("failing_commit", case_failing),
    )
    only = set(filter(None, __import__("os").environ.get("FOAMCAD_COMMIT_MODEL_CASES", "").split(",")))
    records = []

    def expect(flow, name, r, extra):
        tag = "%s/%s" % (flow, name)
        for typed in extra.get("focus", ()):
            if not typed["field"]:  # no reason to skip: such text counts as typed too (BUG-4927)
                print("[INFO] %s: typed with another window in front: %s" % (tag, typed["in_front"]), flush=True)
        if name in ("enter_field", "enter_box", "empty_click"):
            check("%s: one commit (undo +%d)" % (tag, r["undo"]), r["undo"] == 1)
            check("%s: the top moved %g mm (dz %s)" % (tag, PULL, r["dz"]), abs(r["dz"] - PULL) < 1e-6)
            check("%s: Pull ends after its one use (open %s, tool %r)" % (tag, r["open"], r["tool"]),
                  not r["open"] and not r["tool"] and not r["armed"])
        elif name == "next_pick":
            check("%s: the old target is committed (undo +%d, dz %s)" % (tag, r["undo"], r["dz"]),
                  r["undo"] == 1 and abs(r["dz"] - PULL) < 1e-6)
            check("%s: Pull ends after its one use (open %s, target %r)" % (tag, r["open"], r["target"]),
                  not r["open"] and not r["armed"])
        elif name == "drag_release":
            drag = extra.get("drag") or {}
            check("%s: the drag moved the value (%r)" % (tag, drag),
                  isinstance(drag, dict) and drag.get("moved") and drag.get("before") != drag.get("after"))
            released = extra.get("after_release") or {}
            check("%s: D9 release fills the box and commits nothing (undo +%s, open %s, distance %r)"
                  % (tag, released.get("undo"), released.get("open"), released.get("distance")),
                  released.get("undo") == 0 and released.get("open") and released.get("distance") is not None
                  and isinstance(drag, dict) and abs(released["distance"] - (drag.get("after") or 0.0)) < 1e-6
                  and abs(released["distance"]) > 1e-6)
            check("%s: D9 a click on empty space then commits one step (undo +%d, dz %s)" % (tag, r["undo"], r["dz"]),
                  r["undo"] == 1 and abs(r["dz"]) > 1e-6)
            check("%s: Pull ends after its one use" % tag, not r["open"] and not r["armed"])
        elif name == "tool_switch":
            check("%s: the pending pull commits (undo +%d, dz %s)" % (tag, r["undo"], r["dz"]),
                  r["undo"] == 1 and abs(r["dz"] - PULL) < 1e-6)
            check("%s: Move is the active tool (tool %r, armed %r)" % (tag, r["tool"], r["armed"]),
                  r["tool"] == "Move" or r["armed"] == "Move")
        elif name == "escape":
            check("%s: D9 one Esc closes the tool (open %s, armed %r)" % (tag, r["open"], r["armed"]),
                  not r["open"] and not r["armed"])
            check("%s: Esc commits nothing (undo +%d, dz %s)" % (tag, r["undo"], r["dz"]),
                  r["undo"] == 0 and abs(r["dz"]) < 1e-6)
        elif name == "failing_commit":
            check("%s: nothing committed (undo +%d, dz %s)" % (tag, r["undo"], r["dz"]),
                  r["undo"] == 0 and abs(r["dz"]) < 1e-6)
            check("%s: the tool stays open with its value (open %s, distance %r)"
                  % (tag, r["open"], r["distance"]),
                  r["open"] and r["distance"] is not None and abs(r["distance"] - FAILING) < 1e-6)
            check("%s: a reason is shown (%r)" % (tag, r["status"]), bool(r["status"]))


    def finished(value, ms=30000):
        """A scheduled invoke returns a pending Receipt (2D.2): wait for it here (a check, not product code)."""
        from Gui.commands import pending, receipt_result
        end = time.time() + ms / 1000.0
        while pending(value) and time.time() < end:
            settle(50)
        return receipt_result(value) if hasattr(value, "add_done_callback") else value
    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
    beside = FoamApp.newDocument("commit_model_beside")
    settle(500)
    for flow in ("selection_first", "tool_first"):
        for name, run_case in cases:
            if only and name not in only:
                continue
            # Each case starts from Pull's own defaults: 2C.5 remembers the last committed options (a 5 mm
            # distance), which would make the typed 5 mm no edit at all and Esc revert to it.
            options_host.save_options("Pull", {})
            doc = FoamApp.newDocument("commit_model_%s_%s" % (flow, name))
            record = {"flow": flow, "case": name}
            try:
                FoamApp.setActiveDocument(doc.Name)
                FoamGui.setActiveDocument(doc.Name)
                view = FoamGui.activeDocument().activeView()
                iso_view(view)
                session(doc)
                install_history().reconcile(doc, "commit model live check")
                body = doc.getObject(finished(invoke("CAD.PRIMITIVE.CREATE", kind="box", length=mm(20), width=mm(20),
                                            height=mm(20))).created[0].identifier)
                view.fitAll()
                settle(700)
                canvas = view.graphicsView().viewport()
                form = open_pull(flow, doc, body, view, canvas)
                record["opened"] = form is not None and "distance" in getattr(form, "_foamcad_fields", {})
                if not record["opened"]:
                    check("%s/%s: Pull opens its form" % (flow, name), False)
                    continue
                ctx = {"doc": doc, "body": body, "view": view, "canvas": canvas, "form": form,
                       "undo0": doc.UndoCount, "z0": top_z(doc), "extra": {}}
                del FOCUS[:]
                run_case(ctx)
                ctx["extra"]["focus"] = list(FOCUS)
                record.update(state(doc, ctx["undo0"], ctx["z0"]))
                record["extra"] = ctx["extra"]
                expect(flow, name, record, ctx["extra"])
            except Exception:  # noqa: BLE001 - a case that raises is a failed case, not a stopped check
                traceback.print_exc()
                record["error"] = traceback.format_exc(limit=3)
                check("%s/%s completes without exception" % (flow, name), False)
            finally:
                print("RECORD " + json.dumps(record, default=str), flush=True)
                records.append(record)
                form = options_host._find()
                if form is not None and hasattr(form, "_foamcad_close"):
                    form._foamcad_close()
                try:
                    toolmode.disarm("commit model check")
                except Exception:  # noqa: BLE001
                    pass
                settle(200)
                try:
                    FoamApp.closeDocument(doc.Name)
                except Exception:  # noqa: BLE001
                    pass
                settle(200)
    FoamApp.closeDocument(beside.Name)
    print("COMMIT MODEL LIVE: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "commit_model_live_check"):
    sys.exit(main())
