# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4312: Document Recovery must not leak the zip entry streams it checks.

zipios' getInputStream returns a new std::istream the caller owns; each one
holds an open file. At GUI start the recovery check opened one per zip entry of
every stale recovery file and never freed them, so a few large entries filled
the C runtime's 512-stream table and every later C++ file open or save in that
process failed ("Invalid project file", "Failed to open file").
"""
import re
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parents[3]
RECOVERY = SRC / "Gui" / "DocumentRecovery.cpp"


class RecoveryStreamsOwned(unittest.TestCase):
    def test_every_input_stream_is_owned(self):
        text = RECOVERY.read_text(encoding="utf-8")
        calls = re.findall(r"^.*getInputStream\(.*$", text, re.M)
        self.assertGreaterEqual(len(calls), 3, "the recovery checks moved; update this test")
        for line in calls:
            self.assertIn("std::unique_ptr<std::istream>", line, line.strip())


if __name__ == "__main__":
    unittest.main()
