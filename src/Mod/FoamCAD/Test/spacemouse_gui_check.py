# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: BUG-1010, SpaceMouse handling on this machine, with and without a device.

Needs no device. It
- prints the machine's SpaceMouse report (driver, legacy switch, devices Windows has seen) and checks the
  start-up choice is consistent with it;
- feeds a simulated device (pushes, twists, rest, a glitch, a stalled stream) through `MotionModel` into a live
  FoamCAD 3D view via `CoinView` and reads the camera back: a pan moves the camera position, a zoom changes
  the focal distance (or height), an orbit turns the orientation about the view's pivot, rest changes nothing;
- checks the stock View3DInventor window still exists (the native path serves it) and the NavLib / legacy
  support is compiled into FoamCADGui.

What this cannot show (a real cap's feel, 3DxWare's profile) stays on the checklist in
Documentation/SPACEMOUSE.md.
"""
import math
import sys
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtWidgets

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from Gui import spacemouse as sm

    passed = failed = 0

    def check(label, condition, detail=""):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- " + str(detail)) if detail else ""),
              flush=True)

    app = QtWidgets.QApplication.instance()
    view_pref = FoamApp.ParamGet("User parameter:BaseApp/Preferences/View")
    navlib, legacy, devices = sm.find_navlib() is not None, view_pref.GetBool(sm.PREFERENCE_LEGACY, False), sm.scan_hid_registry()
    report = sm.diagnose(navlib, legacy, devices)
    print(sm.format_report(report), flush=True)
    choice = sm.choose_backend(navlib, legacy, devices)
    check("the start-up choice matches the machine (%s)" % choice.backend,
          choice.backend in ("navlib", "legacy", "none") and (choice.backend != "none" or not devices))

    doc = FoamApp.newDocument("SpaceMouseCheck")
    try:
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        box = doc.addObject("Part::Box", "Block")
        box.Length = box.Width = box.Height = 40
        doc.recompute()
        gui_view = FoamGui.activeDocument().activeView()
        gui_view.viewIsometric()
        gui_view.fitAll()
        app.processEvents()
        check("the active window is a stock View3DInventor (served by the native path)",
              "3D" in type(gui_view).__name__,  # BUG-3039: the view's own __class__ attribute is not its type now
              type(gui_view).__name__)

        view = sm.CoinView(gui_view)
        node = gui_view.getCameraNode()

        def position():
            return tuple(node.position.getValue().getValue())

        def distance(a, b):
            return math.dist(a, b)

        model = sm.MotionModel()
        device = sm.SimulatedDevice()
        before = position()
        for sample in device.rest(10) + device.noise(10, sm.DEAD_ZONE - 1):
            model.step(sample, 0.016, view)
        check("rest and noise inside the dead zone leave the camera alone", distance(before, position()) < 1e-9)

        for sample in device.push(tx=300, frames=20):
            model.step(sample, 0.016, view)
        check("a sideways push pans the camera (moved %.2f)" % distance(before, position()),
              distance(before, position()) > 0.5)

        # BUG-3039: the view may use an orthographic camera, whose zoom is its height, not the focal distance; the
        # visible height is what a zoom changes for both camera types
        focal = view._height(node)
        for sample in device.push(tz=300, frames=20):
            model.step(sample, 0.016, view)
        check("pulling the cap back zooms out (%s height %.1f -> %.1f, %d call errors)"
              % (gui_view.getCameraType(), focal, view._height(node), model.errors), view._height(node) > focal)

        rotation = gui_view.getCameraOrientation()
        pivot_before = [a - b for a, b in zip(position(), [c * node.focalDistance.getValue() for c in gui_view.getCameraOrientation().multVec(FoamApp.Vector(0, 0, 1))])]
        for sample in device.push(rx=250, frames=20):
            model.step(sample, 0.016, view)
        turned = rotation.inverted().multiply(gui_view.getCameraOrientation()).Angle
        check("tilting the cap orbits (turned %.2f deg, %d call errors)" % (math.degrees(turned), model.errors),
              math.degrees(turned) > 1.0)
        pivot_after = [a - b for a, b in zip(position(), [c * node.focalDistance.getValue() for c in gui_view.getCameraOrientation().multVec(FoamApp.Vector(0, 0, 1))])]
        check("the orbit keeps its pivot (drift %.3f)" % distance(pivot_before, pivot_after),
              distance(pivot_before, pivot_after) < 1e-3 * max(1.0, node.focalDistance.getValue()))

        at_rest = position()
        model.step(sm.Sample(tx=sm.GLITCH_LIMIT + 5), 0.016, view)
        model.tick_without_sample(sm.STALL_SECONDS + 0.1, view)
        check("a glitch sample is dropped and a stalled stream flagged, camera unchanged",
              model.dropped == 1 and model.stalled and distance(at_rest, position()) < 1e-9)
    finally:
        FoamApp.closeDocument(doc.Name)

    dll = Path(FoamApp.getHomePath()) / "bin" / "FoamCADGui.dll"
    if dll.is_file():
        blob = dll.read_bytes()
        check("FoamCADGui.dll has NavLib and Spaceball support compiled in", b"navlib" in blob.lower() and b"Spaceball" in blob)
    print("SPACEMOUSE: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "spacemouse_gui_check"):
    sys.exit(main())
