# SPDX-License-Identifier: LGPL-2.1-or-later
"""Check References panel: the pure half (rows, decisions, dispositions, highlights). No Qt, no FoamCAD."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Gui import identity_panel as P  # noqa: E402


def cand(key, score=0.9, area=80.0, centroid=(0, 0, 0)):
    return {"key": key, "score": score, "area": area, "reason": "fragment", "centroid": list(centroid)}


def member(key, status, candidates=(), safe=False, old=None, confidence=0.9):
    return {"key": key, "status": status, "confidence": confidence, "safe_to_apply": safe,
            "candidates": list(candidates), "old": old or {}, "reasons": ["why"]}


PAYLOAD = {"regions": [
    {"sem_id": "R1", "display_name": "Inlet", "members": [
        member("d#Box.Face2", "split", [cand("d#Cut.Face6", 0.5), cand("d#Cut.Face7", 0.5)],
               old={"bbox": [0, 0, 0, 10, 10, 10], "centroid": [5, 5, 5], "area": 100.0}),
        member("d#Box.Face3", "moved", [cand("d#Box.Face3", 0.95)], safe=True),
        member("d#Box.Face4", "same", [cand("d#Box.Face9", 1.0)], safe=True)]},
    {"sem_id": "R2", "display_name": "Outlet", "members": [
        member("d#Box.Face5", "lost"),
        member("d#Twin.Face1", "ambiguous", [cand("d#A.Face1", 0.5), cand("d#B.Face1", 0.5)])]},
]}


class Rows(unittest.TestCase):
    def setUp(self):
        self.rows = P.flatten(PAYLOAD)

    def test_flatten_keeps_region_order_and_fields(self):
        self.assertEqual([r.key for r in self.rows],
                         ["d#Box.Face2", "d#Box.Face3", "d#Box.Face4", "d#Box.Face5", "d#Twin.Face1"])
        self.assertEqual(self.rows[0].region_name, "Inlet")
        self.assertTrue(self.rows[1].safe and not self.rows[0].safe)

    def test_split_offers_all_fragments_first_and_defaults_to_it(self):
        split = self.rows[0]
        labels = [label for label, _ in split.choices()]
        self.assertTrue(labels[0].startswith("all 2 fragments"))
        self.assertEqual(split.choices()[0][1], ["d#Cut.Face6", "d#Cut.Face7"])
        self.assertEqual(P.default_pick(split), 0)

    def test_ambiguous_offers_singles_only(self):
        amb = self.rows[4]
        self.assertEqual([k for _, k in amb.choices()], [["d#A.Face1"], ["d#B.Face1"]])

    def test_lost_cannot_be_accepted(self):
        lost = self.rows[3]
        self.assertNotIn(P.ACCEPT, lost.decisions())
        lost.decision = P.ACCEPT
        self.assertTrue(P.problems(self.rows))

    def test_safe_rows_have_no_decision(self):
        self.assertEqual(self.rows[1].decisions(), ())

    def test_refresh_needed_for_moved_and_renumbered_only(self):
        self.assertTrue(P.refresh_needed(self.rows[1]))   # moved
        self.assertTrue(P.refresh_needed(self.rows[2]))   # same, renumbered Face4 -> Face9
        self.assertFalse(P.refresh_needed(self.rows[0]))


class Decisions(unittest.TestCase):
    def setUp(self):
        self.rows = P.flatten(PAYLOAD)
        for r in self.rows:
            r.pick = P.default_pick(r)

    def test_nothing_decided_is_nothing_to_apply(self):
        self.assertEqual(P.dispositions(self.rows), {})
        self.assertTrue(P.has_work(self.rows, True))     # the safe refreshes
        self.assertFalse(P.has_work(self.rows, False))

    def test_accept_split_sends_every_fragment(self):
        self.rows[0].decision = P.ACCEPT
        self.assertEqual(P.dispositions(self.rows), {
            "R1": {"members": {"d#Box.Face2": {"decision": "accept", "candidates": ["d#Cut.Face6", "d#Cut.Face7"]}}}})

    def test_picker_chooses_one_fragment(self):
        self.rows[0].decision = P.ACCEPT
        self.rows[0].pick = 2
        self.assertEqual(P.dispositions(self.rows)["R1"]["members"]["d#Box.Face2"]["candidates"], ["d#Cut.Face7"])

    def test_decisions_are_per_member_and_grouped_by_region(self):
        self.rows[3].decision = P.REJECT
        self.rows[4].decision = P.ACCEPT
        self.rows[4].pick = 1
        out = P.dispositions(self.rows)
        self.assertEqual(sorted(out), ["R2"])
        self.assertEqual(out["R2"]["members"], {
            "d#Box.Face5": {"decision": "reject"},
            "d#Twin.Face1": {"decision": "accept", "candidates": ["d#B.Face1"]}})

    def test_keep_dangling_and_undecided(self):
        self.rows[0].decision = P.KEEP
        self.assertEqual(P.dispositions(self.rows)["R1"]["members"]["d#Box.Face2"], {"decision": "keep_dangling"})
        self.assertFalse(P.problems(self.rows))

    def test_accept_without_a_candidate_is_a_problem(self):
        row = self.rows[4]
        row.decision = P.ACCEPT
        row.candidates = []
        self.assertTrue(P.problems(self.rows))


class Feedback(unittest.TestCase):
    def setUp(self):
        self.rows = P.flatten(PAYLOAD)

    def test_old_location_is_a_box_of_twelve_edges(self):
        self.assertEqual(len(P.old_location_lines(self.rows[0])), 12)

    def test_old_location_falls_back_to_a_cross(self):
        row = self.rows[0]
        row.old = {"centroid": [5, 5, 5], "area": 100.0}
        self.assertEqual(len(P.old_location_lines(row)), 3)

    def test_zoom_target(self):
        point, radius = P.zoom_target(self.rows[0])
        self.assertEqual(point, [5.0, 5.0, 5.0])
        self.assertGreaterEqual(radius, 5.0)
        self.assertIsNone(P.zoom_target(self.rows[3]))

    def test_summary_mentions_undecided_rows(self):
        text = P.summary_text(self.rows)
        self.assertIn("SPLIT", text)
        self.assertIn("undecided", text)
        self.assertIn("No named region", P.summary_text([]))


if __name__ == "__main__":
    unittest.main()
