# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 3-H: the pure halves of the Parameters, Master Layout, Check Geometry / Surface Quality,
IFC Import and CFD Geometry option fields (BUG-2758/2759/2785/2786/2860/2873/2973/2974/2980/2981/2982).

Each helper turns what a form shows into the operation's params, so a GUI run and the MCP call with the same
keys agree; every key sent is checked against the operation's declared keys. The live half is
`Test/p24_w3h_lane_gui_check.py`.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({})
for _name in ("FoamApp", "FoamGui"):
    if _name not in sys.modules:
        _module = types.ModuleType(_name)
        _module.ActiveDocument = None
        _module.Console = types.SimpleNamespace(PrintMessage=lambda *a, **k: None,
                                                PrintWarning=lambda *a, **k: None,
                                                PrintError=lambda *a, **k: None, PrintLog=lambda *a, **k: None)
        _module.getMainWindow = lambda: None
        _module.Selection = types.SimpleNamespace(getSelection=lambda: [])
        _STUBS.stubs[_name] = _module

with _STUBS:
    from foamcad.facade import Quantity  # noqa: E402
    from foamcad.facade.params import DECLARED  # noqa: E402
    from Gui import commands  # noqa: E402
    from Gui import commands_bim  # noqa: E402
    from Gui import commands_param as P  # noqa: E402
    from Gui import commands_publish_cfd as cfd  # noqa: E402
    from Gui import panel_layout as L  # noqa: E402
    from Gui.options_host import FieldError  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

ROWS = [{"export_name": "width", "display_name": "Width", "type": "integer"},
        {"export_name": "count", "type": "integer"},
        {"export_name": "area", "type": "integer", "formula": "width * 2"}]


class RegisterImpactTests(unittest.TestCase):
    def test_every_flag_on_is_not_sent(self):
        self.assertIsNone(P.impact_payload({}))
        self.assertIsNone(P.impact_payload({key: True for key, _ in P.IMPACT_FLAGS}))

    def test_one_flag_off_sends_all_eleven(self):
        payload = P.impact_payload({"tessellation": False})
        self.assertEqual(len(payload), 11)
        self.assertIs(payload["tessellation"], False)
        self.assertTrue(all(v for k, v in payload.items() if k != "tessellation"))

    def test_impact_is_a_register_key(self):
        self.assertIn("impact", DECLARED["PARAM.REGISTER"])


class TextFieldTests(unittest.TestCase):
    def test_name_list(self):
        self.assertEqual(P.name_list("Pad, Pocket\nPad\n "), ["Pad", "Pocket"])
        self.assertEqual(P.name_list(""), [])

    def test_assignment_map_reads_names_and_refuses_bad_pairs(self):
        self.assertEqual(P.assignment_map("Width = 3; count=4", ROWS), {"width": 3, "count": 4})
        for text, word in (("width 3", "name = value"), ("nope = 1", "not a registered"),
                           ("area = 2", "formula"), ("width = 2.5", "width")):
            with self.assertRaises(ValueError) as caught:
                P.assignment_map(text, ROWS)
            self.assertIn(word, str(caught.exception))

    def test_study_points_one_per_line(self):
        self.assertEqual(P.study_points("width=1, count=2\n\nwidth=3", ROWS),
                         [{"width": 1, "count": 2}, {"width": 3}])
        with self.assertRaises(ValueError) as caught:
            P.study_points("width=1\nwidth=x", ROWS)
        self.assertIn("point 2", str(caught.exception))

    def test_export_path(self):
        self.assertEqual(P.export_path_problem(""), "")
        self.assertEqual(P.export_path_problem("C:/out/s.CSV"), "")
        self.assertEqual(P.export_path_problem("C:/out/s.json"), "")
        self.assertIn(".csv", P.export_path_problem("C:/out/s.txt"))
        for key in ("objects", "points", "export_path"):
            self.assertIn(key, DECLARED["PARAM.STUDY.RUN"])


class ConfigRequestTests(unittest.TestCase):
    def test_add_sends_only_what_is_filled(self):
        self.assertEqual(P.config_request("A"), {"name": "A"})
        params = P.config_request(" B ", values="width=2", suppressed=["Pad"], from_config="A",
                                  properties={"part_number": "P-1", "description": " ", "bogus": "x"},
                                  param_rows=ROWS)
        self.assertEqual(params, {"name": "B", "from_config": "A", "values": {"width": 2},
                                  "suppressed": ["Pad"], "properties": {"part_number": "P-1"}})
        self.assertLessEqual(set(params), set(DECLARED["PARAM.CONFIG.ADD"]))
        with self.assertRaises(ValueError):
            P.config_request("")

    def test_update_sends_only_the_changes(self):
        base = {"name": "A", "suppressed": ["Pad"], "properties": {"part_number": "P-1"}}
        params = P.config_request("A2", suppressed=["Pad"], properties={"part_number": "P-1", "material": "Al"},
                                  base=base)
        self.assertEqual(params, {"name": "A", "new_name": "A2", "properties": {"material": "Al"}})
        self.assertLessEqual(set(params), set(DECLARED["PARAM.CONFIG.UPDATE"]))
        self.assertEqual(P.config_request("A", suppressed=[], base=base)["suppressed"], [])
        with self.assertRaises(ValueError):
            P.config_request("A", suppressed=["Pad"], properties={"part_number": "P-1"}, base=base)


