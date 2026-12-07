# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 lane B3: rows handed to lane B after it finished (Plan/artifacts/plan-027-20261124/B3/FIXES.md).

Each rule is a module-level helper its form or the status bar calls, tested on stand-ins. GUI replay for the lead:
the row's replay in B3/FIXES.md.
"""
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_foamapp_stub = types.ModuleType('FoamApp')
_foamapp_stub.ActiveDocument = None
_STUBS = ModuleStubs({'FoamApp': _foamapp_stub, 'FoamGui': types.ModuleType('FoamGui')})

with _STUBS:
    from Gui import commands, measure_zone, ribbon_spec  # noqa: E402
    from Gui import commands_direct, options_host, panel_contract, panel_document, solid_options  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class PullWholeBody(unittest.TestCase):
    """BUG-3562: a whole-body pick (or the body a kept-open Pull re-finds) does not open a Planar card that can
    only refuse "Planar Pull requires selected faces"."""

    def test_only_a_pick_with_no_face_edge_or_sketch_is_a_whole_body(self):
        self.assertTrue(commands.pull_whole_body([], [], False))
        self.assertFalse(commands.pull_whole_body([3], [], False))
        self.assertFalse(commands.pull_whole_body([], [7], False))
        self.assertFalse(commands.pull_whole_body([], [], True))


class FilletChainNote(unittest.TestCase):
    """BUG-3738: a Fillet that follows the tangent chain says so, with the chain's length."""

    def test_a_chain_longer_than_the_pick_is_named_with_its_length(self):
        note = commands.chain_note([3], {3, 8, 9}, 37.7)
        self.assertIn("2 more edge(s)", note)
        self.assertIn("37.70 mm", note)

    def test_a_pick_that_is_the_whole_chain_says_nothing(self):
        self.assertEqual(commands.chain_note([3], {3}, 5.73), "")
        self.assertEqual(commands.chain_note([3, 4], [3, 4], 12.0), "")


class MeasureAsPicked(unittest.TestCase):
    """BUG-3565/3738: the status bar's reading of the pick says "(as picked)" while a tool is open."""

    def test_marked_while_a_tool_is_open_and_unmarked_after(self):
        reading = measure_zone.PREFIX + " area 120 mm²" + measure_zone.JOIN + "R 18.00 mm"
        marked = measure_zone.as_picked(reading, "Pull")
        self.assertTrue(marked.startswith(reading) and marked.endswith("(as picked)"))
        self.assertEqual(measure_zone.as_picked(marked, "Pull"), marked)  # not marked twice
        self.assertEqual(measure_zone.as_picked(marked, ""), reading)

    def test_no_reading_is_not_marked(self):
        self.assertEqual(measure_zone.as_picked(measure_zone.EMPTY, "Pull"), measure_zone.EMPTY)
        self.assertEqual(measure_zone.as_picked("", "Pull"), "")


class DxfImportButton(unittest.TestCase):
    """BUG-3874: Import DXF is a button of File > Import, not only an entry of STEP's menu."""

    def test_dxf_is_a_button_of_the_import_group(self):
        tab = next(t for t in ribbon_spec.RIBBON_SPEC if t.label == "File")
        group = next(g for g in tab.groups if g.label == "Import")
        self.assertIn("FoamCAD_ImportDxf", [b.action for b in group.buttons])
        step = next(b for b in group.buttons if b.action == "FoamCAD_ImportStep")
        self.assertNotIn("FoamCAD_ImportDxf", [b.action for b in step.menu])


class CombineBodyDefault(unittest.TestCase):
    """D24 (BUG-3726): Merge as PartDesign Body is ticked by default only when every pick is a Body or in one."""

    @staticmethod
    def _obj(type_id, parent=None):
        return types.SimpleNamespace(TypeId=type_id, getParentGeoFeatureGroup=lambda: parent)

    def test_only_an_all_body_pick_defaults_to_merge_as_body(self):
        body = self._obj("PartDesign::Body")
        pad = self._obj("PartDesign::Pad", body)
        box = self._obj("Part::Box")
        self.assertTrue(commands_direct.all_in_bodies([body, pad]))
        self.assertFalse(commands_direct.all_in_bodies([body, box]))
        self.assertFalse(commands_direct.all_in_bodies([]))


