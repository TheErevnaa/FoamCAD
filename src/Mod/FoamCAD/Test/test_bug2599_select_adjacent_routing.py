# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2599: Select Touching Faces runs inline only on a small shape; a large one goes to a worker.

`SEM.SELECT_ADJACENT` is measured instant on a box, but its edge map costs 0.10-0.15 ms a face, so on the
2172-face pavilion it held the GUI thread 250-390 ms. The scheduler sizes the seed objects (`INSTANT_MAX_FACES`)
and routes anything larger or unsizable; the GUI applies a reply only while the picked faces are still the seeds,
and the last shape's neighbour map is reused. Plain CPython with fakes; the GUI helper is read from source.
"""
from __future__ import annotations

import ast
import os
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from foamcad.cfd import solver_prep  # noqa: E402
from foamcad.sched.scheduler import INSTANT_MAX_FACES, Scheduler, seed_objects  # noqa: E402
from test_sched_preview import _Executor, _Journal, _command  # noqa: E402

_GUI = Path(__file__).resolve().parents[1] / "Gui" / "commands_cfd_solver.py"
OP = "SEM.SELECT_ADJACENT"


class _Shape:
    def __init__(self, faces):
        self.faces = faces

    def countSubElements(self, kind):
        assert kind == "Face"
        return self.faces


class _Document:
    Name = "D"

    def __init__(self, **faces):
        self.objects = {name: types.SimpleNamespace(Shape=_Shape(count)) for name, count in faces.items()}

    def getObject(self, name):
        return self.objects.get(name)


class _Facade:
    def __init__(self, document):
        self.journal, self.head, self.document, self.scheduler = _Journal(), "r1", document, None


def _classify(document, **params):
    sched = Scheduler(_Facade(document), _Executor(), instant=lambda _op: True)
    return sched.classify(_command(OP, **params))


class ClassificationTests(unittest.TestCase):
    limit = INSTANT_MAX_FACES[OP]

    def test_limit_keeps_an_inline_run_near_50_ms(self):
        self.assertTrue(200 <= self.limit <= 350, self.limit)  # measured 0.10-0.15 ms a face

    def test_small_shape_runs_inline(self):
        self.assertEqual(_classify(_Document(Box=6), seed_faces=["Box.Face1"]), "instant")
        self.assertEqual(_classify(_Document(Box=self.limit), seed_faces=["D#Box.Face1"]), "instant")

    def test_large_shape_is_routed(self):
        self.assertEqual(_classify(_Document(Shell=2172), seed_faces=["Shell.Face7"]), "routed")
        self.assertEqual(_classify(_Document(Box=self.limit + 1), seed_faces=["Box.Face1"]), "routed")

    def test_one_large_seed_object_routes_the_whole_command(self):
        document = _Document(Box=6, Shell=2172)
        self.assertEqual(_classify(document, seed_faces=["Box.Face1", "Shell.Face2"]), "routed")

    def test_unsizable_seeds_are_routed(self):
        self.assertEqual(_classify(_Document(Box=6), region="sem-1"), "routed")         # a region seed
        self.assertEqual(_classify(_Document(Box=6), seed_faces=["Gone.Face1"]), "routed")
        self.assertEqual(_classify(None, seed_faces=["Box.Face1"]), "routed")           # no document

    def test_other_instant_ops_are_not_sized(self):
        sched = Scheduler(_Facade(None), _Executor(), instant=lambda _op: True)
        self.assertEqual(sched.classify(_command("SEM.SELECTION.SAVE", name="x")), "instant")

    def test_seed_objects_parse_like_naming_refs(self):
        ref = types.SimpleNamespace(object_name="Pad", subelement="Face2")
        self.assertEqual(seed_objects(["Doc#Body.Face3", "Box.Face1", ref]), {"Body", "Box", "Pad"})


def _adjacent_selection():
    tree = ast.parse(_GUI.read_text(encoding="utf-8"))
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "adjacent_selection"]
    namespace = {}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(_GUI), "exec"), namespace)
    return namespace["adjacent_selection"]


class StaleReplyTests(unittest.TestCase):
    payload = {"faces": ["Box.Face2", "Box.Face3"], "count": 2}

    def setUp(self):
        self.select = _adjacent_selection()

    def test_current_reply_selects_every_face_as_refs(self):
        refs = self.select(["Box.Face1"], ["Box.Face1"], "D", "D", self.payload)
        self.assertEqual(refs, [("D", "Box", "Face2"), ("D", "Box", "Face3")])

    def test_seed_order_does_not_matter(self):
        self.assertIsNotNone(self.select(["Box.Face1", "Box.Face4"], ["Box.Face4", "Box.Face1"], "D", "D",
                                         self.payload))

    def test_changed_selection_drops_the_reply(self):
        self.assertIsNone(self.select(["Box.Face1"], ["Box.Face5"], "D", "D", self.payload))
        self.assertIsNone(self.select(["Box.Face1"], [], "D", "D", self.payload))
        self.assertIsNone(self.select(["Box.Face1"], ["Box.Face1", "Box.Face5"], "D", "D", self.payload))

    def test_switched_document_drops_the_reply(self):
        self.assertIsNone(self.select(["Box.Face1"], ["Box.Face1"], "D", "E", self.payload))
        self.assertIsNone(self.select(["Box.Face1"], ["Box.Face1"], "D", None, self.payload))


class _Edge:
    def __init__(self, index):
        self.index = index


class _FakeShape:
    """Two faces sharing edge 2. `isSame` is identity, as two handles on one TShape."""

    def __init__(self):
        self.reads = 0

    @property
    def Faces(self):
        self.reads += 1
        return [types.SimpleNamespace(Edges=[_Edge(1), _Edge(2)]), types.SimpleNamespace(Edges=[_Edge(2), _Edge(3)])]

    def findSubShape(self, edge):
        return ("Edge", edge.index)

    def isSame(self, other):
        return other is self


class NeighbourCacheTests(unittest.TestCase):
    def setUp(self):
        solver_prep._NEIGHBOURS[0] = None

    def tearDown(self):
        solver_prep._NEIGHBOURS[0] = None

    def test_same_shape_reuses_the_map(self):
        shape = _FakeShape()
        first = solver_prep._face_neighbours(shape)
        self.assertEqual(first, {1: {2}, 2: {1}})
        self.assertIs(solver_prep._face_neighbours(shape), first)
        self.assertEqual(shape.reads, 1)

    def test_other_shape_is_recomputed(self):
        a, b = _FakeShape(), _FakeShape()
        solver_prep._face_neighbours(a)
        solver_prep._face_neighbours(b)
        self.assertEqual((a.reads, b.reads), (1, 1))
        self.assertIs(solver_prep._NEIGHBOURS[0][0], b)


if __name__ == "__main__":
    unittest.main()
