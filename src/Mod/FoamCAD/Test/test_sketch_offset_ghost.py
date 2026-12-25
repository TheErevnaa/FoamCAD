# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 A3-08: Offset Entities previews the curves it will add, not a sentence.

Before, the panel's preview was `_planned` ("ready: Enter applies offset"): nothing was drawn. Now the
geometry part of CAD.SKETCH.OFFSET is `sketch_edit.offset_geometry` (the handler adds what it returns), and
the panel draws the same curves as a dashed, unpickable ghost, dropped on apply and when the dock hides.

The live half is R1-m9 in `d7_sketch_gui_check.py` (ghost node present while the panel is open).
Runs without FoamCAD.
"""

from __future__ import annotations

try:  # BUG-2590: patch.dict(sys.modules) would drop compiled modules imported meanwhile
    from _module_stubs import patch_modules
except ImportError:  # imported as Test.<module>
    from Test._module_stubs import patch_modules
import ast
import sys
import types
import unittest
from pathlib import Path

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins are in sys.modules only while this module imports and runs
_STUBS = ModuleStubs({_name: types.ModuleType(_name) for _name in ("FoamApp", "FoamGui")})

with _STUBS:
    from Gui import sketch_tools  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def _segment(path, name):
    source = (_MODULE / path).read_text(encoding="utf-8")
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return ast.get_source_segment(source, node)
    raise AssertionError(name)


class _V:
    def __init__(self, x, y, z=0.0):
        self.x, self.y, self.z = x, y, z


class _Placement:
    def multVec(self, v):  # noqa: N802 - FoamCAD API
        return _V(v.x + 100.0, v.y, 5.0)  # shift and lift: the ghost is in world space


class _Line:
    FirstParameter, LastParameter = 0.0, 10.0

    def value(self, u):
        return _V(u, 2.0)


LineSegment = type("LineSegment", (_Line,), {})
ArcOfCircle = type("ArcOfCircle", (_Line,), {})


class TestTheGhost(unittest.TestCase):
    def test_polylines_are_world_space_and_sampled_by_kind(self):
        sketch = types.SimpleNamespace(getGlobalPlacement=_Placement)
        lines = sketch_tools.ghost_polylines(sketch, [LineSegment(), ArcOfCircle()], segments=4)
        self.assertEqual(lines[0], [(100.0, 2.0, 5.0), (110.0, 2.0, 5.0)])
        self.assertEqual(len(lines[1]), 5)
        self.assertEqual(lines[1][2], (105.0, 2.0, 5.0))

    def test_the_handler_adds_what_the_ghost_draws(self):
        handler = _segment("foamcad/cad/sketch_edit.py", "offset_sketch_geometry")
        self.assertIn("results = offset_geometry(sketch, sources, distance, both, cap)", handler)
        self.assertIn("sketch.addGeometry(geometry, construction)", handler)
        self.assertNotIn("addGeometry", _segment("foamcad/cad/sketch_edit.py", "offset_geometry"))

    def test_the_panel_previews_with_the_ghost_and_drops_it(self):
        show = _segment("Gui/sketch_tools.py", "show_offset")
        self.assertIn("preview=ghost", show)
        self.assertIn("show_ghost(sketch, curves)", show)
        self.assertIn("_clear_ghost_with(dock)", show)
        apply = show[show.index("def apply"):]
        self.assertIn("clear_ghost()", apply[:200])


class TestTheConvertGhost(unittest.TestCase):
    """A3-08: Convert Entities previews the curves it copies in, from the handler's own functions."""

    def test_the_handler_adds_what_the_ghost_draws(self):
        handler = _segment("foamcad/cad/sketch_edit.py", "convert_sketch_geometry")
        self.assertIn("shapes = convert_shapes(lambda name: _object(ctx, name), sources)", handler)
        self.assertIn("results, approximate = convert_geometry(sketch, shapes, mode)", handler)
        for name in ("convert_shapes", "convert_geometry"):
            body = _segment("foamcad/cad/sketch_edit.py", name)
            for mutate in ("addGeometry", "addExternal"):
                self.assertNotIn(mutate, body, name)

    def test_the_panel_previews_with_the_ghost_and_drops_it(self):
        show = _segment("Gui/sketch_tools.py", "show_convert")
        self.assertIn("preview=ghost", show)
        self.assertIn("show_ghost(sketch, curves)", show)
        self.assertIn("_clear_ghost_with(dock)", show)


