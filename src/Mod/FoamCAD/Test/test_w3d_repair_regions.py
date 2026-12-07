# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 3-D: the pure helpers of the Repair and Regions panels (Gui modules compiled alone)."""

import ast
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from foamcad.facade import Quantity  # noqa: E402


def _functions(path, *names):
    """Module-level functions of a Gui file, compiled alone (the Gui modules need the GUI)."""
    tree = ast.parse((ROOT / path).read_text(encoding="utf-8"))
    nodes = [n for n in tree.body if (isinstance(n, ast.FunctionDef) and n.name in names)
             or (isinstance(n, (ast.Assign, ast.AnnAssign)) and any(
                 getattr(t, "id", None) in names for t in getattr(n, "targets", [getattr(n, "target", None)])))]
    namespace = {"Quantity": Quantity, "tr": lambda text: text}
    exec(compile(ast.Module(nodes, []), path, "exec"), namespace)  # noqa: S102 - our own source
    return namespace


def mm(value, unit="mm"):
    return Quantity(value, unit)


class FixAllTolerance(unittest.TestCase):
    """BUG-3032: a recalled tolerance 1.01 mm over a maximum deviation 0.1 mm made every Fix All run refused."""

    def setUp(self):
        self.error = _functions("Gui/commands_repair.py", "_mm", "fix_tolerance_error")["fix_tolerance_error"]

    def test_tolerance_above_the_maximum_is_refused_with_a_reason(self):
        reason = self.error({"tolerance": mm(1.01), "max_deviation": mm(0.1)})
        self.assertIn("maximum deviation", reason)
        self.assertIn("1.01", reason)

    def test_units_are_compared_in_mm(self):
        self.assertIsNone(self.error({"tolerance": mm(0.05), "max_deviation": mm(0.01, "cm")}))
        self.assertIsNotNone(self.error({"tolerance": mm(0.2), "max_deviation": mm(0.01, "cm")}))

    def test_defaults_and_equal_values_run(self):
        self.assertIsNone(self.error({"tolerance": mm(0.01), "max_deviation": mm(0.1)}))
        self.assertIsNone(self.error({"tolerance": mm(0.1), "max_deviation": mm(0.1)}))
        self.assertIsNone(self.error({"tolerance": mm(1.0), "max_deviation": mm(0.0)}))

    def test_apply_refuses_beside_the_field_before_the_operation(self):
        tree = ast.parse((ROOT / "Gui/commands_repair.py").read_text(encoding="utf-8"))
        tool = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "RepairFixAll")
        apply = next(n for n in ast.walk(tool) if isinstance(n, ast.FunctionDef) and n.name == "apply")
        source = ast.unparse(apply)
        self.assertLess(source.index("FieldError('tolerance'"), source.index("invoke("))


class SelectionRuleFilters(unittest.TestCase):
    """BUG-2777: every DIRECT.SELECT.RULE filter key has a control in the Selection Rules dock."""

    def setUp(self):
        ns = _functions("Gui/panel_rules.py", "NORMAL_AXES", "INTERNAL_CHOICES", "ANY_SURFACE", "legacy_filters",
                        "advanced_filters_set")
        self.filters, self.marked = ns["legacy_filters"], ns["advanced_filters_set"]

    def test_defaults_send_nothing_and_leave_the_group_unmarked(self):
        self.assertEqual(self.filters(), {})
        self.assertFalse(self.marked())

    def test_every_filter_is_sent_with_its_unit(self):
        out = self.filters(max_area=5, normal_axis="Z axis", min_area=1, min_radius=2, max_radius=3,
                           internal="Internal (bores)", surface_type="cylinder")
        self.assertEqual(set(out), {"max_area", "normal_parallel_to", "min_area", "min_radius", "max_radius",
                                    "internal", "surface_type"})
        self.assertEqual((out["min_area"].value, out["min_area"].unit), (1.0, "mm^2"))
        self.assertEqual((out["max_radius"].value, out["max_radius"].unit), (3.0, "mm"))
        self.assertIs(out["internal"], True)
        self.assertIs(self.filters(internal="External")["internal"], False)
        self.assertEqual(self.filters(normal_axis="Z axis"), {"normal_parallel_to": [0.0, 0.0, 1.0]})

    def test_the_advanced_group_is_marked_only_for_its_own_filters(self):
        self.assertTrue(self.marked(min_radius=1.0))
        self.assertTrue(self.marked(surface_type="planar"))
        self.assertFalse(self.marked(internal="Any"))

    def test_the_filters_are_keys_of_the_operation(self):
        from foamcad.facade.param_spec import SPEC
        out = self.filters(max_area=5, normal_axis="X axis", min_area=1, min_radius=2, max_radius=3,
                           internal="External", surface_type="planar")
        self.assertLessEqual(set(out), set(SPEC["DIRECT.SELECT.RULE"]))


class BulkRenameRows(unittest.TestCase):
    """BUG-2777: start / step / overwrite rows show with the operations that read them, and only they are sent."""

    def test_rows_follow_the_operation(self):
        tree = ast.parse((ROOT / "Gui/commands_regions.py").read_text(encoding="utf-8"))
        tool = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "BulkRename")
        table = next(n for n in tool.body if isinstance(n, ast.Assign) and n.targets[0].id == "_FIELDS_FOR")
        rows = ast.literal_eval(table.value)
        self.assertIn("start", rows["number_sequentially"])
        self.assertIn("step", rows["number_sequentially"])
        self.assertEqual(rows["copy_imported_names"], ("overwrite",))
        self.assertEqual(rows["generate_export_names"], ("overwrite",))
        apply = next(n for n in ast.walk(tool) if isinstance(n, ast.FunctionDef) and n.name == "apply")
        self.assertIn("if key in shown", ast.unparse(apply))


if __name__ == "__main__":
    unittest.main()
