# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3850 (dump crash-27716): fault.log's faulthandler must not walk other threads on Windows.

faulthandler runs on every first-chance access violation on Windows; with all_threads it read other
threads' running Python frames without the GIL and faulted inside python314's traceback writer.
"""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from foamcad.support.diagnostics import fault_log_all_threads  # noqa: E402


class FaultLogThreads(unittest.TestCase):
    def test_windows_writes_the_faulting_thread_only(self):
        self.assertFalse(fault_log_all_threads("win32"))
        self.assertTrue(fault_log_all_threads("linux"))

    def test_init_uses_the_rule(self):
        text = (ROOT / "Init.py").read_text(encoding="utf-8")
        self.assertIn("all_threads=_fault_log_all_threads(sys.platform)", text)
        self.assertNotIn("_faulthandler.enable(file=FoamApp.__foamcad_fault_log__, all_threads=True)", text)


if __name__ == "__main__":
    unittest.main()
