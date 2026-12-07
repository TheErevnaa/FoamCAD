# SPDX-License-Identifier: LGPL-2.1-or-later
"""A2-08: PREP.FIX on some instances of a finding -- the selection and refusal rules (plain CPython).

The geometry (one sliver fixed, the other still reported by a re-analyse; undo) is in
Test/prep_fix_instances_check.py, under FoamCADCmd.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.facade.param_spec import SPEC  # noqa: E402
from foamcad.facade.params import check  # noqa: E402
from foamcad.prep import checkfix  # noqa: E402

SLIVERS = {"id": "GEOM.SLIVER_FACES", "severity": "warning", "evidence": {"count": 2, "faces": [4, 6]}}
SHORT = {"id": "GEOM.SHORT_EDGES", "severity": "warning", "evidence": {"count": 2, "edges": [12, 13]}}
FREE = {"id": "GEOM.FREE_EDGES", "severity": "blocking_error", "evidence": {"count": 2, "edges": [1, 2]}}
INVALID = {"id": "GEOM.INVALID_SHAPE", "severity": "blocking_error", "evidence": {"faces": 6}}
OPEN = {"id": "GEOM.OPEN_SHELL", "severity": "blocking_error", "evidence": {"solids": 0}}
FINDINGS = [SLIVERS, SHORT, FREE, INVALID, OPEN]


def one(finding, element=None):
    return {"finding": finding, "element": element} if element else {"finding": finding}


class SelectInstances(unittest.TestCase):
    def test_instances_are_the_elements_check_steps_through(self):
        self.assertEqual(checkfix.instances_of(SLIVERS), ["Face4", "Face6"])
        self.assertEqual(checkfix.instances_of(INVALID), [None])  # a count is not a list of elements

    def test_default_is_no_limit(self):
        self.assertEqual(checkfix.select_instances(FINDINGS), {})

    def test_fix_this_one(self):
        limits = checkfix.select_instances(FINDINGS, [one("GEOM.SLIVER_FACES", "Face4")])
        self.assertEqual(limits, {"GEOM.SLIVER_FACES": {"fix": {"Face4"}, "leave": {"Face6"}, "only": True}})

    def test_fix_all_except_excluded(self):
        limits = checkfix.select_instances(FINDINGS, exclude=[one("GEOM.SLIVER_FACES", "Face6")])
        self.assertEqual(limits["GEOM.SLIVER_FACES"], {"fix": {"Face4"}, "leave": {"Face6"}, "only": False})

    def test_a_single_mapping_is_one_instance(self):
        limits = checkfix.select_instances(FINDINGS, one("GEOM.SLIVER_FACES", "Face4"))
        self.assertEqual(limits["GEOM.SLIVER_FACES"]["fix"], {"Face4"})

    def test_every_instance_named_is_no_limit(self):
        self.assertEqual(checkfix.select_instances(
            FINDINGS, [one("GEOM.SLIVER_FACES", "Face4"), one("GEOM.SLIVER_FACES", "Face6")]), {})
        self.assertEqual(checkfix.select_instances(FINDINGS, [one("GEOM.SLIVER_FACES")]), {})

    def test_excluding_a_whole_finding_leaves_nothing_of_it(self):
        limits = checkfix.select_instances(FINDINGS, exclude=[one("GEOM.OPEN_SHELL")])
        self.assertEqual(limits["GEOM.OPEN_SHELL"]["fix"], set())

    def test_unknown_element_is_refused_naming_the_instances(self):
        with self.assertRaises(ValueError) as caught:
            checkfix.select_instances(FINDINGS, [one("GEOM.SLIVER_FACES", "Face9")])
        self.assertIn("Face4, Face6", str(caught.exception))

    def test_unknown_finding_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            checkfix.select_instances(FINDINGS, exclude=[one("GEOM.THIN_GAP")])
        self.assertIn("GEOM.SLIVER_FACES", str(caught.exception))

    def test_element_of_a_whole_body_finding_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            checkfix.select_instances(FINDINGS, [one("GEOM.INVALID_SHAPE", "Face1")])
        self.assertIn("no sub-elements", str(caught.exception))


class CheckLimits(unittest.TestCase):
    ACTIVE = {"GEOM.SLIVER_FACES", "GEOM.SHORT_EDGES", "GEOM.FREE_EDGES", "GEOM.INVALID_SHAPE", "GEOM.OPEN_SHELL"}

    def test_slivers_can_be_limited(self):
        limits = checkfix.select_instances(FINDINGS, [one("GEOM.SLIVER_FACES", "Face4")])
        checkfix.check_limits(FINDINGS, ["small_faces"], limits, {"GEOM.SLIVER_FACES"})

    def test_a_whole_body_stage_refuses_a_partial_limit(self):
        limits = checkfix.select_instances(FINDINGS, exclude=[one("GEOM.FREE_EDGES", "Edge2")])
        with self.assertRaises(checkfix.WholeBodyFix) as caught:
            checkfix.check_limits(FINDINGS, ["sew"], limits, self.ACTIVE)
        self.assertIn("PREP.SEW", str(caught.exception))
        self.assertIn("Edge2", str(caught.exception))

    def test_a_shared_stage_cannot_leave_one_of_its_findings(self):
        limits = checkfix.select_instances(FINDINGS, exclude=[one("GEOM.OPEN_SHELL")])
        with self.assertRaises(checkfix.WholeBodyFix):
            checkfix.check_limits(FINDINGS, ["heal"], limits, self.ACTIVE - {"GEOM.OPEN_SHELL"})

    def test_a_stage_that_does_not_run_is_no_conflict(self):
        limits = checkfix.select_instances(FINDINGS, exclude=[one("GEOM.FREE_EDGES", "Edge2")])
        checkfix.check_limits(FINDINGS, ["small_faces"], limits, self.ACTIVE)

    def test_short_edges_cannot_be_limited(self):
        limits = checkfix.select_instances(FINDINGS, [one("GEOM.SHORT_EDGES", "Edge12")])
        with self.assertRaises(checkfix.WholeBodyFix):
            checkfix.check_limits(FINDINGS, ["small_faces"], limits, {"GEOM.SHORT_EDGES"})

    def test_a_whole_body_edge_pass_refuses_a_sliver_limit(self):
        limits = checkfix.select_instances(FINDINGS, exclude=[one("GEOM.SLIVER_FACES", "Face6")])
        with self.assertRaises(checkfix.WholeBodyFix):
            checkfix.check_limits(FINDINGS, ["small_faces"], limits, self.ACTIVE, edge_pass=True)
        checkfix.check_limits(FINDINGS, ["small_faces"], limits, {"GEOM.SLIVER_FACES"}, edge_pass=True)


class Parameters(unittest.TestCase):
    def test_declared(self):
        self.assertIn("instances", SPEC["PREP.FIX"])
        self.assertIn("exclude", SPEC["PREP.FIX"])
        self.assertIn("faces", SPEC["PREP.REMOVE_SMALL"])

    def test_what_the_check_dock_sends_is_accepted(self):
        check("PREP.FIX", {"target": "Body", "instances": [{"finding": "GEOM.SLIVER_FACES", "element": "Face4"}]})
        check("PREP.FIX", {"target": "Body", "exclude": [{"finding": "GEOM.OPEN_SHELL"},
                                                         {"finding": "GEOM.FREE_EDGES", "element": "Edge2"}]})

    def test_malformed_instance_is_refused(self):
        for bad in ([{"element": "Face4"}], [{"finding": "GEOM.SLIVER_FACES", "element": "Body.Face4"}],
                    [{"finding": "GEOM.SLIVER_FACES", "face": 4}]):
            with self.assertRaises(Exception):
                check("PREP.FIX", {"target": "Body", "exclude": bad})


if __name__ == "__main__":
    unittest.main()
