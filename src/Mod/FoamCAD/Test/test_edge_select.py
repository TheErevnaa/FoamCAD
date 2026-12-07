# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2516: the `select` rules of CAD.FILLET / CAD.CHAMFER are read into plain JSON values or refused in words.

The geometry side (which edges a rule matches on a rebuilt base) is native: Test/bug2516_fillet_select_native_check.py.
"""

import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from foamcad.cad import edge_select  # noqa: E402
from foamcad.cad.units import mm  # noqa: E402


class TestParse(unittest.TestCase):
    def refused(self, select, words):
        with self.assertRaises(Exception) as caught:
            edge_select.parse("CAD.FILLET", select)
        self.assertIn("CAD.FILLET: select:", str(caught.exception))
        self.assertIn(words, str(caught.exception))

    def test_one_rule_is_normalised(self):
        rules = edge_select.parse("CAD.FILLET", {"curve": " Line ", "direction": "-y", "normals": [0, 0, 2],
                                                  "convexity": "Concave", "radius": mm(3), "count": "all"})
        self.assertEqual(rules, [{"curve": "line", "direction": [-0.0, -1.0, -0.0], "normals": [[0.0, 0.0, 1.0]],
                                  "convexity": "concave", "radius": 3.0, "count": "all"}])
        json.dumps(rules)  # stored on the feature as JSON

    def test_a_list_and_two_normals(self):
        rules = edge_select.parse("CAD.CHAMFER", [{"normals": ["+x", "+Z"]}, {"extreme": [3, 0, 4], "count": 2}])
        self.assertEqual(rules[0]["normals"], [[1.0, 0.0, 0.0], [0.0, 0.0, 1.0]])
        self.assertEqual(rules[1], {"extreme": [0.6, 0.0, 0.8], "count": 2})

    def test_refusals(self):
        self.refused(None, "give one rule")
        self.refused([], "give one rule")
        self.refused([{}], "rule 1 must be a non-empty mapping")
        self.refused({"colour": "red"}, "unknown key(s) ['colour']")
        self.refused({"direction": "w"}, "is not an axis")
        self.refused({"direction": [0, 0, 0]}, "is not a direction")
        self.refused({"normals": ["x", "y", "z"]}, "at most two faces")
        self.refused({"normals": "x"}, "normals must be a list")
        self.refused({"convexity": "flat"}, "convexity must be 'concave' or 'convex'")
        self.refused({"curve": "line", "count": 0}, "count must be a whole number")
        self.refused({"curve": "line", "count": True}, "count must be a whole number")
        self.refused({"count": 2}, "says nothing about the edge")
        self.refused({"radius": 3}, "radius must be a length")

    def test_spec_enums_read_the_module_tables(self):
        self.assertEqual(edge_select.CONVEXITIES, ("concave", "convex"))
        self.assertEqual(edge_select.COUNT_ALL, ("all",))


if __name__ == "__main__":
    unittest.main()
