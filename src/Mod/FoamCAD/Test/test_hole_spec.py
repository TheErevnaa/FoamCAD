# SPDX-License-Identifier: LGPL-2.1-or-later
"""CAD.HOLE parameter validation (TI-B-001, TI-F-006).

Geometry is covered by the headless hole probe; these pin the refusals that
keep a bad Hole dock entry from reaching the kernel.
"""

import unittest

from foamcad.cad.hole import HoleSpec


class HoleSpecTest(unittest.TestCase):
    def error(self, **kwargs):
        kwargs.setdefault("diameter", 6.0)
        return HoleSpec(**kwargs).validate()

    def test_defaults_are_a_simple_through_hole(self):
        spec = HoleSpec(6.0)
        self.assertEqual((spec.hole_type, spec.end_condition), ("simple", "through_all"))
        self.assertIsNone(spec.validate())

    def test_every_type_and_end_condition_is_buildable(self):
        for hole_type, extra in (
            ("simple", {}),
            ("counterbore", {"cbore_diameter": 10.0, "cbore_depth": 5.0}),
            ("countersink", {"csink_diameter": 12.0, "csink_angle": 90.0}),
            ("tapped", {"thread": "M6x1.0"}),
        ):
            for end in ("through_all", "blind", "up_to_next"):
                with self.subTest(hole_type=hole_type, end=end):
                    self.assertIsNone(self.error(hole_type=hole_type, end_condition=end,
                                                 depth=8.0, **extra))

    def test_refusals(self):
        cases = {
            "diameter must be positive": {"diameter": 0.0},
            "unknown hole type": {"hole_type": "spot"},
            "unknown end condition": {"end_condition": "to_surface"},
            "blind hole needs a positive depth": {"end_condition": "blind"},
            "tip angle": {"end_condition": "blind", "depth": 5.0, "tip_angle": 180.0},
            "counterbore diameter": {"hole_type": "counterbore", "cbore_diameter": 6.0, "cbore_depth": 2.0},
            "counterbore depth": {"hole_type": "counterbore", "cbore_diameter": 9.0},
            "countersink diameter": {"hole_type": "countersink", "csink_diameter": 5.0},
        }
        for fragment, kwargs in cases.items():
            with self.subTest(fragment):
                self.assertIn(fragment, self.error(**kwargs) or "")

    def test_types_are_case_insensitive(self):
        self.assertIsNone(self.error(hole_type="Counterbore", end_condition="BLIND", depth=4.0,
                                     cbore_diameter=10.0, cbore_depth=2.0))


if __name__ == "__main__":
    unittest.main()
