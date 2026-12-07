# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-028 A5 live turntable through Display > Scene > Turntable (live).

The button starts the turn: frames are drawn and the camera moves about the vertical axis at the scene's
TurntablePeriod (CAD.SCENE.SET turntable_period; negative turns the other way); Esc stops it and the camera
stays put; the button again stops it too. The stall monitor records the GUI thread's longest turn meanwhile.
"""
import math
import sys
import time
import traceback
from pathlib import Path

from job_wait import resolve, wait_idle  # noqa: E402


def main():
    import FoamApp
    import FoamGui
    import Part
    from PySide6 import QtCore, QtGui, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui import stall_monitor
    from Gui.commands import invoke
    from Gui.scene_fx import turntable_live

    app = QtWidgets.QApplication.instance()
    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    def settle(seconds=0.5):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.005)

    def pose():
        camera = FoamGui.activeView().getCameraNode()
        return tuple(camera.position.getValue().getValue())

    def azimuth(position, focus):
        return math.atan2(position[1] - focus[1], position[0] - focus[0])

    docs = []
    try:
        doc = FoamApp.newDocument("P28Turn")
        docs.append(doc)
        box = doc.addObject("Part::Feature", "Box")
        box.Shape = Part.makeBox(100, 60, 40)
        doc.recompute()
        FoamGui.activeView().viewIsometric()
        FoamGui.SendMsgToActiveView("ViewFit")
        settle()
        resolve(invoke("CAD.SCENE.SET", turntable_period=4.0))
        wait_idle()
        check("the scene's period is 4 s (%s)" % turntable_live.period_of(doc),
              abs(turntable_live.period_of(doc) - 4.0) < 1e-9)

        started = stall_monitor.active() is None
        monitor = stall_monitor.active() or stall_monitor.start()
        events0 = len(monitor.events) if monitor else 0
        before = pose()
        t0 = time.perf_counter()
        FoamGui.runCommand("FoamCAD_TurntableLive", 0)
        check("the button starts the turn", turntable_live.running())
        focus = turntable_live.pivot() or (0, 0, 0)
        settle(1.0)
        after = pose()
        frames = turntable_live.frames()
        turned = (azimuth(after, focus) - azimuth(before, focus)) % (2 * math.pi)
        check("frames are drawn (%d in 1 s)" % frames, frames >= 20)
        check("the camera turned about a quarter turn in 1 s (%.0f deg)" % math.degrees(turned),
              50.0 < math.degrees(turned) < 130.0)
        check("the camera height is unchanged (%.3f -> %.3f)" % (before[2], after[2]), abs(after[2] - before[2]) < 1e-3)
        view = FoamGui.getMainWindow().centralWidget()
        QtWidgets.QApplication.sendEvent(view, QtGui.QKeyEvent(QtCore.QEvent.KeyPress, QtCore.Qt.Key_Escape,
                                                               QtCore.Qt.NoModifier))
        settle(0.3)
        check("Esc stops the turn", not turntable_live.running())
        held = pose()
        settle(0.5)
        check("the camera stays where the turn left it", max(abs(a - b) for a, b in zip(held, pose())) < 1e-6)
        events = [e for e in (monitor.events[events0:] if monitor else []) if e["at_s"] >= t0 - 0.05]
        worst = max((e["blocked_ms"] for e in events), default=0.0)
        print("turntable: GUI-thread longest turn %.1f ms over %d stall events, %d frames" %
              (worst, len(events), frames), flush=True)
        check("the GUI thread never blocked over 100 ms while turning (%.1f ms)" % worst,
              monitor is not None and worst < 100.0)
        if started:
            stall_monitor.stop()

        resolve(invoke("CAD.SCENE.SET", turntable_period=-4.0))
        wait_idle()
        before = pose()
        FoamGui.runCommand("FoamCAD_TurntableLive", 0)
        focus = turntable_live.pivot() or (0, 0, 0)
        settle(0.5)
        turned = (azimuth(pose(), focus) - azimuth(before, focus) + math.pi) % (2 * math.pi) - math.pi
        check("a negative period turns the other way (%.0f deg)" % math.degrees(turned), turned < 0)
        FoamGui.runCommand("FoamCAD_TurntableLive", 0)
        settle(0.2)
        check("the button again stops it", not turntable_live.running())
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check("the check ran to the end", False)
    finally:
        turntable_live.stop()
        for d in docs:
            try:
                FoamApp.closeDocument(d.Name)
            except Exception:  # noqa: BLE001
                pass
    print("P28 SR-3 turntable GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "p28_sr3_turntable_gui_check"):
    sys.exit(main())
