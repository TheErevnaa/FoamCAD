# SPDX-License-Identifier: LGPL-2.1-or-later
"""DR-1/DR-2/DR-3/DR-5: the pure drawing package (frames, layout, edge references, PDF) under plain CPython."""

import json
import math
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.drawing import model as M  # noqa: E402
from foamcad.drawing import pdf as PDF  # noqa: E402
import types

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins exist while this module runs, not for every module discover runs after it
_STUBS = ModuleStubs({"FoamApp": types.ModuleType("FoamApp"), "FoamGui": types.ModuleType("FoamGui")})
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


BOX = (0, 0, 0, 100, 50, 20)
A3 = (420.0, 297.0)


def close(a, b, tol=1e-9):
    return all(abs(x - y) <= tol for x, y in zip(a, b))


class FrameTests(unittest.TestCase):
    def test_front_frame_is_x_right_z_up(self):
        x, up, d = M.base_frame("front")
        self.assertTrue(close(x, (1, 0, 0)) and close(up, (0, 0, 1)) and close(d, (0, -1, 0)), (x, up, d))

    def test_projected_views_of_front_are_the_stock_base_views(self):
        direction, xdirection = M.BASE_VIEWS["front"]
        for which, stock in (("right", "right"), ("left", "left"), ("top", "top"), ("bottom", "bottom"),
                             ("back", "back")):
            d, x = M.projected_frame(direction, xdirection, which)
            sd, sx = M.BASE_VIEWS[stock]
            self.assertTrue(close(d, sd) and close(x, sx), (which, d, x))

    def test_all_base_frames_are_orthonormal(self):
        for name in M.BASE_VIEWS:
            x, up, d = M.base_frame(name)
            for a, b in ((x, up), (x, d), (up, d)):
                self.assertAlmostEqual(sum(p * q for p, q in zip(a, b)), 0.0, places=9, msg=name)

    def test_skewed_xdirection_refused(self):
        with self.assertRaises(M.DrawingError):
            M.view_frame((0, 0, 1), (0, 0.5, 1))
        with self.assertRaises(M.DrawingError):
            M.base_frame("sideways")


class LayoutTests(unittest.TestCase):
    def test_extents_of_the_box_in_three_views(self):
        self.assertTrue(close(M.projected_extent(BOX, *M.BASE_VIEWS["front"]), (100, 20, 50)))
        self.assertTrue(close(M.projected_extent(BOX, *M.BASE_VIEWS["top"]), (100, 50, 20)))
        self.assertTrue(close(M.projected_extent(BOX, *M.BASE_VIEWS["right"]), (50, 20, 100)))

    def test_iso_extent_is_larger_than_any_edge_projection_axis(self):
        w, h, d = M.projected_extent(BOX, *M.BASE_VIEWS["iso"])
        self.assertGreater(w, 100 * math.sqrt(0.5))
        self.assertGreater(h, 20)

    def test_fit_scale_picks_the_largest_standard_scale_that_fits_a3(self):
        # front 100 x 20, depth 50 -> 150 x 70 at 1:1; 2:1 needs 300 x 140 within 360 x 217
        self.assertEqual(M.fit_scale((100, 20, 50), A3), 2.0)
        # a 1000 mm part: 1:5 needs (1000 + 400) / 5 = 280 wide, 1:2 needs 700
        self.assertEqual(M.fit_scale((1000, 400, 400), A3), 1 / 5)

    def test_scale_text(self):
        self.assertEqual(M.scale_text(1.0), "1:1")
        self.assertEqual(M.scale_text(2.0), "2:1")
        self.assertEqual(M.scale_text(0.5), "1:2")
        self.assertEqual(M.scale_text(1 / 50), "1:50")

    def test_first_angle_puts_right_view_left_and_top_view_below(self):
        right = M.neighbour_offset("first", "right", (100, 20), (50, 20))
        top = M.neighbour_offset("first", "top", (100, 20), (100, 50))
        self.assertLess(right[0], 0)
        self.assertEqual(right[1], 0)
        self.assertLess(top[1], 0)
        self.assertEqual(top[0], 0)

    def test_third_angle_puts_right_view_right_and_top_view_above(self):
        right = M.neighbour_offset("third", "right", (100, 20), (50, 20))
        top = M.neighbour_offset("third", "top", (100, 20), (100, 50))
        self.assertGreater(right[0], 0)
        self.assertGreater(top[1], 0)

    def test_offsets_leave_the_gap_between_views(self):
        dx, _ = M.neighbour_offset("third", "right", (100, 20), (50, 20), gap=10)
        self.assertAlmostEqual(dx, 100 / 2 + 50 / 2 + 10)
        left = M.neighbour_offset("third", "left", (100, 20), (50, 20), gap=10)
        self.assertAlmostEqual(left[0], -dx)

    def test_back_view_is_beyond_the_right_view(self):
        right = M.neighbour_offset("third", "right", (100, 20), (50, 20), gap=10)
        back = M.neighbour_offset("third", "back", (100, 20), (100, 20), gap=10)
        self.assertGreater(back[0], right[0])

    def test_default_base_position_centres_the_arrangement(self):
        for projection in M.PROJECTIONS:
            base, depth = (200.0, 40.0), 100.0
            cx, cy = M.default_base_position(projection, base, depth, A3, gap=20)
            right = M.neighbour_offset(projection, "right", base, (depth, 40.0), gap=20)
            top = M.neighbour_offset(projection, "top", base, (200.0, depth), gap=20)
            xs = [cx - base[0] / 2, cx + base[0] / 2, cx + right[0] - depth / 2, cx + right[0] + depth / 2]
            ys = [cy - base[1] / 2, cy + base[1] / 2, cy + top[1] - depth / 2, cy + top[1] + depth / 2]
            self.assertAlmostEqual((min(xs) + max(xs)) / 2, A3[0] / 2, places=6, msg=projection)
            self.assertAlmostEqual((min(ys) + max(ys)) / 2, A3[1] / 2, places=6, msg=projection)

    def test_projection_must_be_first_or_third(self):
        with self.assertRaises(M.DrawingError):
            M.neighbour_offset("second", "right", (1, 1), (1, 1))


