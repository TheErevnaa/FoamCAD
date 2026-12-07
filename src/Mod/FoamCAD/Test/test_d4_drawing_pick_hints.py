# SPDX-License-Identifier: LGPL-2.1-or-later
"""D4 (open-190 round 2): the drawing panels' edge / second-edge / vertex fields are read-only pick boxes
(OptionField kind "pick"), so their prompts must not tell the user to type a reference into them; each prompt
the panels show has a German translation in FoamCAD_de.ts."""
import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PICK_FIELDS = ("edge", "edge2", "points")


def _dict_literal(path, name):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        targets = getattr(node, "targets", None) or ([node.target] if isinstance(node, ast.AnnAssign) else [])
        if any(getattr(t, "id", None) == name for t in targets):
            return ast.literal_eval(node.value)
    raise AssertionError("%s not found in %s" % (name, path.name))


def _dimension_message():
    tree = ast.parse((ROOT / "Gui" / "drawing_panels.py").read_text(encoding="utf-8"))
    func = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "dimension_params")
    return [n.args[0].value for n in ast.walk(func) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "tr"
            and n.args and isinstance(n.args[0], ast.Constant) and "edge" in n.args[0].value]


class DrawingPickHints(unittest.TestCase):
    def prompts(self):
        ext = ROOT / "Gui" / "drawing_panels_ext.py"
        found = [("ANNOTATION_PROMPT", k, v) for k, v in _dict_literal(ext, "ANNOTATION_PROMPT").items()]
        found += [("_MISSING_HINTS", k, v) for k, v in _dict_literal(ext, "_MISSING_HINTS").items()]
        found = [row for row in found if row[1] in PICK_FIELDS]
        found += [("dimension_params", "edge", text) for text in _dimension_message()]
        return found

    def test_pick_field_prompts_do_not_ask_for_typing(self):
        prompts = self.prompts()
        self.assertGreaterEqual(len(prompts), 5)
        wrong = [row for row in prompts if "type" in row[2].lower() or "Object." in row[2]]
        self.assertEqual(wrong, [], "a read-only pick box cannot be typed into")

    def test_each_prompt_has_a_german_translation(self):
        ts = (ROOT / "Resources" / "translations" / "FoamCAD_de.ts").read_text(encoding="utf-8")
        for _where, _field, text in self.prompts():
            source = "<source>%s</source>" % text
            self.assertIn(source, ts, text)
            after = ts[ts.index(source):].split("</message>", 1)[0]
            self.assertIn("<translation>", after, text)
            self.assertNotIn('type="unfinished"', after, text)


if __name__ == "__main__":
    unittest.main()