class BindDefaultTests(unittest.TestCase):
    def test_selection_then_kind_then_any_target(self):
        entries = [("Box", "Part::Box", False), ("Sheet", "Spreadsheet::Sheet", True),
                   ("Sketch", "Sketcher::SketchObject", True)]
        self.assertEqual(P.bind_default("sketch", entries, "Box"), 0)
        self.assertEqual(P.bind_default("sketch", entries), 2)
        self.assertEqual(P.bind_default("spreadsheet", entries), 1)
        self.assertEqual(P.bind_default("sketch", entries[:2]), 1)
        self.assertEqual(P.bind_default("sketch", entries[:1]), 0)
        self.assertIn("FoamCADSemantics", P.INTERNAL_OBJECTS)


class LayoutTests(unittest.TestCase):
    def test_search_folders_and_refusal(self):
        self.assertEqual(L.search_folders('C:/a; "C:/b"\nC:/a\n'), ["C:/a", "C:/b"])
        self.assertEqual(L.search_problem(["C:/a"], isdir=lambda p: True), "")
        self.assertIn("C:/zz", L.search_problem(["C:/a", "C:/zz"], isdir=lambda p: p == "C:/a"))
        self.assertIn("search", DECLARED["CAD.LAYOUT.WHERE_USED"])

    def test_repair_request(self):
        self.assertEqual(L.repair_request("L1", "break"), {"name": "L1", "action": "break"})
        self.assertEqual(L.repair_request("L1", "locate", search=["C:/a"]),
                         {"name": "L1", "action": "locate", "search": ["C:/a"]})
        params = L.repair_request("L1", "repoint", source="C:/m.FCStd", interface="Top")
        self.assertEqual(params["source"], "C:/m.FCStd")
        self.assertLessEqual(set(params), set(DECLARED["CAD.LAYOUT.REPAIR"]))
        for args in (("", "break"), ("L1", "nope"), ("L1", "repoint")):
            with self.assertRaises(ValueError):
                L.repair_request(*args)


class AnalyzeTests(unittest.TestCase):
    def test_min_feature_and_none(self):
        params = commands.analyze_params({"min_feature": 0.5, "target_size": 0.0, "surface_quality": "None"})
        self.assertEqual(params, {"interference": True, "min_feature": 0.5})

    def test_surface_quality_sends_its_inputs(self):
        params = commands.analyze_params({"surface_quality": "all", "samples": 4, "min_draft": 2.0,
                                          "pull_direction": (0.0, 0.0, 1.0), "reference": ("Ref",)})
        self.assertEqual(params["surface_quality"], ["curvature", "draft", "deviation"])
        self.assertEqual((params["samples"], params["pull_direction"], params["reference"]),
                         (4, [0.0, 0.0, 1.0], "Ref"))
        self.assertLessEqual(set(params), set(DECLARED["PREP.ANALYZE"]))
        curvature = commands.analyze_params({"surface_quality": "curvature", "reference": ("Ref",)})
        self.assertNotIn("reference", curvature)

    def test_missing_inputs_are_refused_on_their_field(self):
        with self.assertRaises(FieldError) as caught:
            commands.analyze_params({"surface_quality": "draft", "pull_direction": (0, 0, 0)})
        self.assertEqual(caught.exception.field, "pull_direction")
        with self.assertRaises(FieldError) as caught:
            commands.analyze_params({"surface_quality": "deviation", "reference": ()})
        self.assertEqual(caught.exception.field, "reference")


class PublishTests(unittest.TestCase):
    values = {"preset": "per_patch", "format": "binary", "units": "mm", "deviation_mm": Quantity(0.5, "mm"),
              "combined": True, "combined_name": "", "require_fluid_volume": True}

    def test_cfd_geometry_advanced_keys(self):
        params = cfd.export_params(self.values, "C:/out", ["a"], ["a"])
        self.assertNotIn("combined_name", params)
        self.assertIs(params["require_fluid_volume"], True)
        params = cfd.export_params(dict(self.values, combined_name=" all ", require_fluid_volume=False),
                                   "C:/out", ["a"], ["a"])
        self.assertEqual((params["combined_name"], params["require_fluid_volume"]), ("all", False))
        self.assertLessEqual(set(params), set(DECLARED["PUB.CFD_GEOMETRY"]))

    def test_ifc_import_keys(self):
        params = commands_bim.import_params({"group_by_storey": False}, "C:/m.ifc")
        self.assertEqual(params["path"], "C:/m.ifc")
        self.assertLessEqual(set(params), set(DECLARED["PUB.IFC_IMPORT"]))


if __name__ == "__main__":
    unittest.main()
