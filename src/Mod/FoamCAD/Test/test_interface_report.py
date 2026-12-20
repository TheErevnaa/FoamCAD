# SPDX-License-Identifier: LGPL-2.1-or-later
"""Interface classification, seeds and port names (G1 wave 2, CF-6 / CR-12, Q10/Q11).

The decisions the interface report and the multi-volume extraction make, with no
geometry kernel: how a body pair is classified (overlapping / conformal /
non-conformal / edge contact / gapped / separate), which faces are paired and
which are not, how several seeds choose the fluid regions to keep, and how port
names attach to retained ports. Runs without FoamCAD.

The geometry half is `Test/q11_cht_check.py` and `Test/q10_manifold_check.py`.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cfd import interface_report as ir  # noqa: E402
from foamcad.cfd import volume_review as vr  # noqa: E402

TOL, GAP = 1e-3, 5.0


def contact(a, b, area_a, area_b, common):
    return {"a": a, "b": b, "area_a": area_a, "area_b": area_b, "common_mm2": common}


def classify(**kw):
    base = {"overlap_mm3": 0.0, "distance_mm": 0.0, "contacts": [], "tol": TOL, "max_gap": GAP}
    base.update(kw)
    return ir.classify_pair(**base)


class TestPanelWording(unittest.TestCase):
    def test_done_is_not_said_to_record_anything(self):
        """M7 D-B030-8: "Done records the report", but Done made no undo step and nothing visible."""
        source = (Path(__file__).resolve().parents[1] / "Gui" / "commands_interface.py").read_text(encoding="utf-8")
        self.assertNotIn("records the report", source)
        self.assertIn("Done closes the report and changes nothing", source)


class TestClassify(unittest.TestCase):
    def test_overlap_wins_and_reports_volume(self):
        row = classify(overlap_mm3=125.0, distance_mm=0.0,
                       contacts=[contact("Face1", "Face2", 100.0, 100.0, 100.0)])
        self.assertEqual(row["kind"], "overlapping")
        self.assertEqual(row["overlap_mm3"], 125.0)
        self.assertIn("owns", row["action"].lower())

    def test_conformal_when_each_face_is_fully_matched(self):
        row = classify(contacts=[contact("Face6", "Face5", 100.0, 100.0, 100.0)])
        self.assertEqual(row["kind"], "conformal")
        self.assertEqual(row["contact_area_mm2"], 100.0)
        self.assertEqual(row["paired"], [{"a": "Face6", "b": "Face5", "area_mm2": 100.0}])
        self.assertEqual(row["unpaired"], [])

    def test_non_conformal_when_one_face_only_partly_covered(self):
        row = classify(contacts=[contact("Face6", "Face5", 100.0, 25.0, 25.0)])
        self.assertEqual(row["kind"], "non_conformal")
        self.assertEqual(row["contact_area_mm2"], 25.0)
        self.assertEqual(row["paired"], [])
        un = {(u["side"], u["face"]): u["covered_fraction"] for u in row["unpaired"]}
        self.assertEqual(un[("a", "Face6")], 0.25)
        self.assertEqual(un[("b", "Face5")], 1.0)

    def test_split_face_matches_one_to_many_is_non_conformal(self):
        row = classify(contacts=[contact("Face1", "Face7", 100.0, 50.0, 50.0),
                                 contact("Face1", "Face8", 100.0, 50.0, 50.0)])
        self.assertEqual(row["kind"], "non_conformal")
        self.assertEqual(row["contact_area_mm2"], 100.0)
        # the b faces are fully covered and pair with a part of a, a is covered 1.0 in total
        self.assertTrue(all(u["covered_fraction"] == 1.0 for u in row["unpaired"]))
        self.assertEqual(len(row["unpaired"]), 3)

    def test_edge_contact_has_no_area(self):
        row = classify(distance_mm=0.0, contacts=[])
        self.assertEqual(row["kind"], "edge_contact")
        self.assertEqual(row["contact_area_mm2"], 0.0)

    def test_gapped_reports_min_distance(self):
        row = classify(distance_mm=0.2)
        self.assertEqual(row["kind"], "gapped")
        self.assertEqual(row["gap_mm"], 0.2)

    def test_gap_equal_to_tolerance_is_touching(self):
        row = classify(distance_mm=TOL, contacts=[contact("F1", "F2", 4.0, 4.0, 4.0)])
        self.assertEqual(row["kind"], "conformal")

    def test_beyond_max_gap_is_separate(self):
        self.assertEqual(classify(distance_mm=GAP + 0.1)["kind"], "separate")

    def test_tiny_overlap_below_volume_tolerance_is_not_overlap(self):
        row = classify(overlap_mm3=1e-12, contacts=[contact("F1", "F2", 4.0, 4.0, 4.0)])
        self.assertEqual(row["kind"], "conformal")

    def test_every_row_is_read_only_data(self):
        for kw in ({}, {"overlap_mm3": 5.0}, {"distance_mm": 1.0}):
            self.assertNotIn("merge", classify(**kw)["action"].lower().replace("never merges", ""))


class TestSummary(unittest.TestCase):
    def test_counts_and_unpaired_total(self):
        rows = [{"kind": "conformal", "unpaired": []}, {"kind": "conformal", "unpaired": []},
                {"kind": "non_conformal", "unpaired": [{}, {}]}, {"kind": "gapped", "unpaired": []}]
        s = ir.summarise(rows)
        self.assertEqual(s["counts"]["conformal"], 2)
        self.assertEqual(s["counts"]["non_conformal"], 1)
        self.assertEqual(s["counts"]["overlapping"], 0)
        self.assertEqual(s["unpaired_faces"], 2)
        self.assertFalse(s["clean"])

    def test_clean_only_when_all_conformal_or_separate(self):
        self.assertTrue(ir.summarise([{"kind": "conformal", "unpaired": []},
                                      {"kind": "separate", "unpaired": []}])["clean"])

    def test_describe_pair_is_one_line_with_names(self):
        line = ir.describe_pair({"a": "Fluid", "b": "Plate", "kind": "gapped", "gap_mm": 0.2,
                                 "overlap_mm3": 0.0, "contact_area_mm2": 0.0, "unpaired": []})
        self.assertIn("Fluid", line)
        self.assertIn("Plate", line)
        self.assertIn("gapped", line)
        self.assertIn("0.2", line)
        self.assertNotIn("\n", line)


class TestSeeds(unittest.TestCase):
    def test_plural_and_single_seed_merge_without_duplicates(self):
        self.assertEqual(ir.seed_points({"seed": [0, 0, 0], "seeds": [[1, 1, 1], [0, 0, 0]]}),
                         [(0.0, 0.0, 0.0), (1.0, 1.0, 1.0)])

    def test_bad_seed_is_refused_with_index(self):
        with self.assertRaises(ValueError) as cm:
            ir.seed_points({"seeds": [[0, 0, 0], [1, 2]]})
        self.assertIn("seeds[1]", str(cm.exception))

    def test_none_when_no_seed(self):
        self.assertEqual(ir.seed_points({}), [])


class TestPortNames(unittest.TestCase):
    PORTS = [{"id": "M:O1", "retained": True, "cavity": 1, "fluid_face": "Face3"},
             {"id": "M:O2", "retained": False, "cavity": None, "fluid_face": None}]

    def test_name_attaches_to_retained_port(self):
        got = ir.named_ports({"M:O1": "Inlet A"}, self.PORTS)
        self.assertEqual(got, [{"id": "M:O1", "name": "Inlet A", "cavity": 1, "fluid_face": "Face3",
                                "fluid_faces": ["Face3"]}])

    def test_a_split_port_names_every_face(self):
        """BUG-553: a port whose footprint is several fluid faces carries all of them."""
        ports = [{"id": "M:O1", "retained": True, "cavity": 1, "fluid_face": "Face3",
                  "fluid_faces": ["Face3", "Face7"]}]
        got = ir.named_ports({"M:O1": "Outlet"}, ports)
        self.assertEqual(got[0]["fluid_faces"], ["Face3", "Face7"])

    def test_unknown_id_refused_listing_known(self):
        with self.assertRaises(ValueError) as cm:
            ir.named_ports({"M:O9": "x"}, self.PORTS)
        self.assertIn("M:O1", str(cm.exception))

    def test_unretained_port_refused(self):
        with self.assertRaises(ValueError) as cm:
            ir.named_ports({"M:O2": "x"}, self.PORTS)
        self.assertIn("not on the extracted fluid", str(cm.exception))

    def test_duplicate_or_blank_names_refused(self):
        ports = self.PORTS[:1] + [{"id": "M:O3", "retained": True, "cavity": 1, "fluid_face": "Face4"}]
        with self.assertRaises(ValueError):
            ir.named_ports({"M:O1": "A", "M:O3": "a"}, ports)
        with self.assertRaises(ValueError):
            ir.named_ports({"M:O1": "  "}, ports)


class TestReviewAdditions(unittest.TestCase):
    PROPOSALS = [
        {"id": "M:O1", "status": "proposed", "reasons": [], "centre": [0, 0, 0], "area_mm2": 10.0},
        {"id": "M:O2", "status": "proposed", "reasons": [], "centre": [1, 0, 0], "area_mm2": 10.0},
    ]

    def test_port_names_travel_only_for_accepted_openings(self):
        st = vr.ReviewState(list(self.PROPOSALS))
        st.set_accepted("M:O1", True)
        st.set_port_name("M:O1", "Inlet A")
        st.set_port_name("M:O2", "Outlet B")  # not accepted: must not travel
        self.assertEqual(st.params()["port_names"], {"M:O1": "Inlet A"})
        st.set_port_name("M:O1", "  ")  # a blank name clears it
        self.assertNotIn("port_names", st.params())

    def test_port_name_for_unknown_opening_is_refused(self):
        st = vr.ReviewState(list(self.PROPOSALS))
        with self.assertRaises(vr.OpeningReviewError):
            st.set_port_name("M:O9", "x")

    def test_leak_line_names_the_nearest_face(self):
        line = vr.describe_leak(1, {"location": [1, 2, 3], "gap_mm": 0.2, "between": [0, 1],
                                    "nearest_face": {"object": "Left", "face": "Face6",
                                                     "distance_mm": 0.1}})
        self.assertIn("Left.Face6", line)
        self.assertIn("at (1.0, 2.0, 3.0)", line)


if __name__ == "__main__":
    unittest.main()
