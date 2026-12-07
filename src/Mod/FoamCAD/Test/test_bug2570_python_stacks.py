# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2570/2585: a GUI-thread block of about 2 s or more carries every thread's Python stack.

The out-of-process watcher (Gui/native_stacks.py) reads the stacks with CPython's ``_remote_debugging`` when the beat
is ``--py-after`` seconds old, writes one JSON line and a fault.log block; Gui/stall_monitor.py puts the record written
during a stall into the stall event (``stack`` = the GUI thread, ``threads`` = all).
"""
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock

_MODULE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _MODULE not in sys.path:
    sys.path.insert(0, _MODULE)

from Gui import native_stacks, stall_monitor  # noqa: E402

WINDOWS = sys.platform == "win32"
try:
    import _remote_debugging  # noqa: F401
    REMOTE = True
except ImportError:
    REMOTE = False

CHILD = r"""
import sys, threading, time
def worker_loop():
    while True:
        sum(i * i for i in range(1000))
def blocked_in_sleep():
    time.sleep(float(sys.argv[1]))
def blocked_holding_the_gil():
    sum(range(10 ** 9))
threading.Thread(target=worker_loop, name="busy", daemon=True).start()
print(threading.get_ident(), flush=True)
blocked_in_sleep() if sys.argv[2] == "sleep" else blocked_holding_the_gil()
"""


def _child(seconds, mode):
    proc = subprocess.Popen([sys.executable, "-c", CHILD, str(seconds), mode], stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, text=True)
    ident = proc.stdout.readline().strip()
    time.sleep(0.3)  # into the blocking call
    return proc, ident


@unittest.skipUnless(WINDOWS and REMOTE, "Windows with CPython 3.14 _remote_debugging")
class TestPythonStacks(unittest.TestCase):
    def test_every_thread_is_read_from_outside_and_names_the_blocking_frame(self):
        for mode, function in (("sleep", "blocked_in_sleep"), ("gil", "blocked_holding_the_gil")):
            proc, ident = _child(30, mode)
            try:
                for _attempt in range(3):  # a read can race the child's module list, as the watcher allows for
                    stacks = native_stacks.python_stacks(proc.pid)
                    if "error" not in stacks:
                        break
                    time.sleep(0.2)
            finally:
                proc.kill()
                proc.wait()
                proc.stdout.close()
            with self.subTest(mode=mode):
                self.assertNotIn("error", stacks)
                main = stacks["threads"][ident]  # keyed by threading.get_ident() there (the OS thread id)
                self.assertEqual(main[-1][2], function, "the newest frame is the blocking call")
                self.assertEqual(main[0][2], "<module>", "oldest call first")
                self.assertEqual(len(stacks["threads"]), 2, "the worker thread is read too")

    def test_a_process_that_is_gone_is_an_error_not_an_exception(self):
        proc = subprocess.Popen([sys.executable, "-c", "pass"])
        proc.wait()
        self.assertIn("error", native_stacks.python_stacks(proc.pid))

    def test_watch_writes_one_record_and_one_fault_log_block_per_episode(self):
        proc, ident = _child(3.0, "sleep")
        try:
            with tempfile.TemporaryDirectory() as tmp:
                beat, py_out, dump = (os.path.join(tmp, n) for n in ("beat", "py.jsonl", "D"))
                with open(beat, "w") as handle:
                    handle.write("x")
                # BUG-2654: the GUI beats first (the watcher builds its reader then, as in a session), then stops
                # beating; read_ms is the reused read, not the reader's construction (which pages python314.dll
                # from disk and measured the disk under load: 912 ms)
                stop = threading.Timer(0.6, lambda: os.utime(beat, (time.time() - 1.0, time.time() - 1.0)))
                stop.start()
                with unittest.mock.patch.object(native_stacks, "_python_episode",
                                                wraps=native_stacks._python_episode) as episode:
                    native_stacks.watch(proc.pid, beat, os.path.join(tmp, "out.txt"), 60.0, dump_dir=dump,
                                        py_after=0.5, py_out=py_out, gui_thread=ident)  # returns when the child exits after 3 s
                with open(py_out, encoding="utf-8") as handle:
                    records = [json.loads(line) for line in handle]
                with open(os.path.join(dump, "fault.log"), encoding="utf-8") as handle:
                    fault = handle.read()
                native = os.path.exists(os.path.join(tmp, "out.txt"))
        finally:
            proc.kill()
            proc.wait()
            proc.stdout.close()
        self.assertEqual(len(records), 1, "one record per episode, not one per poll")
        self.assertEqual(records[0]["threads"][ident][-1][2], "blocked_in_sleep")
        self.assertIsNotNone(episode.call_args.args[-1], "the episode reused the reader built while beating")
        self.assertLess(records[0]["read_ms"], 100.0)
        self.assertIn("GUI thread blocked", fault)
        self.assertIn("in blocked_in_sleep", fault)
        self.assertIn("--- thread %s (GUI thread)" % ident, fault)
        self.assertEqual(records[0]["gui"], ident)
        self.assertFalse(native, "no native hang dump below hang_s")

    def test_without_py_out_the_watcher_reads_no_python_stacks(self):
        with unittest.mock.patch.object(native_stacks, "_python_episode") as episode, \
                unittest.mock.patch.object(native_stacks, "_alive", side_effect=[True, False]), \
                unittest.mock.patch.object(native_stacks.os.path, "getmtime", return_value=time.time() - 3):
            native_stacks.watch(1, "beat", "out", 60.0, py_after=2.0, py_out=None)
        episode.assert_not_called()


class TestStallRecord(unittest.TestCase):
    def _records(self, tmp, *records):
        path = os.path.join(tmp, "py.jsonl")
        with open(path, "w", encoding="utf-8") as handle:
            for rec in records:
                handle.write(json.dumps(rec) + "\n")
        return path

    def test_the_record_written_during_the_stall_gives_the_gui_stack(self):
        gui = [["D:/x/app.py", 3, "<module>"], ["D:/x/tool.py", 40, "slow_call"]]
        other = [["D:/x/worker.py", 9, "run"]]
        with tempfile.TemporaryDirectory() as tmp:
            path = self._records(
                tmp, {"at": 100.0, "gui": "1", "threads": {"7": [["old.py", 1, "earlier"]]}},
                {"at": 202.0, "gui": "1", "threads": {"7": gui, "8": other}},
                "not json", {"at": 400.0, "gui": "1", "threads": {"7": [["late.py", 1, "later"]]}})
            stack, threads = stall_monitor.remote_stack(path, 7, 200.0, 203.0, {"8": "worker (8)"})
            self.assertEqual(stack, '  File "D:/x/app.py", line 3, in <module>\n'
                                    '  File "D:/x/tool.py", line 40, in slow_call\n')
            self.assertEqual(set(threads), {"7", "worker (8)"})
            self.assertIn("in run", threads["worker (8)"])
            self.assertEqual(stall_monitor.remote_stack(path, 7, 300.0, 310.0), ("", {}), "no record in the window")
            # no GUI thread id in this process (a monitor not started on Qt): the one the watcher was told stands in
            path = self._records(tmp, {"at": 202.0, "gui": "1", "threads": {"1": gui}})
            self.assertIn("slow_call", stall_monitor.remote_stack(path, None, 200.0, 203.0)[0])
        self.assertEqual(stall_monitor.remote_stack(os.path.join(tmp, "gone"), 7, 0, 1), ("", {}))

    def test_a_tick_after_a_long_stall_puts_the_stacks_in_the_event(self):
        clock = [10.0]
        monitor = stall_monitor.StallMonitor(clock=lambda: clock[0], stacks=False)
        monitor._gui_ident = 7
        monitor._last = monitor._beat = 10.0
        with tempfile.TemporaryDirectory() as tmp:
            wall = time.time()
            path = self._records(tmp, {"at": wall - 0.5, "gui": "7", "threads": {
                "7": [["<input>", 1, "<module>"], ["D:/x/tool.py", 40, "slow_call"]]}})
            with unittest.mock.patch.dict(stall_monitor._SHARED, {"py_out": path}):
                clock[0] = 13.0  # a 3 s block
                monitor._tick()
                clock[0] = 13.5  # a 0.5 s stall: under 2 s, no file read
                with unittest.mock.patch.object(stall_monitor, "remote_stack") as read:
                    monitor._tick()
                read.assert_not_called()
        first, second = monitor.events
        self.assertIn("in slow_call", first["stack"])
        self.assertEqual(first["origin"], "console", "classify_origin reads the remote stack")
        self.assertIn("in slow_call", first["threads"]["7"])
        self.assertEqual(second["stack"], "")
        self.assertNotIn("threads", second)

    def test_the_watcher_command_asks_for_python_stacks_unless_turned_off(self):
        with unittest.mock.patch.object(stall_monitor, "diagnostics_dir", return_value="."):
            command = stall_monitor.native_watcher_command("py", "s.py", 1, "b", "base.native.txt", 5.0)
            self.assertEqual(command[command.index("--py-after") + 1], "2.0")
            self.assertEqual(command[command.index("--py-out") + 1], "base.pystacks.jsonl")
            with unittest.mock.patch.dict(os.environ, {"FOAMCAD_PY_STACK_S": "0"}):
                command = stall_monitor.native_watcher_command("py", "s.py", 1, "b", "base.native.txt", 5.0)
            self.assertEqual(command[command.index("--py-after") + 1], "0.0")
            marked = stall_monitor.native_watcher_command("py", "s.py", 1, "b", "o", 5.0, True, gui_thread=42)
        self.assertEqual(marked[-2:], ["--gui-thread", "42"])
        seen = {}
        with unittest.mock.patch.object(native_stacks, "watch", lambda *a: seen.setdefault("args", a) and 0):
            native_stacks._main(command[2:])  # argv as the watcher process sees it: script, --watch, ...
        self.assertEqual(seen["args"][-6:-3], (0.0, "base.pystacks.jsonl", None))
        self.assertEqual(seen["args"][-3], "base.machine.jsonl")   # BUG-2637: --machine-out
        self.assertEqual(seen["args"][-1], 20.0)   # BUG-4411: --start-hang-after

    def test_the_beat_is_touched_every_quarter_second_and_not_on_every_tick(self):
        clock = [0.0]
        monitor = stall_monitor.StallMonitor(clock=lambda: clock[0], stacks=False)
        monitor._last = 0.0
        monitor._beat_file = "beat"
        with unittest.mock.patch.object(stall_monitor.os, "utime") as utime:
            for step in range(50):  # one second of 20 ms ticks: touched at 0.26, 0.52 and 0.78 s
                clock[0] = 0.02 * (step + 1)
                monitor._tick()
        self.assertEqual(utime.call_count, 3)


if __name__ == "__main__":
    unittest.main()
