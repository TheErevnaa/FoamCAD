# SPDX-License-Identifier: LGPL-2.1-or-later
"""A6-23 (PLAN-021 3E): Save in the Export file dialog writes the file.

Export used to open the Options dock after the file dialog and wrote nothing until a second Done. Save
now writes at once, with each option's default or the value Export was last applied with; Export with
Options... keeps the dock. These tests hold the pure half (`commands_export.quick_values`) and the
command wiring under plain CPython (FoamApp/FoamGui stubbed).
"""

from __future__ import annotations

import ast
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from test_param_gui import _STUBS  # noqa: E402  BUG-2453: its FoamApp / FoamGui stand-ins, while this runs

with _STUBS:
    from Gui import commands_export  # noqa: E402
    from Gui import ribbon_spec  # noqa: E402
    _STL = commands_export.option_fields("DOC.EXPORT.STL", has_selection=False, exists=False, deviation=0.2)
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class QuickValues(unittest.TestCase):
    def test_no_memory_writes_the_defaults_and_overwrites(self):
        values = commands_export.quick_values(_STL, {})
        self.assertEqual(values["mesh_units"], "mm")
        self.assertEqual(values["deviation"], 0.2)
        self.assertIs(values["binary"], False)
        self.assertIs(values["overwrite"], True)
        params = commands_export.export_params("DOC.EXPORT.STL", values, [])
        self.assertTrue(params["overwrite"])
        self.assertNotIn("scale", params)

    def test_the_last_apply_is_kept_and_a_default_put_back_is_forgotten(self):
        """BUG-4761: what Export with Options stores for the plain Export."""
        from Gui import options_host
        self.assertIn("Export", options_host.KEEPS_LAST_USED)
        now = {field.name: field.default for field in _STL}
        shown = set(now)
        memory = options_host.last_used(_STL, dict(now, mesh_units="m"), now, shown,
                                        {"carry": {"dxf_only": ["choice", "x"]}, "before": {"dxf_only": "y"}})
        self.assertEqual(commands_export.quick_values(_STL, memory)["mesh_units"], "m")
        self.assertIn("dxf_only", memory["carry"])  # another format's option
        memory = options_host.last_used(_STL, now, now, shown, memory)
        self.assertEqual(commands_export.quick_values(_STL, memory)["mesh_units"], "mm")

    def test_the_last_applied_options_are_used(self):
        memory = {"carry": {"mesh_units": ["choice", "m"], "binary": ["bool", True]},
                  "before": {"mesh_units": "mm", "binary": False}}
        params = commands_export.export_params("DOC.EXPORT.STL", commands_export.quick_values(_STL, memory), [])
        self.assertEqual(params["scale"], 0.001)
        self.assertIs(params["binary"], True)

    def test_a_remembered_length_keeps_its_unit(self):
        memory = {"carry": {"deviation": ["length", [0.05, "mm"]]}, "before": {"deviation": [0.2, "mm"]}}
        deviation = commands_export.quick_values(_STL, memory)["deviation"]
        self.assertAlmostEqual(float(getattr(deviation, "value", deviation)), 0.05)

    def test_a_default_that_followed_the_model_is_not_overwritten(self):
        # The deviation default scales with the model: a value remembered against another default stays out.
        memory = {"carry": {"deviation": ["length", [0.05, "mm"]]}, "before": {"deviation": [3.0, "mm"]}}
        self.assertEqual(commands_export.quick_values(_STL, memory)["deviation"], 0.2)


class NoExtension(unittest.TestCase):
    def test_the_refusal_names_the_extensions_to_type(self):
        self.assertEqual(commands_export.operation_for("C:/out/part", "")[0], None)
        hint = commands_export.extension_hint("C:/out/part")
        self.assertIn("part.step", hint)
        for ext in (".step", ".iges", ".stl", ".obj", ".glb"):
            self.assertIn(ext, hint)

    def test_a_name_the_dialog_completed_is_not_refused(self):
        # 2B: file_dialog("save") appends the chosen filter's first extension, so only a path typed
        # elsewhere (a form field, inject_path) can still reach the refusal.
        from Gui import options_host

        every = commands_export.filters()
        for chosen in every.split(";;"):
            path = options_host.with_filter_suffix("C:/out/part", chosen, every)
            self.assertIsNotNone(commands_export.operation_for(path, chosen)[0], chosen)


class Commands(unittest.TestCase):
    def test_export_writes_and_export_with_options_opens_the_dock(self):
        self.assertFalse(commands_export.Export.with_options)
        self.assertTrue(commands_export.ExportWithOptions.with_options)
        self.assertIs(commands_export.COMMANDS["FoamCAD_ExportWithOptions"], commands_export.ExportWithOptions)

    def test_save_goes_through_quick_values(self):
        tree = ast.parse(Path(commands_export.__file__).read_text(encoding="utf-8"))
        export = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "Export")
        source = ast.unparse(export)
        self.assertIn("quick_values(fields, load_options('Export'))", source)
        self.assertNotIn("QFileDialog", ast.unparse(tree))

    def test_the_ribbon_offers_export_with_options_under_export(self):
        buttons = [b for tab in ribbon_spec.RIBBON_SPEC for group in tab.groups for b in group.buttons
                   if b.action == "FoamCAD_Export"]
        self.assertEqual([m.action for m in buttons[0].menu], ["FoamCAD_ExportWithOptions"])


if __name__ == "__main__":
    unittest.main()
