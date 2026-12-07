"""BUG-1020: a single lump that folds through itself is rebuilt by splitting its faces and re-classifying them.

Plain CPython: the geometry (generalFuse, winding numbers, sewing) is exercised by fold_repair_native_check.py; here the
decision rule and the wiring are checked.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.prep import repair_extra as RE  # noqa: E402


class FragmentRule(unittest.TestCase):
    def test_boundary_between_inside_and_outside_is_kept(self):
        self.assertEqual(RE.fragment_decision(1.0, 0.0), (True, True))  # outside is on the minus side: the normal points in, so flip
        self.assertEqual(RE.fragment_decision(0.0, 1.0), (True, False))  # outside on the plus side: keep as is

    def test_interior_and_exterior_fragments_are_dropped(self):
        self.assertEqual(RE.fragment_decision(2.0, 1.0)[0], False)   # inside the fold, both sides covered
        self.assertEqual(RE.fragment_decision(0.0, 0.0)[0], False)
        self.assertEqual(RE.fragment_decision(-1.0, 0.0)[0], False)  # the inverted loop is not material

    def test_a_double_covered_side_still_bounds_a_single_one(self):
        self.assertEqual(RE.fragment_decision(2.0, 0.0)[0], True)

    def test_near_half_is_ambiguous(self):
        self.assertIsNone(RE.fragment_decision(0.5, 0.0))


class Wiring(unittest.TestCase):
    def test_single_lump_goes_to_the_fold_rebuild(self):
        calls = []
        saved = (RE._components, RE.resolve_folded_lump)
        RE._components = lambda faces: [list(faces)]
        RE.resolve_folded_lump = lambda solid: calls.append(solid) or "rebuilt"

        class Fake:
            Faces = [object(), object()]
        try:
            self.assertEqual(RE.resolve_self_intersection(Fake()), "rebuilt")
        finally:
            RE._components, RE.resolve_folded_lump = saved
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main()
