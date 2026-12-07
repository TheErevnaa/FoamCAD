# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1743 (W4 H-9): a copy that differs from src right after a build is judged again after one more build.

Another agent saving a file between the copy step and the integrity check made `locked_build` exit 3 although
nothing was wrong. A real difference (still there after the second build) must keep exiting 3. Plain CPython.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Distribution"))

import locked_build  # noqa: E402

from unittest import mock  # noqa: E402
# BUG-2452: set only while this module runs, not for the whole discover run
_ENV = mock.patch.dict(os.environ, {"FOAMCAD_LOCK_DISABLE": os.environ.get("FOAMCAD_LOCK_DISABLE", "1")})
setUpModule, tearDownModule = _ENV.start, _ENV.stop


class VerifyRetry(unittest.TestCase):
    def run_build(self, verdicts):
        calls, verdicts = [], list(verdicts)
        saved = (locked_build.run_build, locked_build.preflight, locked_build.verify_copies,
                 locked_build.copies_cover_foamcad, locked_build.build_integrity.repair_copies)
        with tempfile.TemporaryDirectory() as tree:
            locked_build.run_build = lambda command, env=None: (calls.append(command), (0, False))[1]
            locked_build.preflight = lambda *a, **k: ({}, None)
            locked_build.verify_copies = lambda *a, **k: verdicts.pop(0)
            locked_build.copies_cover_foamcad = lambda targets: True
            locked_build.build_integrity.repair_copies = lambda *a, **k: []
            try:
                code = locked_build._main(["--build-dir", tree, "FoamCAD"])
            finally:
                (locked_build.run_build, locked_build.preflight, locked_build.verify_copies,
                 locked_build.copies_cover_foamcad, locked_build.build_integrity.repair_copies) = saved
        return code, len(calls)

    def test_a_race_is_cleared_by_one_more_build(self):
        self.assertEqual(self.run_build([False, True]), (0, 2))

    def test_a_real_difference_still_exits_3_after_one_retry(self):
        self.assertEqual(self.run_build([False, False]), (3, 2))

    def test_a_clean_build_is_not_repeated(self):
        self.assertEqual(self.run_build([True]), (0, 1))


if __name__ == "__main__":
    unittest.main()
