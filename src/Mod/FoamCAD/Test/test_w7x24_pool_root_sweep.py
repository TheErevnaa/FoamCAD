# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2248 (W7-X24): foamcad-sched-* folders must not outlive FoamCAD.

`JobHost.shutdown` waits for the pool folder to be deleted (a daemon thread alone died at exit with the folder still
there), the folder name carries the owner pid, and `start_pool` sweeps folders whose owner is gone. Plain CPython."""
import ast
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from Host import worker_pool as wp  # noqa: E402

_JOB_HOST = Path(__file__).resolve().parents[1] / "Gui" / "job_host.py"


class SweepTests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix="w7x24-sweep-"))

    def tearDown(self):
        import shutil
        shutil.rmtree(self.temp, ignore_errors=True)

    def _folder(self, name, age=0.0):
        path = self.temp / name
        (path / "pw-p0" / "tmp").mkdir(parents=True)
        (path / "budget.sqlite").write_bytes(b"x")
        if age:
            stamp = time.time() - age
            os.utime(path, (stamp, stamp))
        return path

    def test_prefix_names_the_owner(self):
        self.assertEqual(wp.root_prefix(1234), "foamcad-sched-1234-")
        self.assertEqual(wp.root_prefix(), "foamcad-sched-%d-" % os.getpid())
        self.assertEqual(wp._owner_pid("foamcad-sched-1234-ab_c9"), 1234)
        self.assertIsNone(wp._owner_pid("foamcad-sched-z68bxu_g"))

    def test_dead_owner_is_swept_live_owner_kept(self):
        dead = self._folder("foamcad-sched-111-aaaa")
        live = self._folder("foamcad-sched-222-bbbb")
        mine = self._folder(wp.root_prefix() + "cccc")
        other = self._folder("unrelated-111-x")
        counts = wp.sweep_stale_roots(self.temp, alive=lambda pid: pid == 222)
        self.assertFalse(dead.exists())
        self.assertTrue(live.exists())
        self.assertTrue(mine.exists())        # this process's own folder is never touched
        self.assertTrue(other.exists())
        self.assertEqual(counts["removed"], 1)
        self.assertFalse(any(p.name.startswith(wp.DEAD_PREFIX) for p in self.temp.iterdir()))

    def test_legacy_names_need_age(self):
        old = self._folder("foamcad-sched-z68bxu_g", age=2 * wp.LEGACY_MIN_AGE)
        fresh = self._folder("foamcad-sched-q1w2e3r4")
        wp.sweep_stale_roots(self.temp, alive=lambda pid: True)
        self.assertFalse(old.exists())
        self.assertTrue(fresh.exists())

    def test_half_deleted_folder_is_finished(self):
        half = self._folder(wp.DEAD_PREFIX + "0123")
        wp.sweep_stale_roots(self.temp, alive=lambda pid: True)
        self.assertFalse(half.exists())

    @unittest.skipUnless(os.name == "nt", "Windows refuses to rename a folder with an open file")
    def test_folder_in_use_is_left_alone(self):
        busy = self._folder("foamcad-sched-333-dddd")
        with open(busy / "budget.sqlite", "rb"):
            counts = wp.sweep_stale_roots(self.temp, alive=lambda pid: False)
            self.assertTrue((busy / "budget.sqlite").exists())
        self.assertEqual(counts["busy"], 1)

    def test_real_liveness_check(self):
        import subprocess
        child = subprocess.Popen([sys.executable, "-c", "pass"])
        child.wait()
        dead = self._folder("foamcad-sched-%d-eeee" % child.pid)
        live = self._folder("foamcad-sched-%d-ffff" % os.getppid()) if os.getppid() > 0 else None
        wp.sweep_stale_roots(self.temp)
        self.assertFalse(dead.exists())
        if live is not None:
            self.assertTrue(live.exists())


class JobHostSourceTests(unittest.TestCase):
    """job_host imports FoamApp/FoamGui/Qt, so its wiring is checked on the source."""

    def setUp(self):
        self.tree = ast.parse(_JOB_HOST.read_text(encoding="utf-8"))

    def _method(self, name):
        for node in ast.walk(self.tree):
            if isinstance(node, ast.FunctionDef) and node.name == name:
                return ast.unparse(node)
        self.fail("no %s" % name)

    def test_shutdown_waits_for_the_folder(self):
        body = self._method("shutdown")
        self.assertIn("discard_root(", body)
        self.assertIn("wait=True", body)

    def test_start_pool_names_owner_and_sweeps(self):
        body = self._method("start_pool")
        self.assertIn("mkdtemp(prefix=root_prefix())", body)
        self.assertIn("sweep_stale_roots", body)


if __name__ == "__main__":
    unittest.main()
