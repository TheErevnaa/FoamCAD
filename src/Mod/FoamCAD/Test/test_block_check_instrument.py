# SPDX-License-Identifier: LGPL-2.1-or-later
"""gui_block_by_tool_check's timing wrappers (BUG-2349): `instrument` wraps, `restore` puts every original back,
also when the row in between raises. Plain CPython: the check's GUI imports are inside its `main`."""
import contextlib
import importlib.util
import sys
import types
import unittest
from pathlib import Path

# Loaded under another name: as `gui_block_by_tool_check` (FoamCADCmd's module name) it would run its GUI `main`.
_spec = importlib.util.spec_from_file_location("blockcheck_under_test",
                                               Path(__file__).resolve().parent / "gui_block_by_tool_check.py")
check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check)


def _fixture_module():
    module = types.ModuleType("blockcheck_fixture")
    exec(  # noqa: S102 - a two-function fixture module
        "def top(x):\n    return x + 1\n"
        "class Tool:\n    def __init__(self):\n        self.n = 0\n    def arm(self):\n        return 'armed'\n"
        "    def __repr__(self):\n        return 'Tool'\n",
        module.__dict__)
    return module


class InstrumentRestoreTests(unittest.TestCase):
    def setUp(self):
        self.module = _fixture_module()
        sys.modules[self.module.__name__] = self.module
        self.addCleanup(sys.modules.pop, self.module.__name__, None)
        self.stages = []

        @contextlib.contextmanager
        def stage(name, owner):
            self.stages.append((name, owner))
            yield

        self.stage = stage

    def originals(self):
        return (self.module.top, self.module.Tool.__init__, self.module.Tool.arm, self.module.Tool.__repr__)

    def test_wrappers_time_each_call_and_restore_puts_the_originals_back(self):
        before = self.originals()
        undo = check.instrument((self.module.__name__,), self.stage, [])
        self.assertEqual(len(undo), 3)                       # top, Tool.__init__, Tool.arm (not __repr__)
        self.assertIsNot(self.module.top, before[0])
        self.assertEqual(self.module.top(1), 2)
        self.assertEqual(self.module.Tool().arm(), "armed")
        self.assertEqual([n for n, _o in self.stages],
                         ["blockcheck_fixture.top", "blockcheck_fixture.Tool.__init__", "blockcheck_fixture.Tool.arm"])
        check.restore(undo)
        self.assertEqual(self.originals(), before)
        self.assertEqual(undo, [])

    def test_a_row_that_raises_still_restores(self):
        before = self.originals()

        def drive():   # the shape of the check's `drive`: wrap inside the row, restore in `finally`
            undo = []
            try:
                check.instrument((self.module.__name__,), self.stage, undo)
                self.module.Tool().arm()
                raise RuntimeError("the row failed")
            finally:
                check.restore(undo)

        with self.assertRaises(RuntimeError):
            drive()
        self.assertEqual(self.originals(), before)


class DocksToCloseTests(unittest.TestCase):
    """BUG-2588: between tools every FoamCAD dock a tool opened is closed, found by objectName."""

    LAYOUT = {"FoamCADRibbon", "FoamCADStructure", "FoamCADProperties", "Python console", ""}

    def test_a_tool_dock_beside_the_options_form_is_closed_too(self):
        visible = self.LAYOUT | {"FoamCADOptions", "FoamCADAssemblyPlace"}
        self.assertEqual(check.docks_to_close(visible, self.LAYOUT), ["FoamCADAssemblyPlace", "FoamCADOptions"])

    def test_the_window_layout_and_stock_docks_stay(self):
        self.assertEqual(check.docks_to_close(self.LAYOUT | {"Report view", "Tree view"}, self.LAYOUT), [])

    def test_a_layout_dock_by_name_stays_and_an_unnamed_dock_is_ignored(self):
        self.assertEqual(check.docks_to_close(["FoamCADStructure", "", "FoamCADRuler"], self.LAYOUT),
                         ["FoamCADRuler"])


