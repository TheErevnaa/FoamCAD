# SPDX-License-Identifier: LGPL-2.1-or-later
"""A9 (wave A): pure tests of the drawing extensions -- identity of stretched edges (BUG-710), the new dimension
kinds and layouts (BUG-593, DR-2/DR-3), annotation tables (DR-4) and export helpers (DR-5), under plain CPython."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.semantic.identity import EdgeSig, RefStatus, classify_edge_reference  # noqa: E402


def line(p0, p1, neighbours=None):
    mid = tuple((a + b) / 2.0 for a, b in zip(p0, p1))
    length = sum((a - b) ** 2 for a, b in zip(p0, p1)) ** 0.5
    return EdgeSig("Line", mid, length, None, p0, p1, None, neighbours)


class StretchTests(unittest.TestCase):
    """BUG-710: stretching a dimensioned edge along its own line is not a merge."""

    def test_lengthened_edge_with_no_collinear_neighbour_is_moved_not_merged(self):
        old = line((0, 0, 0), (40, 0, 0), neighbours=0)
        r = classify_edge_reference(old, {"Edge3": line((0, 0, 0), (60, 0, 0), 0), "Edge4": line((0, 9, 0), (60, 9, 0), 0)})
        self.assertEqual(r.status, RefStatus.MOVED, r.reasons)
        self.assertTrue(r.safe_to_apply)
        self.assertEqual([c.key for c in r.candidates], ["Edge3"])

    def test_shortened_edge_with_no_collinear_neighbour_is_moved_not_reshaped(self):
        old = line((0, 0, 0), (60, 0, 0), neighbours=0)
        r = classify_edge_reference(old, {"Edge3": line((0, 0, 0), (40, 0, 0), 0)})
        self.assertEqual(r.status, RefStatus.MOVED, r.reasons)

    def test_a_real_merge_still_needs_review(self):
        # the old edge had a collinear neighbour touching it; now one longer edge covers both
        old = line((0, 0, 0), (40, 0, 0), neighbours=1)
        r = classify_edge_reference(old, {"Edge3": line((0, 0, 0), (100, 0, 0), 0)})
        self.assertEqual(r.status, RefStatus.MERGED)
        self.assertFalse(r.safe_to_apply)

    def test_unknown_neighbours_keep_the_old_behaviour(self):
        old = line((0, 0, 0), (40, 0, 0), neighbours=None)
        r = classify_edge_reference(old, {"Edge3": line((0, 0, 0), (60, 0, 0))})
        self.assertEqual(r.status, RefStatus.MERGED)

    def test_a_split_is_never_a_stretch(self):
        old = line((0, 0, 0), (100, 0, 0), neighbours=0)
        live = {"A": line((0, 0, 0), (40, 0, 0), 0), "B": line((60, 0, 0), (100, 0, 0), 0)}
        self.assertEqual(classify_edge_reference(old, live).status, RefStatus.SPLIT)

    def test_two_longer_containers_stay_ambiguous(self):
        old = line((0, 0, 0), (40, 0, 0), neighbours=0)
        live = {"A": line((0, 0, 0), (60, 0, 0), 0), "B": line((-10, 0, 0), (50, 0, 0), 0)}
        self.assertEqual(classify_edge_reference(old, live).status, RefStatus.AMBIGUOUS)


class ObserverReplacementTests(unittest.TestCase):
    """BUG-661: a second copy of the observer module (src beside build) replaces the first one, never joins it."""

    def setUp(self):
        import types

        self.added, self.removed = [], []
        fake = types.ModuleType("FoamApp")
        fake.addDocumentObserver = self.added.append
        fake.removeDocumentObserver = self.removed.append
        self._saved = sys.modules.get("FoamApp")
        sys.modules["FoamApp"] = fake

    def tearDown(self):
        if self._saved is None:
            sys.modules.pop("FoamApp", None)
        else:
            sys.modules["FoamApp"] = self._saved

    @staticmethod
    def _copy(name):
        import importlib.util

        path = Path(__file__).resolve().parents[1] / "foamcad" / "drawing" / "observer.py"
        spec = importlib.util.spec_from_file_location("foamcad.drawing.%s" % name, path,
                                                      submodule_search_locations=None)
        module = importlib.util.module_from_spec(spec)
        module.__package__ = "foamcad.drawing"
        spec.loader.exec_module(module)
        return module

    def test_second_copy_removes_the_first_observer_and_registers_itself(self):
        first, second = self._copy("obs_build"), self._copy("obs_src")
        self.assertTrue(first.install())
        self.assertEqual(len(self.added), 1)
        self.assertTrue(first.install())  # idempotent in one copy
        self.assertEqual(len(self.added), 1)
        self.assertTrue(second.install())
        self.assertEqual(len(self.added), 2)
        self.assertEqual(self.removed, [self.added[0]])
        self.assertIs(second.active(), self.added[1])
        self.assertIs(first.active(), self.added[1])

    def test_uninstall_leaves_nothing_registered(self):
        first = self._copy("obs_one")
        first.install()
        first.uninstall()
        self.assertEqual(self.removed, self.added)
        self.assertIsNone(first.active())



# ------------------------------------------------------------------ DR-3/4/5 pure helpers (A9)

from foamcad.drawing import export_ext as E  # noqa: E402
from foamcad.drawing import model as M  # noqa: E402
from foamcad.drawing import model_ext as X  # noqa: E402
from foamcad.drawing import render_ext as R  # noqa: E402


def _length(segments):
    return sum(((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5 for (x0, y0), (x1, y1) in segments)


class CalloutTextTests(unittest.TestCase):
    def test_hole_texts(self):
        self.assertEqual(X.hole_text(10.0, None, True, 1), "\u00d810 THRU")
        self.assertEqual(X.hole_text(10.0, 15.0, False, 4), "4X \u00d810 x 15 DEEP")
        self.assertEqual(X.hole_text(8.0), "\u00d88")

    def test_chamfer_texts(self):
        self.assertEqual(X.chamfer_text(2.0, 2.0), "C2")
        self.assertEqual(X.chamfer_text(2.0, 2.0 * 0.5773502691896257), "2 x 30\u00b0")

    def test_thread_texts(self):
        self.assertEqual(X.thread_text(10.0), "M10")
        self.assertEqual(X.thread_text(10.0, 1.5), "M10x1.5")
        self.assertEqual(X.thread_text(10.0, 1.5, 15.0), "M10x1.5 x 15 DEEP")


class AutoAndSeriesTests(unittest.TestCase):
    def test_auto_pick_takes_the_extreme_vertices_and_one_circle_per_size(self):
        verts = [("a", 0, 0), ("b", 10, 0), ("c", 10, 5), ("d", 0, 5)]
        pick = X.auto_pick(verts, [("c1", 10.0), ("c2", 10.0), ("c3", 4.0)])
        self.assertEqual(pick["horizontal"], ("a", "b"))
        self.assertEqual(pick["vertical"], ("a", "d"))
        self.assertEqual(pick["circles"], [("c1", 10.0), ("c3", 4.0)])

    def test_auto_pick_of_a_single_point_has_no_overall_size(self):
        pick = X.auto_pick([("a", 1, 1)], [])
        self.assertIsNone(pick["horizontal"])
        self.assertIsNone(pick["vertical"])

    def test_series_offsets(self):
        self.assertEqual(X.series_offsets(3, 8.0, "baseline"), [8.0, 16.0, 24.0])
        self.assertEqual(X.series_offsets(3, 8.0, "chain"), [0.0, 0.0, 0.0])


class RenderTests(unittest.TestCase):
    def test_hatch_fills_the_area_at_the_spacing(self):
        square = [(0, 0), (10, 0), (10, 10), (0, 10)]
        total = _length(R.hatch_segments([square], [(45.0, 1.0)]))
        self.assertAlmostEqual(total, 100.0, delta=1.0)  # length ~ area / spacing

    def test_a_nested_loop_is_a_hole(self):
        square = [(0, 0), (10, 0), (10, 10), (0, 10)]
        hole = [(3, 3), (7, 3), (7, 7), (3, 7)]
        total = _length(R.hatch_segments([square, hole], [(45.0, 1.0)]))
        self.assertAlmostEqual(total, 84.0, delta=1.0)

    def test_face_loops_follow_techdraw_face_order(self):
        # BUG-892: Face0 is the biggest wire, then by falling area; zero-area wires are no face.
        outline = [(0, 0), (10, 0), (10, 10), (0, 10)]
        small = [(1, 1), (2, 1), (2, 2), (1, 2)]
        mid = [(3, 3), (7, 3), (7, 7), (3, 7)]
        flat = [(0, 0), (5, 0), (9, 0)]
        self.assertEqual(R.face_loops([small, flat, outline, mid]), [outline, mid, small])

    def test_a_line_is_cut_at_the_text(self):  # BUG-4881
        from foamcad.drawing.text_size import cut, text_mm

        box = (7.0, 5.0, 3.0, 5.0)  # left, right, down, up
        self.assertEqual(cut((20.0, 0.0), box), (13.0, 0.0))
        self.assertEqual(cut((-20.0, 0.0), box), (-15.0, 0.0))
        self.assertEqual(cut((0.0, 20.0), box), (0.0, 17.0))
        self.assertEqual(cut((0.0, -20.0), box), (0.0, -15.0))
        self.assertEqual(cut((2.0, 1.0), box), (2.0, 1.0))  # the arrow is under the text: left as it is
        one, two = (text_mm('<p style="font-size:14pt;">%s</p>' % t) for t in ("abc &amp; d", "abc &amp; d<br/>abc"))
        self.assertAlmostEqual(one[0], two[0])
        self.assertGreater(two[1], 1.8 * one[1])

    def test_a_hatch_follows_its_area(self):  # BUG-4858
        from foamcad.drawing.notes import follow_area

        old = [[60, 30, 7200], [20, 30, 314], [100, 30, 78.5]]
        added = [[60, 30, 7200], [20, 30, 314], [60, 30, 154], [100, 30, 78.5]]
        self.assertEqual(follow_area(old, 2, added), 3)
        self.assertEqual(follow_area(old, 0, [[70, 30, 8400]]), 0)  # the outline stays the outline
        self.assertEqual(follow_area(old, 2, [[60, 30, 7200], [20, 30, 314], [100, 30, 113]]), 2)  # another size
        self.assertEqual(follow_area(old, 2, [[60, 30, 7200], [20, 30, 314], [90, 40, 78.5]]), 2)  # moved
        self.assertIsNone(follow_area(old, 2, [[60, 30, 7200], [20, 30, 314], [60, 30, 154]]))  # gone
        twins = [[60, 30, 7200], [20, 30, 78.5], [100, 30, 78.5]]
        self.assertIsNone(follow_area(twins, 2, twins[:2]))  # its twin was there before: it is not the lost one
        centred = [[60, 30, 7200], [60, 30, 314]]
        self.assertIsNone(follow_area(centred, 1, centred[:1]))  # nor is the outline a hole at its centre

    def test_svg_primitives_flip_y_to_up(self):
        svg = ('<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="50mm" viewBox="0 0 100 50">'
               '<path d="M 0 0 L 10 0" stroke="#000" stroke-width="1" fill="none"/>'
               '<text x="5" y="40" font-size="4">Hi</text></svg>')
        lines, texts, width, height = R.svg_primitives(svg)
        self.assertEqual((width, height), (100.0, 50.0))
        self.assertEqual(len(lines), 1)
        points = lines[0][0]
        self.assertAlmostEqual(points[0][1], 50.0)  # svg y 0 is the top: y up = 50
        self.assertAlmostEqual(points[1][0], 10.0)
        self.assertEqual([t[2] for t in texts], ["Hi"])
        self.assertAlmostEqual(texts[0][1], 10.0)  # svg y 40 -> 50 - 40

    def test_path_polylines_walks_lines(self):
        polys = R.path_polylines("M 0 0 L 10 0 L 10 5 Z")
        self.assertTrue(polys and (10.0, 5.0) in [tuple(float(c) for c in p) for p in polys[0]])


class ExportHelperTests(unittest.TestCase):
    def test_print_scales(self):
        self.assertIsNone(E.parse_print_scale("fit"))
        self.assertAlmostEqual(E.parse_print_scale("1:2"), 0.5)
        self.assertAlmostEqual(E.parse_print_scale("2:1"), 2.0)
        self.assertAlmostEqual(E.parse_print_scale("50%"), 0.5)
        self.assertAlmostEqual(E.parse_print_scale("0.25"), 0.25)
        with self.assertRaises(M.DrawingError):
            E.parse_print_scale("big")

    def test_fit_layout_on_a4_is_limited_by_the_height(self):
        paper, factor, offset = E.print_layout((420.0, 297.0), "A4", None, 5.0)
        self.assertEqual(paper, (297.0, 210.0))
        self.assertAlmostEqual(factor, 200.0 / 297.0, places=6)  # (210 - 2 x 5) / 297
        self.assertAlmostEqual(offset[1], 5.0, places=6)

    def test_sheet_paper_at_1_to_1_keeps_the_sheet(self):
        paper, factor, offset = E.print_layout((420.0, 297.0), "sheet", 1.0, 5.0)
        self.assertEqual((paper, factor, offset), ((420.0, 297.0), 1.0, (0.0, 0.0)))

    def test_a_scale_that_does_not_fit_is_refused_with_the_fit_advice(self):
        with self.assertRaises(M.DrawingError) as raised:
            E.print_layout((420.0, 297.0), "A4", 1.0, 5.0)
        self.assertIn("fit", str(raised.exception))

    def test_converter_commands(self):
        oda = E.converter_command("C:/ODA/ODAFileConverter.exe", "D:/x/a.dxf", "D:/x/a.dwg")
        self.assertEqual(oda[0], "C:/ODA/ODAFileConverter.exe")
        self.assertIn("DWG", oda)
        other = E.converter_command("dxf2dwg", "D:/x/a.dxf", "D:/x/a.dwg")
        self.assertEqual(other[0], "dxf2dwg")
        self.assertTrue(other[-1].endswith("a.dxf"))

    def test_svg_round_trip(self):
        data = E.build_svg(100.0, 50.0, [([(0, 0), (10, 10)], "solid")], [(5.0, 5.0, "Hi", 3.5)], title="T")
        info = E.inspect_svg(data)
        self.assertEqual((info["width_mm"], info["height_mm"]), (100.0, 50.0))
        self.assertEqual(info["polylines"], 1)
        self.assertIn("Hi", info["texts"])


class PanelBuilderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from foamcad.cad.units import Quantity
        from foamcad.facade import param_spec
        from Gui import drawing_panels_ext as P
        cls.P, cls.Q, cls.spec = P, Quantity, param_spec

    def spec_for(self, op):
        for name in dir(self.spec):
            table = getattr(self.spec, name)
            if isinstance(table, dict) and op in table and isinstance(table[op], dict):
                return table[op]
        raise KeyError(op)

    def test_every_row_names_a_real_parameter_and_every_required_one_is_covered(self):
        for key, rows in self.P.ROWS.items():
            spec = self.spec_for(self.P.OPS[key])
            names = {row[0] for row in rows}
            self.assertFalse(names - set(spec), "%s sends unknown %s" % (key, names - set(spec)))
            required = {k for k, p in spec.items() if getattr(p, "required", False)}
            self.assertFalse(required - names, "%s never sends required %s" % (key, required - names))

    def test_every_panel_field_feeds_a_parameter(self):
        for key, rows in self.P.ROWS.items():
            fed = {row[1] for row in rows}
            kinds = X.ANNOTATION_KINDS if key == "annotate" else (None,)
            for kind in kinds:
                for field in self.P.panel_fields(key, kind):
                    self.assertIn(field["name"], fed, "%s/%s field %s feeds nothing" % (key, kind, field["name"]))

    def test_make_needs_solids_and_maps_scale(self):
        values = {"template": "A3_Landscape", "projection": "first", "scale": "1:2", "iso": True, "hidden_lines": False,
                  "name": "D"}
        with self.assertRaises(ValueError):
            self.P.build_params("make", values, [])
        params = self.P.build_params("make", values, ["Plate"])
        self.assertEqual(params["source"], ["Plate"])
        self.assertEqual(params["scale"], 0.5)
        values["scale"] = "auto"
        self.assertNotIn("scale", self.P.build_params("make", values, ["Plate"]))

    def test_annotation_needs_are_named(self):
        base = {"kind": "gdt_frame", "tolerance": "", "characteristic": "flatness"}
        with self.assertRaises(ValueError) as raised:
            self.P.build_params("annotate", base)
        self.assertIn("tolerance", str(raised.exception))
        params = self.P.build_params("annotate", dict(base, tolerance="0.05", datums="A, B", x=self.Q(0, "mm")))
        self.assertEqual(params["datums"], ["A", "B"])
        self.assertNotIn("x", params)

    def test_series_needs_two_points_and_crop_both_coordinates(self):
        with self.assertRaises(ValueError):
            self.P.build_params("series", {"view": "V", "points": "Obj.Vertex1"})
        params = self.P.build_params("series", {"view": "V", "points": "Obj.Vertex1; Obj.Vertex2", "mode": "chain"})
        self.assertEqual(params["points"], ["Obj.Vertex1", "Obj.Vertex2"])
        with self.assertRaises(ValueError):
            self.P.build_params("crop", {"views": "V", "width": 10.0, "height": 5.0, "x": self.Q(5, "mm"),
                                         "y": self.Q(0, "mm")})

    def test_reference_fields_are_pick_fields(self):  # PLAN-021 A5-22: picked on the sheet or in the model
        def field(key, name, kind=None):
            return next(f for f in self.P.panel_fields(key, kind) if f["name"] == name)

        expect = {("auxiliary", "edge", None): (("Edge",), 1), ("callout", "edge", None): (("Edge",), 1),
                  ("resolve", "edge", None): (("Edge",), 1), ("series", "points", None): (("Vertex",), 0),
                  ("delete", "objects", None): (("Body",), 0), ("crop", "views", None): (("Body",), 0),
                  ("annotate", "edge", "note"): (("Edge",), 1), ("annotate", "edge2", "centre_line"): (("Edge",), 1)}
        for (key, name, kind), (kinds, limit) in expect.items():
            got = field(key, name, kind)
            self.assertEqual((got["kind"], got["kinds"], got["limit"]), ("pick", kinds, limit), (key, name))
        # a multi-pick field gives a tuple; a typed list still works
        params = self.P.build_params("series", {"view": "V", "points": ("V.Vertex0", "V.Vertex3"), "mode": "chain"})
        self.assertEqual(params["points"], ["V.Vertex0", "V.Vertex3"])
        self.assertEqual(self.P.build_params("delete", {"objects": ("Dim", "Note")})["objects"], ["Dim", "Note"])
        with self.assertRaises(ValueError):
            self.P.build_params("delete", {"objects": ()})

    def test_file_names_get_their_extension(self):
        params = self.P.build_params("print", {"sheet": "S", "path": "D:/out/plan", "paper": "A4", "scale": "fit"})
        self.assertEqual(params["path"], "D:/out/plan.pdf")

    def test_a_typed_zero_is_sent(self):  # BUG-4795
        for key, name, values in (("print", "margin", {"sheet": "S", "path": "p.pdf"}),
                                  ("broken", "gap", {"base": "V", "start": 30.0, "end": 70.0}),
                                  ("auxiliary", "gap", {"base": "V", "edge": "B.Edge1"})):
            self.assertEqual(self.P.build_params(key, dict(values, **{name: self.Q(0, "mm")}))[name].value, 0.0)
            self.assertNotIn(name, self.P.build_params(key, values))
        resolve = {"dimension": "D", "edge": "B.Edge1"}
        self.assertEqual(self.P.build_params("resolve", dict(resolve, reference=0))["reference"], 0)
        self.assertNotIn("reference", self.P.build_params("resolve", resolve))
        # "0 = ..." on the label keeps its meaning
        self.assertNotIn("spacing", self.P.build_params("series", {"view": "V", "points": "O.Vertex1, O.Vertex2",
                                                                   "spacing": self.Q(0, "mm")}))

    def test_the_hatch_panel_shows_the_hatch(self):  # BUG-4759
        from types import SimpleNamespace  # noqa: PLC0415
        hatch = SimpleNamespace(Source=(None, ["Face2"]), NamePattern="Square", ScalePattern=2.0, PatternRotation=30.0)
        self.assertEqual(self.P.hatch_values(hatch),
                         {"face": "Face2", "pattern": "square", "scale": (2.0, None), "rotation": (30.0, "deg")})
        hatch.Source = (None, ["Face9999"])  # its area is gone
        self.assertEqual(self.P.hatch_values(hatch)["face"], "")
        params = self.P.build_params("hatch", {"action": "edit", "hatch": "H", "face": "", "rotation": self.Q(0, "deg")})
        self.assertNotIn("face", params)
        self.assertEqual(params["rotation"].value, 0.0)

    def test_every_annotation_kind_has_its_button(self):  # BUG-4792
        from Gui import ribbon_spec  # noqa: PLC0415
        text = Path(ribbon_spec.__file__).read_text(encoding="utf-8")
        self.assertEqual(set(self.P.KIND_COMMANDS), set(self.P.X.ANNOTATION_KINDS))
        for command in self.P.KIND_COMMANDS.values():
            self.assertIn('"%s"' % command, text)

    def test_tolerance_entry(self):
        out = self.P.dimension_tolerance({"tol_plus": self.Q(0.1, "mm"), "tol_minus": self.Q(0.05, "mm")})
        self.assertEqual(out["tol_plus"].value, 0.1)
        self.assertEqual(out["tol_minus"].value, 0.05)
        self.assertEqual(self.P.dimension_tolerance({"tol_plus": self.Q(0, "mm"), "tol_minus": self.Q(0, "mm")}), {})
        with self.assertRaises(ValueError):
            self.P.dimension_tolerance({"tol_plus": self.Q(-0.1, "mm")})

    def test_pair_kinds_need_the_second_reference(self):
        with self.assertRaises(ValueError):
            self.P.dimension_extras({"kind": "angle", "edge2": ""})
        self.assertEqual(self.P.dimension_extras({"kind": "angle", "edge2": "O.Edge2", "measure": "true"}),
                         {"edge2": "O.Edge2", "measure": "true"})


class TestW3FPlacementAndNames(unittest.TestCase):
    """PLAN-024 W3-F: names (BUG-2865), sheet X / Y (BUG-2791 / BUG-2792 / BUG-2865), section points (BUG-2793)."""

    def test_typed_position_both_or_neither(self):
        from Gui import drawing_panels as D  # noqa: PLC0415
        self.assertIsNone(D.typed_xy({"x": 0.0, "y": 0.0}))
        self.assertIsNone(D.typed_xy({}))
        self.assertEqual(D.typed_xy({"x": 60.0, "y": 240.0}), (60.0, 240.0))
        with self.assertRaises(ValueError):
            D.typed_xy({"x": 60.0, "y": 0.0})

    def test_detail_params_place_and_name(self):
        from Gui import drawing_panels as D  # noqa: PLC0415
        values = {"at_x": 30.0, "at_y": 20.0, "at_z": 15.0, "radius": 10.0, "magnification": 4.0,
                  "x": 0.0, "y": 0.0, "name": ""}
        params = D.detail_params(values, "View")
        self.assertNotIn("x", params)
        self.assertNotIn("name", params)
        clicked = D.detail_params(dict(values, name=" Hole "), "View", at=(330.0, 80.0))
        self.assertEqual((clicked["x"].value, clicked["y"].value, clicked["name"]), (330.0, 80.0, "Hole"))
        typed = D.detail_params(dict(values, x=60.0, y=240.0), "View")
        self.assertEqual((typed["x"].value, typed["y"].value), (60.0, 240.0))
        with self.assertRaises(ValueError):
            D.detail_params(dict(values, x=60.0), "View")

    def test_names_reach_every_view_and_dimension_operation(self):
        from Gui import drawing_panels as D  # noqa: PLC0415
        base = D.base_params({"direction": "top", "scale": "auto", "name": "Plan", "x": 10.0, "y": 20.0}, "Page",
                             ["Box"])
        self.assertEqual((base["name"], base["x"].value, base["y"].value), ("Plan", 10.0, 20.0))
        self.assertEqual(D.projected_params({"direction": "right", "gap": 0, "name": "Side"}, "View")["name"], "Side")
        self.assertEqual(D.section_params({"axis": "x", "side": "+", "name": "AA"}, "View")["name"], "AA")
        dim = D.dimension_params({"kind": "auto", "name": "D1"}, "View", "View.Edge0")
        self.assertEqual(dim["name"], "D1")
        self.assertNotIn("name", D.projected_params({"direction": "right", "gap": 0, "name": "  "}, "View"))
        bom = D.bom_params({"x": 300.0, "y": 50.0, "name": "Parts"}, "Page", "Asm")
        self.assertEqual((bom["x"].value, bom["name"]), (300.0, "Parts"))

    def test_section_points_written_as_model_xyz(self):
        from Gui import drawing_panels as D  # noqa: PLC0415
        self.assertEqual(D.section_point_text((30.0, 20.00004, 15.0)), "30:20:15")
        params = D.section_params({"axis": "x", "side": "+", "kind": "offset",
                                   "points": "0:20:15, " + D.section_point_text((50.0, 30.0, 15.0))}, "View")
        self.assertEqual([[c.value for c in p] for p in params["points"]], [[0.0, 20.0, 15.0], [50.0, 30.0, 15.0]])
        with self.assertRaises(ValueError):
            D.section_params({"axis": "x", "side": "+", "kind": "offset", "points": "a:b:c, 1:2:3"}, "View")
        for text in ("10.5:0:5, 10.5:30:5", "10,5:0:5; 10,5:30:5"):  # the decimal comma, once semicolons separate
            params = D.section_params({"axis": "x", "side": "+", "kind": "offset", "points": text}, "View")
            self.assertEqual([[c.value for c in p] for p in params["points"]], [[10.5, 0.0, 5.0], [10.5, 30.0, 5.0]])
        with self.assertRaises(ValueError):
            D.section_params({"axis": "x", "side": "+", "kind": "offset", "points": "10,5:0:5, 10,5:30:5"}, "View")

    def test_callout_takes_a_sheet_position_and_a_click_places_it(self):
        from Gui import drawing_panels_ext as E  # noqa: PLC0415
        fields = E.panel_fields("callout")
        names = [f["name"] for f in fields]
        self.assertTrue({"x", "y", "name"} <= set(names))
        self.assertTrue(E.click_places("callout", fields))
        self.assertFalse(next(f for f in fields if f["name"] == "x")["remember"])
        values = {"view": "View", "edge": "View.Edge3", "kind": "hole", "x": 80.0, "y": 240.0}
        params = E.build_params("callout", values)
        self.assertEqual((params["x"].value, params["y"].value), (80.0, 240.0))
        self.assertNotIn("x", E.build_params("callout", dict(values, x=0.0, y=0.0)))
        with self.assertRaises(ValueError):
            E.build_params("callout", dict(values, y=0.0))

    def test_every_annotation_kind_has_a_name(self):
        from Gui import drawing_panels_ext as E  # noqa: PLC0415
        from foamcad.drawing import model_ext as X  # noqa: PLC0415
        for kind in X.ANNOTATION_KINDS:
            names = [f["name"] for f in E.annotate_fields(kind)]
            self.assertEqual(names.count("name"), 1, kind)
            self.assertEqual(names[0], "kind", kind)


if __name__ == "__main__":
    unittest.main()


class OrdinateStyleTests(unittest.TestCase):
    """BUG-892: an ordinate dimension prints with no arrowheads (per-dimension view provider ArrowStyle)."""

    def test_ordinate_dimension_drops_its_arrowheads(self):
        from types import SimpleNamespace  # noqa: PLC0415

        from foamcad.drawing import dims_ext as D  # noqa: PLC0415

        dim = SimpleNamespace(ViewObject=SimpleNamespace(ArrowStyle="Filled arrow"))
        self.assertTrue(D.apply_ordinate_style(dim, "ordinate"))
        self.assertEqual(dim.ViewObject.ArrowStyle, "None")

    def test_other_series_and_headless_dimensions_are_left_alone(self):
        from types import SimpleNamespace  # noqa: PLC0415

        from foamcad.drawing import dims_ext as D  # noqa: PLC0415

        dim = SimpleNamespace(ViewObject=SimpleNamespace(ArrowStyle="Filled arrow"))
        self.assertFalse(D.apply_ordinate_style(dim, "chain"))
        self.assertEqual(dim.ViewObject.ArrowStyle, "Filled arrow")
        self.assertFalse(D.apply_ordinate_style(SimpleNamespace(ViewObject=None), "ordinate"))


class LostReferenceSourceTests(unittest.TestCase):
    """BUG-591: the core formatter prints DANGLING for a dimension whose model geometry is gone."""

    def test_the_core_formatter_uses_has_lost_references(self):
        root = Path(__file__).resolve().parents[3] / "Mod" / "TechDraw" / "App"
        formatter = (root / "DimensionFormatter.cpp").read_text(encoding="utf-8", errors="replace")
        dimension = (root / "DrawViewDimension.cpp").read_text(encoding="utf-8", errors="replace")
        self.assertIn('hasLostReferences()', formatter)
        self.assertIn('return "DANGLING";', formatter)
        self.assertIn("bool DrawViewDimension::hasLostReferences() const", dimension)
        self.assertLess(formatter.index("hasLostReferences()"), formatter.index("getFormattedToleranceValue(Format::FORMATTED)"))


class PrinterTests(unittest.TestCase):
    """BUG-892: DRAWING.PRINT can also print on a real printer, through a hook the GUI registers."""

    def test_no_hook_warns_and_keeps_the_pdf(self):
        from types import SimpleNamespace  # noqa: PLC0415

        ctx = SimpleNamespace(warnings=[])
        saved = E.PRINTER[0]
        E.PRINTER[0] = None
        try:
            self.assertFalse(E.send_to_printer(ctx, {}))
        finally:
            E.PRINTER[0] = saved
        self.assertIn("no printer", ctx.warnings[0])

    def test_the_registered_hook_receives_the_sheet_content(self):
        from types import SimpleNamespace  # noqa: PLC0415

        got = []
        saved = E.PRINTER[0]
        E.PRINTER[0] = got.append
        try:
            self.assertTrue(E.send_to_printer(SimpleNamespace(warnings=[]), {"title": "A"}))
        finally:
            E.PRINTER[0] = saved
        self.assertEqual(got, [{"title": "A"}])

    def test_annotations_are_placed_by_a_sheet_click(self):  # PLAN-021 A5-26
        from Gui import drawing_panels_ext as P  # noqa: PLC0415

        for kind in ("note", "surface_finish", "weld"):
            self.assertTrue(P.click_places("annotate", P.annotate_fields(kind)), kind)
        self.assertFalse(P.click_places("annotate", P.annotate_fields("centre_mark")))  # sits on its circle
        self.assertFalse(P.click_places("crop", P.panel_fields("crop")))                 # a crop centre, not a place
        source = Path(P.__file__).read_text(encoding="utf-8")
        self.assertIn("SheetClicks(", source[source.index("def open_panel"):])

    def test_sheet_points_land_scaled_and_flipped_on_the_paper(self):
        from Gui import drawing_panels_ext as P  # noqa: PLC0415

        size, to_paper = P.printer_plan({"paper_mm": (297.0, 210.0), "factor": 0.5, "offset_mm": (10.0, 20.0)})
        self.assertEqual(size, (297.0, 210.0))
        self.assertEqual(to_paper(0.0, 0.0), (10.0, 190.0))
        self.assertEqual(to_paper(100.0, 40.0), (60.0, 170.0))


class ExportDefaultPathTests(unittest.TestCase):
    """BUG-3001: a drawing export of a document never saved went to the home folder as "drawing.<ext>"."""

    def stem(self, file_name="", label="Bracket", last_folder=""):
        import os
        import types
        from unittest import mock

        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from _module_stubs import patch_modules
        from Gui import drawing_panels

        group = types.SimpleNamespace(GetString=lambda key, default="": last_folder if key == "FileOpenSavePath"
                                      else default)
        app = types.SimpleNamespace(ParamGet=lambda path: group)
        document = types.SimpleNamespace(FileName=file_name, Label=label)
        with patch_modules({"FoamApp": app}), \
                mock.patch.object(drawing_panels, "_documents_folder", lambda: os.path.join("C:\\", "Docs")):
            return drawing_panels.export_stem(document)

    def test_a_saved_document_exports_beside_its_file(self):
        self.assertEqual(self.stem("D:/models/Bracket.foamcad"), "D:/models/Bracket")

    def test_an_unsaved_document_uses_the_last_file_folder_and_its_own_name(self):
        import os
        import tempfile
        folder = tempfile.mkdtemp()
        self.assertEqual(self.stem(last_folder=folder, label="Plate: v2"), os.path.join(folder, "Plate_ v2"))

    def test_with_no_last_folder_it_is_the_documents_folder_never_home(self):
        import os
        got = self.stem(last_folder="Z:/gone/nowhere")
        self.assertEqual(got, os.path.join("C:\\", "Docs", "Bracket"))
        self.assertNotEqual(os.path.dirname(got), os.path.expanduser("~"))
