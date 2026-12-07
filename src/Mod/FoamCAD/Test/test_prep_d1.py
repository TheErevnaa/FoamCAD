# SPDX-License-Identifier: LGPL-2.1-or-later
"""Wave D1 (prep / heal / defeature) pure-Python tests: the fix stages, Check dock row helpers.

Plain CPython: nothing here imports FoamCAD.  The geometry is in `prep_d1_check.py` (native).
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.prep import checkfix  # noqa: E402


def finding(fid, severity="warning", **evidence):
    return {"id": fid, "severity": severity, "explanation": fid.lower(), "evidence": evidence}


class NewStages(unittest.TestCase):
    def test_topology_findings_have_a_fix_stage_and_the_tool_that_runs_it(self):
        for fid, stage, mode in (("GEOM.NON_MANIFOLD", "manifold", "non_manifold"),
                                 ("GEOM.SELF_INTERSECT", "self_intersect", "self_intersection"),
                                 ("GEOM.OVERLAP", "overlap", "overlap")):
            self.assertEqual(checkfix.FIX_STAGE[fid], stage)
            self.assertEqual(checkfix.STAGE_OPERATION[stage], "PREP.FIX_TOPOLOGY")
            self.assertEqual(checkfix.STAGE_PARAMS[stage], {"mode": mode})

    def test_stage_order_heals_first_and_trims_small_features_last(self):
        order = checkfix.STAGE_ORDER
        self.assertEqual((order[0], order[-1]), ("heal", "small_faces"))
        self.assertLess(order.index("manifold"), order.index("sew"))
        self.assertEqual(checkfix.stages_for(["GEOM.OVERLAP", "GEOM.SHORT_EDGES", "GEOM.NON_MANIFOLD"]),
                         ["manifold", "overlap", "small_faces"])

    def test_a_thin_gap_still_has_no_automatic_fix(self):
        with self.assertRaises(ValueError):
            checkfix.stages_for(["GEOM.THIN_GAP"])

    def test_non_manifold_edges_make_the_closed_row_fail_fixably(self):
        card = checkfix.scorecard({"findings": [finding("GEOM.NON_MANIFOLD", "blocking_error")]})
        closed = next(r for r in card["rows"] if r["key"] == "closed")
        self.assertEqual((closed["status"], closed["fixable"]), ("fail", True))


class CheckRows(unittest.TestCase):
    ROWS = [
        {"id": "GEOM.FREE_EDGES", "severity": "blocking_error", "evidence": {"edges": [3, 4]}},
        {"id": "GEOM.SHORT_EDGES", "severity": "warning", "evidence": {"edges": [7]}},
        {"id": "GEOM.SLIVER_FACES", "severity": "warning", "evidence": {"faces": [2, 5]}},
        {"id": "GEOM.MULTIPLE_SOLIDS", "severity": "information", "evidence": {"solids": 2}},
    ]

    def test_severity_filter_keeps_that_level_and_worse(self):
        ids = lambda level: [r["id"] for r in checkfix.filter_severity(self.ROWS, level)]  # noqa: E731
        self.assertEqual(ids("all"), [r["id"] for r in self.ROWS])
        self.assertEqual(ids("warning"), ["GEOM.FREE_EDGES", "GEOM.SHORT_EDGES", "GEOM.SLIVER_FACES"])
        self.assertEqual(ids("blocking_error"), ["GEOM.FREE_EDGES"])

    def test_an_unknown_level_is_refused_by_name(self):
        with self.assertRaises(ValueError) as caught:
            checkfix.filter_severity(self.ROWS, "loud")
        self.assertIn("loud", str(caught.exception))

    def test_zoom_target_names_the_sub_elements_of_a_finding(self):
        self.assertEqual(checkfix.zoom_target(self.ROWS[0]), ["Edge3", "Edge4"])
        self.assertEqual(checkfix.zoom_target(self.ROWS[2]), ["Face2", "Face5"])
        self.assertEqual(checkfix.zoom_target(self.ROWS[3]), [])

    def test_zoom_target_falls_back_to_the_witness_faces_and_edges_of_interference(self):
        ev = {"faces": [4, 9], "location_mm": [1.0, 2.0, 3.0]}
        self.assertEqual(checkfix.zoom_target({"id": "GEOM.SELF_INTERSECT", "evidence": ev}), ["Face4", "Face9"])
        self.assertEqual(checkfix.zoom_point({"evidence": ev}), (1.0, 2.0, 3.0))
        self.assertIsNone(checkfix.zoom_point({"evidence": {}}))

    def test_zoom_target_ignores_a_count_where_a_list_of_indices_is_expected(self):
        self.assertEqual(checkfix.zoom_target({"id": "GEOM.SHORT_EDGES", "evidence": {"edges": 12, "faces": 3}}), [])

    def test_minimum_feature_is_one_number_for_edge_and_area(self):
        self.assertEqual(checkfix.feature_criteria(0.5), {"min_edge_mm": 0.5, "min_area_mm2": 0.25})
        with self.assertRaises(ValueError):
            checkfix.feature_criteria(0.0)


def _function(path: str, name: str):
    """A module-level pure function of a Gui file, compiled alone (the Gui modules need FoamGui)."""
    import ast  # noqa: PLC0415
    from pathlib import Path  # noqa: PLC0415

    from foamcad.facade import Quantity  # noqa: PLC0415

    text = (Path(__file__).resolve().parents[1] / path).read_text(encoding="utf-8")
    node = next(n for n in ast.parse(text).body if isinstance(n, ast.FunctionDef) and n.name == name)
    namespace = {"Quantity": Quantity}
    exec(compile(ast.Module([node], []), path, "exec"), namespace)  # noqa: S102 - our own source
    return namespace[name]


class PanelParameterTests(unittest.TestCase):
    """The Repair panels' value -> facade-param helpers (R4-B2/m16/B7/m11/m10)."""

    def test_merge_faces_sends_nothing_for_a_zero_angle_and_both_numbers_otherwise(self):
        from foamcad.facade import Quantity  # noqa: PLC0415

        merge_params = _function("Gui/commands_gp7.py", "merge_params")
        self.assertEqual(merge_params({"angular_tolerance": Quantity(0.0, "deg"), "tolerance": Quantity(0.01, "mm")}), {})
        got = merge_params({"angular_tolerance": Quantity(2.0, "deg"), "tolerance": Quantity(0.1, "mm")})
        self.assertEqual(set(got), {"angular_tolerance", "tolerance"})

    def test_remove_small_one_number_overrides_the_other_two(self):
        from foamcad.facade import Quantity  # noqa: PLC0415

        params = _function("Gui/commands.py", "remove_small_params")
        dev = Quantity(1.0, "mm")
        got = params({"min_feature": Quantity(0.5, "mm"), "min_edge": Quantity(9.0, "mm"), "min_area": 3.0,
                      "max_deviation": dev})
        self.assertEqual(set(got), {"min_feature", "max_deviation"})
        got = params({"min_feature": 0.0, "min_edge": Quantity(0.2, "mm"), "min_area": 0.0, "max_deviation": dev})
        self.assertEqual(set(got), {"min_edge", "min_area", "max_deviation"})
        self.assertEqual(got["min_area"].value, 0.0)
        self.assertEqual(set(params({"min_feature": 0.0, "min_edge": 0.0, "min_area": 2.0, "max_deviation": dev})),
                         {"min_area", "max_deviation"})

    def test_topology_gap_limit_travels_only_with_mode_gap(self):
        topology = _function("Gui/commands_repair.py", "topology_params")
        self.assertEqual(topology({"mode": "overlap", "close_gaps": 0.1}), {"mode": "overlap"})
        self.assertEqual(topology({"mode": "gap", "close_gaps": 0.5}), {"mode": "gap", "close_gaps": 0.5})

    def test_fill_holes_zero_means_every_hole(self):
        fill = _function("Gui/commands_repair.py", "fill_holes_params")
        self.assertEqual(fill({"max_hole_size": 0.0}), {})
        self.assertEqual(fill({"max_hole_size": 8.0}), {"max_hole_size": 8.0})


if __name__ == "__main__":
    unittest.main()
