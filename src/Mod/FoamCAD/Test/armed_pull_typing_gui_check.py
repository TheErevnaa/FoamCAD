# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: BUG-1410, typing into an armed Pull.

Ribbon Pull with nothing selected arms the tool; a real click on a face opens
its form. Each typed digit previews, and a preview clears and restores the
selection around its private document. The armed tool took the restore for a
new pick and rebuilt the form under the typing: "6" was lost and "65" became
50. Real QTest input throughout: ribbon click, canvas click, keystrokes.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import sys
import time
import traceback
from pathlib import Path

# gui_evidence: w4_h9_foreground's Alt tap is a real key press (BUG-3234: the typing needs FoamCAD in front)
GUI_EVIDENCE_REAL_KEYS = True


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtTest, QtWidgets

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from Gui.commands import invoke, session
    from Gui.history_observer import install as install_history
    from foamcad.facade import Quantity
    import w4_h9_foreground as foreground  # BUG-3234: another session's window may hold the activation

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    window = FoamGui.getMainWindow()
    app = QtWidgets.QApplication.instance()
    Q = QtCore.Qt

    def settle(ms=60):
        end = time.time() + ms / 1000.0
        while time.time() < end:
            app.processEvents()
            time.sleep(0.005)

    def dock():
        return window.findChild(QtWidgets.QDockWidget, "FoamCADOptions")

    def canvas_widget():
        for widget in window.findChildren(QtWidgets.QWidget):
            if widget.isVisible() and widget.inherits("QOpenGLWidget"):
                parent = widget.parentWidget()
                while parent is not None and not parent.inherits("Gui::View3DInventorViewer"):
                    parent = parent.parentWidget()
                if parent is not None:
                    return widget
        return None

    doc = FoamApp.newDocument("armed_pull_typing")
    try:
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        view = FoamGui.activeDocument().activeView()
        view.viewAxonometric()
        session(doc)
        install_history().reconcile(doc, "armed pull typing")
        mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
        name = _settled(invoke("CAD.PRIMITIVE.CREATE", kind="box", length=mm(20), width=mm(20),
                      height=mm(20))).created[0].identifier
        body = doc.getObject(name)
        view.fitAll()
        settle(800)
        canvas = canvas_widget()
        top = next(i for i, f in enumerate(body.Shape.Faces, 1) if f.normalAt(0, 0).z > 0.9)
        cx, cy = view.getPointOnScreen(body.Shape.Faces[top - 1].CenterOfMass)
        ratio = canvas.devicePixelRatioF()
        point = QtCore.QPoint(int(cx / ratio), int((view.getSize()[1] - cy - 1) / ratio))
        button = next(w for w in window.findChildren(QtWidgets.QToolButton, "FoamCADRibbon_FoamCAD_Pull")
                      if w.isVisible())

        in_front, front_state = foreground.bring_to_front(window)
        print("diag foreground: %s %s" % (in_front, front_state), flush=True)
        FoamGui.Selection.clearSelection()
        settle(200)
        QtTest.QTest.mouseClick(button, Q.LeftButton)
        settle(300)
        QtTest.QTest.mouseMove(canvas, point)
        settle(200)
        QtTest.QTest.mouseClick(canvas, Q.LeftButton, Q.NoModifier, point)
        settle(1500)
        form = dock()
        check("armed Pull opens its form on the face pick",
              form is not None and form.isVisible() and "distance" in form._foamcad_fields)
        field = form._foamcad_fields["distance"][0]
        editor = field.lineEdit()
        QtTest.QTest.mouseClick(editor, Q.LeftButton, Q.NoModifier, editor.rect().center())
        settle(200)
        QtTest.QTest.keyClick(editor, Q.Key_A, Q.ControlModifier)
        settle(200)
        QtTest.QTest.keyClicks(editor, "6")
        settle(600)
        check("the form survives the first digit's preview (same dock, same field)",
              dock() is form and form._foamcad_fields["distance"][0] is field)
        check("the first digit is kept (value %r)" % field.value(), abs(field.value() - 6.0) < 1e-9)
        QtTest.QTest.keyClicks(editor, "5")
        settle(600)
        check("two digits type 65 (value %r)" % field.value(), abs(field.value() - 65.0) < 1e-9)
        # BUG-3234: with another session's window active Qt reports no application focus widget; the window's own
        # focus widget is where the keys go once it is active again (the field must not have lost it to the view)
        focus = QtWidgets.QApplication.focusWidget() or field.window().focusWidget()
        if focus not in (field, editor) and QtWidgets.QApplication.activeWindow() is None:
            # another session's window took the activation during the typing (1 run in 6): bring FoamCAD back and
            # read the focus where the next key goes; a field that lost it to the window or the view still fails
            in_front, front_state = foreground.bring_to_front(window)
            settle(300)
            print("diag focus before reactivation %s; foreground again: %s %s"
                  % (type(focus).__name__, in_front, front_state), flush=True)
            focus = QtWidgets.QApplication.focusWidget() or field.window().focusWidget()
        check("the distance field still has focus (%s, active window %r)" % (
            type(focus).__name__, getattr(QtWidgets.QApplication.activeWindow(), "objectName", lambda: None)()),
            focus in (field, editor))
        before = doc.UndoCount
        height = body.Shape.BoundBox.ZLength
        QtTest.QTest.keyClick(editor, Q.Key_Return)
        settle(1500)
        check("Enter commits one undo step (%d -> %d)" % (before, doc.UndoCount),
              doc.UndoCount == before + 1)
        result = max((o for o in doc.Objects if hasattr(o, "Shape") and o.Shape.Solids),
                     key=lambda o: o.Shape.BoundBox.ZLength)
        check("the committed body is 65 mm taller (%.3f -> %.3f)"
              % (height, result.Shape.BoundBox.ZLength),
              abs(result.Shape.BoundBox.ZLength - height - 65.0) < 1e-6)
    except Exception:
        traceback.print_exc()
        check("GUI check completes without exception", False)
    finally:
        form = dock()
        if form is not None and form.isVisible() and hasattr(form, "_foamcad_close"):
            form._foamcad_close()
        try:
            FoamApp.closeDocument(doc.Name)
        except Exception:  # noqa: BLE001
            pass
    print("ARMED PULL TYPING GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "armed_pull_typing_gui_check"):
    sys.exit(main())
