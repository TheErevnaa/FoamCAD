# SPDX-License-Identifier: LGPL-2.1-or-later
"""P2.1 / IO-1 / CR-15: DXF reader, unit handling, cleanup and region classification (pure, no FoamCAD)."""

import math
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import dxf_corpus as C  # noqa: E402
from foamcad.cad import dxf_import as D  # noqa: E402
from foamcad.cad import dxf_parse as P  # noqa: E402


def _binary_kind(code):
    """Value type of a group code in binary DXF (Autodesk DXF reference, 'Binary DXF files')."""
    for lo, hi, kind in ((0, 9, "s"), (10, 59, "d"), (60, 79, "h"), (90, 99, "i"), (100, 102, "s"), (105, 105, "s"),
                         (110, 149, "d"), (160, 169, "q"), (170, 179, "h"), (210, 239, "d"), (270, 289, "h"),
                         (290, 299, "b"), (300, 309, "s"), (310, 319, "x"), (320, 369, "s"), (370, 389, "h"),
                         (390, 399, "s"), (400, 409, "h"), (410, 419, "s"), (420, 429, "i"), (430, 439, "s"),
                         (440, 459, "i"), (460, 469, "d"), (470, 481, "s"), (999, 1009, "s"), (1010, 1059, "d"),
                         (1060, 1070, "h"), (1071, 1071, "i")):
        if lo <= code <= hi:
            return kind
    return "s"


def to_binary_dxf(text, wide=True):
    """Independent binary writer for the tests: the ASCII tag stream re-encoded as a binary DXF."""
    import struct
    out = bytearray(b"AutoCAD Binary DXF\r\n\x1a\x00")
    lines = text.replace("\r\n", "\n").split("\n")
    for i in range(0, len(lines) - 1, 2):
        code, value = int(lines[i].strip()), lines[i + 1].strip()
        out += struct.pack("<H", code) if wide else (bytes([code]) if code < 255 else b"\xff" + struct.pack("<H", code))
        kind = _binary_kind(code)
        if kind == "s":
            out += value.encode("utf-8") + b"\x00"
        elif kind == "d":
            out += struct.pack("<d", float(value))
        elif kind == "h":
            out += struct.pack("<h", int(float(value)))
        elif kind == "i":
            out += struct.pack("<i", int(float(value)))
        elif kind == "q":
            out += struct.pack("<q", int(float(value)))
        elif kind == "b":
            out += bytes([int(float(value))])
        else:
            raw = bytes.fromhex(value)
            out += bytes([len(raw)]) + raw
    return bytes(out)


def plan(name, **opts):
    text, expect = C.CASES[name]()
    drawing = P.parse_dxf(text)
    return D.plan_import(drawing, **opts), drawing, expect


def bbox(prims):
    xs, ys = [], []
    for prim in prims:
        for x, y in D.sample(prim, 64):
            xs.append(x)
            ys.append(y)
    return min(xs), min(ys), max(xs), max(ys)


def polygon_area(points):
    return 0.5 * sum(points[i][0] * points[(i + 1) % len(points)][1] - points[(i + 1) % len(points)][0] * points[i][1]
                     for i in range(len(points)))


