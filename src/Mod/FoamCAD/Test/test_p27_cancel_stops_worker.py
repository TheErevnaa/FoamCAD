"""BUG-3757: a cancelled preview or job must end its worker process, and the freed worker must be replaced.

The real pool, supervisor and scheduler cancel path with a worker that only sleeps (D2: no load generator)."""
from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Host import worker_pool as wp  # noqa: E402

_ENTRY = """import os, sys, time
from pathlib import Path
d = Path("tmp").resolve()
(d / "ready.tmp").write_text("")
os.replace(d / "ready.tmp", d / "ready")
time.sleep(120)
"""


def _running(pid) -> bool:
    import ctypes
    k32 = ctypes.WinDLL("kernel32")
    k32.OpenProcess.restype = ctypes.c_void_p
    handle = k32.OpenProcess(0x100000, False, pid)  # SYNCHRONIZE
    if not handle:
        return False
    state = k32.WaitForSingleObject(ctypes.c_void_p(handle), 0)
    k32.CloseHandle(ctypes.c_void_p(handle))
    return state == 0x102


@unittest.skipUnless(sys.platform == "win32", "Windows process API")
class KillEndsTheWorker(unittest.TestCase):
    def test_kill_ends_a_sleeping_worker_and_replaces_it(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            module = Path(tmp) / "module"
            (module / "Host").mkdir(parents=True)
            (module / "Host" / "worker_pool_entry.py").write_text(_ENTRY, encoding="utf-8")
            pool = wp.WorkerPool(Path(tmp) / "root", sys.executable, module, dict(os.environ), 2,
                                 memory_bytes=1 << 30)
            pool.start()
            try:
                self.assertTrue(pool.wait_ready(60.0))
                pid = pool.slots["p0"].pid
                other = pool.slots["p1"].pid
                gone = []
                pool.send("p0", {"kind": "task"}, gone.append)
                pool.kill("p0")
                deadline = time.monotonic() + 10.0
                while _running(pid) and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertFalse(_running(pid), "the cancelled worker is still running")
                self.assertTrue(_running(other), "another worker was ended")
                self.assertTrue(pool.wait_ready(60.0), "no replacement worker")
                self.assertNotEqual(pool.slots["p0"].pid, pid)
                self.assertIsInstance(gone[0], wp.WorkerGone)
            finally:
                pool.close()


if __name__ == "__main__":
    unittest.main()
