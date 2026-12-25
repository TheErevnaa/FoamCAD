# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-026 wave 6: the pure rule logic of the screen-rule and grid-replay GUI checks (w6_rules)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import w6_rules as R  # noqa: E402
from Gui import ribbon_spec  # noqa: E402


class ToolsFromTheRibbon(unittest.TestCase):
    def test_value_tools_come_from_the_ribbon_spec(self):
        tools = R.value_tools(ribbon_spec.iter_buttons())
        actions = [t[0] for t in tools]
        for action in ("FoamCAD_Pull", "FoamCAD_MoveFace", "FoamCAD_Fillet", "FoamCAD_Shell",
                       "FoamCAD_DirectCombineMerge", "FoamCAD_OffsetFace"):
            self.assertIn(action, actions)
        self.assertEqual(len(actions), len(set(actions)))
        for action, _label, facade, pick in tools:
            self.assertEqual(R.PICK_BY_ACTION.get(action) or R.PICK_BY_FACADE[facade], pick)
        self.assertEqual(dict((t[0], t[3]) for t in tools)["FoamCAD_DirectEditRelations"], "cyl_face")

    def test_every_pick_facade_is_on_the_ribbon(self):
        facades = {b.facade for _t, _g, b in ribbon_spec.iter_buttons()}
        self.assertEqual(sorted(set(R.PICK_BY_FACADE) - facades), [])

    def test_uncovered_operations_are_listed_not_dropped(self):
        rows = list(ribbon_spec.iter_buttons())
        missing = R.not_covered(rows)
        self.assertNotIn("DIRECT.PULL.PLANAR", missing)
        self.assertTrue(missing)
        self.assertTrue(all(f not in R.PICK_BY_FACADE for f in missing))

    def test_grid_rows_name_ribbon_actions(self):
        actions = {b.action for _t, _g, b in ribbon_spec.iter_buttons()}
        self.assertEqual(sorted(set(R.GRID_ROWS) - actions), [])
        for cells in R.GRID_ROWS.values():
            self.assertTrue(set(cells) <= set(R.KINDS))
            self.assertTrue(all(all(b.startswith("BUG-") for b in rows) for rows in cells.values()))


class Shards(unittest.TestCase):
    tools = [("A", "Pull"), ("B", "Move"), ("C", "Fill"), ("D", "Shell"), ("E", "Draft")]

    def test_all(self):
        self.assertEqual(R.select_shard(self.tools, ""), self.tools)
        self.assertEqual(R.select_shard(self.tools, None), self.tools)

    def test_round_robin_covers_each_once(self):
        parts = [R.select_shard(self.tools, "%d/3" % i) for i in (1, 2, 3)]
        self.assertEqual(sorted(sum(parts, [])), sorted(self.tools))
        self.assertEqual(parts[0], [("A", "Pull"), ("D", "Shell")])

    def test_names_and_labels(self):
        self.assertEqual(R.select_shard(self.tools, "b, shell"), [("B", "Move"), ("D", "Shell")])
        self.assertEqual(R.select_shard(self.tools, "A+fill"), [("A", "Pull"), ("C", "Fill")])

    def test_bad_shard(self):
        with self.assertRaises(ValueError):
            R.select_shard(self.tools, "4/3")


