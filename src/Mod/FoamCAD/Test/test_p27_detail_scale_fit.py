"""BUG-3640 (owner D35): a drawing detail view too large for every free place on the sheet drops to the largest
standard scale that fits one, and the warning that reaches the status line says so (plain CPython)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad import cad  # noqa: E402,F401  (foamcad.cad first: it imports foamcad.drawing; the other order is circular)
from foamcad.drawing import bom as B  # noqa: E402
from foamcad.drawing import layout as LY  # noqa: E402

A4 = (297.0, 210.0)
#: A base view filling the left of the sheet: the free paper right of it is 129 x 186 mm (margin 12, gap 6).
BASE = (12.0, 12.0, 150.0, 198.0)


def place(size):
    want = (BASE[2] + LY.GAP_MM + size / 2.0, (BASE[1] + BASE[3]) / 2.0)
    return LY.free_slot(A4, (size, size), want, [BASE])


class DetailScaleFitTest(unittest.TestCase):
    def test_too_large_drops_to_largest_standard_scale_that_fits(self):
        # radius 20 at 4:1 is a 160 mm circle (no room); 2:1 is 80 mm and fits beside the view
        self.assertIsNone(place(160.0))
        scale, spot = B.detail_fit(4.0, 1.0, 20.0, place)
        self.assertEqual(scale, 2.0)
        self.assertIsNotNone(spot)
        self.assertGreaterEqual(spot[0] - 40.0, BASE[2] + LY.GAP_MM - 1e-9)

    def test_fitting_detail_keeps_its_scale(self):
        scale, spot = B.detail_fit(2.0, 0.5, 20.0, place)
        self.assertEqual(scale, 2.0)
        self.assertIsNotNone(spot)

    def test_never_at_or_below_the_base_scale(self):
        # radius 50: 4:1 = 400 mm, 2:1 = 200 mm; 1:1 would be the base scale itself, which magnifies nothing
        tried = []

        def recording(size):
            tried.append(size)
            return place(size)

        self.assertEqual(B.detail_fit(4.0, 1.0, 50.0, recording), (4.0, None))
        self.assertEqual(tried, [400.0, 200.0])

    def test_status_text_names_both_scales(self):
        text = B.detail_reduced_text(4.0, 2.0)
        self.assertIn("4:1", text)
        self.assertIn("2:1", text)
        self.assertIn("largest standard scale that fits", text)

    def test_handler_uses_the_fit_and_reports_it_last(self):
        source = (Path(__file__).resolve().parents[1] / "foamcad" / "drawing" / "assembly_handlers.py").read_text(
            encoding="utf-8")
        body = source[source.index("def detail_view(ctx)"):source.index("# ---", source.index("def detail_view(ctx)"))]
        self.assertIn("BOM.detail_fit(", body)
        # the reduction note is the last warning, so the status line (which shows the last one) carries it
        self.assertLess(body.index("runs off the"), body.index("BOM.detail_reduced_text("))
        self.assertLess(body.index("BOM.detail_reduced_text("), body.index("HD._record(ctx, view)"))
        # the scale is chosen before the view is first recomputed, so it is never drawn at the old scale
        self.assertLess(body.index("BOM.detail_fit("), body.index("view.Scale = spec[\"scale\"]"))
        self.assertLess(body.index("view.Scale = spec[\"scale\"]"), body.index("H._recompute(ctx, view)"))


if __name__ == "__main__":
    unittest.main()
