# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4501: a press skips the coplanar pick-all when no open document holds a surface.

BUG-3807's press ran ``view.getObjectsInfo`` (every body under the pointer) on each plain click on a face; on the
2000-body assembly that was 23-116 ms a press, and no tie was possible there: ``coplanar_choice`` needs a
surface's face among the hits. ``SheetIndex`` answers "is there any surface?" from each document's objects read
once, then only the objects reported changed.
"""
import random
import sys
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent / "Gui"))

from gestures import SheetIndex, _shape_is_sheet, coplanar_choice, is_datum  # noqa: E402


class _Obj:
    def __init__(self, name, sheet=False):
        self.Name = name
        self.sheet = sheet


class _Doc:
    def __init__(self, *objects):
        self.objects = {obj.Name: obj for obj in objects}

    @property
    def Objects(self):  # noqa: N802 - FoamCAD API
        return list(self.objects.values())

    def getObject(self, name):  # noqa: N802 - FoamCAD API
        return self.objects.get(name)


class _Reads:
    def __init__(self):
        self.names = []

    def __call__(self, obj):
        self.names.append(obj.Name)
        return obj.sheet


class TestSheetIndex(unittest.TestCase):
    def test_no_document_no_surface(self):
        self.assertFalse(SheetIndex().any_sheet({}, _Reads()))

    def test_solids_only_read_once(self):
        index, reads = SheetIndex(), _Reads()
        docs = {"A": _Doc(*(_Obj("Body%d" % i) for i in range(2000)))}
        self.assertFalse(index.any_sheet(docs, reads))
        self.assertEqual(len(reads.names), 2000)
        for _ in range(5):  # later presses read nothing
            self.assertFalse(index.any_sheet(docs, reads))
        self.assertEqual(len(reads.names), 2000)

    def test_a_changed_object_is_read_again(self):
        index, reads = SheetIndex(), _Reads()
        doc = _Doc(_Obj("Box"), _Obj("Plane"))
        self.assertFalse(index.any_sheet({"A": doc}, reads))
        doc.objects["Plane"].sheet = True  # its Shape became a face
        index.changed("A", "Plane")
        del reads.names[:]
        self.assertTrue(index.any_sheet({"A": doc}, reads))
        self.assertEqual(reads.names, ["Plane"])
        doc.objects["Plane"].sheet = False
        index.changed("A", "Plane")
        self.assertFalse(index.any_sheet({"A": doc}, reads))

    def test_created_and_deleted_objects(self):
        index, reads = SheetIndex(), _Reads()
        doc = _Doc(_Obj("Box"))
        self.assertFalse(index.any_sheet({"A": doc}, reads))
        doc.objects["Sheet"] = _Obj("Sheet", sheet=True)
        index.changed("A", "Sheet")
        self.assertTrue(index.any_sheet({"A": doc}, reads))
        del doc.objects["Sheet"]
        index.changed("A", "Sheet")
        self.assertFalse(index.any_sheet({"A": doc}, reads))

    def test_documents_open_close_and_reopen(self):
        index, reads = SheetIndex(), _Reads()
        solid = _Doc(_Obj("Box"))
        surface = _Doc(_Obj("Plane", sheet=True))
        self.assertFalse(index.any_sheet({"A": solid}, reads))
        self.assertTrue(index.any_sheet({"A": solid, "B": surface}, reads))
        self.assertFalse(index.any_sheet({"A": solid}, reads))  # B closed
        reopened = _Doc(_Obj("Plane", sheet=True))
        self.assertTrue(index.any_sheet({"A": reopened}, reads))  # A closed, a surface document reopened as A
        self.assertIn("Plane", index.known["A"][1])

    def test_a_change_in_an_unread_document_is_harmless(self):
        index, reads = SheetIndex(), _Reads()
        index.changed("Gone", "Box")
        self.assertFalse(index.any_sheet({"A": _Doc(_Obj("Box"))}, reads))
        self.assertEqual(index.stale, set())


class TestThePretestIsExact(unittest.TestCase):
    """Without a surface coplanar_choice never ties, so skipping the pick-all changes no click (BUG-3807 kept)."""

    def test_no_surface_never_ties_and_a_surface_still_can(self):
        rng = random.Random(4501)
        for _ in range(500):
            owners = [("D", "O%d" % rng.randrange(4)) for _ in range(rng.randrange(1, 6))]
            hits = [(owner, "Face%d" % rng.randrange(1, 7), (0.0, 0.0, rng.choice((0.0, 0.0, 5.0))))
                    for owner in owners]
            hits.sort(key=lambda hit: hit[2][2])
            self.assertIsNone(coplanar_choice(hits, lambda i: False))
        tie = [(("D", "Box"), "Face6", (5.0, 5.0, 20.0)), (("D", "Sheet"), "Face1", (5.0, 5.0, 20.0))]
        self.assertEqual(coplanar_choice(tie, lambda i: i == 1), 1)
        index = SheetIndex()
        docs = {"D": _Doc(_Obj("Box"), _Obj("Sheet", sheet=True))}
        self.assertTrue(index.any_sheet(docs, lambda obj: obj.sheet))  # the BUG-3807 scene still runs the pick-all


class _Shape:
    def __init__(self, faces, solids):
        self.counts = {"Face": faces, "Solid": solids}

    def isNull(self):  # noqa: N802 - FoamCAD API
        return False

    def countElement(self, kind):  # noqa: N802 - FoamCAD API
        return self.counts[kind]


class _Typed:
    def __init__(self, name, faces, solids, *types):
        self.Name, self.Shape, self.types = name, _Shape(faces, solids), types

    def isDerivedFrom(self, type_id):  # noqa: N802 - FoamCAD API
        return type_id in self.types


class TestDatumPlanesAreNotSurfaces(unittest.TestCase):
    """Run 5 probe 17: the 2000-body document's only "surfaces" were its origin's XY/XZ/YZ planes (App::Plane,
    one face each), so the pre-test was always true and the pick-all ran on every press."""

    def test_datums_are_not_surfaces(self):
        self.assertTrue(is_datum(_Typed("XY_Plane", 1, 0, "App::Plane", "App::DatumElement")))
        self.assertTrue(is_datum(_Typed("DatumPlane", 1, 0, "PartDesign::Plane", "Part::Datum")))
        self.assertFalse(is_datum(_Typed("Sheet", 1, 0, "Part::Feature")))
        self.assertFalse(is_datum(object()))  # no isDerivedFrom: not a datum

    def test_origin_planes_leave_the_pretest_false(self):
        bodies = [_Typed("Body%d" % i, 6, 1, "Part::Feature") for i in range(5)]
        planes = [_Typed(n, 1, 0, "App::Plane", "App::DatumElement") for n in ("XY_Plane", "XZ_Plane", "YZ_Plane")]
        self.assertFalse(SheetIndex().any_sheet({"A": _Doc(*(bodies + planes))}, _shape_is_sheet))
        sheet = _Typed("Sheet", 1, 0, "Part::Feature")
        self.assertTrue(SheetIndex().any_sheet({"A": _Doc(*(bodies + planes + [sheet]))}, _shape_is_sheet))

if __name__ == "__main__":
    unittest.main()
