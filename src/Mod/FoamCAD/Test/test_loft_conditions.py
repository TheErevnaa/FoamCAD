# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-22: CAD.LOFT start/end conditions and guides: pure helpers and validation, without FoamCAD.

`loft_conditions_native_check.py` builds the real lofts.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins are in sys.modules only while this module imports and runs
_STUBS = ModuleStubs({'FoamApp': types.ModuleType('FoamApp')})

with _STUBS:
    from foamcad.cad import loft_conditions as lc  # noqa: E402
    from foamcad.cad.handlers import GeometryError  # noqa: E402
    from foamcad.facade import params  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def ctx(**p):
    return SimpleNamespace(command=SimpleNamespace(command_id=lc.OP, params=p),
                           artifacts=[], warnings=[])


class ParseCondition(unittest.TestCase):
    def test_string_shorthand(self):
        self.assertEqual(lc.parse_condition("Normal", "start"), ("normal", None, 1.0))
        self.assertEqual(lc.parse_condition("g0", "end"), ("g0", None, 1.0))

    def test_tangent_needs_a_face_and_keeps_its_weight(self):
        self.assertEqual(lc.parse_condition({"condition": "tangent", "face": "Body.Face3",
                                             "weight": 2.0}, "start"),
                         ("tangent", "Body.Face3", 2.0))
        with self.assertRaisesRegex(ValueError, "face is required for tangent"):
            lc.parse_condition("tangent", "start")
        with self.assertRaisesRegex(ValueError, "applies to tangent only"):
            lc.parse_condition({"condition": "normal", "face": "Body.Face3"}, "start")

    def test_refusals(self):
        with self.assertRaisesRegex(ValueError, "is not one of"):
            lc.parse_condition("g2", "end")
        with self.assertRaisesRegex(ValueError, "unknown keys tension"):
            lc.parse_condition({"condition": "normal", "tension": 1}, "end")
        with self.assertRaisesRegex(ValueError, "weight does not apply to g0"):
            lc.parse_condition({"condition": "g0", "weight": 2}, "end")
        with self.assertRaisesRegex(ValueError, "must be 'g0', 'normal'"):
            lc.parse_condition(3, "start")


class ChordParams(unittest.TestCase):
    def test_chord_length_parameters(self):
        params, total = lc.chord_params([(0, 0, 0), (0, 0, 30), (0, 40, 30)])
        self.assertEqual(total, 70.0)
        self.assertEqual(params, [0.0, 30 / 70, 1.0])

    def test_coincident_centroids_are_refused(self):
        with self.assertRaisesRegex(ValueError, "share a centroid"):
            lc.chord_params([(0, 0, 0), (0, 0, 0), (0, 0, 9)])


class Validation(unittest.TestCase):
    def test_declared_keys(self):
        for key in ("guides", "start", "end", "samples", "tolerance", "max_degree"):
            self.assertIn(key, params.DECLARED["CAD.LOFT"])

    def test_plain_g0_is_not_conditioned(self):
        self.assertIsNone(lc.conditions_of({}))
        self.assertIsNone(lc.conditions_of({"start": "g0", "end": {"condition": "g0"}}))

    def test_conditions_are_parsed_with_weights(self):
        start, end = lc.conditions_of({"start": {"condition": "normal", "weight": 2}})
        self.assertEqual(start, ("normal", None, 2.0))
        self.assertEqual(end, ("g0", None, 1.0))

    def test_bad_weight_is_refused(self):
        for bad in (0, -1.0):
            with self.assertRaisesRegex(GeometryError, "weight must be positive"):
                lc.conditions_of({"start": {"condition": "normal", "weight": bad}})

    def test_conditions_refuse_part_loft_options(self):
        specs = lc.conditions_of({"start": "normal"})
        for key, value in (("ruled", True), ("closed", True), ("max_degree", 7),
                           ("normalize", {"tolerance": 1}), ("samples", 8)):
            with self.assertRaisesRegex(GeometryError, f"{key} do not apply with start/end"):
                lc.conditioned_loft(ctx(sections=["A", "B"], start="normal", **{key: value}),
                                    [], specs)

    def test_guides_refuse_solid_and_conditions(self):
        for key, value in (("solid", True), ("start", "normal"), ("ruled", True),
                           ("normalize", {"tolerance": 1})):
            with self.assertRaisesRegex(GeometryError, f"{key} do not apply with guides"):
                lc.guided_loft(ctx(sections=["A", "B"], guides=["G"], **{key: value}))
        with self.assertRaisesRegex(GeometryError, "at least two sections"):
            lc.guided_loft(ctx(sections=["A"], guides=["G"]))


if __name__ == "__main__":
    unittest.main()
