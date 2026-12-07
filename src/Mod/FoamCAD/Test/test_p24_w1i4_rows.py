# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 1-I round 4: the text rows BUG-3074 and BUG-3075, read from the sources (no FoamCAD process).

- BUG-3074: the checkpoint-copy docstring in ``foamcad/agent/workflow.py`` no longer calls the "Reading failed" log on
  an empty shape harmless; BUG-3066's core fix made an empty shape read cleanly.
- BUG-3075: the Center 3-Point Rectangle tooltip names the picks the native tool takes (centre, a corner, then a
  point towards the next corner), and the German catalogue carries the same source text.
"""

import ast
import unittest
from pathlib import Path

MOD = Path(__file__).resolve().parents[1]


def _class_attr(path, cls, attr):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == cls:
            for item in node.body:
                if isinstance(item, ast.Assign) and any(getattr(t, "id", "") == attr for t in item.targets):
                    if isinstance(item.value, ast.Name):
                        return item.value.id
                    return ast.literal_eval(item.value)
    raise AssertionError("%s.%s not found in %s" % (cls, attr, path.name))


def _function_doc(path, name):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return ast.get_docstring(node) or ""
    raise AssertionError("%s not found in %s" % (name, path.name))


class Bug3074WorkflowDocstring(unittest.TestCase):
    def test_empty_shape_is_not_called_a_harmless_read_failure(self):
        doc = _function_doc(MOD / "foamcad" / "agent" / "workflow.py", "_fast_native_copy")
        self.assertNotIn("harmless", doc.lower())
        self.assertIn("BUG-3066", doc)
        self.assertIn("no\n\"Reading failed\"".replace("\n", " "), " ".join(doc.split()))

    def test_no_stale_note_left_in_the_module(self):
        text = (MOD / "foamcad" / "agent" / "workflow.py").read_text(encoding="utf-8")
        for line in text.splitlines():
            if "Reading failed" in line:
                self.assertNotIn("harmless", line.lower(), line)


class Bug3075Rectangle3CenterTooltip(unittest.TestCase):
    TIP = _class_attr(MOD / "Gui" / "commands_sketch.py", "SketchRectangle3Center", "tool_tip")

    def test_tooltip_names_the_real_picks_in_order(self):
        tip = self.TIP.lower()
        self.assertNotIn("midpoint", tip)
        order = [tip.find(word) for word in ("centre", "a corner", "towards the next corner")]
        self.assertTrue(all(i >= 0 for i in order), self.TIP)
        self.assertEqual(order, sorted(order), self.TIP)

    def test_method_is_the_native_center_and_three_points(self):
        self.assertEqual(_class_attr(MOD / "Gui" / "commands_sketch.py", "SketchRectangle3Center", "method"),
                         "_RECTANGLE_CENTER_THREE_POINTS")
        self.assertEqual(_class_attr_module_constant(), 3)  # Sketcher CenterAnd3Points

    def test_german_catalogue_has_the_same_source(self):
        ts = (MOD / "Resources" / "translations" / "FoamCAD_de.ts").read_text(encoding="utf-8")
        self.assertIn("<source>%s</source>" % self.TIP, ts)
        self.assertNotIn("one side midpoint and a corner", ts)


def _class_attr_module_constant():
    tree = ast.parse((MOD / "Gui" / "commands_sketch.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Tuple):
            names = [t.id for t in node.targets[0].elts]
            if "_RECTANGLE_CENTER_THREE_POINTS" in names:
                values = ast.literal_eval(node.value)
                return values[names.index("_RECTANGLE_CENTER_THREE_POINTS")]
    raise AssertionError("_RECTANGLE_CENTER_THREE_POINTS not found")


if __name__ == "__main__":
    unittest.main()
