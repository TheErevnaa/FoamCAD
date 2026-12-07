# SPDX-License-Identifier: LGPL-2.1-or-later
"""PM-1/2/3 (Q04): the wording and menu logic the feature tree uses for rollback / suppress / error states."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad.browser import FeatureNode, FeatureTree  # noqa: E402
from Gui import icon_map, tree_state  # noqa: E402


def tree():
    nodes = [
        FeatureNode("Pad", "Pad", "Part::Extrusion"),
        FeatureNode("Chamfer", "Chamfer", "Part::Chamfer", is_valid=False, state="error",
                    state_reason="Edge3 fails at size 50 mm", state_cause="Chamfer.Size 1 -> 50 mm",
                    state_root="Chamfer"),
        FeatureNode("Fillet", "Fillet", "Part::Fillet", is_valid=False, state="blocked", state_root="Chamfer"),
        FeatureNode("Hole", "Hole", "Part::Cut", state="suppress", state_root="Hole"),
        FeatureNode("Late", "Late", "Part::Cut", state="rollback", state_root="Pad"),
    ]
    return FeatureTree(document="d", nodes=nodes, bar={"root": "Pad", "position": "after"})


class TreeStateTests(unittest.TestCase):
    def test_error_tooltip_names_the_reason_and_the_upstream_cause(self):
        model = tree()
        text = tree_state.tooltip(model.get("Chamfer"), model)
        self.assertIn("Edge3 fails at size 50 mm", text)
        self.assertIn("Chamfer.Size 1 -> 50 mm", text)

    def test_blocked_and_suppressed_name_who_is_responsible(self):
        model = tree()
        self.assertIn("Chamfer", tree_state.tooltip(model.get("Fillet"), model))
        self.assertEqual(tree_state.status_text(model.get("Fillet"), model), "BLOCKED by Chamfer")
        self.assertEqual(tree_state.status_text(model.get("Hole"), model), "SUPPRESSED")
        self.assertEqual(tree_state.status_text(model.get("Pad"), model), "ok")

    def test_every_state_has_a_stock_icon(self):
        for kind in ("error", "blocked", "suppress", "rollback"):
            self.assertTrue(Path(icon_map.icon_path(tree_state.state_icon_key(kind))).is_file(), kind)
        self.assertIsNone(tree_state.state_icon_key("ok"))

    def test_bar_row_sits_after_its_feature(self):
        model = tree()
        self.assertEqual(tree_state.bar_row_index(model, model.bar), 0)
        self.assertEqual(tree_state.bar_row_index(model, {"root": "Pad", "position": "before"}), -1)
        self.assertIsNone(tree_state.bar_row_index(model, None))
        self.assertIn("after Pad", tree_state.bar_text(model.bar, model))

    def test_menu_actions_follow_the_state(self):
        model = tree()
        self.assertEqual(tree_state.actions_for(model.get("Chamfer"), model.bar),
                         ["fix", "rollback", "roll_forward", "suppress"])
        self.assertEqual(tree_state.actions_for(model.get("Hole")), ["rollback", "unsuppress"])
        self.assertEqual(tree_state.actions_for(model.get("Pad")), ["rollback", "suppress"])
        self.assertEqual(tree_state.actions_for(model.get("Fillet")), ["rollback"])

    def test_summary_counts_each_state(self):
        text = tree_state.summary(tree())
        for part in ("1 failed", "1 blocked", "1 suppressed", "1 rolled back"):
            self.assertIn(part, text)


if __name__ == "__main__":
    unittest.main()
