# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4834 / BUG-4835: crop windows and dimension lines of the printed sheet (pure geometry); BUG-4831: turned texts."""
import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.drawing import dxf, export_ext, pdf  # noqa: E402
from foamcad.drawing import render_ext as RE  # noqa: E402
from foamcad.drawing import text_size as TS  # noqa: E402


def thin(lines):
    return [points for points, style in lines if style == "thin"]


def tips(lines):
    return [points[1] for points, style in lines if style == "solid"]


class Clip(unittest.TestCase):
    BOX = (0.0, 0.0, 10.0, 10.0)

    def test_inside_stays_one_piece(self):
        self.assertEqual(RE.clip_polyline([(1, 1), (5, 1), (5, 9)], self.BOX), [[(1, 1), (5, 1), (5, 9)]])

    def test_outside_goes(self):
        self.assertEqual(RE.clip_polyline([(-5, 12), (15, 12)], self.BOX), [])
        self.assertEqual(RE.clip_polyline([(-5, 9), (1, 15)], self.BOX), [])

    def test_crossing_is_cut_and_reentering_is_two_pieces(self):
        self.assertEqual(RE.clip_polyline([(-5, 5), (15, 5)], self.BOX), [[(0.0, 5.0), (10.0, 5.0)]])
        pieces = RE.clip_polyline([(5, 5), (15, 5), (15, 8), (5, 8)], self.BOX)
        self.assertEqual(pieces, [[(5, 5), (10.0, 5.0)], [(10.0, 8.0), (5, 8)]])


class DimensionLines(unittest.TestCase):
    def near(self, a, b, places=6):
        self.assertAlmostEqual(a[0], b[0], places)
        self.assertAlmostEqual(a[1], b[1], places)

    def test_horizontal_measures_x_only(self):
        lines, turn = RE.dimension_lines("horizontal", [(0, 0), (40, 25)], (20, -20), 10, 6)
        y = -20 - 3 - 0.7
        self.assertEqual(turn, 0.0)
        self.near(thin(lines)[0][0], (0, y))
        self.near(thin(lines)[0][1], (40, y))
        self.near(thin(lines)[1][0], (0, 0))
        self.near(thin(lines)[2][0], (40, 25))
        self.near(thin(lines)[2][1], (40, y - 2.8))
        self.assertEqual(sorted(round(t[0], 6) for t in tips(lines)), [0, 40])

    def test_vertical_text_reads_from_the_right(self):
        lines, turn = RE.dimension_lines("vertical", [(0, 0), (12, 60)], (-20, 30), 10, 6)
        self.assertAlmostEqual(turn, 90.0)
        self.near(thin(lines)[0][0], (-20 + 3.7, 0))
        self.near(thin(lines)[0][1], (-20 + 3.7, 60))

    def test_aligned_follows_the_points(self):
        lines, turn = RE.dimension_lines("aligned", [(30, 40), (0, 0)], (0, 50), 5, 6)
        self.assertAlmostEqual(turn, math.degrees(math.atan2(40, 30)))
        a, b = thin(lines)[0]
        self.assertAlmostEqual(math.dist(a, b), 50.0)

    def test_label_beside_the_span_turns_the_arrows(self):
        lines, _ = RE.dimension_lines("horizontal", [(0, 0), (8, 0)], (30, -20), 10, 6)
        a, b = thin(lines)[0]
        self.assertAlmostEqual(a[0], -7.0)
        self.assertAlmostEqual(b[0], 35.35)
        heads = [points for points, style in lines if style == "solid"]
        self.assertLess(heads[0][0][0], 0.0)  # the head lies outside the measured span
        self.assertGreater(heads[1][0][0], 8.0)

    def test_no_arrows(self):
        self.assertEqual(tips(RE.dimension_lines("horizontal", [(0, 0), (40, 0)], (20, -20), 10, 6, arrow=0.0)[0]), [])

    def test_diameter_runs_through_the_centre(self):
        lines, turn = RE.dimension_lines("diameter", [(0, 0)], (-30, 20), 10, 6, radius=5.0)
        (a, b), = thin(lines)
        self.assertAlmostEqual(a[0] * b[1] - a[1] * b[0], 0.0)
        for tip in tips(lines):
            self.assertAlmostEqual(math.hypot(*tip), 5.0)
        self.assertTrue(-90 <= turn <= 90)

    def test_radius_arrow_is_on_the_arc(self):
        arc = [(0, 0), (8, 0), (0, 8), (8 * 0.5 ** 0.5, 8 * 0.5 ** 0.5)]
        for label in ((25, 25), (-25, -25), (-25, 10)):  # on the arc's side, on its far side, beside it
            lines, _ = RE.dimension_lines("radius", arc, label, 10, 6, radius=8.0)
            (tip,) = tips(lines)
            self.assertAlmostEqual(math.hypot(*tip), 8.0)
            self.assertGreater(min(tip), -1e-9, label)

    def test_angle_arc_joins_the_two_sides(self):
        for a, b in (((10, 0), (0, 10)), ((0, 10), (10, 0))):
            lines, _ = RE.dimension_lines("angle", [a, b, (0, 0)], (30, 30), 8, 6)
            arc = thin(lines)[0]
            r = math.hypot(*arc[0])
            self.near(arc[0], (r, 0))
            self.near(arc[-1], (0, r))
            self.assertEqual(len(tips(lines)), 2)


