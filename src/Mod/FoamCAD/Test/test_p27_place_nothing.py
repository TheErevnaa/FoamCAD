"""BUG-3691: CAD.ASSEMBLY.PLACE with no position and no rotation refuses before it changes anything, so no
empty "Assembly Place" undo step is committed (plain CPython)."""

from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import features  # noqa: E402
from foamcad.cad.handlers import GeometryError  # noqa: E402
from foamcad.facade.dispatch import HandlerContext  # noqa: E402
from foamcad.facade.envelope import Actor, Command, Source  # noqa: E402
from foamcad.semantic.ids import IdKind, SemanticId  # noqa: E402


class _Obj:
    Name = Label = "Shaft"
    TypeId = "Part::Feature"

    def __init__(self):
        self.Placement = "unchanged"


class _Doc:
    Name = "Test"

    def __init__(self, obj):
        self.obj = obj

    def getObject(self, name):
        return self.obj if name == self.obj.Name else None


def _context(doc, **params):
    command = Command("CAD.ASSEMBLY.PLACE", Actor.USER, Source.API, SemanticId.new(IdKind.REVISION),
                      "place-test", params)
    return HandlerContext(command=command, revision=types.SimpleNamespace(body_inventory={}),
                          regions=types.SimpleNamespace(), policy=types.SimpleNamespace(), document=doc)


class PlaceNothing(unittest.TestCase):
    def test_no_position_no_rotation_refuses_unchanged(self):
        obj = _Obj()
        with self.assertRaises(GeometryError) as caught:
            features.assembly_place(_context(_Doc(obj), target="Shaft"))
        self.assertIn("nothing would move", str(caught.exception))
        self.assertEqual(obj.Placement, "unchanged")

    def test_a_given_position_goes_on_to_the_pose(self):
        obj = _Obj()
        reached = []
        original = features.place_pose
        features.place_pose = lambda *a, **k: reached.append(a) or (_ for _ in ()).throw(RuntimeError("posed"))
        try:
            with self.assertRaisesRegex(RuntimeError, "posed"):
                features.assembly_place(_context(_Doc(obj), target="Shaft", position=[1, 2, 3]))
        finally:
            features.place_pose = original
        self.assertEqual(len(reached), 1)


if __name__ == "__main__":
    unittest.main()
