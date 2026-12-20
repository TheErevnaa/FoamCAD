# SPDX-License-Identifier: LGPL-2.1-or-later
"""Fix round 6, STALE-TOOLS 11.C: relabels, duplicate labels, Combine panel, Free Edges.

Plain CPython, FoamCAD faked.  Command text is read from the source (AST) so the
test does not depend on a Qt-capable import.
"""

from __future__ import annotations

import ast
import sys
import types
import unittest
from collections import defaultdict
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
if str(MODULE) not in sys.path:
    sys.path.insert(0, str(MODULE))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins below are in sys.modules only while this module imports and runs
_STUBS = ModuleStubs({})

for _name in ("FoamApp", "FoamGui"):
    if _name not in sys.modules:
        _STUBS.stubs[_name] = types.ModuleType(_name)
with _STUBS:
    sys.modules["FoamApp"].ActiveDocument = getattr(sys.modules["FoamApp"], "ActiveDocument", None)

    from Gui import ribbon_spec  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def _class_text(path, class_name, attribute):
    tree = ast.parse((MODULE / path).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            for stmt in node.body:
                if (isinstance(stmt, ast.Assign) and len(stmt.targets) == 1
                        and getattr(stmt.targets[0], "id", "") == attribute):
                    return ast.literal_eval(stmt.value)
    raise AssertionError("%s.%s.%s not found" % (path, class_name, attribute))


def _buttons():
    """First ribbon occurrence of each action (cross-tab repeats may relabel)."""
    found = {}
    for _t, _g, b in ribbon_spec.iter_buttons():
        found.setdefault(b.action, b)
    return found


#: action -> (ribbon label, file, class, menu_text)
RELABELS = {
    "FoamCAD_AssemblyCreate": ("New Assembly", "Gui/commands_assembly.py", "AssemblyCreate", "New Assembly"),
    "FoamCAD_SketchConstrain": ("Sized Rectangle", "Gui/commands_document.py", "SketchConstrain", "Sized Rectangle"),
    "FoamCAD_QueryJobStatus": ("Job Status", "Gui/commands_query.py", "QueryJobStatus", "Job Status"),
    "FoamCAD_ChtSplit": ("CHT Contact", "Gui/commands.py", "ChtSplit", "CHT Contact"),
    "FoamCAD_ParamCompare": ("Compare Variants", "Gui/commands_param.py", "CompareRevisions", "Compare Variants"),
    "FoamCAD_QueryRevisionComparison": ("Revision Summary", "Gui/commands_query.py",
                                        "QueryRevisionComparison", "Revision Summary"),
    "FoamCAD_QueryGeometryProperties": ("Mass Properties", "Gui/commands_query.py",
                                        "QueryGeometryProperties", "Mass Properties"),
    "FoamCAD_PrepAnalyze": ("Check Geometry", "Gui/commands.py", "PrepAnalyze", "Check Geometry"),
    "FoamCAD_AssemblyJointQuery": ("Joint diagnostics", "Gui/commands_assembly.py",
                                   "AssemblyJointQuery", "Joint diagnostics"),
    "FoamCAD_AutoGroup": ("Suggest Groups", "Gui/commands_regions.py", "AutoGroup", "Suggest Groups"),
    "FoamCAD_DirectCombineMerge": ("Combine", "Gui/commands_direct.py", "CombineMerge", "Combine"),
    "FoamCAD_DeleteWithHistory": ("Delete with Operands", "Gui/commands_display.py",
                                  "DeleteWithHistory", "Delete with Operands"),
    "FoamCAD_Shell": ("Shell", "Gui/commands.py", "Shell", "Shell"),
    "FoamCAD_OffsetFace": ("Offset Face", "Gui/commands.py", "OffsetFace", "Offset Face"),
    "FoamCAD_SurfaceFill": ("Surface Fill", "Gui/commands_surface.py", "SurfaceFill", "Surface Fill"),
    "FoamCAD_SurfaceExtend": ("Extend Surface", "Gui/commands_surface.py", "SurfaceExtend", "Extend Surface"),
    "FoamCAD_SurfaceTrim": ("Trim Surface", "Gui/commands_surface.py", "SurfaceTrim", "Trim Surface"),
    "FoamCAD_SurfaceOffset": ("Offset Surface", "Gui/commands_surface.py", "SurfaceOffset", "Offset Surface"),
    "FoamCAD_CurveIntersect": ("Curve Intersect", "Gui/commands_surface.py", "CurveIntersect", "Curve Intersect"),
}

#: Old words that search must still find.
OLD_WORDS = {
    "FoamCAD_AssemblyCreate": "create",
    "FoamCAD_SketchConstrain": "constrain",
    "FoamCAD_QueryJobStatus": "operation journal",
    "FoamCAD_ChtSplit": "split fluid solid",
    "FoamCAD_AutoGroup": "auto group",
    "FoamCAD_DeleteWithHistory": "history",
    "FoamCAD_Shell": "thickness",
    "FoamCAD_OffsetFace": "offset",
    "FoamCAD_SurfaceFill": "fill",
    "FoamCAD_SurfaceExtend": "extend",
    "FoamCAD_SurfaceTrim": "trim",
    "FoamCAD_SurfaceOffset": "offset",
    "FoamCAD_CurveIntersect": "intersect",
    "FoamCAD_DirectCombineMerge": "merge",
    "FoamCAD_PrepAnalyze": "inspect",
}


class RelabelTests(unittest.TestCase):
    def test_ribbon_label_and_menu_text_agree_with_the_plan(self):
        buttons = _buttons()
        for action, (label, path, cls, menu_text) in RELABELS.items():
            with self.subTest(action=action):
                self.assertIn(action, buttons)
                self.assertEqual(buttons[action].label, label)
                self.assertEqual(_class_text(path, cls, "menu_text"), menu_text)

    def test_old_names_stay_searchable(self):
        for action, word in OLD_WORDS.items():
            with self.subTest(action=action):
                self.assertIn(word, ribbon_spec.SEARCH_KEYWORDS.get(action, "").lower())

    def test_repair_check_is_check_geometry(self):
        labels = [b.label for t, g, b in ribbon_spec.iter_buttons()
                  if b.action == "FoamCAD_PrepAnalyze"]
        self.assertEqual(set(labels), {"Check Geometry"})

    def test_combine_tooltip(self):
        self.assertEqual(_class_text("Gui/commands_direct.py", "CombineMerge", "tool_tip"),
                         "Combine two bodies: merge, subtract or intersect")

    def test_delete_with_operands_keeps_its_id_and_shortcut_text(self):
        self.assertIn("Shift+Delete", _class_text("Gui/commands_display.py", "DeleteWithHistory", "tool_tip"))

    def test_three_compare_names_are_distinct(self):
        names = {_class_text("Gui/commands_document.py", "RevisionCompare", "menu_text"),
                 _class_text("Gui/commands_param.py", "CompareRevisions", "menu_text"),
                 _class_text("Gui/commands_query.py", "QueryRevisionComparison", "menu_text")}
        self.assertEqual(len(names), 3)

    def test_panel_titles_follow_the_relabel(self):
        source = (MODULE / "Gui/commands.py").read_text(encoding="utf-8")
        shell = source[source.index("class Shell("):source.index("class ", source.index("class Shell(") + 10)]
        self.assertIn('"Shell", "Shell", fields', shell)
        self.assertNotIn("Thickness:", shell)
        direct = (MODULE / "Gui/commands_direct.py").read_text(encoding="utf-8")
        self.assertIn('"Pull", "Shell Faces", fields', direct)
        regions = (MODULE / "Gui/commands_regions.py").read_text(encoding="utf-8")
        self.assertIn("Suggested groups (advisory)", regions)


class DuplicateLabelTests(unittest.TestCase):
    def test_no_two_commands_share_a_label_on_design_surface_sketch(self):
        by_label = defaultdict(set)
        for tab, _group, button in ribbon_spec.iter_buttons():
            if tab.label in ("Design", "Surface", "Sketch") and button.status != "native":
                by_label[button.label].add(button.action)
        clashes = {label: sorted(actions) for label, actions in by_label.items() if len(actions) > 1}
        self.assertEqual(clashes, {})

    def test_surface_labels_do_not_collide_with_stock_sketcher_names_either(self):
        design_surface = defaultdict(set)
        for tab, _group, button in ribbon_spec.iter_buttons():
            if tab.label in ("Design", "Surface") and button.status != "native":
                design_surface[button.label].add(button.action)
        for label in ("Trim", "Extend", "Offset"):
            self.assertNotIn(label, design_surface, label)


class FuseGroupRemovedTests(unittest.TestCase):
    def test_fuse_cut_common_are_off_the_ribbon(self):
        buttons = _buttons()
        for action in ("FoamCAD_Fuse", "FoamCAD_Cut", "FoamCAD_Common"):
            self.assertNotIn(action, buttons)

    def test_combine_keeps_its_subtract_and_intersect_entries(self):
        combine = _buttons()["FoamCAD_DirectCombineMerge"]
        self.assertEqual([m.action for m in combine.menu],
                         ["FoamCAD_DirectCombineSubtract", "FoamCAD_DirectCombineIntersect"])

    def test_commands_stay_registered_with_exemption_reasons(self):
        tree = ast.parse((MODULE / "Test/ribbon_coverage_check.py").read_text(encoding="utf-8"))
        exempt = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.AnnAssign) and getattr(node.target, "id", "") == "RIBBON_EXEMPT":
                exempt = ast.literal_eval(node.value)
        commands = (MODULE / "Gui/commands.py").read_text(encoding="utf-8")
        for action in ("FoamCAD_Fuse", "FoamCAD_Cut", "FoamCAD_Common"):
            self.assertIn('"%s": ' % action, commands)
            self.assertIn("Combine", exempt.get(action, ""), action)

    def test_search_still_finds_the_old_boolean_words(self):
        for action, word in (("FoamCAD_DirectCombineMerge", "fuse"),
                             ("FoamCAD_DirectCombineSubtract", "cut"),
                             ("FoamCAD_DirectCombineIntersect", "common")):
            self.assertIn(word, ribbon_spec.SEARCH_KEYWORDS[action])


