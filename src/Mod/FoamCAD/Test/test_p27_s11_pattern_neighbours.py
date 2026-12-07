# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4474 (QRUN-20261203-ERE3-B): Linear, Circular and Driven Pattern took 18-22 s from armed to panel on the
2172-face pavilion, 17-20 s of it in `_feature_around`, which read every face's edges and outer outline again for
each face it grew to. The neighbours of a face now come from one bounding box per face; only faces whose boxes hold
an edge's end points are asked, by sub-shape lookup in the larger face, and only a face with an inner outline has
its outline read. These fakes fail the test on any read of a face far from the picked one."""
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from _module_stubs import ModuleStubs  # noqa: E402

_STUBS = ModuleStubs({"FoamApp": mock.MagicMock(), "FoamGui": mock.MagicMock()})
with _STUBS:
    from Gui import commands  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


def _edge(*points):
    edge = types.SimpleNamespace(Vertexes=[types.SimpleNamespace(Point=types.SimpleNamespace(x=x, y=y, z=z),
                                                                 Tolerance=1e-7) for x, y, z in points])
    edge.isSame = lambda other, me=edge: other is me
    edge.hashCode = lambda me=edge: id(me)
    return edge


class _Face:
    """A face that records which of its edge lists were read; `far` faces refuse it."""

    def __init__(self, edges, outer, box, far=False):
        self._edges, self._outer, self.far = edges, outer, far
        self.BoundBox = types.SimpleNamespace(XMin=box[0], YMin=box[1], ZMin=box[2], XMax=box[3], YMax=box[4],
                                              ZMax=box[5])
        self.reads = []

    def _read(self, what):
        if self.far:
            raise AssertionError("read %s of a face far from the pick" % what)
        self.reads.append(what)

    @property
    def Edges(self):
        self._read("Edges")
        return self._edges

    @property
    def OuterWire(self):
        self._read("OuterWire")
        return types.SimpleNamespace(Edges=self._outer)

    def countElement(self, kind):
        return len(self._edges) if kind == "Edge" else 1 + (len(self._outer) < len(self._edges))

    def findSubShape(self, some):
        return [("Edge", next((i for i, e in enumerate(self._edges, 1) if e is x), 0)) for x in some]


def _drilled_plate(far_faces=40, rim_edges=200):
    """A plate face with a blind hole (wall + drill-tip cone) and `rim_edges` other edges, plus `far_faces` faces
    of the rest of the body well away from it."""
    rim, tip, seam, apex = _edge((1, 0, 0)), _edge((1, 0, -2)), _edge((1, 0, 0), (1, 0, -2)), _edge((0, 0, -3))
    others = [_edge((10 + i, 0, 0), (11 + i, 0, 0)) for i in range(rim_edges)]
    plate = _Face(others + [rim], others, (-1, -1, 0, 300, 1, 0))       # the hole opens into it (rim inside)
    wall = _Face([rim, seam, tip], [rim, seam, tip], (-1, -1, -2, 1, 1, 0))
    cone = _Face([tip, apex], [tip, apex], (-1, -1, -3, 1, 1, -2))
    far = []
    for i in range(far_faces):
        a, b = _edge((1000 + i, 0, 0), (1001 + i, 0, 0)), _edge((1000 + i, 5, 0), (1001 + i, 5, 0))
        far.append(_Face([a, b], [a, b], (1000 + i, 0, 0, 1001 + i, 5, 0), far=True))
    return types.SimpleNamespace(Faces=[plate, wall, cone] + far), plate, wall, cone


class FeatureGrowthReadsOnlyTheNeighbours(unittest.TestCase):
    def test_the_tip_cone_grows_to_its_hole_without_reading_far_faces(self):
        shape, plate, wall, cone = _drilled_plate()
        near = commands._FaceNeighbours(shape)
        self.assertFalse(commands._face_opens_into_others(near, 3))
        self.assertEqual(commands._feature_around(shape, 3, near), [2, 3])

    def test_the_wall_opens_into_the_plate(self):
        shape, plate, _wall, _cone = _drilled_plate()
        self.assertTrue(commands._face_opens_into_others(commands._FaceNeighbours(shape), 2))
        self.assertIn("OuterWire", plate.reads)

    def test_a_many_edged_face_is_looked_up_not_listed(self):
        shape, plate, _wall, cone = _drilled_plate()
        near = commands._FaceNeighbours(shape)
        list(near.around(3))  # the cone: beside the wall only
        self.assertEqual(plate.reads, [])
        self.assertEqual(cone.reads, ["Edges"])

    def test_faces_without_an_inner_outline_never_read_it(self):
        shape, _plate, wall, cone = _drilled_plate()
        commands._feature_around(shape, 3)
        self.assertNotIn("OuterWire", wall.reads + cone.reads)

    def test_feature_face_picks_shares_one_neighbour_map(self):
        import inspect  # noqa: PLC0415

        source = inspect.getsource(commands.feature_face_picks)
        self.assertEqual(source.count("_FaceNeighbours(shape, every)"), 1)
        self.assertIn("else _feature_around(shape, faces[0], near)", source)


if __name__ == "__main__":
    unittest.main()
