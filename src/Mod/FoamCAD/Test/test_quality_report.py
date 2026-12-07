# SPDX-License-Identifier: LGPL-2.1-or-later
"""CR-09 pure logic of foamcad.cad.quality_report (runs without FoamCAD)."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import quality_report as qr  # noqa: E402


def sample_report(achieved="G1", gap=0.0, angle=0.0, diff=0.0, status=("pass", "pass", "pass")):
    where = {"value": 1.0, "span": 0, "fraction": 0.25, "point": [1.0, 2.0, 3.0], "point_b": [1.0, 2.0, 3.1]}
    return {
        "achieved": achieved, "orientation": ["consistent"],
        "g0": {"status": status[0], "max_gap_mm": gap, "worst": [where]},
        "g1": {"status": status[1], "max_angle_deg": angle, "worst": [where]},
        "g2": {"status": status[2], "reason": None, "max_difference_per_mm": diff, "worst": [where]},
        "coverage": {"station_status": {"ok": 65}, "singular_points": []},
        "inconclusive_reasons": [], "thresholds": {},
    }


def entry(edge_id="Box.Edge1", required="G1", **kw):
    return qr.edge_entry(edge_id, "shared", ["Box.Face1", "Box.Face2"], None, 10.0, sample_report(**kw),
                         lambda f: None if f is None else f * 10.0, required)


class ClassOrder(unittest.TestCase):
    def test_order_and_lowest(self):
        self.assertLess(qr.class_rank("G0"), qr.class_rank("G1"))
        self.assertLess(qr.class_rank("inconclusive"), qr.class_rank("none"))
        self.assertEqual(qr.lowest_class(["G2", "G0", "G1"]), "G0")
        self.assertEqual(qr.lowest_class([]), "none")

    def test_below_required_ignores_inconclusive(self):
        self.assertTrue(qr.below_required("G0", "G1"))
        self.assertTrue(qr.below_required("none", "G0"))
        self.assertFalse(qr.below_required("G2", "G1"))
        self.assertFalse(qr.below_required("inconclusive", "G2"))


class EntryAndOverall(unittest.TestCase):
    def test_entry_locates_worst_with_edge_parameter(self):
        e = entry(angle=5.0)
        self.assertEqual(e["g1"]["where"]["param"], 2.5)
        self.assertEqual(e["g1"]["where"]["point"], [1.0, 2.0, 3.0])
        self.assertEqual(e["g1"]["where"]["partner_point"], [1.0, 2.0, 3.1])
        self.assertEqual(e["stations"], 65)
        self.assertFalse(e["below_required"])

    def test_entry_below_required(self):
        e = entry(achieved="G0", status=("pass", "fail", "fail"))
        self.assertTrue(e["below_required"])

    def test_overall_states(self):
        good = [entry()]
        bad = [entry(edge_id="Box.Edge2", achieved="G0")]
        self.assertEqual(qr.overall(good, [], None, "G1")["status"], "pass")
        failing = qr.overall(good + bad, [], None, "G1")
        self.assertEqual((failing["status"], failing["failing_edges"]), ("fail", ["Box.Edge2"]))
        lenient = [entry(required="G0"), entry(edge_id="Box.Edge2", required="G0", achieved="G0")]
        self.assertEqual(qr.overall(lenient, [], None, "G0")["status"], "pass")
        self.assertEqual(qr.overall([], [], None, "G1")["status"], "inconclusive")

    def test_blocking_unsampled_makes_inconclusive_but_informational_does_not(self):
        info = qr.unsampled_entry("C.Edge1", "degenerate", [0, 0, 1])
        block = qr.unsampled_entry("C.Edge2", "free_edge_no_partner")
        self.assertFalse(info["blocking"])
        self.assertTrue(block["blocking"])
        self.assertEqual(qr.overall([entry()], [info], None, "G1")["status"], "pass")
        self.assertEqual(qr.overall([entry()], [block], None, "G1")["status"], "inconclusive")

    def test_invalid_shape_fails_regardless(self):
        validity = {"valid": False}
        self.assertEqual(qr.overall([entry()], [], validity, "G1")["status"], "fail")

    def test_worst_across_ranks_edges(self):
        a, b = entry("A.Edge1", gap=0.02), entry("A.Edge2", gap=0.5)
        rows = qr.worst_across([a, b], "g0", 5)
        self.assertEqual([r["edge"] for r in rows], ["A.Edge2", "A.Edge1"])
        self.assertEqual(rows[0]["value"], 0.5)
        self.assertEqual(len(qr.worst_across([a, b], "g0", 1)), 1)


def full_report(entries, unsampled=(), validity=None, required="G1"):
    return {"edges": entries, "unsampled": list(unsampled), "validity": validity,
            "overall": qr.overall(entries, list(unsampled), validity, required),
            "fingerprints": {"Box": [6, 12, 600.0, 1000.0]}}


class PanelText(unittest.TestCase):
    def test_split_element(self):
        self.assertEqual(qr.split_element("Box.Edge3"), ("Box", "Edge3"))
        self.assertEqual(qr.split_element("Edge3"), (None, None))
        self.assertEqual(qr.split_element(None), (None, None))

    def test_as_list(self):
        self.assertEqual(qr.as_list(None), [])
        self.assertEqual(qr.as_list("A"), ["A"])
        self.assertEqual(qr.as_list(("A", "B")), ["A", "B"])

    def test_rows_cover_edges_unsampled_and_faults_with_points(self):
        bad = entry("Box.Edge2", achieved="G0", gap=0.1, angle=90.0, status=("pass", "fail", "fail"))
        info = qr.unsampled_entry("Box.Edge5", "degenerate", [0, 0, 1], "apex")
        free = qr.unsampled_entry("Box.Edge6", "free_edge_no_partner", [1, 1, 1])
        validity = {"valid": False, "objects": {"Box": {"faults": [
            {"id": "Box.Face1", "kind": "face", "message": "BRepCheck: face is not valid", "point": [5, 5, 0]}],
            "edges_over_tolerance": [{"id": "Box.Edge9", "tolerance_mm": 0.5, "point": [0, 0, 0]}]}}}
        rows = qr.report_rows(full_report([entry(), bad], [info, free], validity))
        self.assertEqual([r["section"] for r in rows], ["edge", "edge", "unsampled", "unsampled", "fault", "tolerance"])
        self.assertEqual(rows[1]["state"], "below")
        self.assertEqual(rows[1]["point"], [1.0, 2.0, 3.0])
        self.assertEqual(rows[2]["state"], "info")
        self.assertEqual(rows[3]["state"], "blocking")
        self.assertEqual(rows[4]["point"], [5, 5, 0])
        self.assertTrue(all(len(r["cells"]) == 6 for r in rows))

    def test_summary_mentions_failures_unmeasured_and_validity(self):
        validity = {"valid": False, "objects": {}}
        text = qr.summary_text(full_report([entry(achieved="G0")], [qr.unsampled_entry("A.Edge1", "non_manifold")],
                                           validity))
        self.assertIn("FAIL", text)
        self.assertIn("1 below G1", text)
        self.assertIn("1 not measured (1 leave the scope unproven)", text)
        self.assertIn("B-Rep INVALID", text)

    def test_stale_objects(self):
        report = full_report([])
        self.assertEqual(qr.stale_objects(report, {"Box": [6, 12, 600.0, 1000.0]}), [])
        self.assertEqual(qr.stale_objects(report, {"Box": [6, 12, 600.0, 999.0]}), ["Box"])
        self.assertEqual(qr.stale_objects(report, {"Box": None}), ["Box"])
        self.assertEqual(qr.stale_objects(report, {}), ["Box"])


class FingerprintBox(unittest.TestCase):
    """BUG-2443: the fingerprint's extents must not depend on a cached triangulation (BoundBox does)."""

    def test_uses_the_geometric_box_not_the_meshed_one(self):
        class Box:
            def __init__(self, v):
                self.XMin, self.YMin, self.ZMin, self.XMax, self.YMax, self.ZMax = (-v, -v, 0.0, v, v, 40.0)

        class Shape:
            Faces, Edges, Area, Volume = [1, 2], [1] * 6, 2513.27, 0.0
            BoundBox = Box(9.996892)   # what a displayed master reports

            def optimalBoundingBox(self, use_triangulation, use_tolerance):
                return Box(9.996892 if use_triangulation else 10.0)

        self.assertEqual(qr.fingerprint(Shape())[4:], [-10.0, -10.0, 0.0, 10.0, 10.0, 40.0])


