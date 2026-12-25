# SPDX-License-Identifier: LGPL-2.1-or-later
"""How analysis answers, the Structure dock and FoamCAD dock styling read.

Covers the fix-J findings of the tool deep dive: analysis numbers above the
fold instead of "committed" (TD-L5-010, TD-L4-008), Copy JSON after Measure
(TD-L5-014), multi-body Faults / Free Edges (TD-L5-015), the Surface Quality
key (TD-L5-011), Mass Properties density (TD-L5-012), the Section View live
preview (TD-L3-006), the Structure dock (P2 #27), unchecked check boxes on the
dark theme (TD-L1-021) and the Inspect toggle (TD-L5-026).

Pure logic is tested directly; GUI wiring is checked in the source, and the
live behaviour is recorded by the fix-J GUI sessions.
"""

from __future__ import annotations

import ast
import json
import re
import sys
import types
import unittest
from pathlib import Path

_MODULE = Path(__file__).resolve().parents[1]
_GUI = _MODULE / "Gui"
sys.path.insert(0, str(_GUI))

import dock_style  # noqa: E402
import result_text as rt  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _layout import source_dir  # noqa: E402


def _source(name):
    return (_GUI / name).read_text(encoding="utf-8")


def _function(name, function):
    tree = ast.parse(_source(name))
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name == function:
            return ast.get_source_segment(_source(name), node)
    raise AssertionError("%s not found in %s" % (function, name))


def _artifact(kind, payload):
    return types.SimpleNamespace(kind=kind, payload=payload)


def _result(command_id, *artifacts, modified=()):
    return types.SimpleNamespace(command_id=command_id, artifacts=list(artifacts),
                                 created=(), modified=list(modified), deleted=(),
                                 status=types.SimpleNamespace(value="COMMITTED"))


MEASURE = {"volume_mm3": 1000.0, "area_mm2": 600.0,
           "bounding_box_mm": {"min": [0, 0, 0], "max": [10, 10, 10]}}
INTERFERENCE = {
    "pairs": [
        {"left": "Box", "right": "Box001", "interferes": True, "common_volume_mm3": 125.0},
        {"left": "Box", "right": "Box002", "interferes": False, "contact_only": True,
         "common_area_mm2": 25.0},
        {"left": "Box001", "right": "Box002", "interferes": False},
    ],
    "interference_count": 1,
    "contact_count": 1,
}


