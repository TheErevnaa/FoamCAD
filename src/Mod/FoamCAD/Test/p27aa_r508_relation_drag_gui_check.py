# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane AA, BUG-3625 (R508): a tree drag out of a Symmetry group leaves no empty group.

The stock tree moves an object natively (one "Move object" step), so CAD.GROUP.ASSIGN's detach / dissolve never ran
and the emptied Symmetry group stayed in the tree. The history observer's RelationDragGuard now replays such a move
as CAD.GROUP.ASSIGN. This check makes the move as Tree.cpp does for a drop on the document root (an
App::AutoTransaction "Move object" around the group view provider's dragObject), then checks the group is gone, the
moved body is independent and the move is one undo step. On 1cdc81ad5e the group stays.

Run: python Distribution/gui_evidence.py --script Test/p27aa_r508_relation_drag_gui_check.py
"""
from job_wait import resolve as _settled  # noqa: E402
import sys
import time
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtWidgets

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from Gui.commands import invoke
    from foamcad.cad.relation_group import group_of, relation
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

    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
    doc = FoamApp.newDocument("P27AA_R508")
    FoamGui.setActiveDocument(doc.Name)
    try:
        run("CAD.PRIMITIVE.CREATE", kind="box", name="Box", length=mm(10), width=mm(10), height=mm(10))
        doc.getObject("Box").Placement.Base = FoamApp.Vector(20, 0, 0)
        mirror = doc.getObject(run("CAD.MIRROR", base="Box", plane="YZ", name="Mirror").created[0].identifier)
        group = group_of(mirror)
        check("the mirror sits in a Symmetry group (%s)" % (getattr(group, "Name", None),),
              group is not None and relation(group) == "mirror")
        if group is None:
            return 1
        group_name, undo0 = group.Name, doc.UndoCount

        # the tree's drop on the document root (Tree.cpp: AutoTransaction "Move object", then vpp->dragObject)
        doc.openTransaction("Move object")
        group.ViewObject.dragObject(mirror)
        doc.commitTransaction()
        settle(3.0)
        left = doc.getObject(group_name)
        check("no Symmetry group is left (%s)" % ([o.Name for o in getattr(left, "Group", [])] if left else None,),
              left is None)
        check("the mirror is at the top level", mirror.getParentGroup() is None)
        check("the mirror is independent (group %s)" % (getattr(group_of(mirror), "Name", None),),
              group_of(mirror) is None and group_of(doc.getObject("Box")) is None)
        check("no feature is in error", not [o.Name for o in doc.Objects if "Invalid" in o.State])
        check("the move is one undo step (%d -> %d, %s)" % (undo0, doc.UndoCount, list(doc.UndoNames)[:2]),
              doc.UndoCount == undo0 + 1)
        FoamGui.runCommand("Std_Undo")
        settle(2.0)
        back = doc.getObject(group_name)
        check("Undo puts the group back with both members",
              back is not None and {o.Name for o in back.Group} >= {"Box", mirror.Name})
    finally:
        FoamApp.closeDocument(doc.Name)
    print("R508 RELATION DRAG: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "p27aa_r508_relation_drag_gui_check"):
    sys.exit(main())