class DimensionTests(unittest.TestCase):
    def test_edge_reference_syntax(self):
        self.assertEqual(M.parse_edge("Body.Edge10"), ("Body", "Edge10", 10))
        for bad in ("Body", "Body.Face1", "Body.Edge0", "Edge3", "", None, "Body.Edge", "a b.Edge1"):
            with self.assertRaises(M.DrawingError, msg=repr(bad)):
                M.parse_edge(bad)

    def test_auto_kind_follows_the_curve(self):
        self.assertEqual(M.kind_for("Line"), "length")
        self.assertEqual(M.kind_for("Circle"), "diameter")
        self.assertEqual(M.kind_for("Circle", "radius"), "radius")
        self.assertEqual(M.kind_for("Line", "length"), "length")
        for kind in ("horizontal", "vertical", "distance", "angle"):  # BUG-593
            self.assertIn(kind, M.DIMENSION_KINDS)

    def test_kind_mismatches_say_what_to_pick(self):
        with self.assertRaisesRegex(M.DrawingError, "circular edge"):
            M.kind_for("Line", "diameter")
        with self.assertRaisesRegex(M.DrawingError, "straight edge"):
            M.kind_for("Circle", "length")
        with self.assertRaisesRegex(M.DrawingError, "unknown dimension kind"):
            M.kind_for("Line", "bogus")

    def test_every_kind_has_a_techdraw_type(self):
        for kind in M.DIMENSION_KINDS:
            if kind != "auto":
                self.assertIn(kind, M.DIMENSION_TYPES)

    def test_signature_matches_only_the_same_edge(self):
        sig = M.edge_signature("Circle", (50, 25, 20), 31.4159265, 5.0)
        self.assertTrue(M.signature_matches(sig, "Circle", (50, 25, 20), 31.4159265, 5.0))
        self.assertFalse(M.signature_matches(sig, "Circle", (50, 25, 20.001), 31.4159265, 5.0))
        self.assertFalse(M.signature_matches(sig, "Circle", (50, 25, 20), 31.4159265, 5.5))
        self.assertFalse(M.signature_matches(sig, "Line", (50, 25, 20), 31.4159265))
        self.assertFalse(M.signature_matches("not json", "Line", (0, 0, 0), 1.0))
        self.assertEqual(json.loads(sig)["geom"], "Circle")