class AnalysisAnswers(unittest.TestCase):
    def test_measure_reports_numbers_not_committed(self):
        line = rt.report_line(_result("CAD.MEASURE", _artifact("measurement", MEASURE)))
        self.assertEqual(line, "Measure: Volume 1000 mm^3; Area 600 mm^2; Bounding box 10 x 10 x 10 mm")
        self.assertNotIn("committed", line)

    def test_interference_reports_counts_volume_and_contact(self):
        lines = rt.artifact_lines([_artifact("interference_report", INTERFERENCE)])
        self.assertEqual(lines, [
            "1 of 3 pair(s) interfere, 1 touch only",
            "Box / Box001: common volume 125 mm^3",
            "Box / Box002: contact area 25 mm^2",
        ])

    def test_a_failed_comparison_is_said(self):  # BUG-4909
        report = {"pairs": [{"left": "A", "right": "B", "interferes": None, "common_volume_mm3": None,
                             "comparison_failed": "the kernel gave up"},
                            {"left": "A", "right": "C", "interferes": True, "common_volume_mm3": None,
                             "comparison_failed": ""}],
                  "interference_count": 1, "contact_count": 0}
        self.assertEqual(rt.artifact_lines([_artifact("interference_report", report)])[1:], [
            "A / B: the comparison failed (the kernel gave up)",
            "A / C overlap; the shared volume could not be measured"])

    def test_an_overlap_under_smallest_volume_is_not_a_contact(self):  # M7 D-B054-5
        report = {"pairs": [{"left": "Base", "right": "Boss", "interferes": False, "contact_only": False,
                             "below_threshold": True, "common_volume_mm3": 2000.0, "threshold_mm3": 3000.0}],
                  "interference_count": 0, "contact_count": 0}
        self.assertEqual(rt.artifact_lines([_artifact("interference_report", report)]), [
            "0 of 1 pair(s) interfere, 0 touch only",
            "Base / Boss: small overlap 2000 mm^3, under the 3000 mm^3 smallest volume reported",
        ])

    def test_a_mutation_is_not_an_analysis(self):
        result = _result("DIRECT.PULL.PLANAR", _artifact("measurement", MEASURE), modified=["Box"])
        self.assertFalse(rt.is_analysis(result))
        self.assertEqual(rt.report_line(result), "Pull planar: done")

    def test_names_are_words(self):
        self.assertEqual(rt.humanize("CAD.WALL_THICKNESS"), "Wall thickness")
        self.assertEqual(rt.status_word(types.SimpleNamespace(
            status=types.SimpleNamespace(value="ROLLED_BACK"))), "rolled back")

    def test_inspect_header_carries_the_numbers(self):
        payload = {"artifacts": [{"kind": "measurement", "payload": {"distance_mm": 12.5}}]}
        self.assertEqual(rt.header_lines("Measure", payload, "summary"),
                         ["Measure", "Distance 12.5 mm", "summary"])

    def test_copy_json_text_for_an_operation_payload(self):
        payload = {"artifacts": [{"kind": "measurement", "payload": MEASURE}]}
        data = json.loads(rt.payload_json("Measure", payload))
        self.assertEqual(data["title"], "Measure")
        self.assertEqual(data["artifacts"][0]["payload"]["volume_mm3"], 1000.0)

    def test_mass_lines_need_a_mass(self):
        self.assertEqual(rt.mass_lines({"mass_kg": None}), [])
        self.assertEqual(rt.mass_lines({"mass_kg": 0.00785, "density_kg_m3": 7850,
                                        "principal_moments_kg_mm2": [1.5, 1.5, 2]}),
                         ["Mass 0.00785 kg (density 7850 kg/m^3)",
                          "Principal moments 1.5, 1.5, 2 kg*mm^2"])

    def test_surface_quality_key(self):
        self.assertIn("Yellow: insufficient draft", rt.quality_legend("draft", {}))
        legend = rt.quality_legend("curvature", {"faces": [
            {"face": "Face1", "max_curvature": 0.0, "samples": 9},
            {"face": "Face2", "max_curvature": 0.2, "samples": 9}]})
        self.assertEqual(legend, "Blue: 0 1/mm   Green: 0.1 1/mm   Red: 0.2 1/mm "
                                 "(highest curvature)   Grey: not sampled")
        self.assertEqual(rt.artifact_lines([_artifact("curvature", {
            "min_radius_mm": 5.0, "tightest_face": "Face2"})]), ["Tightest radius 5 mm on Face2"])


class GuiWiring(unittest.TestCase):
    def test_report_does_not_say_committed_for_analyses(self):
        body = _function("commands.py", "_report")
        self.assertIn("report_line(result)", body)
        self.assertNotIn("committed", body.split('"""', 2)[-1])

    def test_inspect_header_and_copy_json(self):
        show = _function("panel_query.py", "show_inspect_payload")
        self.assertIn("header_lines(title, payload, summary)", show)
        copy = _function("panel_query.py", "_copy_json")
        self.assertIn("payload_json(", copy)

    def test_inspect_button_toggles(self):
        body = _function("panel_query.py", "show_query_panel")
        self.assertRegex(body, r"dock\.isVisible\(\)[\s\S]*dock\.hide\(\)")

    def test_faults_and_free_edges_check_every_selected_body(self):
        body = _function("panel_query.py", "show_analysis_view")
        self.assertIn("analyse_bodies(objects, show)", body)  # the pairs arrive through `then`
        # every body, one after another, each through `then` (2D.2: the command may run in a worker)
        self.assertIn('invoke("PREP.ANALYZE", target=obj.Name, then=done)',
                      _function("commands_gp7.py", "analyse_bodies"))
        self.assertIn("NOT CHECKED", body)
        self.assertNotIn("runCommand", body)

    def test_mass_properties_has_a_density_field(self):
        source = _source("panel_query.py")
        # BUG-2660: the row is built when a query declares density, by its builder, not in _build
        self.assertIn('"density"', _function("panel_query.py", "_density_rows"))
        self.assertIn('"density": _density_rows', source)
        self.assertIn("mass_lines(", source)

    def test_section_view_previews_live(self):
        body = _function("panel.py", "show_section_panel")
        for signal in ("axis.currentIndexChanged", "offset.valueChanged", "flip.toggled"):
            self.assertIn(signal + ".connect(lambda *_: _section_changed(dock))", body)

    def test_section_check_rows_take_a_click_anywhere(self):
        # BUG-4071: the Flip row ignored a click on its empty right part; the rows use the options-panel RowCheckBox
        body = _function("panel.py", "show_section_panel")
        self.assertNotIn("QtGui.QCheckBox(", body)
        for label in ("Clip the view at the section plane", "Fill the cut face (cap)", "Flip which side is kept"):
            self.assertIn('row_check(tr("%s"), body)' % label, body)
        self.assertIn("row_check = _check_class()", body)

    def test_surface_quality_opens_the_analysis_tool(self):
        # A4-21: the key and colours are the chosen tool's own (Curvature Map / Draft Analysis / Deviation);
        # ISSUE-26: the selection stays, so the tool opens on it.
        body = _function("commands_gp7.py", "SurfaceQuality")
        # PLAN-024 W3-H (BUG-2860): PREP.ANALYZE runs first; "Show in the view" then opens the chosen tool
        self.assertIn("QUALITY_TOOLS[_QUALITY_VIEW[kinds[0]]]", body)
        self.assertNotIn("clearSelection()", body)

    def test_tool_schemas_declare_only_real_options(self):
        source = _source("ribbon_spec.py")
        self.assertNotIn("Record in", source)


