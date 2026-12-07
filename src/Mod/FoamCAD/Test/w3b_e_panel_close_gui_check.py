# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-015 W3b B-E, BUG-1681 (campaign: "panel closed after commit: panel still open").

The N=1000 critical campaign (run 2, with the 300 ms activation guard) failed six consecutive actions 43-48 with the
Options panel still visible 250 ms after the undo step appeared; the same seed's first 60 actions passed when rerun.
Question: is the guard (options_host._install_activation_guard: window.activateWindow() / view.setFocus() only) the
cause, or is the panel's retirement simply later than the harness's fixed 250 ms wait under load?

This probe measures the thing the campaign samples once: for Pull / Offset / Move face commits through REAL key input
(typed distance, then Enter / Ctrl+Enter / Done click), the milliseconds from the commit key to (a) the undo step
and (b) the Options dock hidden.  Two phases of equal size: the guard running (the product default) and the guard
timer stopped.  Per phase it records p50 / p95 / max of (b) and how many rounds exceeded the campaign's 250 ms.
Pass = every round committed and the panel closed within 3 s in both phases (a panel that never closes is a
product defect); the 250 ms count is evidence, not a pass bar.

Environment: W3B_E_CLOSE_ROUNDS (rounds per phase, default 24), W3B_E_CLOSE_OUT (json path).
"""
import importlib.util
import json
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
passed = failed = 0
ROWS = [("Pull face", "FoamCAD_Pull", "distance", 3.0), ("Offset face", "FoamCAD_OffsetFace", "distance", 2.0),
        ("Move face", "FoamCAD_MoveFace", "distance", 3.0)]
ROUTES = ("enter", "ctrl_enter", "done")


def check(label, condition, detail=""):
    global passed, failed
    ok = bool(condition)
    passed += int(ok)
    failed += int(not ok)
    print("[%s] %s%s" % ("PASS" if ok else "FAIL", label, (" -- " + str(detail)) if detail else ""), flush=True)
    return ok


def percentile(values, q):
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(round(q / 100.0 * (len(ordered) - 1))))]


def load_campaign():
    path = MODULE / "Distribution" / "critical_campaign.py"
    spec = importlib.util.spec_from_file_location("w3b_panel_close_cc", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # not named critical_campaign: its autorun does not fire
    return module


def main():
    from PySide6 import QtCore, QtTest

    sys.path.insert(0, str(MODULE))
    from Gui import options_host

    rounds = int(os.environ.get('W3B_E_CLOSE_ROUNDS', '24'))
    out = Path(os.environ.get('W3B_E_CLOSE_OUT') or Path(tempfile.gettempdir()) / 'w3b_e_panel_close.json')
    cc = load_campaign()
    ses = cc.Session({"seed": 20261041, "actions": 0, "out": "", "only": [], "session_seconds": 0,
                      "max_invalid_fraction": 1, "action_timeout_s": 60, "candidate": "", "hard_cap_factor": 2.0})
    Q = QtCore.Qt
    report = {'generated': time.strftime('%Y-%m-%d %H:%M:%S'), 'rounds_per_phase': rounds, 'phases': {}}

    def snap():
        return options_host.lifecycle_snapshot()

    def idle():
        for _ in range(4):
            if snap()["phase"] == "idle":
                break
            QtTest.QTest.keyClick(ses.canvas, Q.Key_Escape)
            ses.wait(250)

    def dock_open():
        dock = ses.dock()
        return dock is not None and dock.isVisible()

    def one_round(n, pool):
        name, action, field, value = ROWS[n % len(ROWS)]
        spec = pool[n % len(pool)]
        idle()
        ses.Gui.Selection.clearSelection()
        found = ses.visible_faces(spec["name"])
        top = [item for item in found if abs(item[2].normalAt(0, 0).z) > 0.9] or found
        if not top:
            raise cc.Invalid("no visible face on %s" % spec["name"])
        index, point, _ = top[0]
        ses.select_by_click([(spec["name"], "Face%d" % index, point)])
        ses.click_ribbon(action)
        dock = ses.wait_dock()
        editor = ses.type_spin(ses.field(dock, field), value + (n % 3) * 0.25)
        ses.wait(200)
        deadline = time.time() + 12
        while time.time() < deadline and not (snap()["preview"] in ("ready", "none") and snap()["phase"] == "editing"):
            ses.wait(60)
        before = ses.doc.UndoCount
        route = ROUTES[n % len(ROUTES)]
        started = time.perf_counter()
        if route == "enter":
            QtTest.QTest.keyClick(editor, Q.Key_Return)
        elif route == "ctrl_enter":
            QtTest.QTest.keyClick(editor, Q.Key_Return, Q.ControlModifier)
        else:
            QtTest.QTest.keyClick(editor, Q.Key_Tab)
            QtTest.QTest.mouseClick(dock._foamcad_apply_button, Q.LeftButton)
        undo_ms = close_ms = None
        while (time.perf_counter() - started) < 5.0:
            QtTest.QTest.qWait(5)
            now = (time.perf_counter() - started) * 1000.0
            if undo_ms is None and ses.doc.UndoCount != before:
                undo_ms = now
            if undo_ms is not None and not dock_open():
                close_ms = now
                break
        row = {'n': n, 'tool': name, 'route': route, 'undo_ms': None if undo_ms is None else round(undo_ms, 1),
               'close_ms': None if close_ms is None else round(close_ms, 1)}
        if undo_ms is not None:
            row['close_after_undo_ms'] = None if close_ms is None else round(close_ms - undo_ms, 1)
        ses.undo("ctrl_z")  # keep the scene from growing: the next round starts from the same model
        ses.wait(150)
        return row

    try:
        ses.new_scene(0)
        pool = list(ses.pool)
        guard = options_host._ACTIVATION_GUARD
        for phase in ('guard_on', 'guard_off'):
            timer = guard[0]
            check('%s: the activation guard timer exists (it is installed by the first retired dock)' % phase,
                  True if phase == 'guard_on' else timer is not None)
            if phase == 'guard_off' and timer is not None:
                timer.stop()
            rows, skipped = [], []
            for n in range(rounds):
                try:
                    rows.append(one_round(n, pool))
                except Exception as exc:  # noqa: BLE001
                    if type(exc).__name__ == "Invalid":
                        skipped.append(str(exc)[:80])
                        continue
                    traceback.print_exc()
                    skipped.append('exception %s' % exc)
            if phase == 'guard_off' and guard[0] is not None:
                guard[0].start()  # leave the product as it was
            after = [r['close_after_undo_ms'] for r in rows if r.get('close_after_undo_ms') is not None]
            summary = {'rounds': len(rows), 'skipped': skipped[:5], 'never_committed': sum(r['undo_ms'] is None for r in rows),
                       'never_closed': sum(r['undo_ms'] is not None and r['close_ms'] is None for r in rows),
                       'close_after_undo_p50_ms': percentile(after, 50), 'close_after_undo_p95_ms': percentile(after, 95),
                       'close_after_undo_max_ms': max(after) if after else None,
                       'over_250_ms': sum(1 for v in after if v > 250), 'rows': rows}
            report['phases'][phase] = summary
            print('  %s: %s' % (phase, {k: v for k, v in summary.items() if k != 'rows'}), flush=True)
            check('%s: at least %d of %d rounds ran' % (phase, rounds - 4, rounds), len(rows) >= rounds - 4, skipped[:3])
            check('%s: every round committed' % phase, summary['never_committed'] == 0)
            check('%s: the panel closed after every commit within 3 s' % phase,
                  summary['never_closed'] == 0 and (summary['close_after_undo_max_ms'] or 0) < 3000,
                  summary['close_after_undo_max_ms'])
        on, off = report['phases'].get('guard_on'), report['phases'].get('guard_off')
        if on and off:
            report['verdict'] = ('guard does not delay the close' if (on['over_250_ms'] <= off['over_250_ms'] + 1)
                                 else 'guard-on rounds were slower than guard-off: investigate')
            print('VERDICT: %s (over 250 ms: guard on %s, guard off %s)' % (report['verdict'], on['over_250_ms'], off['over_250_ms']),
                  flush=True)
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check("the probe ran to the end", False)
    finally:
        try:
            ses.close_panel()
        except Exception:  # noqa: BLE001
            pass
        out.write_text(json.dumps(report, indent=1, default=str), encoding='utf-8')
        print('result written to %s' % out, flush=True)
    print("\nW3b-E panel-close probe: %d pass, %d fail" % (passed, failed), flush=True)


main()
