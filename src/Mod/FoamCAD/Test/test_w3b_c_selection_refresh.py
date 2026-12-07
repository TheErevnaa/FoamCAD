# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W3b B-C, BUG-1673: a selection change does not run the ribbon pass inside the click that made it."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # test_ribbon_r5, when run as Test.<this module>
import test_ribbon_r5 as base  # noqa: E402  # installs the FoamCAD fakes
setUpModule, tearDownModule = base._STUBS.install, base._STUBS.remove  # BUG-2453: base's fakes, while this runs

ribbon = base.ribbon


class SelectionRefreshDelay(unittest.TestCase):
    def trigger(self):
        sched, refreshed = base._Scheduler(), []
        return ribbon.RefreshTrigger(lambda: refreshed.append(1), sched), sched, refreshed

    def test_selection_signals_wait_before_the_first_pass(self):
        for name in ("addSelection", "removeSelection", "setSelection", "clearSelection"):
            trigger, sched, _ = self.trigger()
            getattr(trigger, name)("Doc", "Box", "Face1", (0, 0, 0))
            self.assertGreater(sched.pending[0][0], 0, name)
            self.assertLessEqual(sched.pending[0][0], 100, name)

    def test_document_signals_still_refresh_at_once(self):
        for name in ("slotCreatedDocument", "slotActivateDocument", "slotDeletedDocument"):
            trigger, sched, _ = self.trigger()
            getattr(trigger, name)(object())
            self.assertEqual(sched.pending[0][0], 0, name)

    def test_a_burst_of_picks_is_one_pass_and_the_settle_passes_follow(self):
        trigger, sched, refreshed = self.trigger()
        for _ in range(5):
            trigger.addSelection("Doc", "Box", "Face1", (0, 0, 0))
        self.assertEqual(len(sched.pending), 1)
        sched.run_all()
        self.assertEqual(len(refreshed), len(ribbon.RefreshTrigger.SETTLE_MS) + 1)


if __name__ == "__main__":
    unittest.main()
