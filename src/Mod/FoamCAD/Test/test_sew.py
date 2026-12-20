# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-26: option parsing of CAD.SURFACE.SEW (no FoamCAD needed)."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

try:
    from foamcad.cad import sew
    from foamcad.cad.handlers import GeometryError
    from foamcad.facade.envelope import Quantity
except ImportError as exc:  # pragma: no cover - the kernel side imports FoamCAD lazily
    sew = None
    REASON = str(exc)


def mm(v):
    return Quantity(float(v), "mm")


@unittest.skipIf(sew is None, "sew not importable")
class SewOptions(unittest.TestCase):
    def test_defaults(self):
        self.assertEqual(sew.sew_options({}), {"tolerance": 1e-4, "solid": False, "heal": False})  # OD-10

    def test_tolerance_is_a_length(self):
        self.assertEqual(sew.sew_options({"tolerance": mm(0.01)})["tolerance"], 0.01)
        self.assertAlmostEqual(sew.sew_options({"tolerance": Quantity(0.001, "m")})["tolerance"], 1.0)

    def test_tolerance_refusals(self):
        for bad in (mm(0), mm(-0.1), 0.01):
            with self.assertRaises(GeometryError, msg=repr(bad)) as caught:
                sew.sew_options({"tolerance": bad})
            self.assertIn("CAD.SURFACE.SEW", str(caught.exception))

    def test_flags_must_be_bool(self):
        self.assertTrue(sew.sew_options({"solid": True, "heal": True})["heal"])
        for key in ("solid", "heal"):
            for bad in (1, "yes", None):
                with self.assertRaises(GeometryError) as caught:
                    sew.sew_options({key: bad})
                self.assertIn("true or false", str(caught.exception))

    def test_registered_op(self):
        self.assertEqual(list(sew.SEW_HANDLERS), ["CAD.SURFACE.SEW"])


if __name__ == "__main__":
    unittest.main()
