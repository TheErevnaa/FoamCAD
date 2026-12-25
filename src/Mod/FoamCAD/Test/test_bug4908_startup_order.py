# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4908: the workers, the hang watcher's process, the ribbon's other pages and the warm-ups start once the main
window can be used, not with it. The gate's rule on a stand-in clock, the watcher's launch, and who goes through the
gate. The live order is ``bug4908_startup_order_gui_check``. Plain CPython."""
import ast
import os
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from Gui import stall_monitor, startup_turns  # noqa: E402
try:
    from _module_stubs import patch_modules  # noqa: E402
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules  # noqa: E402


def body(path, name):
    source = (ROOT / path).read_text(encoding="utf-8")
    node = next(n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.FunctionDef) and n.name == name)
    return ast.unparse(node)


class Gate(unittest.TestCase):
    def run_gate(self, ticks):
        """``ticks``: (time, visible, input count); the time the gate opened, or None."""
        gate = startup_turns.UsableGate()
        for at, visible, count in ticks:
            if gate.tick(at, visible, count):
                return round(at, 2), gate.reason
        return None

    @staticmethod
    def steady(start, end, visible=True, count=0):
        return [(start + i * 0.05, visible, count) for i in range(int(round((end - start) / 0.05)))]

    def test_not_while_the_window_is_hidden(self):
        self.assertIsNone(self.run_gate(self.steady(0, 14, visible=False)))

    def test_half_a_second_of_quiet_after_the_window_is_shown(self):
        opened = self.run_gate(self.steady(0, 3, visible=False) + self.steady(3, 6))
        self.assertEqual(opened, (3.5, "idle"))

    def test_a_busy_event_loop_or_input_starts_the_quiet_time_again(self):
        busy = self.steady(0, 0.3) + self.steady(1.0, 3)          # a 0.7 s block
        self.assertEqual(self.run_gate(busy), (1.5, "idle"))
        typing = self.steady(0, 0.3) + self.steady(0.3, 2, count=1)
        self.assertEqual(self.run_gate(typing), (0.8, "idle"))

    def test_someone_who_works_at_once_waits_five_seconds_at_most(self):
        opened = self.run_gate([(i * 0.05, True, i) for i in range(400)])
        self.assertEqual(opened, (5.0, "in use"))

    def test_a_window_that_is_never_shown_does_not_hold_the_workers_for_ever(self):
        self.assertEqual(self.run_gate(self.steady(0, 20, visible=False)), (15.0, "never shown"))

    def test_the_waiting_work_runs_in_order_and_a_failure_does_not_stop_it(self):
        ran = []
        waiting = [lambda: ran.append(1), lambda: 1 / 0, lambda: ran.append(3)]
        said = []
        app = types.SimpleNamespace(Console=types.SimpleNamespace(PrintError=said.append))
        with mock.patch.object(startup_turns, "_WAITING", waiting), patch_modules({"FoamApp": app}):
            self.assertEqual(startup_turns.finish(), 3)
        self.assertEqual(ran, [1, 3])
        self.assertIn("ZeroDivisionError", said[0])

    def test_the_waiting_work_gives_way_to_input(self):
        slots = startup_turns.IdleSlots(0.0)
        self.assertFalse(slots.due(0.05, 1))
        self.assertTrue(slots.due(0.10, 1))
        slots.ran(0.30, 9)                       # the callback's own events are not input
        self.assertFalse(slots.due(0.35, 9))
        self.assertTrue(slots.due(0.40, 9))
        self.assertFalse(slots.due(0.45, 10))    # a click
        self.assertFalse(slots.due(0.70, 10))
        self.assertTrue(slots.due(0.80, 10))
        busy = [slots.due(0.8 + i * 0.05, 11 + i) for i in range(1, 40)]
        self.assertIn(busy.index(True), (29, 30))  # steady input: 2 s after the last callback (0.05 s ticks)


class Watcher(unittest.TestCase):
    """The watcher process: once the window can be used, or from a thread when the start-up hangs before that."""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.base = os.path.join(self.folder.name, "w")
        self.launched, self.waiting = [], []
        self.done = threading.Event()

        def launch(base, gui_thread):
            self.launched.append((base, gui_thread, threading.current_thread() is threading.main_thread()))
            self.done.set()
            return "proc", base + ".beat", ""

        shared = {"proc": None, "beat": self.base + ".beat", "note": ""}
        for patch in (mock.patch.object(stall_monitor, "_launch_native_watcher", launch),
                      mock.patch.dict(stall_monitor._SHARED, shared),
                      mock.patch.object(startup_turns, "when_usable", self.waiting.append)):
            patch.start()
            self.addCleanup(patch.stop)

    def test_it_waits_for_the_window_and_starts_once(self):
        late = stall_monitor._launch_when_usable(self.base, 7)
        self.addCleanup(late.cancel)
        self.assertEqual(self.launched, [])
        self.waiting[0]()
        self.waiting[0]()
        self.assertEqual(self.launched, [(self.base, 7, True)])
        self.assertEqual(stall_monitor._SHARED["proc"], "proc")

    def test_a_start_up_that_hangs_still_gets_it(self):
        with mock.patch.object(stall_monitor, "LATE_LAUNCH_S", 0.05):
            stall_monitor._launch_when_usable(self.base, 7)
        self.assertTrue(self.done.wait(10))
        self.assertEqual(self.launched, [(self.base, 7, False)])  # off the (hung) GUI thread, naming that thread
        self.assertLess(stall_monitor.LATE_LAUNCH_S, stall_monitor.HANG_START_S)

    def test_not_after_the_watchdog_stopped(self):
        late = stall_monitor._launch_when_usable(self.base, 7)
        self.addCleanup(late.cancel)
        stall_monitor._SHARED["beat"] = None
        self.waiting[0]()
        self.assertEqual(self.launched, [])


class ImportMarker(unittest.TestCase):
    def test_a_module_imported_once_pyside_is_loaded_is_marked_without_a_scan(self):
        from foamcad.support.import_marks import install_marker
        table, finders = {}, []
        modules = {}
        self.assertTrue(install_marker(modules, finders))
        self.assertFalse(install_marker(modules, finders))
        self.assertIsNone(finders[0].find_spec("Arch_rc"))  # before PySide: nothing to mark
        modules["shibokensupport.feature"] = mock.Mock(pyside_feature_dict=table)
        self.assertIsNone(finders[0].find_spec("Arch_rc"))
        finders[0].find_spec("PySide6.QtCore")
        self.assertEqual(table, {"Arch_rc": 0})

    def test_init_installs_it_before_any_workbench(self):
        self.assertIn("import install_marker as _install_marker", (ROOT / "Init.py").read_text(encoding="utf-8"))


class WhoWaits(unittest.TestCase):
    def test_nothing_starts_the_workers_or_the_watcher_with_the_window(self):
        install = body("Gui/job_host.py", "install_workers")
        self.assertIn("when_usable(_start_workers, first=True)", install)
        self.assertNotIn("start_pool", install)
        watchdog = body("Gui/stall_monitor.py", "start_watchdog")
        self.assertIn("_launch_when_usable(", watchdog)
        self.assertNotIn("_launch_native_watcher(", watchdog)

    def test_a_job_before_that_starts_the_pool(self):
        self.assertIn("self.start_pool()", body("Gui/job_host.py", "entry_for"))

    def test_the_warm_ups_and_the_other_pages_wait(self):
        initgui = (ROOT / "InitGui.py").read_text(encoding="utf-8")
        self.assertIn("when_usable(lambda: icon_cache.start_idle_warm(", initgui)
        self.assertIn("_when_usable(lambda _warm=warm_first_use", initgui)
        self.assertIn("when_usable(", body("Gui/ribbon.py", "_build_pages_later"))
        self.assertIn("when_usable(", body("Gui/bim_adapter.py", "load_soon"))
        self.assertIn("ensure_bim_commands()", body("Gui/ribbon.py", "build_page"))  # the page opened before that


if __name__ == "__main__":
    unittest.main()
