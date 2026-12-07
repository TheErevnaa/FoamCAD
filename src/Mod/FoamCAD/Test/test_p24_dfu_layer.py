# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 4-D FU (T245): DRAFT.LAYER reaches every column of the stock Layer Manager row -- name, on/off,
line width, draw style, line and shape colour, transparency, print colour -- on create and with the new ``set``
action, and refuses a bad value with its reason. Plain CPython; the live half is `Test/p24_dfu_bim_gui_check.py`.
"""
import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from foamcad.cad import draft_2d  # noqa: E402
from foamcad.cad.handlers import GeometryError  # noqa: E402
from foamcad.facade import params as P  # noqa: E402

GUI = mock.patch.object(draft_2d, "_foamcad", lambda: types.SimpleNamespace(GuiUp=1))
HEADLESS = mock.patch.object(draft_2d, "_foamcad", lambda: types.SimpleNamespace(GuiUp=0))


class LayerStyles(unittest.TestCase):
    def test_every_column_maps_to_its_view_property(self):
        with GUI:
            out = draft_2d._layer_styles(dict(line_color=[1, 0, 0], shape_color=[0, 1, 0], line_width=3,
                                              draw_style="dashed", transparency=40, line_print_color=[0, 0, 1]))
        self.assertEqual(out, {"LineColor": (1.0, 0.0, 0.0), "ShapeColor": (0.0, 1.0, 0.0), "LineWidth": 3.0,
                               "DrawStyle": "Dashed", "Transparency": 40, "LinePrintColor": (0.0, 0.0, 1.0)})

    def test_bad_values_are_refused_with_a_reason(self):
        for params, reason in ((dict(line_color=[2, 0, 0]), "between 0 and 1"),
                               (dict(shape_color=[1, 0]), "[r, g, b]"),
                               (dict(line_width=0), "greater than zero"),
                               (dict(draw_style="Wavy"), "Solid, Dashed, Dotted, Dashdot"),
                               (dict(transparency=101), "0 to 100"),
                               (dict(transparency=12.5), "whole percent"),
                               (dict(transparency=True), "whole percent")):
            with self.subTest(params=params), GUI, self.assertRaises(GeometryError) as caught:
                draft_2d._layer_styles(params)
            self.assertIn(reason, str(caught.exception))

    def test_styles_are_refused_headless_bug_2913(self):
        with HEADLESS, self.assertRaises(GeometryError) as caught:
            draft_2d._layer_styles(dict(draw_style="Solid"))
        self.assertIn("GUI session", str(caught.exception))
        with HEADLESS:
            self.assertEqual(draft_2d._layer_styles({}), {})

    def test_apply_sets_view_properties_and_visibility(self):
        vobj = types.SimpleNamespace(LineWidth=2.0, DrawStyle="Solid", Visibility=True)
        obj = types.SimpleNamespace(ViewObject=vobj, Visibility=True)
        draft_2d._apply_layer(obj, {"LineWidth": 4.0, "DrawStyle": "Dotted"}, {"visible": False})
        self.assertEqual((vobj.LineWidth, vobj.DrawStyle, obj.Visibility), (4.0, "Dotted", False))


class LayerSpec(unittest.TestCase):
    def test_declared_keys_cover_the_layer_manager_row(self):
        self.assertIn("set", draft_2d.LAYER_ACTIONS)
        for key in ("name", "visible", "line_width", "draw_style", "transparency", "line_color", "shape_color",
                    "line_print_color", "layer"):
            self.assertIn(key, P.DECLARED["DRAFT.LAYER"])

    def test_set_needs_a_layer(self):
        with self.assertRaises(P.InvalidParameter):
            P.check("DRAFT.LAYER", {"action": "set", "name": "X"})
        P.check("DRAFT.LAYER", {"action": "set", "layer": "Layer", "name": "X", "transparency": 40,
                                "draw_style": "Dashed", "visible": False})

    def test_bad_values_are_refused_before_the_handler(self):
        for params in ({"action": "create", "transparency": 140}, {"action": "create", "draw_style": "Wavy"},
                       {"action": "create", "visible": "maybe"}):
            with self.subTest(params=params), self.assertRaises(P.InvalidParameter):
                P.check("DRAFT.LAYER", params)


if __name__ == "__main__":
    unittest.main()
