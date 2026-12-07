"""PLAN-029 lane D, P29-171: link-array numbering, suppression maths and the spec / handler / matrix rows (plain CPython)."""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from foamcad.cad import link_array as la  # noqa: E402


class LinkArrayNumberingTests(unittest.TestCase):
    def test_linear_numbering_round_trips_through_the_element_order(self):
        count, count2 = 3, 2
        indices = [la.element_index("linear", n, count, count2) for n in range(6)]
        self.assertEqual(sorted(indices), list(range(6)))
        self.assertEqual(indices[:3], [0, 2, 4])  # row 0 (j=0) is every second element: x outer, y inner
        for n in range(6):
            self.assertEqual(la.instance_number("linear", indices[n], count, count2), n)
        self.assertEqual(la.element_index("circular", 4, 6), 4)

    def test_visibility_and_back(self):
        hidden = la.visibility("linear", [4], 3, 2)
        self.assertEqual(hidden.count(False), 1)
        self.assertEqual(la.suppressed_from("linear", hidden, 3, 2), [4])
        self.assertEqual(la.suppressed_from("path", [True, False, True, True, False], 4), [1])  # past the end ignored

    def test_parse_instances(self):
        self.assertEqual(la.parse_instances("2, 5-7"), [2, 5, 6, 7])
        self.assertEqual(la.parse_instances([3, 1, 3]), [1, 3])
        self.assertEqual(la.parse_instances(""), [])
        with self.assertRaises(la.LinkArrayError):
            la.parse_instances("7-5")
        with self.assertRaises(la.LinkArrayError):
            la.parse_instances("two")

    def test_check_suppressed_keeps_the_seed_and_one_instance(self):
        self.assertEqual(la.check_suppressed("linear", [5, 1], 3, 2), [1, 5])
        with self.assertRaises(la.LinkArrayError):
            la.check_suppressed("linear", [0], 3, 2)  # the seed
        with self.assertRaises(la.LinkArrayError):
            la.check_suppressed("circular", [6], 6)  # past the end
        with self.assertRaises(la.LinkArrayError):
            la.check_suppressed("path", [0, 1, 2], 3)  # every instance
        self.assertEqual(la.check_suppressed("point", [0], 3), [0])  # a point array has no seed

    def test_remap_keeps_the_grid_place(self):
        self.assertEqual(la.remap("linear", [1, 4], (3, 2), (4, 2)), [1, 5])
        self.assertEqual(la.remap("linear", [2, 4], (3, 2), (2, 2)), [3])  # column 2 is gone; (1,1) -> 3
        self.assertEqual(la.remap("linear", [4], (3, 2), (3, 1)), [])  # row 1 is gone
        self.assertEqual(la.remap("circular", [3, 7], (8, 1), (6, 1)), [3])

    def test_toggled_and_view_picks(self):
        self.assertEqual(la.toggled([1], [2, 3], True), [1, 2, 3])
        self.assertEqual(la.toggled([1, 2], [2], False), [1])
        picks = ["2.Face6", "4.Edge1", "Face3", "99.Face1"]
        self.assertEqual(la.instances_from_subelements(picks, "linear", 3, 2), [1, 2])


class LinkArraySpecTests(unittest.TestCase):
    def test_every_op_has_a_spec_a_handler_and_a_matrix_row(self):
        from foamcad.facade.param_spec_link import LINK_RULES, LINK_SPEC

        self.assertEqual(set(LINK_SPEC), set(la.LINK_ARRAY_HANDLERS))
        self.assertEqual(set(la.OPERATIONS.values()) | {"CAD.PATTERN.LINK_SUPPRESS", "CAD.PATTERN.LINK_EDIT"},
                         set(LINK_SPEC))
        self.assertLessEqual(set(LINK_RULES), set(LINK_SPEC))
        check = (ROOT / "Test" / "p29_d_link_array_native_check.py").read_text(encoding="utf-8")
        rows = re.search(r'LANE_ROWS = """\\\n(.*?)"""', check, re.S).group(1).strip().splitlines()
        self.assertEqual({row.split(",", 1)[0] for row in rows}, set(LINK_SPEC))
        header = (ROOT / "Resources" / "capability-assurance-matrix.csv").read_text(encoding="utf-8").splitlines()[0]
        for row in rows:
            self.assertEqual(len(row.split(",")), len(header.split(",")), row)

    def test_edit_keys_are_declared(self):
        from foamcad.facade.param_spec_link import LINK_SPEC

        declared = set(LINK_SPEC["CAD.PATTERN.LINK_EDIT"])
        for kind, keys in la.EDIT_KEYS.items():
            self.assertLessEqual(set(keys) | {"array", "expand"}, declared, kind)

    def test_create_keys_match_the_feature_patterns(self):
        from foamcad.facade.param_spec import SPEC
        from foamcad.facade.param_spec_link import LINK_SPEC

        for link, feature in (("CAD.PATTERN.LINK_LINEAR", "CAD.PATTERN.LINEAR"),
                              ("CAD.PATTERN.LINK_CIRCULAR", "CAD.PATTERN.CIRCULAR")):
            shared = set(LINK_SPEC[link]) - {"expand"}
            self.assertLessEqual(shared, set(SPEC[feature]), link)


if __name__ == "__main__":
    unittest.main()
