# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1673: source guard for the SoFCSelectionRoot context pruning (the logic itself is native C++)."""
import re
import unittest
from pathlib import Path

SEL = Path(__file__).resolve().parents[3] / "Gui" / "Selection"


class ContextPrune(unittest.TestCase):
    def setUp(self):
        self.cpp = (SEL / "SoFCUnifiedSelection.cpp").read_text(encoding="utf-8")
        self.header = (SEL / "SoFCUnifiedSelection.h").read_text(encoding="utf-8")

    def test_declared_and_defined(self):
        self.assertIn("bool pruneEmptyContexts();", self.header)
        self.assertIn("bool SoFCSelectionRoot::pruneEmptyContexts()", self.cpp)

    def test_prune_only_removes_contexts_with_no_state(self):
        body = self.cpp.split("bool SoFCSelectionRoot::pruneEmptyContexts()")[1].split("\n}\n")[0]
        self.assertRegex(body, r"!ctx->selAll && !ctx->hlAll && !ctx->hideAll")

    def test_called_wherever_a_flag_is_cleared_and_before_the_clear_test(self):
        self.assertGreaterEqual(len(re.findall(r"pruneEmptyContexts\(\);", self.cpp)), 4)
        self.assertIn("bool hadContext = pruneEmptyContexts();", self.cpp)


if __name__ == "__main__":
    unittest.main()
