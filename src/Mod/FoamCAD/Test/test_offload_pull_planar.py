# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2181: DIRECT.PULL.PLANAR as an offloadable shape task (plain CPython, fakes; the live path is
`offload_pull_planar_native_check`)."""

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
    from foamcad.cad import offload_tasks as tasks  # noqa: E402
    from foamcad.cad.offload_result import PrecomputedResult  # noqa: E402
    from foamcad.direct import handlers as direct_handlers, stack  # noqa: E402
    from foamcad.facade.envelope import Actor, Command, Quantity, Source  # noqa: E402
setUpModule, tearDownModule = _STUBS.install, _STUBS.remove


class FakeShape:
    def __init__(self, faces=10, solids=1, name="s", log=None, fail_nary=False):
        self.Faces = list(range(faces))
        self.Solids = [object()] * solids
        self.name, self.log, self.fail_nary = name, log if log is not None else [], fail_nary

    def isNull(self):
        return False

    def countElement(self, kind):
        return len(self.Faces) if kind == "Face" else 0

    def isSame(self, other):
        return other is self

    def isPartner(self, other):
        return other is self

    def fuse(self, other):
        return self._op("fuse", other)

    def cut(self, other):
        return self._op("cut", other)

    def _op(self, kind, other):
        if isinstance(other, list):
            if self.fail_nary:
                raise RuntimeError("n-ary failed")
            self.log.append((kind, len(other)))
        else:
            self.log.append((kind, 1))
        return self


class FakeDoc:
    Name = "Doc"

    def __init__(self, shape):
        self.obj = types.SimpleNamespace(Name="Plate", Shape=shape)

    def getObject(self, name):
        return self.obj if name == "Plate" else None


def pull(**params):
    params.setdefault("base", "Plate")
    params.setdefault("faces", [2, 3])
    params.setdefault("distance", Quantity(5, "mm"))
    return Command(command_id="DIRECT.PULL.PLANAR", actor=Actor.USER, source=Source.GUI,
                   expected_revision="r0", idempotency_key="k", params=params)


class DescribePullTest(unittest.TestCase):
    def setUp(self):
        self.doc = FakeDoc(FakeShape())

    def test_plain_pull_of_explicit_faces_is_a_task(self):
        task = tasks.describe(self.doc, pull())
        self.assertEqual((task.type_id, task.base, task.tools, task.refine), ("Direct::PullPlanar", "Plate", [], False))
        self.assertEqual(task.params, {"faces": [2, 3], "distance_mm": 5.0})
        self.assertEqual(tasks.ShapeTask.from_json(task.to_json()).params, task.params)
        self.assertNotIn("pull_direction_ok", tasks.ATTESTS[task.type_id])  # one rule: stack.check_pull_material
        self.assertEqual(tasks.OFFLOAD_TYPES[task.type_id], "Pull")

    def test_what_the_worker_does_not_do_stays_in_process(self):
        for params in (dict(thickness=Quantity(2, "mm")), dict(result_policy="new_body"), dict(faces=None, seed=2),
                       dict(faces=[99]), dict(distance=Quantity(0, "mm"))):
            with self.assertRaises(tasks.OffloadRefused, msg=params):
                tasks.describe(self.doc, pull(**params))

    def test_a_multi_solid_base_is_refused(self):
        self.doc.obj.Shape = FakeShape(solids=2)
        with self.assertRaises(tasks.OffloadRefused):
            tasks.describe(self.doc, pull())

    def test_auto_wanted_counts_the_base_faces_only(self):
        self.assertFalse(tasks.auto_wanted(self.doc, pull()))
        self.doc.obj.Shape = FakeShape(faces=900)
        self.assertTrue(tasks.auto_wanted(self.doc, pull()))


class SlabBooleanTest(unittest.TestCase):
    def test_many_slabs_are_one_boolean(self):
        solid = FakeShape()
        stack._apply_slabs(solid, [object(), object(), object()], True)
        stack._apply_slabs(solid, [object(), object()], False)
        self.assertEqual(solid.log, [("fuse", 3), ("cut", 2)])

    def test_a_failed_nary_boolean_falls_back_to_one_at_a_time(self):
        solid = FakeShape(fail_nary=True)
        stack._apply_slabs(solid, [object(), object()], False)
        self.assertEqual(solid.log, [("cut", 1), ("cut", 1)])

    def test_one_slab_is_a_plain_boolean(self):
        solid = FakeShape()
        stack._apply_slabs(solid, [object()], True)
        self.assertEqual(solid.log, [("fuse", 1)])


class PlacedShape:
    """A shape seen through a new identity location: isSame only for itself, isPartner for the same TShape."""

    def __init__(self, tshape, x=0.0, orientation="Forward"):
        self.tshape, self.Orientation = tshape, orientation
        matrix = (1.0, 0.0, 0.0, x, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0)
        self.Placement = types.SimpleNamespace(toMatrix=lambda: types.SimpleNamespace(A=matrix))

    def isSame(self, other):
        return other is self

    def isPartner(self, other):
        return other.tshape == self.tshape


class SeedTest(unittest.TestCase):
    def tearDown(self):
        stack._PRECHECKED[0] = None

    def test_a_seeded_result_is_taken_once_for_the_same_shape_targets_and_distance(self):
        base, result = FakeShape(), object()
        stack.seed_prechecked(base, ["Face2", "Face3"], 5, result)
        self.assertIs(stack._take_prechecked(base, ["Face2", "Face3"], 5.0), result)
        self.assertIsNone(stack._take_prechecked(base, ["Face2", "Face3"], 5.0))

    def test_a_different_distance_is_not_taken(self):
        base = FakeShape()
        stack.seed_prechecked(base, ["Face2"], 5, object())
        self.assertIsNone(stack._take_prechecked(base, ["Face2"], 6.0))

    def test_the_same_tshape_under_an_equal_new_location_is_taken(self):
        # BUG-2403: the preview clone's node sees its base under a new identity location; isSame says no
        base, result = PlacedShape("t"), object()
        stack.seed_prechecked(base, ["Face2"], 5, result)
        self.assertIs(stack._take_prechecked(PlacedShape("t"), ["Face2"], 5.0), result)

    def test_the_same_tshape_moved_or_reversed_is_not_taken(self):
        for other in (PlacedShape("t", x=1e-12), PlacedShape("t", orientation="Reversed"), PlacedShape("u")):
            stack.seed_prechecked(PlacedShape("t"), ["Face2"], 5, object())
            self.assertIsNone(stack._take_prechecked(other, ["Face2"], 5.0))


class MatchTest(unittest.TestCase):
    def _result(self, valid=True):
        task = tasks.describe(FakeDoc(FakeShape()), pull())
        return PrecomputedResult("dir", task, {"ok": True, "valid": valid, "solids": [[1.0, 1.0]],
                                               "invariants": {"pull_direction_ok": True}})

    def test_matches_only_the_staged_faces_and_distance(self):
        pre, base = self._result(), types.SimpleNamespace(Name="Plate")
        self.assertTrue(pre.matches_pull(base, [2, 3], 5.0))
        self.assertFalse(pre.matches_pull(base, [2], 5.0))
        self.assertFalse(pre.matches_pull(base, [2, 3], -5.0))
        self.assertFalse(pre.matches_pull(types.SimpleNamespace(Name="Other"), [2, 3], 5.0))
        self.assertTrue(pre.usable()[0])

    def test_a_broken_direction_invariant_is_not_usable(self):
        pre = self._result()
        pre.payload["invariants"] = {"pull_direction_ok": False}
        self.assertFalse(pre.usable()[0])

    def test_validity_is_trusted_only_for_the_attested_shape(self):
        pre, shape = self._result(), FakeShape()
        pre.shape = shape
        self.assertTrue(direct_handlers._attested_shape(pre, types.SimpleNamespace(Shape=shape)))
        self.assertFalse(direct_handlers._attested_shape(pre, types.SimpleNamespace(Shape=FakeShape())))
        pre.payload["valid"] = False
        self.assertFalse(direct_handlers._attested_shape(pre, types.SimpleNamespace(Shape=shape)))


if __name__ == "__main__":
    unittest.main()
