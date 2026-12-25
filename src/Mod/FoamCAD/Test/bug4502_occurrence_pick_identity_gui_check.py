# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4502: a click's confirming pick, restricted to the hit occurrence and its near neighbours, selects what the
pick-all selects, edges and vertices promoted over faces included.

getPickedListFast confirmed a face hit with a pick-all over the head view provider's whole root; for an assembly
occurrence that root is the whole assembly, so a release cost about twice the nearest pick on 2000 bodies. It now
skips every shape whose cached bounding box lies farther from the front point than sqrt(0.2) (the promotion
radius) plus twice the pick radius in world units (SoFCConfirmPickAction): the hit occurrence and the neighbours
that could hold a promotion candidate are still picked in full.

Live: a part holding 4 x 4 links to one box touching face to face, a row with 0.3 mm gaps (a neighbour's edge
inside the promotion radius but not touching), a rotated row, and a nested part with links to a cylinder. In the
iso and top views, every point near each occurrence's projected edges and corners (and a coarse grid) is hovered
and clicked twice: SinglePickFastPath off (the pick-all, unchanged behaviour) and on. The preselection and the
selection (object, sub-elements, picked point) must be identical, and edge or vertex results must occur (the
promotion is exercised, the check is not vacuous).

BUG-5102: two edges 0.3 mm apart lie within the pick radius together, and there the pick-all itself may answer with
one of them on the first click and with the other from then on. A point where the two ways differ is therefore asked
once more with the pick-all: only when that now gives the answer of the fast way is the point counted as unsteady
instead of different (at most 5 points).