class Storage(unittest.TestCase):
    def test_same_key_replaces_and_newest_first(self):
        text = qr.store_into("", {"key": "a", "id": "1"})
        text = qr.store_into(text, {"key": "b", "id": "2"})
        text = qr.store_into(text, {"key": "a", "id": "3"})
        self.assertEqual([r["id"] for r in qr.load_from_text(text)], ["3", "2"])

    def test_capped(self):
        text = ""
        for i in range(qr.KEEP_REPORTS + 5):
            text = qr.store_into(text, {"key": str(i), "id": str(i)})
        self.assertEqual(len(qr.load_from_text(text)), qr.KEEP_REPORTS)
        self.assertEqual(qr.load_from_text(text)[0]["id"], str(qr.KEEP_REPORTS + 4))

    def test_corrupt_or_empty_property_reads_as_no_reports(self):
        self.assertEqual(qr.load_from_text(""), [])
        self.assertEqual(qr.load_from_text("{not json"), [])
        self.assertEqual(qr.load_from_text(json.dumps([1, 2])), [])
        self.assertEqual(qr.store_into("garbage", {"key": "k"}).count("reports"), 1)

    def test_key_is_order_independent(self):
        self.assertEqual(qr.report_key(["B", "A"], ["x", "y"]), qr.report_key(["A", "B"], ["y", "x"]))


if __name__ == "__main__":
    unittest.main()
