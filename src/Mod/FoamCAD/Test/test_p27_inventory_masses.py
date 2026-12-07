"""BUG-3667: the inventory integrated every freeform body again on every call (71 s on the drone, 82 objects). A shape
that has not changed keeps its measured volume and centre, and a compound is integrated once for both."""
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import volume as volume_module  # noqa: E402
from foamcad.query import read_models  # noqa: E402


class _Shape:
    Orientation, ShapeType, Faces, Edges, Vertexes, Shells = "Forward", "Compound", (), (), (), ()
    BoundBox, Area = None, 1.0

    def __init__(self, tshape):
        self.tshape, self.Solids = tshape, (object(), object())

    def isEqual(self, other):  # noqa: N802 - Part API
        return self.tshape is other.tshape


def _v(x):
    return types.SimpleNamespace(x=x, y=0.0, z=0.0)


class InventoryMasses(unittest.TestCase):
    def setUp(self):
        read_models._MASSES.clear()
        self.addCleanup(read_models._MASSES.clear)
        self.doc = types.SimpleNamespace(Name="Doc")
        self.calls = []

        def props(shape):
            self.calls.append(shape)
            return [(2.0, _v(1.0), None), (6.0, _v(5.0), None)]

        for target, value in ((volume_module, {"solid_mass_properties": props}), (read_models, {"MASS_MIN_S": 0.0})):
            patcher = mock.patch.multiple(target, **value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def summary(self, tshape, document="own"):
        return read_models.shape_summary(_Shape(tshape), self.doc if document == "own" else document)

    def test_one_integration_gives_both_and_the_same_shape_is_not_measured_again(self):
        tshape = object()
        first, second = self.summary(tshape), self.summary(tshape)
        self.assertEqual((first["volume_mm3"], first["center_of_mass"]), (8.0, [4.0, 0.0, 0.0]))
        self.assertEqual(first, second)
        self.assertEqual(len(self.calls), 1)
        second["center_of_mass"][0] = 99
        self.assertEqual(self.summary(tshape)["center_of_mass"][0], 4.0)

    def test_a_changed_shape_is_measured(self):
        self.summary(object())
        self.summary(object())
        self.assertEqual(len(self.calls), 2)

    def test_a_closed_document_and_a_call_without_one_keep_nothing(self):
        tshape = object()
        self.summary(tshape, None)
        self.assertEqual(read_models._MASSES, [])
        self.summary(tshape)
        del self.doc.Name                       # a closed document refuses every attribute
        self.summary(tshape, None)
        self.assertEqual(read_models._MASSES, [])
        self.assertEqual(len(self.calls), 3)

    def test_bounded(self):
        for _ in range(read_models.MASS_LIMIT + 5):
            self.summary(object())
        self.assertEqual(len(read_models._MASSES), read_models.MASS_LIMIT)


if __name__ == "__main__":
    unittest.main()
