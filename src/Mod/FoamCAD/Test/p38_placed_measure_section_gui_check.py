# SPDX-License-Identifier: LGPL-2.1-or-later
"""The Measure tool and the caps of the Section panel use the bodies where the window shows them, whatever moved
containers hold them (PLAN-038, F-10-1 and F-10-2).

A stands at x 0..20, y 0..10; B always at x 140..150, y 40..60: loose (control), in a moved App::Part, in two nested
moved Parts, in a moved Body, and as a linked copy of A. The gap is sqrt(120^2 + 30^2) = 123.69 mm.
Run: Distribution/gui_evidence.py --script Test/p38_placed_measure_section_gui_check.py
"""
import os
import re
import sys
import threading
import time
import traceback

import FoamApp
import FoamGui
from PySide6 import QtWidgets

V, R, PL = FoamApp.Vector, FoamApp.Rotation, FoamApp.Placement
LIMIT_S = 240
STANDS = PL(V(150, 40, 0), R(V(0, 0, 1), 90))
OUTER = PL(V(-30, 70, 5), R(V(1, 2, 3), 50))
CAP_A, CAP_B = [0, 0, 20, 10], [140, 40, 150, 60]
passed = failed = 0


def check(name, good, detail=""):
    global passed, failed
    passed, failed = passed + bool(good), failed + (not good)
    print("[%s] %s%s" % ("PASS" if good else "FAIL", name, "" if good else ": %s" % detail), flush=True)


def wait(seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        QtWidgets.QApplication.processEvents()
        time.sleep(0.005)


def until(ready, seconds=10):
    end = time.monotonic() + seconds
    while not ready() and time.monotonic() < end:
        wait(0.1)
    return ready()


def number(text):
    found = re.search(r"-?[\d.]+", text or "")
    return float(found.group()) if found else None


def reading():
    """{name: number} of the values the Measure panel shows."""
    for group in FoamGui.getMainWindow().findChildren(QtWidgets.QGroupBox, "FoamCADMeasureReading"):
        if group.isVisible():
            return {label.objectName()[len("FoamCADMeasureValue_"):]: number(label.text())
                    for label in group.findChildren(QtWidgets.QLabel)
                    if label.isVisible() and label.objectName().startswith("FoamCADMeasureValue_")}
    return {}


def cube(doc, name, placement=PL()):
    made = doc.addObject("Part::Box", name)
    made.Length, made.Width, made.Height, made.Placement = 20, 10, 10, placement
    return made


def build(kind):
    """The document, and what a click on B selects: (top object, path to the body)."""
    doc = FoamApp.newDocument("P38_" + kind)
    cube(doc, "A")
    if kind == "loose":
        cube(doc, "B", STANDS)
        pick = ("B", "")
    elif kind == "body":
        body = doc.addObject("PartDesign::Body", "B")
        inner = body.newObject("PartDesign::AdditiveBox", "B_in")
        inner.Length, inner.Width, inner.Height = 20, 10, 10
        body.Placement = STANDS
        pick = ("B", "B_in.")
    elif kind == "link":
        link = doc.addObject("App::Link", "B")
        link.LinkedObject, link.Placement = doc.A, STANDS
        pick = ("B", "")
    else:
        part = doc.addObject("App::Part", "P")
        part.addObject(cube(doc, "B"))
        part.Placement, pick = STANDS, ("P", "B.")
        if kind == "nested":
            outer = doc.addObject("App::Part", "O")
            outer.addObject(part)
            outer.Placement, part.Placement = OUTER, OUTER.inverse().multiply(STANDS)
            pick = ("O", "P.B.")
    doc.recompute()
    wait(0.5)
    FoamGui.ActiveDocument.ActiveView.viewTop()
    FoamGui.SendMsgToActiveView("ViewFit")
    wait(0.5)
    return doc, pick


def measure(doc, pick, name):
    selection = FoamGui.Selection
    FoamGui.runCommand("FoamCAD_Measure")
    wait(1.5)
    for label, face in (("two bodies", ""), ("two faces", "Face6")):
        selection.clearSelection()
        until(lambda: not reading().get("Distance"), 3)
        selection.addSelection(doc.Name, "A", face)
        selection.addSelection(doc.Name, pick[0], pick[1] + face)
        until(lambda: reading().get("Distance") is not None, 5)
        wait(0.5)
        got = [reading().get(key) for key in ("Distance", "dX", "dY")]
        check("Measure %s, %s" % (label, name),
              None not in got and all(abs(g - w) < 0.02 for g, w in zip(got, (123.69, 120, 30))),
              "distance, dX, dY %s, wanted 123.69, 120, 30" % got)
    selection.clearSelection()
    if FoamGui.Control.activeDialog():
        FoamGui.Control.closeDialog()
    wait(0.5)


def caps(name):
    FoamGui.runCommand("FoamCAD_SectionPanel")
    wait(1.5)
    dock = next((d for d in FoamGui.getMainWindow().findChildren(QtWidgets.QDockWidget)
                 if hasattr(d, "_foamcad_cap") and d.isVisible()), None)
    if dock is None:
        check("Section caps, %s" % name, False, "no Section panel")
        return
    axis = next(c for c in dock.findChildren(QtWidgets.QComboBox) if c.findText("Z") >= 0)
    axis.setCurrentIndex(axis.findText("Z"))
    dock._foamcad_enabled.setChecked(True)  # a panel opened again comes back with the section off
    dock._foamcad_cap.setChecked(True)
    wait(0.5)
    offset = next(s for s in dock.findChildren(QtWidgets.QAbstractSpinBox) if s.isVisible())
    offset.setValue(5)
    until(lambda: len(getattr(dock, "_foamcad_cap_nodes", [])) >= 2, 10)
    wait(1.5)
    got = []
    for node in dock._foamcad_cap_nodes:
        points = node.getChild(2).point.getValues()
        got.append([round(low_high(p[i] for p in points), 1) for low_high in (min, max) for i in (0, 1)])
    check("Section caps, one for each body and where it stands, %s" % name, sorted(got) == [CAP_A, CAP_B],
          "%s, wanted %s" % (sorted(got), [CAP_A, CAP_B]))
    dock.close()
    wait(0.5)


def main():
    threading.Thread(target=lambda: (time.sleep(LIMIT_S), print("[FAIL] not ended within %d s" % LIMIT_S, flush=True),
                                     os._exit(3)), daemon=True).start()
    FoamGui.activateWorkbench("FoamCADModel")
    for kind, name in (("loose", "loose (control)"), ("part", "moved part"), ("nested", "nested part"),
                       ("body", "moved body"), ("link", "linked copy")):
        doc = None
        try:
            doc, pick = build(kind)
            measure(doc, pick, name)
            caps(name)
        except Exception:  # noqa: BLE001 - the other kinds still run
            check("%s ran to the end" % name, False, traceback.format_exc())
        if doc is not None:
            FoamApp.closeDocument(doc.Name)
            wait(0.5)
    print("%d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "p38_placed_measure_section_gui_check"):
    sys.exit(main())
