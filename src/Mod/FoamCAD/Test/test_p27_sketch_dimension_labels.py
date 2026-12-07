# SPDX-License-Identifier: LGPL-2.1-or-later
"""Owner decisions D32 (BUG-3577/3891) and D33 (BUG-3590): sketch dimension labels.

D32: the Dimension tool's hint, while a dimension waits to be placed, says "Click to place the dimension; Esc removes
it" (quit() already removes an unplaced dimension).
D33: each new dimension gets a first label place clear of the earlier ones. Every new label used to go to 2 x scale,
so on a stepped profile the overlapping horizontal dimensions sat on one line. placeNewDimensionLabel() puts a
distance label on the first lane not taken by an earlier parallel dimension of the same kind whose span overlaps
(a chain, side by side, stays on one line), and turns a radius/diameter label on a concentric circle. It only reads
the constraints before the new one and only writes the new one, so a label the user dragged keeps its place.
Source guards (Sketcher C++ is not reachable from plain CPython) plus a Python model of the lane rule.
"""
import unittest
from pathlib import Path

_GUI = Path(__file__).resolve().parents[2] / "Sketcher" / "Gui"


def _read(name):
    return (_GUI / name).read_text(encoding="utf-8")


class DimensionHint(unittest.TestCase):
    def test_unplaced_dimension_hint_names_click_and_esc(self):
        handler = _read("CommandConstraints.cpp").split("class DrawSketchHandlerDimension", 1)[1]
        hints = handler.split("getToolHints() const override", 1)[1][:1200]
        self.assertIn("if (!cstrIndexes.empty())", hints)
        self.assertIn("Click to place the dimension; Esc removes it", hints)
        self.assertIn("Gui::InputHint::UserInput::KeyEscape", hints)


class NewDimensionLabelPlace(unittest.TestCase):
    def setUp(self):
        text = _read("Utils.cpp")
        self.body = text.split("void SketcherGui::placeNewDimensionLabel(", 1)[1].split("placeNewDimensionLabels(", 1)[0]

    def test_declared_in_utils_header(self):
        self.assertIn("void placeNewDimensionLabel(Sketcher::SketchObject* obj, int constrId, float base, float step);",
                      _read("Utils.h"))

    def test_only_earlier_constraints_are_read_and_only_the_new_one_written(self):
        self.assertEqual(self.body.count("for (int i = 0; i < constrId; ++i)"), 2)
        for line in self.body.splitlines():
            if "LabelDistance =" in line or "LabelPosition =" in line:
                self.assertIn("constr->Label", line)  # never other->...

    def test_overlapping_parallel_same_kind_only(self):
        self.assertIn("other->Type != constr->Type", self.body)
        self.assertIn("side by side (a chain) or apart: no clash", self.body)

    # BUG-3590 (reopened 2026-11-27): both call sites go through placeNewDimensionLabels, the layout of
    # foamcad.cad.sketch_dimension_layout (Test/test_bug3590_dimension_layout.py); this helper is its fallback.
    def test_datum_commands_place_with_the_layout(self):
        finish = _read("CommandConstraints.cpp").split("bool finishDatumConstraint(", 1)[1][:4000]
        self.assertIn("placeNewDimensionLabels(vp, firstConstraintIndex, static_cast<int>(lastConstraintIndex));",
                      finish)
        self.assertNotIn("ConStr[i]->LabelDistance = 2. * scaleFactor;", finish)

    def test_typed_values_of_draw_tools_are_placed(self):
        finish = _read("DrawSketchDefaultHandler.h").split("bool finish()", 1)[1].split(
            "return handleContinuousMode();", 1)[0]
        place = finish.index("placeNewDimensionLabels(")
        self.assertLess(finish.index("createAutoConstraints();"), place)
        self.assertLess(place, finish.index("typedConstraintsStart = -1;"))

    def test_the_layout_falls_back_to_this_helper(self):
        hook = _read("Utils.cpp").split("void SketcherGui::placeNewDimensionLabels(", 1)[1]
        self.assertIn('PyImport_ImportModule("foamcad.cad.sketch_dimension_layout")', hook)
        self.assertIn("placeNewDimensionLabel(obj, i, 2.F * scale, 1.5F * scale);", hook)


def _place(existing, span, base=2.0, step=1.5):
    """Python model of the DistanceX lane rule: existing = [(x0, x1, y_ref, label)], span = (x0, x1, y_ref)."""
    lo, hi, origin = min(span[0], span[1]), max(span[0], span[1]), span[2]
    lines = [y + d for (a, b, y, d) in existing if min(hi, max(a, b)) - max(lo, min(a, b)) > 1e-7]
    for lane in range(32):
        label = base + lane * step
        if all(abs(origin + label - line) >= step * 0.5 for line in lines):
            return label
    return label


class LaneRuleModel(unittest.TestCase):
    def test_baseline_dimensions_on_a_stepped_profile_stack(self):
        placed = []
        for length in (30, 85, 120, 150):  # all from x = 0, all measured on y = 0
            placed.append((0, length, 0, _place(placed, (0, length, 0))))
        self.assertEqual([p[3] for p in placed], [2.0, 3.5, 5.0, 6.5])

    def test_a_chain_stays_on_one_line(self):
        placed = []
        for x0, x1 in ((0, 30), (30, 85), (85, 135)):
            placed.append((x0, x1, 0, _place(placed, (x0, x1, 0))))
        self.assertEqual({p[3] for p in placed}, {2.0})

    def test_a_dragged_label_frees_its_old_lane(self):
        placed = [(0, 30, 0, 40.0)]  # the user dragged it far away
        self.assertEqual(_place(placed, (0, 85, 0)), 2.0)


if __name__ == "__main__":
    unittest.main()
