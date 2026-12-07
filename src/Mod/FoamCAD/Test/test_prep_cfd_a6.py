# SPDX-License-Identifier: LGPL-2.1-or-later
"""A6 (prep / CFD) pure-Python tests: the Check/Fix scorecard, enclosure templates, region CSV.

Plain CPython: none of this imports FoamCAD.  The geometry behaviour of the same features is in
`prep_cfd_a6_check.py` / `defeature_rules_check.py` (native).
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cfd import enclosure_templates as et  # noqa: E402
from foamcad.prep import checkfix  # noqa: E402
from foamcad.semantic import csv_io  # noqa: E402


def finding(fid, severity="warning"):
    return {"id": fid, "severity": severity, "explanation": fid.lower()}


class Scorecard(unittest.TestCase):
    def test_clean_body_is_ready_and_says_it_is_not_a_mesh_verdict(self):
        card = checkfix.scorecard({"findings": []})
        self.assertTrue(card["ready_for_export"])
        self.assertEqual((card["blockers"], card["warnings"], card["passed"]), (0, 0, card["total"]))
        self.assertIn("does not mesh", card["note"])

    def test_blocking_finding_fails_its_row_and_blocks_export(self):
        card = checkfix.scorecard({"findings": [finding("GEOM.FREE_EDGES", "blocking_error")]})
        closed = next(r for r in card["rows"] if r["key"] == "closed")
        self.assertEqual((closed["status"], closed["fixable"]), ("fail", True))
        self.assertFalse(card["ready_for_export"])
        self.assertEqual(card["blockers"], 1)

    def test_warning_is_not_ready_either_and_unfixable_is_marked(self):
        card = checkfix.scorecard({"findings": [finding("GEOM.THIN_GAP")]})
        row = next(r for r in card["rows"] if r["key"] == "interference")
        self.assertEqual((row["status"], row["fixable"]), ("warn", False))
        self.assertFalse(card["ready_for_export"])

    def test_information_only_keeps_the_row_passing(self):
        card = checkfix.scorecard({"findings": [finding("SCALE.LARGE", "information")]})
        self.assertTrue(card["ready_for_export"])


class Stages(unittest.TestCase):
    def test_stages_run_heal_then_sew_then_small_faces_once_each(self):
        ids = ["GEOM.SHORT_EDGES", "GEOM.FREE_EDGES", "GEOM.INVALID_SHAPE", "GEOM.SLIVER_FACES"]
        self.assertEqual(checkfix.stages_for(ids), ["heal", "sew", "small_faces"])

    def test_a_finding_with_no_automatic_fix_is_refused_by_name(self):
        with self.assertRaises(ValueError) as caught:
            checkfix.stages_for(["GEOM.THIN_GAP"])
        self.assertIn("GEOM.THIN_GAP", str(caught.exception))

    def test_fixable_lists_only_fixable_findings_with_their_operation(self):
        rows = checkfix.fixable([finding("GEOM.NO_SOLID"), finding("GEOM.THIN_GAP")])
        self.assertEqual([(r["id"], r["operation"]) for r in rows], [("GEOM.NO_SOLID", "PREP.SEW")])


class EnclosureTemplates(unittest.TestCase):
    def test_multiples_scale_with_the_flow_length(self):
        m = et.margins_for("external", 200.0)
        self.assertEqual((m["upstream"], m["downstream"], m["side"]), (1000.0, 2000.0, 1000.0))

    def test_ground_template_sits_the_model_on_the_floor(self):
        self.assertEqual(et.margins_for("ground", 50.0)["bottom"], 0.0)

    def test_flow_length_follows_the_flow_axis(self):
        lo, hi = (0.0, 0.0, 0.0), (10.0, 20.0, 30.0)
        self.assertEqual(et.flow_length(lo, hi, "+x"), 10.0)
        self.assertEqual(et.flow_length(lo, hi, "-z"), 30.0)

    def test_a_model_flat_across_the_flow_is_refused_not_given_zero_margins(self):
        with self.assertRaises(ValueError):
            et.flow_length((0, 0, 0), (0, 5, 5), "+x")

    def test_unknown_template_names_the_choices(self):
        with self.assertRaises(ValueError) as caught:
            et.margins_for("cube", 1.0)
        self.assertIn("wind_tunnel", str(caught.exception))

    def test_every_template_defines_every_margin(self):
        for name, table in et.TEMPLATES.items():
            self.assertEqual(set(table), set(et.MARGIN_KEYS), name)


class RegionCsv(unittest.TestCase):
    ROWS = [
        {"sem_id": "S1", "display_name": "Inlet, left", "export_name": "inlet", "role": "inlet", "member_count": 3},
        {"sem_id": "S2", "display_name": 'Wall "A"', "export_name": "wall_a", "role": "wall", "members": 9},
    ]

    def test_round_trip_keeps_commas_and_quotes(self):
        rows, problems = csv_io.parse(csv_io.to_csv(self.ROWS))
        self.assertEqual(problems, [])
        self.assertEqual([r["display_name"] for r in rows], ["Inlet, left", 'Wall "A"'])
        self.assertEqual([r["export_name"] for r in rows], ["inlet", "wall_a"])

    def test_read_only_columns_are_not_returned(self):
        rows, _ = csv_io.parse(csv_io.to_csv(self.ROWS))
        self.assertEqual(set(rows[0]), {"sem_id", "display_name", "export_name"})

    def test_header_without_the_key_is_refused(self):
        rows, problems = csv_io.parse("name,export\nA,b\n")
        self.assertEqual(rows, [])
        self.assertIn("sem_id", problems[0])

    def test_blank_and_duplicate_ids_are_reported_by_line(self):
        _, problems = csv_io.parse("sem_id,display_name\n,A\nS1,B\nS1,C\n")
        self.assertEqual(len(problems), 2)
        self.assertIn("line 2", problems[0])
        self.assertIn("line 4", problems[1])

    def test_bom_and_blank_lines_are_tolerated(self):
        rows, problems = csv_io.parse("﻿sem_id,display_name\n\nS1,A\n")
        self.assertEqual((len(rows), problems), (1, []))


if __name__ == "__main__":
    unittest.main()
