# SPDX-License-Identifier: LGPL-2.1-or-later
"""A6-06 (PLAN-021 3E): Detect Overlap, Find Unassigned, Validate and Review Queue show an issue list.

They used to dump the result as JSON on the Inspect surface, so a user read a face reference and then
went to look for it. Each check now hands its rows to the shared issue list (`Gui/issue_list.py`), where
choosing a row selects and frames the faces. These tests hold the pure half, `panel_checks.region_issues`,
under plain CPython: which rows each check's artifact becomes and which faces each row frames.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Gui.panel_checks import entity_refs, region_issues  # noqa: E402

_MEMBERS = {"sem_1": ("Box.Face1", "Box.Face2"), "Inlet": ("Box.Face1", "Box.Face2")}


class Overlap(unittest.TestCase):
    def test_one_error_per_face_naming_the_regions(self):
        rows = region_issues("overlap_report", {"overlaps": {"Doc#Box.Face3": ["Inlet", "Wall"]}, "count": 1})
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].level, "error")
        self.assertEqual(rows[0].refs, ("Box.Face3",))
        self.assertIn("Inlet", rows[0].text)
        self.assertIn("Wall", rows[0].text)


class Unassigned(unittest.TestCase):
    def test_one_error_per_face(self):
        rows = region_issues("unassigned_report", {"checked": True, "unassigned": ["Box.Face4", "Doc#Box.Face5"]})
        self.assertEqual([row.refs for row in rows], [("Box.Face4",), ("Box.Face5",)])
        self.assertTrue(all(row.level == "error" for row in rows))

    def test_not_checked_is_said(self):
        rows = region_issues("unassigned_report", {"checked": False})
        self.assertEqual([row.level for row in rows], ["info"])


class Validation(unittest.TestCase):
    def test_levels_and_the_region_faces(self):
        rows = region_issues("validation_report", {"findings": [
            {"id": "SEM-1", "severity": "blocking_error", "entity": "sem_1", "explanation": "no role",
             "suggested_action": "classify it"},
            {"id": "SEM-2", "severity": "warning", "entity": "Box.Face6", "explanation": "tiny"},
            {"id": "SEM-3", "severity": "information", "entity": "", "explanation": "fine"},
        ]}, _MEMBERS)
        self.assertEqual([row.level for row in rows], ["error", "warning", "info"])
        self.assertEqual(rows[0].refs, ("Box.Face1", "Box.Face2"))
        self.assertEqual(rows[1].refs, ("Box.Face6",))
        self.assertEqual(rows[2].refs, ())
        self.assertIn("classify it", rows[0].text)
        self.assertEqual(rows[0].key, "SEM-1")


class Review(unittest.TestCase):
    def test_critical_entries_are_errors_with_the_region_faces(self):
        rows = region_issues("review_queue", {"entries": [
            {"sem_id": "sem_1", "display_name": "Inlet", "critical": True, "review_state": "pending"},
            {"sem_id": "sem_9", "display_name": "Wall", "critical": False, "review_state": "pending"},
        ]}, _MEMBERS)
        self.assertEqual([row.level for row in rows], ["error", "warning"])
        self.assertEqual(rows[0].refs, ("Box.Face1", "Box.Face2"))
        self.assertEqual(rows[1].refs, ())
        self.assertIn("Inlet", rows[0].text)


class Remap(unittest.TestCase):
    """A6-09: Remap Names reports in the issue list, not a modal: one row per region outcome."""

    def test_outcome_levels_and_faces(self):
        rows = region_issues("reconciliation_report", {"outcomes": [
            {"sem_id": "sem_1", "display_name": "Inlet", "outcome": "requires_review", "members_before": 2,
             "members_after": 3, "split": True},
            {"sem_id": "sem_9", "display_name": "Gone", "outcome": "invalidated", "members_before": 1,
             "members_after": 0},
            {"sem_id": "sem_5", "display_name": "Wall", "outcome": "accepted_automatic", "members_before": 4,
             "members_after": 4},
        ], "blocks_publication": True}, _MEMBERS)
        self.assertEqual([row.level for row in rows], ["warning", "error", "info"])
        self.assertEqual(rows[0].refs, ("Box.Face1", "Box.Face2"))
        self.assertIn("Inlet", rows[0].text)
        self.assertIn("2 -> 3", rows[0].text)
        self.assertIn("split", rows[0].text)


class PublishFindingRows(unittest.TestCase):
    """A6-07: a Validate and Publish finding row frames its entity: a face, or a region's faces."""

    def test_entity_refs(self):
        self.assertEqual(entity_refs("Doc#Box.Face3", _MEMBERS), ("Box.Face3",))
        self.assertEqual(entity_refs("sem_1", _MEMBERS), ("Box.Face1", "Box.Face2"))
        self.assertEqual(entity_refs("Fluid", _MEMBERS), ())
        self.assertEqual(entity_refs("", _MEMBERS), ())


class Other(unittest.TestCase):
    def test_an_unknown_artifact_gives_no_rows(self):
        self.assertEqual(region_issues("something_else", {"x": 1}), [])


if __name__ == "__main__":
    unittest.main()
