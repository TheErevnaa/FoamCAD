# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-43: the Sketch at Station panel's choices and plane (`Gui.sketch_station`)."""

import ast
import math
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from Gui import sketch_station as st  # noqa: E402


def edge(curve):
    return SimpleNamespace(Curve=type(curve, (), {})())


class StationChoicesTest(unittest.TestCase):
    def test_axes_then_lines(self):
        self.assertEqual(st.station_choices(["Axis1", "PDAxis"]), ("X", "Y", "Z", "Axis1", "PDAxis"))

    def test_pick_leads_and_is_not_repeated(self):
        self.assertEqual(st.station_choices(["Axis1"], "Axis1"), ("Axis1", "X", "Y", "Z"))
        self.assertEqual(st.station_choices([], "Box.Edge9"), ("Box.Edge9", "X", "Y", "Z"))

    def test_line_types_match_the_handler(self):
        handlers = (Path(__file__).resolve().parents[1] / "foamcad" / "cad" / "handlers.py").read_text(encoding="utf-8")
        line = next(text for text in handlers.splitlines() if text.startswith("DATUM_LINE_TYPES = "))
        self.assertEqual(ast.literal_eval(line.split("=", 1)[1].strip()), st.LINE_TYPES)


class StationPointTest(unittest.TestCase):
    def test_offset_along_a_unit_axis(self):
        self.assertEqual(st.station_point((0, 0, 0), (1, 0, 0), 25), ((25, 0, 0), (1, 0, 0)))

    def test_direction_is_normalised(self):
        point, normal = st.station_point((5, 6, 7), (2, 2, 0), 10)
        r = 10 / math.sqrt(2)
        for got, want in zip(point + normal, (5 + r, 6 + r, 7, 1 / math.sqrt(2), 1 / math.sqrt(2), 0)):
            self.assertAlmostEqual(got, want)

    def test_negative_offset(self):
        self.assertEqual(st.station_point((0, 0, 0), (0, 0, 1), -12.5)[0], (0, 0, -12.5))

    def test_zero_direction_refused(self):
        with self.assertRaises(ValueError):
            st.station_point((0, 0, 0), (0, 0, 0), 1)

    def test_origin_axes_need_no_document(self):
        self.assertEqual(st.axis_line(None, "y"), ((0.0, 0.0, 0.0), (0.0, 1.0, 0.0)))

    def test_missing_object_refused(self):
        with self.assertRaises(ValueError):
            st.axis_line(SimpleNamespace(getObject=lambda name: None), "Nope")


class SelectionPickTest(unittest.TestCase):
    def item(self, type_id, names=(), curve="Line"):
        shape = SimpleNamespace(getElement=lambda name: edge(curve))
        return SimpleNamespace(Object=SimpleNamespace(Name="Obj", TypeId=type_id, Shape=shape),
                               SubElementNames=names)

    def test_datum_line_object(self):
        self.assertEqual(st.selection_pick([self.item("Part::DatumLine")]), "Obj")

    def test_straight_edge(self):
        self.assertEqual(st.selection_pick([self.item("Part::Box", ("Edge9",))]), "Obj.Edge9")
        self.assertEqual(st.selection_pick([self.item("Part::Box", ("Edge1",), "LineSegment")]), "Obj.Edge1")

    def test_others_are_not_a_pick(self):
        self.assertIsNone(st.selection_pick([self.item("Part::Cylinder", ("Edge1",), "Circle")]))
        self.assertIsNone(st.selection_pick([self.item("Part::Box", ("Face1",))]))
        self.assertIsNone(st.selection_pick([self.item("Part::Box")]))
        self.assertIsNone(st.selection_pick([]))
        self.assertIsNone(st.selection_pick([self.item("Part::DatumLine")] * 2))


class ClipStateTest(unittest.TestCase):
    def test_show_replaces_and_clear_removes(self):
        calls = []
        view = SimpleNamespace(toggleClippingPlane=lambda *a: calls.append(a))
        doc = SimpleNamespace(Name="D")
        st.show_clip(doc, view, "p1")
        st.show_clip(doc, view, "p2")
        self.assertEqual(st.active("D"), "p2")
        self.assertEqual(calls, [(0,), (1, False, True, "p1"), (0,), (1, False, True, "p2")])
        self.assertTrue(st.clear_clip("D", view))
        self.assertIsNone(st.active("D"))
        self.assertFalse(st.clear_clip("D", view))
        self.assertEqual(calls[-1], (0,))


if __name__ == "__main__":
    unittest.main()
