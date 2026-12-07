# SPDX-License-Identifier: LGPL-2.1-or-later
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Distribution"))
import repro_loop  # noqa: E402


class Summarise(unittest.TestCase):
    def test_missing_record_is_a_failed_round_not_a_pass(self):
        out = repro_loop.summarise([{"records": [{"ok": True}]}, None, {"records": []}, {"records": [{"ok": False}]}])
        self.assertEqual((out["passed"], out["failed"]), (1, 3))


if __name__ == "__main__":
    unittest.main()
