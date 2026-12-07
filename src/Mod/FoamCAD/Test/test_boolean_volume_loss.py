# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2671: the volume bounds a CAD.BOOLEAN.* result must meet before it is committed (plain CPython).

OCCT returned a valid fuse of FoamScan's chair leg seed (198160.86 mm3) and caster stem (7068.58 mm3) that was the
stem alone; the facade reported it valid. `_boolean_volume_problem` names that loss; the runtime check
`bug2671_fuse_tangent_check.py` drives the facade.
"""
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({"FoamApp": types.ModuleType("FoamApp"), "Part": types.ModuleType("Part")})
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

LEG, STEM, OVERLAP = 198160.864535, 7068.583471, 959.5


class VolumeProblemTest(unittest.TestCase):
    def setUp(self):
        from foamcad.cad import handlers

        self.problem = handlers._boolean_volume_problem

    def test_fuse_that_kept_only_the_tool_is_named(self):
        why = self.problem("Part::MultiFuse", STEM, [[LEG], [STEM]])
        self.assertIn("volume was lost", why)
        self.assertIn("198161", why)

    def test_true_fuse_passes(self):
        self.assertIsNone(self.problem("Part::MultiFuse", LEG + STEM - OVERLAP, [[LEG], [STEM]]))
        self.assertIsNone(self.problem("Part::MultiFuse", LEG + STEM, [[LEG], [STEM]]))  # disjoint

    def test_fuse_beyond_the_sum_is_named(self):
        self.assertIn("more than", self.problem("Part::MultiFuse", 1.01 * (LEG + STEM), [[LEG], [STEM]]))

    def test_overlapping_solids_of_one_operand_do_not_trip_the_fuse(self):
        # a compound of two overlapping 100 mm3 solids: its union is under its 200 mm3 sum
        self.assertIsNone(self.problem("Part::MultiFuse", 150.0, [[100.0, 100.0], [10.0]]))

    def test_cut_bounds(self):
        self.assertIsNone(self.problem("Part::Cut", LEG - OVERLAP, [[LEG], [STEM]]))
        self.assertIn("lost", self.problem("Part::Cut", STEM, [[LEG], [STEM]]))
        self.assertIn("more than", self.problem("Part::Cut", LEG + STEM, [[LEG], [STEM]]))

    def test_common_bound(self):
        self.assertIsNone(self.problem("Part::Common", OVERLAP, [[LEG], [STEM]]))
        self.assertIn("more than", self.problem("Part::Common", LEG, [[LEG], [STEM]]))

    def test_slack_and_operands_without_solids(self):
        self.assertIsNone(self.problem("Part::MultiFuse", LEG * (1 - 5e-5), [[LEG], [STEM]]))
        self.assertIsNone(self.problem("Part::MultiFuse", LEG - 50.0, [[LEG], [STEM]], slack_mm3=60.0))
        self.assertIsNone(self.problem("Part::MultiFuse", 0.0, [[LEG], []]))  # a face operand: no bound
        self.assertIsNone(self.problem("Part::Fillet", 0.0, [[LEG], [STEM]]))


if __name__ == "__main__":
    unittest.main()
