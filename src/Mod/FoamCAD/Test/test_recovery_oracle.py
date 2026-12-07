# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 N9-03: the shared recovery oracle detects content differences (fake documents, no FoamCAD)."""

import copy
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.support import recovery_oracle as oracle  # noqa: E402


class _Box:
    XMin = YMin = ZMin = 0.0
    XMax = YMax = ZMax = 1.0


class _Shape:
    def __init__(self, solids=1, faces=6, volume=1.0, null=False):
        self.Solids, self.Shells = [0] * solids, [0] * solids
        self.Faces, self.Edges = [0] * faces, [0] * 12
        self.Volume, self.Area, self.BoundBox, self._null = volume, 6.0, _Box(), null

    def isNull(self):
        return self._null


class _Obj:
    TypeId = "Part::Feature"

    def __init__(self, name, label, shape=None, props=None):
        self.Name, self.Label = name, label
        self._props = dict(props or {})
        self.PropertiesList = list(self._props)
        if shape is not None:
            self.Shape = shape

    def __getattr__(self, item):
        try:
            return self.__dict__["_props"][item][2]
        except KeyError:
            raise AttributeError(item) from None

    def getGroupOfProperty(self, name):
        return self._props[name][0]

    def getTypeIdOfProperty(self, name):
        return self._props[name][1]


class _Doc(_Obj):
    def __init__(self, objects, props=None):
        super().__init__("Doc", "Doc", None, props)
        self.Objects = objects


def _doc(volume=1.0, faces=6, label="Box", tag="steel", solids=1):
    box = _Obj("Box", label, _Shape(solids, faces, volume),
               {"Material": ("FoamCAD", "App::PropertyString", tag),
                "Width": ("Base", "App::PropertyFloat", 2.5)})
    return _Doc([box], {"Revision": ("FoamCAD Revision", "App::PropertyString", "r3")})


class RecoveryOracleTest(unittest.TestCase):
    def test_identical_documents_compare_equal(self):
        self.assertEqual(oracle.compare(oracle.snapshot(_doc()), oracle.snapshot(_doc())), [])

    def test_geometry_and_metadata_differences_are_named(self):
        base = oracle.snapshot(_doc())
        for kwargs, needle in ((dict(volume=2.0), "geometry.volume"), (dict(faces=7), "geometry.faces"),
                               (dict(solids=2), "geometry.solids"), (dict(label="Other"), "Box.label"),
                               (dict(tag="alu"), "tags.Material")):
            diffs = oracle.compare(base, oracle.snapshot(_doc(**kwargs)))
            self.assertTrue(any(needle in d for d in diffs), (kwargs, diffs))

    def test_missing_and_extra_objects(self):
        base = oracle.snapshot(_doc())
        empty = oracle.snapshot(_Doc([]))
        self.assertTrue(any("missing" in d for d in oracle.compare(base, empty)))
        self.assertTrue(any("unexpected" in d for d in oracle.compare(empty, base)))

    def test_document_tags_and_null_shape(self):
        a, b = oracle.snapshot(_doc()), oracle.snapshot(_doc())
        b["document_tags"]["Revision"] = "r4"
        self.assertTrue(any("document.tags.Revision" in d for d in oracle.compare(a, b)))
        null = _doc()
        null.Objects[0].Shape = _Shape(null=True)
        self.assertTrue(oracle.compare(a, oracle.snapshot(null)))

    def test_tolerance_and_json_round_trip(self):
        a = oracle.snapshot(_doc(volume=1.0))
        b = copy.deepcopy(a)
        b["objects"]["Box"]["geometry"]["volume"] = 1.0 + 1e-9
        self.assertEqual(oracle.compare(a, b), [])
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "s.json")
            oracle.save_snapshot(a, path)
            self.assertEqual(oracle.compare(a, oracle.load_snapshot(path)), [])

    def test_assert_recovered_raises(self):
        with self.assertRaises(AssertionError):
            oracle.assert_recovered(oracle.snapshot(_doc()), _doc(volume=3.0))
        oracle.assert_recovered(oracle.snapshot(_doc()), _doc())


if __name__ == "__main__":
    unittest.main()
