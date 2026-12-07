# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live closure checks for register rows whose fault only shows with view providers and widgets (PLAN-021 R1).

Run: python Distribution/gui_evidence.py --script Test/r1_closure_gui_check.py

- BUG-123: CAD.CURVE.INTERSECT of two whole bodies keeps both bodies shown (the stock Boolean view provider hid
  Base/Tool; headless checks have no view provider).
- BUG-163: with a tool open, the status prompt zone gets real width at a 1280 px window (it fell to 0 px when it
  shared the slack with the action label at equal stretch).
- BUG-473: the DXF import dialog's tick test reads a ticked PySide6 item as ticked (`checkState() == 2` never was).
- BUG-1720: Show Hidden / Invert Visibility IsActive and the context-menu state stay cheap at 2,000 visible bodies
  (they read every object's native shape: 250 ms per popup); median of 5 under 100 ms each.
- BUG-2167: a 100 m curved body is drawn within Mod/Part/MeshDeviationMaxAbsolute (the display sag grew with the
  bounding box: 279 mm on the Pavilion); the sag of the drawn rim of a R 50 m cylinder is at most the cap.
- BUG-2301: Match Photo Camera on a real view: the photo overlay is shown over the 3D view, its opacity follows
  the panel (20 % / 80 % of the photo's alpha), clicks on the photo after a model-point pick record pairs, Done
  solves and stores the camera (eye near the camera that "took" the photo) and applies it; closing the panel
  without solving puts the user's camera back and removes the overlay.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import sys
import time
from pathlib import Path

import FoamApp
import FoamGui
import Part
from PySide6 import QtCore, QtWidgets

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from Gui.commands import invoke  # noqa: E402

passed = failed = 0


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- " + str(detail)) if detail else ""), flush=True)


def settle(seconds=0.5):
    end = time.time() + seconds
    while time.time() < end:
        QtWidgets.QApplication.processEvents()
        time.sleep(0.02)


def bug123_intersect_keeps_bodies_shown():
    doc = FoamApp.newDocument("R1Bug123")
    a = doc.addObject("Part::Feature", "BodyA")
    a.Shape = Part.makeBox(20, 20, 20)
    b = doc.addObject("Part::Feature", "BodyB")
    b.Shape = Part.makeCylinder(5, 40, FoamApp.Vector(10, 10, -10))
    doc.recompute()
    settle()
    r = _settled(invoke("CAD.CURVE.INTERSECT", a="BodyA", b="BodyB", name="Cut"))
    settle()
    check("BUG-123: CAD.CURVE.INTERSECT of two whole bodies commits", getattr(r, "succeeded", False),
          getattr(r, "message", r))
    doc.recompute()
    settle()
    check("BUG-123: both bodies stay shown after the intersection and a recompute",
          a.ViewObject.Visibility and b.ViewObject.Visibility,
          "BodyA %s, BodyB %s" % (a.ViewObject.Visibility, b.ViewObject.Visibility))
    FoamApp.closeDocument(doc.Name)


def bug163_prompt_has_width():
    from Gui import statusbar

    window = FoamGui.getMainWindow()
    was = window.isMaximized(), window.size()
    window.showNormal()
    window.resize(1280, 800)
    statusbar.set_tool_context("Pull", "Select a face to pull; drag the arrow or type a distance")
    settle(1.0)
    prompt = window.findChild(QtWidgets.QWidget, "FoamCADPromptZone")
    width = prompt.width() if prompt is not None else -1
    check("BUG-163: at a 1280 px window the tool prompt zone is shown with real width (>= 150 px)",
          prompt is not None and prompt.isVisible() and width >= 150, "%d px, window %d px" % (width, window.width()))
    statusbar.set_tool_context("")
    if was[0]:
        window.showMaximized()
    else:
        window.resize(was[1])
    settle()


def bug473_dxf_tick_reads_ticked():
    from Gui import dxf_import_dialog as dialog

    items = QtWidgets.QListWidget()
    on = QtWidgets.QListWidgetItem("layer on", items)
    on.setCheckState(QtCore.Qt.Checked)
    off = QtWidgets.QListWidgetItem("layer off", items)
    off.setCheckState(QtCore.Qt.Unchecked)
    check("BUG-473: a ticked layer reads ticked and an unticked one does not",
          dialog._checked(on) is True and dialog._checked(off) is False,
          "%s / %s" % (dialog._checked(on), dialog._checked(off)))
    items.deleteLater()


def bug1720_visibility_state_is_cheap():
    import statistics

    import Gui.commands_display as display
    from Gui import viewport_menu

    doc = FoamApp.newDocument("R1Bug1720")
    FoamApp.setActiveDocument(doc.Name)
    box = Part.makeBox(1, 1, 1)
    for i in range(2000):
        doc.addObject("Part::Feature", "B%04d" % i).Shape = box
    doc.recompute()
    settle(1.0)

    def median_ms(fn):
        times = []
        for _ in range(5):
            t0 = time.perf_counter()
            fn()
            times.append((time.perf_counter() - t0) * 1000.0)
        return statistics.median(times)

    for label, fn in (("Show Hidden IsActive", lambda: display.ShowHidden().IsActive()),
                      ("Invert Visibility IsActive", lambda: display.InvertVisibility().IsActive()),
                      ("context-menu runtime_state", lambda: viewport_menu.runtime_state(()))):
        ms = median_ms(fn)
        check("BUG-1720: %s at 2,000 visible bodies takes under 100 ms" % label, ms < 100.0, "%.1f ms" % ms)
    FoamApp.closeDocument(doc.Name)


def bug2167_large_curves_fine_facets():
    import math

    from pivy import coin

    cap = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Mod/Part").GetFloat("MeshDeviationMaxAbsolute", 0.0)
    radius = 50000.0
    doc = FoamApp.newDocument("R1Bug2167")
    obj = doc.addObject("Part::Feature", "BigRing")
    obj.Shape = Part.makeCylinder(radius, 1000.0)
    doc.recompute()
    settle(2.0)
    search = coin.SoSearchAction()
    search.setType(coin.SoCoordinate3.getClassTypeId())
    search.setInterest(coin.SoSearchAction.ALL)
    search.apply(obj.ViewObject.RootNode)
    points = []
    for path in search.getPaths():
        points.extend(tuple(p.getValue()) for p in path.getTail().point.getValues())
    rim = {(round(x, 3), round(y, 3)) for x, y, z in points if abs(z) < 1e-6}
    sag = radius * (1.0 - math.cos(math.pi / len(rim))) if len(rim) > 2 else float("inf")
    check("BUG-2167: the R 50 m rim is drawn with sag <= the %.2f mm cap" % cap, 0.0 < cap and sag <= 1.05 * cap,
          "%d rim points, sag %.3f mm" % (len(rim), sag))
    FoamApp.closeDocument(doc.Name)


def _wait(condition, seconds=20.0):
    end = time.time() + seconds
    while time.time() < end and not condition():
        settle(0.1)
    return condition()


def bug2301_match_photo_overlay():
    import os
    import tempfile

    from PySide6 import QtGui, QtTest

    from foamcad.cad import camera as cam
    from foamcad.cad.camera_ops import load_store
    from Gui import camera_panel, commands

    doc = FoamApp.newDocument("R1Bug2301")
    box = doc.addObject("Part::Feature", "Block")
    box.Shape = Part.makeBox(100, 50, 20, FoamApp.Vector(-50, -25, 0))
    doc.recompute()
    settle(1.0)
    path = os.path.join(tempfile.mkdtemp(prefix="foamcad-r1-2301-"), "photo.png")
    photo = QtGui.QImage(640, 480, QtGui.QImage.Format_ARGB32)
    photo.fill(QtGui.QColor(255, 0, 0, 255))
    photo.save(path)
    view = FoamGui.ActiveDocument.ActiveView
    original = view.getCamera()
    window = FoamGui.getMainWindow()

    dock = camera_panel.match_photo_panel(commands.MatchPhotoCamera(), doc, path)
    settle(0.5)
    overlay = window.findChild(QtWidgets.QLabel, "FoamCADMatchPhotoOverlay")
    check("BUG-2301: the photo overlay is shown over the 3D view", dock is not None and overlay is not None
          and overlay.isVisible() and overlay.width() > 100, overlay and (overlay.width(), overlay.height()))
    if dock is None or overlay is None:
        FoamApp.closeDocument(doc.Name)
        return
    alphas = []
    for percent in (20, 80):
        dock._foamcad_fields["opacity"][0].setValue(percent)
        dock._foamcad_preview()
        settle(0.3)
        image = overlay.pixmap().toImage()
        alphas.append(image.pixelColor(image.width() // 2, image.height() // 2).alpha())
    check("BUG-2301: the overlay opacity follows the panel (20 %% -> ~51, 80 %% -> ~204 of 255)",
          abs(alphas[0] - 51) <= 4 and abs(alphas[1] - 204) <= 4, alphas)

    truth = cam.Camera(eye=(300, -400, 200), target=(0, 0, 10), fov=40, width=640, height=480)
    sx, sy = 640.0 / overlay.width(), 480.0 / overlay.height()
    for index, vertex in enumerate(box.Shape.Vertexes, 1):
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, "Block", "Vertex%d" % index, vertex.X, vertex.Y, vertex.Z)
        px, py = truth.project((vertex.X, vertex.Y, vertex.Z))[:2]
        QtTest.QTest.mouseClick(overlay, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier,
                                QtCore.QPoint(int(round(px / sx)), int(round(py / sy))))
        settle(0.1)
    lines = [line for line in dock._foamcad_pairs.toPlainText().splitlines() if line.strip()]
    check("BUG-2301: a model pick plus a click on the photo records a pair (8 corners -> 8 pairs)",
          len(lines) == 8, "%d pairs" % len(lines))
    dock._foamcad_fields["tolerance"][0].setValue(3.0 * max(sx, sy))
    dock._foamcad_apply_button.click()
    stored = lambda: load_store(doc).get("Photo camera")  # noqa: E731
    solved = _wait(lambda: stored() is not None)
    record = stored() or {}
    eye = (record.get("camera") or record).get("eye", (0, 0, 0)) if isinstance(record, dict) else (0, 0, 0)
    miss = max(abs(a - b) for a, b in zip(eye, truth.eye))
    check("BUG-2301: Done solves and stores 'Photo camera' with the photo's eye (within 15 mm of 537 mm)",
          solved and miss < 15.0, "%s, eye %s" % (bool(solved), eye))
    settle(0.5)

    def pose():
        # where the camera stands and looks; the full camera string also carries the near/far clipping that each
        # redraw recomputes, so it changes without the camera moving
        node = view.getCameraNode()
        return (tuple(round(c, 3) for c in node.position.getValue().getValue()),
                tuple(round(c, 5) for c in node.orientation.getValue().getValue()))

    solved_camera = pose()
    # W7-X32 (BUG-3509): D9 (owner, 2026-11-19) keeps every tool open after its commit, Match Photo too: the photo
    # stays over the solved view to compare; closing the kept panel removes it and keeps the solved camera.
    kept = next((w for w in window.findChildren(QtWidgets.QDockWidget, "FoamCADOptions") if w.isVisible()), None)
    if kept is not None:
        print("[INFO] after Done the tool is open again (D9): %s" % kept.windowTitle(), flush=True)
        kept.close()
        settle(0.5)
    check("BUG-2301: the solved camera is applied to the view and stays after the panel closes; the overlay is gone",
          view.getCamera() != original and pose() == solved_camera
          and window.findChild(QtWidgets.QLabel, "FoamCADMatchPhotoOverlay") is None,
          "moved %s, kept after close %s, overlay %s" % (
              view.getCamera() != original, pose() == solved_camera,
              window.findChild(QtWidgets.QLabel, "FoamCADMatchPhotoOverlay") is not None))

    view.setCamera(original)
    _wait(lambda: view.getCamera() == original, 5.0)
    dock = camera_panel.match_photo_panel(commands.MatchPhotoCamera(), doc, path)
    settle(0.3)
    view.viewIsometric()
    _wait(lambda: view.getCamera() != original, 5.0)
    settle(1.5)  # the isometric move is animated: let it end before the panel closes
    dock.close()
    settle(0.5)
    check("BUG-2301: closing the panel without solving puts the user's camera back and removes the overlay",
          view.getCamera() == original and window.findChild(QtWidgets.QLabel, "FoamCADMatchPhotoOverlay") is None)
    FoamApp.closeDocument(doc.Name)


def main():
    for case in (bug123_intersect_keeps_bodies_shown, bug163_prompt_has_width, bug473_dxf_tick_reads_ticked,
                 bug1720_visibility_state_is_cheap, bug2167_large_curves_fine_facets, bug2301_match_photo_overlay):
        try:
            case()
        except Exception as exc:  # noqa: BLE001 - one broken case must not hide the others
            check("%s ran" % case.__name__, False, repr(exc))
    print("R1 CLOSURE GUI: %d pass, %d fail" % (passed, failed), flush=True)
    if failed:
        raise RuntimeError("r1_closure_gui_check failed")


main()
