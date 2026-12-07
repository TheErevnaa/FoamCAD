# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W4 H-6 (BUG-1803): Fix Feature is one undoable step, driven from the GUI.

Fixture: a Body with a box and a 4 mm fillet on its four vertical edges (facade). The fillet is broken by the
facade (CAD.FEATURE.EDIT radius 30, its own undo step). Fix Feature is run through the ribbon action; the Fix
dialog is answered with typed keys (choose the Radius parameter, type 4). Then the ribbon Undo must bring the
broken radius 30 back (fillet Invalid), the ribbon Redo radius 4 and the same volume.
Run: bash Plan/artifacts/plan015-W4-20261024/run.sh H-6 gui Test/w4_h6_fixfeature_gui_check.py h6_fix
"""
import os
import tempfile
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import FoamApp
import FoamGui
from PySide6 import QtCore, QtTest, QtWidgets

import w4_n9_22_lib as L
from w4_n9_22_lib import Invalid, Q, close, mm, record, run_step, wait, wait_for
from pathlib import Path

L.OUT = Path(os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-w4_h6_fixfeature_gui_check"))
GUI = "GUI real input (ribbon Fix Feature action, dialog answered with typed keys, ribbon Undo/Redo clicks)"


def radius_of(obj):
    r = obj.Radius
    return float(r.Value if hasattr(r, "Value") else r)


def main():
    doc = L.new_doc("H6Fix")
    body = doc.addObject("PartDesign::Body", "Body")
    box = body.newObject("PartDesign::AdditiveBox", "Box")
    box.Length, box.Width, box.Height = 60, 40, 6
    doc.recompute()
    edges = [i for i, e in enumerate(body.Shape.Edges, 1)
             if abs(e.BoundBox.ZLength - 6) < 1e-6 and e.BoundBox.XLength < 1e-6 and e.BoundBox.YLength < 1e-6]
    r = _settled(L.invoke("CAD.FILLET", base=body.Name, edges=edges, radius=mm(4), name="CornerFillet"))
    if not r.succeeded:
        raise Invalid("fixture fillet failed: %s" % r.message)
    fil = [o for o in doc.Objects if o.TypeId == "PartDesign::Fillet"][-1]
    good = body.Shape.Volume
    ctx = {}

    def brk():
        # the facade refuses to leave a Body feature in error, so the break is a document edit made inside its own
        # transaction (a user's undoable edit), which is what makes "Undo returns the broken radius" well defined
        doc.openTransaction("break fillet")
        fil.Radius = 30.0
        doc.recompute()
        doc.commitTransaction()
        r = None
        wait(300)
        state = list(fil.State)
        ctx["broken"] = radius_of(fil)
        record("H1 fillet broken by the facade", "headless facade (setup)", "radius 30 and Invalid/Error",
               close(radius_of(fil), 30.0) and any(s in ("Invalid", "Error") for s in state),
               "radius %.3f state %s message %r" % (radius_of(fil), state, getattr(r, "message", "")))

    run_step("H1", brk)

    def fix():
        L.select(doc, fil.Name)
        answered = {}

        def responder():
            dialog = L.app.activeModalWidget()
            if dialog is None:
                QtCore.QTimer.singleShot(80, responder)
                return
            spin = dialog.findChild(QtWidgets.QDoubleSpinBox)
            combo = dialog.findChild(QtWidgets.QComboBox)
            if spin is not None:
                answered["spin"] = True
                edit = spin.lineEdit()
                QtTest.QTest.keyClick(edit, Q.Key_A, Q.ControlModifier)
                QtTest.QTest.keyClicks(edit, "4")
                QtTest.QTest.keyClick(edit, Q.Key_Return)
            elif combo is not None:
                items = [combo.itemText(i) for i in range(combo.count())]
                answered["items"] = items
                idx = next((i for i, t in enumerate(items) if t.startswith("Radius")), None)
                if idx is None:
                    answered["no_radius"] = True
                    QtTest.QTest.keyClick(combo, Q.Key_Escape)
                    return
                combo.setCurrentIndex(idx)
                QtTest.QTest.keyClick(combo, Q.Key_Return)
                QtCore.QTimer.singleShot(150, responder)

        QtCore.QTimer.singleShot(200, responder)
        undo = doc.UndoCount
        route = L.trigger_action("FoamCAD_FixFeature")
        wait(1500)
        ctx["fix_steps"] = doc.UndoCount - undo
        record("H2 Fix Feature repairs the radius", GUI + "; " + route,
               "Radius parameter offered, radius 4, volume %.3f, Valid, one undo step" % good,
               close(radius_of(fil), 4.0) and close(body.Shape.Volume, good, 1e-6) and ctx["fix_steps"] == 1
               and "Invalid" not in fil.State,
               "radius %.3f volume %.6f undo steps %d state %s dialog %s" % (
                   radius_of(fil), body.Shape.Volume, ctx["fix_steps"], list(fil.State), answered))

    run_step("H2", fix)

    def undo_redo():
        QtTest.QTest.mouseClick(L.ribbon_button("Std_Undo"), Q.LeftButton)
        wait(700)
        r1, st1 = radius_of(fil), list(fil.State)
        QtTest.QTest.mouseClick(L.ribbon_button("Std_Redo"), Q.LeftButton)
        wait(700)
        r2, v2 = radius_of(fil), body.Shape.Volume
        record("H3 ribbon Undo then Redo of the Fix Feature step", GUI,
               "undo returns radius 30 (Invalid); redo returns radius 4 and the same volume",
               close(r1, 30.0) and any(s in ("Invalid", "Error") for s in st1) and close(r2, 4.0)
               and close(v2, good, 1e-6),
               "radius -> %.3f (state %s) -> %.3f, volume %.6f" % (r1, st1, r2, v2))

    run_step("H3", undo_redo)
    L.finish("w4_h6_fixfeature")


main()