class WatchGcTests(unittest.TestCase):
    """b7: stalls of 0.7-2.6 s with no stage and no stack; a collector pass is now named with its generation."""

    def test_a_full_collection_is_recorded(self):
        import gc
        pauses = check.watch_gc(min_ms=0.0)
        try:
            gc.collect()
            start, end, generation = pauses[-1]
            self.assertEqual(generation, 2)
            self.assertLessEqual(start, end)
        finally:
            gc.callbacks.pop()

    def test_short_passes_are_not_recorded(self):
        import gc
        pauses = check.watch_gc(min_ms=1e9)
        try:
            gc.collect()
            self.assertEqual(pauses, [])
        finally:
            gc.callbacks.pop()



_REPRO = """
import gc, os, sys, importlib.util, contextlib, types
from PySide6 import QtWidgets
spec = importlib.util.spec_from_file_location("blockcheck_repro", sys.argv[1])
check = importlib.util.module_from_spec(spec); spec.loader.exec_module(check)
app = QtWidgets.QApplication(sys.argv[:1])
module = types.ModuleType("repro_mod"); sys.modules["repro_mod"] = module
exec("from PySide6 import QtWidgets" + chr(10) + "class W(QtWidgets.QWidget):" + chr(10)
     + "    def eventFilter(self, o, e):" + chr(10) + "        return False" + chr(10)
     + "    def resizeEvent(self, e):" + chr(10) + "        return None" + chr(10), module.__dict__)
stage = lambda name, owner: contextlib.nullcontext()
for i in range(200):
    w = module.W()
    undo = check.instrument(("repro_mod",), stage, [])
    app.installEventFilter(w); w.resize(10 + i, 10); w.show(); app.processEvents()
    check.restore(undo); gc.collect()
    w.resize(20 + i, 20); app.processEvents(); app.removeEventFilter(w); w.close()
print("survived")
"""


