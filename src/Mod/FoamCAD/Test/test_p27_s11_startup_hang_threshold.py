"""BUG-4411 / Q-A7: until the GUI's first beat the watcher dumps a hang only at 20 s, so the start-up span (InitGui
to the first event turn, ~4.4 s of CPU work, about twice that on a loaded machine) is not dumped as a hang; after the
first beat the normal 5 s threshold applies."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from Gui import native_stacks, stall_monitor  # noqa: E402


class Limit(unittest.TestCase):
    def test_start_up_threshold_until_the_first_beat(self):
        self.assertEqual(native_stacks.hang_limit(5.0, 20.0, started=False), 20.0)

    def test_normal_threshold_after_the_first_beat(self):
        self.assertEqual(native_stacks.hang_limit(5.0, 20.0, started=True), 5.0)

    def test_a_larger_normal_threshold_is_kept_at_start_up(self):
        self.assertEqual(native_stacks.hang_limit(30.0, 20.0, started=False), 30.0)

    @unittest.mock.patch.object(stall_monitor, "diagnostics_dir", return_value=".")
    def test_product_command_passes_20_s(self, _dir):
        command = stall_monitor.native_watcher_command("py", "s.py", 1, "b", "o", 5.0, evidence=False)
        self.assertEqual(command[command.index("--start-hang-after") + 1], "20.0")
        self.assertEqual(command[command.index("o") + 1], "5.0")

    def test_main_reads_the_flag(self):
        seen = {}
        with unittest.mock.patch.object(native_stacks, "watch", lambda *a: seen.update(args=a) or 0):
            native_stacks._main(["x", "--watch", "7", "b", "o", "5", "--start-hang-after", "20"])
        self.assertEqual(seen["args"][-1], 20.0)


def _episodes(touch: bool) -> int:
    """Dump episodes while a sleeping child's beat is 8 s old (threshold 1 s, start-up 20 s); ``touch`` gives it a
    first beat 1 s in and then lets it go silent again."""
    episodes = []
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        with tempfile.TemporaryDirectory() as tmp, \
                unittest.mock.patch.object(native_stacks, "_episode", lambda *a: episodes.append(a)):
            beat = os.path.join(tmp, "b.beat")
            with open(beat, "w", encoding="utf-8") as handle:
                handle.write("x")
            os.utime(beat, (time.time() - 8, time.time() - 8))
            if touch:  # the first beat, already 8 s old again when the watcher next looks
                threading.Timer(1.5, lambda: os.utime(beat, (time.time() - 8, time.time() - 7.9))).start()
            threading.Timer(4.0, child.kill).start()
            native_stacks.watch(child.pid, beat, os.path.join(tmp, "out.txt"), 1.0, start_hang_s=20.0)
    finally:
        child.kill()
        child.wait()
    return len(episodes)


@unittest.skipUnless(sys.platform == "win32", "Windows process API")
class Watch(unittest.TestCase):
    def test_no_dump_in_a_long_start_up(self):
        self.assertEqual(_episodes(touch=False), 0)

    def test_dump_after_the_first_beat(self):
        self.assertEqual(_episodes(touch=True), 1)


if __name__ == "__main__":
    unittest.main()