class SymmetricLabels(unittest.TestCase):
    """D27 (BUG-3808): labels say which distance the box holds; behaviour unchanged."""

    def test_pad_and_pocket_say_total_distance(self):
        for kind in ("pad", "pocket"):
            field = next(f for f in solid_options.fields(kind) if f.name == "symmetric")
            self.assertEqual(field.label, "Symmetric (total distance)")

    def test_pull_says_distance_each_way(self):
        source = (Path(commands.__file__)).read_text(encoding="utf-8")
        self.assertIn('OptionField("symmetric", "Both sides (distance each way)", "bool", False', source)
        self.assertNotIn('OptionField("symmetric", "Both sides", "bool"', source)

    def test_the_panel_contract_accepts_both_meanings(self):
        for label in ("Symmetric (total distance)", "Both sides (distance each way)", "Both sides (symmetric)"):
            self.assertEqual(panel_contract.audit_field("symmetric", label, "bool"), [], label)
        self.assertTrue(panel_contract.audit_field("symmetric", "Both sides", "bool"))


class ExportUnknownExtension(unittest.TestCase):
    """D28 (BUG-3751): an extension no export type names is refused in the dialog (asked again)."""

    FILTERS = "STEP (*.step *.stp);;IGES (*.iges *.igs)"

    def test_unknown_extension_is_refused_known_or_none_is_not(self):
        self.assertTrue(options_host.unknown_extension("C:/out/part.xyz", self.FILTERS))
        self.assertFalse(options_host.unknown_extension("C:/out/part.STP", self.FILTERS))
        self.assertFalse(options_host.unknown_extension("C:/out/part", self.FILTERS))
        self.assertFalse(options_host.unknown_extension("C:/out/part.xyz", self.FILTERS + ";;All files (*)"))

    def test_export_asks_for_known_extensions_only(self):
        source = (Path(commands.__file__).parent / "commands_export.py").read_text(encoding="utf-8")
        self.assertIn("with_filter=True, known_only=True", source)


class ImportReportOnlyWhenNeeded(unittest.TestCase):
    """D29 (BUG-3796): the Import Report opens on its own only for a body that is not a clean solid or warnings."""

    @staticmethod
    def _result(inventory, warnings=(), succeeded=True, review=False):
        payload = {"objects": ["Body%d" % i for i, _ in enumerate(inventory)], "inventory": list(inventory)}
        return types.SimpleNamespace(succeeded=succeeded, needs_review=review, warnings=list(warnings),
                                     artifacts=[types.SimpleNamespace(kind="import_report", payload=payload)])

    SOLID = {"classification": "solid", "is_valid": True, "is_closed": True, "findings": []}

    def test_a_clean_import_does_not_open_the_report(self):
        result = self._result([self.SOLID, self.SOLID])
        self.assertFalse(panel_document.import_report_needed(result))
        self.assertIn("2 object(s)", panel_document.clean_import_message(result))

    def test_an_open_shell_a_warning_or_a_failure_opens_it(self):
        shell = dict(self.SOLID, classification="open_shell", is_closed=False)
        flagged = dict(self.SOLID, findings=[{"severity": "warning", "id": "X", "explanation": "x"}])
        self.assertTrue(panel_document.import_report_needed(self._result([self.SOLID, shell])))
        self.assertTrue(panel_document.import_report_needed(self._result([flagged])))
        self.assertTrue(panel_document.import_report_needed(self._result([self.SOLID], warnings=["units"])))
        self.assertTrue(panel_document.import_report_needed(self._result([self.SOLID], succeeded=False)))
        self.assertTrue(panel_document.import_report_needed(self._result([])))
        self.assertTrue(panel_document.import_report_needed(None))


class RibbonLineChains(unittest.TestCase):
    """D31 (BUG-3812): the ribbon Line chains segments (stock polyline); the single-segment line is in its menu."""

    def test_line_is_the_polyline_with_single_line_in_its_menu(self):
        tab = next(t for t in ribbon_spec.RIBBON_SPEC if t.label == "Sketch")
        group = next(g for g in tab.groups if g.label == "Draw")
        line = next(b for b in group.buttons if b.label == "Line")
        self.assertEqual(line.action, "Sketcher_CreatePolyline")
        self.assertEqual([b.action for b in line.menu], ["Sketcher_CreateLine"])


if __name__ == "__main__":
    unittest.main()
