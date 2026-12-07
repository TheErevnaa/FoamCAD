# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-015 W3 N9-M1R2, BUG-1593 (Ctrl+Z lost after a tool's Done).

BUG-1495 fixed the Hole -> Done route; the N = 1000 campaign then lost one Ctrl+Z after Pull (chamfer) -> Done.
This check generalises the oracle to EVERY form-opening tool and every way a form ends, with REAL input only
(QTest clicks and keys): after the commit the main window must be the active window and the keyboard must have a
focus owner, and Ctrl+Z (sent to the canvas on even rounds, to whatever holds focus on odd rounds) must undo
within 3 s.

Per round the end route varies: Done click, Done click with the in-canvas dimension pill holding the focus,
Enter in the field, Ctrl+Enter, and Cancel / Esc (no commit; the keyboard owner is still judged).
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
ROUNDS_PER_ROW = 5
BUDGET_S = 640  # the whole session is bounded at 900 s by run.sh and a timed-out session leaves no record
START = time.time()

#: (name, ribbon action, target kind, field, value, extra combo set before typing)
ROWS = [
    ("Pull face", "FoamCAD_Pull", "face", "distance", 3.0, None),
    ("Pull chamfer", "FoamCAD_Pull", "edge", "distance", 1.5, ("mode", "Chamfer")),
    ("Move face", "FoamCAD_MoveFace", "face", "distance", 3.0, None),
    ("Offset face", "FoamCAD_OffsetFace", "face", "distance", 2.0, None),
    ("Fillet", "FoamCAD_Fillet", "edge", "radius", 1.5, None),
    ("Chamfer", "FoamCAD_Chamfer", "edge", "distance", 1.5, None),
    ("Hole", "FoamCAD_Hole", "face", "diameter", 4.0, None),
    ("Shell", "FoamCAD_Shell", "face", "thickness", 1.5, None),
]


class SkipTail(Exception):
    """Raised after the rows of a slice that is not the last (BUG-1752)."""


