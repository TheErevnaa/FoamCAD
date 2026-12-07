# SPDX-License-Identifier: LGPL-2.1-or-later
"""Lane E tool contracts (tool-inspection-20260927, TI-E-003..E-007, E-011).

Plain CPython: the pure parameter helpers are exercised directly, and the GUI
commands are checked at source level for the options they must expose. The
geometry itself is verified headlessly under FoamCADCmd.
"""

from __future__ import annotations

import ast
import unittest
from pathlib import Path

from foamcad.cad.handlers import GeometryError, MEASURE_QUANTITIES, _measure_quantities
from foamcad.facade import Quantity
from foamcad.prep.handlers import _area_mm2

_COMMANDS = Path(__file__).resolve().parents[1] / "Gui" / "commands.py"


def _class_source(name: str) -> str:
    text = _COMMANDS.read_text(encoding="utf-8")
    for node in ast.parse(text).body:
        if isinstance(node, ast.ClassDef) and node.name == name:
            return ast.get_source_segment(text, node) or ""
    raise AssertionError(f"{name} not found in Gui/commands.py")


class MeasureQuantitiesTests(unittest.TestCase):
    def test_none_means_every_quantity(self):
        self.assertEqual(_measure_quantities(None), MEASURE_QUANTITIES)

    def test_ticked_quantities_are_kept_in_order(self):
        self.assertEqual(_measure_quantities(["Area", "angle"]), ("area", "angle"))

    def test_unknown_quantity_is_refused(self):
        with self.assertRaises(GeometryError):
            _measure_quantities(["volume"])


class AreaThresholdTests(unittest.TestCase):
    def test_area_units(self):
        self.assertEqual(_area_mm2(Quantity(2.0, "mm^2")), 2.0)
        self.assertEqual(_area_mm2(Quantity(2.0, "mm²")), 2.0)
        self.assertEqual(_area_mm2(Quantity(1.0, "cm^2")), 100.0)

    def test_dimensionless_is_still_mm2(self):
        self.assertEqual(_area_mm2(Quantity(1.5, "")), 1.5)


class GuiOptionContractTests(unittest.TestCase):
    def test_small_faces_exposes_threshold(self):
        source = _class_source("PrepRemoveSmall")
        self.assertIn('"min_area"', source)
        self.assertIn('"mm^2"', source)
        self.assertIn("show_options", source)

    def test_body_only_defeature_asks_for_size_limit(self):
        self.assertIn('"max_diameter"', _class_source("PrepDefeatureHole"))
        self.assertIn('"max_radius"', _class_source("PrepDefeatureFillet"))

    def test_measure_passes_picks_and_ticked_quantities(self):
        source = _class_source("Measure")
        self.assertIn("entities=", source)
        self.assertIn("quantities=", source)

    def test_volume_extract_passes_picked_openings(self):
        self.assertIn('"openings"', _class_source("ExtractInternal"))


if __name__ == "__main__":
    unittest.main()
