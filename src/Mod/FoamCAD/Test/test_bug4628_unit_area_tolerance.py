# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4628: the STEP/IGES unit read-back check refused a lofted propeller written in metres.

It read back with 18291.1 mm² against the model's 18293 mm² (0.0104 % off, B-spline rounding), over the old 1e-4
bound. The check must pass that and still refuse a file whose unit was not converted. Plain CPython.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.publish import handlers  # noqa: E402


class UnitAreaTolerance(unittest.TestCase):
    def test_propeller_in_metres_is_accepted(self):
        self.assertFalse(handlers.unit_area_mismatch(18293.0, 18291.1))

    def test_every_unconverted_unit_is_refused(self):
        for factor in (10.0, 25.4, 304.8, 1000.0):  # cm, inch, ft, m written as mm
            self.assertTrue(handlers.unit_area_mismatch(18293.0, 18293.0 * factor ** 2), factor)
            self.assertTrue(handlers.unit_area_mismatch(18293.0, 18293.0 / factor ** 2), factor)


if __name__ == "__main__":
    unittest.main()