class TestConvertLinkIsProjectOnly(unittest.TestCase):
    """BUG-2602: a remembered Keep linked tick is not sent with Intersect (the op refuses link + intersect)."""

    def test_intersect_drops_link_and_project_keeps_it(self):
        from unittest import mock  # noqa: PLC0415

        sketch = types.SimpleNamespace(Name="Sketch")
        with mock.patch.object(sketch_tools, "convert_sources", return_value=["Box"]):
            cut = sketch_tools.convert_params(sketch, {"mode": "intersect", "link": True})
            projected = sketch_tools.convert_params(sketch, {"mode": "project", "link": True})
        self.assertEqual((cut["mode"], cut["link"]), ("intersect", False))
        self.assertEqual((projected["mode"], projected["link"]), ("project", True))


class TestD7CheckFollowsTheCommitModel(unittest.TestCase):
    """BUG-2602/2603: d7_sketch_gui_check expects what PLAN-021 D2 / 2B.5 and A3-07 define: Offset and Edit
    Dimension apply on a drag release (one undo step, undone before Preview / Esc are checked), and the Sketch
    Fillet tool stays armed after a fillet, so it is closed before the corner is picked again."""

    def test_the_tools_apply_on_release_and_the_fillet_stays_armed(self):
        host = (_MODULE / "Gui" / "options_host.py").read_text(encoding="utf-8")
        table = host[host.index("AUTO_APPLY_TOOLS = frozenset({"):]
        table = table[:table.index("})")]
        for tool in ("SketchOffset", "SketchDimension"):
            self.assertIn('"%s"' % tool, table)
        self.assertIn('leave("drag_release")', (_MODULE / "Gui" / "manipulator.py").read_text(encoding="utf-8"))
        fillet = (_MODULE / "Gui" / "sketch_fillet.py").read_text(encoding="utf-8")
        self.assertIn("armed[0] = True", fillet)

    def test_the_check_undoes_the_release_and_closes_the_armed_fillet(self):
        check = (_MODULE / "Test" / "d7_sketch_gui_check.py").read_text(encoding="utf-8")
        offset = check[check.index('value = drag(dock, "distance"'):check.index('planned = dock._foamcad_preview()')]
        self.assertIn("doc.UndoCount == undo + 1", offset)
        self.assertIn("doc.undo()", offset)
        dimension = check[check.index('value = drag(dock, "value", 4.0'):check.index('"Edit Dimension (commit)"')]
        self.assertIn("doc.UndoCount == undo + 1", dimension)
        self.assertIn("doc.undo()", dimension)
        enter = check.index('"A3-07: the ghost is gone after Enter"')
        self.assertLess(check.index("fdock._foamcad_close()", enter), check.index("doc.undo()", enter))


