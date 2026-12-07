# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3888, BUG-3595: the Rectangle tool's second-step boxes were labelled X and Y, though they hold the width and
the height, measured from the first corner toward the pointer. The view now names a dimensioning X/Y box
"ovp:width"/"ovp:height" (source guard: EditableDatumLabel is Gui C++) and the Options dock says what it is."""
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({_name: types.ModuleType(_name) for _name in ("FoamApp", "FoamGui")})
with _STUBS:
    from Gui import sketch_values  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove

_CPP = Path(__file__).resolve().parents[4] / "src" / "Gui" / "EditableDatumLabel.cpp"


class SizeLabels(unittest.TestCase):
    def test_dock_labels(self):
        labels = sketch_values.value_labels([("ovp:width", "20 mm"), ("ovp:height", "3.5 mm")])
        self.assertEqual(labels, ["Width (X, toward pointer)", "Height (Y, toward pointer)"])

    def test_first_corner_stays_x_y(self):
        self.assertEqual(sketch_values.value_labels([("ovp:x", "1 mm"), ("ovp:y", "2 mm")]), ["X", "Y"])

    def test_view_names_dimensioning_boxes(self):
        source = _CPP.read_text(encoding="utf-8")
        self.assertIn('"ovp:width" : "ovp:height"', source)
        self.assertIn("nameSpinbox(spinBox, type, funct == Function::Dimensioning)", source)
        self.assertIn("nameSpinbox(spinBox, label->datumtype.getValue(), function == Function::Dimensioning)", source)


if __name__ == "__main__":
    unittest.main()