class CombineRequestTests(unittest.TestCase):
    def setUp(self):
        from Gui import commands_direct
        self.build = commands_direct.combine_request

    def test_merge_is_the_direct_combine_op_with_refine_and_gap(self):
        op, params = self.build({"operation": "Merge", "refine": True, "merge_gap": 0.2,
                                 "swap": False, "body_merge": False}, "A", "B")
        self.assertEqual(op, "DIRECT.COMBINE.MERGE")
        self.assertEqual(params, {"base": "A", "tool": "B", "refine": True, "merge_gap": 0.2})

    def test_zero_gap_is_not_sent(self):
        _op, params = self.build({"operation": "Intersect", "refine": False, "merge_gap": 0.0,
                                  "swap": False, "body_merge": False}, "A", "B")
        self.assertNotIn("merge_gap", params)
        self.assertIs(params["refine"], False)

    def test_swap_exchanges_base_and_tool(self):
        op, params = self.build({"operation": "Subtract", "refine": True, "merge_gap": 0.0,
                                 "swap": True, "body_merge": False}, "A", "B")
        self.assertEqual((op, params["base"], params["tool"]), ("DIRECT.COMBINE.SUBTRACT", "B", "A"))

    def test_partdesign_body_merge_routes_to_cad_body_merge(self):
        for operation, kind in (("Merge", "fuse"), ("Subtract", "cut"), ("Intersect", "common")):
            op, params = self.build({"operation": operation, "refine": True, "merge_gap": 0.0,
                                     "swap": False, "body_merge": True}, "A", "B")
            self.assertEqual(op, "CAD.BODY.MERGE")
            self.assertEqual(params, {"base": "A", "tools": ["B"], "type": kind})

    def test_panel_fields_carry_the_old_fuse_options(self):
        fields = self.fields = __import__("Gui.commands_direct", fromlist=["x"]).combine_fields(
            "Merge", refine_default=True, in_body=False)
        names = [f.name for f in fields]
        for name in ("operation", "refine", "merge_gap", "swap", "body_merge", "suggest_walls"):
            self.assertIn(name, names)
        self.assertEqual(next(f for f in fields if f.name == "operation").default, "Merge")
        self.assertEqual(next(f for f in fields if f.name == "body_merge").label, "Merge as PartDesign Body")
        preset = __import__("Gui.commands_direct", fromlist=["x"]).combine_fields(
            "Intersect", refine_default=True, in_body=True)
        self.assertEqual(next(f for f in preset if f.name == "operation").default, "Intersect")
        self.assertTrue(next(f for f in preset if f.name == "body_merge").default)

    def test_subtract_and_intersect_commands_open_the_same_panel(self):
        from Gui import commands_direct
        for cls, preset in ((commands_direct.CombineSubtract, "Subtract"),
                            (commands_direct.CombineIntersect, "Intersect")):
            self.assertEqual(getattr(cls, "preset", None), preset)
        self.assertEqual(commands_direct.CombineMerge.preset, "Merge")


