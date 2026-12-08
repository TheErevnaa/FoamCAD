# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2187: `_seam_indices` finds seams from one pass over the faces, not one `ancestorsOfType` walk per edge.

Plain CPython with a fake shape; the real-shape parity (same 28 seams on the 2353-face pavilion as the old
per-edge walk, 169 s -> 0.6 s) is in the register row.
"""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # _module_stubs
from _module_stubs import ModuleStubs  # noqa: E402

# BUG-2453: the stand-ins are in sys.modules only while this module imports and runs
_STUBS = ModuleStubs({'FoamApp': types.ModuleType('FoamApp')})

with _STUBS:
    from foamcad.cad import handlers  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class FakeEdge:
    def __init__(self, name, degenerated=False, seam_of=()):
        self.name, self.Degenerated, self._seam_of = name, degenerated, set(seam_of)

    def isSeam(self, face):
        return face.name in self._seam_of

    def hashCode(self):  # BUG-4560: edges are placed by hashCode bucket and isSame, not findSubShape
        return hash(self.name)

    def isSame(self, other):
        return self is other


class FakeFace:
    def __init__(self, name, edges):
        self.name, self.Edges = name, edges


class FakeShape:
    def __init__(self, faces, edges):
        self.Faces, self.Edges = faces, edges
        self.walks = 0

    def findSubShape(self, edge):
        return ("Edge", self.Edges.index(edge) + 1)

    def ancestorsOfType(self, *_args):  # the slow API must not be used any more
        self.walks += 1
        raise AssertionError("ancestorsOfType walks the whole shape per edge")


class SeamIndicesTest(unittest.TestCase):
    def test_seams_come_from_the_faces_without_per_edge_walks(self):
        seam = FakeEdge("seam", seam_of=("cyl",))
        rim = FakeEdge("rim")
        flat_degenerate = FakeEdge("pole", degenerated=True, seam_of=("sph",))
        edges = [rim, seam, flat_degenerate]
        faces = [FakeFace("cyl", [seam, rim]), FakeFace("top", [rim]), FakeFace("sph", [flat_degenerate])]
        shape = FakeShape(faces, edges)
        self.assertEqual(handlers._seam_indices(shape), {2})
        self.assertEqual(shape.walks, 0)

    def test_an_edge_of_no_seam_face_is_not_a_seam(self):
        edge = FakeEdge("a", seam_of=("other",))
        shape = FakeShape([FakeFace("f", [edge])], [edge])
        self.assertEqual(handlers._seam_indices(shape), set())


if __name__ == "__main__":
    unittest.main()