class Marks(unittest.TestCase):
    """BUG-4893, BUG-4895: section line and note leader as the window draws them."""

    def test_section_arrows_touch_the_line_and_letters_stand_behind(self):
        lines, texts = RE.cutting_line([(0, 0), (100, 0)], (0, -1), "A", 3.5, 6.7, 5.25)
        self.assertEqual(sorted(p[1] for p, s in lines if s == "solid" and p[0][1] > 0),
                         [(0.0, 0.0), (100.0, 0.0)])
        self.assertEqual([t[2] for t in texts], ["A", "A"])
        self.assertTrue(all(t[1] > 3.5 + 5.25 for t in texts))

    def test_the_cut_line_covers_its_length(self):
        pieces = [p for p, _ in RE.chain_line([(0, 0), (52, 0), (52, 30)])]
        self.assertEqual(pieces[0][0], (0.0, 0.0))
        self.assertGreater(sum(math.dist(*p) for p in pieces), 0.7 * 82)
        self.assertLessEqual(max(p[1][1] for p in pieces), 30.0)

    def test_a_leader_stops_at_the_frame_of_its_note(self):
        self.assertEqual(TS.cut((40, 0), (10, 10, 5, 5)), (30.0, 0.0))  # from the arrow to the note's middle
        self.assertEqual(TS.cut((0, -50), (10, 10, 5, 5)), (0.0, -45.0))
        self.assertEqual(TS.cut((2, -1), (10, 10, 5, 5)), (2, -1))


class TurnedText(unittest.TestCase):
    TEXTS = [(60, 60, "flat", 5.0), (80, 80, "up", 5.0, 90.0)]

    def test_every_writer_turns_it(self):
        data = pdf.build_pdf(100, 100, [([(0, 0), (1, 1)], "solid")], self.TEXTS)
        self.assertIn(b"0.00000 1.00000 -1.00000 0.00000", data)
        self.assertEqual(data.count(b" Tm "), 1)
        drawing = dxf.build_dxf([([(0, 0), (1, 1)], "solid")], self.TEXTS, width=100, height=100)
        self.assertEqual(drawing.count(b"\n 50\n90\n"), 1)
        self.assertEqual(export_ext.build_svg(100, 100, [], self.TEXTS).count(b'transform="rotate(-90 80 20)"'), 1)


if __name__ == "__main__":
    unittest.main()