class StructureDock(unittest.TestCase):
    def test_axonometric_is_a_real_command(self):
        view = "".join((source_dir() / "Gui" / name).read_text(encoding="utf-8", errors="replace")
                       for name in ("CommandView.cpp", "CommandDoc.cpp"))  # BUG-5076: Std_Properties is in the second
        source = _source("structure.py")
        for command in re.findall(r'"(Std_\w+)"', source):
            self.assertIn('Command("%s")' % command, view, command)
        self.assertNotIn("Std_ViewAxonometric", source)

    def test_first_click_shows_the_dock(self):
        body = _function("structure.py", "toggle_structure")
        self.assertRegex(body, r"existed = [\s\S]*install_structure\(\)[\s\S]*and existed")

    def test_installed_when_a_workbench_activates(self):
        source = (_MODULE / "InitGui.py").read_text(encoding="utf-8")
        self.assertIn("window.workbenchActivated.connect(fire)", source)
        self.assertIn("if _retry_on_workbench(", source)

    def test_initgui_functions_use_no_module_level_names(self):
        # FoamCAD execs InitGui.py with separate globals and locals, so a
        # module-level name read inside a function is a NameError at run time.
        tree = ast.parse((_MODULE / "InitGui.py").read_text(encoding="utf-8"))
        top = set()
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                top.add(node.name)
            elif isinstance(node, ast.Assign):
                top.update(t.id for t in node.targets if isinstance(t, ast.Name))
        used = sorted({
            "%s:%s" % (func.name, name.id)
            for func in ast.walk(tree) if isinstance(func, ast.FunctionDef)
            for name in ast.walk(func)
            if isinstance(name, ast.Name) and isinstance(name.ctx, ast.Load) and name.id in top
        })
        self.assertEqual(used, [])


class CheckboxContrast(unittest.TestCase):
    DARK_PANEL = "#191919"

    def test_stock_border_is_the_defect(self):
        self.assertLess(dock_style.contrast_ratio("#080808", self.DARK_PANEL), 1.2)

    def test_foamcad_border_is_readable(self):
        self.assertGreaterEqual(dock_style.contrast_ratio(dock_style.UNCHECKED_BORDER, self.DARK_PANEL), 3.0)
        self.assertGreaterEqual(dock_style.contrast_ratio(dock_style.UNCHECKED_BORDER, "#ffffff"), 3.0)

    def test_scoped_to_every_foamcad_dock(self):
        names = set()
        for path in _GUI.glob("*.py"):
            text = path.read_text(encoding="utf-8")
            names.update(re.findall(r'_dock\(\s*"(FoamCAD\w+)"', text))
            names.update(re.findall(r'DOCK\w*\s*=\s*"(FoamCAD\w+)"', text))
            names.update(re.findall(r'dock\.setObjectName\(\s*"(FoamCAD\w+)"', text))
        self.assertTrue(names)
        self.assertEqual(sorted(names - set(dock_style.FOAMCAD_DOCKS)), [])
        qss = dock_style.checkbox_qss()
        for name in names:
            self.assertIn("QDockWidget#%s QCheckBox::indicator:unchecked" % name, qss)
        self.assertNotIn("image", qss)  # no new asset

    def test_merge_is_idempotent(self):
        once = dock_style.merged_qss("QLabel { color: red; }")
        self.assertTrue(once.startswith("QLabel { color: red; }"))
        self.assertEqual(dock_style.merged_qss(once), once)

    def test_installed_with_the_shell(self):
        source = (_MODULE / "InitGui.py").read_text(encoding="utf-8")
        self.assertIn('("checkbox contrast", "Gui.dock_style", "install_checkbox_contrast")', source)


if __name__ == "__main__":
    unittest.main()
