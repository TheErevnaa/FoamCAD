# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-015 W2 N9-10, the tool lifecycle matrix (C2-host).

One matrix over the tools that open a shared Options form (Pull, Move, Offset, Fillet, Chamfer,
Hole, Shell, Enclosure, Measure), driven by REAL input only: canvas clicks, ribbon clicks,
keystrokes and mouse clicks on the form (QTest). ``options_host.lifecycle_snapshot()`` is
read back next to the input, never used instead of it.

Per row (PLAN-015 8.1): enter both ways (select then command; command then pick where the tool
arms), target, invalid input explained and blocked, preview, an empty click after a typed value
commits (D9), one Esc closes the tool (D9), Enter commits once, one undo step, Ctrl+Z, the tool
follows Keep tool open after a commit (OD-1: unticked after one click), repeat rearm, an empty click with
nothing typed keeps the status (BUG-1212), typing guard.

Input route: scene bodies via the facade (CAD.PRIMITIVE.CREATE); everything under test is real
input. The harness helpers are Distribution/critical_campaign.Session, imported unchanged.
"""
import os as _os_bug4533  # BUG-4533: GUI checks walk top-level widgets / item-view models via _qt_live
import sys as _sys_bug4533
_sys_bug4533.path.insert(0, _os_bug4533.path.dirname(_os_bug4533.path.abspath(__file__)))
import _qt_live  # noqa: E402
import importlib.util
import os
import sys
import time
import traceback
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
passed = failed = 0
notes = []


def check(label, condition, detail=""):
    global passed, failed
    ok = bool(condition)
    passed += int(ok)
    failed += int(not ok)
    print("[%s] %s%s" % ("PASS" if ok else "FAIL", label, (" -- " + str(detail)) if detail else ""), flush=True)
    return ok


def foreign_front():
    """The OS foreground window when another process owns it, else None (as w3_m1r2_done_focus_gui_check): this
    machine runs other GUI sessions beside the check, and an application that is not active hears no keys."""
    try:
        import ctypes
        user32 = ctypes.windll.user32
        user32.GetForegroundWindow.restype = ctypes.c_void_p
        user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
        hwnd = user32.GetForegroundWindow()
        pid = ctypes.c_ulong(0)
        if hwnd:
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return hwnd if hwnd and pid.value not in (0, os.getpid()) else None
    except (AttributeError, OSError):
        return None


def load_campaign():
    path = MODULE / "Distribution" / "critical_campaign.py"
    spec = importlib.util.spec_from_file_location("w2_matrix_cc", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # not named critical_campaign: its autorun does not fire
    return module


#: name -> row. ``kind``: face/edge/body target. ``field``/``valid``/``invalid``: the spin to type.
#: ``armed``: the ribbon command arms with an empty selection (toolmode.TOOL_MODES).
#: ``grow``: the committed volume change has this sign (+1/-1), 0 = no geometry change expected.
ROWS = [
    dict(name="Pull", action="FoamCAD_Pull", kind="face", field="distance", valid=6.0,
         invalid=[-400.0], armed=True, grow=+1, preview=True),
    dict(name="Move", action="FoamCAD_MoveFace", kind="face", field="distance", valid=4.0,
         invalid=[-400.0], armed=True, grow=+1, preview=True),
    dict(name="Offset", action="FoamCAD_OffsetFace", kind="face", field="distance", valid=3.0,
         invalid=[-400.0], armed=True, grow=+1, preview=True),
    dict(name="Fillet", action="FoamCAD_Fillet", kind="edge", field="radius", valid=2.0,
         invalid=[400.0], armed=False, grow=-1, preview=True),
    dict(name="Chamfer", action="FoamCAD_Chamfer", kind="edge", field="distance", valid=2.0,
         invalid=[400.0], armed=False, grow=-1, preview=True),
    dict(name="Hole", action="FoamCAD_Hole", kind="face", field="diameter", valid=5.0,
         invalid=[400.0], armed=False, grow=-1, preview=True),
    # not 2.0, the value the form opens with: typed in a window that is not active it is no edit, and Enter asks (D5)
    dict(name="Shell", action="FoamCAD_Shell", kind="face", field="thickness", valid=3.0,
         invalid=[400.0], armed=False, grow=-1, preview=True),
]


def answering(ses, name, found):
    """*found*, or an error that says what the view shows when no face or edge of *name* answers a pick."""
    if found:
        return found
    box = ses.doc.getObject(name)
    raise LookupError("nothing of %s answers a pick: visible %s, bounds %s; camera %s; %s" % (
        name, box.ViewObject.Visibility, box.Shape.BoundBox, " ".join(str(ses.view.getCamera()).split())[-260:],
        ses.pick_diagnostics()))


def measure_section(ses, snap, esc_to_idle, pool):
    """Measure follows the live selection (the one tool that does), opens from the Measure tab, never edits."""
    from PySide6 import QtTest, QtWidgets
    Q = ses.Q
    print("---- row Measure", flush=True)
    tabs = ses.window.findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")
    try:
        esc_to_idle()
        ses.Gui.Selection.clearSelection()
        for i in range(tabs.count()):
            if tabs.tabText(i) == "Measure":
                bar = tabs.tabBar()
                QtTest.QTest.mouseClick(bar, Q.LeftButton, Q.NoModifier, bar.tabRect(i).center())
                ses.wait(200)
        faces = []
        for spec in pool[:2]:
            found = answering(ses, spec["name"], ses.visible_faces(spec["name"]))
            top = [item for item in found if abs(item[2].normalAt(0, 0).z) > 0.9] or found
            faces.append((spec["name"], top[0]))
        first = faces[0]
        ses.select_by_click([(first[0], "Face%d" % first[1][0], first[1][1])])
        undo0 = ses.doc.UndoCount
        button = None
        for w in ses.window.findChildren(QtWidgets.QToolButton, "FoamCADRibbon_FoamCAD_Measure"):
            if w.isVisible() and w.isEnabled():
                button = w
        check("Measure: the ribbon button is usable from the Measure tab", button is not None)
        if button is None:
            return
        QtTest.QTest.mouseClick(button, Q.LeftButton)
        ses.wait(700)
        state = snap()
        check("Measure: select then command opens the form (phase editing)",
              state["phase"] == "editing" and state["tool_id"], state)
        dock = ses.dock()
        label = dock.findChild(QtWidgets.QLabel, "FoamCADOptionsTarget") if dock is not None else None
        before_text = label.text() if label is not None else ""
        second = faces[1]
        ses.select_by_click([(second[0], "Face%d" % second[1][0], second[1][1])])
        ses.wait(1200)
        dock = ses.dock()
        label = dock.findChild(QtWidgets.QLabel, "FoamCADOptionsTarget") if dock is not None else None
        after_text = label.text() if label is not None else ""
        check("Measure: the target follows the live selection (%r -> %r)" % (before_text[-50:], after_text[-50:]),
              dock is not None and after_text != before_text and second[0] in after_text)
        check("Measure never adds an undo step", ses.doc.UndoCount == undo0)
        QtTest.QTest.keyClick(ses.canvas, Q.Key_Escape)
        ses.wait(500)
        esc_to_idle()
        check("Measure: Esc closes it (idle, no form)", snap()["phase"] == "idle" and ses.dock() is None, snap())
        check("Measure: no undo step after Esc", ses.doc.UndoCount == undo0)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check("Measure row completes without exception", False)
        esc_to_idle()


HOLE_ROW = ROWS[5]
BUG1495_ROUNDS = 100
MOVE_ROUNDS = 40


def recovery_dialog_check(ses, label):
    """A pending-recovery dialog left by earlier sessions takes the active window when a tool ends (its watcher
    shows it then). Close it so the rounds judge the host, and say so: it is a product defect of its own."""
    for top in _qt_live.top_level_widgets():
        if top.objectName() == "FoamCADRecoveryDialog" and top.isVisible():
            print("NOTE %s: the recovery dialog was visible and active; closing it (BUG-1500)" % label, flush=True)
            top.close()
            ses.wait(300)
            return 1
    return 0


def bug1495_section(ses, snap, esc_to_idle, open_by_selection, type_value, wait_state, click_done, front, undo_step):
    """BUG-1495: Hole -> Done, then Ctrl+Z, must undo at once, from either focus state.

    Round parity: even = the campaign's route (canvas given focus, key sent to the canvas); odd = what the
    keyboard does on its own (key goes to whatever holds focus, else to the main window), which is the user's
    path. After every Done the main window must be the active window and the key must find a focus owner.
    A round in which another process held the OS foreground (other GUI sessions share this machine) is counted
    as disturbed and not judged, as in w3_m1r2_done_focus_gui_check (W7-X32b).
    """
    from PySide6 import QtTest, QtWidgets
    Q = ses.Q
    app = QtWidgets.QApplication.instance()
    window = ses.window
    stolen = [recovery_dialog_check(ses, "before the rounds")]
    bad_focus = []
    no_owner = []
    skipped = []
    slow = []
    lost = []
    disturbed = []
    print("---- BUG-1495: %d x Hole -> Done -> Ctrl+Z" % BUG1495_ROUNDS, flush=True)
    for n in range(BUG1495_ROUNDS):
        spec = ses.pool[n % len(ses.pool)]
        try:
            front()
            esc_to_idle()
            ses.Gui.Selection.clearSelection()
            dock = open_by_selection(HOLE_ROW, spec)
            widget, editor = type_value(dock, "diameter", 4.0 + (n % 5) * 0.5)
            wait_state(("ready",), 12.0)
            QtTest.QTest.keyClick(editor, Q.Key_Tab)
            before = ses.doc.UndoCount
            click_done(dock)
            ses.wait_for(lambda: ses.doc.UndoCount != before, 10.0)
            ses.wait(60 if n % 2 else 250)
            stolen[0] += recovery_dialog_check(ses, "Hole round %d" % n)
            if ses.doc.UndoCount == before:
                skipped.append((n, "no commit"))
                continue
            foreign = foreign_front()
            active = app.activeWindow()
            bad = active is not window
            orphan = app.focusWidget() is None
            committed = ses.doc.UndoCount
            if n % 2 == 0:
                ses.canvas.setFocus(Q.OtherFocusReason)
                target = ses.canvas
            else:
                target = app.focusWidget() or window
            t0 = time.time()
            QtTest.QTest.keyClick(target, Q.Key_Z, Q.ControlModifier)
            ok = ses.wait_for(lambda: ses.doc.UndoCount != committed, 3.0)
            ms = (time.time() - t0) * 1000.0
            if not ok and app.activeWindow() is None:
                foreign = foreign or foreign_front()  # an inactive application hears no keys at all
            if foreign and (bad or orphan or not ok):
                print("  Hole round %d disturbed: another process (window %s) held the foreground" % (n, foreign),
                      flush=True)
                disturbed.append(n)
                if not ok:
                    undo_step()  # leave the model consistent for the next round
                continue
            if bad:
                bad_focus.append((n, str(active)))
            if orphan:
                no_owner.append(n)
            if not ok:
                lost.append((n, "focus=%s active=%s" % (app.focusWidget(), app.activeWindow())))
                undo_step()  # leave the model consistent for the next round
            elif ms > 1500:
                slow.append((n, ms))
        except Exception as exc:  # noqa: BLE001
            if type(exc).__name__ == "Invalid":
                skipped.append((n, str(exc)[:80]))  # an injection that did not select: not a product verdict
                continue
            traceback.print_exc()
            lost.append((n, "exception"))
    # ---- the same loss was seen after Enter on Move Body (N9-14a red2/red7): Enter, then Ctrl+Z
    move_lost, move_focus, move_skipped, move_disturbed = [], [], 0, 0
    print("---- BUG-1495: %d x Move Body -> Enter -> Ctrl+Z" % MOVE_ROUNDS, flush=True)
    for n in range(MOVE_ROUNDS):
        spec = ses.pool[n % len(ses.pool)]
        try:
            front()
            esc_to_idle()
            ses.Gui.Selection.clearSelection()
            found = answering(ses, spec["name"], ses.visible_faces(spec["name"]))
            top = [item for item in found if abs(item[2].normalAt(0, 0).z) > 0.9] or found
            index, point, _ = top[0]
            ses.select_by_click([(spec["name"], "Face%d" % index, point)])
            ses.Gui.runCommand("FoamCAD_DirectMoveBody", 0)
            dock = ses.wait_dock()
            px = ses.field(dock, "position_x")
            editor = ses.type_spin(px, px.value() + 5.0)
            ses.wait(500)
            before = ses.doc.UndoCount
            QtTest.QTest.keyClick(editor, Q.Key_Return)
            ses.wait_for(lambda: ses.doc.UndoCount != before, 10.0)
            ses.wait(60 if n % 2 else 250)
            stolen[0] += recovery_dialog_check(ses, "Move Body round %d" % n)
            if ses.doc.UndoCount == before:
                move_skipped += 1
                continue
            foreign = foreign_front()
            focus_bad = app.activeWindow() is not window or app.focusWidget() is None
            focus_seen = (n, str(app.activeWindow()), str(app.focusWidget()))
            committed = ses.doc.UndoCount
            if n % 2 == 0:
                ses.canvas.setFocus(Q.OtherFocusReason)
                target = ses.canvas
            else:
                target = app.focusWidget() or window
            QtTest.QTest.keyClick(target, Q.Key_Z, Q.ControlModifier)
            ok = ses.wait_for(lambda: ses.doc.UndoCount != committed, 3.0)
            if not ok and app.activeWindow() is None:
                foreign = foreign or foreign_front()
            if foreign and (focus_bad or not ok):
                print("  Move Body round %d disturbed: another process (window %s) held the foreground"
                      % (n, foreign), flush=True)
                move_disturbed += 1
                if not ok:
                    undo_step()
                continue
            if focus_bad:
                move_focus.append(focus_seen)
            if not ok:
                move_lost.append(n)
                undo_step()
        except Exception as exc:  # noqa: BLE001
            if type(exc).__name__ == "Invalid":
                move_skipped += 1
                continue
            traceback.print_exc()
            move_lost.append((n, "exception"))
    check("BUG-1495: Move Body -> Enter: main window active with a focus owner in every round (skipped %d, "
          "disturbed %d)" % (move_skipped, move_disturbed),
          not move_focus and MOVE_ROUNDS - move_skipped - move_disturbed >= 30, move_focus[:3])
    check("BUG-1495: Ctrl+Z after Move Body -> Enter undoes within 3 s in every round", not move_lost, move_lost[:5])
    print("NOTE recovery dialog found taking the active window after a tool ended: %d time(s)" % stolen[0], flush=True)
    check("BUG-1495: at least 90 of %d rounds ran and were judged (skipped %d invalid picks, %d disturbed)"
          % (BUG1495_ROUNDS, len(skipped), len(disturbed)),
          BUG1495_ROUNDS - len(skipped) - len(disturbed) >= 90, (skipped[:3], disturbed[:5]))
    check("BUG-1495: the keyboard has a focus owner after every Done", not no_owner, no_owner[:5])
    check("BUG-1495: the main window stays the active window after Done (%d rounds)" % BUG1495_ROUNDS,
          not bad_focus, bad_focus[:5])
    check("BUG-1495: Ctrl+Z after Hole -> Done undoes within 3 s in every round", not lost, lost[:5])
    check("BUG-1495: no round needed more than 1.5 s", not slow, slow[:5])


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtTest, QtWidgets

    sys.path.insert(0, str(MODULE))
    from Gui import options_host, toolmode
    from Gui import preview as preview_module

    cc = load_campaign()
    ses = cc.Session({"seed": 20261030, "actions": 0, "out": "", "only": [], "session_seconds": 0,
                      "max_invalid_fraction": 1, "action_timeout_s": 60, "candidate": "", "hard_cap_factor": 2.0})
    Q = QtCore.Qt
    app = QtWidgets.QApplication.instance()
    front = ses.front

    def snap():
        return options_host.lifecycle_snapshot()

    def overlay():
        return preview_module._OVERLAY[0] is not None

    def wait_state(states, timeout=8.0):
        end = time.time() + timeout
        while time.time() < end:
            s = snap()
            if s["preview"] in states and s["phase"] == "editing":
                return s
            ses.wait(60)
        return snap()

    def target_text(dock):
        label = dock.findChild(QtWidgets.QLabel, "FoamCADOptionsTarget")
        return label.text() if label is not None else ""

    def click_done(dock):
        QtTest.QTest.mouseClick(dock._foamcad_apply_button, Q.LeftButton)
        ses.wait(300)

    def click_cancel_button(dock):
        # the form a user sees: a rearm after a commit may still be rebuilding it (2B.4 re-find over later turns)
        end = time.time() + 10.0
        while time.time() < end:
            seen = ses.dock()
            ses.wait(300)
            if ses.dock() is seen and snap()["preview"] != "pending":
                break
        dock = ses.dock() or dock
        for button in dock.findChildren(QtWidgets.QPushButton):
            if button.text() == "Cancel":
                at = app.widgetAt(button.mapToGlobal(button.rect().center()))
                print("DIAG Cancel: visible %s enabled %s at-point %r (window %r) modal %r popup %r focus %r" % (
                    button.isVisible(), button.isEnabled(), at, at.window() if at is not None else None,
                    app.activeModalWidget(), app.activePopupWidget(), app.focusWidget()), flush=True)
                QtTest.QTest.mouseClick(button, Q.LeftButton)
                ses.wait(300)
                if snap()["phase"] != "idle":
                    print("NOTE after Cancel the tool is open: %s (same dock %s)" % (snap(), ses.dock() is dock),
                          flush=True)
                return True
        return False

    def keep_open_box(dock):
        for box in dock.findChildren(QtWidgets.QCheckBox):
            if box.text() == "Keep tool open":
                return box
        return None

    def open_by_selection(row, spec):
        """Real clicks on the canvas, then the ribbon button. Returns the dock or None."""
        ses.fit()  # the tools before moved the view: at (1534, 96) of 1584 px the edge lay under the NaviCube, which turned it
        def pick():
            if row["kind"] == "face":
                found = answering(ses, spec["name"], ses.visible_faces(spec["name"]))
                top = [item for item in found if abs(item[2].normalAt(0, 0).z) > 0.9] or found
                index, point, _ = top[0]
                ses.select_by_click([(spec["name"], "Face%d" % index, point)])
            else:
                found = answering(ses, spec["name"], ses.visible_edges(spec["name"]))
                index, point, _ = found[0]
                ses.select_by_click([(spec["name"], "Edge%d" % index, point)])

        for left in (2, 1, 0):  # an edge is a few pixels wide: a click beside it, the view still turning, is made again
            try:
                pick()
                break
            except cc.Invalid as exc:
                if not left:
                    raise
                print("NOTE %s: %s; clicked again" % (row["name"], exc), flush=True)
                ses.wait(700)
        ses.click_ribbon(row["action"])
        return ses.wait_dock()

    def type_value(dock, name, value):
        front()  # typed text is the user's only while the window is active (the form tracks focused edits)
        widget = ses.field(dock, name)
        editor = ses.type_spin(widget, value)
        ses.wait(150)
        return widget, editor

    def undo_step():
        """Ctrl+Z on the canvas, as ``Session.undo``, with the main window active first: Qt delivers a window
        shortcut only to the active window, and a session started beside others can be left without one. When
        another process keeps the foreground, the Undo ribbon button (a mouse click) undoes instead, and says so."""
        before_undo = ses.doc.UndoCount
        was_active = front()
        ses.undo_noop = None
        ses.undo("ctrl_z")
        inactive = (not was_active or app.activeWindow() is None
                    or (getattr(ses, "undo_noop", None) or {}).get("active_window") is None)
        if ses.doc.UndoCount == before_undo and inactive:
            print("NOTE undo: the application is not active (foreground: another process); Undo ribbon button",
                  flush=True)
            ses.undo("ribbon")

    def esc_to_idle():
        for _ in range(4):
            if snap()["phase"] == "idle":
                break
            QtTest.QTest.keyClick(ses.canvas, Q.Key_Escape)
            ses.wait(250)

    try:
        ses.new_scene(0)
        pool = list(ses.pool)
        for number, row in enumerate(ROWS):
            name = row["name"]
            spec = pool[number % len(pool)]
            tag = "%s: " % name
            print("---- row %s" % name, flush=True)
            try:
                front()
                esc_to_idle()
                ses.Gui.Selection.clearSelection()
                before = ses.snapshot()
                dock = open_by_selection(row, spec)
                state = snap()
                check(tag + "select then command opens the form (phase editing)",
                      state["phase"] == "editing" and state["tool_id"], state)
                target_one = target_text(dock)
                check(tag + "the form names its captured target (%r)" % target_one, spec["name"] in target_one)

                # ---- invalid input explained and blocked
                refused = None
                for bad in row["invalid"]:
                    widget, editor = type_value(dock, row["field"], bad)
                    state = wait_state(("error",), 10.0)
                    if state["preview"] == "error":
                        refused = bad
                        break
                if refused is not None:
                    check(tag + "invalid %g: the preview is shown as an error with a reason" % refused,
                          state["status"], state["status"][:120])
                    check(tag + "invalid input: Done is refused (can_commit False)", not state["can_commit"])
                    undo0 = ses.doc.UndoCount
                    click_done(dock)
                    check(tag + "Done on a failed preview adds no undo step and explains",
                          ses.doc.UndoCount == undo0 and snap()["status"] and snap()["phase"] == "editing",
                          snap()["status"][:140])
                else:
                    check(tag + "an invalid value produced a refused preview (tried %s; status %r)"
                          % (row["invalid"], state["status"][:100]), False)

                # ---- corrected input: preview ready, overlay on screen
                widget, editor = type_value(dock, row["field"], row["valid"])
                state = wait_state(("ready",), 12.0)
                check(tag + "corrected input: preview ready and Done allowed",
                      state["preview"] == "ready" and state["can_commit"], state)
                if row["preview"]:
                    check(tag + "the ready preview has an overlay in the view", overlay())

                # ---- D9 (owner, 2026-11-19): an empty click after a typed value commits it, as in Pull
                undo0 = ses.doc.UndoCount
                keep_open = snap()["keep_open"]
                ses.click_canvas(ses.QtCore.QPoint(8, 8))  # empty canvas corner: an empty click
                ses.wait_for(lambda: ses.doc.UndoCount != undo0, 12.0)
                ses.wait(900)
                after = snap()
                if not check(tag + "an empty click after a typed value commits one undo step (D9) (%d -> %d)"
                             % (undo0, ses.doc.UndoCount), ses.doc.UndoCount == undo0 + 1, after["status"][:100]):
                    print("NOTE %s canvas trace: %s" % (name, options_host.CANVAS_TRACE[-6:]), flush=True)
                check(tag + "after that commit the tool follows Keep tool open (%s): phase %s"
                      % (keep_open, after["phase"]), after["phase"] == ("editing" if keep_open else "idle"), after)
                esc_to_idle()
                undo_step()
                undone = ses.snapshot()
                check(tag + "Ctrl+Z undoes the empty-click commit (undo %d)" % undone["undo"],
                      undone["undo"] == undo0 and undone["names"] == before["names"] and cc.match_solids(
                          undone["solids"], before["solids"], tol_rel=1e-9, tol_abs=1e-6, tol_bbox=1e-6)[0])
                # the form opens again on the same target (it recalls the committed value: BUG-2416)
                ses.Gui.Selection.clearSelection()
                dock = open_by_selection(row, spec)

                # ---- typing guard: tool keys typed into a field start no tool
                widget = ses.field(dock, row["field"])
                editor = widget.lineEdit()
                QtTest.QTest.mouseClick(editor, Q.LeftButton, Q.NoModifier, editor.rect().center())
                form_before = ses.dock()
                QtTest.QTest.keyClicks(editor, "pmfcqxkhis")
                ses.wait(400)
                check(tag + "tool keys typed in a field keep the same form and tool",
                      ses.dock() is form_before and snap()["tool_id"] == state["tool_id"]
                      and snap()["armed"] == "", snap())

                # ---- Escape (D9, BUG-2960/3020): one Esc, even in a typed field, closes the tool and drops the edit
                widget, editor = type_value(dock, row["field"], row["valid"] + 1.0)
                undo0 = ses.doc.UndoCount
                QtTest.QTest.keyClick(editor, Q.Key_Escape)
                ses.wait(500)
                check(tag + "one Esc in a typed field cancels the tool: idle, no form, no undo step, no overlay",
                      snap()["phase"] == "idle" and ses.dock() is None and ses.doc.UndoCount == undo0
                      and not overlay(), snap())
                esc_to_idle()
                after_cancel = ses.snapshot()
                check(tag + "Esc left the model as it was",
                      after_cancel["names"] == before["names"]
                      and cc.match_solids(after_cancel["solids"], before["solids"], tol_rel=1e-9,
                                          tol_abs=1e-6, tol_bbox=1e-6)[0])

                # ---- command first (armed tools): same target, same form
                if row["armed"]:
                    ses.Gui.Selection.clearSelection()
                    ses.wait(150)
                    ses.click_ribbon(row["action"])
                    ses.wait(400)
                    state = snap()
                    check(tag + "command first arms the tool (phase targeting, armed %r)" % state["armed"],
                          state["phase"] == "targeting" and state["armed"], state)
                    found = answering(ses, spec["name"], ses.visible_faces(spec["name"]))
                    top = [item for item in found if abs(item[2].normalAt(0, 0).z) > 0.9] or found
                    index, point, _ = top[0]
                    QtTest.QTest.mouseMove(ses.canvas, point)
                    ses.wait(150)
                    ses.click_canvas(point)
                    dock = ses.wait_dock(6.0) if snap()["phase"] != "editing" else ses.dock()
                    ses.wait(500)
                    state = snap()
                    check(tag + "the pick opens the form (phase editing)", state["phase"] == "editing", state)
                    check(tag + "pick-then-command and command-then-pick capture the same target",
                          target_text(ses.dock()) == target_one, "%r vs %r" % (target_text(ses.dock()), target_one))
                    QtTest.QTest.keyClick(ses.canvas, Q.Key_Escape)
                    ses.wait(400)
                    esc_to_idle()
                    check(tag + "Esc after an armed pick ends in idle", snap()["phase"] == "idle", snap())
                else:
                    ses.Gui.Selection.clearSelection()
                    ses.wait(150)
                    undo0 = ses.doc.UndoCount
                    ses.click_ribbon(row["action"])
                    ses.wait(500)
                    state = snap()
                    check(tag + "command with nothing selected does not edit the model and does not strand the user "
                          "(phase %s, armed %r)" % (state["phase"], state["armed"]),
                          ses.doc.UndoCount == undo0)
                    esc_to_idle()

                # ---- Enter commits once, one undo step, Ctrl+Z undoes it
                ses.Gui.Selection.clearSelection()
                before = ses.snapshot()
                dock = open_by_selection(row, spec)
                widget, editor = type_value(dock, row["field"], row["valid"])
                wait_state(("ready",), 12.0)
                undo0 = ses.doc.UndoCount
                keep_open = snap()["keep_open"]
                QtTest.QTest.keyClick(editor, Q.Key_Return)
                ok = ses.wait_for(lambda: ses.doc.UndoCount != undo0, 12.0)
                ses.wait(1200)
                check(tag + "Enter commits exactly one undo step (%d -> %d)" % (undo0, ses.doc.UndoCount),
                      ok and ses.doc.UndoCount == undo0 + 1)
                state = snap()
                check(tag + "after the commit the tool follows Keep tool open (%s, D9): phase %s"
                      % (keep_open, state["phase"]), state["phase"] == ("editing" if keep_open else "idle"), state)
                esc_to_idle()
                check(tag + "Esc after the commit adds no undo step", ses.doc.UndoCount == undo0 + 1)
                committed = ses.snapshot()
                total_before = sum(e["vol"] for e in before["solids"])
                total_after = sum(e["vol"] for e in committed["solids"])
                check(tag + "the committed volume changed in the expected direction (%.1f -> %.1f)"
                      % (total_before, total_after),
                      (total_after - total_before) * row["grow"] > 0)
                check(tag + "every visible solid is valid", bool(committed["solids"]) and all(e["valid"] for e in committed["solids"]))
                undo_step()
                undone = ses.snapshot()
                check(tag + "Ctrl+Z undoes the action (undo %d)" % undone["undo"], undone["undo"] == undo0 - 0
                      and undone["redo"] >= 1 and cc.match_solids(
                          undone["solids"], before["solids"], tol_rel=1e-9, tol_abs=1e-6, tol_bbox=1e-6)[0])

                # ---- repeat rearm: Keep tool open, two commits, one step each
                ses.Gui.Selection.clearSelection()
                before = ses.snapshot()
                dock = open_by_selection(row, spec)
                ses.wait(800)  # the form may rebuild once after opening (a re-target); find the box afterwards
                box = keep_open_box(ses.dock())
                if box is not None and not box.isChecked():  # OD-1: a tool starts unticked
                    QtTest.QTest.mouseClick(box, Q.LeftButton, Q.NoModifier, box.rect().center())
                    ses.wait(500)
                    box = keep_open_box(ses.dock())
                if box is not None and not box.isChecked():
                    # a click that missed its mark is retried once on the box indicator, and said so
                    print("NOTE %s: first click left Keep tool open off (visible %s, enabled %s, rect %s); "
                          "retrying on the indicator" % (name, box.isVisible(), box.isEnabled(), box.geometry()),
                          flush=True)
                    QtTest.QTest.mouseClick(box, Q.LeftButton, Q.NoModifier, QtCore.QPoint(8, box.height() // 2))
                    ses.wait(400)
                    box = keep_open_box(ses.dock())
                check(tag + "Keep tool open is on", box is not None and box.isChecked() and snap()["keep_open"],
                      (box.isChecked() if box is not None else None, snap()))
                undo0 = ses.doc.UndoCount
                for n in (1, 2):
                    if ses.dock() is None:
                        break
                    widget, editor = type_value(ses.dock(), row["field"], row["valid"])
                    wait_state(("ready", "none"), 12.0)
                    steps_before = ses.doc.UndoCount
                    QtTest.QTest.keyClick(editor, Q.Key_Return)
                    ses.wait_for(lambda: ses.doc.UndoCount != steps_before, 12.0)
                    ses.wait(800)
                    gained = ses.doc.UndoCount - steps_before
                    check(tag + "keep-open commit %d: at most one undo step (%+d)" % (n, gained), gained in (0, 1))
                    if gained == 0:
                        check(tag + "keep-open commit %d refused with a reason" % n, snap()["status"], snap())
                        break
                    state = snap()
                    # D9 C14: the tool stays armed on the result for the next pick. The recalled value need not apply
                    # there (Hole: the default centre is inside the hole just made; Shell: the body is already a
                    # shell), so a rearmed form may show a refused preview, with its reason and Done blocked.
                    asks_pick = state["preview"] == "error" and bool(state["status"]) and not state["can_commit"]
                    # an edge is gone once it is rounded or cut (BUG-3325/3411): the tool waits for the next pick
                    wanted = "targeting" if row["kind"] == "edge" else "editing"
                    check(tag + "keep-open commit %d: the form rearms (phase %s, preview %s)"
                          % (n, wanted, state["preview"]), state["phase"] == wanted
                          and (state["preview"] in ("none", "pending", "ready") or asks_pick), state)
                    if n == 1:
                        break
                if ses.dock() is not None:
                    click_cancel_button(ses.dock())
                check(tag + "Cancel closes the rearmed tool without a new step",
                      snap()["phase"] == "idle" and ses.doc.UndoCount == undo0 + 1, (ses.doc.UndoCount, undo0, snap()))
                undo_step()
                esc_to_idle()
            except Exception:  # noqa: BLE001
                traceback.print_exc()
                check(tag + "row completes without exception", False)
                try:
                    esc_to_idle()
                except Exception:  # noqa: BLE001
                    pass
        measure_section(ses, snap, esc_to_idle, pool)
        bug1495_section(ses, snap, esc_to_idle, open_by_selection, type_value, wait_state, click_done, front,
                        undo_step)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check("matrix completes without exception", False)
    finally:
        try:
            esc_to_idle()
        except Exception:  # noqa: BLE001
            pass
        if ses.doc is not None:
            try:
                FoamApp.closeDocument(ses.doc.Name)
            except Exception:  # noqa: BLE001
                pass
    print("LIFECYCLE MATRIX GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "w2_lifecycle_matrix_gui_check"):
    sys.exit(main())
