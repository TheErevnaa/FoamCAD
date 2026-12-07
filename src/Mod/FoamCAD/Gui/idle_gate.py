# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2525: polling timers sleep while the window is idle and nothing changes.

An idle window used 25-28 ms of CPU a second (lane L trace on ERE-3, 2026-12-04). A dozen timers polled for changes
2-10 times a second, and the 3D view's realTime clock woke the GUI thread 25 times a second with nothing animated.
Each poll was cheap; the wake-ups were not.

One rule covers all of them. A managed timer runs as before while anything happens. It stops at its first tick that
comes ``IDLE_AFTER_S`` or more after the last activity, when its owner reports nothing pending (``quiet``). The first
activity starts every sleeping timer again, and its next tick comes one interval later, as before.

Activity is:
- input and window events: mouse, keys, wheel, touch, focus, show and hide, resize, activation, drag and drop;
- queued calls and socket events: a worker's reply or an agent request;
- document events: created, deleted, activated, opened, saved, recomputed, undo, redo, a transaction ending, an
  object created or deleted; a selection change; a workbench switch.

Timer, paint and layout events are not activity, because the timers cause them.

Sleepers (``add_sleeper``) follow the same rule. The realTime sensor is one. It goes off with the timers when no field
is connected to realTime, and comes on again at the first activity.
"""

import time

#: How long after the last activity a managed timer may stop (seconds).
IDLE_AFTER_S = 2.0

#: QEvent types that count as activity (Qt 6 values). Timer (1), Paint (12), UpdateRequest (77), LayoutRequest (76),
#: DeferredDelete (52) and ChildAdded/ChildRemoved (68/71) are left out: a tick causes them.
ACTIVITY_EVENTS = (
    2, 3, 4, 5,          # mouse press, release, double click, move
    6, 7, 51, 117,       # key press, release, shortcut override, shortcut
    8, 9, 10, 11,        # focus in/out, enter, leave
    13, 14, 17, 18, 19,  # move, resize, show, hide, close
    24, 25, 99, 105,     # window activate/deactivate, activation change, window state
    31, 82,              # wheel, context menu
    43, 50,              # queued call (MetaCall), socket activation
    60, 61, 62, 63,      # drag enter/move/leave, drop
    87, 92, 93,          # tablet move, press, release
    116,                 # file open
    127, 128, 129,       # hover enter, leave, move
    194, 195, 196, 197, 198,  # touch begin/update/end, native gesture, gesture
    206, 214,            # expose, application state
)

_APP_ATTR = "_foamcad_idle_gate"


class _Managed:
    __slots__ = ("timer", "quiet", "wake", "slot")

    def __init__(self, timer, quiet, wake):
        self.timer, self.quiet, self.wake, self.slot = timer, quiet, wake, None


class Gate:
    """The idle rule, without Qt: ``activity`` records activity; ``ticked`` runs after each managed timer's own slot."""

    def __init__(self, clock=time.monotonic, idle_after=IDLE_AFTER_S):
        self.clock = clock
        self.idle_after = float(idle_after)
        self.last = clock()
        self.generation = 0      # counts activity; readers redo work only when it moved
        self.entries = {}        # id(timer) -> _Managed
        self.asleep = []         # entries this gate stopped
        self.sleepers = []       # [sleep, wake, slept]
        self.wakes = 0           # times activity restarted sleeping timers (evidence)

    # -- activity -------------------------------------------------------------------------------------------
    def activity(self, *_args, **_kwargs):
        self.last = self.clock()
        self.generation += 1
        if self.asleep or any(s[2] for s in self.sleepers):
            self._wake()

    def idle(self) -> bool:
        return self.clock() - self.last >= self.idle_after

    # -- timers ---------------------------------------------------------------------------------------------
    def manage(self, timer, quiet=None, wake=None):
        """Put ``timer`` under the idle rule (again: replaces the old ``quiet``/``wake``). ``quiet()`` false keeps it
        running; ``wake()`` runs before a sleeping timer starts again. Connect the timer's own slot first."""
        old = self.entries.get(id(timer))
        entry = _Managed(timer, quiet, wake)
        if old is not None:
            entry.slot = old.slot
            if old in self.asleep:
                self.asleep[self.asleep.index(old)] = entry
        else:
            entry.slot = lambda: self.ticked(timer)
            timer.timeout.connect(entry.slot)
        self.entries[id(timer)] = entry
        return timer

    def release(self, timer):
        """Stop managing ``timer`` (its owner stopped it for good, or takes it over)."""
        entry = self.entries.pop(id(timer), None)
        if entry is None:
            return
        if entry in self.asleep:
            self.asleep.remove(entry)
        try:
            timer.timeout.disconnect(entry.slot)
        except (RuntimeError, TypeError):  # deleted by Qt, or a double without disconnect
            pass

    def sleeping(self, timer) -> bool:
        entry = self.entries.get(id(timer))
        return entry is not None and entry in self.asleep

    def ticked(self, timer):
        entry = self.entries.get(id(timer))
        if entry is None or not self.idle():
            return
        try:
            if entry.quiet is not None and not entry.quiet():
                return
        except Exception:  # noqa: BLE001 - an owner that cannot tell keeps its timer running
            return
        try:
            timer.stop()
        except RuntimeError:  # Qt deleted the timer
            self.entries.pop(id(timer), None)
            return
        if entry not in self.asleep:
            self.asleep.append(entry)
        self._sleep_others()

    # -- other sleepers -------------------------------------------------------------------------------------
    def add_sleeper(self, sleep, wake):
        """``sleep()`` runs at the first idle tick and returns whether it slept; ``wake()`` undoes it at the next
        activity."""
        self.sleepers.append([sleep, wake, False])

    def _sleep_others(self):
        for sleeper in self.sleepers:
            if not sleeper[2]:
                try:
                    sleeper[2] = bool(sleeper[0]())
                except Exception:  # noqa: BLE001 - stays awake
                    sleeper[2] = False

    def _wake(self):
        entries, self.asleep = self.asleep, []
        if entries:
            self.wakes += 1
        for entry in entries:
            if self.entries.get(id(entry.timer)) is not entry:
                continue
            try:
                if entry.wake is not None:
                    entry.wake()
                if not entry.timer.isActive():
                    entry.timer.start()
            except RuntimeError:  # Qt deleted the timer
                self.entries.pop(id(entry.timer), None)
        for sleeper in self.sleepers:
            if sleeper[2]:
                sleeper[2] = False
                try:
                    sleeper[1]()
                except Exception:  # noqa: BLE001
                    pass


