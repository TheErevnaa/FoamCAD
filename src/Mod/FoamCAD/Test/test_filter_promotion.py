# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-016 §3.3 / BUG-1233: Body and Component filters promote a sub-element pick."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Gui"))

from filter_promotion import Promotion, promote_pick, promotion_prompt, split_pick  # noqa: E402


def kinds(**by_path):
    """kind_at stub: keys are dotted paths ('' = root); anything unlisted is a Body."""
    return lambda path: by_path.get(".".join(path), "Body")


class SplitPick(unittest.TestCase):
    def test_plain_and_nested(self):
        self.assertEqual(split_pick("Face1"), ([], "Face1"))
        self.assertEqual(split_pick("Lnk.Box.Face12"), (["Lnk", "Box"], "Face12"))
        self.assertEqual(split_pick("Lnk."), (["Lnk"], ""))
        self.assertEqual(split_pick(""), ([], ""))


class Promote(unittest.TestCase):
    def test_body_filter_promotes_face_to_object(self):
        got = promote_pick(("Body",), "Box", "Face2", kinds())
        self.assertEqual(got, Promotion("", "Body", "Box"))
        self.assertEqual(promotion_prompt(got), "Body filter: selected Box")

    def test_body_filter_promotes_edge_and_vertex(self):
        for sub in ("Edge3", "Vertex1"):
            self.assertEqual(promote_pick(("Body",), "Box", sub, kinds()).sub, "")

    def test_body_filter_keeps_nested_object_path(self):
        got = promote_pick(("Body",), "Comp", "Box.Face2", kinds())
        self.assertEqual(got, Promotion("Box.", "Body", "Box"))

    def test_component_filter_promotes_to_link(self):
        got = promote_pick(("Component",), "Comp", "Lnk.Face2", kinds(**{"": "Component", "Lnk": "Component"}))
        self.assertEqual(got, Promotion("Lnk.", "Component", "Lnk"))
        self.assertEqual(promotion_prompt(got), "Component filter: selected Lnk")

    def test_component_filter_picks_the_nearest_owner(self):
        got = promote_pick(("Component",), "Comp", "Lnk.Face2", kinds(**{"": "Component"}))
        self.assertEqual(got, Promotion("", "Component", "Comp"))

    def test_component_filter_on_plain_body_still_rejects(self):
        self.assertIsNone(promote_pick(("Component",), "Box", "Face2", kinds()))

    def test_component_wins_over_body_when_both_ticked(self):
        got = promote_pick(("Body", "Component"), "Comp", "Lnk.Face2", kinds(**{"Lnk": "Component"}))
        self.assertEqual(got.kind, "Component")
        got = promote_pick(("Body", "Component"), "Box", "Face2", kinds())
        self.assertEqual(got, Promotion("", "Body", "Box"))

    def test_face_edge_vertex_filters_never_promote(self):
        for mode, sub in (("Face", "Edge1"), ("Edge", "Face1"), ("Vertex", "Face1")):
            self.assertIsNone(promote_pick((mode,), "Box", sub, kinds()))

    def test_accepted_picks_and_smart_are_untouched(self):
        self.assertIsNone(promote_pick(("Smart",), "Box", "Face1", kinds()))
        self.assertIsNone(promote_pick(("Body", "Face"), "Box", "Face1", kinds()))
        self.assertIsNone(promote_pick(("Body",), "Box", "", kinds()))  # whole-object pick

    def test_mixed_filter_promotes_only_the_unticked_kind(self):
        self.assertIsNone(promote_pick(("Body", "Edge"), "Box", "Edge1", kinds()))
        self.assertEqual(promote_pick(("Body", "Edge"), "Box", "Face1", kinds()).kind, "Body")


class RejectionRuleStillHolds(unittest.TestCase):
    """The accept rule that made the promotion necessary: Body drops 'Face2' (BUG-1233)."""

    def test_rule_rejects_a_sub_element_under_body_filter(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Gui"))
        from selection_tools import filter_accepts

        self.assertFalse(filter_accepts(("Body",), "Face2", ""))
        self.assertTrue(filter_accepts(("Face",), "Face2", ""))
        self.assertEqual(split_pick("Lnk.Face2")[1], "Face2")


if __name__ == "__main__":
    unittest.main()
