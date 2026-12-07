# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: BUG-2448, a view pick with no field armed (SpaceClaim behaviour).

A form opened on an existing selection arms no pick field. A real mouse click through the view then:

* fills the first empty pick field whose filter takes what was clicked (Symmetry Cut's "Plane from face",
  face only): the field shows the face, no undo step, the same form stays open on the same target;
* when no empty field takes it (an edge clicked into the face-only field) changes nothing and the status
  names what the tool expects;
* with a field armed, the armed field takes the pick (Pull's "Up to", armed with its pick button);
* on Pull, whose Up to box is an optional reference (``takes_unarmed_pick=False``), an unarmed click on
  another face still re-targets: Pull is open on the new face and Up to stays empty.

Prints ``[PASS]``/``[FAIL]`` lines and a final summary; exits 1 on any failure.

    python Distribution/gui_evidence.py --skip-build-check --script Test/unarmed_pick_gui_check.py
"""
import sys
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtTest, QtWidgets

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from Gui import options_host, toolmode
    from Gui.commands import invoke, session
    from Gui.history_observer import install as install_history
    from foamcad.facade import Quantity

    window = FoamGui.getMainWindow()
    app = QtWidgets.QApplication.instance()
    Q = QtCore.Qt
    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    def settle(ms=60):
        end = time.time() + ms / 1000.0
        while time.time() < end:
            app.processEvents()
            time.sleep(0.005)

    def dock():
        found = options_host._find()
        return found if found is not None and found.isVisible() else None

    def canvas_widget():
        for widget in window.findChildren(QtWidgets.QWidget):
            if widget.isVisible() and widget.inherits("QOpenGLWidget"):
                parent = widget.parentWidget()
                while parent is not None and not parent.inherits("Gui::View3DInventorViewer"):
                    parent = parent.parentWidget()
                if parent is not None:
                    return widget
        return None

    def screen_point(view, canvas, point):
        x, y = view.getPointOnScreen(point)
        ratio = canvas.devicePixelRatioF()
        return QtCore.QPoint(int(x / ratio), int((view.getSize()[1] - y - 1) / ratio))

    def face_index(body, test):
        return next(i for i, f in enumerate(body.Shape.Faces, 1) if test(f.normalAt(0, 0)))

    def click_at(canvas, view, point):
        at = screen_point(view, canvas, point)
        QtTest.QTest.mouseMove(canvas, at)
        settle(150)
        QtTest.QTest.mouseClick(canvas, Q.LeftButton, Q.NoModifier, at)
        settle(1200)  # the form polls the selection

    def finished(value, ms=30000):
        """A scheduled invoke returns a pending Receipt (2D.2): wait for it here (a check, not product code)."""
        from Gui.commands import pending, receipt_result
        end = time.time() + ms / 1000.0
        while pending(value) and time.time() < end:
            settle(50)
        return receipt_result(value) if hasattr(value, "add_done_callback") else value

    def snapshot():
        snap = options_host.lifecycle_snapshot()
        return snap.get("target", ""), snap.get("status", ""), snap.get("tool_id", "")

    def close_form():
        form = options_host._find()
        if form is not None and hasattr(form, "_foamcad_close"):
            form._foamcad_close()
        try:
            toolmode.disarm("unarmed pick check")
        except Exception:  # noqa: BLE001
            pass
        settle(300)

    def fixture(name):
        doc = FoamApp.newDocument(name)
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        view = FoamGui.activeDocument().activeView()
        view.viewAxonometric()
        session(doc)
        install_history().reconcile(doc, "unarmed pick check")
        mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
        body = doc.getObject(finished(invoke("CAD.PRIMITIVE.CREATE", kind="box", length=mm(20), width=mm(20),
                                             height=mm(20))).created[0].identifier)
        view.fitAll()
        settle(700)
        return doc, view, body, canvas_widget()

    def run_case(name, case):
        doc = None
        try:
            doc, view, body, canvas = fixture("unarmed_%s" % name)
            case(doc, view, body, canvas)
        except Exception:  # noqa: BLE001 - a raise is a failed case, not a stopped run
            traceback.print_exc()
            check("%s completes without exception" % name, False)
        finally:
            close_form()
            FoamGui.Selection.clearSelection()
            if doc is not None:
                try:
                    FoamApp.closeDocument(doc.Name)
                except Exception:  # noqa: BLE001
                    pass
            settle(200)

    # ------------------------------------------------------------ Symmetry Cut: fill and refuse
    def symmetry_cut(doc, view, body, canvas):
        options_host.save_options("Symmetry Cut", {})
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, body.Name, "")
        settle(150)
        FoamGui.runCommand("FoamCAD_SymmetryCut", 0)
        settle(1500)
        form = dock()
        if form is None or "plane_from" not in getattr(form, "_foamcad_fields", {}):
            check("Symmetry Cut opens its card on the selected body", False)
            return
        box = form._foamcad_fields["plane_from"][0]
        undo0 = doc.UndoCount
        target0, _status, _tool = snapshot()
        check("Symmetry Cut opens with Plane from face empty and not armed (%r)" % box.text(),
              box.text() == "" and not form._foamcad_fields["plane_from"][1]._foamcad_pick.isChecked())

        top = face_index(body, lambda n: n.z > 0.9)
        edge = next(e for e in body.Shape.Edges
                    if abs(e.CenterOfMass.z - body.Shape.BoundBox.ZMax) < 1e-6
                    and abs(e.CenterOfMass.x - body.Shape.BoundBox.XMax) < 1e-6)

        click_at(canvas, view, edge.CenterOfMass)  # an edge, where only a face is taken
        target, status, _tool = snapshot()
        check("edge click: the face-only field stays empty (%r)" % box.text(), box.text() == "")
        check("edge click: the status names what is expected (%r)" % status,
              "a face for Plane from face" in status)
        check("edge click: nothing committed (undo +%d), same form open (%s), target unchanged (%r)"
              % (doc.UndoCount - undo0, dock() is form, target),
              doc.UndoCount == undo0 and dock() is form and target == target0)

        click_at(canvas, view, body.Shape.Faces[top - 1].CenterOfMass)  # a face, no field armed
        target, status, _tool = snapshot()
        expected = "%s.Face%d" % (body.Name, top)
        check("face click: the empty field shows the face (%r, expected %r)" % (box.text(), expected),
              expected in box.text())
        check("face click: nothing committed (undo +%d)" % (doc.UndoCount - undo0), doc.UndoCount == undo0)
        check("face click: the same form is still open (%s) on the same target (%r)" % (dock() is form, target),
              dock() is form and target == target0)
        selected = [(e.ObjectName, tuple(e.SubElementNames)) for e in FoamGui.Selection.getSelectionEx()]
        check("face click: the view selection is the tool's target again (%r)" % selected,
              [name for name, _subs in selected] == [body.Name] and not any(any(subs) for _n, subs in selected))

    # ------------------------------------------------------------ Pull: armed field wins; unarmed re-targets
    def open_pull(doc, body):
        options_host.save_options("Pull", {})
        top = face_index(body, lambda n: n.z > 0.9)
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, body.Name, "Face%d" % top)
        settle(150)
        FoamGui.runCommand("FoamCAD_Pull")
        settle(1500)
        form = dock()
        return form if form is not None and "up_to" in getattr(form, "_foamcad_fields", {}) else None

    def pull_armed(doc, view, body, canvas):
        form = open_pull(doc, body)
        if form is None:
            check("Pull opens its form on the top face", False)
            return
        undo0 = doc.UndoCount
        target0, _status, _tool = snapshot()
        box, tools = form._foamcad_fields["up_to"]
        QtTest.QTest.mouseClick(tools._foamcad_pick, Q.LeftButton)  # arm Up to
        settle(300)
        check("Pull: the Up to pick button arms the field", tools._foamcad_pick.isChecked())
        side = face_index(body, lambda n: n.x > 0.9)
        click_at(canvas, view, body.Shape.Faces[side - 1].CenterOfMass)
        target, _status, _tool = snapshot()
        expected = "%s.Face%d" % (body.Name, side)
        check("armed: Up to takes the clicked face (%r, expected %r)" % (box.text(), expected),
              expected in box.text())
        check("armed: nothing committed (undo +%d), same form (%s), target unchanged (%r)"
              % (doc.UndoCount - undo0, dock() is form, target),
              doc.UndoCount == undo0 and dock() is form and target == target0)

    def pull_retarget(doc, view, body, canvas):
        form = open_pull(doc, body)
        if form is None:
            check("Pull opens its form on the top face", False)
            return
        undo0 = doc.UndoCount
        target0, _status, _tool = snapshot()
        side = face_index(body, lambda n: n.x > 0.9)
        click_at(canvas, view, body.Shape.Faces[side - 1].CenterOfMass)  # no field armed, nothing typed
        settle(800)
        target, status, tool = snapshot()
        now = dock()
        up_to = now._foamcad_fields["up_to"][0].text() if now is not None and "up_to" in now._foamcad_fields else None
        check("unarmed on Pull: still re-targets (tool %r, target %r -> %r)" % (tool, target0, target),
              now is not None and tool == "Pull" and target != target0 and ("Face%d" % side) in target)
        check("unarmed on Pull: Up to stays empty (%r)" % up_to, up_to == "")
        check("unarmed on Pull: nothing committed (undo +%d, status %r)" % (doc.UndoCount - undo0, status),
              doc.UndoCount == undo0)

    for name, case in (("symmetry_cut", symmetry_cut), ("pull_armed", pull_armed),
                       ("pull_retarget", pull_retarget)):
        run_case(name, case)
    print("UNARMED PICK GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "unarmed_pick_gui_check"):
    sys.exit(main())
