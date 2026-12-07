# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2248: a closed worker pool's private directory is deleted. Plain CPython (no worker is started)."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))


class DiscardRootTests(unittest.TestCase):
    def test_root_is_removed_after_close(self):
        from Host.worker_pool import WorkerPool

        root = tempfile.mkdtemp(prefix="foamcad-sched-test-")
        pool = WorkerPool(root, Path(sys.executable), Path(root), dict(os.environ), 2, memory_bytes=1 << 28,
                          enforce_os_limits=False)
        (Path(root) / "p0").mkdir()
        (Path(root) / "p0" / "x.txt").write_text("x")
        pool.close(wait=False)
        try:
            thread = pool.discard_root(timeout=20, wait=True)
            self.assertIsNotNone(thread)
            self.assertFalse(Path(root).exists())
            self.assertIsNone(pool.discard_root())          # already gone
        finally:
            import shutil
            shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
