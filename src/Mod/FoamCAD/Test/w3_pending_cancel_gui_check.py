# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-015 W3b B-D, BUG-1660 / BUG-1661 / BUG-1630 and the cancel rounds.

Input routes (named per section; every record says which):

* pending cue (BUG-1660) and cancel (N9-20 rounds): ribbon Pull button clicked with the real mouse, a canvas click
  on the top face, ``QTest.keyClicks`` into the distance editor, ``QTest.keyClick`` Esc. The document is "heavy" by
  the product's own rule (it holds hundreds of objects, so ``preview_jobs.likely_heavy`` is true and the preview
  runs in the background child). Latency = the first key event to the moment the pending cue was painted
  (``preview_jobs.LAST_PENDING`` stamps it from inside the product, after ``repaint``, before the snapshot).
* done gate (BUG-1630): ``show_options`` without a preview whose apply reports a refusal through
  ``_foamcad_set_invalid``; the Done button is clicked with the real mouse; a value is typed with ``keyClicks``.
* open progress and cancel (BUG-1661): ``FoamApp.openDocument`` of the 1,000-occurrence lightweight fixture
  (the call File > Open makes; the cancel runs hold the wait cursor ``Gui::Application::open`` holds, because the
  native file dialog cannot be driven from a script and ``FoamGui.open`` does not open an FCStd). A helper thread presses Esc (``keybd_event``, an operating-system key press, not a
  Qt event) or the left mouse button over the Cancel button (``mouse_event`` after ``SetCursorPos``) while the GUI
  thread is inside the native restore. The 10,000 fixture runs when FOAMCAD_W3BD_10K=1.

