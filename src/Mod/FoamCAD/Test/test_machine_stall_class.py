# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2637: a GUI turn over the bar is classed `machine` or `gui` from the out-of-process watcher's own timing and
machine samples, and a row whose turns over the bar are all the machine's is INCONCLUSIVE, never PASS.
Plain CPython (the sampler test needs Windows)."""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

_MODULE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _MODULE not in sys.path:
    sys.path.insert(0, _MODULE)

from Gui import native_stacks, stall_monitor  # noqa: E402

classify, verdict = stall_monitor.classify_turn, stall_monitor.row_verdict


def sample(t0, t1, late=8.0, starved=(), **machine):
    rec = {"kind": "machine", "from": t0, "at": t1, "polls": 5, "late_ms": late, "starved": [list(s) for s in starved],
           "cpu_pct": 20.0, "avail_mb": 60000, "commit_mb": 90000, "commit_limit_mb": 150000, "disk_queue": 0.5,
           "disk_busy_pct": 10.0, "disk_ms": 8.0}
    rec.update(machine)
    return rec


class ClassifyTurnTests(unittest.TestCase):
    def test_a_quiet_machine_leaves_the_turn_to_the_gui(self):
        found = classify(100.2, 100.9, [sample(99.5, 100.5), sample(100.5, 101.5)])
        self.assertEqual((found["class"], found["reasons"]), ("gui", []))
        self.assertEqual(found["watch"]["samples"], 2)
        self.assertEqual(found["watch"]["late_ms"], 8.0)

    def test_no_watcher_sample_is_never_the_machine(self):
        found = classify(100.0, 101.0, [])
        self.assertEqual(found["class"], "gui")
        self.assertEqual(found["reasons"], ["no watcher sample over the turn"])
        # a sample outside the turn is not evidence for it
        self.assertEqual(classify(100.0, 101.0, [sample(90.0, 91.0, late=20000.0)])["class"], "gui")

    def test_a_starved_watcher_over_the_turn_is_the_machine(self):
        found = classify(100.0, 121.0, [sample(99.8, 121.3, late=21300.0, starved=[(99.9, 121.3, 21200.0)])])
        self.assertEqual(found["class"], "machine")
        self.assertIn("watcher 21200 ms late (bar 1000)", found["reasons"])

    def test_a_starved_span_beside_the_turn_does_not_count(self):
        # the same one-second sample holds a 1.5 s starved wait that ended before the turn began
        rec = sample(98.0, 101.0, late=1500.0, starved=[(98.1, 99.8, 1500.0)])
        self.assertEqual(classify(100.0, 100.8, [rec])["class"], "gui")

    def test_the_bar_is_strictly_over_one_second(self):
        at_bar = sample(99.0, 101.0, late=1000.0, starved=[(99.5, 100.5, 1000.0)])
        self.assertEqual(classify(100.0, 100.7, [at_bar])["class"], "gui")
        over = sample(99.0, 101.0, late=1000.5, starved=[(99.5, 100.5, 1000.5)])
        self.assertEqual(classify(100.0, 100.7, [over])["class"], "machine")

    def test_a_slow_python_stack_read_is_a_starved_watcher(self):
        read = {"kind": "python_stacks", "at": 112.0, "read_ms": 10297.0}
        found = classify(101.0, 112.5, [read])
        self.assertEqual(found["class"], "machine")
        self.assertEqual(found["watch"]["py_read_ms"], 10297.0)
        fast = {"kind": "python_stacks", "at": 103.0, "read_ms": 7.0}
        self.assertEqual(classify(101.0, 103.5, [fast])["class"], "gui")

    def test_saturation_names_each_resource(self):
        cases = {"cpu_pct": (97.0, "system CPU 97 %"), "avail_mb": (800, "available memory 800 MB"),
                 "commit_mb": (143000, "commit 143000 of 150000 MB"), "disk_queue": (12.0, "disk queue 12.0"),
                 "disk_ms": (5400.0, "disk 5400 ms per transfer")}
        for key, (value, reason) in cases.items():
            with self.subTest(key):
                found = classify(100.0, 100.8, [sample(99.5, 100.5, **{key: value})])
                self.assertEqual(found["class"], "machine")
                self.assertEqual(found["reasons"], [reason])

    def test_below_saturation_is_not_the_machine(self):
        found = classify(100.0, 100.8, [sample(99.5, 100.5, cpu_pct=94.9, avail_mb=1024, commit_mb=142000,
                                               disk_queue=9.9, disk_ms=499.0)])
        self.assertEqual(found["class"], "gui")

    def test_the_watch_summary_takes_the_worst_sample(self):
        found = classify(100.0, 102.5, [sample(99.5, 100.5, cpu_pct=50.0, avail_mb=9000, commit_mb=97000),
                                        sample(100.5, 101.5, cpu_pct=70.0, avail_mb=7000, commit_mb=99000),
                                        sample(101.5, 102.5, cpu_pct=60.0, avail_mb=8000, commit_mb=98000)])
        watch = found["watch"]
        self.assertEqual((watch["cpu_pct"], watch["avail_mb"], watch["commit_mb"], watch["commit_limit_mb"]),
                         (70.0, 7000, 99000, 150000))
        self.assertEqual(found["class"], "gui")

    def test_a_sampler_that_read_nothing_is_not_saturation(self):
        empty = sample(99.5, 100.5, cpu_pct=None, avail_mb=None, commit_mb=None, commit_limit_mb=None,
                       disk_queue=None, disk_busy_pct=None, disk_ms=None)
        found = classify(100.0, 100.6, [empty])
        self.assertEqual(found["class"], "gui")
        self.assertIsNone(found["watch"]["cpu_pct"])


def gui_read(at, *frames):
    """A python_stacks read whose GUI thread (id "7") is in ``frames`` (innermost last)."""
    return {"kind": "python_stacks", "at": at, "read_ms": 40.0, "beat_age_s": 0.3, "gui": "7",
            "threads": {"7": [["D:/b/Mod/FoamCAD/Gui/commands.py", 90, "invoke"]] + [list(f) for f in frames]}}


_LOADER = ("<frozen importlib._bootstrap_external>", 954, "FileLoader.get_data")
_LOCK = ("<frozen importlib._bootstrap>", 412, "_ModuleLock.acquire")


class IoStackTests(unittest.TestCase):
    """BUG-2637 (G2 c5a): the GUI thread sampled in file I/O while the disk is saturated and the watcher starved
    250 ms or more is the machine's turn; any other GUI stack under the same machine stays the GUI's."""

    def busy(self, starved_ms=806.4, busy=98.2):
        return sample(100.0, 101.0, late=starved_ms, starved=[(100.1, 100.1 + starved_ms / 1000.0, starved_ms)],
                      disk_busy_pct=busy)

    def test_c5a_an_import_reading_its_file_on_a_saturated_disk_is_the_machine(self):
        for frame in (_LOADER, _LOCK, ("C:/py/Lib/codecs.py", 10, "StreamReader.read"),
                      ("D:/b/Mod/FoamCAD/foamcad/io.py", 5, "stat"), ("x.py", 1, "close"), ("y.py", 2, "open")):
            found = classify(100.0, 102.5, [self.busy(), gui_read(100.6, frame)])
            self.assertEqual(found["class"], "machine", frame)
            self.assertTrue(any(r.startswith("GUI thread in file I/O") for r in found["reasons"]), found)
        found = classify(100.0, 102.5, [self.busy(starved_ms=296.9, busy=98.5), gui_read(100.6, _LOADER)])
        self.assertEqual(found["reasons"], ["GUI thread in file I/O (<frozen importlib._bootstrap_external> "
                                            "FileLoader.get_data), disk 98 % busy, watcher starved 297 ms"])

    def test_a_gui_stack_not_in_file_io_stays_the_gui(self):
        for frame in (("D:/b/Mod/FoamCAD/Gui/section_panel.py", 120, "SectionPanel.build"),
                      ("D:/b/Mod/FoamCAD/foamcad/cad/ops.py", 40, "recompute"),
                      ("<frozen importlib._bootstrap>", 488, "_call_with_frames_removed")):
            self.assertEqual(classify(100.0, 102.5, [self.busy(), gui_read(100.6, frame)])["class"], "gui", frame)
        # an I/O frame below the innermost one is not where the thread is
        stack = gui_read(100.6, _LOADER, ("D:/b/Mod/FoamCAD/Gui/section_panel.py", 120, "SectionPanel.build"))
        self.assertEqual(classify(100.0, 102.5, [self.busy(), stack])["class"], "gui")
        # an I/O stack of another thread is not the GUI thread's
        other = gui_read(100.6)
        other["threads"]["9"] = [list(_LOADER)]
        self.assertEqual(classify(100.0, 102.5, [self.busy(), other])["class"], "gui")

    def test_an_io_stack_without_a_saturated_disk_or_a_starved_watcher_stays_the_gui(self):
        self.assertEqual(classify(100.0, 102.5, [self.busy(busy=94.9), gui_read(100.6, _LOADER)])["class"], "gui")
        self.assertEqual(classify(100.0, 102.5, [self.busy(starved_ms=249.9), gui_read(100.6, _LOADER)])["class"],
                         "gui")
        # a slow stack read is not the watcher starved for this rule
        slow = dict(gui_read(100.6, _LOADER), read_ms=900.0)
        self.assertEqual(classify(100.0, 102.5, [self.busy(starved_ms=20.0), slow])["class"], "gui")
        # a read outside the turn is not evidence for it
        self.assertEqual(classify(100.0, 102.5, [self.busy(), gui_read(110.0, _LOADER)])["class"], "gui")


class RowVerdictTests(unittest.TestCase):
    def test_no_turn_over_the_bar_passes(self):
        self.assertEqual(verdict([], 500.0), "PASS")
        self.assertEqual(verdict([{"ms": 500.0, "class": "machine"}], 500.0), "PASS")

    def test_a_gui_turn_over_the_bar_fails(self):
        self.assertEqual(verdict([{"ms": 612.0, "class": "gui"}], 500.0), "FAIL")
        self.assertEqual(verdict([{"ms": 21000.0, "class": "machine"}, {"ms": 612.0, "class": "gui"}], 500.0),
                         "FAIL")

    def test_only_machine_turns_over_the_bar_is_inconclusive_never_pass(self):
        self.assertEqual(verdict([{"ms": 21000.0, "class": "machine"}, {"ms": 80.0, "class": "gui"}], 500.0),
                         "INCONCLUSIVE")

    def test_an_unclassed_turn_over_the_bar_fails(self):
        self.assertEqual(verdict([{"ms": 700.0}], 500.0), "FAIL")


class SampleFileTests(unittest.TestCase):
    def test_read_keeps_the_records_over_the_window_of_the_kinds_asked(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "w.machine.jsonl")
            rows = [sample(90.0, 91.0), sample(99.0, 100.2), {"kind": "python_stacks", "at": 100.5, "read_ms": 3.0},
                    sample(100.2, 101.2), sample(120.0, 121.0)]
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("\n".join(json.dumps(r) for r in rows) + "\nnot json\n")
            got = stall_monitor.read_machine_samples(path, 100.0, 101.0)
            self.assertEqual([(r["from"], r["at"]) for r in got], [(99.0, 100.2), (100.2, 101.2)])
            both = stall_monitor.read_machine_samples(path, 100.0, 101.0, kinds=("machine", "python_stacks"))
            self.assertEqual(len(both), 3)
            self.assertEqual(stall_monitor.read_machine_samples(os.path.join(tmp, "none"), 0.0, 1.0), [])

    def test_paths_and_command_line(self):
        self.assertEqual(stall_monitor.machine_samples_path("C:/t/foamcad-stall-7.native.txt"),
                         "C:/t/foamcad-stall-7.machine.jsonl")
        with unittest.mock.patch.object(stall_monitor, "diagnostics_dir", return_value="."):
            command = stall_monitor.native_watcher_command("py", "s.py", 1, "b", "x.native.txt", 5.0)
        self.assertEqual(command[command.index("--machine-out") + 1], "x.machine.jsonl")

    def test_the_harness_reads_the_newest_record_time(self):
        spec = importlib.util.spec_from_file_location("blockcheck_2637",
                                                      Path(__file__).resolve().parent / "gui_block_by_tool_check.py")
        check = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(check)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "m.jsonl")
            self.assertEqual(check.newest_at(path), 0.0)
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(json.dumps(sample(1.0, 2.0)) + "\n" + json.dumps(sample(2.0, 3.5)) + "\n{trunc")
            self.assertEqual(check.newest_at(path), 3.5)


class _FakeSampler:
    def sample(self):
        return {"cpu_pct": 12.5, "avail_mb": 1, "commit_mb": 2, "commit_limit_mb": 3, "disk_queue": None,
                "disk_busy_pct": None, "disk_ms": None}


class _FakeProbe:
    def __init__(self, spans):
        self.spans = spans

    def take(self):
        done, self.spans = self.spans, ([], None)
        return done


class WatchMeterTests(unittest.TestCase):
    def test_a_slow_disk_read_is_a_starved_span_and_one_in_flight_counts_so_far(self):
        now = [2000.0]
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "w.machine.jsonl")
            probe = _FakeProbe(([(1999.1, 1999.104)], 1999.5))   # one 4 ms read done, one waiting since 1999.5
            meter = native_stacks.WatchMeter(path, 7, _FakeSampler(), clock=lambda: now[0], probe=probe)
            meter.since = 1999.0
            now[0] = 2003.6
            first = meter.flush()
            self.assertEqual(first["polls"], 0)
            self.assertEqual(first["starved"], [[1999.5, 2003.6, 4100.0]])
            self.assertEqual(first["probe_ms"], 4100.0)
            probe.spans = ([(1999.5, 2004.9)], None)               # the stalled read ends
            now[0] = 2005.0
            second = meter.flush()
            self.assertEqual(second["starved"], [[1999.5, 2004.9, 5400.0]])
            turn = stall_monitor.classify_turn(2001.0, 2004.5, [first, second])
            self.assertEqual(turn["class"], "machine")
            self.assertEqual(turn["watch"]["probe_ms"], 5400.0)
            probe.spans = ([(2005.1, 2005.103)], None)
            now[0] = 2006.1
            self.assertEqual(meter.flush()["starved"], [])

    @unittest.skipUnless(sys.platform == "win32", "CreateFileW / FILE_FLAG_NO_BUFFERING")
    def test_the_disk_probe_reads_this_python(self):
        probe = native_stacks.DiskProbe(sys.executable, period=0.1)
        self.assertTrue(probe.read_once(3))
        done = []
        deadline = time.monotonic() + 10.0  # a loaded disk delays the 0.1 s reads; wait for two, not a fixed 0.5 s
        while len(done) < 2 and time.monotonic() < deadline:
            time.sleep(0.1)
            more, _began = probe.take()
            done.extend(more)
        self.assertGreaterEqual(len(done), 2)
        self.assertTrue(all(end >= start for start, end in done))

    def test_late_waits_become_spans_and_one_line_a_second(self):
        now = [1000.0]
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "w.machine.jsonl")
            meter = native_stacks.WatchMeter(path, 42, _FakeSampler(), clock=lambda: now[0])
            self.assertAlmostEqual(meter.note(1000.0, 0.2, 1000.205), 5.0, places=3)   # an ordinary poll
            self.assertIsNone(meter.flush())                                            # not due yet
            self.assertAlmostEqual(meter.note(1000.2, 0.2, 1000.65), 250.0, places=3)  # a 250 ms late wake
            now[0] = 1001.1
            first = meter.flush()
            self.assertEqual(first["polls"], 2)
            self.assertEqual(first["starved"], [[1000.2, 1000.65, 250.0]])
            self.assertEqual((first["from"], first["at"], first["pid"], first["cpu_pct"]), (1000.0, 1001.1, 42, 12.5))
            meter.note(1001.1, 0.2, 1022.4)   # a starved watcher: written as soon as it runs again
            now[0] = 1022.4
            second = meter.flush()
            self.assertGreater(second["late_ms"], 21000.0)
            with open(path, encoding="utf-8") as handle:
                lines = [json.loads(line) for line in handle]
            self.assertEqual([r["at"] for r in lines], [1001.1, 1022.4])
            self.assertEqual(stall_monitor.classify_turn(1001.5, 1022.0, lines)["class"], "machine")

    @unittest.skipUnless(sys.platform == "win32", "GetSystemTimes / GlobalMemoryStatusEx")
    def test_the_sampler_reads_this_machine(self):
        sampler = native_stacks.MachineSampler()
        time.sleep(0.2)
        got = sampler.sample()
        self.assertTrue(0.0 <= got["cpu_pct"] <= 100.0, got)
        self.assertGreater(got["avail_mb"], 0)
        self.assertGreater(got["commit_limit_mb"], got["commit_mb"] - 1)
        self.assertGreater(got["commit_mb"], 0)
        for key in ("disk_queue", "disk_busy_pct", "disk_ms"):   # PDH PhysicalDisk(*) is on every Windows install
            self.assertIsNotNone(got[key], key)
            self.assertGreaterEqual(got[key], 0.0)


@unittest.skipUnless(sys.platform == "win32", "the watcher process")
class WatcherProcessTests(unittest.TestCase):
    def test_the_watcher_writes_machine_lines_while_the_target_lives(self):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(3)"], stdin=subprocess.DEVNULL)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                beat, out = os.path.join(tmp, "b.beat"), os.path.join(tmp, "o.native.txt")
                with open(beat, "w") as handle:
                    handle.write("x")
                machine = stall_monitor.machine_samples_path(out)
                native_stacks.watch(child.pid, beat, out, 60.0, machine_out=machine)
                with open(machine, encoding="utf-8") as handle:
                    lines = [json.loads(line) for line in handle]
        finally:
            child.wait(10)
        self.assertGreaterEqual(len(lines), 1)
        self.assertTrue(all(r["kind"] == "machine" and r["pid"] == child.pid for r in lines))
        # The watcher's own polling is never a second late. A line over the bar is allowed only where that same line
        # measured the cause: the lateness is its disk probe's read (a busy disk holding one unbuffered read), or the
        # sample shows the machine saturated. A fixed "every line under 1 s" failed whenever the full run held the
        # disk at 100 % (one probe read in flight for 21 s, C2 / INT2 / MERGE-D runs).
        for r in lines:
            if r["late_ms"] < stall_monitor.WATCH_LATE_MS:
                continue
            self.assertIn(r["late_ms"], [s[2] for s in r["starved"]], r)   # recorded as a starved span
            disk = r["probe_ms"] is not None and r["probe_ms"] >= r["late_ms"]
            busy = any(r[key] is not None and r[key] >= bar for key, bar in (
                ("cpu_pct", stall_monitor.CPU_BUSY_PCT), ("disk_busy_pct", stall_monitor.IO_DISK_BUSY_PCT),
                ("disk_queue", stall_monitor.DISK_QUEUE_MAX)))
            self.assertTrue(disk or busy, ("the watcher was late with no measured cause", r))

    def test_a_suspended_watcher_reports_the_starved_span_and_the_turn_is_the_machine(self):
        """The watcher process frozen for 1.6 s (NtSuspendProcess: what a starved machine does to it) writes a line
        whose starved span covers the freeze, and a GUI turn inside the freeze is classed `machine`."""
        import ctypes  # noqa: PLC0415

        # the target lives until the test ends it: a watcher slow to start on a busy machine still sees it
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"], stdin=subprocess.DEVNULL)
        with tempfile.TemporaryDirectory() as tmp:
            beat, out = os.path.join(tmp, "b.beat"), os.path.join(tmp, "o.native.txt")
            with open(beat, "w") as handle:
                handle.write("x")
            machine = stall_monitor.machine_samples_path(out)
            script = os.path.join(_MODULE, "Gui", "native_stacks.py")
            watcher = subprocess.Popen([sys.executable, "-I", script, "--watch", str(child.pid), beat, out, "60",
                                        "--py-after", "2", "--py-out", os.path.join(tmp, "p.jsonl"), "--quiet",
                                        "--machine-out", machine], stdin=subprocess.DEVNULL)
            try:
                end = time.monotonic() + 60.0   # running: its first one-second line is written
                while time.monotonic() < end and not (os.path.exists(machine) and os.path.getsize(machine)):
                    self.assertIsNone(watcher.poll(), "the watcher exited before its first line")
                    time.sleep(0.1)
                self.assertTrue(os.path.exists(machine) and os.path.getsize(machine), "no machine line in 60 s")
                ntdll, k32 = ctypes.WinDLL("ntdll"), ctypes.WinDLL("kernel32")
                k32.OpenProcess.restype = ctypes.c_void_p
                handle = ctypes.c_void_p(k32.OpenProcess(0x0800, False, watcher.pid))  # PROCESS_SUSPEND_RESUME
                frozen_at = time.time()
                ntdll.NtSuspendProcess(handle)
                time.sleep(1.6)
                ntdll.NtResumeProcess(handle)
                thawed_at = time.time()
                k32.CloseHandle(handle)
                time.sleep(1.5)
            finally:
                child.kill()   # the watcher ends with its target
                child.wait(10)
                watcher.wait(10)
            with open(machine, encoding="utf-8") as handle:
                lines = [json.loads(line) for line in handle]
        spans = [s for r in lines for s in r["starved"]]
        self.assertTrue(any(s[2] > 1400.0 and s[0] <= frozen_at + 0.25 and s[1] >= thawed_at - 0.05 for s in spans),
                        (frozen_at, thawed_at, spans))
        turn = stall_monitor.classify_turn(frozen_at + 0.3, frozen_at + 1.0, lines)
        self.assertEqual(turn["class"], "machine", turn)
        quiet = stall_monitor.classify_turn(thawed_at + 0.3, thawed_at + 0.9, lines)
        # after the thaw the watcher is on time again; a turn there is `machine` only for real load the watcher
        # measured (the full discover run, or another session, holds the CPU at 100 %), never for its own lateness
        self.assertFalse([r for r in quiet["reasons"] if r.startswith("watcher")], quiet)
        if not quiet["reasons"]:
            self.assertEqual(quiet["class"], "gui", quiet)


if __name__ == "__main__":
    unittest.main()