class TestTheChamferGhost(unittest.TestCase):
    """A3-07: the chamfer dock draws the line the handler adds, from the same `chamfer_geometry`."""

    def test_the_handler_cuts_where_the_ghost_draws(self):
        handler = _segment("foamcad/cad/sketch_edit.py", "chamfer_sketch_corner")
        self.assertIn("chamfer_geometry(sketch, first, second, distance, second_distance, points)", handler)
        self.assertIn("Part.LineSegment(cut_a, cut_b)", handler)
        preview = _segment("foamcad/cad/sketch_edit.py", "chamfer_preview_geometry")
        self.assertIn("chamfer_geometry(sketch, first, second, distance, second_distance, points)", preview)
        self.assertIn("Part.LineSegment(cut_a, cut_b)", preview)
        for name in ("chamfer_geometry", "chamfer_preview_geometry"):
            body = _segment("foamcad/cad/sketch_edit.py", name)
            for mutate in ("addGeometry", "moveGeometry", "delConstraint", "addConstraint"):
                self.assertNotIn(mutate, body, name)

    def test_the_dock_draws_and_drops_it(self):
        show = _segment("Gui/sketch_chamfer.py", "show")
        self.assertIn("show_ghost(sketch, chamfer_preview_geometry(sketch, lines[0], lines[1], *distances(),", show)
        self.assertGreaterEqual(show.count("clear_ghost()"), 3)  # nothing to draw, commit, close