Environment: FOAMCAD_W3BD_OUT (record folder), FOAMCAD_W3BD_ROUNDS (6), FOAMCAD_W3BD_10K, FOAMCAD_Q20_DIR.
"""
# gui_evidence: this check sends real key presses (keybd_event Esc, and w4_h9_foreground's Alt tap), so the
# session expects operating-system keys while it runs instead of dropping them (BUG-2553 round 9).
GUI_EVIDENCE_REAL_KEYS = True
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import profile as _profile  # BUG-1763: per-thread; cProfile watches every thread since Python 3.12
import io
import json
import os
import tempfile
import pstats
import statistics
import sys
import threading
import time
import traceback
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
passed = failed = 0
RECORD = {"sections": {}}


def check(label, condition, detail=""):
    global passed, failed
    ok = bool(condition)
    passed += int(ok)
    failed += int(not ok)
    print("[%s] %s%s" % ("PASS" if ok else "FAIL", label, (" -- " + str(detail)) if detail else ""), flush=True)
    return ok


def ms(t0):
    return (time.perf_counter() - t0) * 1000.0


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtTest, QtWidgets

    for path in (str(MODULE), str(MODULE / "Test")):
        if path not in sys.path:
            sys.path.insert(0, path)
    import w4_h9_foreground as foreground  # BUG-1731
    from Gui import commands_assembly_scale as scale
    from Gui import options_host, preview, preview_jobs
    from Gui.commands import invoke, session
    from Gui.history_observer import install as install_history
    from foamcad.facade import Quantity

    out = Path(os.environ.get("FOAMCAD_W3BD_OUT", os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-w3_pending_cancel_gui_check")))
    out.mkdir(parents=True, exist_ok=True)
    rounds = int(os.environ.get("FOAMCAD_W3BD_ROUNDS", "6"))
    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()
    expected_hwnd = int(window.winId())
    Q = QtCore.Qt
    cleanup = []

    # Component safety regression: Qt remains ApplicationActive when another
    # owned top-level window has native foreground. A simulated global Esc
    # must not cancel the main window's restore in that state. Positive input
    # cases below still use real OS events; this probe is labelled separately.
    from types import SimpleNamespace
    other = QtWidgets.QWidget(None, QtCore.Qt.Window)
    other.setWindowTitle('FoamCAD foreground guard component check')
    other.resize(320, 100)
    old_key = scale._key_down
    try:
        other.show()
        owned, guard_state = foreground.bring_to_front(other)
        check('foreground guard fixture owns native foreground', owned and guard_state.get('os_foreground_is_window') is True)
        scale._key_down = lambda code: code == 0x1B
        ignored = not scale._OpenSession._cancel_pressed(SimpleNamespace(cancellable=True, esc_armed=True, button=None))
        check('component: main restore ignores simulated Esc for another foreground window', ignored)
        RECORD['sections']['foreground_guard'] = dict(route='component; simulated key, actual native foreground',
                                                      foreground=guard_state, ignored=ignored)
    finally:
        scale._key_down = old_key
        other.close()
        other.deleteLater()
        foreground.bring_to_front(window)

    def settle(ms_=60):
        end = time.perf_counter() + ms_ / 1000.0
        while time.perf_counter() < end:
            app.processEvents()
            time.sleep(0.003)

    def canvas_widget():
        for widget in window.findChildren(QtWidgets.QWidget):
            if widget.isVisible() and widget.inherits("QOpenGLWidget"):
                parent = widget.parentWidget()
                while parent is not None and not parent.inherits("Gui::View3DInventorViewer"):
                    parent = parent.parentWidget()
                if parent is not None:
                    return widget
        return None

    def dock():
        return window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")

    def text_of(widget):
        """The line edit's text, or None once Qt deleted it (G-W3: the form can be rebuilt under the check)."""
        import shiboken6
        return widget.text() if widget is not None and shiboken6.isValid(widget) else None

    def snap():
        return options_host.lifecycle_snapshot()

    def ensure_idle():
        for _ in range(4):
            if snap().get("phase") == "idle":
                return True
            form = dock()
            if form is not None and form.isVisible() and hasattr(form, "_foamcad_close"):
                form._foamcad_close()
            settle(300)
        return snap().get("phase") == "idle"

    # ------------------------------------------------------------------ section A: pending, cancel, re-arm
    def section_pull():
        mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
        doc = FoamApp.newDocument("w3bd_pull")
        cleanup.append(doc.Name)
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        view = FoamGui.activeDocument().activeView()
        view.viewAxonometric()
        session(doc)
        install_history().reconcile(doc, "w3bd")
        name = _settled(invoke("CAD.PRIMITIVE.CREATE", kind="box", length=mm(20), width=mm(20), height=mm(20))).created[0].identifier
        body = doc.getObject(name)
        for index in range(230):  # hidden filler: a heavy document that does not change what fitAll frames
            box = doc.addObject("Part::Box", "Filler%d" % index)
            box.Placement.Base = FoamApp.Vector(200 + (index % 15) * 30, (index // 15) * 30, 0)
            box.Visibility = False
        doc.recompute()
        install_history().reconcile(doc, "w3bd fillers")
        view.fitAll()
        settle(800)
        heavy = preview_jobs.likely_heavy(doc)
        check("the fixture document is heavy by the product's rule (%d objects)" % len(doc.Objects), heavy)
        canv = canvas_widget()
        top = next(i for i, f in enumerate(body.Shape.Faces, 1) if f.normalAt(0, 0).z > 0.9)
        cx, cy = view.getPointOnScreen(body.Shape.Faces[top - 1].CenterOfMass)
        ratio = canv.devicePixelRatioF()
        base_point = QtCore.QPoint(int(cx / ratio), int((view.getSize()[1] - cy - 1) / ratio))
        point = base_point

        seen = []
        original = preview_jobs._announce_pending

        def recording():
            original()
            form = dock()
            seen.append({"t": time.perf_counter(), "status": form._foamcad_status.text() if form is not None else None,
                         "icon": bool(form.findChild(QtWidgets.QLabel, "FoamCADOptionsStatusIcon").isVisible())
                         if form is not None else None})
        preview_jobs._announce_pending = recording

        events = []

        class SelectionLog:
            def addSelection(self, doc_name, obj_name, sub, pos):  # noqa: N802
                events.append(("add", obj_name, sub))

            def clearSelection(self, doc_name):  # noqa: N802
                events.append(("clear", doc_name))

            def setPreselection(self, doc_name, obj_name, sub):  # noqa: N802
                events.append(("pre", obj_name, sub))

            def removePreselection(self, doc_name, obj_name, sub):  # noqa: N802
                events.append(("unpre", obj_name))
        selection_log = SelectionLog()
        FoamGui.Selection.addObserver(selection_log)

        def arm(offset=0):
            # QTest stamps its synthetic events a few ms apart, so a second click on the same pixel is delivered by Qt
            # as a double click, which the 3D view does not select with (run3/run4: "form_after_api_selection": true
            # while the real click selected nothing). Each round clicks a different pixel on the 20 mm top face.
            ensure_idle()
            settle(300)
            # The options dock changes the canvas size, so the face centre is projected again for every round.
            cx2, cy2 = view.getPointOnScreen(body.Shape.Faces[top - 1].CenterOfMass)
            ratio2 = canv.devicePixelRatioF()
            point = QtCore.QPoint(int(cx2 / ratio2) + offset, int((view.getSize()[1] - cy2 - 1) / ratio2))
            FoamGui.Selection.clearSelection()
            settle(150)
            button = next(w for w in window.findChildren(QtWidgets.QToolButton, "FoamCADRibbon_FoamCAD_Pull")
                          if w.isVisible())
            QtTest.QTest.mouseClick(button, Q.LeftButton)
            settle(300)
            QtTest.QTest.mouseMove(canv, point)
            settle(150)
            events.clear()
            QtTest.QTest.mouseClick(canv, Q.LeftButton, Q.NoModifier, point)
            settle(1200)
            form = dock()
            retried = 0
            if form is not None and "distance" not in getattr(form, "_foamcad_fields", {}):
                retried = 1
                QtTest.QTest.mouseClick(canv, Q.LeftButton, Q.NoModifier, point)
                settle(1200)
                form = dock()
            if form is None or not form.isVisible() or "distance" not in getattr(form, "_foamcad_fields", {}):
                try:  # why the pick did not open the form (kept in the record)
                    switch = getattr(body.ViewObject, "SwitchNode", None)
                    info = view.getObjectInfo((int(cx), int(cy)), 4.0)
                    diag = {"selection_events": list(events), "point": (point.x(), point.y()),
                            "canvas": (canv.width(), canv.height(), canv.hasFocus(), canv.isVisible()),
                            "selection": [(s.ObjectName, list(s.SubElementNames)) for s in FoamGui.Selection.getSelectionEx()],
                            "visibility": body.Visibility, "switch": switch.whichChild.getValue() if switch is not None else None,
                            "overlay": preview._OVERLAY[0] is not None, "info": info and info.get("Object"),
                            "lifecycle": dict(snap())}
                except Exception as exc:  # noqa: BLE001
                    diag = {"error": str(exc)}
                try:
                    from Gui import toolmode, gestures
                    diag["toolmode"] = {"firing": toolmode._FIRING[0], "was_ready": toolmode._WAS_READY[0],
                                        "armed": getattr(toolmode._ARMED[0], "tool_id", None),
                                        "handle_owns_pointer": gestures.handle_owns_pointer(),
                                        "filter": toolmode._selection_filter()}
                    # which part is broken: the canvas click, or the tool? try each separately
                    QtTest.QTest.mouseMove(canv, QtCore.QPoint(5, 5))
                    settle(200)
                    QtTest.QTest.mouseMove(canv, point)
                    settle(200)
                    QtTest.QTest.mouseClick(canv, Q.LeftButton, Q.NoModifier, point)
                    settle(800)
                    diag["after_move_away_and_click"] = [(s.ObjectName, list(s.SubElementNames))
                                                         for s in FoamGui.Selection.getSelectionEx()]
                    diag["form_after_that"] = "distance" in getattr(dock(), "_foamcad_fields", {}) if dock() else False
                    if not diag["form_after_that"]:
                        FoamGui.Selection.addSelection(body, "Face%d" % top)
                        settle(800)
                        diag["form_after_api_selection"] = "distance" in getattr(dock(), "_foamcad_fields", {}) if dock() else False
                except Exception as exc:  # noqa: BLE001
                    diag["probe_error"] = str(exc)
                RECORD["sections"].setdefault("arm_failures", []).append(diag)
                print("  arm failure: %s" % diag, flush=True)
                return None, retried
            editor = form._foamcad_fields["distance"][0].lineEdit()
            QtTest.QTest.mouseClick(editor, Q.LeftButton, Q.NoModifier, editor.rect().center())
            settle(150)
            return editor, retried

        if os.environ.get("FOAMCAD_H9_RETIRE") == "nosetparent":  # BUG-1763 A/B: stock _retire minus dock.setParent(None)
            def _retire_variant(dock_):
                options_host._hand_back_focus(dock_)
                dock_.close()
                window_ = FoamGui.getMainWindow()
                if window_ is not None:
                    window_.removeDockWidget(dock_)
                dock_.deleteLater()
                options_host._ensure_active_window()
                for name_ in [key for key in vars(dock_) if key.startswith(('_foamcad_', 'request_'))]:
                    if name_ != '_foamcad_replacing':
                        delattr(dock_, name_)
            options_host._retire = _retire_variant
            RECORD["sections"]["retire_variant"] = "nosetparent"
        pending_ms, cue_text_ms, acks, discards, rearm, profiles, first_esc = [], [], [], [], [], [], []
        digits = ["7", "4", "9", "3", "8", "5", "2", "6"]
        try:
            for index in range(rounds):
                editor, retried = arm((0, 14, -14, 28, -28, 7, -7, 21)[index % 8])
                rearm.append({"round": index, "armed": editor is not None, "retried": retried})
                if editor is None:
                    print("  round %d: could not arm (phase=%s)" % (index, snap().get("phase")), flush=True)
                    continue
                QtTest.QTest.keyClick(editor, Q.Key_A, Q.ControlModifier)
                settle(60)
                before = len(seen)
                previous = preview._OVERLAY[0]
                t0 = time.perf_counter()
                QtTest.QTest.keyClicks(editor, digits[index % len(digits)])
                form = dock()
                cue_text_ms.append(ms(t0) if form._foamcad_status.text() == preview_jobs.PENDING_TEXT else float("inf"))
                deadline = time.perf_counter() + 12
                while time.perf_counter() < deadline:
                    app.processEvents()
                    if preview._OVERLAY[0] is not None and preview._OVERLAY[0] is not previous and not preview_jobs.busy():
                        break
                    time.sleep(0.002)
                got = len(seen) > before
                if got:
                    pending_ms.append((seen[before]["t"] - t0) * 1000.0)
                    RECORD["sections"].setdefault("pending_samples", []).append(
                        {"round": index, "latency_ms": round(pending_ms[-1], 1), "status": seen[before]["status"],
                         "icon_visible": seen[before]["icon"]})
                ready = preview._OVERLAY[0] is not None and preview._OVERLAY[0] is not previous
                check("round %d: a heavy preview announced pending and then delivered (cue=%s ready=%s)" % (
                    index, got, ready), got and ready)
                after_text = dock()._foamcad_status.text() if dock() is not None else ""
                check("round %d: the pending text is gone once the preview landed (%r)" % (index, after_text),
                      preview_jobs.PENDING_TEXT not in after_text)
                settle(150)
                # cancel. D9 (owner 2026-11-19, PLAN-024 INTERACTION-CONTRACT): Esc closes the tool in one press with
                # 0 undo steps, the typed value and its preview dropped (the BUG-2650 two-press revert-then-close
                # expectation is withdrawn).
                undo_before = doc.UndoCount
                # BUG-1763: cProfile (sys.monitoring, all threads) put the worker supervisor's polling into the
                # handler's profile and inflated the one profiled ack to 320 ms. Profile on this thread only, and
                # keep the profiled round out of the budgeted samples. BUG-2649: the pure-Python Profile has no
                # enable()/disable(); runcall installs it with sys.setprofile, on this thread only.
                profiler = _profile.Profile(time.perf_counter) if index == 0 and not os.environ.get("FOAMCAD_H9_NOPROFILE") else None
                t1 = time.perf_counter()
                if profiler is not None:
                    profiler.runcall(QtTest.QTest.keyClick, editor, Q.Key_Escape)
                else:
                    QtTest.QTest.keyClick(editor, Q.Key_Escape)
                ack = discard = None
                while ms(t1) < 6000:
                    app.processEvents()
                    if ack is None and snap().get("phase") != "editing":
                        ack = ms(t1)
                    if ack is not None and discard is None and not preview_jobs.busy() and preview._OVERLAY[0] is None:
                        discard = ms(t1)
                        break
                    time.sleep(0.001)
                first_esc.append({"round": index, "closed_ms": ack and round(ack, 1), "phase": snap().get("phase"),
                                  "undo": doc.UndoCount - undo_before})
                if ack is not None and profiler is not None:
                    RECORD["sections"]["profiled_cancel_ack_ms"] = round(ack, 1)
                elif ack is not None:
                    acks.append(ack)
                if discard is not None:
                    discards.append(discard)
                if profiler is not None:
                    stream = io.StringIO()
                    pstats.Stats(profiler, stream=stream).sort_stats("cumulative").print_stats(28)
                    (out / "cancel-profile-round0.txt").write_text(stream.getvalue(), encoding="utf-8")
                settle(200)
        finally:
            preview_jobs._announce_pending = original
            FoamGui.Selection.removeObserver(selection_log)
            ensure_idle()
        RECORD["sections"]["pull"] = {"pending_ms": [round(v, 1) for v in pending_ms],
                                      "cue_text_after_keys_ms": [round(v, 1) for v in cue_text_ms],
                                      "cancel_ack_ms": [round(v, 1) for v in acks],
                                      "cancel_discard_ms": [round(v, 1) for v in discards], "rearm": rearm,
                                      "first_esc": first_esc}
        closed = [r for r in first_esc if r["closed_ms"] is not None]
        check("D9: one Esc closed the tool in %d of %d rounds" % (len(closed), len(first_esc)),
              len(closed) == len(first_esc) and len(first_esc) >= max(3, rounds - 1), first_esc)
        check("D9: Esc committed nothing (undo +%s)" % [r["undo"] for r in first_esc],
              all(r["undo"] == 0 for r in first_esc), first_esc)
        check("every round re-armed Pull after the previous cancel (%d of %d)" % (
            sum(1 for r in rearm if r["armed"]), rounds), all(r["armed"] for r in rearm) and len(rearm) == rounds,
            rearm)
        check("pending cue samples: %d" % len(pending_ms), len(pending_ms) >= max(3, rounds - 1))
        if pending_ms:
            check("heavy preview shows pending within 250 ms (max %.0f ms)" % max(pending_ms), max(pending_ms) <= 250.0,
                  [round(v) for v in pending_ms])
        check("the pending text is on the status line when the keystroke returns", cue_text_ms and
              all(v < 250.0 for v in cue_text_ms), [round(v) for v in cue_text_ms])
        check("cancel samples: %d acknowledged, %d discarded" % (len(acks), len(discards)),
              len(acks) >= max(3, rounds - 1) and len(discards) >= max(3, rounds - 1))
        if acks:
            check("cancel acknowledged within 250 ms (max %.0f ms)" % max(acks), max(acks) <= 250.0,
                  [round(v) for v in acks])
        if discards:
            check("cancel worker discard within 2000 ms (max %.0f ms)" % max(discards), max(discards) <= 2000.0)
        try:
            FoamApp.closeDocument(doc.Name)
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------------ section B: preview-less Done gate
    def section_gate():
        doc = FoamApp.newDocument("w3bd_gate")
        cleanup.append(doc.Name)
        FoamApp.setActiveDocument(doc.Name)
        applied = []

        def apply(values):
            from types import SimpleNamespace
            value = float(values.get("value") or 0)
            if value <= 0:
                options_host.report_status(dock(), "Value must be positive", invalid=True)
                return SimpleNamespace(status="REJECTED", succeeded=False, needs_review=False, message="Value must be positive",
                                       artifacts=())
            applied.append(value)
            return SimpleNamespace(status="COMMITTED", succeeded=True, needs_review=False, message="ok", artifacts=())

        form = options_host.show_options("W3bdGate", "Gate check", (options_host.OptionField(
            "value", "Value", "number", 0.0, minimum=-100.0, maximum=100.0),), apply)
        settle(400)
        form = dock()
        check("the preview-less form opens", form is not None and form.isVisible())
        done = form._foamcad_apply_button
        QtTest.QTest.mouseClick(done, Q.LeftButton)
        settle(300)
        check("Done on a refused value explains it (%r)" % snap()["status"], "positive" in snap()["status"])
        check("a refused preview-less form cannot commit (can_commit=%s)" % snap()["can_commit"], not snap()["can_commit"])
        QtTest.QTest.mouseClick(done, Q.LeftButton)
        settle(300)
        check("a second Done is refused by the gate with the same reason and applies nothing",
              not applied and "positive" in snap()["status"], snap()["status"])
        editor = form._foamcad_fields["value"][0]
        editor = editor.lineEdit() if hasattr(editor, "lineEdit") else editor
        QtTest.QTest.mouseClick(editor, Q.LeftButton, Q.NoModifier, editor.rect().center())
        QtTest.QTest.keyClick(editor, Q.Key_A, Q.ControlModifier)
        QtTest.QTest.keyClicks(editor, "5")
        settle(300)
        check("editing a value lifts the block (can_commit=%s)" % snap()["can_commit"], snap()["can_commit"])
        QtTest.QTest.mouseClick(done, Q.LeftButton)
        settle(500)
        check("Done now applies the typed value once (%s)" % applied, applied == [5.0])
        ensure_idle()
        try:
            FoamApp.closeDocument(doc.Name)
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------------ section C: open progress and cancel
    def wait_mid_restore(delay_s, give_up_s=8.0):
        """Wait until the restore is a fifth of the way through (the product polls the Esc key / mouse button state at
        its progress ticks, and ticks stop once the last object is restored), not for a fixed time: a quick machine
        finishes the objects before a fixed delay, and then there is no tick left to see the press."""
        time.sleep(delay_s * 0.2)
        end = time.perf_counter() + give_up_s
        while time.perf_counter() < end:
            state = scale.OPEN_STATE
            total = state.get("total") or 0
            if total and state.get("count", 0) >= 0.2 * total:
                return True
            if state.get("finished"):
                return False
            time.sleep(0.01)
        return False

    def press_esc_later(delay_s, hold_s, stamp):
        import ctypes

        def run():
            if not wait_mid_restore(delay_s):
                stamp['error'] = 'injection missed the restore phase'
                return
            ctypes.windll.user32.GetForegroundWindow.restype = ctypes.c_void_p
            if int(ctypes.windll.user32.GetForegroundWindow() or 0) != expected_hwnd:
                stamp['error'] = 'FoamCAD lost native foreground before Esc'
                return
            stamp["t"] = time.perf_counter()
            ctypes.windll.user32.keybd_event(0x1B, 0, 0, 0)
            time.sleep(hold_s)
            ctypes.windll.user32.keybd_event(0x1B, 0, 2, 0)
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        return thread

    def click_cancel_later(delay_s, hold_s, stamp):
        import ctypes

        def run():
            if not wait_mid_restore(delay_s):
                stamp['error'] = 'injection missed the restore phase'
                return
            rect = scale.OPEN_STATE.get("button_rect")
            if not rect:
                stamp["error"] = "no cancel button rect published"
                return
            x, y = int(rect[0] + rect[2] / 2), int(rect[1] + rect[3] / 2)
            stamp['target_rect'] = list(rect)
            stamp['target_point'] = [x, y]
            user32 = ctypes.windll.user32
            class Point(ctypes.Structure):
                _fields_ = [('x', ctypes.c_long), ('y', ctypes.c_long)]
            def native_state():
                cursor = Point()
                got = bool(user32.GetCursorPos(ctypes.byref(cursor)))
                user32.GetForegroundWindow.restype = ctypes.c_void_p
                return dict(cursor=[cursor.x, cursor.y] if got else None,
                            foreground=int(user32.GetForegroundWindow() or 0),
                            left_down=bool(user32.GetAsyncKeyState(0x01) & 0x8000))
            desktop = [user32.GetSystemMetrics(i) for i in (76, 77, 78, 79)]
            stamp['native_desktop'] = desktop
            stamp['before_cursor_move'] = native_state()
            if not (desktop[0] <= x < desktop[0] + desktop[2] and desktop[1] <= y < desktop[1] + desktop[3]):
                stamp['error'] = 'Cancel center outside native desktop; no OS click sent'
                return
            stamp['set_cursor_ok'] = bool(user32.SetCursorPos(x, y))
            stamp['after_cursor_move'] = native_state()
            if stamp['after_cursor_move']['cursor'] != [x, y]:
                stamp['error'] = 'OS cursor clamped or moved away from requested Cancel center'
                return
            time.sleep(0.15)
            ctypes.windll.user32.GetForegroundWindow.restype = ctypes.c_void_p
            if int(ctypes.windll.user32.GetForegroundWindow() or 0) != expected_hwnd:
                stamp['error'] = 'FoamCAD lost native foreground before Cancel click'
                return
            # BUG-2651: the click must land on FoamCAD's own window, not on one stacked over the Cancel button.
            from ctypes import wintypes
            user32.WindowFromPoint.argtypes = [wintypes.POINT]
            user32.WindowFromPoint.restype = ctypes.c_void_p
            stamp['window_at_point'] = native_window(user32.WindowFromPoint(wintypes.POINT(x, y)), root=True)
            if stamp['window_at_point'].get('hwnd') != expected_hwnd:
                stamp['error'] = 'another window covers the Cancel button; no OS click sent'
                return
            stamp["t"] = time.perf_counter()
            ctypes.windll.user32.mouse_event(0x0002, 0, 0, 0, 0)  # left down
            stamp['after_left_down'] = native_state()
            time.sleep(hold_s)
            ctypes.windll.user32.mouse_event(0x0004, 0, 0, 0, 0)  # left up
            stamp['after_left_up'] = native_state()
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        return thread

    def native_window(hwnd, root=False):
        """BUG-2651: who a native window belongs to (no titles: class and executable name only)."""
        import ctypes
        from ctypes import wintypes
        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        user32.GetAncestor.restype = ctypes.c_void_p
        user32.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD)]
        user32.GetClassNameW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
        hwnd = int(hwnd or 0)
        if hwnd and root:
            hwnd = int(user32.GetAncestor(hwnd, 2) or 0)  # GA_ROOT
        info = {"hwnd": hwnd}
        if not hwnd:
            return info
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        name = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, name, 256)
        info.update(pid=pid.value, ours=pid.value == os.getpid(), cls=name.value)
        handle = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
        if handle:
            path = ctypes.create_unicode_buffer(520)
            size = wintypes.DWORD(520)
            if kernel32.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size)):
                info["exe"] = os.path.basename(path.value)
            kernel32.CloseHandle(handle)
        return info

    def status_point():
        bar = window.statusBar()
        corner = bar.mapToGlobal(QtCore.QPoint(bar.width() - 40, bar.height() // 2))  # where the Cancel button sits
        ratio = window.devicePixelRatioF()
        return int(corner.x() * ratio), int(corner.y() * ratio)

    def covered_by():
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        user32.WindowFromPoint.argtypes = [wintypes.POINT]
        user32.WindowFromPoint.restype = ctypes.c_void_p
        x, y = status_point()
        return dict(native_window(user32.WindowFromPoint(wintypes.POINT(x, y)), root=True), point=[x, y])

    def secure_click_target():
        """BUG-2651: make sure the Cancel button's spot is FoamCAD's own window before a real click is sent."""
        found = covered_by()
        tried = [dict(found, screen=window.screen().name())]
        if found.get("hwnd") == expected_hwnd:
            return dict(found, tried=tried)
        for screen in app.screens():
            if screen is window.screen():
                continue
            area = screen.availableGeometry()
            window.showNormal()
            window.setGeometry(area.x() + 8, area.y() + 31, min(1280, area.width() - 16), min(839, area.height() - 39))
            settle(400)
            foreground.bring_to_front(window)
            settle(200)
            found = covered_by()
            tried.append(dict(found, screen=screen.name()))
            if found.get("hwnd") == expected_hwnd:
                break
        return dict(found, tried=tried, moved=len(tried) > 1)

    def foreground_watch(changes, stop):
        """BUG-2651: every native foreground change while an open runs, with the owner of the new foreground."""
        import ctypes
        user32 = ctypes.windll.user32
        user32.GetForegroundWindow.restype = ctypes.c_void_p
        t0 = time.perf_counter()

        def run():
            last = None
            while not stop.is_set():
                hwnd = int(user32.GetForegroundWindow() or 0)
                if hwnd != last:
                    last = hwnd
                    changes.append(dict(native_window(hwnd), ms=round((time.perf_counter() - t0) * 1000.0, 1)))
                time.sleep(0.002)
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        return thread

    def sampler(samples, stop):
        def run():
            while not stop.is_set():
                state = dict(scale.OPEN_STATE)
                if state:
                    samples.append((time.perf_counter(), state.get("count", 0), bool(state.get("finished"))))
                time.sleep(0.2)
        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        return thread

    def fit_open_test_window():
        # A real mouse cannot click a status bar below the desktop. Resize the
        # consumer window before input; do not hide an excessive product minimum.
        screen = window.screen() or app.primaryScreen()
        available = screen.availableGeometry()
        def rect(r): return [r.x(), r.y(), r.width(), r.height()]
        before = window.frameGeometry()
        client = window.geometry()
        minimum, hint = window.minimumSize(), window.minimumSizeHint()
        left, top = client.x() - before.x(), client.y() - before.y()
        extra_w, extra_h = before.width() - client.width(), before.height() - client.height()
        required_w = max(minimum.width(), hint.width(), 0) + extra_w
        required_h = max(minimum.height(), hint.height(), 0) + extra_h
        info = dict(before=rect(before), available=rect(available), minimum=[minimum.width(), minimum.height()],
                    minimum_hint=[hint.width(), hint.height()], required_frame=[required_w, required_h],
                    device_pixel_ratio=window.devicePixelRatioF(), docks=[dict(name=d.objectName(), visible=d.isVisible(),
                    minimum=[d.minimumWidth(), d.minimumHeight()], hint=[d.minimumSizeHint().width(), d.minimumSizeHint().height()])
                    for d in window.findChildren(QtWidgets.QDockWidget) if d.isVisible()])
        if required_w > available.width() or required_h > available.height():
            info['error'] = 'BUG-1542: window minimum exceeds available screen'
            return False, info
        if not available.contains(before):
            window.showNormal()
            width = max(required_w - extra_w, min(client.width(), available.width() - extra_w))
            height = max(required_h - extra_h, min(client.height(), available.height() - extra_h))
            window.setGeometry(available.x() + left, available.y() + top, width, height)
            settle(400)
        info['after'] = rect(window.frameGeometry())
        ok = available.contains(window.frameGeometry())
        if not ok:
            info['error'] = 'window still exceeds available screen after consumer resize'
        return ok, info

    def one_open(label, fixture, mode, delay=1.5, attempt=1):
        path = Path(os.environ.get("FOAMCAD_Q20_DIR", os.path.join(os.environ.get("TEMP", ""), "foamcad-q20"))) / fixture
        if not path.is_file():
            check("%s: fixture %s exists" % (label, path), False)
            return None
        # A retry repeats these preconditions; they are recorded again only when they fail (one check each per open).
        pre = check if attempt == 1 else (lambda name, ok, detail=None: ok or check(name, ok, detail))
        fit_ok, fit_state = fit_open_test_window()
        pre('%s: window fits available screen before real input' % label, fit_ok, fit_state)
        if not fit_ok:
            RECORD['sections'].setdefault('open', []).append(dict(label=label, mode=mode, window_fit=fit_state,
                                                                  input_error=fit_state.get('error')))
            (out / 'w3_pending_cancel_partial.json').write_text(json.dumps(RECORD, indent=1, default=str), encoding='utf-8')
            return None
        # BUG-1731: OS-level input needs FoamCAD in front; activateWindow alone loses to the foreground lock.
        cover = None
        if mode == "button" and attempt == 1 and os.environ.get("FOAMCAD_W3BD_COVER"):
            # BUG-2651 self-test: a topmost, non-activating window over the whole screen, as PickerHost's dim was.
            cover = QtWidgets.QWidget(None, Q.Tool | Q.FramelessWindowHint | Q.WindowStaysOnTopHint
                                      | Q.WindowDoesNotAcceptFocus)
            cover.setAttribute(Q.WA_ShowWithoutActivating)
            cover.setWindowOpacity(0.3)
            cover.setGeometry(window.screen().geometry())
            cover.show()
            settle(300)
            RECORD["sections"]["cover_selftest"] = {"screen": window.screen().name()}
        in_front, front_state = foreground.bring_to_front(window)
        if mode == "button":
            # BUG-2651: a foreign topmost window (PickerHost.exe's Shell_SystemDim over a whole monitor) took the
            # OS click. Click only where FoamCAD's own window is on top; move to another screen if this one is covered.
            front_state = dict(front_state, target=secure_click_target())
            in_front = in_front and front_state["target"].get("hwnd") == expected_hwnd
        pre("%s: FoamCAD is the foreground application before real input (%s)" % (label, front_state), in_front)
        settle(300)
        before = set(FoamApp.listDocuments())
        try:
            return _one_open_input(label, path, mode, delay, attempt, fit_state, front_state, before)
        finally:
            if cover is not None:
                cover.close()
                cover.deleteLater()

    def _one_open_input(label, path, mode, delay, attempt, fit_state, front_state, before):
        fixture = path.name
        scale.OPEN_STATE.clear()
        scale._CHECKED.clear()
        samples, stamp, stop, changes = [], {}, threading.Event(), []
        sampler(samples, stop)
        foreground_watch(changes, stop)
        helper = None
        if mode == "esc":
            helper = press_esc_later(delay, 1.0, stamp)
        elif mode == "button":
            helper = click_cancel_later(delay, 1.0, stamp)
        t0 = time.perf_counter()
        opened = None
        open_error = ''
        if mode == "none":
            opened = FoamApp.openDocument(str(path))
        else:
            # File > Open (Gui::Application::open) holds a wait cursor for the whole call and then runs
            # FoamApp.openDocument; the native file dialog cannot be driven here, so the check holds the same cursor.
            QtWidgets.QApplication.setOverrideCursor(Q.WaitCursor)
            try:
                opened = FoamApp.openDocument(str(path))
            except Exception as exc:
                open_error = str(exc)
                if 'cancel' not in open_error.lower():
                    raise
            finally:
                QtWidgets.QApplication.restoreOverrideCursor()
        call_ms = ms(t0)
        name = opened.Name if opened is not None else None
        settle(1500)
        stop.set()
        if helper is not None:
            helper.join(3)
        state = dict(scale.OPEN_STATE)
        counts = sorted({c for _, c, f in samples if not f})
        row = {"label": label, "mode": mode, "open_call_ms": round(call_ms, 1), "total": state.get("total"),
               "open_error": open_error, "native_abort_requested": state.get("native_abort_requested"),
               "input_error": stamp.get('error'), "target_rect": stamp.get('target_rect'),
               "input_trace": stamp, "window_fit": fit_state,
               "last_button_hit": state.get('last_button_hit'), "foreground_before": front_state,
               "count": state.get("count"), "shown": state.get("shown"), "cancelled": state.get("cancelled"),
               "closed": state.get("closed"), "distinct_counts_while_blocked": len(counts),
               "first_shown_ms": round((state["shown_at"] - t0) * 1000.0, 1) if state.get("shown_at") else None,
               "attempt": attempt, "foreground_changes": changes}
        if mode != "none" and stamp.get("t") and state.get("cancel_painted"):
            row["cancel_ack_ms"] = round((state["cancel_painted"] - stamp["t"]) * 1000.0, 1)
            row["cancel_return_ms"] = round((t0 + call_ms / 1000 - stamp["t"]) * 1000.0, 1)
        lost = [c for c in changes if c.get("hwnd") != expected_hwnd]
        if mode != "none" and attempt == 1 and not state.get("cancel_seen") and (
                lost or "foreground" in (stamp.get("error") or "") or "covers" in (stamp.get("error") or "")):
            # BUG-2651: the OS input never reached FoamCAD because the native foreground left it (another
            # application, or a transition with no foreground at all). That says nothing about the product's cancel;
            # keep the attempt as evidence, bring FoamCAD to the front again and run the open once more.
            RECORD["sections"].setdefault("open_retries", []).append(row)
            print("  open %s: foreground lost, retrying once: %s" % (label, json.dumps(row, default=str)), flush=True)
            if name and name in FoamApp.listDocuments():
                try:
                    FoamApp.closeDocument(name)
                except Exception:  # noqa: BLE001
                    pass
            settle(500)
            return one_open(label, fixture, mode, delay, attempt=2)
        RECORD["sections"].setdefault("open", []).append(row)
        (out / "w3_pending_cancel_partial.json").write_text(json.dumps(RECORD, indent=1, default=str), encoding="utf-8")
        print("  open %s: %s" % (label, json.dumps(row)), flush=True)
        check("%s: the progress bar was shown for %s objects" % (label, state.get("total")),
              bool(state.get("shown")) and (state.get("total") or 0) >= scale.LARGE_OPEN_OBJECTS)
        # The first object is created after the native prelude (document, views); nothing of ours can run before it.
        check("%s: progress shown at the first object of the restore (%s ms after the call, %s ms total)" % (
            label, row["first_shown_ms"], row["open_call_ms"]),
              (row["first_shown_ms"] is not None and row["first_shown_ms"] <= 0.5 * row["open_call_ms"])
              if mode == 'none' else bool(state.get('shown_at') and stamp.get('t') and state['shown_at'] <= stamp['t']))
        check("%s: the progress bar is cancellable only on the File > Open route (cancellable=%s)" % (
            label, state.get("cancellable")), bool(state.get("cancellable")) == (mode != "none"))
        check("%s: the count advanced while the GUI thread was inside the open (%d distinct values)" % (
            label, len(counts)), len(counts) >= 3 if mode == 'none' else
              (state.get('count') or 0) >= max(2, int(0.2 * (state.get('total') or 0))))
        if mode == "none":
            check("%s: the document stayed open with its objects (%d)" % (label, len(opened.Objects)),
                  name in FoamApp.listDocuments() and len(opened.Objects) > 500 and not state.get("cancelled"))
        else:
            check("%s: native restore interrupted before all objects, not closed after completion" % label,
                  bool(state.get('native_abort_requested')) and 'cancel' in open_error.lower()
                  and 0 < (state.get('count') or 0) < (state.get('total') or 0), row)
            check("%s: the cancel was seen and acknowledged within 250 ms of the key/button press (%s ms)" % (
                label, row.get("cancel_ack_ms")), row.get("cancel_ack_ms") is not None and row["cancel_ack_ms"] <= 250.0,
                stamp.get("error", ""))
            check("%s: the cancelled document was closed" % label,
                  set(FoamApp.listDocuments()) <= before and state.get("closed"))
        if name and name in FoamApp.listDocuments():
            try:
                FoamApp.closeDocument(name)
            except Exception:  # noqa: BLE001
                pass
        settle(500)
        return row

    try:
        for label, runner in (("pull", section_pull), ("gate", section_gate)):
            print("---- %s" % label, flush=True)
            try:
                runner()
            except Exception:  # noqa: BLE001
                traceback.print_exc()
                check("section %s completes without exception" % label, False)
        print("---- open", flush=True)
        try:
            one_open("1000 lightweight, no cancel", "q20_1000_lightweight.FCStd", "none")
            one_open("1000 lightweight, Esc", "q20_1000_lightweight.FCStd", "esc")
            one_open("1000 lightweight, Cancel button", "q20_1000_lightweight.FCStd", "button")
            if os.environ.get("FOAMCAD_W3BD_10K"):
                one_open("10000 lightweight, no cancel", "q20_10000_lightweight.FCStd", "none")
                one_open("10000 lightweight, Esc", "q20_10000_lightweight.FCStd", "esc")
                one_open("10000 lightweight, Cancel button", "q20_10000_lightweight.FCStd", "button")
        except Exception:  # noqa: BLE001
            traceback.print_exc()
            check("section open completes without exception", False)
    finally:
        for name in cleanup:
            if name in FoamApp.listDocuments():
                try:
                    FoamApp.closeDocument(name)
                except Exception:  # noqa: BLE001
                    pass
        (out / "w3_pending_cancel_record.json").write_text(json.dumps(RECORD, indent=1, default=str), encoding="utf-8")
    print("W3B-D PENDING/CANCEL GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "w3_pending_cancel_gui_check"):
    sys.exit(main())
