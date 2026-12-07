# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2525: polling timers sleep while the window is idle and nothing changes (``Gui/idle_gate.py``).

Parity: while there is activity, or while an owner reports work pending, a managed timer runs exactly as before. It
stops only at a tick ``IDLE_AFTER_S`` after the last activity, and the next activity starts it again.
"""

from __future__ import annotations

import re
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from Gui import idle_gate  # noqa: E402
from Host import supervisor  # noqa: E402


class _Signal:
    def __init__(self):
        self.slots = []

    def connect(self, slot):
        self.slots.append(slot)

    def disconnect(self, slot):
        self.slots.remove(slot)


class _Timer:
    """A QTimer double: ``fire`` runs the connected slots in order, as Qt does."""

    def __init__(self, active=True):
        self.timeout = _Signal()
        self.active = active
        self.starts = 0
        self.deleted = False

    def isActive(self):  # noqa: N802 - Qt API
        if self.deleted:
            raise RuntimeError("Internal C++ object already deleted.")
        return self.active

    def start(self):
        if self.deleted:
            raise RuntimeError("Internal C++ object already deleted.")
        self.active, self.starts = True, self.starts + 1

    def stop(self):
        if self.deleted:
            raise RuntimeError("Internal C++ object already deleted.")
        self.active = False

    def fire(self):
        for slot in list(self.timeout.slots):
            slot()


class _Clock:
    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now


class GateTest(unittest.TestCase):
    def setUp(self):
        self.clock = _Clock()
        self.gate = idle_gate.Gate(clock=self.clock, idle_after=2.0)
        self.timer = _Timer()
        self.ticks = []
        self.timer.timeout.connect(lambda: self.ticks.append(self.clock.now))

    def test_runs_as_before_while_there_is_activity(self):
        self.gate.manage(self.timer)
        for _ in range(50):
            self.clock.now += 0.1
            self.gate.activity()
            self.timer.fire()
        self.assertTrue(self.timer.active)
        self.assertEqual(len(self.ticks), 50)

    def test_stops_at_the_first_tick_after_the_idle_time_and_after_its_own_slot(self):
        self.gate.manage(self.timer)
        self.clock.now += 1.9
        self.timer.fire()
        self.assertTrue(self.timer.active)
        self.clock.now += 0.1
        self.timer.fire()
        self.assertFalse(self.timer.active)
        self.assertEqual(len(self.ticks), 2)  # the owner's slot ran on the tick that put it to sleep
        self.assertTrue(self.gate.sleeping(self.timer))

    def test_an_owner_with_work_pending_keeps_it_running(self):
        pending = [True]
        self.gate.manage(self.timer, quiet=lambda: not pending[0])
        self.clock.now += 60
        self.timer.fire()
        self.assertTrue(self.timer.active)
        pending[0] = False
        self.timer.fire()
        self.assertFalse(self.timer.active)

    def test_a_quiet_check_that_raises_keeps_it_running(self):
        self.gate.manage(self.timer, quiet=lambda: 1 / 0)
        self.clock.now += 60
        self.timer.fire()
        self.assertTrue(self.timer.active)

    def test_activity_starts_a_sleeping_timer_after_its_wake(self):
        order = []
        self.gate.manage(self.timer, wake=lambda: order.append(("wake", self.timer.active)))
        self.clock.now += 3
        self.timer.fire()
        self.gate.activity()
        self.assertTrue(self.timer.active)
        self.assertEqual(order, [("wake", False)])
        self.assertFalse(self.gate.sleeping(self.timer))
        self.assertEqual(self.gate.wakes, 1)

    def test_activity_never_starts_a_timer_its_owner_stopped(self):
        self.gate.manage(self.timer)
        self.timer.stop()
        self.clock.now += 3
        self.gate.activity()
        self.assertFalse(self.timer.active)
        self.assertEqual(self.timer.starts, 0)

    def test_a_released_timer_is_never_started_again(self):
        self.gate.manage(self.timer)
        self.clock.now += 3
        self.timer.fire()
        self.gate.release(self.timer)
        self.gate.activity()
        self.assertFalse(self.timer.active)
        self.assertEqual(len(self.timer.timeout.slots), 1)  # only the owner's slot is left

    def test_managing_again_replaces_the_checks_without_a_second_slot(self):
        self.gate.manage(self.timer, quiet=lambda: False)
        self.gate.manage(self.timer, quiet=lambda: True)
        self.assertEqual(len(self.timer.timeout.slots), 2)
        self.clock.now += 3
        self.timer.fire()
        self.assertFalse(self.timer.active)

    def test_a_timer_restarted_by_its_owner_while_asleep_sleeps_once(self):
        self.gate.manage(self.timer)
        self.clock.now += 3
        self.timer.fire()
        self.timer.start()
        self.timer.fire()
        self.assertEqual(len(self.gate.asleep), 1)

    def test_a_timer_qt_deleted_is_dropped(self):
        self.gate.manage(self.timer)
        self.clock.now += 3
        self.timer.fire()
        self.timer.deleted = True
        self.gate.activity()
        self.assertNotIn(id(self.timer), self.gate.entries)

    def test_sleepers_follow_the_timers(self):
        calls = []
        connected = [False]
        self.gate.add_sleeper(lambda: (calls.append("sleep"), not connected[0])[1], lambda: calls.append("wake"))
        self.gate.manage(self.timer)
        self.clock.now += 3
        self.timer.fire()
        self.assertEqual(calls, ["sleep"])
        self.gate.activity()
        self.assertEqual(calls, ["sleep", "wake"])
        connected[0] = True            # something animates with realTime: it stays on
        self.clock.now += 3
        self.timer.fire()
        self.gate.activity()
        self.assertEqual(calls, ["sleep", "wake", "sleep"])

    def test_generation_counts_activity(self):
        before = self.gate.generation
        self.gate.activity()
        self.gate.activity()
        self.assertEqual(self.gate.generation, before + 2)

    def test_no_application_leaves_timers_unmanaged(self):
        try:
            from PySide6 import QtWidgets
            if QtWidgets.QApplication.instance() is not None:
                self.skipTest("another test made a QApplication")
        except ImportError:
            pass
        timer = _Timer()
        self.assertIs(idle_gate.manage(timer), timer)
        self.assertEqual(timer.timeout.slots, [])
        idle_gate.release(timer)
        self.assertIsNone(idle_gate.generation())


class ActivityEventsTest(unittest.TestCase):
    def test_what_the_timers_cause_is_not_activity(self):
        for kind in (1, 12, 52, 68, 71, 76, 77):  # timer, paint, deferred delete, child added/removed, layout, update
            self.assertNotIn(kind, idle_gate.ACTIVITY_EVENTS)

    def test_input_queued_calls_and_window_changes_are_activity(self):
        for kind in (2, 3, 5, 6, 7, 14, 17, 18, 24, 31, 43, 50, 51, 117, 129):
            self.assertIn(kind, idle_gate.ACTIVITY_EVENTS)

    def test_values_match_qt(self):
        try:
            from PySide6 import QtCore
        except ImportError:
            self.skipTest("PySide6 not importable")
        names = {"MouseMove": 5, "KeyPress": 6, "MetaCall": 43, "SockAct": 50, "Wheel": 31, "Resize": 14,
                 "WindowActivate": 24, "HoverMove": 129, "Expose": 206, "ApplicationStateChange": 214,
                 "Timer": 1, "Paint": 12, "ChildAdded": 68, "UpdateRequest": 77}
        for name, value in names.items():
            self.assertEqual(getattr(QtCore.QEvent.Type, name).value, value, name)


class SupervisorBackoffTest(unittest.TestCase):
    def test_a_busy_or_newly_idle_worker_is_polled_as_before(self):
        for polls in range(supervisor.IDLE_AFTER_POLLS):
            self.assertEqual(supervisor.next_poll_seconds(0.25, 2.0, polls), 0.25)

    def test_an_idle_worker_is_polled_at_the_idle_step(self):
        self.assertEqual(supervisor.next_poll_seconds(0.25, 2.0, supervisor.IDLE_AFTER_POLLS), 2.0)
        self.assertEqual(supervisor.next_poll_seconds(0.25, 0.1, 100), 0.25)  # never faster than the base

    def test_without_an_idle_step_nothing_changes(self):
        self.assertEqual(supervisor.next_poll_seconds(0.05, None, 1000), 0.05)

    def test_the_pool_asks_for_the_idle_step(self):
        text = (ROOT / "Host" / "worker_pool.py").read_text(encoding="utf-8")
        self.assertIn("idle_poll_seconds=SUPERVISE_IDLE_SECONDS", text)
        loop = (ROOT / "Host" / "supervisor.py").read_text(encoding="utf-8")
        self.assertIn("next_poll_seconds(self.poll_seconds, self.idle_poll_seconds, quiet_polls)", loop)


class OwnersTest(unittest.TestCase):
    """Each idle poller is under the gate, with the right 'work pending' check."""

    SITES = {
        "Gui/statusbar.py": r"manage\(timer, quiet=lambda: last\[0\] is not None\)",
        "Gui/layout_context.py": r"manage\(timer, quiet=lambda: last\[0\] is not None and last\[0\]\[0\] is not None\)",
        "Gui/startpage.py": r"manage\(timer\)",
        "Gui/ribbon.py": r"manage\(timer, quiet=lambda: not in_native_command\(\)",
        "Gui/history_observer.py": r"manage\(_INSTANCE\._restore_timer, quiet=lambda: not _INSTANCE\.restores_pending\(\)\)",
        "Gui/interaction_lod.py": r"manage\(timer, quiet=_quiet\)",
        "Gui/job_host.py": r"manage\(self\._warmer, quiet=lambda: self\._warm_quiet\)",
        "Gui/scene_fx/rig.py": r"manage\(watch, quiet=_watch_quiet\)",
    }

    def test_every_poller_is_managed(self):
        for path, pattern in self.SITES.items():
            self.assertRegex((ROOT / path).read_text(encoding="utf-8"), pattern, path)

    def test_timers_stopped_for_good_are_released(self):
        self.assertIn("release(timer)", (ROOT / "Gui/ribbon.py").read_text(encoding="utf-8"))
        self.assertIn("release(self._warmer)", (ROOT / "Gui/job_host.py").read_text(encoding="utf-8"))

    def test_the_beat_reads_the_open_documents_only_after_activity(self):
        text = (ROOT / "Gui/stall_monitor.py").read_text(encoding="utf-8")
        self.assertRegex(text, r"if now is None or now != seen\[0\]:\s+seen\[0\] = now\s+docs\[0\] = write_open_documents")

    def test_warm_states_that_settle(self):
        text = (ROOT / "Gui/job_host.py").read_text(encoding="utf-8")
        settled = re.search(r"WARM_SETTLED = \((.*)\)", text).group(1)
        for state in ("warm", "gave up", "unsupported"):
            self.assertIn('"%s"' % state, settled)
        for state in ("priming", "no slot", "exporting"):
            self.assertNotIn('"%s"' % state, settled)

    def test_new_module_is_installed(self):
        self.assertIn("Gui/idle_gate.py", (ROOT / "CMakeLists.txt").read_text(encoding="utf-8"))


class RestoresPendingTest(unittest.TestCase):
    def _observer(self, states):
        from Gui.history_observer import HistoryObserver

        observer = HistoryObserver(lambda _d: None, lambda _d: None)
        observer.states = {str(i): state for i, state in enumerate(states)}
        return observer

    def test_nothing_loading_and_every_file_tied(self):
        doc = types.SimpleNamespace(Restoring=False, FileName="C:/m.foamcad")
        unsaved = types.SimpleNamespace(Restoring=False, FileName="")
        observer = self._observer([{"document": doc, "loading": False, "source_path": "C:/m.foamcad"},
                                   {"document": unsaved, "loading": False, "source_path": ""}])
        self.assertFalse(observer.restores_pending())

    def test_a_loading_document_or_a_new_file_name_is_pending(self):
        doc = types.SimpleNamespace(Restoring=True, FileName="")
        self.assertTrue(self._observer([{"document": doc, "loading": True, "source_path": ""}]).restores_pending())
        saved = types.SimpleNamespace(Restoring=False, FileName="C:/new.foamcad")
        self.assertTrue(self._observer([{"document": saved, "loading": False, "source_path": ""}]).restores_pending())


if __name__ == "__main__":
    unittest.main()
