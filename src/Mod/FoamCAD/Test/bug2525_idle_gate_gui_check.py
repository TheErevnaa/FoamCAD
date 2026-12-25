# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run in Distribution/gui_evidence.py: BUG-2525, idle polling timers sleep and wake on activity.

The idle gate (Gui/idle_gate.py) stops the managed polling timers once the window has been idle for IDLE_AFTER_S and
nothing is pending. It switches off Coin's realTime sensor when nothing is connected to realTime. The first activity
starts everything again. This check drives it through the live GUI:
- after idling, the status bar, ribbon, layout and restore timers sleep, and realTime stops ticking;
- a selection change, a mouse move over the 3D view and a new object each wake them, and they sleep again;
- the ribbon still follows a selection made while it slept;
- an engine connected to realTime keeps realTime running through idle, and the sensor sleeps again once it is gone;
- while a console command runs, the console's output flusher is not put to sleep.
"""
import time


def main():
    import FoamApp
    import FoamGui
    from pivy import coin
    from PySide6 import QtCore, QtGui, QtWidgets

    passed = failed = 0

    def check(label, condition, detail=""):
        nonlocal passed, failed
        passed += int(bool(condition))
        failed += int(not condition)
        print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- %s" % (detail,)) if detail and not condition
                            else ""), flush=True)
        return bool(condition)

    def idle(seconds):
        loop = QtCore.QEventLoop()
        QtCore.QTimer.singleShot(int(seconds * 1000), loop.quit)
        loop.exec()

    app = QtWidgets.QApplication.instance()
    window = FoamGui.getMainWindow()
    FoamGui.activateWorkbench("FoamCADModel")
    doc = FoamApp.newDocument("Gate2525")
    box = doc.addObject("Part::Box", "Box")
    doc.recompute()
    idle(1.0)

    gate = getattr(app, "_foamcad_idle_gate", None)
    if not check("the application has an idle gate", bool(gate), repr(gate)):
        print("BUG-2525 GATE: %d pass, %d fail" % (passed, failed), flush=True)
        return 1
    from Gui import idle_gate, ribbon

    def named(name):
        found = window.findChild(QtCore.QTimer, name)
        return found

    status = named("FoamCADStatusRefresh")
    sync = named("FoamCADRibbonWorkbenchSync")
    layout = getattr(window, "_foamcad_layout_context", None)
    managed = {"status bar": status, "ribbon sync": sync, "layout": layout}
    for label, timer in managed.items():
        check("%s timer is under the gate" % label, timer is not None and id(timer) in gate.entries)
    console = window.findChild(QtWidgets.QWidget, "Python console")
    flushers = [t for t in (console.findChildren(QtCore.QTimer) if console is not None else [])
                if id(t) in gate.entries]
    check("the console's output flusher is under the gate", len(flushers) == 1, len(flushers))

    real_time = coin.SoDB.getGlobalField("realTime")

    def real_time_ticks(seconds=0.6):
        before = real_time.getValue().getValue()
        idle(seconds)
        return real_time.getValue().getValue() != before

    def asleep_all():
        return all(timer is not None and gate.sleeping(timer) and not timer.isActive() for timer in managed.values())

    def wait_asleep(limit=8.0):
        end = time.monotonic() + limit
        while time.monotonic() < end:
            idle(0.25)
            if asleep_all():
                return True
        return False

    check("after idling the managed timers sleep", wait_asleep(),
          {k: (t.isActive(), gate.sleeping(t)) for k, t in managed.items() if t is not None})
    check("realTime stops ticking while idle with nothing connected", not real_time_ticks())

    # selection change made while everything sleeps: wakes, and the ribbon follows it
    generation = gate.generation
    FoamGui.Selection.clearSelection()
    FoamGui.Selection.addSelection(doc.Name, box.Name)
    check("a selection change is activity", gate.generation > generation)
    check("it starts the sleeping timers", bool(managed) and all(t.isActive() for t in managed.values()))
    check("and realTime runs again", real_time_ticks(0.3))
    seen = []
    original = ribbon._sync_active_tab

    def spy(tabs, *args, **kwargs):
        seen.append(time.monotonic())
        return original(tabs, *args, **kwargs)

    ribbon._sync_active_tab = spy
    try:
        idle(1.0)
    finally:
        ribbon._sync_active_tab = original
    check("the ribbon syncs after a selection made while it slept", bool(seen))
    check("the timers sleep again", wait_asleep())

    # a mouse move over the 3D view
    view = FoamGui.activeDocument().activeView()
    widget = None
    try:
        widget = view.graphicsView().viewport()
    except Exception:  # noqa: BLE001 - not a 3D view wrapper with graphicsView
        widget = window.centralWidget()
    point = QtCore.QPointF(widget.width() / 2, widget.height() / 2)
    move = QtGui.QMouseEvent(QtCore.QEvent.Type.MouseMove, point, widget.mapToGlobal(point), QtCore.Qt.NoButton,
                             QtCore.Qt.NoButton, QtCore.Qt.NoModifier)
    QtWidgets.QApplication.sendEvent(widget, move)
    check("a mouse move over the 3D view starts them", bool(managed) and all(t.isActive() for t in managed.values()))
    check("the timers sleep again after the move", wait_asleep())

    # a document change made while asleep (an agent or a script)
    doc.addObject("Part::Sphere", "Sphere")
    doc.recompute()
    check("a new object starts them", all(t.isActive() for t in managed.values()))
    check("the timers sleep again after the change", wait_asleep())

    # an animation connected to realTime keeps it running
    FoamGui.Selection.clearSelection()  # activity: realTime is on again
    engine = coin.SoElapsedTime()
    engine.ref()
    wait_asleep()
    check("with an engine connected to realTime the sensor does not sleep",
          not any(s[2] for s in gate.sleepers) and real_time_ticks())
    engine.unref()
    del engine
    FoamGui.Selection.addSelection(doc.Name, box.Name)  # activity, then idle again with nothing connected
    wait_asleep()
    check("once the engine is gone the sensor sleeps again", any(s[2] for s in gate.sleepers) and not real_time_ticks())

    # a console command that runs long and pumps events keeps the flusher awake
    if flushers:
        flusher = flushers[0]
        held = []

        def long_command():
            end = time.monotonic() + idle_gate.IDLE_AFTER_S + 2.0
            while time.monotonic() < end:
                app.processEvents()
                time.sleep(0.05)
            held.append(flusher.isActive())

        import sys
        stdout = sys.stdout
        try:
            # what PythonConsole::runSource does around a command: its PythonStdout is sys.stdout meanwhile
            sys.stdout = type("PythonStdout", (), {"write": lambda self, text: len(text), "flush": lambda self: None})()
            FoamGui.Selection.clearSelection()  # activity: the flusher is awake when the command starts
            long_command()
        finally:
            sys.stdout = stdout
        check("the console flusher stays awake through a long console command", held == [True], held)

    FoamApp.closeDocument(doc.Name)
    print("BUG-2525 GATE: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ in ("__main__", "bug2525_idle_gate_gui_check"):
    raise SystemExit(main())
