# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5235: Pull of a house-sized body with a round wall far from the origin commits when Done is pressed.

It stayed at "Working in the background..." for ever: the relation engine looked through an endless number of empty
grid cells. Three faces are pulled one after the other, as in the owner's recording of 2026-12-28.

Run: python Distribution/gui_evidence.py --script Test/bug5235_pull_far_from_origin_gui_check.py
"""
import sys
import time
from pathlib import Path

import FoamApp as App
import FoamGui as Gui
import Part
from PySide6 import QtTest

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]
from Gui import options_host  # noqa: E402

failed = []


def check(ok, label, detail=""):
    print(("[PASS] " if ok else "[FAIL] ") + label + ((" -- " + str(detail)) if detail else ""), flush=True)
    if not ok:
        failed.append(label)
    return bool(ok)


settle = QtTest.QTest.qWait


def wait_for(condition, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        settle(100)
    return False


def shown(doc):
    return next(o for o in reversed(doc.Objects) if getattr(o, "Shape", None) is not None and o.Shape.Solids
                and o.ViewObject.Visibility)


doc = App.newDocument("Bug5235")
slab = Part.makeBox(150000, 120000, 40000, App.Vector(60000, 80000, 0))
doc.addObject("Part::Feature", "Body").Shape = slab.fuse(
    Part.makeCylinder(60000, 25000, App.Vector(210000, 140000, 0))).removeSplitter()
doc.recompute()
view = Gui.getDocument(doc.Name).ActiveView
view.viewIsometric()
view.fitAll()
settle(600)

for normal, distance in ((App.Vector(-1, 0, 0), 119628.5), (App.Vector(0, 0, 1), 20162.5),
                         (App.Vector(0, -1, 0), 48378.5)):
    body = shown(doc)
    index, face = max(((i, f) for i, f in enumerate(body.Shape.Faces, 1)
                       if type(f.Surface).__name__ == "Plane" and f.normalAt(0, 0).dot(normal) > .999),
                      key=lambda item: item[1].CenterOfMass.dot(normal))
    label = "Pull Face%d by %g mm" % (index, distance)
    volume, undo, expected = body.Shape.Volume, doc.UndoCount, body.Shape.Volume + face.Area * distance
    options_host.save_options("Pull", {})
    Gui.Selection.clearSelection()
    Gui.Selection.addSelection(doc.Name, body.Name, "Face%d" % index)
    settle(300)
    Gui.runCommand("FoamCAD_Pull")
    settle(900)
    dock = options_host._find()
    if not check(dock is not None and "distance" in dock._foamcad_fields, label + ": the tool opens"):
        break
    dock._foamcad_fields["distance"][0].setValue(distance)
    settle(300)  # Done is pressed while the preview is still being calculated, as in the recording
    start = time.monotonic()
    dock._foamcad_apply()
    done = wait_for(lambda: doc.UndoCount > undo and abs(shown(doc).Shape.Volume - volume) > 1.0, 40.0)
    result = shown(doc).Shape
    if not check(done and doc.UndoCount == undo + 1 and abs(result.Volume - expected) < 1e-6 * expected
                 and result.isValid(), label + ": Done commits it in one undo step",
                 "%.1f s, volume %.6g -> %.6g (expected %.6g), undo %d -> %d" % (
                     time.monotonic() - start, volume, result.Volume, expected, undo, doc.UndoCount)):
        break
    settle(500)
    dock = options_host._find()
    if dock is not None and dock.isVisible():
        dock._foamcad_close()
    settle(400)

print("BUG-5235: %d failed" % len(failed), flush=True)
if failed:
    raise RuntimeError("; ".join(failed))
