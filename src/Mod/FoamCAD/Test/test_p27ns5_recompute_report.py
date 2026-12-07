# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 NS3, BUG-3612 / 3866 / 3907: Recompute names the features that still fail instead of "done".

After a sketch edit broke a downstream Fillet or Pull result, Recompute (DOC.RECOMPUTE) reported
"Recompute: done" while the Body kept its stale shape; the payload already listed the invalid features
(plain CPython; fails on 9c2efcde80).
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Gui"))

import result_text as rt  # noqa: E402


def _recompute(invalid):
    return types.SimpleNamespace(command_id="DOC.RECOMPUTE", created=(), modified=["Sketch"], deleted=(),
                                 artifacts=[types.SimpleNamespace(kind="recompute",
                                                                  payload={"recomputed": ["Sketch"],
                                                                           "invalid": invalid})])


class RecomputeReport(unittest.TestCase):
    def test_failing_features_are_named(self):
        line = rt.report_line(_recompute(["Fillet", "PullResult"]))
        self.assertIn("2 still fail to rebuild: Fillet, PullResult", line)
        self.assertNotRegex(line, r": done$")

    def test_a_clean_rebuild_is_done(self):
        self.assertTrue(rt.report_line(_recompute([])).endswith(": done"))


if __name__ == "__main__":
    unittest.main()