class QtOverrideTests(unittest.TestCase):
    """BUG-2594: wrapping a Qt virtual override (eventFilter, resizeEvent) and restoring it freed the wrapper while
    shiboken still called it: an access violation on the next event. Run in a child process: a regression
    crashes the child, not the test runner."""

    def run_repro(self, unsafe):
        import os  # noqa: PLC0415
        import subprocess  # noqa: PLC0415
        try:
            import PySide6  # noqa: F401, PLC0415
        except ImportError:
            self.skipTest("PySide6 is not installed")
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen", FOAMCAD_BLOCK_UNSAFE_INSTRUMENT="1" if unsafe else "0")
        return subprocess.run([sys.executable, "-c", _REPRO, str(Path(check.__file__))], env=env,
                              capture_output=True, text=True, timeout=120)

    def test_qt_overrides_are_not_wrapped(self):
        try:
            from PySide6 import QtCore  # noqa: PLC0415
        except ImportError:
            self.skipTest("PySide6 is not installed")

        class W(QtCore.QObject):
            def eventFilter(self, o, e):  # noqa: N802
                return False

            def helper(self):
                return 1

        self.assertTrue(check.binding_override(W, "eventFilter"))
        self.assertFalse(check.binding_override(W, "helper"))

    def test_instrument_and_restore_around_live_qt_overrides_does_not_crash(self):
        done = self.run_repro(unsafe=False)
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        self.assertIn("survived", done.stdout)

    # open-190 G-N8: the use-after-free the unguarded wrapping caused no longer crashes reliably (PySide6 of this
    # env, 0 crashes in 4 runs), so a crash cannot prove the guard. The guard's effect is checked instead, in a child
    # with and without it: an override shiboken calls is never replaced, and a restored wrapper is kept alive.
    _GUARD = """
import importlib.util, json, sys, types
from PySide6 import QtCore
spec = importlib.util.spec_from_file_location("blockcheck_guard", sys.argv[1])
check = importlib.util.module_from_spec(spec); spec.loader.exec_module(check)
module = types.ModuleType("guard_mod"); sys.modules["guard_mod"] = module
exec("from PySide6 import QtCore" + chr(10) + "class W(QtCore.QObject):" + chr(10)
     + "    def eventFilter(self, o, e):" + chr(10) + "        return False" + chr(10), module.__dict__)
original = module.W.__dict__["eventFilter"]
undo = check.instrument(("guard_mod",), lambda name, owner: None, [])
wrapped = module.W.__dict__["eventFilter"] is not original
kept = len(check._KEPT)
check.restore(undo)
print(json.dumps({"wrapped": wrapped, "kept": len(check._KEPT) - kept}))
"""

    def guard_state(self, unsafe):
        import json  # noqa: PLC0415
        import os  # noqa: PLC0415
        import subprocess  # noqa: PLC0415
        try:
            import PySide6  # noqa: F401, PLC0415
        except ImportError:
            self.skipTest("PySide6 is not installed")
        env = dict(os.environ, QT_QPA_PLATFORM="offscreen", FOAMCAD_BLOCK_UNSAFE_INSTRUMENT="1" if unsafe else "0")
        done = subprocess.run([sys.executable, "-c", self._GUARD, str(Path(check.__file__))], env=env,
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        return json.loads(done.stdout.strip().splitlines()[-1])

    def test_the_guard_leaves_qt_overrides_alone(self):
        self.assertEqual(self.guard_state(unsafe=False), {"wrapped": False, "kept": 0})

    def test_without_the_guard_the_override_is_wrapped_and_freed(self):
        # the BUG-2594 path: what the guarded assertion above catches if the guard is removed
        self.assertEqual(self.guard_state(unsafe=True), {"wrapped": True, "kept": 0})



class WindowTimingTests(unittest.TestCase):
    """BUG-2612: the BUG-2598 row's 1.44 s window had no stall attributed and the wrong phase."""

    MARKS = [("armed", 1.0), ("entered", 2.0), ("settled", 3.0)]

    def test_a_turn_is_placed_by_where_it_ended(self):
        # The turn began before Enter and blocked past it: its cost is the entered phase's, not the armed one's.
        gap, start, end = check.longest_gap([1.0, 1.5, 1.9, 2.5, 2.6], lambda a, b: b - a)
        self.assertEqual((round(gap, 3), start, end), (0.6, 1.9, 2.5))
        self.assertEqual(check.phase_of(end, self.MARKS), "entered->settled")
        self.assertEqual(check.phase_of(start, self.MARKS), "armed->entered")   # the old, start-based label
        self.assertEqual(check.phase_of(None, self.MARKS), "launch->end")

    def test_a_stall_is_placed_by_where_it_ended(self):
        stall = {"at_s": 1.9, "blocked_ms": 600.0}
        self.assertEqual(check.phase_of(check.stall_end(stall), self.MARKS), "entered->settled")
        self.assertIsNone(check.stall_end({"blocked_ms": 5.0}))

    def test_a_block_that_ends_the_window_is_read_after_the_monitor_ticks(self):
        # The monitor logs a block on its first tick after it; that tick only runs while the GUI pumps.
        monitor = types.SimpleNamespace(events=[{"at_s": 0.5, "blocked_ms": 120.0}])
        pumped = []

        def pump(seconds):
            pumped.append(seconds)
            monitor.events.append({"at_s": 1.0, "blocked_ms": 1440.0})   # the block in the window's last turn
            monitor.events.append({"at_s": 2.6, "blocked_ms": 300.0})    # began in the settle pump: not this window's

        events = check.settled_events(monitor, 1, 2.5, pump)
        self.assertEqual(pumped, [check.SETTLE_S])
        self.assertEqual(events, [{"at_s": 1.0, "blocked_ms": 1440.0}])
        self.assertEqual(check.settled_events(None, 0, 2.5, pump), [])

if __name__ == "__main__":
    unittest.main()
