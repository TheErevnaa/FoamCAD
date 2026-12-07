# SPDX-License-Identifier: LGPL-2.1-or-later
"""Parity-completion A1 (sketch + DXF): declarations, ribbon wiring, pure GUI helpers. Runs without FoamCAD.

The behaviour of the operations is proven natively in ``sketch_dxf_a1_native_check.py``; this file pins what a
plain CPython run can see: every new operation is declared, admitted, mapped, in the matrix and on the ribbon.
"""

from __future__ import annotations

import csv
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from foamcad.facade import batch, dispatch, param_spec, params, preview  # noqa: E402
from Gui import dxf_export_dialog as export_dialog  # noqa: E402
from Gui import dxf_import_dialog as import_dialog  # noqa: E402
from Gui import sketch_text_dialog as text_dialog  # noqa: E402
from Gui.icon_map import ICON_MAP, missing_source_icons  # noqa: E402
from Gui.ribbon_spec import RIBBON_SPEC  # noqa: E402

SKETCH_OPS = ("CAD.SKETCH.MOVE", "CAD.SKETCH.ROTATE", "CAD.SKETCH.SCALE", "CAD.SKETCH.PATTERN.LINEAR",
              "CAD.SKETCH.PATTERN.CIRCULAR", "CAD.SKETCH.TEXT", "CAD.SKETCH.RECTANGLE")  # E2: + RECTANGLE (BUG-801)
ALL_NEW = SKETCH_OPS + ("CAD.SKETCH.STATUS", "SKETCH.EXPORT.DXF")


def _buttons(tab_name):
    tab = next(t for t in RIBBON_SPEC if t.label == tab_name)
    out = []

    def walk(button):
        out.append(button)
        for child in button.menu:
            walk(child)

    for group in tab.groups:
        for button in group.buttons:
            walk(button)
    return out


class Declarations(unittest.TestCase):
    def test_every_new_op_has_a_param_spec_and_a_matrix_row(self):
        rows = {r[0]: r for r in csv.reader(open(ROOT / "Resources" / "capability-assurance-matrix.csv",
                                                 encoding="utf8", newline=""))}
        for name in ALL_NEW:
            self.assertIn(name, param_spec.SPEC, name)
            self.assertIn(name, rows, name)
            self.assertEqual(len(rows[name]), 17, name)

    def test_sketch_ops_are_admitted_to_batch_and_deferrable_but_the_export_is_not(self):
        for name in SKETCH_OPS + ("CAD.SKETCH.STATUS", "CAD.SKETCH.TRIM", "CAD.SKETCH.EXTEND", "CAD.SKETCH.MIRROR",
                                  "CAD.SKETCH.OFFSET", "CAD.SKETCH.CHAMFER"):
            self.assertIn(name, batch.admitted(), name)
        for name in SKETCH_OPS + ("CAD.SKETCH.TRIM", "CAD.SKETCH.EXTEND", "CAD.SKETCH.MIRROR", "CAD.SKETCH.OFFSET",
                                  "CAD.SKETCH.CHAMFER"):
            self.assertIn(name, batch.DEFERRABLE, name)
        self.assertNotIn("SKETCH.EXPORT.DXF", batch.admitted())
        self.assertNotIn("SKETCH.EXPORT.DXF", batch.DEFERRABLE)
        self.assertNotIn("CAD.SKETCH.STATUS", batch.DEFERRABLE)  # read only: nothing to defer

    def test_status_is_read_only_and_the_others_are_not(self):
        self.assertIn("CAD.SKETCH.STATUS", dispatch.READ_ONLY_OPERATIONS)
        for name in SKETCH_OPS:
            self.assertNotIn(name, dispatch.READ_ONLY_OPERATIONS, name)

    def test_scale_factor_is_a_bare_number(self):
        self.assertIn("factor", params.DIMENSIONLESS["CAD.SKETCH.SCALE"])

    def test_required_keys(self):
        spec = param_spec.SPEC
        required = lambda op: sorted(k for k, p in spec[op].items() if p.required)  # noqa: E731
        self.assertEqual(required("CAD.SKETCH.MOVE"), ["delta", "geometry", "sketch"])
        self.assertEqual(required("CAD.SKETCH.ROTATE"), ["angle", "geometry", "sketch"])
        self.assertEqual(required("CAD.SKETCH.SCALE"), ["factor", "geometry", "sketch"])
        self.assertEqual(required("CAD.SKETCH.PATTERN.LINEAR"), ["count", "geometry", "sketch", "spacing"])
        self.assertEqual(required("CAD.SKETCH.PATTERN.CIRCULAR"), ["count", "geometry", "sketch"])
        self.assertEqual(required("CAD.SKETCH.TEXT"), ["sketch"])  # E2 (BUG-800): text/height unless edit
        self.assertEqual(required("CAD.SKETCH.RECTANGLE"), ["points", "sketch"])
        self.assertEqual(required("CAD.SKETCH.STATUS"), ["sketch"])
        self.assertEqual(required("SKETCH.EXPORT.DXF"), ["file", "sketch"])
        self.assertIn("distance2", spec["CAD.SKETCH.CHAMFER"])
        self.assertFalse(spec["CAD.SKETCH.CHAMFER"]["distance2"].required)

    def test_preview_metric_commands_match_the_batch_list(self):
        self.assertIs(batch.admitted(), preview.METRIC_COMMANDS)

    def test_handlers_live_in_the_registered_table(self):
        from foamcad.cad.dxf_export import DXF_EXPORT_HANDLERS  # noqa: PLC0415
        from foamcad.cad.sketch_native import SKETCH_NATIVE_HANDLERS  # noqa: PLC0415
        from foamcad.cad.sketch_transform import SKETCH_TRANSFORM_HANDLERS  # noqa: PLC0415

        # PLAN-024 4-C: the stock Sketcher tools' ops register through the same table
        self.assertEqual(set(SKETCH_TRANSFORM_HANDLERS) - set(SKETCH_NATIVE_HANDLERS), set(SKETCH_OPS))
        self.assertEqual(set(DXF_EXPORT_HANDLERS), {"SKETCH.EXPORT.DXF"})