Run: python Distribution/gui_evidence.py --script Test/bug4502_occurrence_pick_identity_gui_check.py
Env: FOAMCAD_4502_POINTS (cap per view, default 260).
"""
import os
import sys
import time
import traceback

PARAM_PATH = "User parameter:BaseApp/Preferences/View"
PARAM_KEY = "SinglePickFastPath"


def main():
    import FoamApp as App
    import FoamGui as Gui
    from PySide6 import QtCore, QtTest, QtWidgets

    app = QtWidgets.QApplication.instance()
    window = Gui.getMainWindow()
    Q = QtCore.Qt
    V = App.Vector
    param = App.ParamGet(PARAM_PATH)
    previous = param.GetBool(PARAM_KEY, True)
    cap = int(os.environ.get("FOAMCAD_4502_POINTS", "260"))
    failures = []

    def check(ok, label, detail=""):
        print(("[PASS] " if ok else "[FAIL] ") + label + ((" -- " + str(detail)) if detail else ""), flush=True)
        if not ok:
            failures.append(label)

    def settle(span=60):
        end = time.perf_counter() + span / 1000.0
        while time.perf_counter() < end:
            app.processEvents()
            time.sleep(0.003)

    def canvas_widget():
        # BUG-5002: the active document's view, not the first canvas of the window (a document may be left open)
        return Gui.ActiveDocument.ActiveView.graphicsView().viewport()

    def observe(canv, qp):
        """Hover then click one point: (preselection, selection, picked points)."""
        Gui.Selection.clearSelection()
        QtTest.QTest.mouseMove(canv, QtCore.QPoint(2, 2))
        settle(25)
        QtTest.QTest.mouseMove(canv, qp)
        pre_key, waited = None, 0
        while waited < 150 and pre_key is None:
            settle(25)
            waited += 25
            pre = Gui.Selection.getPreselection()
            pre_key = (pre.ObjectName, tuple(pre.SubElementNames)) if getattr(pre, "ObjectName", "") else None
        QtTest.QTest.mouseClick(canv, Q.LeftButton, Q.NoModifier, qp)
        app.processEvents()
        sel = [(s.ObjectName, tuple(s.SubElementNames)) for s in Gui.Selection.getSelectionEx("", 0)]
        pts = [tuple(tuple(round(float(c), 3) for c in p) for p in s.PickedPoints)
               for s in Gui.Selection.getSelectionEx("", 0)]
        Gui.Selection.clearSelection()
        return pre_key, sel, pts

    doc = App.newDocument("Bug4502Occurrences")
    box = doc.addObject("Part::Box", "Src")
    box.Length = box.Width = box.Height = 10
    cyl = doc.addObject("Part::Cylinder", "Pin")
    cyl.Radius, cyl.Height = 4, 10
    asm = doc.addObject("App::Part", "Asm")
    placed = []  # (shape source, global placement)

    def occurrence(parent, target, name, base, rotation=App.Rotation()):
        link = doc.addObject("App::Link", name)
        link.LinkedObject = target
        link.Placement = App.Placement(base, rotation)
        parent.addObject(link)
        return link

    for i in range(4):
        for j in range(4):  # touching face to face
            occurrence(asm, box, "T%d%d" % (i, j), V(10 * i, 10 * j, 0))
    for i in range(4):  # 0.3 mm gaps: a neighbour's edge within the promotion radius, not touching
        occurrence(asm, box, "G%d" % i, V(10.3 * i, -10.3, 0))
    for i in range(3):  # rotated, corners meeting the grid
        occurrence(asm, box, "R%d" % i, V(45 + 14.2 * i, 5, 0), App.Rotation(V(0, 0, 1), 45))
    sub = doc.addObject("App::Part", "Sub")
    asm.addObject(sub)
    sub.Placement.Base = V(0, 42, 0)
    for i in range(4):  # nested occurrences touching
        occurrence(sub, cyl, "P%d" % i, V(8 * i, 0, 0))
    doc.recompute()
    box.ViewObject.Visibility = False
    cyl.ViewObject.Visibility = False
    doc.recompute()

    def global_shapes():
        out = []
        for link in doc.Objects:
            if link.TypeId != "App::Link":
                continue
            pl = link.Placement
            parent = link.getParentGeoFeatureGroup()
            while parent is not None:
                pl = parent.Placement.multiply(pl)
                parent = parent.getParentGeoFeatureGroup()
            shape = link.LinkedObject.Shape.copy()
            shape.Placement = pl.multiply(shape.Placement)
            out.append((link.Name, shape))
        return out

    view = Gui.getDocument(doc.Name).ActiveView
    canv = None
    totals = {"points": 0, "hits": 0, "edges": 0, "vertices": 0, "unsteady": 0, "diffs": []}
    try:
        for view_name in ("viewIsometric", "viewTop"):
            getattr(view, view_name)()
            view.fitAll()
            settle(1200)
            canv = canvas_widget()
            ratio = canv.devicePixelRatioF()
            height = view.getSize()[1]

            def to_qt(world):
                x, y = view.getPointOnScreen(world)
                return QtCore.QPoint(int(round(x / ratio)), int(round((height - 1 - y) / ratio)))

            points = []
            for _name, shape in global_shapes():
                for edge in shape.Edges:
                    for t in (0.25, 0.5):
                        mid = edge.valueAt(edge.FirstParameter + t * (edge.LastParameter - edge.FirstParameter))
                        q = to_qt(mid)
                        points += [q + QtCore.QPoint(dx, dy) for dx, dy in ((0, 0), (2, 1), (-1, -2), (3, -3))]
                for vertex in shape.Vertexes:
                    q = to_qt(vertex.Point)
                    points += [q, q + QtCore.QPoint(2, 2)]
            for gy in range(1, 10):
                for gx in range(1, 14):
                    if gx / 14.0 > 0.75 and gy / 10.0 < 0.4:
                        continue  # the NaviCube
                    points.append(QtCore.QPoint(int(canv.width() * gx / 14.0), int(canv.height() * gy / 10.0)))
            seen, kept = set(), []
            for q in points:
                key = (q.x(), q.y())
                if key in seen or not (4 <= q.x() < canv.width() - 4 and 4 <= q.y() < canv.height() - 4):
                    continue
                if q.x() > canv.width() * 0.75 and q.y() < canv.height() * 0.4:
                    continue
                seen.add(key)
                kept.append(q)
            step = max(1, len(kept) // cap)
            for q in kept[::step][:cap]:
                param.SetBool(PARAM_KEY, False)
                before = observe(canv, q)
                param.SetBool(PARAM_KEY, True)
                after = observe(canv, q)
                totals["points"] += 1
                if before[1]:
                    totals["hits"] += 1
                    subs = [s for _o, ss in before[1] for s in ss]
                    totals["edges"] += any("Edge" in s.rpartition(".")[2] for s in subs)
                    totals["vertices"] += any("Vertex" in s.rpartition(".")[2] for s in subs)
                if before[1:] != after[1:] or (before[0] and after[0] and before[0] != after[0]):
                    param.SetBool(PARAM_KEY, False)
                    again = observe(canv, q)
                    if before[1:] != after[1:] and again[1:] == after[1:]:
                        totals["unsteady"] += 1
                        print("   UNSTEADY %s: pick-all %s, fast %s, pick-all again %s" % (
                            (view_name, q.x(), q.y()), before[1:], after[1:], again[1:]), flush=True)
                    else:
                        totals["diffs"].append((view_name, q.x(), q.y(), before, after, again))
            print("BUG-4502 %s: %d points so far, %d hits, %d edge and %d vertex results, %d differences" % (
                view_name, totals["points"], totals["hits"], totals["edges"], totals["vertices"],
                len(totals["diffs"])), flush=True)
    finally:
        param.SetBool(PARAM_KEY, previous)
    for diff in totals["diffs"][:12]:
        print("   DIFF %s" % (diff,), flush=True)
    check(not totals["diffs"], "the restricted confirming pick selects what the pick-all selects at every point "
          "(%d points, %d differences)" % (totals["points"], len(totals["diffs"])))
    check(totals["unsteady"] <= 5, "the pick-all agrees with itself at all but 5 points (%d)" % totals["unsteady"])
    check(totals["hits"] > 50 and totals["edges"] > 10 and totals["vertices"] > 0,
          "the points exercise face, edge and vertex results (%d hits, %d edge, %d vertex)" % (
              totals["hits"], totals["edges"], totals["vertices"]))
    App.closeDocument(doc.Name)
    print("BUG-4502 OCCURRENCE PICK IDENTITY: %d failures" % len(failures), flush=True)
    return 1 if failures else 0


if __name__ in ("__main__", "bug4502_occurrence_pick_identity_gui_check"):
    try:
        result = main()
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        result = 1
    if result:
        raise RuntimeError("BUG-4502 occurrence pick identity check failed")
