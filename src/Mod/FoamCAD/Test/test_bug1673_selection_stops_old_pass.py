# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1673: a selection change stops the sliced ribbon pass still running for the previous selection.

The probe on ERE-3 (2,000-occurrence assembly, a click 80 ms after clearSelection) found the clear's pass
still stepping: its slices came due while the click painted its highlight and ran inside the click. The new
selection's own pass (after SELECTION_MS) re-tests every control, so the old slices are dropped. Plain CPython,
FoamCAD faked."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_ribbon_r5 as base  # noqa: E402  # installs the FoamCAD fakes
setUpModule, tearDownModule = base._STUBS.install, base._STUBS.remove  # BUG-2453: base's fakes, while this runs

ribbon = base.ribbon


class _Clock:
    """Each read moves time on by one slice, so every control after the first ends a slice."""

    def __init__(self):
        self.now = 0.0

    def __call__(self):
        self.now += ribbon.RefreshTrigger.SLICE_S
        return self.now


class SelectionStopsOldPass(unittest.TestCase):
    def trigger(self):
        sched, tested = base._Scheduler(), []

        def refresh():
            for i in range(10):
                yield
                tested.append(i)

        return ribbon.RefreshTrigger(refresh, sched, clock=_Clock()), sched, tested

    def start_pass(self, trigger, sched):
        trigger.clearSelection("Doc")
        _delay, first = sched.pending.pop(0)
        first()  # the clear's first pass: one slice, then the rest waits on the timer
        sched.pending[:] = [p for p in sched.pending if p[0] == ribbon.RefreshTrigger.SLICE_GAP_MS]
        self.assertEqual(len(sched.pending), 1)
        return sched.pending.pop(0)[1]

    def test_old_slices_do_nothing_after_a_new_selection(self):
        for name in ("addSelection", "removeSelection", "setSelection", "clearSelection"):
            trigger, sched, tested = self.trigger()
            next_slice = self.start_pass(trigger, sched)
            done = len(tested)
            self.assertLess(done, 10)
            getattr(trigger, name)("Doc", "Box", "Face1", (0, 0, 0))
            next_slice()  # due while the click paints: must not test any control
            self.assertEqual(len(tested), done, name)
            self.assertEqual([d for d, _ in sched.pending], [ribbon.RefreshTrigger.SELECTION_MS], name)

    def test_the_new_selection_pass_still_tests_every_control(self):
        trigger, sched, tested = self.trigger()
        next_slice = self.start_pass(trigger, sched)
        trigger.addSelection("Doc", "Box", "Face1", (0, 0, 0))
        next_slice()
        del tested[:]
        _delay, first = sched.pending.pop(0)
        first()
        while any(d == ribbon.RefreshTrigger.SLICE_GAP_MS for d, _ in sched.pending):
            i = next(i for i, (d, _) in enumerate(sched.pending) if d == ribbon.RefreshTrigger.SLICE_GAP_MS)
            sched.pending.pop(i)[1]()
        self.assertEqual(tested, list(range(10)))

    def test_a_stepped_update_runs_in_the_slices_before_the_buttons(self):
        sched, order = base._Scheduler(), []

        def update():
            for name in ("a", "b", "c"):
                yield
                order.append("update " + name)

        def refresh():
            for i in range(2):
                yield
                order.append("button %d" % i)

        trigger = ribbon.RefreshTrigger(refresh, sched, clock=_Clock(), update=update)
        trigger.addSelection("Doc", "Box", "Face1", (0, 0, 0))
        _delay, first = sched.pending.pop(0)
        first()
        self.assertLess(len(order), 2)  # not in one go: the event loop runs between slices
        while any(d == ribbon.RefreshTrigger.SLICE_GAP_MS for d, _ in sched.pending):
            i = next(i for i, (d, _) in enumerate(sched.pending) if d == ribbon.RefreshTrigger.SLICE_GAP_MS)
            sched.pending.pop(i)[1]()
        self.assertEqual(order, ["update a", "update b", "update c", "button 0", "button 1"])

    def test_a_load_runs_a_stepped_update_to_the_end_at_once(self):
        sched, order = base._Scheduler(), []

        def update():
            for name in ("a", "b"):
                yield
                order.append(name)

        trigger = ribbon.RefreshTrigger(lambda: None, sched, update=update)
        trigger.load_finished()
        self.assertEqual(order, ["a", "b"])

    def test_document_signals_do_not_stop_a_pass(self):
        trigger, sched, tested = self.trigger()
        next_slice = self.start_pass(trigger, sched)
        done = len(tested)
        trigger.slotRecomputedDocument(object())
        next_slice()
        self.assertGreater(len(tested), done)


if __name__ == "__main__":
    unittest.main()
