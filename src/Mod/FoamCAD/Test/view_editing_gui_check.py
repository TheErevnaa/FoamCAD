# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: Box Zoom, Paste, Cut and the viewport
"Show all" (BUG-347, BUG-349, BUG-350, BUG-352).

Every step uses the real control: the ribbon QToolButtons are clicked, the
rubber band is dragged with mouse events sent to the 3D viewport, and the
clipboard is filled through QClipboard the way another program would.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import sys
import tempfile
import time
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtGui, QtWidgets

    src = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(src))
    from Gui.commands import invoke
    from foamcad.facade import Quantity
    try:
        from Gui import ribbon, toolmode
    except ImportError:  # pragma: no cover - flat module path
        import ribbon  # type: ignore[no-redef]
        import toolmode  # type: ignore[no-redef]
    from Gui.gestures import display_actions

    passed = failed = 0

    def check(label, condition):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    def settle(seconds=0.8):  # > the ribbon's 350 ms state timer
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    # Any modal "Exception" box (Command::invoke shows one for a C++ exception)
    # is recorded and closed so the session cannot hang on it.
    dialogs = []

    def watch_dialogs():
        modal = QtWidgets.QApplication.activeModalWidget()
        if modal is not None and isinstance(modal, QtWidgets.QMessageBox):
            dialogs.append((modal.windowTitle(), modal.text()))
            modal.close()

    watcher = QtCore.QTimer(window)
    watcher.timeout.connect(watch_dialogs)
    watcher.start(50)

    def button(command):
        found = window.findChild(QtWidgets.QToolButton, "FoamCADRibbon_" + command)
        return found

    def click(command):
        found = button(command)
        if found is not None and found.isEnabled():
            found.click()
        settle()
        return found is not None and found.isEnabled()

    def refresh():
        ribbon._refresh_button_actions()
        settle(0.5)

    def select(*objects):
        FoamGui.Selection.clearSelection()
        for obj in objects:
            FoamGui.Selection.addSelection(obj)
        settle()

    mm = lambda v: Quantity(float(v), "mm")  # noqa: E731

    def box(name, size, at=(0, 0, 0)):
        return doc.getObject(_settled(invoke("CAD.PRIMITIVE.CREATE", kind="box", name=name, length=mm(size),
                                    width=mm(size), height=mm(size),
                                    position=tuple(mm(v) for v in at))).created[0].identifier)

    def viewport():
        return FoamGui.ActiveDocument.ActiveView.graphicsView().viewport()

    def send(kind, pos, buttons):
        vp = viewport()
        ev = QtGui.QMouseEvent(kind, QtCore.QPointF(pos), QtCore.QPointF(vp.mapToGlobal(pos)),
                               (QtCore.Qt.NoButton if kind == QtCore.QEvent.MouseMove
                                else QtCore.Qt.LeftButton),
                               buttons, QtCore.Qt.NoModifier)
        QtWidgets.QApplication.sendEvent(vp, ev)
        app.processEvents()

    def camera():
        view = FoamGui.ActiveDocument.ActiveView
        cam = view.getCameraNode()
        state = [tuple(cam.position.getValue().getValue())]
        for field in ("heightAngle", "height"):
            if hasattr(cam, field):
                state.append(getattr(cam, field).getValue())
        return state

    clipboard = QtGui.QGuiApplication.clipboard()
    doc = FoamApp.newDocument("ViewEditingGUI")
    try:
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        toolmode.install_tool_mode()
        tabs = window.findChild(QtWidgets.QTabWidget, "FoamCADRibbonTabs")
        body = box("EditBox", 40)
        FoamGui.SendMsgToActiveView("ViewFit")
        settle()

        # -- BUG-347: Box Zoom ---------------------------------------------------
        for index in range(tabs.count()):
            if tabs.tabText(index) == "Display":
                tabs.setCurrentIndex(index)
        settle()
        FoamGui.Selection.clearSelection()
        # A screenshot or a document thumbnail came first: FoamCAD's default
        # offscreen renderer was what made the next rubber-band tool raise.
        FoamGui.ActiveDocument.ActiveView.saveImage(
            str(Path(tempfile.gettempdir()) / "foamcad_view_editing.png"), 480, 320, "Current")
        settle(0.3)
        method = FoamApp.ParamGet("User parameter:BaseApp/Preferences/View").GetString("SavePicture")
        check("the seeded screenshot renderer is the viewer-context one (%r)" % method,
              method == "FramebufferObject")
        before = camera()
        dialogs.clear()
        FoamGui.runCommand("Std_ViewBoxZoom")  # the command itself
        settle(0.3)
        check("Std_ViewBoxZoom raises no Exception box (%s)" % dialogs, not dialogs)
        vp = viewport()
        w, h = vp.width(), vp.height()
        a = QtCore.QPoint(int(w * 0.35), int(h * 0.35))
        b = QtCore.QPoint(int(w * 0.65), int(h * 0.65))
        send(QtCore.QEvent.MouseMove, a, QtCore.Qt.NoButton)
        send(QtCore.QEvent.MouseButtonPress, a, QtCore.Qt.LeftButton)
        for k in range(1, 7):
            step = QtCore.QPoint(a.x() + (b.x() - a.x()) * k // 6, a.y() + (b.y() - a.y()) * k // 6)
            send(QtCore.QEvent.MouseMove, step, QtCore.Qt.LeftButton)
            time.sleep(0.03)
        send(QtCore.QEvent.MouseButtonRelease, b, QtCore.Qt.NoButton)
        settle(0.6)
        after = camera()
        check("the rubber-band drag changed the camera (%s -> %s)" % (before, after), after != before)
        check("no Exception box after the drag (%s)" % dialogs, not dialogs)
        # the real ribbon button, then Esc cancels
        dialogs.clear()
        clicked = click("Std_ViewBoxZoom")
        check("the ribbon Box Zoom button is there and enabled", clicked)
        check("ribbon Box Zoom raises no Exception box (%s)" % dialogs, not dialogs)
        mid = camera()
        for kind in (QtCore.QEvent.KeyPress, QtCore.QEvent.KeyRelease):
            QtWidgets.QApplication.sendEvent(
                vp, QtGui.QKeyEvent(kind, QtCore.Qt.Key_Escape, QtCore.Qt.NoModifier))
        settle(0.3)
        check("Esc cancels Box Zoom without moving the camera", camera() == mid and not dialogs)

        # -- BUG-350: viewport right-click Show all -------------------------------
        rows = dict((label, command) for label, command in display_actions(False))
        check("viewport menu 'Show all' runs FoamCAD_ShowAll (%s)" % rows.get("Show all"),
              rows.get("Show all") == "FoamCAD_ShowAll")

        # -- BUG-349: Paste only acts on a FoamCAD clipboard ---------------
        image = QtGui.QImage(8, 8, QtGui.QImage.Format_RGB32)
        image.fill(QtGui.QColor("red"))
        clipboard.setImage(image)
        select()
        refresh()
        paste = FoamGui.Command.get("Std_Paste")
        before_names = {o.Name for o in doc.Objects}
        check("Paste is disabled with only a system-clipboard image on it", not paste.isActive())
        pb = button("Std_Paste") or button("FoamCAD_Paste")
        check("the ribbon Paste button is disabled for that image",
              pb is not None and not pb.isEnabled())
        if pb is not None and pb.isEnabled():
            pb.click()
            settle()
        check("no ImagePlane was pasted (%s)"
              % sorted({o.Name for o in doc.Objects} - before_names),
              {o.Name for o in doc.Objects} == before_names)

        # -- BUG-352: Cut = copy + delete, one undo step ---------------------------
        select(body)
        refresh()
        cb = button("FoamCAD_CutToClipboard") or button("Std_Cut")
        check("Cut is enabled with a body selected", cb is not None and cb.isEnabled())
        doc.clearUndos()
        undo0 = doc.UndoCount
        if cb is not None and cb.isEnabled():
            cb.click()
        settle()
        name = body.Name if False else "EditBox"
        check("Cut removed the body", doc.getObject(name) is None)
        check("Cut was one undo step (%d -> %d)" % (undo0, doc.UndoCount),
              doc.UndoCount == undo0 + 1)
        mime = clipboard.mimeData()
        check("Cut put the body on the clipboard",
              mime is not None and mime.hasFormat("application/x-documentobject"))
        select()
        refresh()
        check("Paste is enabled for the cut body", paste.isActive())
        pb = button("Std_Paste") or button("FoamCAD_Paste")
        count = len(doc.Objects)
        if pb is not None and pb.isEnabled():
            pb.click()
        settle()
        check("Paste brought the cut body back (%d -> %d objects)" % (count, len(doc.Objects)),
              len(doc.Objects) > count)
    except Exception:
        traceback.print_exc()
        check("GUI fixture completes without exception", False)
    finally:
        watcher.stop()
        if FoamApp.getDocument(doc.Name):
            FoamApp.closeDocument(doc.Name)
    print("VIEW EDITING GUI: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "view_editing_gui_check"):
    sys.exit(main())
