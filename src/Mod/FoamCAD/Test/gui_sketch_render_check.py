# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live face-sketch exit rendering check; run with gui_evidence.py."""

import json
import os
import time
from pathlib import Path
from types import SimpleNamespace

import FoamApp
import FoamGui
import Part
from PySide6 import QtWidgets


OUT = Path(os.environ.get("FOAMCAD_SKETCH_RENDER_OUT", str(Path(__file__).parent)))
OUT.mkdir(parents=True, exist_ok=True)
PASSED = 0
FAILED = 0
RECORDS = []


def check(label, passed, **data):
    global PASSED, FAILED
    PASSED += bool(passed)
    FAILED += not bool(passed)
    RECORDS.append({"label": label, "passed": bool(passed), **data})
    print("[%s] %s %s" % ("PASS" if passed else "FAIL", label, data), flush=True)


def pump(milliseconds=250):
    until = time.monotonic() + milliseconds / 1000
    while time.monotonic() < until:
        QtWidgets.QApplication.processEvents()
        time.sleep(0.01)


def visible_pixels(image_path):
    from PySide6 import QtGui

    image = QtGui.QImage(str(image_path))
    if image.isNull():
        return 0
    background = image.pixelColor(5, 5).rgb()
    # Restrict to the scene centre so the navigation cube and axes cannot
    # make an empty viewport pass.
    return sum(
        image.pixelColor(x, y).rgb() != background
        for y in range(image.height() // 4, image.height() * 3 // 4, 4)
        for x in range(image.width() // 4, image.width() * 3 // 4, 4)
    )


def capture(view, name):
    view.fitAll()
    pump()
    path = OUT / name
    view.saveImage(str(path), 800, 600, "Current")
    return visible_pixels(path)


def main():
    FoamGui.activateWorkbench("FoamCADModel")
    doc = FoamApp.newDocument("SketchRenderCheck")
    FoamApp.setActiveDocument(doc.Name)
    box = doc.addObject("Part::Box", "BaseBlock")
    box.Length, box.Width, box.Height = 50, 40, 25
    doc.recompute()
    top = next(i for i, face in enumerate(box.Shape.Faces, 1)
               if abs(face.CenterOfMass.z - 25) < 1e-7)
    gui = FoamGui.getDocument(doc.Name)
    view = gui.activeView()
    view.viewAxonometric()
    base_pixels = capture(view, "sketch-render-base.png")
    check("base solid renders", base_pixels > 500, pixels=base_pixels)

    FoamGui.Selection.clearSelection()
    FoamGui.Selection.addSelection(doc.Name, box.Name, "Face%d" % top)
    FoamGui.runCommand("FoamCAD_CreateSketch", 0)
    pump(350)
    sketch = next(obj for obj in doc.Objects if obj.TypeId == "Sketcher::SketchObject")
    points = ((10, 10), (20, 10), (20, 20), (10, 20))
    for index, start in enumerate(points):
        end = points[(index + 1) % len(points)]
        sketch.addGeometry(Part.LineSegment(FoamApp.Vector(*start, 0),
                                            FoamApp.Vector(*end, 0)), False)
    doc.recompute()
    gui.resetEdit()
    pump(800)
    imprint = doc.getObject("BaseBlock_Imprint")
    check("imprint created", imprint is not None)
    if imprint is None:
        return
    pixels = capture(view, "sketch-render-after-exit.png")
    check("imprint renders immediately", pixels > 500, pixels=pixels,
          volume=imprint.Shape.Volume, visible=imprint.ViewObject.Visibility,
          display_mode=imprint.ViewObject.DisplayMode,
          proxy=str(imprint.ViewObject.Proxy))
    selected = FoamGui.Selection.getSelectionEx()
    check("region face remains selected", len(selected) == 1
          and selected[0].Object.Name == imprint.Name
          and any(name.startswith("Face") for name in selected[0].SubElementNames),
          selection=[(item.Object.Name, list(item.SubElementNames)) for item in selected])

    native = OUT / "SketchRenderCheck.FCStd"
    doc.saveAs(str(native))
    FoamApp.closeDocument(doc.Name)
    reopened = FoamApp.openDocument(str(native))
    FoamApp.setActiveDocument(reopened.Name)
    reopened_view = FoamGui.getDocument(reopened.Name).activeView()
    reopened_view.viewAxonometric()
    reopen_pixels = capture(reopened_view, "sketch-render-reopened.png")
    restored = reopened.getObject("BaseBlock_Imprint")
    check("imprint renders after native reopen", reopen_pixels > 500
          and restored is not None and restored.Shape.isValid(), pixels=reopen_pixels,
          display_mode=restored.ViewObject.DisplayMode if restored else None)
    FoamApp.closeDocument(reopened.Name)

    # A live agent executes the Facade directly on the Qt owner thread, so it
    # does not pass through Gui.commands.invoke. Exercise that post-dispatch
    # view initialization with the same raw CAD operation on a circular face.
    circle_doc = FoamApp.newDocument("CircleRenderCheck")
    FoamApp.setActiveDocument(circle_doc.Name)
    circle_box = circle_doc.addObject("Part::Box", "CircleBase")
    circle_box.Length, circle_box.Width, circle_box.Height = 50, 40, 25
    circle_doc.recompute()
    circle_top = next(i for i, face in enumerate(circle_box.Shape.Faces, 1)
                      if abs(face.CenterOfMass.z - 25) < 1e-7)
    circle_sketch = circle_doc.addObject("Sketcher::SketchObject", "CircleSketch")
    circle_sketch.AttachmentSupport = [(circle_box, ("Face%d" % circle_top,))]
    circle_sketch.MapMode = "FlatFace"
    circle_doc.recompute()
    circle_sketch.addGeometry(Part.Circle(FoamApp.Vector(15, 15, 0),
                                          FoamApp.Vector(0, 0, 1), 5), False)
    circle_doc.recompute()
    from Gui.agent_session import LiveAgentSession
    from foamcad.cad.sketch_surface import auto_process_sketch

    agent = object.__new__(LiveAgentSession)
    agent.facade = SimpleNamespace(document=circle_doc)
    agent._dispatcher = SimpleNamespace(call=lambda callback: callback())
    outcome = agent._dispatch(lambda: auto_process_sketch(circle_doc, circle_sketch.Name))
    circle_imprint = outcome["object"] if outcome else None
    check("agent circle imprint created", circle_imprint is not None)
    if circle_imprint is not None:
        FoamGui.Selection.clearSelection()
        if outcome["subelement"]:
            FoamGui.Selection.addSelection(circle_doc.Name, circle_imprint.Name,
                                              outcome["subelement"])
        circle_view = FoamGui.getDocument(circle_doc.Name).activeView()
        circle_view.viewAxonometric()
        circle_pixels = capture(circle_view, "sketch-render-agent-circle.png")
        circle_selection = FoamGui.Selection.getSelectionEx()
        check("agent circle renders immediately", circle_pixels > 500
              and circle_imprint.Shape.isValid()
              and circle_imprint.ViewObject.DisplayMode == "Flat Lines",
              pixels=circle_pixels, volume=circle_imprint.Shape.Volume,
              display_mode=circle_imprint.ViewObject.DisplayMode)
        check("agent circle remains Pull-ready", len(circle_selection) == 1
              and circle_selection[0].Object.Name == circle_imprint.Name
              and bool(circle_selection[0].SubElementNames),
              selection=[(item.Object.Name, list(item.SubElementNames))
                         for item in circle_selection])
    FoamApp.closeDocument(circle_doc.Name)


try:
    main()
finally:
    (OUT / "sketch-render-results.json").write_text(
        json.dumps(RECORDS, indent=2), encoding="utf-8"
    )
    print("sketch rendering: %s pass, %s fail" % (PASSED, FAILED), flush=True)
