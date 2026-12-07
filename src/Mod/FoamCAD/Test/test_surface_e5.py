# SPDX-License-Identifier: LGPL-2.1-or-later
"""E5 (surfaces): the pure parts of the E5 changes (no FoamCAD).

- BUG-1060: a click on the face becomes a (u, v) fraction of the face's parameter box, and the clicked list
  is what Curve on Surface sends;
- BUG-1063: the tolerance report's histogram buckets the measured gaps like the tolerances.
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from Gui import surface_d5_params as p5  # noqa: E402
from foamcad.cad import tolerance_report as tr  # noqa: E402


class ClickToUV(unittest.TestCase):
    def test_fraction_of_the_parameter_box(self):
        self.assertEqual(p5.uv_fraction((5.0, 30.0), (0.0, 10.0, 20.0, 40.0)), (0.5, 0.5))

    def test_clamped_to_the_box(self):
        self.assertEqual(p5.uv_fraction((-1.0, 50.0), (0.0, 10.0, 20.0, 40.0)), (0.0, 1.0))

    def test_degenerate_box_is_zero(self):
        self.assertEqual(p5.uv_fraction((3.0, 3.0), (3.0, 3.0, 0.0, 1.0)), (0.0, 1.0))

    def test_clicked_list_is_sent_as_uv(self):
        text = "; ".join("%.4f, %.4f" % p5.uv_fraction(uv, (0, 1, 0, 1)) for uv in ((0.1, 0.2), (0.7, 0.9)))
        out = p5.on_surface([("S", "Face1", None)], {"uv": text, "closed": False})
        self.assertEqual(out["uv"], [[0.1, 0.2], [0.7, 0.9]])


class GapHistogram(unittest.TestCase):
    def test_measured_gaps_bucket_like_tolerances(self):
        rows = tr.histogram([0.0, 5e-6, 0.05, 2.0])
        self.assertEqual([r["edges"] for r in rows], [1, 1, 0, 0, 0, 1, 1])

    def test_search_distance_scales_with_the_limit(self):
        self.assertEqual(tr.GAP_SEARCH_FACTOR * 0.01, 1.0)


if __name__ == "__main__":
    unittest.main()
