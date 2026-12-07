# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-925: the edge count every loft section is brought to (pure; the split is native)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import loft_conditions as lc  # noqa: E402


class EdgeTarget(unittest.TestCase):
    def test_largest_count_wins(self):
        self.assertEqual(lc.edge_target([4, 1, 6]), 6)

    def test_all_single_edges_stay_single(self):
        self.assertEqual(lc.edge_target([1, 1]), 1)

    def test_empty(self):
        self.assertEqual(lc.edge_target([]), 0)


if __name__ == "__main__":
    unittest.main()
