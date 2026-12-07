# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane C, systemic item 3: patterns follow the panel (plain CPython; each test fails on e6aba94bbe).

- BUG-3718: Linear / Circular Pattern committed a Count and Spacing (or Angle) recalled from an earlier use that
  the panel did not show (2 copies at pitch 200 while the panel read 3 / 20); the instance values are not
  remembered, so the commit is what the panel shows.
- BUG-3719: after a commit Pattern and Mirror re-opened on their own result, so the next Enter patterned the
  pattern (LinearPattern001 of LinearPattern) and panel edits went nowhere; they go back to targeting instead.
- BUG-3960 / BUG-3974 / BUG-3975: in a turned PartDesign Body the panel's X/Y/Z was the Body's own axis; it is
  the world axis (through the centre for a circular pattern), as for a loose solid.
- BUG-3722: "added no material ... the copies land inside the existing solid" for copies lying apart from it.
"""

from __future__ import annotations

import ast
import sys
import types
import unittest
from pathlib import Path

_TEST = Path(__file__).resolve().parent
_MODULE = _TEST.parent
for _path in (str(_TEST), str(_MODULE)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({"FoamApp": types.ModuleType("FoamApp"), "FoamGui": types.ModuleType("FoamGui")})
with _STUBS:
    from Gui import options_host
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def _source(*parts):
    return (_MODULE.joinpath(*parts)).read_text(encoding="utf-8")


def _block(text, start, end):
    i = text.index(start)
    return text[i:text.index(end, i)]


def _fields(class_name):
    """The OptionField(...) calls of a command class in Gui/commands.py: name -> keyword names and values."""
    tree = ast.parse(_source("Gui", "commands.py"))
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == class_name)
    found = {}
    for node in ast.walk(cls):
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "OptionField" and node.args:
            name = node.args[0].value
            found[name] = {kw.arg: ast.literal_eval(kw.value) for kw in node.keywords
                           if kw.arg == "remember"}
    return found


class PanelValuesAreCommitted(unittest.TestCase):
    def test_instance_values_are_not_recalled(self):
        linear = _fields("PatternLinear")
        for name in ("count", "spacing", "count2", "spacing2", "axis", "axis2"):
            self.assertIs(linear[name].get("remember"), False, name)
        circular = _fields("PatternCircular")
        for name in ("count", "angle", "axis"):
            self.assertIs(circular[name].get("remember"), False, name)

    def test_a_count_from_an_earlier_use_is_not_put_back(self):
        count = options_host.OptionField("count", "Count", "int", 3, minimum=1, maximum=10000, remember=False)
        spacing = options_host.OptionField("spacing", "Spacing", default=20.0, remember=False)
        old = {"carry": {"count": ["int", 2], "spacing": ["length", [200.0, "mm"]]},
               "before": {"count": 3, "spacing": [20.0, "mm"]}}
        self.assertEqual(options_host.recalled_options(old, (count, spacing),
                                                       {"count": 3, "spacing": (20.0, "mm")}), {})
        memory = options_host.options_memory((count, spacing), {"count": 2, "spacing": (200.0, "mm")},
                                             {"count": 3, "spacing": (20.0, "mm")}, {"count", "spacing"})
        self.assertEqual(memory["carry"], {})


class RearmAfterCommit(unittest.TestCase):
    def test_pattern_and_mirror_do_not_reopen_on_their_result(self):
        for tool in ("Pattern", "Mirror"):
            self.assertFalse(options_host.stays_on_result(tool), tool)
        for tool in ("Pull", "Move", "Scale", ""):
            self.assertTrue(options_host.stays_on_result(tool), tool)

    def test_fillet_and_chamfer_rearm_for_the_next_edge(self):
        """BUG-4069 (R405): the edge a Fillet rounds is gone from the result; the re-find took the nearest line
        left, the round's tangent edge, and the reopened Fillet's refusal there followed the success report."""
        edge = ("Edge", "Line", None, (20.0, 0.0, 15.0), 30.0)
        tangent = ("Edge", "Line", None, (19.0, 0.0, 15.0), 30.0)  # where the R 1 round meets the side face
        self.assertEqual(options_host.match_element(edge, [("Edge12", tangent)]), "Edge12")
        for tool in ("Fillet", "Chamfer"):
            self.assertFalse(options_host.stays_on_result(tool), tool)

    def test_stay_on_result_consults_it_before_reopening(self):
        body = _block(_source("Gui", "options_host.py"), "    def stay_on_result(", "    def reopen(")
        guard = body.index("stays_on_result(tool_id)")
        self.assertLess(guard, body.index("_reselect("))
        self.assertIn("clearSelection()", body[guard:body.index("_reselect(")])


class BodyAxesAreWorldAxes(unittest.TestCase):
    def setUp(self):
        from foamcad.cad import features
        self.matches = features.origin_axis_matches

    def test_an_unturned_body_keeps_its_origin_axis(self):
        self.assertTrue(self.matches((1, 0, 0), (200, 0, 0), (1, 0, 0)))
        self.assertTrue(self.matches((0, 0, 1), (0, 0, 50), (0, 0, 1), (0, 0, 0)))

    def test_a_turned_body_does_not(self):
        self.assertFalse(self.matches((0, 1, 0), (0, 0, 0), (1, 0, 0)))  # r90 about Z: body X is world Y
        self.assertFalse(self.matches((0.0, 0.7071, 0.7071), (0, 0, 0), (0, 0, 1), (0, 0, 0)))  # tilt

    def test_a_moved_body_does_not_turn_about_the_world_axis(self):
        self.assertFalse(self.matches((0, 0, 1), (200, 0, 0), (0, 0, 1), (0, 0, 0)))
        self.assertTrue(self.matches((0, 0, 1), (200, 0, 0), (0, 0, 1), (200, 0, 0)))

    def test_the_body_paths_use_the_world_axis(self):
        text = _source("foamcad", "cad", "features.py")
        linear = _block(text, "def pattern_linear(", "def pattern_circular(")
        circular = _block(text, "def pattern_circular(", "# ---------------------------------------------------------------- surfaces")
        self.assertIn('_body_world_axis(ctx, body, axis, "LinearPattern")', linear)
        self.assertIn('_body_world_axis(ctx, body, axis, "PolarPattern", centre)', circular)
        self.assertNotIn("_body_axis(ctx, body, axis)", linear + circular)
        self.assertNotIn("centre= is not supported", circular)

    def test_no_material_says_the_copies_may_lie_apart(self):
        text = _block(_source("foamcad", "cad", "features.py"), "def _finish_transform(", "def mirror(")
        self.assertIn("do not touch it", text)
        self.assertNotIn("the copies land inside the existing solid\"", text)


if __name__ == "__main__":
    unittest.main()
