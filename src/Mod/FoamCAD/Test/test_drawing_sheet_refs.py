# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-021 A5-20/A5-21: a pick on the sheet maps to the model element it draws; sheet clicks place (plain CPython)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(MODULE))

from foamcad.drawing import sheet_refs as S  # noqa: E402


class TestSheetRefs(unittest.TestCase):
    # a 100 x 40 box seen from the front at scale 1:2, centred: edges at u = +-50, v = +-20
    CANDIDATES = [
        ("Box.Edge1", (-50.0, 0.0), 40.0), ("Box.Edge2", (0.0, 20.0), 100.0),
        ("Box.Edge3", (50.0, 0.0), 40.0), ("Box.Edge4", (0.0, -20.0), 100.0),
        ("Box.Edge5", (-50.0, 20.0), 0.0),  # seen end-on
        ("Box.Edge6", (0.0, 20.0), 100.0),  # the back top edge, behind Edge2
    ]

    def test_refusal_names_the_calling_operation(self):  # a sheet pick refused inside DRAWING.VIEW.AUXILIARY
        from types import SimpleNamespace
        from unittest import mock

        from foamcad.drawing import handlers as HD

        view = SimpleNamespace(TypeId="TechDraw::DrawViewPart", Source=[])
        doc = SimpleNamespace(getObject=lambda name: view)
        ctx = SimpleNamespace(command=SimpleNamespace(command_id="DRAWING.VIEW.AUXILIARY", params={}))
        fake = SimpleNamespace(_doc=lambda c: doc, GeometryError=RuntimeError)
        with mock.patch.object(HD, "_h", return_value=fake),                 mock.patch.object(S, "resolve", side_effect=S.SheetRefError("View has no edge 9")):
            with self.assertRaises(RuntimeError) as raised:
                HD._model_ref(ctx, "View.Edge9")
        self.assertTrue(str(raised.exception).startswith("DRAWING.VIEW.AUXILIARY: View.Edge9:"), str(raised.exception))

    def test_resolve_scales_the_drawn_element_to_the_sheet(self):  # PLAN-024 BUG-2753
        """getEdgeByIndex / getVertexByIndex give the drawn element unscaled and Y up; at Scale 5 the 20 mm edge
        of a 10x10x20 box was compared, unscaled, with the 100 mm projections ("80.2 mm away").  This mock drew it
        Y down, which hid BUG-4849 (TechDraw inverts Y only in the edges it stores, not in what it hands out)."""
        from types import SimpleNamespace as NS
        from unittest import mock

        from foamcad.drawing import bom as BOM, dims_ext

        def edge(a, b):
            pts = [tuple(a[i] + (b[i] - a[i]) * k / 8.0 for i in range(3)) for k in range(9)]
            return NS(discretize=lambda n: [NS(x=p[0], y=p[1], z=p[2]) for p in pts])

        # PartC: 10 x 10 x 20 box, front view: u = x - 5, v = z - 10. Model edges: the left upright and the top.
        model_edges = [edge((0, 0, 0), (0, 0, 20)), edge((0, 0, 20), (10, 0, 20))]
        model_vertices = [NS(Point=NS(x=10, y=0, z=0)), NS(Point=NS(x=0, y=0, z=0))]
        part = NS(Name="PartC", Shape=NS(isNull=lambda: False, Edges=model_edges, Vertexes=model_vertices))

        def V(x, y, z):
            return NS(x=x, y=y, z=z)

        # what TechDraw hands back: unscaled, Y up (the top edge v = +10 drawn at y = +10)
        drawn = {0: edge((-5, 10, 0), (5, 10, 0)), 1: edge((-5, -10, 0), (-5, 10, 0))}
        view = NS(Name="VB", Scale=5.0, Direction=V(0, -1, 0), XDirection=V(1, 0, 0), Source=[part],
                  getEdgeByIndex=lambda i: drawn[i], getVertexByIndex=lambda i: NS(Point=V(5, -10, 0)))

        def local(box, direction, xdirection, point):
            return point[0] - 5.0, point[2] - 10.0

        with mock.patch.object(dims_ext, "view_box", return_value=(0, 0, 0, 10, 10, 20)), \
                mock.patch.object(BOM, "view_local", side_effect=local):
            self.assertEqual(S.resolve(view, "Edge", 0), "PartC.Edge2")
            self.assertEqual(S.resolve(view, "Edge", 1), "PartC.Edge1")
            self.assertEqual(S.resolve(view, "Vertex", 0), "PartC.Vertex1")
            # BUG-4848: a view turned a quarter counterclockwise hands the same elements back turned
            drawn = {0: edge((-10, -5, 0), (-10, 5, 0)), 1: edge((10, -5, 0), (-10, -5, 0))}
            view.Rotation = 90.0
            view.getVertexByIndex = lambda i: NS(Point=V(10, 5, 0))
            self.assertEqual(S.resolve(view, "Edge", 0), "PartC.Edge2")
            self.assertEqual(S.resolve(view, "Edge", 1), "PartC.Edge1")
            self.assertEqual(S.resolve(view, "Vertex", 0), "PartC.Vertex1")

    def test_parse(self):
        self.assertEqual(S.parse_sheet_ref("View001.Edge0"), ("View001", "Edge", 0))
        self.assertEqual(S.parse_sheet_ref("View.Vertex12"), ("View", "Vertex", 12))
        self.assertIsNone(S.parse_sheet_ref("View001"))
        self.assertIsNone(S.parse_sheet_ref("Box.Face1"))

    def test_match_by_midpoint_and_length_at_scale(self):
        self.assertEqual(S.match_view_edge((25.0, 0.0), 20.0, self.CANDIDATES, 0.5), "Box.Edge3")
        self.assertEqual(S.match_view_edge((0.0, -10.0), 50.0, self.CANDIDATES, 0.5), "Box.Edge4")

    def test_the_mirrored_edge_is_refused(self):
        # BUG-4849: this test held that a pick at y = -10 is the edge at v = +20; an outline drawn there then
        # resolved to the edge opposite it.  Nothing in the list lies at v = -20, so there is no answer.
        with self.assertRaises(S.SheetRefError):
            S.match_view_edge((0.0, -10.0), 50.0, self.CANDIDATES[:3], 0.5)

    def test_hidden_twin_resolves_to_the_first(self):
        self.assertEqual(S.match_view_edge((0.0, 10.0), 50.0, self.CANDIDATES, 0.5), "Box.Edge2")

    def test_no_match_is_refused(self):
        with self.assertRaises(S.SheetRefError):
            S.match_view_edge((7.0, 3.0), 12.0, self.CANDIDATES, 0.5)
        with self.assertRaises(S.SheetRefError):
            S.match_view_edge((0.0, 0.0), 1.0, [], 1.0)

    def test_a_break_closes_up_and_opens_again(self):  # BUG-4880
        from foamcad.drawing import bom as BOM

        spans, gap = [(-20.0, 0.0), (30.0, 40.0)], 2.0
        # above every break nothing moves; each break pulls what lies below it up by its length less the gap
        for at, want in ((45.0, 45.0), (40.0, 40.0), (35.0, 39.0), (30.0, 38.0), (10.0, 18.0), (0.0, 8.0),
                         (-20.0, 6.0), (-50.0, -24.0)):
            drawn = BOM.closed_up(at, spans, gap)
            self.assertAlmostEqual(drawn, want)
            self.assertAlmostEqual(BOM.opened_up(drawn, spans, gap), at)
        self.assertEqual(BOM.closed_up(7.0, [], gap), 7.0)

    def test_a_piece_of_an_edge(self):  # BUG-4880: a detail or a break draws only a stretch of it
        lines = [(name, line, lambda line=line: line) for name, line in (
            ("Box.Edge2", [(-50.0, 20.0), (50.0, 20.0)]), ("Box.Edge3", [(50.0, -20.0), (50.0, 20.0)]),
            ("Box.Edge7", [(-10.0, 20.0), (30.0, 20.0)]))]
        self.assertEqual(S.match_piece([(-30.0, 20.0), (-20.0, 20.0)], lines, 1.0), "Box.Edge2")
        self.assertEqual(S.match_piece([(0.0, 20.0), (20.0, 20.0)], lines, 1.0), "Box.Edge7")  # the closest in length
        self.assertIsNone(S.match_piece([(-30.0, 19.0), (-20.0, 19.0)], lines, 1.0))
        self.assertIsNone(S.match_piece([(40.0, 20.0), (60.0, 20.0)], lines, 1.0))  # runs past the end

    def test_vertex(self):
        vertices = [("Box.Vertex1", (-50.0, -20.0), 0.0), ("Box.Vertex2", (50.0, -20.0), 0.0)]
        self.assertEqual(S.match_view_edge((25.0, -10.0), 0.0, vertices, 0.5), "Box.Vertex2")


