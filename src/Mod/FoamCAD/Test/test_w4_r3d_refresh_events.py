# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W4 R3-D, BUG-1722: the ribbon's idle poll is replaced by event triggers."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # test_ribbon_r5, when run as Test.<this module>
import test_ribbon_r5 as base  # noqa: E402  # installs the FoamCAD fakes
setUpModule, tearDownModule = base._STUBS.install, base._STUBS.remove  # BUG-2453: base's fakes, while this runs

ribbon = base.ribbon


class _Signal:
    def __init__(self):
        self.slots = []

    def connect(self, slot):
        self.slots.append(slot)


class _Action:
    def __init__(self):
        self.changed = _Signal()


class EventTriggers(unittest.TestCase):
    def trigger(self):
        sched, refreshed = base._Scheduler(), []
        return ribbon.RefreshTrigger(lambda: refreshed.append(1), sched), sched, refreshed

    def test_the_idle_poll_is_off(self):
        self.assertEqual(ribbon._IDLE_REFRESH_TICKS, 0)

    def test_app_document_events_refresh_at_once(self):
        for name in ("slotFinishSaveDocument", "slotInEdit", "slotResetEdit"):
            trigger, sched, _ = self.trigger()
            getattr(trigger, name)(object())
            self.assertEqual(sched.pending[0][0], 0, name)

    def test_history_events_defer_one_pass(self):  # BUG-2224
        for name in ("slotRecomputedDocument", "slotCreatedObject", "slotDeletedObject", "slotUndoDocument",
                     "slotRedoDocument", "slotCommitTransaction", "slotAbortTransaction"):
            trigger, sched, refreshed = self.trigger()
            getattr(trigger, name)(object())
            self.assertEqual(sched.pending[0][0], ribbon.RefreshTrigger.HISTORY_MS, name)
            sched.run_all()
            self.assertEqual(len(refreshed), 1, name)  # no settle passes

    def test_a_burst_of_object_events_is_one_pass(self):
        trigger, sched, _ = self.trigger()
        for _ in range(50):
            trigger.slotCreatedObject(object())
        self.assertEqual(len(sched.pending), 1)

    def test_a_native_action_is_watched_once(self):
        action = _Action()
        ribbon._watch_native_action(action)
        ribbon._watch_native_action(action)
        self.assertEqual(action.changed.slots, [ribbon._on_native_action_changed])
        ribbon._watch_native_action(None)  # an unresolved command has no action

    def test_a_native_change_requests_a_refresh(self):
        trigger, sched, _ = self.trigger()
        old = ribbon._REFRESH_TRIGGER[0]
        ribbon._REFRESH_TRIGGER[0] = trigger
        try:
            ribbon._on_native_action_changed()
        finally:
            ribbon._REFRESH_TRIGGER[0] = old
        self.assertEqual(sched.pending[0][0], ribbon.RefreshTrigger.HISTORY_MS)


class SlicedRefresh(unittest.TestCase):
    """BUG-2224: a pass is stepped in time slices; a newer pass replaces a half-finished one."""

    def make(self, steps_per_pass=10):
        now, done, started = [0.0], [], []
        def refresh():
            started.append(1)
            def gen():
                for i in range(steps_per_pass):
                    yield
                    now[0] += 0.004  # each control costs 4 ms
                    done.append(i)
            return gen()
        sched = base._Scheduler()
        return ribbon.RefreshTrigger(refresh, sched, clock=lambda: now[0]), sched, done, started

    def test_a_pass_is_cut_into_slices_with_a_gap_between(self):
        trigger, sched, done, _ = self.make()
        trigger.request_history()
        _d, fn = sched.pending.pop(0)
        fn()  # first pass: one slice only
        self.assertLess(len(done), 10)
        self.assertEqual(sched.pending[0][0], ribbon.RefreshTrigger.SLICE_GAP_MS)  # the event loop runs before the next slice
        self.assertGreaterEqual(ribbon.RefreshTrigger.SLICE_GAP_MS, 10)  # BUG-1673: not due inside the same turn
        slices = 1
        while sched.pending:
            sched.pending.pop(0)[1]()
            slices += 1
        self.assertEqual(len(done), 10)  # the whole pass still completes
        self.assertGreater(slices, 2)

    def test_a_newer_pass_replaces_an_unfinished_one(self):
        trigger, sched, done, started = self.make()
        trigger.request_history()
        sched.pending.pop(0)[1]()
        stale = list(sched.pending)
        trigger.request(0, settle=False)
        sched.pending.pop(len(stale))[1]()  # the new first pass starts over
        for _d, fn in stale:
            fn()  # the old slice is a no-op
        self.assertEqual(len(started), 2)


if __name__ == "__main__":
    unittest.main()