def chunk():
    """BUG-1752: ``FOAMCAD_DF_CHUNK=k/n`` runs the k-th of n contiguous slices of ROWS, so each GUI session fits the
    900 s bound with its full rounds. The Cancel/Esc and guard sections run in the last slice (or when unset).
    Returns (set of row numbers, run the tail sections)."""
    text = os.environ.get("FOAMCAD_DF_CHUNK", "")
    if not text:
        return set(range(len(ROWS))), True
    index, total = (int(part) for part in text.split("/"))
    size = -(-len(ROWS) // total)
    return set(range((index - 1) * size, min(len(ROWS), index * size))), index == total


ROUTES = ("done", "done_pill_focus", "enter", "ctrl_enter", "done", "enter")


def check(label, condition, detail=""):
    global passed, failed
    ok = bool(condition)
    passed += int(ok)
    failed += int(not ok)
    print("[%s] %s%s" % ("PASS" if ok else "FAIL", label, (" -- " + str(detail)) if detail else ""), flush=True)
    return ok


def load_campaign():
    path = MODULE / "Distribution" / "critical_campaign.py"
    spec = importlib.util.spec_from_file_location("w3_done_focus_cc", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # not named critical_campaign: its autorun does not fire
    return module


def main():
    import FoamApp
    from PySide6 import QtCore, QtTest, QtWidgets

    sys.path.insert(0, str(MODULE))
    from Gui import options_host

    cc = load_campaign()
    ses = cc.Session({"seed": 20261031, "actions": 0, "out": "", "only": [], "session_seconds": 0,
                      "max_invalid_fraction": 1, "action_timeout_s": 60, "candidate": "", "hard_cap_factor": 2.0})
    Q = QtCore.Qt
    app = QtWidgets.QApplication.instance()
    window = ses.window

    def snap():
        return options_host.lifecycle_snapshot()

    def wait_ready(timeout=12.0):
        end = time.time() + timeout
        while time.time() < end:
            s = snap()
            if s["preview"] in ("ready", "none") and s["phase"] == "editing":
                return s
            ses.wait(60)
        return snap()

    def esc_to_idle():
        for _ in range(4):
            if snap()["phase"] == "idle":
                break
            QtTest.QTest.keyClick(ses.canvas, Q.Key_Escape)
            ses.wait(250)

    def recovery_dialog_closed():
        for top in _qt_live.top_level_widgets():
            if top.objectName() == "FoamCADRecoveryDialog" and top.isVisible():
                top.close()
                ses.wait(300)
                return 1
        return 0

    told = set()

    def info_once(text):
        key = text.split(":")[0].rsplit(" ", 1)[0]
        if key not in told:
            told.add(key)
            print("  " + text, flush=True)

    def why_unpickable():
        from Gui import toolmode
        armed = toolmode.armed()
        return "%s; armed %s" % (ses.pick_diagnostics(), armed.command if armed else None)

    def open_by_selection(kind, spec):
        if kind == "face":
            found = ses.visible_faces(spec["name"])
            top = [item for item in found if abs(item[2].normalAt(0, 0).z) > 0.9] or found
            if not top:
                info_once("no visible face on %s: %s" % (spec["name"], why_unpickable()))
                raise cc.Invalid("no visible face on %s" % spec["name"])
            index, point, _ = top[0]
            ses.select_by_click([(spec["name"], "Face%d" % index, point)])
        else:
            found = ses.visible_edges(spec["name"])
            if not found:
                info_once("no visible edge on %s: %s" % (spec["name"], why_unpickable()))
                raise cc.Invalid("no visible edge on %s" % spec["name"])
            index, point, _ = found[0]
            ses.select_by_click([(spec["name"], "Edge%d" % index, point)])

    def pill_editor():
        for pill in window.findChildren(QtWidgets.QWidget, "FoamCADFloatingPill"):
            if pill.isVisible():
                for edit in pill.findChildren(QtWidgets.QLineEdit):
                    if edit.isVisible():
                        return edit
        return None

    def foreign_front():
        """W7-X32b (BUG-3515): the OS foreground window when another process owns it, else None. This machine runs
        other GUI sessions beside the check; a round that one of them interrupted says nothing about FoamCAD."""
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

    def no_front():
        """W7-X38: True when no window has the OS foreground (GetForegroundWindow NULL, during a switch)."""
        try:
            import ctypes
            return not ctypes.windll.user32.GetForegroundWindow()
        except (AttributeError, OSError):
            return False

    def front():
        """W7-X32b (BUG-3515): make the main window the active one before a round, as a user clicks into it.
        Windows refuses the activation while another process holds the foreground, so it is asked again each
        second (bounded: a hang guard, not a verdict); the re-activation is then let finish."""
        # W7-X38 (BUG-3517): active means Qt's active window; isActiveWindow() is already True when Windows has the
        # window in front and Qt has not taken the activation (the activation guard completes that within 300 ms)
        def qt_active():
            return app.activeWindow() is window

        if qt_active():
            return True
        end, asked = time.time() + 30.0, 0.0
        while time.time() < end and not qt_active():
            if time.time() - asked > 1.0 and not window.isActiveWindow():
                window.raise_()
                window.activateWindow()
                asked = time.time()
            ses.wait(50)
        ses.wait(500)
        if not qt_active():
            print("  the main window could not be made active in 30 s (foreground: another process)", flush=True)
        return qt_active()

    def run_round(n, route, spec, action, kind, field, value, combo):
        """One round: ("skip", reason), ("disturbed", None) when another process took the foreground while it
        ran, else ("ran", {"bad_active", "no_owner", "lost", "pill"}) -- the oracle of the module docstring."""
        out = {"pill": 0}
        try:
            front()
            esc_to_idle()
            ses.Gui.Selection.clearSelection()
            open_by_selection(kind, spec)
            ses.click_ribbon(action)
            dock = ses.wait_dock()
            if combo is not None:
                ses.set_combo(ses.field(dock, combo[0]), combo[1])
                ses.wait(150)
            widget = ses.field(dock, field)
            editor = ses.type_spin(widget, value + (n % 3) * 0.25)
            ses.wait(150)
            wait_ready()
            before = ses.doc.UndoCount
            if route in ("done", "done_pill_focus"):
                QtTest.QTest.keyClick(editor, Q.Key_Tab)
                if route == "done_pill_focus":
                    edit = pill_editor()
                    if edit is not None:
                        QtTest.QTest.mouseClick(edit, Q.LeftButton, Q.NoModifier, edit.rect().center())
                        ses.wait(80)
                        out["pill"] = 1
                QtTest.QTest.mouseClick(dock._foamcad_apply_button, Q.LeftButton)
            elif route == "enter":
                QtTest.QTest.keyClick(editor, Q.Key_Return)
            else:
                QtTest.QTest.keyClick(editor, Q.Key_Return, Q.ControlModifier)
            ses.wait_for(lambda: ses.doc.UndoCount != before, 10.0)
            ses.wait(60 if n % 2 else 250)
            stolen[0] += recovery_dialog_closed()
            if ses.doc.UndoCount == before:
                return "skip", "no commit"
            foreign = foreign_front()
            active = app.activeWindow()
            if active is not window:
                out["bad_active"] = str(active)
            if app.focusWidget() is None:
                out["no_owner"] = True
            committed = ses.doc.UndoCount
            if n % 2 == 0:
                ses.canvas.setFocus(Q.OtherFocusReason)
                target = ses.canvas
            else:
                target = app.focusWidget() or window
            QtTest.QTest.keyClick(target, Q.Key_Z, Q.ControlModifier)
            if not ses.wait_for(lambda: ses.doc.UndoCount != committed, 3.0):
                out["lost"] = "focus=%s active=%s" % (app.focusWidget(), app.activeWindow())
                if app.activeWindow() is None:
                    foreign = foreign or foreign_front()  # an inactive application hears no keys at all
                for _attempt in range(3):  # leave no stray object behind for the later rows to pick through
                    if ses.doc.UndoCount != committed:
                        break
                    front()
                    ses.undo("ctrl_z")
            if foreign and (out.get("bad_active") or out.get("no_owner") or out.get("lost")):
                print("  round %d (%s) disturbed: another process (window %s) held the foreground" % (
                    n, route, foreign), flush=True)
                return "disturbed", None
            return "ran", out
        except Exception as exc:  # noqa: BLE001
            if type(exc).__name__ == "Invalid":
                return "skip", str(exc)[:80]
            traceback.print_exc()
            out["lost"] = "exception %s" % exc
            return "ran", out

    def cancel_round(n, name, action, kind, spec, field, value):
        """A Cancel / Esc round: None when clean, ("bad", row) or ("lost", row) when not, "disturbed" when another
        process took the foreground while it ran."""
        try:
            front()
            esc_to_idle()
            ses.Gui.Selection.clearSelection()
            open_by_selection(kind, spec)
            ses.click_ribbon(action)
            dock = ses.wait_dock()
            editor = ses.type_spin(ses.field(dock, field), value)
            ses.wait(300)
            if n % 2:
                for button in dock.findChildren(QtWidgets.QPushButton):
                    if button.text() == "Cancel":
                        QtTest.QTest.mouseClick(button, Q.LeftButton)
                        break
            else:
                QtTest.QTest.keyClick(editor, Q.Key_Escape)
                ses.wait(200)
                if ses.dock() is not None:
                    QtTest.QTest.keyClick(ses.dock().focusWidget() or ses.canvas, Q.Key_Escape)
            ses.wait(400)
            stolen[0] += recovery_dialog_closed()
            if app.activeWindow() is not window or app.focusWidget() is None:
                if foreign_front():
                    return "disturbed"
                return "bad", (n, name, str(app.activeWindow()), str(app.focusWidget()))
            return None
        except Exception as exc:  # noqa: BLE001
            if type(exc).__name__ != "Invalid":
                traceback.print_exc()
                return "lost", (n, str(exc))
            return None

    stolen = [0]
    disturbed = []  # rounds rerun because another process took the foreground during them
    records = []
    try:
        ses.new_scene(0)
        pool = list(ses.pool)
        wanted_rows, run_tail = chunk()
        print("chunk %r: rows %s, tail sections %s" % (os.environ.get("FOAMCAD_DF_CHUNK", "all"),
                                                         sorted(wanted_rows), run_tail), flush=True)
        for number, (name, action, kind, field, value, combo) in enumerate(ROWS):
            if number not in wanted_rows:
                continue
            print("---- row %s" % name, flush=True)
            lost, bad_active, no_owner, skipped, pill_used = [], [], [], [], 0
            ran = 0
            for n in range(ROUNDS_PER_ROW):
                if time.time() - START > BUDGET_S:
                    skipped.append((n, "budget"))
                    break
                route = ROUTES[n % len(ROUTES)]
                spec = pool[(number + n) % len(pool)]
                for attempt in range(3):
                    outcome = run_round(n, route, spec, action, kind, field, value, combo)
                    if outcome[0] == "disturbed" and attempt < 2:
                        disturbed.append((name, n, route))
                        continue
                    break
                state, detail = outcome
                if state == "disturbed":
                    detail = "another process held the foreground in 3 attempts"
                if state in ("skip", "disturbed"):
                    skipped.append((n, detail))
                    continue
                ran += 1
                pill_used += detail.get("pill", 0)
                if detail.get("bad_active"):
                    bad_active.append((n, route, detail["bad_active"]))
                if detail.get("no_owner"):
                    no_owner.append((n, route))
                if detail.get("lost"):
                    lost.append((n, route, detail["lost"]))
            records.append((name, ran, len(lost), len(bad_active), len(no_owner), pill_used))
            check("%s: at least %d of %d rounds ran (skipped %d)" % (name, ROUNDS_PER_ROW - 2, ROUNDS_PER_ROW,
                                                                      len(skipped)),
                  ran >= ROUNDS_PER_ROW - 2, skipped[:3])  # BUG-1752: a row the budget cut short is a failure, not a pass; chunk instead
            check("%s: the main window is the active window after every commit" % name,
                  not bad_active, bad_active[:4])
            check("%s: the keyboard has a focus owner after every commit" % name, not no_owner, no_owner[:4])
            check("%s: Ctrl+Z after Done/Enter undoes within 3 s in every round" % name, not lost, lost[:4])

        if not run_tail:
            print("ROWS (name, ran, lost, bad_active, no_owner, pill_focus_rounds): %r" % (records,), flush=True)
            raise SkipTail  # the Cancel/Esc and guard sections belong to the last slice
        # ---- no commit: Cancel button and Esc must also leave the keyboard with a live owner
        print("---- Cancel / Esc paths", flush=True)
        lost, bad = [], []
        for n in range(6):
            if time.time() - START > BUDGET_S + 120:
                break
            name, action, kind, field, value, combo = ROWS[n % len(ROWS)]
            spec = pool[n % len(pool)]
            for attempt in range(3):
                result = cancel_round(n, name, action, kind, spec, field, value)
                if result == "disturbed" and attempt < 2:
                    disturbed.append(("cancel", n))
                    continue
                break
            if isinstance(result, tuple):
                (lost if result[0] == "lost" else bad).append(result[1])
        check("Cancel/Esc: main window active with a focus owner after every cancel", not bad and not lost,
              (bad + lost)[:4])
        # ---- the guard: the app-level "no keyboard owner" state repairs itself, whatever caused it
        print("---- activation guard", flush=True)
        esc_to_idle()
        for attempt in range(6):
            front()
            probe = QtWidgets.QWidget(None, Q.Tool)  # a stray top-level (like the recovery dialog) that takes the keyboard
            probe.setAttribute(Q.WA_DeleteOnClose, True)
            probe.show()
            probe.activateWindow()
            ses.wait(300)
            probe.close()
            ses.wait(1200)  # the guard runs every 300 ms
            if (app.activeWindow() is window and app.focusWidget() is not None) or not (foreign_front() or no_front()):
                break
            # the closing probe handed the foreground to another process, or to no window at all (W7-X38)
            disturbed.append(("guard", attempt))
        judged = app.activeWindow() is window and app.focusWidget() is not None or not (foreign_front() or no_front())
        if not judged:  # W7-X38: six probes in a row ended with another process in front: nothing FoamCAD can own
            print("NOTE guard after a stray window: not judged (no PASS counted), another process held the foreground"
                  " in 6 tries", flush=True)
        else:
            check("guard: after a stray window closes, the main window is active with a focus owner",
              app.activeWindow() is window and app.focusWidget() is not None,
              "active=%s focus=%s in_front=%s foreign=%s none=%s" % (
                  app.activeWindow(), app.focusWidget(), window.isActiveWindow(), bool(foreign_front()), no_front()))
        for attempt in range(6):
            front()
            window.clearFocus()
            for child in window.findChildren(QtWidgets.QWidget):
                if child.hasFocus():
                    child.clearFocus()
            ses.wait(1200)
            if app.focusWidget() is not None or app.activeWindow() is not None or not (foreign_front() or no_front()):
                break
            # inactive: another process took the foreground meanwhile, or no window had it (W7-X38: a foreground
            # switch between two other processes leaves none for a moment; nothing can take the keyboard then)
            disturbed.append(("guard clear", attempt))
        judged = app.focusWidget() is not None or app.activeWindow() is not None or not (foreign_front() or no_front())
        if not judged:  # W7-X38: an inactive application is left alone by design (BUG-3509)
            print("NOTE guard with no keyboard owner: not judged (no PASS counted), another process held the"
                  " foreground in 6 tries", flush=True)
        else:
            check("guard: with the keyboard owner removed the view takes it back within 1.2 s",
              app.focusWidget() is not None, "focus=%s active=%s in_front=%s foreign=%s none=%s" % (
                  app.focusWidget(), app.activeWindow(), window.isActiveWindow(), bool(foreign_front()), no_front()))
        print("NOTE recovery dialog found taking the active window: %d time(s)" % stolen[0], flush=True)
        print("NOTE rounds rerun after another process took the foreground: %r" % (disturbed,), flush=True)
        print("ROWS (name, ran, lost, bad_active, no_owner, pill_focus_rounds): %r" % (records,), flush=True)
    except SkipTail:
        pass
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check("check completes without exception", False)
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
    print("W3 DONE-FOCUS GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "w3_m1r2_done_focus_gui_check"):
    sys.exit(main())
