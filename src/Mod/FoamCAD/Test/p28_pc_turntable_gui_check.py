# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-028 parity lane PC, the live turntable rows. Prints [PASS]/[FAIL]
per parity row id.

TT03: the turn goes round the vertical axis through the middle of the scene box (Gui/scene_fx/scene_box.py), not
the camera's focal point: the box stands away from the origin and the view is panned off it first. TT05: a period
under 0.1 s pauses the turn (frames go on, the camera stays). TT06: after a stall of the GUI thread one frame turns
at most 0.25 s worth. TT08: Esc stops it. TT01 (INT leftover): one Turntable entry in Display > Scene, with the
frame export in its menu and none left in the Capture menu.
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
    from pivy import coin

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui import ribbon_spec
    from Gui.commands import invoke
    from Gui.scene_fx import scene_box, turntable_live

    app = QtWidgets.QApplication.instance()
    passed = failed = 0

    def check(row, label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s %s" % ("PASS" if condition else "FAIL", row, label), flush=True)

    def settle(seconds=0.5):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.005)

    def pose():
        return tuple(FoamGui.activeView().getCameraNode().position.getValue().getValue())

    def azimuth(position, focus):
        return math.atan2(position[1] - focus[1], position[0] - focus[0])

    def turned_deg(before, after, focus):
        return math.degrees((azimuth(after, focus) - azimuth(before, focus) + math.pi) % (2 * math.pi) - math.pi)

    def buttons(spec):
        for tab in spec:
            for group in tab.groups:
                for button in group.buttons:
                    yield tab.label, group.label, button, False
                    for item in button.menu or ():
                        yield tab.label, group.label, item, True

    doc = None
    try:
        # ---- TT01 / INT: one Turntable entry ----------------------------------------------------
        found = [(t, g, b.label, sub) for t, g, b, sub in buttons(ribbon_spec.RIBBON_SPEC)
                 if b.action in ("FoamCAD_TurntableLive", "FoamCAD_Turntable")]
        check("TT01", "one Turntable button in Display > Scene, the frame export in its menu (%s)" % found,
              sorted(found) == [("Display", "Scene", "Turntable", False),
                                ("Display", "Scene", "Turntable Frames…", True)])

        doc = FoamApp.newDocument("P28PCTurn")
        box = doc.addObject("Part::Feature", "Box")
        box.Shape = Part.makeBox(100, 60, 40, FoamApp.Vector(400, 200, 0))
        doc.recompute()
        view = FoamGui.activeView()
        view.viewIsometric()
        FoamGui.SendMsgToActiveView("ViewFit")
        scene_box.mark_dirty(doc)
        deadline = time.time() + 15
        while time.time() < deadline and (scene_box.busy() or scene_box.box(doc) is None):
            settle(0.1)
        resolve(invoke("CAD.SCENE.SET", turntable_period=4.0))
        wait_idle()

        # ---- TT03: about Z through the scene centre ---------------------------------------------
        camera = view.getCameraNode()
        camera.position.setValue(camera.position.getValue() + coin.SbVec3f(-150, 80, 0))  # focal point off the box
        settle(0.2)
        centre = turntable_live.center_of(scene_box.box(doc))
        FoamGui.runCommand("FoamCAD_TurntableLive", 0)
        pivot = turntable_live.pivot()
        check("TT03", "the pivot is the scene box centre %s (pivot %s)" % (centre, pivot),
              pivot is not None and max(abs(a - b) for a, b in zip(pivot, (450.0, 230.0, 20.0))) < 1.0
              and max(abs(a - b) for a, b in zip(pivot, centre)) < 1e-6)
        before = pose()
        settle(0.5)
        after = pose()
        distance = [math.hypot(p[0] - pivot[0], p[1] - pivot[1]) for p in (before, after)]
        check("TT03", "the camera keeps its distance from the vertical axis through it (%.3f -> %.3f mm)" % tuple(
            distance), abs(distance[0] - distance[1]) < 1e-3 * max(distance[0], 1.0))

        # ---- TT06: one frame after a stall turns at most 0.25 s worth -----------------------------
        before = pose()
        time.sleep(1.0)  # the GUI thread stalls 1 s: 90 deg at 4 s per turn
        frames = turntable_live.frames()
        end = time.time() + 2.0
        while turntable_live.frames() == frames and time.time() < end:
            app.processEvents(QtCore.QEventLoop.AllEvents, 1)
        step = turned_deg(before, pose(), pivot)
        check("TT06", "the first frame after a 1 s stall turns %.1f deg (0.25 s at 4 s: 22.5)" % step,
              15.0 < step < 30.0)

        # ---- TT05: the period read live; under 0.1 s pauses ---------------------------------------
        resolve(invoke("CAD.SCENE.SET", turntable_period=0.05))
        wait_idle()
        settle(0.1)
        frames = turntable_live.frames()
        before = pose()
        settle(0.5)
        held = max(abs(a - b) for a, b in zip(before, pose()))
        check("TT05", "a 0.05 s period pauses the turn while it runs (moved %.6f mm, %d frames meanwhile)" % (
            held, turntable_live.frames() - frames), turntable_live.running() and held < 1e-6)
        resolve(invoke("CAD.SCENE.SET", turntable_period=-4.0))
        wait_idle()
        before = pose()
        settle(0.5)
        back = turned_deg(before, pose(), pivot)
        check("TT05", "a new period takes effect without a restart (-4 s: %.0f deg in 0.5 s)" % back,
              -60.0 < back < -20.0)

        # ---- TT08: Esc stops it ---------------------------------------------------------------
        widget = FoamGui.getMainWindow().centralWidget()
        QtWidgets.QApplication.sendEvent(widget, QtGui.QKeyEvent(QtCore.QEvent.KeyPress, QtCore.Qt.Key_Escape,
                                                                 QtCore.Qt.NoModifier))
        settle(0.3)
        check("TT08", "Esc stops the turn", not turntable_live.running())
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        check("ALL", "the check ran to the end", False)
    finally:
        turntable_live.stop()
        if doc is not None:
            try:
                FoamApp.closeDocument(doc.Name)
            except Exception:  # noqa: BLE001
                pass
    print("P28 PC turntable GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "p28_pc_turntable_gui_check"):
    sys.exit(main())
