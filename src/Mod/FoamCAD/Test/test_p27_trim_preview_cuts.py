# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3899 (PLAN-027 lane D5): Trim Surface's live preview draws where the tool cuts.

A Split piece looks the same as the face it came from, so a preview of the
pieces alone shows nothing. The trim report now carries the cut polylines
(edges two pieces share) and the Trim panel draws them with each preview.
Plain CPython: the kernel shapes are doubled.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_APP = types.ModuleType("FoamApp")
_APP.Console = types.SimpleNamespace(PrintMessage=lambda *a: None, PrintWarning=lambda *a: None,
                                     PrintError=lambda *a: None, PrintLog=lambda *a: None)
_STUBS = ModuleStubs({"FoamApp": _APP})

with _STUBS:
    from foamcad.cad import surface_utils  # noqa: E402
    from Gui import surface_readout as ro  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class _P:
    def __init__(self, *c):
        self.x, self.y, self.z = c


class _Line:
    pass


class _Edge:
    def __init__(self, name, a, b):
        self.name, self.Curve = name, _Line()
        self.Vertexes = [types.SimpleNamespace(Point=_P(*a)), types.SimpleNamespace(Point=_P(*b))]

    def isSame(self, other):
        return self.name == other.name

    def discretize(self, Number):  # noqa: N803 - FoamCAD API
        return [self.Vertexes[0].Point, self.Vertexes[-1].Point]


class TestCutLines(unittest.TestCase):
    def test_only_the_shared_edge_is_a_cut(self):
        cut = _Edge("cut", (0, 5, 0), (10, 5, 0))
        a = types.SimpleNamespace(Edges=[_Edge("a1", (0, 0, 0), (10, 0, 0)), cut])
        b = types.SimpleNamespace(Edges=[cut, _Edge("b1", (0, 10, 0), (10, 10, 0))])
        self.assertEqual(surface_utils.cut_lines([a, b]), [[(0, 5, 0), (10, 5, 0)]])

    def test_one_piece_has_no_cut_and_the_count_is_capped(self):
        self.assertEqual(surface_utils.cut_lines([types.SimpleNamespace(Edges=[_Edge("e", (0, 0, 0), (1, 0, 0))])]),
                         [])
        shared = [_Edge("s%d" % i, (i, 0, 0), (i, 1, 0)) for i in range(5)]
        pieces = [types.SimpleNamespace(Edges=shared), types.SimpleNamespace(Edges=shared)]
        self.assertEqual(len(surface_utils.cut_lines(pieces, limit=3)), 3)


class TestPreviewDraws(unittest.TestCase):
    def test_the_preview_result_gives_the_lines(self):
        art = types.SimpleNamespace(kind="trim_report", payload={"cut_lines": [[[0, 5, 0], [10, 5, 0]], [[1, 1, 1]]]})
        self.assertEqual(ro.trim_cut_lines(types.SimpleNamespace(artifacts=[art])), [[(0, 5, 0), (10, 5, 0)]])
        self.assertEqual(ro.trim_cut_lines(types.SimpleNamespace(artifacts=[])), [])
        self.assertEqual(ro.trim_cut_lines(None), [])

    def test_trim_draws_them_and_clears_them(self):
        text = (ROOT / "Gui" / "commands_surface.py").read_text(encoding="utf-8")
        start = text.index("class SurfaceTrim(")
        body = text[start:text.index("\nclass ", start + 10)]
        self.assertIn("ro.show(getattr(self, \"_doc\", \"\"), ro.CHANNEL_TRIM, ro.trim_cut_lines(result)", body)
        self.assertIn("ro.clear(self._doc, ro.CHANNEL_TRIM)", body)
        kernel = (ROOT / "foamcad" / "cad" / "surface_utils.py").read_text(encoding="utf-8")
        self.assertIn('"cut_lines": cut_lines(pieces.Faces)', kernel)


if __name__ == "__main__":
    unittest.main()