class ParseTests(unittest.TestCase):
    def test_version_units_layers(self):
        drawing = P.parse_dxf(C.CASES["layers"]()[0])
        self.assertEqual(drawing.version, "AC1027")
        self.assertEqual(drawing.insunits, 4)
        self.assertEqual(drawing.layers, {"OUTLINE": 4, "HOLES": 1})
        self.assertEqual(drawing.unsupported, {"TEXT": 1})

    def test_binary_dxf_reads_like_the_ascii_file(self):
        """BUG-470: a binary DXF (R13+ 16-bit codes, and R12 8-bit codes) parses to the same drawing."""
        for name in ("layers", "bulges", "unsupported"):
            text = C.CASES[name]()[0]
            ascii_drawing = P.parse_dxf(text)
            for wide in (True, False):
                drawing = P.parse_dxf(to_binary_dxf(text, wide))
                self.assertEqual(drawing.version, ascii_drawing.version, name)
                self.assertEqual(drawing.insunits, ascii_drawing.insunits, name)
                self.assertEqual(drawing.unsupported, ascii_drawing.unsupported, name)
                self.assertEqual(drawing.layers, ascii_drawing.layers, name)
                self.assertEqual(len(drawing.prims), len(ascii_drawing.prims), name)
                for got, want in zip(drawing.prims, ascii_drawing.prims):
                    self.assertEqual(repr(got), repr(want), name)

    def test_truncated_binary_dxf_refused_with_advice(self):
        data = to_binary_dxf(C.CASES["layers"]()[0], True)
        with self.assertRaises(P.DxfError) as caught:
            P.parse_dxf(data[:len(data) // 2 + 3])
        self.assertIn("binary DXF", str(caught.exception))
        with self.assertRaises(P.DxfError):
            P.parse_dxf(b"AutoCAD Binary DXF\r\n\x1a\x00" + b"\x00" * 20)

    def test_dwg_refused_with_converter_message(self):
        with self.assertRaises(P.DwgError) as caught:
            P.parse_dxf(b"AC1027\x00\x00\x00\x00\x00\x00" + b"\x00" * 40)
        self.assertIn("converter", str(caught.exception).lower())

    def test_garbage_refused(self):
        with self.assertRaises(P.DxfError):
            P.parse_dxf("this is not a dxf file\n")

    def test_unsupported_entities_counted_never_dropped(self):
        drawing, expect = P.parse_dxf(C.CASES["unsupported"]()[0]), C.CASES["unsupported"]()[1]
        self.assertEqual(drawing.unsupported, expect["unsupported"])
        self.assertEqual(len(drawing.prims), 4)

    def test_bulge_polyline_is_two_lines_two_semicircles(self):
        drawing = P.parse_dxf(C.CASES["bulges"]()[0])
        kinds = sorted(prim.kind for prim in drawing.prims)
        self.assertEqual(kinds, ["E", "E", "L", "L"])

    def test_old_style_polyline_matches_lwpolyline(self):
        a = P.parse_dxf(C.CASES["bulges"]()[0])
        b = P.parse_dxf(C.CASES["old_polyline"]()[0])
        self.assertEqual(sorted(p.kind for p in a.prims), sorted(p.kind for p in b.prims))
        self.assertEqual(b.version, "AC1009")

    def test_ocs_mirrored_circle(self):
        drawing = P.parse_dxf(C.CASES["ocs"]()[0])
        (circle,) = drawing.prims
        self.assertAlmostEqual(circle.c[0], -10.0, 9)
        self.assertAlmostEqual(circle.c[1], 5.0, 9)
        self.assertAlmostEqual(math.hypot(*circle.u), 3.0, 9)

    def test_tilted_ocs_is_unsupported_not_dropped(self):
        from dxf_corpus import circle, dxf  # noqa: PLC0415
        drawing = P.parse_dxf(dxf([circle("0", 0, 0, 3, normal=(1, 0, 0))]))
        self.assertEqual(drawing.prims, [])
        self.assertEqual(drawing.unsupported, {"CIRCLE (not parallel to the XY plane)": 1})

    def test_inserts_exploded_with_transform(self):
        drawing = P.parse_dxf(C.CASES["block"]()[0])
        circles = [p for p in drawing.prims if p.kind == "E"]
        self.assertEqual(len(circles), 4)
        radii = sorted(round(math.hypot(*p.u), 9) for p in circles)
        self.assertEqual(radii, [2.0, 2.0, 2.0, 4.0])
        self.assertEqual(sorted((round(p.c[0]), round(p.c[1])) for p in circles),
                         [(10, 10), (10, 50), (90, 10), (90, 50)])

    def test_rotated_block_bbox(self):
        drawing = P.parse_dxf(C.CASES["block_rotated"]()[0])
        slot = [p for p in drawing.prims if p.kind == "L"][4:]
        xs = [c for p in slot for c in (p.a[0], p.b[0])]
        ys = [c for p in slot for c in (p.a[1], p.b[1])]
        self.assertEqual((round(min(xs), 9), round(min(ys), 9), round(max(xs), 9), round(max(ys), 9)), (48, 30, 50, 40))

    def test_nonuniform_insert_turns_circle_into_ellipse(self):
        from dxf_corpus import block, circle, dxf, insert  # noqa: PLC0415
        text = dxf([insert("0", "B", 0, 0, sx=3.0, sy=1.0)], blocks=[block("B", [circle("0", 0, 0, 2)])])
        (ell,) = P.parse_dxf(text).prims
        major, minor = sorted((math.hypot(*ell.u), math.hypot(*ell.v)))[::-1]
        self.assertAlmostEqual(major, 6.0, 9)
        self.assertAlmostEqual(minor, 2.0, 9)

    def test_insert_array(self):
        from dxf_corpus import block, circle, dxf, insert  # noqa: PLC0415
        text = dxf([insert("0", "B", 0, 0, columns=3, rows=2, dx=10, dy=5)], blocks=[block("B", [circle("0", 0, 0, 1)])])
        self.assertEqual(len(P.parse_dxf(text).prims), 6)

    def test_recursive_insert_reported(self):
        from dxf_corpus import block, dxf, insert  # noqa: PLC0415
        text = dxf([insert("0", "A", 0, 0)], blocks=[block("A", [insert("0", "A", 1, 1)])])
        drawing = P.parse_dxf(text)
        self.assertEqual(drawing.prims, [])
        self.assertTrue(any("recursive" in key for key in drawing.unsupported))

    def test_missing_block_reported(self):
        from dxf_corpus import dxf, insert  # noqa: PLC0415
        drawing = P.parse_dxf(dxf([insert("0", "NOPE", 0, 0)]))
        self.assertTrue(any("NOPE" in key for key in drawing.unsupported))

    def test_layer_by_block_zero_inherits_insert_layer(self):
        from dxf_corpus import block, circle, dxf, insert  # noqa: PLC0415
        text = dxf([insert("HOLES", "B", 0, 0)], blocks=[block("B", [circle("0", 0, 0, 1)])], layers=("0", "HOLES"))
        self.assertEqual(P.parse_dxf(text).layers, {"HOLES": 1})


class UnitTests(unittest.TestCase):
    def test_codes(self):
        self.assertEqual(P.unit_factor("auto", 1), 25.4)
        self.assertEqual(P.unit_factor("auto", 4), 1.0)
        self.assertEqual(P.unit_factor("auto", 6), 1000.0)
        self.assertAlmostEqual(P.unit_factor("auto", 2), 304.8)
        self.assertEqual(P.unit_factor("in", None), 25.4)
        self.assertEqual(P.unit_factor("cm", 4), 10.0)

    def test_unitless_requires_choice(self):
        for name in ("unitless", "no_units"):
            text, _ = C.CASES[name]()
            with self.assertRaises(D.DxfRefusal) as caught:
                D.plan_import(P.parse_dxf(text))
            self.assertIn("units", str(caught.exception))

    def test_unitless_with_explicit_unit(self):
        text, _ = C.CASES["unitless"]()
        result = D.plan_import(P.parse_dxf(text), units="in")
        self.assertEqual(result.report["factor"], 25.4)
        self.assertEqual(result.report["units_source"], "user")

    def test_inch_scaled_to_mm(self):
        result, _, expect = plan("inch")
        self.assertEqual(result.report["factor"], 25.4)
        self.assertEqual(result.report["units_source"], "$INSUNITS")
        got = bbox(result.prims)
        for a, b in zip(got, expect["bbox"]):
            self.assertAlmostEqual(a, b, 9)

    def test_extra_scale_and_override(self):
        result, _, _ = plan("mm", units="m", scale=0.5)
        self.assertEqual(result.report["factor"], 500.0)
        self.assertEqual(bbox(result.prims)[2], 1000.0)

    def test_unknown_unit_refused(self):
        text, _ = C.CASES["mm"]()
        with self.assertRaises(D.DxfRefusal):
            D.plan_import(P.parse_dxf(text), units="furlongs")


class CleanupTests(unittest.TestCase):
    def test_plate_hole_counts(self):
        result, _, expect = plan("plate_hole")
        self.assertEqual((result.report["closed_regions"], result.report["holes"], result.report["open_chains"]),
                         (expect["regions"], expect["holes"], expect["open"]))

    def test_region_areas_closed_form(self):
        for name in ("plate_hole", "bulges", "spline", "nested", "block", "ellipse", "layers"):
            result, _, expect = plan(name)
            self.assertAlmostEqual(result.report["area"], expect["area"], delta=expect["area"] * 2e-4, msg=name)
            self.assertEqual((result.report["closed_regions"], result.report["holes"]),
                             (expect["regions"], expect["holes"]), name)

    def test_nested_loops_are_holes_and_islands(self):
        result, _, _ = plan("nested")
        regions = result.regions
        self.assertEqual(len(regions), 2)
        self.assertEqual(len(regions[0]["holes"]), 1)
        self.assertEqual(regions[1]["holes"], [])
        self.assertGreater(regions[0]["outer_area"], regions[1]["outer_area"])

    def test_deterministic(self):
        a = plan("block")[0]
        b = plan("block")[0]
        self.assertEqual([r["outer_area"] for r in a.regions], [r["outer_area"] for r in b.regions])
        self.assertEqual(a.report, b.report)

    def test_duplicates_and_zero_length_dropped_and_counted(self):
        from dxf_corpus import dxf, line, rect  # noqa: PLC0415
        ents = [rect("0", 0, 0, 10, 10), line("0", 0, 0, 10, 0), line("0", 10, 0, 0, 0), line("0", 5, 5, 5, 5)]
        result = D.plan_import(P.parse_dxf(dxf(ents)))
        self.assertEqual(result.report["duplicates_dropped"], 2)
        self.assertEqual(result.report["zero_length_dropped"], 1)
        self.assertEqual(len(result.prims), 4)
        self.assertEqual(result.report["closed_regions"], 1)

    def test_open_gap_reported_not_closed(self):
        result, _, expect = plan("gap", tolerance=0.01)
        self.assertEqual((result.report["closed_regions"], result.report["open_chains"]), (0, 1))
        self.assertEqual(result.report["open_entities"], 5)

    def test_open_outline_enclosing_loops_refuses_extrude(self):
        # BUG-570: 1 mm gap in the outline, a closed hole inside: extruding would make the hole solid.
        from dxf_corpus import circle, dxf, line  # noqa: PLC0415
        ents = [line("0", 0, 0, 100, 0), line("0", 100, 0, 100, 60), line("0", 100, 60, 50.5, 60),
                line("0", 49.5, 60, 0, 60), line("0", 0, 60, 0, 0), circle("0", 20, 30, 5)]
        result = D.plan_import(P.parse_dxf(dxf(ents)), tolerance=0.01)
        with self.assertRaises(Exception) as caught:
            D._refuse_open_enclosing(result)
        text = str(caught.exception)
        self.assertIn("gap of 1 mm", text)
        self.assertIn("tolerance", text)
        self.assertIn("(50, 60)", text)

    def test_open_chain_enclosing_nothing_does_not_refuse(self):
        from dxf_corpus import dxf, line, rect  # noqa: PLC0415
        result = D.plan_import(P.parse_dxf(dxf([rect("0", 0, 0, 10, 10), line("0", 20, 20, 30, 20)])))
        D._refuse_open_enclosing(result)

    def test_gap_healed_within_tolerance(self):
        result, _, expect = plan("gap", tolerance=1.0001)
        self.assertEqual((result.report["closed_regions"], result.report["open_chains"]), (1, 0))
        self.assertEqual(result.report["healed_gaps"], 1)

    def test_endpoint_snap_makes_line_ends_identical(self):
        result, _, _ = plan("gap", tolerance=1.0001)
        ends = {}
        for prim in result.prims:
            for point in D.endpoints(prim):
                ends[(round(point[0], 6), round(point[1], 6))] = ends.get((round(point[0], 6), round(point[1], 6)), 0) + 1
        self.assertTrue(all(count == 2 for count in ends.values()), ends)

    def test_layer_filter(self):
        everything = plan("layers")[0]
        self.assertEqual((everything.report["closed_regions"], everything.report["holes"]), (1, 1))
        outline = plan("layers", layers=["OUTLINE"])[0]
        self.assertEqual((outline.report["closed_regions"], outline.report["holes"]), (1, 0))
        self.assertEqual(outline.report["filtered_out"], {"HOLES": 1})

    def test_anchor_and_origin(self):
        result, _, _ = plan("plate_hole", anchor="center", origin=(5.0, 7.0))
        x0, y0, x1, y1 = bbox(result.prims)
        self.assertAlmostEqual((x0 + x1) / 2, 5.0, 9)
        self.assertAlmostEqual((y0 + y1) / 2, 7.0, 9)
        result, _, _ = plan("plate_hole", anchor="min", origin=(0.0, 0.0))
        x0, y0, _, _ = bbox(result.prims)
        self.assertAlmostEqual((x0, y0), (0.0, 0.0))

    def test_hole_bbox_for_rotated_block(self):
        result, _, expect = plan("block_rotated")
        hole = result.loops[result.regions[0]["holes"][0]]
        pts = [pt for index in hole["prims"] for pt in D.sample(result.prims[index], 8)]
        self.assertEqual((round(min(p[0] for p in pts), 9), round(min(p[1] for p in pts), 9),
                          round(max(p[0] for p in pts), 9), round(max(p[1] for p in pts), 9)), expect["hole_bbox"])

    def test_report_lists_unsupported_and_layers(self):
        result, _, expect = plan("unsupported")
        self.assertEqual(result.report["unsupported"], expect["unsupported"])
        self.assertIn("layers", result.report)

    def test_spline_endpoint_exact(self):
        drawing = P.parse_dxf(C.CASES["spline"]()[0])
        (spline,) = [p for p in drawing.prims if p.kind == "S"]
        start, end = D.endpoints(spline)
        self.assertAlmostEqual(start[0], 20.0, 9)
        self.assertAlmostEqual(end[1], 20.0, 9)
        mid = D.sample(spline, 2)[1]
        self.assertAlmostEqual(math.hypot(*mid), 20.0, 9)

    def test_ellipse_arc_endpoints(self):
        from dxf_corpus import dxf, ellipse  # noqa: PLC0415
        drawing = P.parse_dxf(dxf([ellipse("0", 0, 0, 0, 10, 0.5, 0.0, math.pi / 2)]))
        (prim,) = drawing.prims
        start, end = D.endpoints(prim)
        self.assertAlmostEqual(start[0], 0.0, 9)
        self.assertAlmostEqual(start[1], 10.0, 9)
        self.assertAlmostEqual(end[0], -5.0, 9)
        self.assertAlmostEqual(end[1], 0.0, 9)


class DwgTests(unittest.TestCase):
    def test_no_converter_gives_settings_message(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "a.dwg")
            Path(path).write_bytes(b"AC1027" + b"\x00" * 100)
            with self.assertRaises(D.DxfRefusal) as caught:
                D.read_any(path, env={"PATH": "", "FOAMCAD_DWG_CONVERTER": ""})
            text = str(caught.exception)
            self.assertIn("FOAMCAD_DWG_CONVERTER", text)
            self.assertIn("ODA File Converter", text)
            self.assertIn("dwg2dxf", text)

    def test_found_converter_is_named_but_never_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = os.path.join(tmp, "dwg2dxf.cmd" if os.name == "nt" else "dwg2dxf")
            marker = os.path.join(tmp, "ran.txt")
            body = "@echo off\r\necho x> %s\r\n" if os.name == "nt" else "#!/bin/sh\necho x > %s\n"
            Path(script).write_text(body % marker)
            os.chmod(script, 0o755)
            path = os.path.join(tmp, "a.dwg")
            Path(path).write_bytes(b"AC1027" + b"\x00" * 100)
            with self.assertRaises(D.DwgError) as caught:
                D.read_any(path, env={"PATH": "", "FOAMCAD_DWG_CONVERTER": script})
            self.assertIn(script, str(caught.exception))
            self.assertIn("import the DXF", str(caught.exception))
            self.assertFalse(os.path.exists(marker))

    def test_converter_found_through_the_registry_install_folder(self):
        """BUG-471: an ODA File Converter installed outside PATH/Program Files is found from its registry entry."""
        with tempfile.TemporaryDirectory() as tmp:
            exe = os.path.join(tmp, "ODAFileConverter.exe")
            Path(exe).write_bytes(b"")
            env = {"PATH": "", "FOAMCAD_DWG_CONVERTER": ""}
            self.assertIsNone(D.find_dwg_converter(env, registry=lambda: [os.path.join(tmp, "missing")]))
            self.assertEqual(D.find_dwg_converter(env, registry=lambda: ['"%s"' % tmp]), exe)
            self.assertIsNone(D.find_dwg_converter(env))   # an explicit env never reads the real registry
            self.assertIsInstance(D._registry_oda_dirs(), list)

    def test_program_files_key_is_case_insensitive(self):
        """BUG-3211: a plain env dict with PROGRAMFILES / Path (any case) finds the converter like os.environ."""
        with tempfile.TemporaryDirectory() as tmp:
            folder = os.path.join(tmp, "ODA", "ODAFileConverter 25.0")
            os.makedirs(folder)
            exe = os.path.join(folder, "ODAFileConverter.exe")
            Path(exe).write_bytes(b"")
            for key in ("ProgramFiles", "PROGRAMFILES", "programfiles", "PROGRAMFILES(X86)"):
                self.assertEqual(D.find_dwg_converter({"PATH": "", key: tmp}), exe, key)
            self.assertEqual(D.find_dwg_converter({"foamcad_dwg_converter": exe}), exe)


class DialogHelperTests(unittest.TestCase):
    def setUp(self):
        from Gui import dxf_import_dialog as dialog
        self.dialog = dialog
        self.values = {"units": "auto", "plane": "XY", "tolerance": 0.01, "scale": 1.0, "anchor": "origin",
                       "origin_x": 0.0, "origin_y": 0.0, "open_chains": "construction", "extrude": False,
                       "distance": 10.0, "operation": "add", "direction": "auto", "symmetric": False,
                       "target": "(support)"}

    def test_summary_text_reads_like_the_spec(self):
        report = {"closed_regions": 1, "open_chains": 0, "holes": 1}
        self.assertEqual(self.dialog.summary_text(report), "1 closed region, 0 open chains (1 hole)")
        report = {"closed_regions": 3, "open_chains": 2, "holes": 0, "healed_gaps": 1}
        self.assertEqual(self.dialog.summary_text(report), "3 closed regions, 2 open chains; 1 gap healed")
        self.assertEqual(self.dialog.summary_text({"error": "no units"}), "no units")

    def test_unsupported_text_lists_counts(self):
        self.assertEqual(self.dialog.unsupported_text({"unsupported": {"TEXT": 2, "HATCH": 1}}),
                         "Not imported: 1 HATCH, 2 TEXT")
        self.assertEqual(self.dialog.unsupported_text({"unsupported": {}}), "")

    def test_params_plain_import(self):
        params = self.dialog.import_params(self.values, "a.dxf")
        self.assertEqual(params["file"], "a.dxf")
        self.assertEqual(params["plane"], "XY")
        self.assertNotIn("extrude", params)
        self.assertNotIn("origin", params)
        self.assertNotIn("layers", params)

    def test_params_extrude_with_selection(self):
        self.values.update(extrude=True, symmetric=True, operation="cut", target="Block")
        params = self.dialog.import_params(self.values, "a.dxf", layers=["A"], regions=[0, 2])
        self.assertTrue(params["extrude"] and params["extrude_symmetric"])
        self.assertEqual(params["extrude_regions"], [0, 2])
        self.assertEqual(params["layers"], ["A"])
        self.assertEqual(params["extrude_target"], "Block")

    def test_params_refuse_empty_choices(self):
        self.values.update(extrude=True)
        with self.assertRaises(ValueError):
            self.dialog.import_params(self.values, "a.dxf", regions=[])
        self.values.update(plane="Selected face")
        with self.assertRaises(ValueError):
            self.dialog.import_params(self.values, "a.dxf")
        params = self.dialog.import_params(self.values, "a.dxf", support=("Block", 3))
        self.assertEqual((params["support"], params["support_face"]), ("Block", 3))

    def test_params_names_offset_position_and_region_object(self):  # P24 lane 3-C (BUG-2769)
        self.values.update(name="Plate", extrude_name="Slab", offset=5.0, position=(1.0, 2.0, 0.0),
                           sync_regions="no")
        params = self.dialog.import_params(self.values, "a.dxf")
        self.assertEqual(params["name"], "Plate")
        self.assertNotIn("extrude_name", params)  # nothing is extruded
        self.assertEqual((params["offset"].value, params["offset"].unit), (5.0, "mm"))
        self.assertEqual([q.value for q in params["position"]], [1.0, 2.0, 0.0])
        self.assertIs(params["sync_regions"], False)
        self.values.update(extrude=True, sync_regions="auto", offset=0.0, position=(0.0, 0.0, 0.0))
        params = self.dialog.import_params(self.values, "a.dxf")
        self.assertEqual(params["extrude_name"], "Slab")
        for key in ("sync_regions", "offset", "position"):
            self.assertNotIn(key, params)

    def test_params_refuse_a_bad_name_beside_its_field(self):
        from Gui.drafting_panels import FieldRefusal  # noqa: PLC0415

        for key in ("name", "extrude_name"):
            values = dict(self.values, extrude=True, **{key: "bad name"})
            with self.assertRaises(FieldRefusal) as caught:
                self.dialog.import_params(values, "a.dxf")
            self.assertEqual(caught.exception.field, key)

    def test_params_face_support_names_its_document(self):
        self.values.update(plane="Selected face", position=(9.0, 0.0, 0.0))
        params = self.dialog.import_params(self.values, "a.dxf", support=("Block", 3), document="Doc")
        self.assertEqual(params["support_ref"]["subelement"], "Face3")
        self.assertNotIn("position", params)


class OverlapTests(unittest.TestCase):
    """BUG-472: outlines that cross or touch without a shared endpoint are found (the cells are native-checked)."""

    def overlaps(self, entities):
        return D.plan_import(P.parse_dxf(C.dxf(entities))).overlaps

    def test_crossing_rectangles_are_one_overlap_group(self):
        self.assertEqual(self.overlaps([C.rect("0", 0, 0, 40, 20), C.rect("0", 20, 10, 60, 40)]), [[0, 1]])

    def test_t_junction_and_shared_edge_are_overlaps(self):
        self.assertEqual(self.overlaps([C.rect("0", 0, 0, 40, 20), C.rect("0", 40, 5, 70, 15)]), [[0, 1]])
        self.assertEqual(self.overlaps([C.rect("0", 0, 0, 40, 20), C.rect("0", 40, 30, 60, 50),
                                        C.rect("0", 38, 18, 50, 35)]), [[0, 1, 2]])

    def test_disjoint_and_nested_outlines_are_not(self):
        self.assertEqual(self.overlaps([C.rect("0", 0, 0, 40, 20), C.rect("0", 100, 0, 140, 20)]), [])
        self.assertEqual(self.overlaps([C.rect("0", 0, 0, 100, 60), C.circle("0", 50, 30, 10)]), [])
        self.assertEqual(self.overlaps([C.rect("0", 0, 0, 100, 60), C.rect("0", 10, 10, 90, 50),
                                        C.circle("0", 50, 30, 5)]), [])

    def test_report_counts_overlaps(self):
        plan = D.plan_import(P.parse_dxf(C.dxf([C.rect("0", 0, 0, 40, 20), C.rect("0", 20, 10, 60, 40)])))
        self.assertEqual((plan.report["overlapping_loops"], plan.report["overlap_groups"]), (2, 1))


if __name__ == "__main__":
    unittest.main()