class RibbonWiring(unittest.TestCase):
    def test_sketch_tab_carries_the_new_tools(self):
        actions = {b.action: b for b in _buttons("Sketch")}
        for native in ("Sketcher_Translate", "Sketcher_Rotate", "Sketcher_Scale", "Sketcher_RectangularArray",
                       "Sketcher_CreateRectangle_Center", "Sketcher_CreateOblong"):
            self.assertIn(native, actions, native)
            self.assertEqual(actions[native].status, "native", native)
        for command, op in (("FoamCAD_SketchChamfer", "CAD.SKETCH.CHAMFER"), ("FoamCAD_SketchText", "CAD.SKETCH.TEXT"),
                            ("FoamCAD_ExportDxf", "SKETCH.EXPORT.DXF")):
            self.assertIn(command, actions, command)
            self.assertEqual(actions[command].facade, op, command)
        for command in ("FoamCAD_SketchRectangle3", "FoamCAD_SketchRectangle3Center"):
            self.assertIn(command, actions, command)

    def test_every_new_button_icon_resolves_to_a_stock_svg(self):
        missing = missing_source_icons()
        for button in _buttons("Sketch"):
            self.assertIn(button.icon, ICON_MAP, button.label)
        for key in ("skchamfer", "sktext", "skrectcenter", "skrect3", "skrect3center", "skoblong", "sktranslate",
                    "skrotate", "skscale", "skarray"):
            self.assertNotIn(key, missing, key)

    def test_the_tab_has_no_duplicate_actions_in_the_new_group(self):
        modify = next(g for g in next(t for t in RIBBON_SPEC if t.label == "Sketch").groups if g.label == "Modify")
        labels = [b.label for b in modify.buttons]
        # PLAN-021 A3-06/A3-11/A3-14: Mirror, the clipboard, the auto-constraint switch and the named patterns.
        self.assertEqual(labels, ["Move", "Mirror", "Copy", "Text", "Auto Constraints"])
        self.assertEqual([b.label for b in modify.buttons[0].menu],
                         ["Rotate", "Scale", "Array", "Sketch Linear Pattern", "Sketch Circular Pattern"])


class PureGuiHelpers(unittest.TestCase):
    def test_export_params(self):
        values = {"file": "C:/x/plate", "units": "in", "construction": "skip", "version": "R2000",
                  "overwrite": True, "tolerance": 0.05}
        out = export_dialog.export_params(values, "Plate")
        self.assertEqual((out["sketch"], out["file"], out["units"], out["construction"], out["version"]),
                         ("Plate", "C:/x/plate.dxf", "in", "skip", "R2000"))
        self.assertTrue(out["overwrite"])
        self.assertEqual(repr(out["curve_tolerance"]), repr(type(out["curve_tolerance"])(0.05, "mm")))
        for bad in ({"file": "  "}, {"tolerance": 0}):
            with self.assertRaises(ValueError):
                export_dialog.export_params({**values, **bad}, "Plate")

    def test_text_params(self):
        values = {"text": "AB", "height": 12.0, "font": text_dialog.BUNDLED, "x": 1.0, "y": 2.0, "tracking": 0.0,
                  "angle": 0.0}
        out = text_dialog.text_params(values, "S")
        self.assertNotIn("font", out)
        self.assertNotIn("tracking", out)
        self.assertNotIn("angle", out)
        out = text_dialog.text_params({**values, "font": "arial.ttf", "tracking": 0.5, "angle": 30.0}, "S")
        self.assertEqual((out["font"],), ("arial.ttf",))
        self.assertIn("tracking", out)
        self.assertIn("angle", out)
        for bad in ({"text": "  "}, {"height": 0}):
            with self.assertRaises(ValueError):
                text_dialog.text_params({**values, **bad}, "S")

    def test_font_choices_lead_with_the_bundled_font(self):
        self.assertEqual(text_dialog.font_choices()[0], text_dialog.BUNDLED)

    def test_import_summary_names_overlaps(self):
        report = {"closed_regions": 3, "open_chains": 0, "overlapping_loops": 2}
        self.assertEqual(import_dialog.summary_text(report),
                         "3 closed regions, 0 open chains; 2 overlapping outlines split into regions")
        self.assertEqual(import_dialog.summary_text({"closed_regions": 1, "open_chains": 0}),
                         "1 closed region, 0 open chains")


if __name__ == "__main__":
    unittest.main()