class TextRules(unittest.TestCase):
    def test_python_text(self):
        for text in ("Not applied: 'NoneType' object has no attribute 'Shape'",
                     "Traceback (most recent call last):", "TypeError: f() takes 2 positional arguments but 3 were given",
                     "tuple index out of range", "Part.OCCError: BRep_API: command not done",
                     "Standard_ConstructionError", "File \"x.py\", line 3"):
            self.assertIsNotNone(R.python_text(text), text)
        for text in ("Pull: 3 mm added to Face6", "Not applied: the face is not planar", "", None,
                     "Select a face to pull"):
            self.assertIsNone(R.python_text(text), text)

    def test_rolled_back(self):
        for text in ("ROLLED_BACK: DIRECT.PULL.PLANAR", "Change rolled back", "roll back"):
            self.assertTrue(R.says_rolled_back(text))
        self.assertFalse(R.says_rolled_back("Pulled 3 mm"))

    def test_internal_text_allows_the_not_applied_prefix(self):
        self.assertIsNone(R.internal_text("Not applied: DIRECT.PULL.PLANAR: the face is not planar"))
        self.assertEqual(R.internal_text("refused by CAD.BODY.MERGE"), "CAD.BODY.MERGE")
        self.assertEqual(R.internal_text("ROLLED_BACK"), "ROLLED_BACK")
        self.assertIsNotNone(R.internal_text("KeyError: 'x'"))

    def test_kernel_text(self):  # BUG-4543
        for text in ("Combine: Not applied: Fusion could not be built: Null shape. The model is unchanged.",
                     "StdFail_NotDone", "Standard_ConstructionError", "MultiFusion failed"):
            self.assertIsNotNone(R.kernel_text(text), text)
        for text in ("Combine: Not applied: S is a surface, not a solid", "", None, "the shape is null-free"):
            self.assertIsNone(R.kernel_text(text), text)

    def test_intersect_wording(self):  # BUG-4544
        old = "Combine: Not applied: Common could not be built: Common with merge gap 3 mm: the result has no solids."
        new = ("Combine: Not applied: K02_cyl does not overlap K01_box, so nothing would be kept: move the bodies so "
               "they overlap, then intersect again.")
        self.assertIsNotNone(R.intersect_wording_problem("FoamCAD_DirectCombineIntersect", old))
        self.assertIsNone(R.intersect_wording_problem("FoamCAD_DirectCombineIntersect", new))
        self.assertIsNone(R.intersect_wording_problem("FoamCAD_DirectCombineSubtract", old))
        self.assertIsNone(R.intersect_wording_problem("FoamCAD_DirectCombineIntersect", ""))
        # the status bar truncates: the lead phrase alone is Subtract's wording
        self.assertIsNone(R.intersect_wording_problem("FoamCAD_DirectCombineIntersect", new[:88] + "…"))
        self.assertIsNotNone(R.intersect_wording_problem("FoamCAD_DirectCombineIntersect", "Common: bodies overlap badly"))

    def test_status_texts(self):
        st = {"status_bar": {"message": "m", "labels": ["a", ""]}, "panel": {"messages": [{"text": "p"}, "q"]}}
        self.assertEqual(R.status_texts(st), ["m", "a", "p", "q"])
        self.assertEqual(R.status_texts({}), [])
        # the progress label of the harness's own MCP request is not the tool's text
        self.assertEqual(R.status_texts({"status_bar": {"message": "FoamCAD agent", "labels": ["FoamCAD agent", "b"]}}),
                         ["b"])


class Numbers(unittest.TestCase):
    def test_number(self):
        self.assertEqual(R.number("12.5 mm"), 12.5)
        self.assertEqual(R.number("-3,0 °"), -3.0)
        self.assertEqual(R.number(4), 4.0)
        self.assertIsNone(R.number("mm"))
        self.assertIsNone(R.number(True))

    def test_same_number_respects_shown_precision(self):
        self.assertTrue(R.same_number("3 mm", "3.00 mm"))
        self.assertTrue(R.same_number("3.0 mm", 3.04))
        self.assertFalse(R.same_number("3.0 mm", 3.2))
        self.assertTrue(R.same_number("2.50 mm", "2.5"))
        self.assertFalse(R.same_number("0 mm", "3 mm"))
        self.assertFalse(R.same_number(None, "3"))

    def test_test_value_differs(self):
        self.assertEqual(R.test_value("0 mm"), 3.0)
        self.assertEqual(R.test_value("3 mm"), 2.0)
        self.assertEqual(R.test_value("7 °", "angle"), 9.0)


