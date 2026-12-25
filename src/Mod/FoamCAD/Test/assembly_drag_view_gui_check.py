# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: PLAN-021 A5-05, drag a component with the mouse.

The Drag card opens with "Drag in the view" on. A left drag in the 3D view moves a ghost only (the
component and the undo stack stay put, no facade call runs while the mouse moves); the release commits
one CAD.ASSEMBLY.DRAG and the card stays open. Esc in the view drops a drag in progress. One Ctrl+Z
undoes the dragged move, also while it is still being worked out (PLAN-038 F-35-1).
"""
from job_wait import wait_idle as _idle  # noqa: E402 - 2D.2: let routed commands finish before reading
from job_wait import resolve as _settled  # noqa: E402
from job_wait import in_front  # noqa: E402
import sys
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtGui, QtTest, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui.commands import invoke
    from Gui import commands_assembly_review as review
    from foamcad.facade import Quantity

    passed = failed = 0
    Q = QtCore.Qt

    def check(label, condition, detail=""):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, ("  (%s)" % detail) if detail else ""), flush=True)

    def run(operation, **params):
        result = _settled(invoke(operation, **params))
        if result is None or not result.succeeded:
            raise RuntimeError(operation + ": " + getattr(result, "message", "no result"))
        return result

    def pump(ms=60):
        end = QtCore.QDateTime.currentMSecsSinceEpoch() + ms
        while QtCore.QDateTime.currentMSecsSinceEpoch() < end:
            app.processEvents()
            QtCore.QThread.msleep(5)

    def wait(cond, timeout=8000):
        end = QtCore.QDateTime.currentMSecsSinceEpoch() + timeout
        while QtCore.QDateTime.currentMSecsSinceEpoch() < end:
            app.processEvents()
            if cond():
                return True
            QtCore.QThread.msleep(10)
        return bool(cond())

    def card():
        return next((d for d in window.findChildren(QtWidgets.QDialog)
                     if d.objectName() == "FoamCADAssemblyDragCard" and d.isVisible()), None)

    def send(kind, point, button, buttons):
        local = QtCore.QPointF(*point)
        event = QtGui.QMouseEvent(kind, local, QtCore.QPointF(viewport.mapToGlobal(QtCore.QPoint(*point))),
                                  button, buttons, Q.NoModifier)
        QtWidgets.QApplication.sendEvent(viewport, event)

    def undo_key():
        """Ctrl+Z to the view. Qt runs a shortcut in the active window only, and another program may be in front."""
        ready = in_front(window, 60.0)
        if app.activeWindow() is not window:
            window.activateWindow()  # the card is a window of its own
        view.graphicsView().setFocus(Q.MouseFocusReason)
        ready = ready and wait(lambda: app.focusWidget() is view.graphicsView() and app.activeWindow() is window)
        print("    Ctrl+Z: ready %s, focus %s, active window %s, undo %s" % (
            ready, type(app.focusWidget()).__name__, type(app.activeWindow()).__name__, doc.UndoNames[:2]), flush=True)
        check("the 3D view has the keyboard", ready)
        QtTest.QTest.keyClick(app.focusWidget() or window, Q.Key_Z, Q.ControlModifier)

    def drag_path(start, stop, steps=8):
        send(QtCore.QEvent.MouseButtonPress, start, Q.LeftButton, Q.LeftButton)
        for i in range(1, steps + 1):
            send(QtCore.QEvent.MouseMove, (start[0] + (stop[0] - start[0]) * i // steps,
                                           start[1] + (stop[1] - start[1]) * i // steps), Q.NoButton, Q.LeftButton)
            pump(20)

    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
    window = FoamGui.getMainWindow()
    app = QtWidgets.QApplication.instance()
    doc = FoamApp.newDocument("A5Drag")
    calls = []
    real_invoke, real_execute = review.invoke, review._execute
    try:
        FoamApp.setActiveDocument(doc.Name)
        boxes = [run("CAD.PRIMITIVE.CREATE", kind="box", name=n, length=mm(10), width=mm(10), height=mm(10))
                 .created[0].identifier for n in ("PartA", "PartB")]
        asm = run("CAD.ASSEMBLY.CREATE", name="Asm").created[0].identifier
        la = run("CAD.ASSEMBLY.INSERT", assembly=asm, source=boxes[0], name="LA").created[0].identifier
        lb = run("CAD.ASSEMBLY.INSERT", assembly=asm, source=boxes[1], name="LB").created[0].identifier
        run("CAD.ASSEMBLY.PLACE", target=lb, position=[mm(40), mm(0), mm(0)])
        run("CAD.ASSEMBLY.GROUND", assembly=asm, target=la)
        _idle()
        view = FoamGui.activeDocument().activeView()
        view.viewTop()
        view.fitAll()
        viewport = view.graphicsView().viewport()
        link_b = doc.getObject(lb)
        FoamGui.Selection.clearSelection()
        FoamGui.Selection.addSelection(doc.Name, lb)
        from Gui import options_host as _od1
        _od1.launched(True)  # OD-1: as started by a double click, to go on
        FoamGui.runCommand("FoamCAD_AssemblyDrag")
        wait(lambda: card() is not None)
        dialog = card()
        check("Drag opens a non-modal card", dialog is not None and app.activeModalWidget() is None)
        toggle = dialog.findChild(QtWidgets.QPushButton, "FoamCADDragInView")
        status = dialog.findChild(QtWidgets.QLabel, "FoamCADDragStatus")
        check("A5-05: 'Drag in the view' is on by default", toggle is not None and toggle.isChecked())
        drag = dialog._foamcad_view_drag

        review.invoke = lambda *a, **k: (calls.append(("dry", a[0])), real_invoke(*a, **k))[1]
        review._execute = lambda *a, **k: (calls.append(("commit", a[0])), real_execute(*a, **k))[1]
        before = FoamApp.Vector(link_b.Placement.Base)
        undo = doc.UndoCount
        centre = QtCore.QPoint(viewport.width() // 2, viewport.height() // 2)
        start, stop = (centre.x(), centre.y()), (centre.x() + 80, centre.y())
        drag_path(start, stop)
        check("while the mouse moves only a ghost moves", drag.press is not None and drag.press[2] is not None
              and drag.overlay._node is not None, status.text())
        check("nothing commits or runs a facade call during the move",
              link_b.Placement.Base.isEqual(before, 1e-9) and doc.UndoCount == undo and not calls,
              "calls=%r undo %d->%d" % (calls, undo, doc.UndoCount))
        send(QtCore.QEvent.MouseButtonRelease, stop, Q.LeftButton, Q.NoButton)
        wait(lambda: "Drag again" in status.text() or "Cannot" in status.text())
        _idle()
        pump(100)
        moved = link_b.Placement.Base.sub(before)
        check("the release commits the move", moved.Length > 1e-3, "moved %s; %s" % (tuple(moved), status.text()))
        check("one undo step for the drag", doc.UndoCount == undo + 1, "%d -> %d" % (undo, doc.UndoCount))
        check("exactly one facade call, the commit on release", calls == [("commit", "CAD.ASSEMBLY.DRAG")],
              repr(calls))
        check("the ghost is gone and the card stays open", drag.overlay._node is None and card() is dialog)

        after = FoamApp.Vector(link_b.Placement.Base)
        drag_path(start, (centre.x(), centre.y() + 60))
        QtTest.QTest.keyClick(viewport, Q.Key_Escape)
        send(QtCore.QEvent.MouseButtonRelease, (centre.x(), centre.y() + 60), Q.LeftButton, Q.NoButton)
        pump(300)
        check("Esc drops a drag in progress", link_b.Placement.Base.isEqual(after, 1e-9)
              and doc.UndoCount == undo + 1 and drag.overlay._node is None, status.text())

        in_front(window, 60.0)
        steps = list(doc.UndoNames)
        drag_path(stop, start)
        send(QtCore.QEvent.MouseButtonRelease, start, Q.LeftButton, Q.NoButton)
        check("a second drag is being worked out", "Moving by" in status.text(), status.text())
        undo_key()
        _idle()
        pump(300)
        check("Ctrl+Z before it lands takes that drag back, and no step before it",
              link_b.Placement.Base.isEqual(after, 1e-6) and doc.UndoNames == steps,
              "%s %s; %s" % (link_b.Placement.Base, doc.UndoNames[:2], status.text()))

        review.invoke, review._execute = real_invoke, real_execute
        dialog.reject()
        wait(lambda: card() is None)
        undo_key()
        _idle()
        pump(200)
        check("one Ctrl+Z undoes the dragged move", link_b.Placement.Base.isEqual(before, 1e-6),
              str(link_b.Placement.Base))
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        review.invoke, review._execute = real_invoke, real_execute
        dialog = card()
        if dialog is not None:
            dialog.reject()
        if FoamApp.getDocument(doc.Name):
            FoamApp.closeDocument(doc.Name)
    print("A5 DRAG VIEW GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "assembly_drag_view_gui_check"):
    sys.exit(main())
