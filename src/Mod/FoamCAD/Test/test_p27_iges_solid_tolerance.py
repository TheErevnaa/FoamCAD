# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3747: an IGES pattern instance sewed closed, but its solid read invalid (edge tolerances above the face's:
"Unorientable") and stayed an open compound. The import now raises the sub-shape tolerances to Precision::Confusion
and accepts the solid when that makes it valid. Plain CPython with a stand-in solid; the real file was probed
headless (K11_circpat_tilt_1 of w5-files/exp_all.iges)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import foamcad.cad  # noqa: E402,F401 - the import order the app uses
from foamcad.prep import handlers as H  # noqa: E402


class _Solid:
    def __init__(self, valid, heals):
        self.valid, self.heals, self.fixed = valid, heals, []

    def isValid(self):  # noqa: N802 - OCCT API
        return self.valid

    def fixTolerance(self, tolerance):  # noqa: N802 - OCCT API
        self.fixed.append(tolerance)
        self.valid = self.heals


class IgesSolidTolerance(unittest.TestCase):
    def test_valid_solid_is_left_alone(self):
        solid = _Solid(True, False)
        self.assertTrue(H._valid_solid(solid))
        self.assertEqual(solid.fixed, [])

    def test_tolerance_fix_makes_the_instance_a_solid(self):
        solid = _Solid(False, True)
        self.assertTrue(H._valid_solid(solid))
        self.assertEqual(solid.fixed, [1e-6])

    def test_solid_still_invalid_is_refused(self):
        self.assertFalse(H._valid_solid(_Solid(False, False)))


if __name__ == "__main__":
    unittest.main()
