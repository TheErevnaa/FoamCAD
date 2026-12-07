# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 BUG-2235: the pool worker's parent-liveness check, against a fake parent process."""
import subprocess
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.sched import parent_watch  # noqa: E402


class ParentWatch(unittest.TestCase):
    def setUp(self):
        self.parent = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        self.addCleanup(self._reap)

    def _reap(self):
        if self.parent.poll() is None:
            self.parent.kill()
        self.parent.wait()

    def test_handle_follows_the_parent(self):
        handle = parent_watch.ParentHandle(self.parent.pid)
        self.addCleanup(handle.close)
        self.assertFalse(handle.gone())
        self.parent.kill()
        self.parent.wait()
        self.assertTrue(handle.gone())

    def test_watch_fires_once_after_the_parent_ends(self):
        fired = threading.Event()
        parent_watch.watch_parent(self.parent.pid, fired.set, poll=0.02)
        self.assertFalse(fired.wait(0.3), "fired while the parent was alive")
        self.parent.kill()
        self.parent.wait()
        self.assertTrue(fired.wait(5.0), "did not notice the parent ending")

    def test_a_parent_that_is_already_gone_fires_at_once(self):
        self.parent.kill()
        self.parent.wait()
        fired = threading.Event()
        parent_watch.watch_parent(self.parent.pid, fired.set, poll=0.02)
        self.assertTrue(fired.wait(5.0))

    def test_parent_pid_from_environment(self):
        self.assertEqual(parent_watch.parent_pid_from_environment({parent_watch.ENV: "1234"}), 1234)
        for bad in ({}, {parent_watch.ENV: ""}, {parent_watch.ENV: "x"}, {parent_watch.ENV: "-3"}):
            self.assertIsNone(parent_watch.parent_pid_from_environment(bad))


if __name__ == "__main__":
    unittest.main()
