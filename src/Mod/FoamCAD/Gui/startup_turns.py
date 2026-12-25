# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4459: the start-up widget installers, in event turns of their own.

InitGui used to run all of them (the ribbon included) in one ``QTimer.singleShot(0)`` turn, which the hang
watcher saw as one ~2 s block before the GUI's first beat. Here they run over several turns, so the longest
start-up turn is the slowest single installer and the window repaints and beats in between.

BUG-4509: one installer per turn made the pass span 3.0-3.5 s for ~0.42 s of work. Each queued turn waited for a
turn of every other zero-timer chain, above all the ribbon's idle page builder (one ~60-80 ms page per turn), so
each of the 14 turns also paid for a page. Now light installers share a turn while it is short (``share_ms``), the
long ones (``alone``) keep a turn of their own, and idle-time work (``after_pass``: the ribbon's page builder)
starts once the pass has ended.

BUG-4522: the time-based share split the last group whenever one light installer ran slow (suggestions 23-36 ms or
gestures 17 ms while the worker pool's threads started, theme lines 30 ms, a cold structure 40 ms), and the extra
turn queued behind the work the worker installer had just started: 6 turns and up to 1.2 s instead of 5 turns and
0.6 s. The turns are now fixed (``TURN_STARTS``): the same groups on every start, and the workers, whose threads
slowed the light installers after them, go last, so no installer runs behind them.

BUG-4908: what the first window does not need (the worker processes, the hang watcher's process, the ribbon's other
pages, the warm-ups) used to start before the window was shown and competed with it for the processor. It now waits
in ``when_usable`` until the window is on screen and its event loop has been on time, without input, for a moment.
"""
from __future__ import annotations

import time

#: BUG-4522: the installers that begin a turn of their own (InitGui's order: checkbox contrast | ribbon | structure ...
#: report cap | workers). The light ones (~45 ms together on ERE-3, ~80 ms on a cold start) share the third turn
#: whatever each one takes on this start; the ribbon (~280 ms) and the workers (~105 ms) have one each.
TURN_STARTS = ("ribbon", "structure", "workers")

_PASSES = [0]      # passes running now
_AFTER: list = []  # callbacks waiting for them to end


def after_pass(fn) -> None:
    """BUG-4509: ``fn()`` now, or, while a start-up pass is running, right after its last turn (idle-time work that
    would otherwise take a turn between every two turns of the pass)."""
    if _PASSES[0]:
        _AFTER.append(fn)
    else:
        fn()


def _end_pass() -> None:
    _PASSES[0] -= 1
    if _PASSES[0]:
        return
    waiting = list(_AFTER)
    del _AFTER[:]
    for fn in waiting:
        try:
            fn()
        except Exception:  # noqa: BLE001 - idle work only; the next one still starts
            pass


class UsableGate:
    """BUG-4908: when the main window can be used: shown, and ``QUIET_S`` of ticks that came on time with no input
    between them. Someone who starts working at once does not hold the waiting work back longer than ``CAP_S`` after
    the window is shown; a window that is never shown (a start hidden by its caller) holds it back ``HIDDEN_S``."""

    TICK_S = 0.05
    LATE_S = 0.1    # a tick this much late: the event loop was busy
    QUIET_S = 0.5
    CAP_S = 5.0
    HIDDEN_S = 15.0

    def __init__(self):
        self.began = self.shown = self.quiet = self.last = self.seen = None
        self.reason = ""

    def tick(self, now, visible, activity=None) -> bool:
        """One tick at ``now``; ``activity`` is any value that changes with user input. True once usable."""
        late = self.last is not None and now - self.last > self.TICK_S + self.LATE_S
        moved, self.last, self.seen = activity != self.seen, now, activity
        self.began = now if self.began is None else self.began
        if not visible:
            self.quiet = None
            return self._usable("never shown") if now - self.began >= self.HIDDEN_S else False
        self.shown = now if self.shown is None else self.shown
        if late or moved or self.quiet is None:
            self.quiet = now
        if now - self.quiet >= self.QUIET_S:
            return self._usable("idle")
        return self._usable("in use") if now - self.shown >= self.CAP_S else False

    def _usable(self, reason):
        self.reason = reason
        return True


_WAITING: list = []         # callbacks until the window can be used, then one per idle moment
_WATCH = [None]             # the gate's timer while it runs
#: evidence: wall-clock times "shown" and "usable", and why the gate opened ("idle", "in use", "never shown")
USABLE: dict = {}


class IdleSlots:
    """BUG-4908: the waiting work, one callback per idle moment: the loop has turned freely for ``GAP_S`` since the
    last one and there was no input for ``INPUT_S``, so it stays out of the way of someone who is working. Steady
    input holds one callback back ``CAP_S`` at most."""

    GAP_S = 0.06
    INPUT_S = 0.3
    CAP_S = 2.0

    def __init__(self, now):
        self.ended, self.moved, self.seen = now, None, None

    def due(self, now, activity=None) -> bool:
        if activity != self.seen:
            self.moved = now if self.seen is not None else None
            self.seen = activity
        if now - self.ended < self.GAP_S:
            return False
        return self.moved is None or now - self.moved >= self.INPUT_S or now - self.ended >= self.CAP_S

    def ran(self, now, activity=None):
        """A callback ended; the activity it caused itself is not input."""
        self.ended, self.seen = now, activity


def when_usable(fn, first=False) -> None:
    """BUG-4908: ``fn()`` once the main window can be used, one callback per idle moment in the order given
    (``first``: before those waiting now). Without a main window there is nothing to wait for but a running pass."""
    try:
        import FoamGui  # noqa: PLC0415
        from PySide6 import QtCore  # noqa: PLC0415

        window = FoamGui.getMainWindow()
    except Exception:  # noqa: BLE001 - no GUI (unit tests, headless)
        window = None
    if window is None or QtCore.QCoreApplication.instance() is None:
        after_pass(fn)
        return
    _WAITING.insert(0, fn) if first else _WAITING.append(fn)
    if _WATCH[0] is None:
        _WATCH[0] = _watch(QtCore, window)
    elif not _WATCH[0].isActive():
        _WATCH[0].start()


def _watch(QtCore, window):  # pragma: no cover - GUI
    from .idle_gate import generation  # noqa: PLC0415

    gate, slots, timer = UsableGate(), [None], QtCore.QTimer()
    timer.setInterval(int(gate.TICK_S * 1000))

    def tick():
        if _PASSES[0]:
            return
        if slots[0] is None:
            try:
                visible = window.isVisible()
            except RuntimeError:  # the window is gone: FoamCAD is closing
                timer.stop()
                return
            if not gate.tick(time.monotonic(), visible, generation()):
                return
            now = time.time()
            USABLE.update(usable=now, reason=gate.reason,
                          shown=now - (gate.last - gate.shown) if gate.shown is not None else None)
            slots[0] = IdleSlots(time.monotonic() - IdleSlots.GAP_S)
        if not _WAITING:
            timer.stop()
        elif slots[0].due(time.monotonic(), generation()):
            _run_next()
            slots[0].ran(time.monotonic(), generation())

    timer.timeout.connect(tick)
    timer.start()
    return timer


def _run_next() -> None:
    fn = _WAITING.pop(0)
    try:
        fn()
    except Exception as exc:  # noqa: BLE001 - said, as the start-up pass did; the next one still starts
        try:
            import FoamApp  # noqa: PLC0415

            FoamApp.Console.PrintError("[FoamCAD] %s could not start: %s: %s\n"
                                       % (getattr(fn, "__qualname__", fn), type(exc).__name__, exc))
        except ImportError:  # unit tests
            pass


def finish() -> int:
    """Run everything still waiting now (a check that measures the GUI thread or looks up any button); how many."""
    count = 0
    while _WAITING:
        _run_next()
        count += 1
    return count


def run_one_per_turn(steps, schedule, done, clock=time.perf_counter, starts=None, waits=None):
    """Run ``steps`` (``(label, fn)`` pairs) in order, the first now and later ones on the turns ``schedule`` queues
    (``schedule(fn)``, e.g. ``QTimer.singleShot(0, fn)``). With ``starts`` None every step has a turn of its own;
    otherwise a step joins the running turn unless its label is in ``starts`` (BUG-4522: the groups never depend on
    how long a step took). After the last step ``done(results)`` is called on that step's turn, with
    ``(label, exception or None, ms, turn number)`` for every step; a failing step does not stop the ones after it.
    Callbacks handed to ``after_pass`` meanwhile run after ``done``. When ``waits`` is a list, the ms each later
    turn waited between being queued and starting (other events ahead of it: first paints, timers) are appended
    (BUG-4522: the pass's span is its installers plus these waits)."""
    steps, results = list(steps), []
    _PASSES[0] += 1

    def turn(index, number):
        while index < len(steps):
            label, fn = steps[index]
            start, error = clock(), None
            try:
                fn()
            except Exception as exc:  # noqa: BLE001 - reported to `done`, the next installer still runs
                error = exc
            results.append((label, error, (clock() - start) * 1000.0, number))
            index += 1
            if index == len(steps) or starts is None or steps[index][0] in starts:
                break
        if index < len(steps):
            queued = clock()

            def next_turn():
                if waits is not None:
                    waits.append((clock() - queued) * 1000.0)
                turn(index, number + 1)

            schedule(next_turn)
            return
        try:
            done(results)
        finally:
            _end_pass()

    turn(0, 0)
