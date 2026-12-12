# SPDX-License-Identifier: LGPL-2.1-or-later
"""SK-7 / SF-1 / SF-2: the Style Spline and 3D Sketch panels' pure logic (values -> op parameters)."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from foamcad.facade import Quantity  # noqa: E402
from Gui import sketch3d_session as s3  # noqa: E402
from Gui import style_session as ss  # noqa: E402


def mm(v):
    return float(v.value) if isinstance(v, Quantity) else v


class PointTextTest(unittest.TestCase):
    def test_every_point_form_parses(self):
        specs = s3.parse_points_text("1, 2, 3; Box.Vertex2; Box.Edge1@0.25; Box.Edge3@1, 2, 3; "
                                     "Box.Face2@4, 5, 6; plane:Datum@7, 8, 9")
        self.assertEqual([mm(c) for c in specs[0]], [1.0, 2.0, 3.0])
        self.assertEqual(specs[1], {"vertex": "Box.Vertex2"})
        self.assertEqual(specs[2], {"edge": "Box.Edge1", "t": 0.25})
        self.assertEqual([mm(c) for c in specs[3]["near"]], [1.0, 2.0, 3.0])
        self.assertEqual(specs[4]["face"], "Box.Face2")
        self.assertEqual(specs[5]["plane"], "Datum")
        self.assertEqual([mm(c) for c in specs[5]["point"]], [7.0, 8.0, 9.0])

    def test_format_is_the_inverse(self):
        for text in ("1, 2, 3", "Box.Vertex2", "Box.Edge1@0.25", "Box.Face2@4, 5, 6", "plane:Datum@7, 8, 9"):
            spec = s3.parse_point_text(text)
            plain = ([mm(c) for c in spec] if isinstance(spec, list)
                     else {k: ([mm(c) for c in v] if isinstance(v, list) else v) for k, v in spec.items()})
            self.assertEqual(s3.format_snap(plain), text)

    def test_bad_text_says_what_to_type(self):
        for text, hint in (("1, 2", "3 numbers"), ("Box.Edge1", "Obj.EdgeN@t"), ("Box.Face1", "Obj.FaceN@x"),
                           ("plane:Datum", "plane:Name@x"), ("a, b, c", "numbers separated"),
                           ("1, 2, 3@4", "name a vertex")):
            with self.assertRaises(ValueError) as caught:
                s3.parse_point_text(text)
            self.assertIn(hint, str(caught.exception), text)

    def test_payloads(self):
        values = {"name": "Path", "kind": "Spline", "closed": True, "points": "0,0,0; 1,0,0; 1,1,0"}
        payload = s3.create_payload(values)
        self.assertEqual(payload["name"], "Path")
        self.assertEqual(payload["elements"][0]["kind"], "spline")
        self.assertTrue(payload["elements"][0]["closed"])
        line = s3.create_payload({"kind": "Line", "closed": True, "points": "0,0,0; 1,0,0"})
        self.assertNotIn("closed", line["elements"][0])  # closed does not apply to a line
        move = s3.edit_payload("Path", {"action": "Move point", "element": 1, "point": 2, "to": "Box.Vertex1"})
        self.assertEqual((move["action"], move["element"], move["point"]), ("move_point", 1, 2))
        self.assertEqual(move["to"], {"vertex": "Box.Vertex1"})
        with self.assertRaises(ValueError):
            s3.edit_payload("Path", {"action": "Move point", "element": 1, "point": 2, "to": "1,2,3; 4,5,6"})
        self.assertEqual(s3.edit_payload("Path", {"action": "Delete element", "element": 3}),
                         {"target": "Path", "action": "delete", "element": 3})


def panel(**over):
    base = {"action": "End tangent", "mode": "View plane", "poles": "1", "dx": 0, "dy": 0, "dz": 0,
            "preserve_start": "none", "preserve_end": "none", "end": "start", "tangent_length": 0.0,
            "tangent_dir": "", "curvature": 0.0, "normal": "", "degree": 4, "tolerance": 0.01, "edge": "",
            "edge_end": "Nearest", "continuity": "G1", "tension_length": 0.0, "comb_scale": 0.0,
            "comb_samples": 40}
    base.update(over)
    return base


class ClickSessionTest(unittest.TestCase):
    """PLAN-032 B2 (BUG-4658): Spline and Polyline by clicking."""

    def test_click_on_a_placed_point(self):
        from Gui.sketch3d_session import own_point
        placed = [(0, 0), (100, 0), (100, 100)]
        self.assertEqual(own_point(placed, (3, 4)), "first")
        self.assertEqual(own_point(placed, (101, 99)), "last")
        self.assertIsNone(own_point(placed, (100, 3)))  # the curve may pass a middle point again
        self.assertIsNone(own_point(placed[:2], (3, 4)))  # two points close nothing
        self.assertIsNone(own_point([], (3, 4)))

    def test_clicks_select_nothing_meanwhile(self):
        """The switch the session turns off is a real field of the view's selection node: with a wrong name
        ("selectionRole") a click over existing geometry selected it, and Enter then refused the curve."""
        import re
        from pathlib import Path
        from _layout import source_dir
        module = Path(__file__).resolve().parents[1]
        name = re.search(r'getField\("(\w+)"\)', (module / "Gui" / "sketch3d_session.py").read_text("utf-8")).group(1)
        node = source_dir() / "Gui" / "Selection" / "SoFCUnifiedSelection.cpp"
        self.assertIn(f"SO_NODE_ADD_FIELD({name}, (ON))", node.read_text("utf-8"))

    def test_waiting_for_points_is_not_an_error(self):
        from Gui import surface_params as sp
        values = {"closed": False, "points": ""}
        for text in ("", "1, 2, 3"):
            with self.assertRaises(sp.NotReady):
                sp.spline("polyline", [], dict(values, points=text))
        with self.assertRaises(ValueError) as wrong:
            sp.spline("polyline", [], dict(values, points="1, 2"))
        self.assertNotIsInstance(wrong.exception, sp.NotReady)


class StylePayloadTest(unittest.TestCase):
    def test_end_tangent_needs_something_to_change(self):
        with self.assertRaises(ValueError) as caught:
            ss.style_payload("C", panel())
        self.assertIn("length, a direction, or both", str(caught.exception))
        payload = ss.style_payload("C", panel(tangent_length=5.0, tangent_dir="0, 1, 0"))
        self.assertEqual((payload["action"], payload["end"], payload["direction"]), ("end_tangent", "start", [0, 1, 0]))
        self.assertEqual(mm(payload["length"]), 5.0)

    def test_curvature_degree_match(self):
        c = ss.style_payload("C", panel(action="End curvature", curvature=0.05, normal="0,0,1", end="end"))
        self.assertEqual((c["curvature"], c["normal"], c["end"]), (0.05, [0, 0, 1], "end"))
        d = ss.style_payload("C", panel(action="Degree", degree=3))
        self.assertEqual((d["degree"], mm(d["tolerance"])), (3, 0.01))
        self.assertEqual(d["hold"], "G1")  # BUG-951: what a lowering keeps at the ends
        self.assertEqual(ss.style_payload("C", panel(action="Degree", degree=3, hold="G2"))["hold"], "G2")
        self.assertNotIn("end", d)
        with self.assertRaises(ValueError) as caught:
            ss.style_payload("C", panel(action="Match to edge"))
        self.assertIn("pick an edge", str(caught.exception))
        m = ss.style_payload("C", panel(action="Match to edge", edge="Box.Edge2", continuity="G2",
                                        edge_end="end", tension_length=4.0))
        self.assertEqual((m["edge"], m["continuity"], m["edge_end"]), ("Box.Edge2", "G2", "end"))
        self.assertEqual(mm(m["length"]), 4.0)

    def test_move_poles_typed_and_dragged(self):
        typed = ss.style_payload("C", panel(action="Move poles", poles="2, 3", dx=1, preserve_start="G1"))
        self.assertEqual((typed["poles"], typed["preserve"]), ([2, 3], ["G1", "none"]))
        dragged = ss.style_payload("C", panel(action="Move poles"), moves=[{"poles": [(2,)], "delta": (0, 1, 0)}])
        self.assertIn("moves", dragged)

    def test_comb_scale_only_when_set(self):
        self.assertNotIn("comb_scale", ss.style_payload("C", panel(tangent_length=1.0)))
        self.assertEqual(ss.style_payload("C", panel(tangent_length=1.0, comb_scale=3.0))["comb_scale"], 3.0)


class HandleAxisTest(unittest.TestCase):
    POLES = [(0.0, 0.0, 0.0), (10.0, 0.0, 0.0), (20.0, 5.0, 0.0), (30.0, 5.0, 0.0), (40.0, 0.0, 0.0)]

    def test_tangent_handle_moves_along_the_end_tangent(self):
        axis, why = ss.handle_axis(self.POLES, 3, (2,), "Tangent")
        self.assertIsNone(why)
        self.assertAlmostEqual(abs(axis[0]), 1.0)
        self.assertAlmostEqual(axis[1], 0.0)

    def test_curvature_handle_moves_along_the_normal(self):
        axis, why = ss.handle_axis(self.POLES, 3, (3,), "Curvature")
        self.assertIsNone(why)
        self.assertAlmostEqual(abs(axis[1]), 1.0)

    def test_other_poles_are_not_handles(self):
        axis, why = ss.handle_axis(self.POLES, 3, (3,), "Tangent")
        self.assertIsNone(axis)
        self.assertIn("not a handle", why)

    def test_straight_end_has_no_curvature_direction(self):
        straight = [(float(i), 0.0, 0.0) for i in range(5)]
        axis, why = ss.handle_axis(straight, 3, (3,), "Curvature")
        self.assertIsNone(axis)
        self.assertIn("straight", why)



class PickToNumberTest(unittest.TestCase):
    """PLAN-021 A4-18: a pick on the 3D sketch names its element, point or segment (no typed numbers)."""

    ELEMENTS = [("line", False, [(0, 0, 0), (10, 0, 0)]),
                ("polyline", True, [(0, 10, 0), (10, 10, 0), (10, 20, 0)]),
                ("spline", False, [(30, 0, 0), (40, 5, 0), (50, 0, 0)])]

    def test_nearest_point(self):
        self.assertEqual(s3.nearest_point_ref(self.ELEMENTS, (10.2, 0.1, 0)), "1.2")
        self.assertEqual(s3.nearest_point_ref(self.ELEMENTS, (40, 5, 0)), "3.2")
        self.assertIsNone(s3.nearest_point_ref([], (0, 0, 0)))

    def test_nearest_segment_counts_the_closing_segment_and_skips_splines(self):
        self.assertEqual(s3.nearest_segment_ref(self.ELEMENTS, (5, 0.2, 0)), "1.1")
        self.assertEqual(s3.nearest_segment_ref(self.ELEMENTS, (10.1, 15, 0)), "2.2")
        self.assertEqual(s3.nearest_segment_ref(self.ELEMENTS, (5, 15, 0)), "2.3")   # 3rd point back to the 1st
        self.assertEqual(s3.nearest_segment_ref(self.ELEMENTS, (40, 5, 0)), "1.1")  # the spline has none

    def test_the_edit_panel_fills_numbers_from_picks(self):
        source = (ROOT / "Gui" / "commands_style.py").read_text(encoding="utf-8")
        self.assertIn("_SketchPicks(dock, picks[0][0]).attach()", source)
        self.assertIn("s3.nearest_segment_ref", source)


class QuantityValuesTest(unittest.TestCase):
    """BUG-2427: length fields hand the payload a Quantity in the field's unit (mm or another); the Style
    curve readers take it in mm."""

    def test_end_tangent_degree_and_match_take_quantities(self):
        from foamcad.facade import Quantity
        for unit, scale in (("mm", 1.0), ("cm", 10.0)):
            t = ss.style_payload("C", panel(tangent_length=Quantity(0.5, unit), tangent_dir="0, 1, 0"))
            self.assertAlmostEqual(mm(t["length"]), 0.5 * scale)
            d = ss.style_payload("C", panel(action="Degree", degree=3, tolerance=Quantity(0.002, unit)))
            self.assertAlmostEqual(mm(d["tolerance"]), 0.002 * scale)
            m = ss.style_payload("C", panel(action="Match to edge", edge="Box.Edge2", continuity="G2",
                                            edge_end="end", tension_length=Quantity(0.4, unit)))
            self.assertAlmostEqual(mm(m["length"]), 0.4 * scale)

if __name__ == "__main__":
    unittest.main()
