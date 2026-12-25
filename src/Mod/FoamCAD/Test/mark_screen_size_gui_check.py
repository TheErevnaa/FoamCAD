# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live GUI: a mark that keeps one size on the screen (axis, datum plane) has that size for whoever asks (BUG-5036).

Each view picks it in the size it draws, also beside a second view of another zoom; the boxes FoamCAD takes of the
scene for the section's handle and for the clipping planes of an exact camera and of a capture hold it in the size
drawn, before and after the camera moves; and an export to VRML or X3D writes it in that size.
Run: Distribution/gui_evidence.py --script Test/mark_screen_size_gui_check.py --json <out>
"""
import os
import re
import sys
import time
from pathlib import Path

import FoamApp as App
import FoamGui
from PySide6 import QtWidgets

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]
from Gui import agent_session, camera_view, panel  # noqa: E402

OUT = Path(os.environ["P24_CHECK_EVIDENCE"])
OUT.mkdir(parents=True, exist_ok=True)
FAILED = []


def check(ok, label, detail=""):
    print("[%s] %s -- %s" % ("PASS" if ok else "FAIL", label, detail), flush=True)
    if not ok:
        FAILED.append(label)


def wait(seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        QtWidgets.QApplication.processEvents()
        time.sleep(0.005)


def near(one, two, part=0.02):
    return len(one) == len(two) and all(abs(a - b) <= part * max(abs(a), abs(b), 1.0) for a, b in zip(one, two))


def main():
    FoamGui.activateWorkbench("FoamCADModel")
    doc = App.newDocument("Marks")
    block = doc.addObject("Part::Box", "Block")
    block.Length, block.Width, block.Height = 60, 60, 20
    plane = doc.addObject("Part::DatumPlane", "Plane")
    plane.Placement.Base = App.Vector(200, 0, 0)
    axis = doc.addObject("Part::DatumLine", "Axis")
    axis.Placement.Base = App.Vector(0, 200, 0)
    doc.recompute()

    def views():
        return FoamGui.getDocument(doc.Name).mdiViewsOfType("Gui::View3DInventor")

    def look(view, height):
        view.setAnimationEnabled(False)
        view.setCameraType("Orthographic")
        view.viewIsometric()
        view.fitAll()
        view.getCameraNode().height.setValue(height)
    try:
        view = views()[0]
        look(view, 400.0)
        wait(1.5)

        def shown():
            """The box of what is shown: of each object by itself, so of a mark as it was last drawn."""
            boxes = [o.ViewObject.getBoundingBox() for o in (block, plane, axis)]
            return ([min(getattr(b, k) for b in boxes) for k in ("XMin", "YMin", "ZMin")]
                    + [max(getattr(b, k) for b in boxes) for k in ("XMax", "YMax", "ZMax")])
        camera = view.getCameraNode()
        for when in ("drawn", "the camera moved, before the next drawing", "after it"):
            if when.startswith("the"):
                camera.height.setValue(800.0)
            elif when == "after it":
                wait(1.5)
            box = shown()
            half, _centre = panel._scene_box(view.getSceneGraph())
            check(near([half], [0.5 * max(b - a for a, b in zip(box[:3], box[3:]))]),
                  "the box for the section's handle holds the marks as drawn: %s" % when, (half, box))
        size = view.graphicsView().viewport().size()
        exact = camera_view.read_exact(view, size.width(), size.height())
        camera_view.apply_exact(view, exact, size.width() / size.height())
        planes = [camera.nearDistance.getValue(), camera.farDistance.getValue()]
        check(near(planes, exact.clip_range(shown())), "so do the clipping planes of an exact camera", planes)
        agent_session._apply_camera(view, doc, {"view": "isometric", "fit_target": ["Block"]},
                                    size.width() / size.height())
        planes = [camera.nearDistance.getValue(), camera.farDistance.getValue()]
        back = view.getCameraOrientation().multVec(App.Vector(0, 0, 1))
        wanted = agent_session._clip_planes(tuple(shown()), camera.position.getValue().getValue(), tuple(back))
        check(near(planes, wanted), "and those of a capture", (planes, wanted))

        look(view, 400.0)
        wait(1.5)
        drawn = plane.ViewObject.getBoundingBox().XLength
        sizes = {}
        for name in ("Plane", "Axis"):
            for kind in ("wrl", "x3d"):
                path = OUT / ("%s.%s" % (name, kind))
                FoamGui.export([doc.getObject(name)], str(path))
                text = path.read_text(encoding="utf-8", errors="replace")
                sizes[path.name] = sorted({float(v) for v in re.findall(r'scale[ =]+"?([0-9.e+-]+)', text)} - {1.0})
        from pivy import coin
        source = coin.SoInput()
        source.openFile(str(OUT / "Plane.wrl"))
        action = coin.SoGetBoundingBoxAction(coin.SbViewportRegion())
        action.apply(coin.SoDB.readAll(source))
        written = action.getBoundingBox().getSize().getValue()[0]
        check(near([written], [drawn]), "a plane exported to VRML has the size drawn", (written, drawn))
        check(all(len(v) == 1 for v in sizes.values()) and len({round(v[0], 5) for v in sizes.values()}) == 1,
              "every export writes the one size of the marks", sizes)

        FoamGui.runCommand("Std_ViewCreate", 0)
        FoamGui.getMainWindow().findChild(QtWidgets.QMdiArea).tileSubWindows()
        wait(1.5)
        for heights in ((400.0, 1600.0), (1600.0, 400.0)):
            for one, height in zip(views(), heights):
                look(one, height)
            wait(1.5)
            widths = []
            for one in views():
                x, y = one.getPointOnViewport(App.Vector(0, 200, 0))
                rows = [d for d in range(-20, 400)
                        if any(i.get("Object") == "Axis" for i in one.getObjectsInfo((x, y + d)) or [])]
                widths.append(max(rows) - min(rows) if rows else 0)
            check(min(widths) > 20 and abs(widths[0] - widths[1]) <= 4,
                  "an axis is picked in the length each view draws, zooms %s" % (heights,), widths)
    finally:
        App.closeDocument(doc.Name)


try:
    main()
except Exception as exc:  # noqa: BLE001 - the record must say why
    check(False, "the check ran to its end", "%s: %s" % (type(exc).__name__, exc))
print("SUMMARY mark_screen_size_gui_check: %d failed" % len(FAILED), flush=True)
