# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2187: CAD.FILLET as an offloadable shape task (plain CPython, fakes; the live path is
`offload_fillet_native` in the native wave)."""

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
    from foamcad.cad import handlers, offload_tasks as tasks  # noqa: E402
    from foamcad.cad.offload_result import PrecomputedResult  # noqa: E402
    from foamcad.facade.envelope import Actor, Command, Quantity, Source  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class FakeEdge:
    Degenerated = False

    def isSeam(self, _face):
        return False

    def isSame(self, other):
        return other is self


class FakeFace:
    def __init__(self, edges):
        self.Edges = edges


class FakeShape:
    def __init__(self, edges=5):
        self.Edges = [FakeEdge() for _ in range(edges)]
        self.Faces = [FakeFace(self.Edges)]

    def isNull(self):
        return False

    def findSubShape(self, edge):
        return ("Edge", self.Edges.index(edge) + 1)

    def countElement(self, kind):
        return len(self.Edges if kind == "Edge" else self.Faces)

    def getElement(self, name):
        return self.Edges[int(name[len("Edge"):]) - 1]


class FakeDoc:
    Name = "Doc"

    def __init__(self, shape):
        self.obj = types.SimpleNamespace(Name="Res", Shape=shape)

    def getObject(self, name):
        return self.obj if name == "Res" else None


def fillet(**params):
    params.setdefault("base", "Res")
    return Command(command_id="CAD.FILLET", actor=Actor.USER, source=Source.GUI, expected_revision="r0",
                   idempotency_key="k", params=params)


class DescribeFilletTest(unittest.TestCase):
    def setUp(self):
        self.doc = FakeDoc(FakeShape())

    def test_constant_radius_on_explicit_edges_is_a_task(self):
        task = tasks.describe(self.doc, fillet(edges=[1, 3], radius=Quantity(0.4, "mm")))
        self.assertEqual((task.type_id, task.base, task.tools, task.refine), ("Part::Fillet", "Res", [], False))
        self.assertEqual(task.params, {"edges": [1, 3], "radius_mm": 0.4})
        again = tasks.ShapeTask.from_json(task.to_json())
        self.assertEqual(again.params, task.params)

    def test_what_the_worker_does_not_do_stays_in_process(self):
        for params in (dict(edges=[1], radius=Quantity(1, "mm"), rows=[{}]), dict(faces=[1], radius=Quantity(1, "mm")),
                       dict(radius=Quantity(1, "mm")), dict(edges=[99], radius=Quantity(1, "mm")),
                       dict(edges=[1], radius=Quantity(0, "mm"))):
            with self.assertRaises(tasks.OffloadRefused, msg=params):
                tasks.describe(self.doc, fillet(**params))

    def test_a_seam_edge_is_refused_before_any_worker_starts(self):
        self.doc.obj.Shape.Edges[1].isSeam = lambda _face: True
        with self.assertRaises(tasks.OffloadRefused):
            tasks.describe(self.doc, fillet(edges=[2], radius=Quantity(1, "mm")))

    def test_only_the_picked_edges_are_looked_at(self):
        # BUG-2593: describe runs on the owner thread; the whole-shape seam scan took 7 s of a loaded submit.
        shape = self.doc.obj.Shape
        shape.Edges[3].isSeam = lambda _face: True  # a seam elsewhere does not refuse the pick
        task = tasks.describe(self.doc, fillet(edges=[1], radius=Quantity(1, "mm")))
        self.assertEqual(task.params["edges"], [1])

    def test_a_seam_of_a_face_that_does_not_hold_the_edge_is_not_a_seam(self):
        stray = FakeEdge()
        stray.isSeam = lambda _face: True
        shape = self.doc.obj.Shape
        shape.Faces[0].Edges = list(shape.Edges)
        shape.Edges.append(stray)  # Edge6: in the shape, held by no face in its Faces
        task = tasks.describe(self.doc, fillet(edges=[6], radius=Quantity(1, "mm")))
        self.assertEqual(task.params["edges"], [6])

    def test_a_degenerated_edge_is_not_a_seam(self):
        pole = self.doc.obj.Shape.Edges[1]
        pole.Degenerated, pole.isSeam = True, (lambda _face: True)
        self.assertEqual(tasks.describe(self.doc, fillet(edges=[2], radius=Quantity(1, "mm"))).params["edges"], [2])

    def test_only_the_base_counts_for_the_auto_size_rule(self):
        self.doc.obj.Shape.countElement = lambda _kind: 400
        self.assertTrue(tasks.auto_wanted(self.doc, fillet(edges=[1], radius=Quantity(1, "mm"))))
        self.doc.obj.Shape.countElement = lambda _kind: 10
        self.assertFalse(tasks.auto_wanted(self.doc, fillet(edges=[1], radius=Quantity(1, "mm"))))


    def test_a_junction_round_is_offloaded_whatever_the_model_size(self):
        # BUG-2263/2274: three or more explicit edges run in the killable worker, small model or not.
        self.doc.obj.Shape.countElement = lambda _kind: 10
        self.assertFalse(tasks.auto_wanted(self.doc, fillet(edges=[1, 2], radius=Quantity(1, "mm"))))
        self.assertTrue(tasks.auto_wanted(self.doc, fillet(edges=[1, 2, 3], radius=Quantity(1, "mm"))))


class MatchesBlendTest(unittest.TestCase):
    def test_matches_only_the_same_base_edges_and_radius(self):
        task = tasks.ShapeTask("CAD.FILLET", "Part::Fillet", "Res", [], 0.0, False,
                               params={"edges": [1, 3], "radius_mm": 0.4})
        pre = PrecomputedResult("dir", task, {})
        base = types.SimpleNamespace(Name="Res")
        self.assertTrue(pre.matches_blend(base, [1, 3], 0.4))
        self.assertFalse(pre.matches_blend(base, [1], 0.4))
        self.assertFalse(pre.matches_blend(base, [1, 3], 0.5))
        self.assertFalse(pre.matches_blend(types.SimpleNamespace(Name="Other"), [1, 3], 0.4))

    def test_the_handler_takes_a_result_only_for_a_fillet(self):
        ctx = types.SimpleNamespace(precomputed=None, warnings=[], command=fillet(edges=[1], radius=Quantity(1, "mm")))
        self.assertIsNone(handlers._offered_blend(ctx, "Part::Fillet", types.SimpleNamespace(Name="Res"), [1], 1.0))
        self.assertIsNone(handlers._offered_blend(ctx, "Part::Chamfer", types.SimpleNamespace(Name="Res"), [1], 1.0))


if __name__ == "__main__":
    unittest.main()