class FreeEdgeSummaryTests(unittest.TestCase):
    def setUp(self):
        from Gui import panel_query
        self.summary = panel_query.analysis_summary

    def test_empty_free_edges_says_what_was_checked(self):
        self.assertEqual(self.summary("free-edges", 0, 3, []),
                         "No free edges: 3 bodies checked, shells closed")
        self.assertEqual(self.summary("free-edges", 0, 1, []),
                         "No free edges: 1 body checked, shells closed")

    def test_findings_keep_the_count_and_the_hint(self):
        text = self.summary("free-edges", 4, 1, [])
        self.assertIn("4 finding(s) on 1 checked body", text)
        self.assertIn("Click a finding", text)

    def test_unchecked_bodies_are_named_and_never_counted_clean(self):
        self.assertIn("NOT CHECKED: Box: boom", self.summary("free-edges", 0, 1, ["Box: boom"]))
        self.assertNotIn("shells closed", self.summary("free-edges", 0, 1, ["Box: boom"]))
        self.assertEqual(self.summary("free-edges", 0, 0, ["Box: boom"]), "NOT CHECKED - Box: boom")

    def test_findings_left_out_are_counted(self):
        # M7 D-B045-6: Faults on an open tray shows 1 of 2 findings; the summary says so
        text = self.summary("faults", 1, 1, [], 2)
        self.assertIn("1 finding(s) on 1 checked body; 1 other finding(s) not shown here", text)
        self.assertNotIn("other finding", self.summary("faults", 2, 1, [], 2))

    def test_faults_view_keeps_the_generic_empty_text(self):
        self.assertNotIn("shells closed", self.summary("faults", 0, 2, []))

    def test_free_edges_tooltip(self):
        buttons = _buttons()
        self.assertEqual(buttons["ui:analysis-free-edges"].label, "Free Edges")
        from Gui import ribbon
        self.assertIn("edges used by one face", ribbon.UI_TOOLTIPS["ui:analysis-free-edges"])


if __name__ == "__main__":
    unittest.main()
