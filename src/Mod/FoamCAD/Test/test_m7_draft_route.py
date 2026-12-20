# SPDX-License-Identifier: LGPL-2.1-or-later
"""M7 OD-4 (D-B077-3, D-B078-7): the Drafting buttons are wired to their facade operations (plain CPython)."""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))

from Gui import draft_route, ribbon_spec  # noqa: E402
from foamcad.facade.param_spec import SPEC  # noqa: E402

BUTTONS = {"Draft_Line": "DRAFT.DRAW", "Draft_Wire": "DRAFT.DRAW", "Draft_Rectangle": "DRAFT.DRAW",
           "Draft_Circle": "DRAFT.DRAW", "Draft_Arc": "DRAFT.DRAW", "Draft_Arc_3Points": "DRAFT.DRAW",
           "Draft_Polygon": "DRAFT.DRAW", "Draft_Ellipse": "DRAFT.DRAW", "Draft_BSpline": "DRAFT.DRAW",
           "Draft_BezCurve": "DRAFT.DRAW", "Draft_Point": "DRAFT.DRAW", "Draft_Fillet": "DRAFT.MODIFY",
           "Draft_Clone": "DRAFT.MODIFY", "Draft_OrthoArray": "DRAFT.MODIFY", "Draft_Downgrade": "DRAFT.MODIFY",
           "Draft_Edit": "DRAFT.EDIT"}


def _buttons(spec):
    for tab in spec:
        for group in tab.groups:
            for button in group.buttons:
                yield button
                yield from button.menu


class TestDraftRoute(unittest.TestCase):
    def test_buttons_name_their_operation(self):
        found = {b.action: b.facade for b in _buttons(ribbon_spec.RIBBON_SPEC) if b.action in BUTTONS}
        self.assertEqual(found, BUTTONS)

    def test_arc_angles_follow_the_stock_tool(self):
        self.assertEqual(draft_route.arc_angles(0.0, math.pi / 2), (0.0, 90.0))
        start, end = draft_route.arc_angles(math.pi / 2, -math.pi)  # a clockwise sweep is turned round
        self.assertAlmostEqual(start, 270.0)
        self.assertAlmostEqual(end, 90.0)

    def test_closed_is_read_from_the_stock_lines(self):
        self.assertTrue(draft_route.closed_in(["line = Draft.make_wire(points, placement=pl, closed=True, face=True)"]))
        self.assertFalse(draft_route.closed_in(["spline = Draft.make_bspline(points, closed=False, face=True)"]))

    def test_every_stock_creator_has_a_kind(self):
        kinds = set(SPEC["DRAFT.DRAW"]["kind"].type.choices()) if hasattr(SPEC["DRAFT.DRAW"]["kind"].type, "choices") \
            else None
        for name, kind in draft_route.DRAW_TOOLS.items():
            if kinds is not None:
                self.assertIn(kind, kinds, name)

    def test_operations_take_what_the_buttons_send(self):
        for key in ("rotation", "start_angle", "end_angle", "face", "layer"):
            self.assertIn(key, SPEC["DRAFT.DRAW"], key)
        for key in ("z_delta", "z_count", "fuse", "link", "row_delta", "rows", "count"):
            self.assertIn(key, SPEC["DRAFT.MODIFY"], key)


if __name__ == "__main__":
    unittest.main()
