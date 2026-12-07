# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-027 CHK3: a hole or boss moved inside a plate is a change, not a D20 "no change" (BUG-4000).

direct_b2, direct_relations_a2 and direct_relations_q05 moved a hole by (20, 5) mm: the plate keeps its volume, area,
face count and bounding box, so `noop_refusal` called it "No change" and nothing was committed. Plain stand-ins; runs
without FoamCAD.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace

_MODULE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_MODULE))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

_APP = types.ModuleType("FoamApp")
_STUBS = ModuleStubs({"FoamApp": _APP})
with _STUBS:
    from foamcad.facade import dispatch  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class _P(SimpleNamespace):
    def __sub__(self, other):
        return _P(x=self.x - other.x, y=self.y - other.y, z=self.z - other.z)

    @property
    def Length(self):  # noqa: N802 - FoamApp.Vector spelling
        return (self.x ** 2 + self.y ** 2 + self.z ** 2) ** 0.5


class _Shape(SimpleNamespace):
    def isNull(self):
        return False


def _plate(hole_x, hole_y):
    """A 60 x 40 x 10 plate with a blind hole: only the hole's seam vertices depend on where it is."""
    corners = [(x, y, z) for x in (0, 60) for y in (0, 40) for z in (0, 10)]
    seam = [(hole_x + 4, hole_y, 4), (hole_x + 4, hole_y, 10)]
    box = SimpleNamespace(XMin=0, YMin=0, ZMin=0, XMax=60, YMax=40, ZMax=10, DiagonalLength=(60 ** 2 + 40 ** 2 + 100) ** 0.5)
    return _Shape(Faces=[1] * 8, Edges=[1] * 15, Volume=23698.4, Area=6800.0, BoundBox=box, Placement=(0, 0),
                  Vertexes=[SimpleNamespace(Point=_P(x=x, y=y, z=z)) for x, y, z in corners + seam])


class MovedFeature4000(unittest.TestCase):
    def test_moved_hole_is_a_change(self):
        self.assertEqual(dispatch.noop_refusal("DIRECT.MOVE.FACE", [("Holed", _plate(15, 20), _plate(35, 25))]), "")

    def test_unmoved_hole_is_still_no_change(self):
        self.assertIn("No change: Holed",
                      dispatch.noop_refusal("DIRECT.MOVE.FACE", [("Holed", _plate(15, 20), _plate(15, 20))]))

    def test_a_shape_without_vertices_is_judged_as_before(self):
        before, after = _plate(15, 20), _plate(15, 20)
        del before.Vertexes, after.Vertexes
        self.assertIn("No change", dispatch.noop_refusal("DIRECT.MOVE.FACE", [("Holed", before, after)]))


if __name__ == "__main__":
    unittest.main()