# ---------------------------------------------------------------------------------------------- application
def gate():
    """The application's gate, created and hooked up on first use; None outside the GUI (timers stay unmanaged)."""
    try:
        from PySide6 import QtWidgets  # noqa: PLC0415
    except ImportError:
        return None
    app = QtWidgets.QApplication.instance()
    if app is None:
        return None
    found = getattr(app, _APP_ATTR, None)
    if found is not None:
        return found or None  # False: hooking up failed once; timers stay unmanaged
    made = Gate()
    try:
        _hook_up(app, made)
    except Exception as exc:  # noqa: BLE001 - without its activity hooks a gate would put timers to sleep for good
        try:
            import FoamApp  # noqa: PLC0415
            FoamApp.Console.PrintWarning("[FoamCAD] idle gate off: %s: %s\n" % (type(exc).__name__, exc))
        except Exception:  # noqa: BLE001
            pass
        setattr(app, _APP_ATTR, False)
        return None
    setattr(app, _APP_ATTR, made)
    return made


def manage(timer, quiet=None, wake=None):
    """``Gate.manage`` on the application's gate; outside the GUI the timer is left as it is."""
    found = gate()
    if found is not None:
        found.manage(timer, quiet, wake)
    return timer


def release(timer):
    found = gate()
    if found is not None:
        found.release(timer)


def generation():
    """The activity count, or None when there is no gate (a reader then redoes its work every time)."""
    found = gate()
    return None if found is None else found.generation


class _DocumentActivity:
    """App document events that count as activity (not property changes: a recompute sends thousands)."""

    def __init__(self, activity):
        for name in ("slotCreatedDocument", "slotDeletedDocument", "slotActivateDocument", "slotRelabelDocument",
                     "slotUndoDocument", "slotRedoDocument", "slotRecomputedDocument", "slotCreatedObject",
                     "slotDeletedObject", "slotFinishSaveDocument", "slotFinishRestoreDocument",
                     "slotCommitTransaction", "slotAbortTransaction", "slotChangedDocument"):
            setattr(self, name, activity)


class _SelectionActivity:
    def __init__(self, activity):
        self.addSelection = self.removeSelection = self.setSelection = self.clearSelection = activity  # noqa: N815


def _hook_up(app, made):
    import FoamApp  # noqa: PLC0415
    import FoamGui  # noqa: PLC0415

    try:
        from . import event_dispatch  # noqa: PLC0415
    except ImportError:  # pragma: no cover - flat module path
        import event_dispatch  # type: ignore[no-redef]

    class Activity:
        def eventFilter(self, _watched, _event, _kind):  # noqa: N802 - Qt API
            made.activity()
            return False

    made._filter = Activity()  # held: the registry keeps a weak reference
    event_dispatch.install(app, made._filter, ACTIVITY_EVENTS)
    made._documents = _DocumentActivity(made.activity)
    FoamApp.addDocumentObserver(made._documents)
    made._selection = _SelectionActivity(made.activity)
    FoamGui.Selection.addObserver(made._selection)
    window = FoamGui.getMainWindow()
    if window is not None:
        from PySide6 import QtCore  # noqa: PLC0415

        QtCore.QObject.connect(window, QtCore.SIGNAL("workbenchActivated(QString)"), made.activity)
    _gate_real_time(made)
    _gate_console_flusher(made, window)


def _gate_real_time(made):
    """Coin's realTime field is updated 25 times a second for animations; with nothing connected to it, it is
    switched off while idle. (A sensor attached to the field is not a connection; nothing in FoamCAD attaches one.)"""
    from pivy import coin  # noqa: PLC0415

    field = coin.SoDB.getGlobalField("realTime")
    if field is None:
        return

    def sleep():
        if field.getForwardConnections(coin.SoFieldList()):
            return False
        coin.SoDB.enableRealTimeSensor(False)
        return True

    def wake():
        field.setValue(coin.SbTime.getTimeOfDay())  # current at once, as if the sensor had kept running
        coin.SoDB.enableRealTimeSensor(True)

    made.add_sleeper(sleep, wake)


def _gate_console_flusher(made, window):
    """The Python console flushes a running command's output every 100 ms; between commands it has nothing to
    flush. While a console command runs, sys.stdout is the console's own ``PythonStdout``."""
    import sys  # noqa: PLC0415

    from PySide6 import QtCore, QtWidgets  # noqa: PLC0415

    console = window.findChild(QtWidgets.QWidget, "Python console") if window is not None else None
    if console is None:
        return
    for timer in console.findChildren(QtCore.QTimer):
        if timer.interval() == 100 and not timer.isSingleShot():
            made.manage(timer, quiet=lambda: type(sys.stdout).__name__ != "PythonStdout")