class TestTheFilletGhost(unittest.TestCase):
    """A3-07: Sketch Fillet previews the arc of each picked line corner at the typed radius."""

    def test_a_right_corner(self):
        from foamcad.cad.sketch_edit import fillet_arc_points  # noqa: PLC0415

        t_a, middle, t_b = fillet_arc_points((0.0, 0.0), (10.0, 0.0), (0.0, 10.0), 2.0)
        for got, want in zip(t_a + t_b, (2.0, 0.0, 0.0, 2.0)):
            self.assertAlmostEqual(got, want)
        centre = (2.0, 2.0)  # the arc's middle is one radius from the centre, toward the corner
        self.assertAlmostEqual(((middle[0] - centre[0]) ** 2 + (middle[1] - centre[1]) ** 2) ** 0.5, 2.0)
        self.assertLess(middle[0], centre[0])

    def test_a_sixty_degree_corner_and_what_has_no_arc(self):
        import math  # noqa: PLC0415

        from foamcad.cad.sketch_edit import fillet_arc_points  # noqa: PLC0415

        far = (10.0 * math.cos(math.radians(60)), 10.0 * math.sin(math.radians(60)))
        t_a, _middle, t_b = fillet_arc_points((0.0, 0.0), (10.0, 0.0), far, 1.0)
        self.assertAlmostEqual(t_a[0], 1.0 / math.tan(math.radians(30)))
        self.assertAlmostEqual(math.hypot(*t_b), t_a[0])
        self.assertIsNone(fillet_arc_points((0, 0), (10, 0), (-10, 0), 1.0))  # straight through
        self.assertIsNone(fillet_arc_points((0, 0), (10, 0), (10, 1e-12), 1.0))  # parallel
        self.assertIsNone(fillet_arc_points((0, 0), (1, 0), (0, 1), 5.0))  # the radius does not fit

    def _check_arc(self, got, centre, tangent1, tangent2, radius):
        t1, middle, t2, c = got
        for value, want in zip(c + t1 + t2, centre + tangent1 + tangent2):
            self.assertAlmostEqual(value, want, places=9)
        self.assertAlmostEqual(((middle[0] - c[0]) ** 2 + (middle[1] - c[1]) ** 2) ** 0.5, radius, places=9)
        chord = ((t1[0] + t2[0]) / 2.0 - c[0], (t1[1] + t2[1]) / 2.0 - c[1])  # the short arc: same side
        self.assertGreater(chord[0] * (middle[0] - c[0]) + chord[1] * (middle[1] - c[1]), 0.0)

    def test_a_line_arc_corner_matches_the_tangent_circle(self):
        """Line x=3 (0..10 up) and the arc r 5 about the origin, 0..90 deg, crossing at (3, 4); R 1 in the corner
        above the arc, left of the line: centre (2, sqrt 32), feet (3, sqrt 32) and 5/6 of the centre."""
        import math  # noqa: PLC0415

        from foamcad.cad.sketch_edit import fillet_curve_points  # noqa: PLC0415

        line = ("line", (3.0, 0.0), (3.0, 10.0))
        arc = ("arc", (0.0, 0.0), 5.0, 0.0, math.pi / 2.0, 1)
        on_arc = (5.0 * math.cos(math.radians(80)), 5.0 * math.sin(math.radians(80)))
        y = math.sqrt(32.0)
        got = fillet_curve_points(line, arc, (3.0, 8.0), on_arc, 1.0)
        self._check_arc(got, (2.0, y), (3.0, y), (5.0 / 6.0 * 2.0, 5.0 / 6.0 * y), 1.0)
        swapped = fillet_curve_points(arc, line, on_arc, (3.0, 8.0), 1.0)  # the pick order does not matter
        self._check_arc(swapped, (2.0, y), (5.0 / 6.0 * 2.0, 5.0 / 6.0 * y), (3.0, y), 1.0)

    def test_an_arc_arc_corner_matches_the_tangent_circle(self):
        """Arcs r 5 about (0,0) (-90..90 deg) and about (8,0) (90..270 deg) cross at (4, 3); R 1 in the upper
        corner: centre (4, sqrt 20), feet 5/6 of the way from each arc's centre."""
        import math  # noqa: PLC0415

        from foamcad.cad.sketch_edit import fillet_curve_points  # noqa: PLC0415

        right = ("arc", (0.0, 0.0), 5.0, -math.pi / 2.0, math.pi, 1)
        left = ("arc", (8.0, 0.0), 5.0, math.pi / 2.0, math.pi, 1)
        pick1 = (5.0 * math.cos(math.radians(60)), 5.0 * math.sin(math.radians(60)))
        pick2 = (8.0 + 5.0 * math.cos(math.radians(120)), 5.0 * math.sin(math.radians(120)))
        y = math.sqrt(20.0)
        got = fillet_curve_points(right, left, pick1, pick2, 1.0)
        self._check_arc(got, (4.0, y), (5.0 / 6.0 * 4.0, 5.0 / 6.0 * y), (8.0 - 5.0 / 6.0 * 4.0, 5.0 / 6.0 * y), 1.0)
        low = fillet_curve_points(right, left, (pick1[0], -pick1[1]), (pick2[0], -pick2[1]), 1.0)  # picked below
        self.assertAlmostEqual(low[3][1], -y, places=9)

    def test_no_curve_fillet_no_ghost(self):
        import math  # noqa: PLC0415

        from foamcad.cad.sketch_edit import fillet_curve_points  # noqa: PLC0415

        arc = ("arc", (0.0, 0.0), 5.0, 0.0, math.pi / 2.0, 1)
        far_line = ("line", (9.0, 0.0), (9.0, 10.0))  # never meets the circle
        self.assertIsNone(fillet_curve_points(far_line, arc, (9.0, 5.0), (0.0, 5.0), 1.0))
        line = ("line", (3.0, 0.0), (3.0, 10.0))
        on_arc = (5.0 * math.cos(math.radians(80)), 5.0 * math.sin(math.radians(80)))
        self.assertIsNone(fillet_curve_points(line, arc, (3.0, 8.0), on_arc, 20.0))  # offsets miss in range
        self.assertIsNone(fillet_curve_points(line, ("line", (0, 0), (1, 1)), (3, 1), (0.5, 0.5), 1.0))  # lines

    def test_the_sketch_wrapper_reads_arcs_and_needs_picks(self):
        """`fillet_preview_geometry` builds the curve fillet from Part geometry; a corner pick (no points) on an
        arc gives nothing, as the Sketcher's vertex fillet takes two lines only."""
        import math  # noqa: PLC0415
        from unittest import mock  # noqa: PLC0415

        from foamcad.cad import sketch_edit  # noqa: PLC0415

        class V(tuple):
            def __new__(cls, x, y, z=0.0):
                return super().__new__(cls, (x, y, z))

            x, y, z = property(lambda s: s[0]), property(lambda s: s[1]), property(lambda s: s[2])

        line = type("LineSegment", (), {"StartPoint": V(3.0, 0.0), "EndPoint": V(3.0, 10.0)})()
        arc = type("ArcOfCircle", (), {"Center": V(0.0, 0.0), "Radius": 5.0, "Axis": V(0.0, 0.0, 1.0),
                                       "StartPoint": V(5.0, 0.0), "EndPoint": V(0.0, 5.0)})()
        sketch = types.SimpleNamespace(Geometry=[line, arc])
        part = types.SimpleNamespace(Arc=lambda *points: points)
        on_arc = V(5.0 * math.cos(math.radians(80)), 5.0 * math.sin(math.radians(80)))
        with patch_modules({"Part": part}), \
                mock.patch.object(sketch_edit, "_foamcad", return_value=types.SimpleNamespace(Vector=V)):
            (points,) = sketch_edit.fillet_preview_geometry(sketch, 0, 1, 1.0, [V(3.0, 8.0), on_arc])
            self.assertEqual(sketch_edit.fillet_preview_geometry(sketch, 0, 1, 1.0, None), [])
        self.assertAlmostEqual(points[0][0], 3.0)
        self.assertAlmostEqual(points[0][1], math.sqrt(32.0))
        self.assertAlmostEqual(points[2][0], 5.0 / 6.0 * 2.0)

    def test_the_dock_draws_follows_and_drops_it(self):
        show = _segment("Gui/sketch_fillet.py", "show")
        self.assertIn("fillet_preview_geometry(sketch, a, b, float(radius.value()), picks)", show)
        self.assertIn("radius.valueChanged.connect(ghost)", show)
        self.assertGreaterEqual(show.count("clear_ghost()"), 3)  # nothing to draw, commit, close
        for name in ("fillet_arc_points", "fillet_curve_points", "fillet_preview_geometry"):
            body = _segment("foamcad/cad/sketch_edit.py", name)
            for mutate in ("addGeometry", "moveGeometry", "delConstraint", "addConstraint", "fillet("):
                self.assertNotIn(mutate, body, name)


