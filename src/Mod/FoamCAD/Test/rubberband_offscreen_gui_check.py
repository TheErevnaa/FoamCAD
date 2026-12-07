# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: BUG-901 / BUG-365. A picture saved through
FreeCAD's Coin offscreen renderer (a throwaway GL context) must not break the next
rubber-band tool (Box Zoom -> setRenderType(Image) -> grabFramebuffer).

The View/SavePicture preference is forced to the OLD renderer ("CoinOffscreenRenderer",
what the guard used to avoid) so the C++ path itself is exercised.
"""
from job_wait import resolve as _settled  # noqa: E402 - 2D.2: a routed command's result, once it ended
import sys
import tempfile
import time
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtGui, QtWidgets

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

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()

    def settle(seconds=0.5):
        end = time.time() + seconds
        while time.time() < end:
            app.processEvents()
            time.sleep(0.02)

    dialogs = []

    def watch():
        modal = QtWidgets.QApplication.activeModalWidget()
        if modal is not None and isinstance(modal, QtWidgets.QMessageBox):
            dialogs.append((modal.windowTitle(), modal.text()))
            modal.close()

    watcher = QtCore.QTimer(window)
    watcher.timeout.connect(watch)
    watcher.start(50)

    prefs = FoamApp.ParamGet("User parameter:BaseApp/Preferences/View")
    saved = prefs.GetString("SavePicture")
    prefs.SetString("SavePicture", "CoinOffscreenRenderer")
    doc = FoamApp.newDocument("RubberBand901")
    try:
        FoamApp.setActiveDocument(doc.Name)
        FoamGui.setActiveDocument(doc.Name)
        _settled(invoke("CAD.PRIMITIVE.CREATE", kind="box", name="B", length=Quantity(40.0, "mm"),
               width=Quantity(40.0, "mm"), height=Quantity(40.0, "mm"),
               position=(Quantity(0.0, "mm"),) * 3))
        FoamGui.SendMsgToActiveView("ViewFit")
        settle()
        view = FoamGui.ActiveDocument.ActiveView
        vp = view.graphicsView().viewport()

        def camera():
            cam = view.getCameraNode()
            return tuple(cam.position.getValue().getValue()) + (
                cam.height.getValue() if hasattr(cam, "height") else cam.heightAngle.getValue(),)

        def send(kind, pos, buttons):
            ev = QtGui.QMouseEvent(kind, QtCore.QPointF(pos), QtCore.QPointF(vp.mapToGlobal(pos)),
                                   (QtCore.Qt.NoButton if kind == QtCore.QEvent.MouseMove
                                    else QtCore.Qt.LeftButton),
                                   buttons, QtCore.Qt.NoModifier)
            QtWidgets.QApplication.sendEvent(vp, ev)

        out = Path(tempfile.gettempdir()) / "foamcad_rb901.png"
        for cycle in range(1, 4):
            view.saveImage(str(out), 480, 320, "Current")
            settle(0.3)
            check("cycle %d: picture saved by the offscreen renderer (%s)" % (cycle, prefs.GetString("SavePicture")),
                  out.exists() and out.stat().st_size > 0)
            dialogs.clear()
            before = camera()
            FoamGui.runCommand("Std_ViewBoxZoom")
            settle(0.3)
            check("cycle %d: Box Zoom raises no exception box (%s)" % (cycle, dialogs), not dialogs)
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
            check("cycle %d: the rubber band zoomed and left no stuck band (%s)" % (cycle, dialogs),
                  camera() != before and not dialogs)
            FoamGui.SendMsgToActiveView("ViewFit")
            settle(0.3)
    finally:
        prefs.SetString("SavePicture", saved)
        watcher.stop()
        FoamApp.closeDocument(doc.Name)
    print("rubberband_offscreen_gui_check: %d pass / %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "rubberband_offscreen_gui_check"):
    sys.exit(main())
