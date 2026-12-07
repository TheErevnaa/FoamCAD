# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2166: the 3D view can be orbited while a long recompute runs; other input stays blocked.

Run through Distribution/gui_evidence.py. A recompute of slow boolean cuts runs on the GUI thread
through the agent request path (agent_session._run_envelope), as an MCP request does, with the
user preference CanAbortRecompute off (it is on this machine). A timer posts a middle-button drag and a left click to the view.
The timer only fires if the recompute keeps processing events (SequencerBar::keepAlive, fed by
Part's OCCT progress hook), the drag must reach the viewer and turn the camera, and the left click
must be swallowed by the busy filter (ProgressBar::eventFilter).
"""
import time

import FoamApp
import FoamGui
import Part
from PySide6 import QtCore, QtGui, QtWidgets

passed = failed = 0


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


def plate(holes, pitch=10):
    base = Part.makeBox(holes * pitch + 40, holes * pitch + 40, 20)
    tools = [Part.makeCylinder(2, 40, FoamApp.Vector(20 + pitch * i, 20 + pitch * j, -10))
             for i in range(holes) for j in range(holes)]
    return base, Part.makeCompound(tools)


class Counter(QtCore.QObject):
    """Counts the mouse presses that reach the viewport, by button."""

    def __init__(self):
        super().__init__()
        self.presses = {"middle": 0, "left": 0}
        self.drag = {"moves": 0, "releases": 0}

    def eventFilter(self, obj, event):
        if event.type() == QtCore.QEvent.MouseMove and event.buttons() & QtCore.Qt.MiddleButton:
            self.drag["moves"] += 1
        if event.type() == QtCore.QEvent.MouseButtonRelease and event.button() == QtCore.Qt.MiddleButton:
            self.drag["releases"] += 1
        if event.type() == QtCore.QEvent.MouseButtonPress:
            if event.button() == QtCore.Qt.MiddleButton:
                self.presses["middle"] += 1
            elif event.button() == QtCore.Qt.LeftButton:
                self.presses["left"] += 1
        return False


def mouse(kind, widget, pos, button, buttons):
    local = QtCore.QPointF(pos)
    glob = QtCore.QPointF(widget.mapToGlobal(pos))
    return QtGui.QMouseEvent(kind, local, glob, button, buttons, QtCore.Qt.NoModifier)


def canvas_widget():
    window = FoamGui.getMainWindow()
    for widget in window.findChildren(QtWidgets.QWidget):
        if widget.isVisible() and widget.inherits("QOpenGLWidget"):
            parent = widget.parentWidget()
            while parent is not None and not parent.inherits("Gui::View3DInventorViewer"):
                parent = parent.parentWidget()
            if parent is not None:
                return widget
    return None


def main():
    doc = FoamApp.newDocument("BusyNav")
    FoamGui.ActiveDocument.ActiveView.viewIsometric()
    try:
        for k in range(2):
            base, tools = plate(40)
            b = doc.addObject("Part::Feature", "Base%d" % k)
            b.Shape = base
            t = doc.addObject("Part::Feature", "Tools%d" % k)
            t.Shape = tools
            cut = doc.addObject("Part::Cut", "Cut%d" % k)
            cut.Base, cut.Tool = b, t
        view = FoamGui.ActiveDocument.ActiveView
        view.fitAll()
        widget = canvas_widget()
        QtWidgets.QApplication.processEvents()
        center = QtCore.QPoint(widget.width() // 2, widget.height() // 2)
        counter = Counter()
        widget.installEventFilter(counter)

        script = ([("press", QtCore.Qt.MiddleButton)]
                  + [("move", QtCore.Qt.MiddleButton)] * 8
                  + [("release", QtCore.Qt.MiddleButton), ("press", QtCore.Qt.LeftButton),
                     ("release", QtCore.Qt.LeftButton)])
        state = {"step": 0, "ticks_busy": 0, "gaps": [], "last": None, "x": 0, "busy_turn": 0.0}
        for _ in range(50):  # let fitAll and the first draw settle before the reference
            QtWidgets.QApplication.processEvents()
            time.sleep(0.01)

        # Control: the same synthetic drag while idle must reach the view and turn the camera.
        idle_before = view.getCameraOrientation().Q
        pos = QtCore.QPoint(center)
        send = QtWidgets.QApplication.sendEvent
        send(widget, mouse(QtCore.QEvent.MouseButtonPress, widget, pos, QtCore.Qt.MiddleButton, QtCore.Qt.MiddleButton))
        for _ in range(8):
            QtWidgets.QApplication.processEvents()
            pos += QtCore.QPoint(20, 0)
            send(widget, mouse(QtCore.QEvent.MouseMove, widget, pos, QtCore.Qt.NoButton, QtCore.Qt.MiddleButton))
        send(widget, mouse(QtCore.QEvent.MouseButtonRelease, widget, pos, QtCore.Qt.MiddleButton, QtCore.Qt.NoButton))
        for _ in range(20):
            QtWidgets.QApplication.processEvents()
        idle_turn = max(abs(a - b) for a, b in zip(idle_before, view.getCameraOrientation().Q))
        check("control: an idle middle drag reaches the view (%s)" % counter.presses, counter.presses["middle"] == 1)
        check("control: an idle middle drag turns the camera (%.4f)" % idle_turn, idle_turn > 1e-3)
        counter.presses.update(middle=0, left=0)
        counter.drag.update(moves=0, releases=0)
        before = view.getCameraOrientation().Q

        def tick():
            if not doc.Recomputing:
                return
            now = time.perf_counter()
            if state["last"] is not None:
                state["gaps"].append(now - state["last"])
            state["last"] = now
            state["ticks_busy"] += 1
            state["busy_turn"] = max(state["busy_turn"], max(
                abs(a - b) for a, b in zip(before, view.getCameraOrientation().Q)))
            if state["step"] >= len(script):
                return
            action, button = script[state["step"]]
            state["step"] += 1
            pos = center + QtCore.QPoint(state["x"], 0)
            if action == "press":
                held = button
                kind = QtCore.QEvent.MouseButtonPress
            elif action == "move":
                state["x"] += 20
                pos = center + QtCore.QPoint(state["x"], 0)
                held, button, kind = QtCore.Qt.MiddleButton, QtCore.Qt.NoButton, QtCore.QEvent.MouseMove
            else:
                held, kind = QtCore.Qt.NoButton, QtCore.QEvent.MouseButtonRelease
            QtWidgets.QApplication.sendEvent(widget, mouse(kind, widget, pos, button, held))

        timer = QtCore.QTimer()
        timer.setInterval(40)
        timer.timeout.connect(tick)
        timer.start()
        from Gui.agent_session import _run_envelope
        import threading
        prefs = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Document")
        could_abort = prefs.GetBool("CanAbortRecompute", True)
        prefs.SetBool("CanAbortRecompute", False)
        envelope = {"callback": doc.recompute, "done": threading.Event(), "lock": threading.Lock()}
        began = time.perf_counter()
        try:
            _run_envelope(envelope)
        finally:
            prefs.SetBool("CanAbortRecompute", could_abort)
        took = time.perf_counter() - began
        check("the agent request raised nothing (%r)" % envelope.get("error"), "error" not in envelope)
        timer.stop()
        widget.removeEventFilter(counter)
        for _ in range(20):
            QtWidgets.QApplication.processEvents()
        after = view.getCameraOrientation().Q
        turned = max(abs(a - b) for a, b in zip(before, after))
        worst = max(state["gaps"]) if state["gaps"] else float("inf")
        print("BUSYNAV recompute %.2f s, %d timer ticks while busy, worst gap %.3f s, steps sent %d, "
              "presses reaching the view %s %s, camera change %.4f (largest while busy %.4f)"
              % (took, state["ticks_busy"], worst, state["step"], counter.presses, counter.drag, turned, state["busy_turn"]), flush=True)
        check("the recompute is long enough to matter (%.1f s >= 2 s)" % took, took >= 2.0)
        check("all cuts are valid", all(doc.getObject("Cut%d" % k).Shape.isValid() for k in range(2)))
        check("events are processed during the recompute (%d ticks)" % state["ticks_busy"],
              state["ticks_busy"] >= len(script))
        # Refine and per-feature bookkeeping still run 0.4-0.6 s without progress (KNOWN_ISSUES);
        # before BUG-2166 the longest pause here was 11-12 s.
        check("the longest pause in event processing is under 1 s (%.3f s)" % worst, worst < 1.0)
        check("the middle-button drag reaches the 3D view", counter.presses["middle"] >= 1)
        check("the drag turns the camera (%.4f)" % turned, turned > 1e-3)
        check("a left click during the recompute is blocked", counter.presses["left"] == 0)
    finally:
        FoamApp.closeDocument(doc.Name)
    print("BUSY NAVIGATION GUI: %d pass, %d fail" % (passed, failed), flush=True)
    if failed:
        raise RuntimeError("busy navigation GUI check failed")


main()
