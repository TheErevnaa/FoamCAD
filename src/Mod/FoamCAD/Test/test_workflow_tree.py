# SPDX-License-Identifier: LGPL-2.1-or-later
"""The Model workflow panel's recipe tree and suppress refusal (Gui/workflow_tree.py)."""

import sys
import unittest
from pathlib import Path

_MODULE_DIR = Path(__file__).resolve().parents[1]
if str(_MODULE_DIR) not in sys.path:
    sys.path.insert(0, str(_MODULE_DIR))

from Gui.workflow_tree import recipe_tree, step_label, dependents, suppress_refusal  # noqa: E402


def _row(command, step_id, group=None, note="", params=None, **extra):
    row = {"command_id": command, "schema_version": 1, "params": {"$type": "mapping", "items": params or {}},
           "confirmed": False, "note": note, "step_id": step_id, **extra}
    if group is not None:
        row["group"] = group
    return row


def _output(step):
    return {"$type": "output", "step": step, "index": 0}


ROWS = [
    _row("CAD.PRIMITIVE.CREATE", "s1", "Fluid volume", "Make the duct"),
    _row("CAD.ASSEMBLY.CREATE", "s2"),
    _row("DIRECT.PULL.PLANAR", "s3", "Inlet", params={"body": _output("s1")}, fixed_reference=True),
    _row("DIRECT.MOVE", "s4", "Fluid volume", "Shift it", params={"items": [_output("s1")]}),
]


class RecipeTree(unittest.TestCase):
    def test_recipe_group_step_shape(self):
        [(name, recipe, children)] = recipe_tree({"Agent session 2026-09-29": {"steps": ROWS}})
        self.assertEqual(name, "Agent session 2026-09-29")
        self.assertEqual([c[0] for c in children], ["group", "step", "group"])
        self.assertEqual(children[0][1], "Fluid volume")
        self.assertEqual([index for index, _ in children[0][2]], [0, 3])
        self.assertEqual(children[1][1], 1)
        self.assertEqual(children[2][1], "Inlet")
        self.assertTrue(children[2][2][0][1].get("fixed_reference"))

    def test_label_is_note_else_operation(self):
        self.assertEqual(step_label(ROWS[0]), "Make the duct")
        self.assertEqual(step_label(ROWS[2]), "DIRECT.PULL.PLANAR")
        self.assertEqual(step_label({"command_id": "X", "note": None}), "X")

    def test_rows_without_optional_keys(self):
        [(_, _, children)] = recipe_tree({"r": {"steps": [{"command_id": "A"}, {"command_id": "B", "group": None}]}})
        self.assertEqual(children, [("step", 0, {"command_id": "A"}), ("step", 1, {"command_id": "B", "group": None})])


class SuppressRefusal(unittest.TestCase):
    def test_names_dependents_and_groups(self):
        self.assertEqual([i for i, _ in dependents(ROWS, "s1")], [2, 3])
        message = suppress_refusal(ROWS, "s1")
        self.assertIn("DIRECT.PULL.PLANAR (step s3, group Inlet)", message)
        self.assertIn("Shift it (step s4, group Fluid volume)", message)

    def test_no_dependents(self):
        self.assertIsNone(suppress_refusal(ROWS, "s4"))
        self.assertIsNone(suppress_refusal(ROWS, "s2"))

    def test_index_alias_without_step_id(self):
        rows = [{"command_id": "A", "params": {}}, {"command_id": "B", "params": {"x": _output("1")}}]
        self.assertIn("B (step 2, group none)", suppress_refusal(rows, "1"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
