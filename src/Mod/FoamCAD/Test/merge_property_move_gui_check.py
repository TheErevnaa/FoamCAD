# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: a merged Body moved outside the facade moves as one.

The property editor (and Std_Transform) set a Body's Placement inside an
ordinary document transaction, not through the facade. The native-edit
observer carries the merged tool Bodies along in that same transaction, so
the result moves as one and one undo puts both back.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import sys
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui.commands import invoke
    from foamcad.facade import Quantity

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    def close(a, b):
        return abs(a - b) < 1e-6

    def mm(v):
        return Quantity(float(v), "mm")

    doc = FoamApp.newDocument("MergePropertyMove")
    try:
        FoamApp.setActiveDocument(doc.Name)
        app = QtWidgets.QApplication.instance()
        names = []
        for x in (0, 10):
            r = _settled(invoke("CAD.PRIMITIVE.CREATE", kind="box", length=mm(20), width=mm(20),
                       height=mm(20), position=(mm(x), mm(0), mm(0))))
            names.append(r.created[0].identifier)
        r = _settled(invoke("CAD.BODY.MERGE", base=names[0], tools=[names[1]]))
        merge = next(doc.getObject(e.identifier) for e in r.created
                     if doc.getObject(e.identifier).TypeId == "PartDesign::Boolean")
        body = merge.getParentGeoFeatureGroup()
        tool = merge.Group[0].LinkedObject
        box = body.Shape.BoundBox
        check("merge: one Body x 0..30", r.succeeded and close(box.XMin, 0) and close(box.XMax, 30))

        # What the property editor does: one transaction, a direct Placement write.
        doc.openTransaction("Edit Placement")
        body.Placement = FoamApp.Placement(FoamApp.Vector(50, 0, 0), FoamApp.Rotation())
        doc.commitTransaction()
        doc.recompute()
        for _ in range(10):
            app.processEvents()
        box, tbox = body.Shape.BoundBox, tool.Shape.BoundBox
        check("property-editor move: merged result moves as one, x %.3f..%.3f == 50..80"
              % (box.XMin, box.XMax), close(box.XMin, 50) and close(box.XMax, 80)
              and close(body.Shape.Volume, 30 * 20 * 20))
        check("the hidden tool Body followed at once, x %.3f..%.3f == 60..80"
              % (tbox.XMin, tbox.XMax), close(tbox.XMin, 60) and close(tbox.XMax, 80))

        doc.undo()
        doc.recompute()
        for _ in range(10):
            app.processEvents()
        box, tbox = body.Shape.BoundBox, tool.Shape.BoundBox
        check("one undo puts base and tool back, x %.3f..%.3f / tool %.3f"
              % (box.XMin, box.XMax, tbox.XMin), close(box.XMin, 0) and close(box.XMax, 30)
              and close(tbox.XMin, 10))
        doc.redo()
        doc.recompute()
        box, tbox = body.Shape.BoundBox, tool.Shape.BoundBox
        check("redo moves both again, x %.3f..%.3f / tool %.3f"
              % (box.XMin, box.XMax, tbox.XMin), close(box.XMin, 50) and close(box.XMax, 80)
              and close(tbox.XMin, 60))

        # A facade move afterwards must not carry the tool twice.
        r = _settled(invoke("CAD.ASSEMBLY.PLACE", target=body.Name, frame="World",
                   position=(mm(100), mm(0), mm(0))))
        box, tbox = body.Shape.BoundBox, tool.Shape.BoundBox
        check("a facade move after it still moves as one, x %.3f..%.3f / tool %.3f"
              % (box.XMin, box.XMax, tbox.XMin), r.succeeded and close(box.XMin, 100)
              and close(box.XMax, 130) and close(tbox.XMin, 110))
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        if FoamApp.getDocument(doc.Name):
            FoamApp.closeDocument(doc.Name)
    print("MERGE PROPERTY MOVE GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "merge_property_move_gui_check"):
    sys.exit(main())