class TestSheetClicks(unittest.TestCase):
    def test_scene_to_sheet(self):
        from Gui import drawing_sheet_pick as P
        self.assertEqual(P.scene_to_sheet(1485.0, -1050.0), (148.5, 105.0))
        self.assertEqual(P.dimension_offset((148.5, 105.0), (100.0, 80.0)), (48.5, 25.0))

    def test_view_ghost_size_and_place(self):  # PLAN-021 A5-23
        from Gui import drawing_sheet_pick as P
        from foamcad.drawing import model as M
        box = (0.0, 0.0, 0.0, 100.0, 40.0, 20.0)                    # front sees 100 wide, 20 tall, 40 deep
        centre, size = P.ghost_frame(box, "front", 0.5, (420.0, 297.0), "first")
        self.assertEqual(size, (50.0, 10.0))
        self.assertEqual(centre, M.default_base_position("first", (50.0, 10.0), 20.0, (420.0, 297.0)))
        auto = M.fit_scale((100.0, 20.0, 40.0), (420.0, 297.0))   # "auto" uses the handler's own fit
        self.assertEqual(P.ghost_frame(box, "front", "auto", (420.0, 297.0), "first")[1], (100.0 * auto, 20.0 * auto))
        self.assertEqual(P.ghost_frame(box, "top", 1.0, (420.0, 297.0), "first")[1], (100.0, 40.0))
        # scene rectangle: 0.1 mm units, Y down; (left, top, width, height)
        self.assertEqual(P.scene_rect((100.0, 50.0), (40.0, 20.0)), (800.0, -600.0, 400.0, 200.0))

    def test_sheet_point_maps_to_the_model_point_drawn_there(self):  # PLAN-024 BUG-2791 / BUG-2793
        from Gui import drawing_sheet_pick as P
        from foamcad.drawing import bom as BOM
        box = (0.0, 0.0, 0.0, 100.0, 40.0, 30.0)
        top = ((0.0, 0.0, 1.0), (1.0, 0.0, 0.0))
        # top view at scale 1 centred at (200, 150): the hole centre (30, 20) is drawn 20 mm left of the centre
        self.assertEqual(P.sheet_to_model((180.0, 150.0), (200.0, 150.0), 1.0, box, *top), (30.0, 20.0, 15.0))
        self.assertEqual(P.model_to_sheet((30.0, 20.0, 15.0), (200.0, 150.0), 1.0, box, *top), (180.0, 150.0))
        front = ((0.0, -1.0, 0.0), (1.0, 0.0, 0.0))
        for scale, rotation in ((0.5, 0.0), (2.0, 90.0), (1.0, -30.0)):
            model = P.sheet_to_model((123.0, 77.0), (100.0, 80.0), scale, box, *front, rotation=rotation)
            back = P.model_to_sheet(model, (100.0, 80.0), scale, box, *front, rotation=rotation)
            self.assertAlmostEqual(back[0], 123.0, places=4)
            self.assertAlmostEqual(back[1], 77.0, places=4)
            if not rotation:  # the facade's own mapping of an anchor (detail_view) agrees
                u, v = BOM.view_local(box, front[0], front[1], model)
                self.assertAlmostEqual(u * scale, 23.0, places=4)
                self.assertAlmostEqual(v * scale, -3.0, places=4)
        self.assertTrue(P.inside((10.0, 10.0, 50.0, 30.0), (10.0, 30.0)))
        self.assertFalse(P.inside((10.0, 10.0, 50.0, 30.0), (51.0, 20.0)))
        self.assertFalse(P.inside(None, (0.0, 0.0)))

    def test_only_drawing_page_views_are_sheets(self):  # PLAN-024 BUG-3123..3125
        # the 3D view is a QGraphicsView too: clicks and pointer moves there were taken as sheet points
        import types

        try:
            from _module_stubs import patch_modules
        except ImportError:
            from Test._module_stubs import patch_modules
        from Gui import drawing_sheet_pick as P

        class Sub:  # QMdiSubWindow
            def __init__(self, title):
                self.title = title

            def windowTitle(self):
                return self.title

            def parentWidget(self):
                return None

        def view(class_name, title):
            window = Sub(title)
            return types.SimpleNamespace(metaObject=lambda: types.SimpleNamespace(className=lambda: class_name),
                                         parentWidget=lambda: window, isVisible=lambda: True)

        page = view("TechDrawGui::QGVPage", "Sheet : Doc")
        model = view("Gui::View3DInventorViewer", "Doc : 1")
        window = types.SimpleNamespace(findChildren=lambda _kind: [model, page])
        qt = types.SimpleNamespace(QtWidgets=types.SimpleNamespace(QGraphicsView=object, QMdiSubWindow=Sub))
        gui = types.SimpleNamespace(getMainWindow=lambda: window)
        with patch_modules({"PySide6": qt, "FoamGui": gui}):
            self.assertEqual(P.page_views(), [page])

    def test_a_click_on_empty_paper_is_no_pick(self):  # PLAN-024 BUG-3151
        # a click on the paper selects the sheet's template; only a drawn item selected as a whole is a pick
        import types

        try:
            from _module_stubs import patch_modules
        except ImportError:
            from Test._module_stubs import patch_modules
        from Gui import drawing_sheet_pick as P

        def row(name, type_id, subs=()):
            return types.SimpleNamespace(ObjectName=name, Object=types.SimpleNamespace(TypeId=type_id),
                                         SubElementNames=list(subs))
        rows = [row("Template", "TechDraw::DrawSVGTemplate"), row("Page", "TechDraw::DrawPage"),
                row("View", "TechDraw::DrawViewPart"), row("View001", "TechDraw::DrawViewPart", ("Edge3",)),
                row("Dimension", "TechDraw::DrawViewDimension")]
        gui = types.SimpleNamespace(Selection=types.SimpleNamespace(getSelectionEx=lambda *_a: rows))
        with patch_modules({"FoamGui": gui}):
            self.assertEqual(P._picked_elements(), {"View001.Edge3"})
            self.assertEqual(P._picked_elements(whole=True), {"View001.Edge3", "View", "View001", "Dimension"})


if __name__ == "__main__":
    unittest.main()