class Geometry(unittest.TestCase):
    def test_bounds_and_inside(self):
        box = R.bounds([[10, 20], [30, 5], None])
        self.assertEqual(box, [10, 5, 30, 20])
        self.assertTrue(R.inside([12, 6], box))
        self.assertFalse(R.inside([40, 6], box))
        self.assertTrue(R.inside([40, 6], box, slack=10))
        self.assertIsNone(R.bounds([]))
        self.assertFalse(R.inside(None, box))

    def test_follows(self):
        self.assertTrue(R.follows([0, 0], [30, 0], 3.0, 10.0))
        self.assertFalse(R.follows([0, 0], [0, 0], 3.0, 10.0))  # BUG-3555: the handle stays put
        self.assertFalse(R.follows([0, 0], [60, 0], 3.0, 10.0))  # twice as far
        self.assertTrue(R.follows([0, 0], [0, 0], 3.0, 1.0))  # under 4 px expected: not judged
        self.assertTrue(R.follows([0, 0], [0, 0], 3.0, None))
        self.assertFalse(R.follows(None, [0, 0], 3.0, 10.0))
        self.assertTrue(R.follows([0, 0], [45, 0], 3.0, 10.0, pixels_per_mm_after=20.0))  # perspective: mean 15
        self.assertTrue(R.follows([0, 0], [9, 0], 7.0, 1.0))  # 2 px of rounding on a short move

    def test_zero_point(self):
        pad = {"centre": [751.0, 500.0], "increase": [0.0, -1.0], "pixels_per_mm": 3.3}
        self.assertEqual(R.zero_point(pad, 10.0), [751.0, 533.0])  # drawn at the end of the default 10 mm
        self.assertEqual(R.zero_point(pad, None), [751.0, 500.0])
        self.assertEqual(R.zero_point(dict(pad, pixels_per_mm=None), 10.0), [751.0, 500.0])

    def test_below_fold(self):
        fields = [{"field": "a", "rect": [0, 10, 50, 20], "kind": "spin"},
                  {"field": "b", "full_rect": [0, 400, 50, 20], "rect": [0, 400, 50, 5], "kind": "checkbox"},
                  {"field": "c", "rect": [0, 900, 50, 20], "kind": "spin", "visible": False}]
        self.assertEqual(R.below_fold(fields, 0, 410), ["b"])
        self.assertEqual(R.below_fold(fields, 0, 1000), [])

    def test_handle_options_and_fields(self):
        hs = [{"option": "distance", "id": "distance"}, {"option": "distance", "id": "distance_other"}, {"id": "x"}]
        self.assertEqual(list(R.handle_options(hs)), ["distance"])
        self.assertEqual(R.handle_options(hs)["distance"]["id"], "distance")
        self.assertEqual(R.field_by_key([{"field": "a"}, {"field": "b"}], "b"), {"field": "b"})
        self.assertIsNone(R.field_by_key([], "b"))


class Labels(unittest.TestCase):
    def test_fail_label_names_rule_and_rows(self):
        self.assertEqual(R.fail_label("R4", "Pull", "reopened at 3"), "[R4 BUG-3556] Pull: reopened at 3")
        self.assertEqual(R.fail_label("R1", "Pull", "x"), "[R1] Pull: x")
        self.assertEqual(R.fail_label("G", "Pull", "x", ("BUG-1",)), "[G BUG-1] Pull: x")
        self.assertTrue(all(isinstance(v[1], tuple) for v in R.RULES.values()))


class Grid(unittest.TestCase):
    def test_grade(self):
        g = dict(opened=True, refusal="", committed=True, changed=True, undo_exact=True, internal="")
        self.assertEqual(R.grade_cell(**g), "PASS")
        self.assertEqual(R.grade_cell(**dict(g, refusal="Not a solid", committed=False)), "REFUSED-plain")
        self.assertTrue(R.grade_cell(**dict(g, internal="KeyError")).startswith("FAIL: internal"))
        self.assertTrue(R.grade_cell(**dict(g, changed=False)).startswith("FAIL"))
        self.assertTrue(R.grade_cell(**dict(g, undo_exact=False)).startswith("FAIL"))
        self.assertTrue(R.grade_cell(**dict(g, opened=False, committed=False)).startswith("FAIL"))
        self.assertTrue(R.grade_cell(**dict(g, committed=False)).startswith("FAIL"))

    def test_inventory_diff(self):
        a = {"B": (24000.0, 6, (0, 0, 0, 40, 30, 20), True)}
        self.assertEqual(R.inventory_diff(a, {"B": (24000.0000001, 6, (0, 0, 0, 40, 30, 20.0000001), True)}), {})
        self.assertIn("B", R.inventory_diff(a, {"B": (27600.0, 6, (0, 0, 0, 40, 30, 23), True)}))
        self.assertIn("C", R.inventory_diff(a, dict(a, C=(1.0, 6, (0,) * 6, True))))

    def test_grid_rows(self):
        self.assertEqual(R.grid_rows("FoamCAD_Pull", "K03_extrude"), ("BUG-3680",))
        self.assertEqual(R.grid_rows("FoamCAD_Pull", "K01_box"), ())
        self.assertEqual(R.grid_rows("nope", "K01_box"), ())


if __name__ == "__main__":
    unittest.main()
