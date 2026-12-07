# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1751/1632 (PLAN-015 W4 H-8): atomic stack snapshots and the out-of-process native hang watcher."""
import importlib.util
import os
import subprocess
import sys
import tempfile
import threading
import types
import time
import unittest
from pathlib import Path

GUI = Path(__file__).resolve().parent.parent / "Gui"


def _load(name):  # test-hygiene-ok: registers the real module it has just loaded from its file under a private name, as an import would
    spec = importlib.util.spec_from_file_location("h8_" + name, GUI / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


stall_monitor = _load("stall_monitor")
native_stacks = _load("native_stacks")


class TestSnapshot(unittest.TestCase):
    def test_snapshot_names_the_functions_of_another_thread(self):
        stop = threading.Event()

        def marker_function_for_snapshot():
            stop.wait(5)

        worker = threading.Thread(target=marker_function_for_snapshot)
        worker.start()
        time.sleep(0.1)
        try:
            text = stall_monitor.snapshot_thread_stack(worker.ident)
        finally:
            stop.set()
            worker.join()
        self.assertIsNotNone(text)
        self.assertIn("marker_function_for_snapshot", text)
        # oldest call first, like traceback.format_stack: the bootstrap precedes the function
        self.assertLess(text.index("_bootstrap"), text.index("marker_function_for_snapshot"))
        self.assertIn(", in ", text)

    def test_unknown_thread_is_none_and_all_threads_is_a_dict(self):
        self.assertIsNone(stall_monitor.snapshot_thread_stack(1))
        stacks = stall_monitor.snapshot_thread_stack(None, all_threads=True)
        self.assertIn(threading.get_ident(), stacks)

    def test_the_watcher_no_longer_walks_frames_with_traceback(self):
        import ast

        calls = set()
        for node in ast.walk(ast.parse((GUI / "stall_monitor.py").read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                calls.add(node.func.attr)
        self.assertNotIn("format_stack", calls)
        self.assertNotIn("_current_frames", calls)


class TestNoInProcessFrameWalkByDefault(unittest.TestCase):
    """BUG-1751/1632: crash dump 2026-10-24 22:15 faulted in faulthandler's dump_frame called from the monitor's
    watcher thread. The in-process Python stack sampler must be opt-in (FOAMCAD_STALL_STACKS=1)."""

    def _monitor(self):
        monitor = stall_monitor.StallMonitor(clock=lambda: 0.0, hang_ms=5000.0)
        monitor._gui_ident = threading.get_ident()
        return monitor

    def test_default_monitor_never_reads_another_threads_frames(self):
        calls = []
        real = stall_monitor.snapshot_thread_stack
        stall_monitor.snapshot_thread_stack = lambda *a, **k: calls.append(a) or {}
        try:
            self.assertFalse(self._monitor().stacks)
            monitor = self._monitor()
            monitor.observe(0.0)
            record = monitor.check_hang(7.0)
        finally:
            stall_monitor.snapshot_thread_stack = real
        self.assertEqual(calls, [])
        self.assertEqual(record["kind"], "hang")
        self.assertEqual(record["gui_stack"], "")
        self.assertEqual(record["threads"], {})

    def test_opt_in_still_samples(self):
        monitor = self._monitor()
        monitor.stacks = True
        monitor.observe(0.0)
        self.assertIn("test_opt_in_still_samples", monitor.check_hang(7.0)["gui_stack"])

    def test_the_heartbeat_timer_is_coarse_unless_precise_is_requested(self):
        """BUG-1750/1761/1762: the 20 ms Precise timer's WINMM thread is one of the two threads stuck in the Qt mutex."""
        import ast

        source = (GUI / "stall_monitor.py").read_text(encoding="utf-8")
        start = next(node for node in ast.walk(ast.parse(source)) if isinstance(node, ast.FunctionDef) and node.name == "start"
                     and any(isinstance(n, ast.Attribute) and n.attr == "setTimerType" for n in ast.walk(node)))
        text = ast.get_source_segment(source, start)
        self.assertIn("PreciseTimer if precise else QtCore.Qt.CoarseTimer", text)
        self.assertIn('== "precise"', text)

    def test_environment_switch(self):
        old = os.environ.get("FOAMCAD_STALL_STACKS")
        try:
            os.environ["FOAMCAD_STALL_STACKS"] = "1"
            self.assertTrue(stall_monitor.StallMonitor().stacks)
            os.environ.pop("FOAMCAD_STALL_STACKS")
            self.assertFalse(stall_monitor.StallMonitor().stacks)
        finally:
            if old is not None:
                os.environ["FOAMCAD_STALL_STACKS"] = old


class TestFaceHideGuiObserverDoesNotReadObjectInTheSignal(unittest.TestCase):
    """BUG-1823: ``vobj.Object`` inside slotChangedObject faulted 2060 times (every access violation in the fault logs)
    and a wrapper built from a stale pointer corrupts the heap. The read is deferred until the signal has returned."""

    def setUp(self):
        sys.path.insert(0, str(GUI.parent))
        from Gui import face_hide  # noqa: PLC0415

        self.face_hide = face_hide
        self.deferred = []
        view = types.SimpleNamespace(defer=self.deferred.append, scheduled=[],
                                     schedule=lambda obj: view.scheduled.append(obj))
        self.view = view
        self.tracked = types.SimpleNamespace(Name="Box")
        self.observer = types.SimpleNamespace(view=view, _has_state=lambda obj: obj is self.tracked)
        self.gui = face_hide._GuiObserver(self.observer)

    def _vobj(self, reads, fail=False):
        outer = self

        class VObj:
            @property
            def Object(self):  # noqa: N802
                reads.append("read")
                if fail:
                    raise ReferenceError("This object is already deleted")
                return outer.tracked

        return VObj()

    def test_the_object_is_not_read_inside_the_signal(self):
        reads = []
        self.gui.slotChangedObject(self._vobj(reads), "ShapeAppearance")
        self.assertEqual(reads, [], "vobj.Object was read inside the signal")
        self.assertEqual(len(self.deferred), 1)
        self.deferred[0]()
        self.assertEqual(reads, ["read"])
        self.assertEqual(self.view.scheduled, [self.tracked])

    def test_a_burst_is_one_flush_and_each_view_provider_is_read_once(self):
        reads = []
        vobj = self._vobj(reads)
        for prop in ("ShapeAppearance", "Transparency", "DisplayMode"):
            self.gui.slotChangedObject(vobj, prop)
        self.assertEqual(len(self.deferred), 1)
        self.deferred[0]()
        self.assertEqual(reads, ["read"])

    def test_other_properties_are_ignored_and_a_deleted_view_provider_is_skipped(self):
        reads = []
        self.gui.slotChangedObject(self._vobj(reads), "Label")
        self.assertEqual(self.deferred, [])
        self.gui.slotChangedObject(self._vobj(reads, fail=True), "ShapeColor")
        self.deferred[0]()  # must not raise
        self.assertEqual(self.view.scheduled, [])


def _python():
    """A real python.exe. Under FoamCADCmd ``sys.executable`` is FoamCADCmd.exe, which does not take ``-I -c`` (the
    product's watcher launcher looks beside ``sys.exec_prefix`` the same way: stall_monitor)."""
    candidates = [os.path.join(sys.exec_prefix, "python.exe"), os.path.join(os.path.dirname(sys.executable), "python.exe"),
                  sys.executable]
    return next(c for c in candidates if os.path.isfile(c))


@unittest.skipUnless(sys.platform == "win32", "dbghelp stack walker")
class TestNativeWatcher(unittest.TestCase):
    def test_dump_walks_every_thread_of_a_live_process(self):
        child = subprocess.Popen([_python(), "-I", "-c", "import time; time.sleep(30)"])
        try:
            time.sleep(1.0)
            lines = []
            count = native_stacks.dump(child.pid, lines.append)
        finally:
            child.kill()
        self.assertGreaterEqual(count, 1)
        self.assertTrue(any(line.startswith("--- thread") for line in lines))
        self.assertTrue(any("ntdll!" in line for line in lines))

    def test_watch_dumps_once_when_the_beat_goes_stale_and_exits_with_the_process(self):
        with tempfile.TemporaryDirectory() as tmp:
            beat, out = os.path.join(tmp, "x.beat"), os.path.join(tmp, "x.native.txt")
            Path(beat).write_text("1")
            old = time.time() - 30
            os.utime(beat, (old, old))
            child = subprocess.Popen([_python(), "-I", "-c", "import time; time.sleep(30)"])
            watcher = subprocess.Popen([_python(), "-I", str(GUI / "native_stacks.py"), "--watch",
                                        str(child.pid), beat, out, "5"])
            try:
                deadline = time.time() + 40
                while time.time() < deadline and not (os.path.exists(out) and "=== end" in Path(out).read_text()):
                    time.sleep(0.5)
                text = Path(out).read_text()
                self.assertIn("native stacks of pid %d" % child.pid, text)
                self.assertEqual(text.count("=== native stacks"), 1, "one dump per episode")
            finally:
                child.kill()
            self.assertEqual(watcher.wait(timeout=20), 0, "the watcher exits when the target does")


class TestAbortDumpContract(unittest.TestCase):
    """BUG-1632: 0xC0000409 (abort / terminate / invalid parameter) must leave a dump. Live proof:
    ``Distribution/crash_dump_evidence.py --mode abort --mode terminate``."""

    def setUp(self):
        self.source = (GUI.parents[2] / "Main" / "MainGui.cpp").read_text(encoding="utf-8")

    def test_handlers_are_installed_with_the_dump_writer(self):
        init = self.source[self.source.index("void InitMiniDumpWriter(const std::string& filename)"):]
        for needle in ("std::signal(SIGABRT, FoamCADAbortSignalHandler)", "std::set_terminate(FoamCADTerminateHandler)",
                       "_set_invalid_parameter_handler(FoamCADInvalidParameterHandler)"):
            self.assertIn(needle, init)

    def test_every_handler_dumps_with_the_fast_fail_code(self):
        body = self.source[self.source.index("static void FoamCADWriteAbortDump"):]
        self.assertIn("0xC0000409L", body.split("\n}\n", 1)[0])
        self.assertIn("WriteFoamCADMiniDump(&ep, what)", body.split("\n}\n", 1)[0])
        # R3-C (BUG-2070): the SIGABRT handler writes the one dump; terminate and invalid-parameter route to abort()
        # so a death writes exactly one dump, not two.
        start = self.source.index("static void FoamCADAbortSignalHandler")
        self.assertIn("FoamCADWriteAbortDump(", self.source[start:self.source.index("\n}\n", start)])
        for name in ("FoamCADTerminateHandler", "FoamCADInvalidParameterHandler"):
            start = self.source.index("static void " + name)
            self.assertIn("std::abort()", self.source[start:self.source.index("\n}\n", start)])

    def test_the_trigger_and_evidence_runner_know_the_new_modes(self):
        trigger = (GUI.parent / "Test" / "crash_dump_trigger.py").read_text(encoding="utf-8")
        runner = (GUI.parent / "Distribution" / "crash_dump_evidence.py").read_text(encoding="utf-8")
        for mode in ("abort", "terminate"):
            self.assertIn('MODE == "%s"' % mode, trigger)
            self.assertIn('"%s": (0xC0000409' % mode, runner)


if __name__ == "__main__":
    unittest.main()
