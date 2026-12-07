# SPDX-License-Identifier: LGPL-2.1-or-later
"""Q12 / CR-16: assembly drawing, pure side (BOM rows, tolerances, section/detail geometry, DXF, PDF text).

Plain CPython.  Expected numbers are hand-computed from the fixtures below, not read back from the code.
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import dxf_parse  # noqa: E402
from foamcad.drawing import bom as B  # noqa: E402
from foamcad.drawing import dxf as DXF  # noqa: E402
from foamcad.drawing import model as M  # noqa: E402
from foamcad.drawing import pdf as PDF  # noqa: E402


def node(path, obj, leaf=True):
    return {"path": path, "leaf_part": leaf, "source": {"object": obj, "label": obj, "document": "d"},
            "metadata": {"part_number": "", "description": "", "material": ""}}


def manifest(counts, meta=None):
    """Manifest with `counts` = {part: n} occurrences under the assembly 'Asm'."""
    nodes = []
    for part, n in counts.items():
        for i in range(n):
            row = node("Asm/%s_%d" % (part, i + 1), part)
            row["metadata"] = dict(row["metadata"], **((meta or {}).get(part, {})))
            nodes.append(row)
    return {"nodes": nodes}


class BomRowTests(unittest.TestCase):
    COUNTS = {"Base": 1, "Post": 4, "Bolt": 8, "Cap": 4, "Pin": 3}

    def test_quantities_count_repeated_occurrences(self):
        rows = B.bom_rows(manifest(self.COUNTS))
        self.assertEqual({r["source_object"]: r["quantity"] for r in rows}, self.COUNTS)
        self.assertEqual(B.total_quantity(rows), 20)

    def test_items_are_consecutive_and_sorted_by_label(self):
        rows = B.bom_rows(manifest(self.COUNTS))
        self.assertEqual([r["item"] for r in rows], [1, 2, 3, 4, 5])
        self.assertEqual([r["source_object"] for r in rows], ["Base", "Bolt", "Cap", "Pin", "Post"])

    def test_sub_assemblies_are_not_counted_only_leaves(self):
        m = manifest({"Bolt": 2})
        m["nodes"].append(node("Asm/Sub", "Sub", leaf=False))
        self.assertEqual(B.total_quantity(B.bom_rows(m)), 2)

    def test_hidden_members_leave_the_bom(self):
        rows = B.bom_rows(manifest(self.COUNTS), hidden={"Bolt_1", "Bolt_2", "Pin_1", "Pin_2", "Pin_3"})
        got = {r["source_object"]: r["quantity"] for r in rows}
        self.assertEqual(got, {"Base": 1, "Post": 4, "Bolt": 6, "Cap": 4})
        self.assertEqual([r["item"] for r in rows], [1, 2, 3, 4])

    def test_a_hidden_container_hides_everything_under_it(self):
        m = manifest({"Bolt": 2})
        m["nodes"][0]["path"] = "Asm/Sub/Bolt_1"
        self.assertEqual(B.total_quantity(B.bom_rows(m, hidden={"Sub"})), 1)

    def test_part_number_beats_label_in_the_part_column(self):
        rows = B.bom_rows(manifest({"Bolt": 1}, {"Bolt": {"part_number": "M5-14", "description": "Bolt M5x14",
                                                           "material": "A2"}}))
        self.assertEqual((rows[0]["part"], rows[0]["description"], rows[0]["material"]), ("M5-14", "Bolt M5x14", "A2"))
        self.assertEqual(B.bom_rows(manifest({"Bolt": 1}))[0]["part"], "Bolt")

    def test_empty_assembly_gives_no_rows(self):
        self.assertEqual(B.bom_rows({"nodes": []}), [])


class BomTableTests(unittest.TestCase):
    def setUp(self):
        self.rows = B.bom_rows(manifest({"Base": 1, "Post": 4}))

    def test_cells_have_header_rows_and_total(self):
        cells = B.table_cells(self.rows)
        self.assertEqual([cells[c + "1"] for c in "ABCDE"], ["Item", "Part", "Description", "Material", "Qty"])
        self.assertEqual((cells["A2"], cells["B2"], cells["E2"]), ("1", "Base", "1"))
        self.assertEqual((cells["A3"], cells["B3"], cells["E3"]), ("2", "Post", "4"))
        self.assertEqual((cells["B4"], cells["E4"]), ("Total", "5"))
        self.assertEqual(B.table_range(self.rows), ("A1", "E4"))

    def test_layout_is_wide_enough_for_the_longest_text(self):
        widths, height = B.table_layout(B.bom_rows(manifest({"Post": 1}, {"Post": {"description": "x" * 30}})))
        self.assertGreaterEqual(widths[2], 30 * B.CHAR_MM)
        self.assertGreater(height, 0)

    def test_rows_roundtrip_through_json(self):
        self.assertEqual(B.rows_from_json(B.rows_to_json(self.rows)), self.rows)
        self.assertEqual(B.rows_from_json("not json"), [])


class BalloonTests(unittest.TestCase):
    def test_balloon_follows_the_part_when_numbers_shift(self):
        before = B.bom_rows(manifest({"Base": 1, "Bolt": 2, "Post": 4}))
        after = B.bom_rows(manifest({"Base": 1, "Post": 4}))
        self.assertEqual(B.balloon_state(before, "Post")["item"], 3)
        self.assertEqual(B.balloon_state(after, "Post")["item"], 2)

    def test_balloon_on_a_removed_part_is_dangling(self):
        state = B.balloon_state(B.bom_rows(manifest({"Base": 1})), "Bolt")
        self.assertEqual(state["status"], M.STATUS_DANGLING)
        self.assertIn("Bolt", state["reason"])
        self.assertIsNone(state["item"])


class ToleranceTests(unittest.TestCase):
    def test_symmetric(self):
        self.assertEqual(B.tolerance_pair(0.1, 0.1), (0.1, -0.1, True))

    def test_asymmetric(self):
        self.assertEqual(B.tolerance_pair(0.2, 0.05), (0.2, -0.05, False))

    def test_unilateral(self):
        self.assertEqual(B.tolerance_pair(0.0, 0.1), (0.0, -0.1, False))

    def test_refusals(self):
        for plus, minus in ((-0.1, 0.1), (0.1, -0.1), (float("nan"), 0.1), (0.1, float("inf")), ("x", 0.1)):
            with self.assertRaises(M.DrawingError, msg=str((plus, minus))):
                B.tolerance_pair(plus, minus)

    def test_label_text(self):
        self.assertEqual(B.tolerance_label(100.0, 0.1, -0.1, True), "100 ±0.1")
        self.assertEqual(B.tolerance_label(100.0, 0.2, -0.05, False), "100 +0.2 -0.05")
        self.assertEqual(B.tolerance_label(100.0, 0.0, -0.1, False), "100 +0 -0.1")


class SectionDetailTests(unittest.TestCase):
    FRONT = M.BASE_VIEWS["front"]

    def test_section_axes(self):
        self.assertEqual(B.section_normal("x", "+"), (1.0, 0.0, 0.0))
        self.assertEqual(B.section_normal("z", "-"), (0.0, 0.0, -1.0))
        with self.assertRaises(M.DrawingError):
            B.section_normal("w", "+")
        with self.assertRaises(M.DrawingError):
            B.section_normal("x", "up")

    def test_section_neighbour_follows_the_cut_direction(self):
        d, x = self.FRONT
        self.assertEqual(B.section_neighbour(d, x, (1.0, 0.0, 0.0)), "right")
        self.assertEqual(B.section_neighbour(d, x, (-1.0, 0.0, 0.0)), "left")
        self.assertEqual(B.section_neighbour(d, x, (0.0, 0.0, 1.0)), "top")
        self.assertEqual(B.section_neighbour(d, x, (0.0, 0.0, -1.0)), "bottom")
        self.assertEqual(B.section_neighbour(d, x, (0.0, 1.0, 0.0)), "back")

    def test_section_frames_are_perpendicular_and_match_projected_views(self):
        d, x = self.FRONT
        direction, xdir = B.section_frame(d, x, (1.0, 0.0, 0.0))
        self.assertEqual(direction, (1.0, 0.0, 0.0))
        self.assertEqual(tuple(round(c, 9) for c in xdir), (0.0, 1.0, 0.0))  # the stock right view's screen-x
        for normal in ((0.0, -1.0, 0.0), (0.0, 0.0, -1.0), (-1.0, 0.0, 0.0), (0.0, 1.0, 0.0)):
            direction, xdir = B.section_frame(d, x, normal)
            self.assertAlmostEqual(sum(a * b for a, b in zip(direction, xdir)), 0.0, places=9, msg=str(normal))
            self.assertAlmostEqual(sum(c * c for c in xdir), 1.0, places=9)
        d, x = M.BASE_VIEWS["iso"]  # no axis lies in the iso view's slots
        direction, xdir = B.section_frame(d, x, (1.0, 0.0, 0.0))
        self.assertAlmostEqual(sum(a * b for a, b in zip(direction, xdir)), 0.0, places=9)

    def test_section_offset_defaults_to_the_middle(self):
        box = (0, 0, 0, 120, 80, 54)
        self.assertEqual(B.section_origin(box, "x", None), (60.0, 40.0, 27.0))
        self.assertEqual(B.section_origin(box, "z", 10.0), (60.0, 40.0, 10.0))
        with self.assertRaises(M.DrawingError):
            B.section_origin(box, "x", 500.0)

    def test_view_local_point_is_centred_on_the_source_box(self):
        d, x = self.FRONT
        box = (0, 0, 0, 120, 80, 54)
        u, v = B.view_local(box, d, x, (0.0, 0.0, 0.0))
        self.assertAlmostEqual(u, -60.0)
        self.assertAlmostEqual(v, -27.0)

    def test_detail_defaults(self):
        spec = B.detail_spec(base_scale=1.0, radius=15.0, magnification=None)
        self.assertEqual(spec["scale"], 4.0)
        self.assertEqual(B.detail_spec(0.5, 15.0, 3.0)["scale"], 1.5)
        for bad in (dict(radius=0.0), dict(radius=-1.0), dict(magnification=0.0)):
            args = dict(base_scale=1.0, radius=15.0, magnification=2.0)
            args.update(bad)
            with self.assertRaises(M.DrawingError, msg=str(bad)):
                B.detail_spec(**args)


class DxfTests(unittest.TestCase):
    def build(self):
        lines = [([(0, 0), (100, 0), (100, 50)], "solid"), ([(10, 10), (20, 10)], "hidden"),
                 ([(0, 60), (40, 60)], "thin")]
        texts = [(5, 5, "Item Part Qty", 3.5), (5, 12, "4 Post", 3.5), (30, 30, "(5)", 3.0)]
        return DXF.build_dxf(lines, texts, width=420, height=297)

    def test_reread_by_the_independent_reader_has_entities_and_text(self):
        data = self.build()
        drawing = dxf_parse.parse_dxf(data)
        self.assertEqual(len(drawing.prims), 4)  # 2 + 1 + 1 segments
        info = DXF.inspect_dxf(data)
        self.assertEqual(info["entities"]["LINE"], 4)
        self.assertEqual(info["entities"]["TEXT"], 3)
        self.assertIn("4 Post", info["texts"])
        self.assertTrue({"VISIBLE", "HIDDEN", "TEXT"} <= set(info["layers"]))

    def test_version_and_units(self):
        drawing = dxf_parse.parse_dxf(self.build())
        self.assertEqual(drawing.version, "AC1009")
        self.assertEqual(drawing.insunits, 4)

    def test_special_characters_survive(self):
        data = DXF.build_dxf([], [(0, 0, "⌀ 10 ±0.1", 3.0)], width=10, height=10)
        self.assertIn("⌀ 10 ±0.1", DXF.inspect_dxf(data)["texts"])

    def test_empty_sheet_is_still_a_dxf(self):
        info = DXF.inspect_dxf(DXF.build_dxf([], [], width=10, height=10))
        self.assertEqual(info["entities"].get("LINE", 0), 0)


class PdfTextTests(unittest.TestCase):
    def test_text_extraction_returns_every_string(self):
        data = PDF.build_pdf(420, 297, [([(0, 0), (10, 10)], "solid")],
                             [(10, 10, "1 Base (1)", 3.0), (10, 20, "Total 20", 3.0), (5, 5, "a\\b", 3.0)])
        texts = PDF.extract_texts(data)
        self.assertIn("1 Base (1)", texts)
        self.assertIn("Total 20", texts)
        self.assertIn("a\\b", texts)
        self.assertEqual(PDF.inspect_pdf(data)["page_count"], 1)


if __name__ == "__main__":
    unittest.main()