class TestALengthFieldQuantity(unittest.TestCase):
    """BUG-2427: the Distance field hands over a Quantity in its combo's unit; the op gets it unchanged."""

    def test_a_cm_distance_reaches_the_op_as_twenty_mm(self):
        from unittest import mock  # noqa: PLC0415

        from foamcad.cad.units import to_mm  # noqa: PLC0415
        from foamcad.facade import Quantity  # noqa: PLC0415

        with mock.patch.object(sketch_tools, "offset_sources", return_value=[3]):
            params = sketch_tools.offset_params(types.SimpleNamespace(Name="Sketch"),
                                                {"distance": Quantity(2.0, "cm"), "both": False, "cap": "arc"})
        self.assertAlmostEqual(to_mm(params["distance"]), 20.0)
        self.assertAlmostEqual(float(params["distance"]), 20.0)

    def test_flip_side_sends_the_distance_negative(self):
        """BUG-4840: the operation takes the other side as a negative distance; both sides and a round cap round a
        line have no side to flip."""
        from unittest import mock  # noqa: PLC0415

        from foamcad.cad.units import to_mm  # noqa: PLC0415
        from foamcad.facade import Quantity  # noqa: PLC0415

        line = type("LineSegment", (), {})()
        circle = type("Circle", (), {})()
        for curve, both, cap, want in ((line, False, "none", -20.0), (line, True, "none", 20.0),
                                       (line, False, "round", 20.0), (circle, False, "round", -20.0)):
            sketch = types.SimpleNamespace(Name="Sketch", Geometry=[curve])
            with mock.patch.object(sketch_tools, "offset_sources", return_value=[0]):
                params = sketch_tools.offset_params(sketch, {"distance": Quantity(2.0, "cm"), "flip": True,
                                                             "both": both, "cap": cap})
            self.assertAlmostEqual(to_mm(params["distance"]), want)


if __name__ == "__main__":
    unittest.main()