class PdfTests(unittest.TestCase):
    def build(self, **kw):
        lines = [([(10, 10), (410, 10), (410, 287), (10, 287), (10, 10)], "solid"),
                 ([(50, 50), (150, 50)], "hidden")]
        texts = [(60, 60, "100.00 mm", 3.5), (80, 80, "⌀10.00 mm", 3.5), (90, 90, "paren ( ) \\ test", 3.5)]
        return PDF.build_pdf(420, 297, lines, texts, **kw)

    def test_header_page_count_and_media_box(self):
        info = PDF.inspect_pdf(self.build())
        self.assertEqual(info["header"], "%PDF-1.4")
        self.assertTrue(info["eof"] and info["startxref_ok"])
        self.assertEqual(info["page_count"], 1)
        self.assertEqual(info["pages_declared"], 1)
        box = info["media_boxes"][0]
        self.assertAlmostEqual(box[2], 420 * 72 / 25.4, places=2)
        self.assertAlmostEqual(box[3], 297 * 72 / 25.4, places=2)

    def test_xref_offsets_point_at_objects(self):
        data = self.build()
        start = int(re.search(rb"startxref\s+(\d+)", data).group(1))
        table = data[start:].split(b"\n")
        count = int(table[1].split()[1])
        for number in range(1, count):
            offset = int(table[2 + number][:10])
            self.assertTrue(data[offset:].startswith(b"%d 0 obj" % number), number)

    def test_stream_length_is_exact(self):
        data = self.build()
        length = int(re.search(rb"/Length (\d+)", data).group(1))
        body = data.split(b"stream\n", 1)[1].split(b"endstream", 1)[0]
        self.assertEqual(length, len(body))

    def test_text_and_lines_reach_the_content_stream(self):
        data = self.build()
        self.assertIn(b"(100.00 mm) Tj", data)
        self.assertIn(b"\\(", data)  # parentheses escaped
        self.assertIn(b"[2 1.2] 0 d", data)  # the hidden-line dash
        self.assertGreaterEqual(data.count(b" l\n"), 5)

    def test_empty_sheet_is_still_one_valid_page(self):
        info = PDF.inspect_pdf(PDF.build_pdf(297, 210))
        self.assertEqual((info["page_count"], info["pages_declared"]), (1, 1))

    def test_object_streams_report_unknown_page_count(self):
        data = b"%PDF-1.5\n1 0 obj\n<< /Type /ObjStm /N 1 >>\nendobj\nstartxref\n9\n%%EOF\n"
        info = PDF.inspect_pdf(data)
        self.assertTrue(info["compressed_objects"])
        self.assertIsNone(info["page_count"])

    def test_not_a_pdf(self):
        info = PDF.inspect_pdf(b"hello")
        self.assertNotEqual(info["header"][:4], "%PDF")
        self.assertEqual(info["page_count"], 0)

    def test_reads_a_file_path(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "x.pdf"
            path.write_bytes(self.build())
            self.assertEqual(PDF.inspect_pdf(str(path))["page_count"], 1)


class RegistrationTests(unittest.TestCase):
    def test_handler_table_covers_the_drawing_ops(self):
        from foamcad.drawing import DRAWING_HANDLERS
        self.assertEqual(sorted(DRAWING_HANDLERS), [
            "DRAWING.ANNOTATE", "DRAWING.BALLOON", "DRAWING.BALLOON.AUTO", "DRAWING.BOM", "DRAWING.DELETE",
            "DRAWING.DIMENSION",
            "DRAWING.DIMENSION.AUTO", "DRAWING.DIMENSION.CALLOUT", "DRAWING.DIMENSION.IMPORT",
            "DRAWING.DIMENSION.RESOLVE", "DRAWING.DIMENSION.SERIES", "DRAWING.EXPORT.DWG", "DRAWING.EXPORT.DXF",
            "DRAWING.EXPORT.PDF", "DRAWING.EXPORT.SVG", "DRAWING.HATCH", "DRAWING.MAKE", "DRAWING.NEW_SHEET",
            "DRAWING.PRINT", "DRAWING.REFRESH", "DRAWING.SHEET.RENAME", "DRAWING.TITLEBLOCK.SET",
            "DRAWING.VIEW.AUXILIARY",
            "DRAWING.VIEW.BASE", "DRAWING.VIEW.BROKEN", "DRAWING.VIEW.CROP", "DRAWING.VIEW.DETAIL",
            "DRAWING.VIEW.PROJECTED", "DRAWING.VIEW.SECTION"])

    def test_templates_are_stock_files(self):
        for choice, rel in M.TEMPLATES.items():
            self.assertTrue(rel.endswith(".svg") and rel.split("/")[0] in ("ISO", "ASME"), choice)
        self.assertIn(M.DEFAULT_TEMPLATE, M.TEMPLATES)


class PanelParamTests(unittest.TestCase):
    """The Gui panels build facade parameters from plain values (no Qt)."""

    def setUp(self):
        from Gui import drawing_panels  # noqa: PLC0415
        self.P = drawing_panels

    def test_a_removed_sheet_finds_its_tab(self):  # M7 D-B047-3
        from types import SimpleNamespace as N  # noqa: PLC0415

        def page(name, doc):
            return N(Name=name, Document=N(Name=doc))

        def sub(name):
            return N(widget=lambda: N(objectName=lambda: name))

        class Model:
            def getPage(self):
                raise AttributeError("a 3D view")

        drawing = page("Drawing", "Housing")
        windows = [Model(), N(getPage=lambda: page("Drawing", "Other")), N(getPage=lambda: page("Drawing", "Housing"))]
        subs = [sub(""), sub("Drawing"), sub("Drawing")]
        self.assertEqual(self.P.sheet_windows_of(drawing, windows, subs), [subs[2]])
        self.assertEqual(self.P.sheet_windows_of(page("Drawing001", "Housing"), windows, subs), [])

    def test_sheet_params(self):
        self.assertEqual(self.P.sheet_params({"template": "A3_Landscape", "projection": "first", "name": " "}),
                         {"template": "A3_Landscape", "projection": "first"})
        self.assertEqual(self.P.sheet_params({"template": "A4_Landscape", "projection": "third", "name": "Plate"})["name"],
                         "Plate")

    def test_sheet_forms_default_to_the_title_block(self):  # PLAN-021 A5-29, M7 D-B047-1
        from foamcad.drawing import model as M  # noqa: PLC0415
        from Gui import drawing_panels_ext as E  # noqa: PLC0415

        self.assertEqual(self.P.sheet_default("template"), "A3_Landscape_titleblock")
        self.assertIn("A3_Landscape_titleblock", M.TEMPLATES)
        self.assertEqual(self.P.sheet_default("projection"), M.BY_TEMPLATE)
        self.assertEqual(self.P.sheet_params({"template": "ANSI_B_Landscape", "projection": M.BY_TEMPLATE}),
                         {"template": "ANSI_B_Landscape"})      # the operation picks third angle for ASME
        # M7 D-B047-1: a sheet made does not change the default (the options memory recalls it; Reset restores)
        self.assertEqual(self.P.sheet_default("template"), "A3_Landscape_titleblock")
        make = {f["name"]: f for f in E.panel_fields("make")}
        self.assertEqual(make["template"]["default"], "A3_Landscape_titleblock")
        self.assertEqual(make["projection"]["default"], M.BY_TEMPLATE)
        self.assertTrue(make["template"].get("remember", True) and make["projection"].get("remember", True))
        params = E.build_params("make", {"template": "A4_Landscape", "projection": M.BY_TEMPLATE, "scale": "auto",
                                         "iso": True, "hidden_lines": False, "name": "D"}, ("Box",))
        self.assertNotIn("projection", params)
        # BUG-2990: the form's first offer is the operation's own default (one default, the title-block sheet)
        self.assertEqual(self.P.sheet_default("template"), M.DEFAULT_TEMPLATE)
        self.assertEqual(M.DEFAULT_TEMPLATE, "A3_Landscape_titleblock")

    def test_title_block_form_types_only_unlinked_changed_fields(self):  # PLAN-021 A5-30
        from foamcad.drawing import titleblock as TB  # noqa: PLC0415

        editable = {"drawing_number": "DN", "drawn_by": "", "sheet_number": "1/1"}
        self.assertEqual(self.P.title_block_rows(editable),
                         [("drawing_number", "DN", "part_number"), ("drawn_by", "", None), ("sheet_number", "1/1", None)])
        values = {"drawing_number": "P-9", "drawn_by": "KJ", "sheet_number": "1/1"}
        self.assertEqual(self.P.title_block_params("Page", values, editable),
                         {"sheet": "Page", "fields": {"drawn_by": "KJ"}})   # linked and unchanged ones are not sent
        with self.assertRaises(ValueError):
            self.P.title_block_params("Page", dict(editable), editable)
        self.assertEqual(TB.typed_fields(editable, {"drawn_by": "KJ", "nope": "x"}),
                         ({"drawing_number": "DN", "drawn_by": "KJ", "sheet_number": "1/1"}, ["drawn_by"], ["nope"]))

    def test_measure_drawing_group_is_one_make_drawing_entry(self):  # PLAN-021 A5-31
        from Gui import ribbon_spec  # noqa: PLC0415

        tabs = {tab.label: tab for tab in ribbon_spec.RIBBON_SPEC}
        group = next(g for g in tabs["Measure"].groups if g.label == "Drawing")
        self.assertEqual([b.action for b in group.buttons], ["FoamCAD_DrawingMake"])
        drawing = [b.action for g in tabs["Drawing"].groups for b in g.buttons]
        for action in ("FoamCAD_DrawingMake", "FoamCAD_DrawingNewSheet", "FoamCAD_DrawingBaseView",
                       "FoamCAD_DrawingBalloon", "FoamCAD_DrawingExportDxf", "FoamCAD_DrawingTitleBlock"):
            self.assertIn(action, drawing)

    def test_select_ribbon_tab_raises_the_named_tab_by_its_english_label(self):
        # BUG-892: New Drawing Sheet raises the Drawing tab, whatever language the tab text is in.
        class Bar:
            def __init__(self, data):
                self.data = data

            def tabData(self, index):  # noqa: N802
                return self.data[index]

        class Tabs:
            def __init__(self, labels):
                self.labels, self.index, self.shown = labels, 0, set()

            def tabBar(self):  # noqa: N802
                return Bar(self.labels)

            def tabText(self, index):  # noqa: N802
                return "x%d" % index

            def count(self):
                return len(self.labels)

            def currentIndex(self):  # noqa: N802
                return self.index

            def setCurrentIndex(self, index):  # noqa: N802
                self.index = index

            def setTabVisible(self, index, visible):  # noqa: N802
                self.shown.add(index)

        tabs = Tabs(["Design", "Sketch", "Drawing", "BIM"])
        self.assertTrue(self.P.select_ribbon_tab(tabs, "Drawing"))
        self.assertEqual((tabs.index, 2 in tabs.shown), (2, True))
        self.assertFalse(self.P.select_ribbon_tab(tabs, "Nope"))
        self.assertEqual(tabs.index, 2)
        self.assertFalse(self.P.select_ribbon_tab(None, "Drawing"))

    def test_base_params_scale_auto_is_absent(self):
        params = self.P.base_params({"direction": "front", "scale": "auto"}, "Drawing", ["Plate"])
        self.assertNotIn("scale", params)
        self.assertEqual(params["source"], ["Plate"])
        params = self.P.base_params({"direction": "top", "scale": 0.5, "hidden_lines": True}, "Drawing", ["Plate"])
        self.assertEqual((params["scale"], params["hidden_lines"]), (0.5, True))

    def test_export_paths_have_a_save_dialog(self):  # PLAN-021 A5-24
        self.assertEqual(self.P.save_filter(".pdf"), "PDF (*.pdf)")
        self.assertEqual(self.P.save_filter(".dwg"), "DWG (*.dwg)")
        import inspect
        for name in ("open_export_pdf", "open_export_dxf"):
            self.assertIn("save_header(", inspect.getsource(getattr(self.P, name)))
        from Gui import drawing_panels_ext as X
        self.assertIn("save_header(", inspect.getsource(X.open_panel))

    def test_views_dimensions_and_bim_elements_edit_after_creation(self):  # PLAN-021 A5-27 / A5-35
        types = {"X": "App::PropertyDistance", "Y": "App::PropertyDistance", "Rotation": "App::PropertyAngle",
                 "Scale": "App::PropertyFloatConstraint", "Label": "App::PropertyString"}
        self.assertEqual(self.P.editable_properties(types, self.P.DRAWING_EDIT),
                         [("X", "length"), ("Y", "length"), ("Rotation", "angle"), ("Scale", "number")])
        wall = {"Length": "App::PropertyLength", "Width": "App::PropertyLength", "Height": "App::PropertyLength",
                "Align": "App::PropertyEnumeration"}
        self.assertEqual(self.P.editable_properties(wall, self.P.BIM_EDIT),
                         [("Length", "length"), ("Width", "length"), ("Height", "length")])
        self.assertTrue(self.P.drawing_editable("TechDraw::DrawViewPart"))
        self.assertTrue(self.P.drawing_editable("TechDraw::DrawViewDimension"))
        self.assertFalse(self.P.drawing_editable("TechDraw::DrawPage"))
        self.assertFalse(self.P.drawing_editable("TechDraw::DrawProjGroupItem"))  # the group places its items
        gui = Path(self.P.__file__).parent
        for name in ("commands_drawing.py", "commands_bim_ops.py"):  # the editors register when the commands load
            self.assertIn("register_edits()", (gui / name).read_text(encoding="utf-8"))

    def test_balloon_and_bom_are_placed_by_a_click(self):  # PLAN-021 A5-25
        params = self.P.balloon_params({"part": " Bolt ", "item": 0}, "BOM", "View", at=(150.0, 90.5))
        self.assertEqual((params["part"], float(params["x"].value), float(params["y"].value)), ("Bolt", 150.0, 90.5))
        self.assertNotIn("x", self.P.balloon_params({"part": "Bolt"}, "BOM", "View"))   # Done: beside the part
        params = self.P.bom_params({}, "Sheet", "Assembly", at=(20.0, 30.0))
        self.assertEqual((float(params["x"].value), float(params["y"].value)), (20.0, 30.0))
        self.assertNotIn("x", self.P.bom_params({}, "Sheet", "Assembly"))                # Done: bottom right
        self.assertEqual(self.P.picked_part(["Assembly", "Bolt"], {"Bolt", "Nut"}), "Bolt")
        self.assertEqual(self.P.picked_part(["Assembly"], {"Bolt"}), "")
        self.assertEqual(self.P.auto_balloon_params({"view": "View", "bom": "BOM", "part": "x"}),
                         ("DRAWING.BALLOON.AUTO", {"view": "View", "bom": "BOM"}))
        import inspect
        self.assertIn("auto_balloon_header(", inspect.getsource(self.P.open_balloon))
        for name in ("open_balloon", "open_bom"):
            self.assertIn("_clicked_panel(", inspect.getsource(getattr(self.P, name)))
        self.assertIn("SheetClicks(", inspect.getsource(self.P._clicked_panel))

    def test_base_params_click_places_the_view(self):  # PLAN-021 A5-21: a sheet click is the view centre
        params = self.P.base_params({"direction": "front"}, "Drawing", ["Plate"], at=(120.5, 80.0))
        self.assertEqual((params["x"].value, params["y"].value), (120.5, 80.0))
        self.assertEqual(str(params["x"].unit), "mm")
        self.assertNotIn("x", self.P.base_params({"direction": "front"}, "Drawing", ["Plate"]))

    def test_missing_inputs_are_refused_in_words(self):
        with self.assertRaises(ValueError):
            self.P.base_params({"direction": "front"}, "", ["Plate"])
        with self.assertRaises(ValueError):
            self.P.base_params({"direction": "front"}, "Drawing", [])
        with self.assertRaises(ValueError):
            self.P.dimension_params({"kind": "auto"}, "View", "  ")
        with self.assertRaises(ValueError):
            self.P.pdf_params({"path": ""}, "Drawing")

    def test_scale_text_round_trip(self):
        self.assertEqual(self.P.scale_value("1:2"), 0.5)
        self.assertEqual(self.P.scale_value("2:1"), 2.0)
        self.assertEqual(self.P.scale_value("auto"), "auto")
        for text in self.P.scale_choices()[1:]:
            self.assertEqual(M.scale_text(self.P.scale_value(text)), text)

    def test_pdf_params_add_extension(self):
        self.assertEqual(self.P.pdf_params({"path": "out", "overwrite": True}, "D"),
                         {"sheet": "D", "path": "out.pdf", "overwrite": True})

    def test_projected_gap(self):  # BUG-4795: a typed 0 is a gap of 0, not the default gap
        self.assertEqual(self.P.projected_params({"direction": "right", "gap": 0}, "V")["gap"].value, 0.0)
        self.assertNotIn("gap", self.P.projected_params({"direction": "right"}, "V"))
        gap = self.P.projected_params({"direction": "top", "gap": 30}, "V")["gap"]
        self.assertEqual((gap.value, gap.unit), (30.0, "mm"))



class AutoBalloonTests(unittest.TestCase):
    """PLAN-021 A5-25: DRAWING.BALLOON.AUTO, one balloon per BOM part drawn in a view, in one revision."""

    def test_declared_with_only_what_the_form_offers(self):
        from foamcad.facade.param_spec import SPEC
        self.assertEqual(sorted(SPEC["DRAWING.BALLOON.AUTO"]), ["bom", "view"])
        self.assertTrue(SPEC["DRAWING.BALLOON.AUTO"]["view"].required)
        self.assertFalse(SPEC["DRAWING.BALLOON.AUTO"]["bom"].required)
        matrix = (Path(__file__).resolve().parents[1] / "Resources" / "capability-assurance-matrix.csv").read_text(
            encoding="utf-8")
        self.assertTrue(any(line.startswith("DRAWING.BALLOON.AUTO,") for line in matrix.splitlines()))

    def test_parts_to_balloon(self):
        from foamcad.drawing import bom as BOM
        rows = [{"item": 1, "source_object": "Base"}, {"item": 2, "source_object": "Pin"},
                {"item": 3, "source_object": "Nut"}]
        # Nut is not drawn in the view, Base already has a balloon there
        self.assertEqual([r["item"] for r in BOM.auto_balloon_rows(rows, {"Base", "Pin"}, {"Base"})], [2])
        self.assertEqual(BOM.auto_balloon_rows(rows, set(), set()), [])

    def test_bom_of_a_view(self):
        from foamcad.drawing import bom as BOM
        tables = [("BOM", "Asm", "Sheet"), ("BOM001", "Asm", "Sheet2"), ("BOM002", "Other", "Sheet")]
        self.assertEqual(BOM.bom_for_view("Asm", "Sheet", tables), "BOM")      # same assembly, same sheet first
        self.assertEqual(BOM.bom_for_view("Asm", "Sheet3", tables), "BOM")     # else the first for the assembly
        self.assertIsNone(BOM.bom_for_view("", "Sheet", tables))               # a view of no assembly: none
        self.assertIsNone(BOM.bom_for_view("Lone", "Sheet", tables))


class ViewScaleEditTests(unittest.TestCase):
    """PLAN-021 A5-27: CAD.FEATURE.SET edits a float-constraint property (a view's Scale) and refuses a clamp."""

    def test_feature_set_edits_a_float_constraint_and_refuses_a_clamp(self):
        import types
        from types import SimpleNamespace
        from unittest import mock
        from foamcad.cad import features
        from foamcad.cad.handlers import GeometryError

        class View:
            Name = "View"
            TypeId = "TechDraw::DrawViewPart"
            PropertiesList = ["Scale"]
            ExpressionEngine = []
            InListRecursive = []
            Scale = 1.0

            def getTypeIdOfProperty(self, _prop):
                return "App::PropertyFloatConstraint"

            def __setattr__(self, name, value):  # TechDraw's Scale constraint: at least 1e-7
                object.__setattr__(self, name, max(1e-7, float(value)))

        view = View()

        def run(value):
            ctx = SimpleNamespace(command=SimpleNamespace(params={"object": "View", "property": "Scale",
                                                                  "value": value}))
            with mock.patch.object(features, "_object", return_value=view),                     mock.patch.object(features, "_recompute"), mock.patch.object(features, "_record"):
                features.feature_set(ctx)

        run(0.5)
        self.assertEqual(view.Scale, 0.5)
        with self.assertRaisesRegex(GeometryError, "clamp"):
            run(-2.0)
        from Gui import drawing_panels as P
        self.assertIn("Scale", P.DRAWING_EDIT)
        self.assertEqual(P.editable_properties({"Scale": "App::PropertyFloatConstraint"}, P.DRAWING_EDIT),
                         [("Scale", "number")])


class OneSidedToleranceTests(unittest.TestCase):  # PLAN-024 BUG-2800
    def test_one_side_given_the_other_is_zero(self):
        from foamcad.drawing import handlers as HD
        from foamcad.facade import Quantity

        class Dim:
            PropertiesList = []
            EqualTolerance = False
            OverTolerance = UnderTolerance = 0.0

            def addProperty(self, _t, name, *_a):
                self.PropertiesList.append(name)
                setattr(self, name, "")

        for params, want in (({"tol_plus": Quantity(0.1, "mm")}, (0.1, 0.0, False)),
                             ({"tol_minus": Quantity(0.2, "mm")}, (0.0, -0.2, False)),
                             ({"tol_plus": Quantity(0.1, "mm"), "tol_minus": Quantity(0.1, "mm")}, (0.1, -0.1, True))):
            ctx = types.SimpleNamespace(command=types.SimpleNamespace(command_id="DRAWING.DIMENSION", params=params))
            dim = Dim()
            dim.PropertiesList = []
            got = HD._apply_tolerance(ctx, dim)
            self.assertEqual(tuple(round(v, 9) if not isinstance(v, bool) else v for v in got), want, params)
            self.assertAlmostEqual(dim.OverTolerance, want[0])


class BrokenSketchTests(unittest.TestCase):  # PLAN-024 BUG-2803
    def test_the_break_is_two_parallel_cut_lines_in_the_view_plane(self):
        from foamcad.drawing import model_ext as X
        box = (0.0, 0.0, 0.0, 10.0, 10.0, 20.0)                   # front view: 10 wide (x), 20 tall (z)
        origin, along, across, cuts = X.break_sketch(box, (0, -1, 0), (1, 0, 0), "horizontal", 3.0, 7.0)
        self.assertEqual(origin, (5.0, 5.0, 10.0))
        self.assertEqual((tuple(along), tuple(across)), ((1.0, 0.0, 0.0), (0.0, 0.0, 1.0)))
        self.assertEqual([round(c[0], 9) for c in cuts], [-2.0, 2.0])  # 3 and 7 mm from the left edge
        self.assertTrue(all(c[1] == -11.0 and c[2] == 11.0 for c in cuts), cuts)  # a little taller than the part
        origin, along, across, cuts = X.break_sketch(box, (0, -1, 0), (1, 0, 0), "vertical", 4.0, 12.0)
        self.assertEqual((tuple(along), tuple(across)), ((0.0, 0.0, 1.0), (-1.0, 0.0, 0.0)))
        self.assertEqual([round(c[0], 9) for c in cuts], [-6.0, 2.0])
        self.assertTrue(all(c[1] == -5.5 for c in cuts), cuts)


class AnnotateTargetTests(unittest.TestCase):  # PLAN-024 BUG-2802 / BUG-2989
    def test_view_and_sheet_follow_the_selection(self):
        from Gui import drawing_panels_ext as E  # noqa: PLC0415

        pages = {"VB": "Sheet", "VC": "Sheet2"}.get
        T = E.selection_targets
        self.assertEqual(T(["Sheet"], ["VB", "VC"], ["Sheet", "Sheet2"], pages), {"view": "", "sheet": "Sheet"})
        self.assertEqual(T(["Sheet"], ["VB"], ["Sheet"], pages), {"view": "", "sheet": "Sheet"})  # a note on the sheet
        self.assertEqual(T(["VC"], ["VB", "VC"], ["Sheet", "Sheet2"], pages), {"view": "VC", "sheet": "Sheet2"})
        self.assertEqual(T(["VB.Edge3"], ["VB", "VC"], ["Sheet", "Sheet2"], pages), {"view": "VB", "sheet": "Sheet"})
        self.assertEqual(T([], ["VB"], ["Sheet"], pages), {"view": "VB", "sheet": "Sheet"})  # the only view
        self.assertEqual(T([], ["VB", "VC"], ["Sheet", "Sheet2"], pages), {"view": "", "sheet": ""})

    def test_annotate_fields_default_from_the_selection(self):
        from Gui import drawing_panels_ext as E  # noqa: PLC0415

        fields = {f["name"]: f for f in E.annotate_fields("note")}
        self.assertEqual((fields["view"]["default"], fields["sheet"]["default"]), ("@view+none", "@sheet+none"))
        for kind in ("weld", "datum", "cosmetic_thread"):
            self.assertEqual({f["name"]: f for f in E.annotate_fields(kind)}["view"]["default"], "@view+none")


if __name__ == "__main__":
    unittest.main()
