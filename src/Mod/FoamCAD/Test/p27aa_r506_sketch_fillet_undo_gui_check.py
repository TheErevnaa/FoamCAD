# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane AA, BUG-3817/3876 (R506) and BUG-3613 (R759): a sketch dimension edit, Close, Undo, Undo leave
no "Invalid edge link" and no empty view.

On M6 a dimension typed in the sketcher (100 -> 110) and Close left the Fillet "Invalid edge link", because the
Sketcher's Close recomputes natively and never reaches DOC.RECOMPUTE, which re-attaches dress-ups from remembered
geometry; the same for the recompute after Undo/Redo (the Chamfer then failed and the view went empty). Now both hand
the document to DOC.RECOMPUTE when a switched-on dress-up is in error. The model here is built like M6: a pad, a
fillet on its vertical edges, a chamfer on the fillet's top edges. On 1cdc81ad5e the "no feature in error" checks fail.

Run: python Distribution/gui_evidence.py --script Test/p27aa_r506_sketch_fillet_undo_gui_check.py
"""
from job_wait import resolve as _settled  # noqa: E402
import sys
import time
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    import Part
    import Sketcher  # noqa: F401
    from PySide6 import QtWidgets

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from Gui.commands import invoke
    from foamcad.facade import Quantity

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()

    def settle(seconds=1.5):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    def run(operation, **params):
        result = _settled(invoke(operation, **params))
        if result is None or not result.succeeded:
            raise RuntimeError(operation + ": " + getattr(result, "message", "no result"))
        settle()
        return result

    def in_error(doc):
        return [o.Name for o in doc.Objects if "Invalid" in o.State]

    def shown_solids(doc):
        return [o.Name for o in doc.Objects if getattr(o, "Visibility", False) and hasattr(o, "Shape")
                and not o.Shape.isNull() and o.Shape.Solids and not o.isDerivedFrom("Sketcher::SketchObject")]

    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
    V = FoamApp.Vector
    doc = FoamApp.newDocument("P27AA_R506")
    FoamGui.setActiveDocument(doc.Name)
    gdoc = FoamGui.getDocument(doc.Name)
    try:
        doc.openTransaction("Fixture")
        body = doc.addObject("PartDesign::Body", "Body")
        sketch = body.newObject("Sketcher::SketchObject", "Sketch")
        sketch.AttachmentSupport = [(body.Origin.OriginFeatures[3], "")]
        sketch.MapMode = "FlatFace"
        pts = [V(0, 0, 0), V(100, 0, 0), V(100, 60, 0), V(0, 60, 0)]
        for a, b in zip(pts, pts[1:] + pts[:1]):
            sketch.addGeometry(Part.LineSegment(a, b))
        for i in range(4):
            sketch.addConstraint(Sketcher.Constraint("Coincident", i, 2, (i + 1) % 4, 1))
        sketch.addConstraint(Sketcher.Constraint("Horizontal", 0))
        sketch.addConstraint(Sketcher.Constraint("Horizontal", 2))
        sketch.addConstraint(Sketcher.Constraint("Vertical", 1))
        sketch.addConstraint(Sketcher.Constraint("Vertical", 3))
        sketch.addConstraint(Sketcher.Constraint("Coincident", 0, 1, -1, 1))
        width = sketch.addConstraint(Sketcher.Constraint("DistanceX", 0, 1, 0, 2, 100))
        sketch.addConstraint(Sketcher.Constraint("DistanceY", 1, 1, 1, 2, 60))
        pad = body.newObject("PartDesign::Pad", "Pad")
        pad.Profile, pad.Length = sketch, 20
        doc.commitTransaction()
        doc.recompute()
        settle()
        vertical = [i for i, e in enumerate(pad.Shape.Edges, 1)
                    if abs(e.BoundBox.ZLength - 20) < 1e-7 and e.BoundBox.XLength < 1e-7 and e.BoundBox.YLength < 1e-7]
        fillet = doc.getObject(run("CAD.FILLET", base="Pad", edges=vertical, radius=mm(5),
                                   name="Fillet").created[0].identifier)
        top = [i for i, e in enumerate(fillet.Shape.Edges, 1)
               if abs(e.BoundBox.ZMin - 20) < 1e-7 and abs(e.BoundBox.ZMax - 20) < 1e-7
               and type(e.Curve).__name__ == "Line" and e.Length > 50]
        chamfer = doc.getObject(run("CAD.CHAMFER", base=fillet.Name, edges=top[:1], distance=mm(1),
                                    name="Chamfer").created[0].identifier)
        check("the fixture builds (%s)" % (in_error(doc),), not in_error(doc) and chamfer is not None)
        undo0 = doc.UndoCount

        # the sketcher route: edit, type the dimension, Close
        gdoc.setEdit(sketch.Name)
        settle()
        doc.openTransaction("Modify sketch constraints")
        sketch.setDatum(width, FoamApp.Units.Quantity("110 mm"))
        doc.commitTransaction()
        settle(0.5)
        gdoc.resetEdit()
        settle(4.0)
        check("after Close no feature is in error (%s)" % (in_error(doc),), not in_error(doc))
        check("after Close the body follows 110 (x %.3f)" % chamfer.Shape.BoundBox.XLength,
              abs(chamfer.Shape.BoundBox.XLength - 110) < 1e-6)

        FoamGui.runCommand("Std_Undo")
        settle(4.0)
        check("after Undo no feature is in error (%s)" % (in_error(doc),), not in_error(doc))
        check("after Undo the view shows a solid (%s)" % (shown_solids(doc),), bool(shown_solids(doc)))
        check("after Undo the body is back at 100 (x %.3f)" % chamfer.Shape.BoundBox.XLength,
              abs(chamfer.Shape.BoundBox.XLength - 100) < 1e-6)
        check("the edit was one undo step (%d -> %d)" % (undo0, doc.UndoCount), doc.UndoCount == undo0)
        FoamGui.runCommand("Std_Undo")  # the step before it (the Chamfer), as the replay's second Ctrl+Z
        settle(4.0)
        check("after a second Undo no 'Invalid edge link' (%s)" % (in_error(doc),), not in_error(doc))
        check("after a second Undo the view is not empty (%s)" % (shown_solids(doc),), bool(shown_solids(doc)))
    finally:
        try:
            gdoc.resetEdit()
        except Exception:  # noqa: BLE001 - not in edit
            pass
        FoamApp.closeDocument(doc.Name)
    print("R506/R759 SKETCH EDIT, FILLET, UNDO: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "p27aa_r506_sketch_fillet_undo_gui_check"):
    sys.exit(main())
