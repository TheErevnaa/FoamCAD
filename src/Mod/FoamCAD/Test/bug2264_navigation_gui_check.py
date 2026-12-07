# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2264: the 3D view must never stay in rotate after its buttons are up, and the wheel must zoom.

Run through Distribution/gui_evidence.py. Events are sent to the real GL canvas with explicit
button state, so a "lost" release (one the busy filter of an agent request swallows) can be
staged exactly. The agent request's busy period is reproduced with the same progress indicator
agent_session._hold_sequencer starts. After each scenario, mouse moves with no button held must
not turn the camera, and a wheel step must zoom.
"""
import os
import sys
import traceback
from pathlib import Path


def main():
    import FoamApp
    import FoamGui
    from PySide6 import QtCore, QtGui, QtTest

    here = Path(__file__).resolve().parent
    sys.path.insert(0, str(here))
    sys.path.insert(0, str(here.parent))
    from viewport_fixture import Counter, Fixture
    from Gui import gestures, statusbar, toolmode

    counts = Counter("BUG-2264 NAVIGATION GUI")
    ck = counts.check
    fx = Fixture("bug2264")
    Q = QtCore.Qt
    L, R, M, NONE = Q.LeftButton, Q.RightButton, Q.MiddleButton, Q.NoButton
    canvas, view, app = fx.canvas, fx.view, fx.app
    menus, popups = [], []
    orig_menu = gestures.show_viewport_context_menu
    try:
        gestures.install_gestures()
        statusbar.install_statusbar()
        toolmode.install_tool_mode()
        view.setNavigationType("Gui::CADNavigationStyle")
        fx.settle(10)
        ck("canvas found", canvas is not None)
        w, h = canvas.width(), canvas.height()
        p0 = QtCore.QPoint(int(w * 0.30), int(h * 0.70))

        def kill_popup():
            pop = app.activePopupWidget()
            if pop is not None:
                popups.append(1)
                pop.close()
        killer = QtCore.QTimer(fx.window)
        killer.setInterval(50)
        killer.timeout.connect(kill_popup)
        killer.start()
        gestures.show_viewport_context_menu = lambda *a, **k: menus.append(a)

        def send(kind, button, buttons, pos):
            ev = QtGui.QMouseEvent(kind, QtCore.QPointF(pos), QtCore.QPointF(canvas.mapToGlobal(pos)),
                                   button, buttons, Q.NoModifier)
            app.sendEvent(canvas, ev)
            fx.settle(2)

        held = [NONE]

        def press(b):
            held[0] = held[0] | b
            send(QtCore.QEvent.MouseButtonPress, b, held[0], p0)

        def release(b):
            held[0] = held[0] & ~b
            send(QtCore.QEvent.MouseButtonRelease, b, held[0], p0 + QtCore.QPoint(60, 40))

        def moves(buttons=None, n=8, dx=60, dy=40):
            for i in range(1, n + 1):
                send(QtCore.QEvent.MouseMove, NONE, held[0] if buttons is None else buttons,
                     p0 + QtCore.QPoint(dx * i // n, dy * i // n))
                QtTest.QTest.qWait(15)

        def orientation():
            return view.getCameraOrientation().Q

        def turn(q0):
            return max(abs(a - b) for a, b in zip(q0, orientation()))

        def turned(q0):
            return turn(q0) > 1e-3

        def spread():
            a = view.getPointOnScreen(FoamApp.Vector(0, 0, 0))
            b = view.getPointOnScreen(FoamApp.Vector(20, 20, 20))
            return ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5

        def wheel_zooms():
            s0 = spread()
            centre = QtCore.QPointF(w / 2, h / 2)
            ev = QtGui.QWheelEvent(centre, QtCore.QPointF(canvas.mapToGlobal(centre.toPoint())),
                                   QtCore.QPoint(0, 0), QtCore.QPoint(0, 120), held[0], Q.NoModifier,
                                   Q.NoScrollPhase, False)
            # A real wheel reaches the GL surface first (where the application filters see it),
            # and climbs to the viewer, where Quarter hands it to Coin. A sent event does not
            # climb (the scroll area gives it to its scroll bar), so it is sent to both.
            app.sendEvent(canvas, ev)
            ev = QtGui.QWheelEvent(centre, QtCore.QPointF(canvas.mapToGlobal(centre.toPoint())),
                                   QtCore.QPoint(0, 0), QtCore.QPoint(0, 120), held[0], Q.NoModifier,
                                   Q.NoScrollPhase, False)
            app.sendEvent(canvas.parentWidget(), ev)
            fx.settle(10)
            QtTest.QTest.qWait(150)
            return abs(spread() - s0) > 0.01 * max(s0, 1)

        def reset():
            # a fresh style object, so one scenario's stuck state cannot leak into the next
            held[0] = NONE
            view.setNavigationType("Gui::BlenderNavigationStyle")
            view.setNavigationType("Gui::CADNavigationStyle")
            nav = getattr(gestures._FILTER[0], "nav", None)
            if nav is not None:
                nav.reset()  # the new style holds no buttons, so nothing is owed to it
            view.setAnimationEnabled(False)
            view.viewAxonometric()
            view.fitAll()
            fx.settle(20)
            menus.clear()
            popups.clear()

        def idle_ok(label):
            q0 = orientation()
            moves(NONE, dx=-70, dy=50)  # not back along the drag, which would undo a stuck turn
            ck(label + ": moves with no button do not orbit", not turned(q0), "turn %.4f" % turn(q0))
            ck(label + ": the wheel zooms", wheel_zooms())

        def busy():
            indicator = FoamApp.Base.ProgressIndicator()
            indicator.start("BUG-2264 agent request", 0)
            fx.settle(5)
            return indicator

        class Spy(QtCore.QObject):
            """What reaches the canvas after every application filter (the busy filter included)."""
            log = []

            def eventFilter(self, obj, event):  # noqa: N802 - Qt API
                if event.type() in (QtCore.QEvent.MouseButtonPress, QtCore.QEvent.MouseButtonRelease):
                    kind = "press" if event.type() == QtCore.QEvent.MouseButtonPress else "release"
                    self.log.append("%s:%d" % (kind, event.button().value))
                return False
        spy = Spy(canvas)
        canvas.installEventFilter(spy)

        # 0. precondition: the busy period really is the agent request's busy filter
        ind = busy()
        try:
            Spy.log.clear()
            press(L); release(L)
            ck("busy filter active: a lone left click does not reach the view", Spy.log == [], Spy.log)
            Spy.log.clear()
            press(M); press(R); release(M); release(R)
            print("busy, middle first, reached the view:", Spy.log, flush=True)
            ck("busy filter swallows the right release after the middle one (the BUG-2264 loss)",
               "release:%d" % R.value not in Spy.log[:4], Spy.log)
        finally:
            ind.stop()
        fx.settle(10)

        # 1. plain CAD rotate (regression): orbits while held, ends on release
        reset()
        q0 = orientation()
        press(M); press(R); moves()
        ck("middle+right drag orbits", turned(q0))
        release(R); release(M)
        idle_ok("plain rotate")
        ck("plain rotate opens no menu", not menus and not popups, (menus, popups))

        # 2. agent request busy, middle released first: the right release is swallowed
        reset()
        ind = busy()
        try:
            press(M); press(R); moves(); release(M); release(R)
        finally:
            ind.stop()
        fx.settle(10)
        idle_ok("busy, middle released first")
        ck("busy rotate opens no menu", not menus and not popups, (menus, popups))

        # 3. agent request starts mid-drag (left+middle): both releases are swallowed
        reset()
        press(M); press(L); moves()
        ind = busy()
        try:
            release(L); release(M)
        finally:
            ind.stop()
        fx.settle(10)
        idle_ok("busy began during a left+middle rotate")

        # 4. agent request starts mid-drag (middle+right)
        reset()
        press(M); press(R); moves()
        ind = busy()
        try:
            release(R); release(M)
        finally:
            ind.stop()
        fx.settle(10)
        idle_ok("busy began during a middle+right rotate")
        ck("... and opens no menu", not menus and not popups, (menus, popups))

        # 5. releases lost outside the view (popup, hidden view): the next move shows the buttons up
        reset()
        press(M); press(R); moves()
        held[0] = NONE  # released somewhere the view never saw
        idle_ok("releases lost elsewhere")

        # 6. Esc ends a drag while the buttons are still held
        reset()
        q0 = orientation()
        press(M); press(R); moves()
        ck("Esc scenario: the drag orbits first", turned(q0))
        QtTest.QTest.keyClick(canvas, Q.Key_Escape)
        fx.settle(5)
        q0 = orientation()
        moves(dx=-70, dy=50)
        ck("after Esc, moving with the buttons still held does not orbit", not turned(q0), "turn %.4f" % turn(q0))
        release(R); release(M)
        fx.settle(10)
        QtTest.QTest.qWait(200)
        ck("the real releases after Esc open no menu", not menus and not popups, (menus, popups))
        idle_ok("after Esc")

        # 7. Esc with the focus outside the view still ends the drag
        reset()
        press(M); press(R); moves()
        fx.window.statusBar().setFocus()
        QtTest.QTest.keyClick(fx.window.statusBar(), Q.Key_Escape)
        fx.settle(5)
        q0 = orientation()
        moves(dx=-70, dy=50)
        ck("Esc with focus outside the view ends the drag", not turned(q0), "turn %.4f" % turn(q0))
        release(R); release(M)
        idle_ok("after Esc outside the view")

        # 8. wheel in tool modes and after they exit
        reset()
        fx.clear()
        toolmode.arm("FoamCAD_Pull")
        fx.settle(20)
        ck("Pull tool armed", toolmode.armed() is not None)
        ck("wheel zooms while a tool is armed", wheel_zooms())
        canvas.setFocus()
        QtTest.QTest.keyClick(canvas, Q.Key_Escape)
        fx.settle(20)
        ck("Esc disarms the tool", toolmode.armed() is None)
        idle_ok("after the armed tool exits")

        reset()
        face = fx.faces_of("Box")[0]
        fx.select("Box.Face%d" % face)
        FoamGui.runCommand("FoamCAD_Pull")
        fx.settle(40)
        QtTest.QTest.qWait(300)
        ck("wheel zooms with the Pull handle open", wheel_zooms())
        q0 = orientation()
        press(M); press(R); moves()
        ck("rotate works with the Pull handle open", turned(q0))
        release(M); release(R)
        idle_ok("rotate with the Pull handle open")
        canvas.setFocus()
        QtTest.QTest.keyClick(canvas, Q.Key_Escape)
        fx.settle(20)
        QtTest.QTest.keyClick(canvas, Q.Key_Escape)
        fx.settle(20)
        idle_ok("after the Pull tool exits")

        # 9. a plain right click still opens FoamCAD's menu (regression)
        reset()
        fx.clear()
        press(R)
        held[0] = NONE
        send(QtCore.QEvent.MouseButtonRelease, R, NONE, p0)  # a still click: release where it pressed
        fx.settle(10)
        QtTest.QTest.qWait(200)
        ck("a plain right click still opens FoamCAD's menu", len(menus) == 1, len(menus))
        killer.stop()
    except Exception:
        traceback.print_exc()
        ck("check ran without an exception", False)
    finally:
        gestures.show_viewport_context_menu = orig_menu
        try:
            toolmode.disarm("check")
        except Exception:  # noqa: BLE001
            pass
        fx.close()
    return counts.finish()


if __name__ in ("__main__", "bug2264_navigation_gui_check"):
    sys.exit(main())
