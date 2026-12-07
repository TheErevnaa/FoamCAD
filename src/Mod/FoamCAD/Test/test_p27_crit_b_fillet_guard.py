# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3756: a Fillet on the pavilion's 242 m roof ridge (a B-spline edge) ran 10+ minutes in OCCT without a result.
Measured: the same ridge scaled to 24.2 m fillets in 0.08 s, at 36 m and above it never finishes. A Part::Fillet whose
picked free-form edge is longer than FREEFORM_FILLET_MAX_MM is refused at once, naming the edge. Plain CPython.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from foamcad.cad import handlers  # noqa: E402


class BSplineCurve:
    pass


class Line:
    pass


class Edge:
    def __init__(self, curve, length):
        self.Curve, self.Length = curve, length


class Shape:
    def __init__(self, *edges):
        self.Edges = list(edges)


SHAPE = Shape(Edge(BSplineCurve(), 5400.0), Edge(Line(), 900000.0), Edge(BSplineCurve(), 242211.0))


class Guard(unittest.TestCase):
    def test_the_limit_sits_between_the_measured_finish_and_hang(self):
        self.assertGreater(handlers.FREEFORM_FILLET_MAX_MM, 24221.1)
        self.assertLess(handlers.FREEFORM_FILLET_MAX_MM, 36300.0)

    def test_a_long_freeform_edge_is_named(self):
        self.assertEqual(handlers._endless_fillet_edges(SHAPE, [1, 2, 3]), [(3, 242211.0)])

    def test_short_freeform_and_long_straight_edges_pass(self):
        self.assertEqual(handlers._endless_fillet_edges(SHAPE, [1, 2]), [])

    def test_an_unreadable_edge_is_left_to_the_fillet(self):
        self.assertEqual(handlers._endless_fillet_edges(SHAPE, [9]), [])

    def test_the_refusal_is_plain(self):
        text = handlers._endless_fillet_text("CAD.FILLET", "ShellPlain", [(8, 242211.0)])
        self.assertIn("Edge8 (242.2 m)", text)
        self.assertIn("is a free-form edge longer than 25 m", text)
        self.assertIn("not started", text)
        self.assertIn("Split", text)

    def test_blend_checks_before_the_recompute(self):
        source = Path(handlers.__file__).read_text(encoding="utf-8")
        body = source[source.index("def _blend("):]
        self.assertLess(body.index("_endless_fillet_edges(base.Shape, indices)"), body.index("from . import partdesign"))
        self.assertIn('if type_id == "Part::Fillet":', body[:body.index("from . import partdesign")])


if __name__ == "__main__":
    unittest.main()
