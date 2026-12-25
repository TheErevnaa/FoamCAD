# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2219: a Shape change on a HIDDEN object does not compute its bounding box on the GUI thread. Live GUI.

Run: python Distribution/gui_evidence.py --script Test/hidden_bbox_deferred_check.py --timeout 300

The delegated Properties-edit flow (property_editor_recompute_check.py) adopts a DOC.RECOMPUTE change set whose largest
object is the pavilion's hidden ShellGrilles (2282 faces). ViewProviderGeometryObject::updateData computed
getBoundingBox() for every Shape/Placement change (about 100 ms for that shape), although a hidden object's box is never
drawn. The fix (src/Gui/ViewProviderGeometryObject.cpp) marks it stale and computes it when the object is shown or its
box is displayed. This check:
  1. assigns the same large shapes, interleaved, to a hidden Part::Feature and to a bare shape property (an
     App::FeaturePython whose view provider draws no geometry): the hidden feature may cost at most half a bounding box
     more than the bare property (before the fix it cost one whole box more). Plain shapes (no element map) keep the
     App-side cost of an assignment small, so the difference is the view provider's;
  2. shows the feature with its box on and reads the SoFCBoundingBox node: it must be the last shape's box.
"""

import os
import shutil
import statistics
import tempfile
import time

HOLES = 100  # per side: the box of a grille of 100 x 100 round holes takes well over 20 ms


def main():
    import FoamApp
    import FoamGui
    import Part
    from PySide6 import QtTest

    results = []

    def check(label, ok, detail=""):
        results.append(bool(ok))
        print("[%s] %s%s" % ("PASS" if ok else "FAIL", label, (" -- " + str(detail)) if detail else ""), flush=True)

    work = tempfile.mkdtemp(prefix="hidden_bbox_")
    doc = FoamApp.newDocument("HiddenBox")
    try:
        QtTest.QTest.qWait(300)
        side = 10.0 * HOLES
        rim = Part.makePolygon([FoamApp.Vector(x, y, 0) for x, y in ((0, 0), (side, 0), (side, side), (0, side), (0, 0))])
        rings = [Part.Wire(Part.makeCircle(3.0, FoamApp.Vector(10.0 * i + 5, 10.0 * j + 5, 0)))
                 for i in range(HOLES) for j in range(HOLES)]
        source = Part.Face([rim] + rings).extrude(FoamApp.Vector(0, 0, 4))
        check("the source shape is large", len(source.Faces) > 2000, len(source.Faces))
        path = os.path.join(work, "shape.brp")
        source.exportBinary(path)
        plain = []
        for i in range(2):
            shape = Part.Shape()
            shape.importBinary(path)
            shape.translate(FoamApp.Vector(1000.0 * (i + 1), 0.0, 0.0))
            plain.append(shape)
        obj = doc.addObject("Part::Feature", "HiddenBig")
        bare = doc.addObject("App::FeaturePython", "BareShape")
        bare.addProperty("Part::PropertyPartShape", "Shape")
        vobj = obj.ViewObject
        vobj.Visibility = False
        QtTest.QTest.qWait(100)
        bbox_ms, hidden_ms, bare_ms = [], [], []
        for i in range(6):
            shape = plain[i % 2]
            t0 = time.perf_counter()
            shape.BoundBox  # noqa: B018 - timed: the call updateData made
            bbox_ms.append((time.perf_counter() - t0) * 1000.0)
            t0 = time.perf_counter()
            bare.Shape = shape
            bare_ms.append((time.perf_counter() - t0) * 1000.0)
            t0 = time.perf_counter()
            obj.Shape = shape
            hidden_ms.append((time.perf_counter() - t0) * 1000.0)
        bbox, hidden, base = (statistics.median(v) for v in (bbox_ms, hidden_ms, bare_ms))
        print("[INFO] ms: BoundBox %s; hidden feature %s; bare property %s" % tuple(
            [round(v, 1) for v in row] for row in (bbox_ms, hidden_ms, bare_ms)), flush=True)
        check("the bounding box of the shape is a real cost (>= 20 ms)", bbox >= 20.0, round(bbox, 1))
        check("the hidden feature's Shape assignment costs under half a bounding box more than a bare property",
              hidden - base < 0.5 * bbox, "hidden %.1f ms, bare %.1f ms, bbox %.1f ms" % (hidden, base, bbox))

        vobj.Visibility = True
        vobj.BoundingBox = True
        QtTest.QTest.qWait(300)
        want = obj.Shape.BoundBox
        node = _bbox_node(vobj)
        got = None
        if node is not None:
            got = [float(v) for v in node.getField("minBounds").get().getString().split()]
        check("shown: the box node holds the last (moved) shape's box",
              got is not None and abs(got[0] - want.XMin) < 1e-3 * max(1.0, abs(want.XMin)),
              "node %s, shape XMin %.3f" % (got, want.XMin))
    finally:
        FoamApp.closeDocument(doc.Name)
        shutil.rmtree(work, ignore_errors=True)
    print("[SUMMARY] %d/%d checks passed" % (sum(results), len(results)), flush=True)


def _bbox_node(vobj):
    from pivy import coin

    search = coin.SoSearchAction()
    search.setName(coin.SbName("BoundingBox"))
    search.setInterest(coin.SoSearchAction.FIRST)
    search.setSearchingAll(True)
    search.apply(vobj.RootNode)
    path = search.getPath()
    return path.getTail() if path is not None else None


main()
