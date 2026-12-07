# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1673: the first plain press on a face read every object of the 2,000-body document.

BUG-4501's ``SheetIndex`` read each open document once, inside the first press that needed it: about 200 ms in
that press on the 2,000-body assembly (the judged click p95 held the cold click). ``SheetIndex.prime`` reads the
documents in idle slices once they are opened, so the press finds them read.
"""
import re
import sys
import unittest
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent / "Gui"))

from gestures import SheetIndex  # noqa: E402


class _Obj:
    def __init__(self, name, sheet=False):
        self.Name = name
        self.sheet = sheet


class _Doc:
    def __init__(self, *objects, restoring=False):
        self.objects = {obj.Name: obj for obj in objects}
        self.Restoring = restoring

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


def _bodies(count, prefix="Body"):
    return [_Obj("%s%d" % (prefix, i)) for i in range(count)]


class TestPrime(unittest.TestCase):
    def test_slices_then_the_press_reads_nothing(self):
        index, reads = SheetIndex(), _Reads()
        docs = {"A": _Doc(*_bodies(2000))}
        ticks = 0
        while not index.prime(docs, reads, 100):
            ticks += 1
            self.assertEqual(len(reads.names), 100 * ticks, "a slice read more than its limit")
        self.assertEqual(len(reads.names), 2000)
        self.assertFalse(index.any_sheet(docs, reads))
        self.assertEqual(len(reads.names), 2000, "the press read objects again")

    def test_the_slice_limit_spans_documents(self):
        index, reads = SheetIndex(), _Reads()
        docs = {"A": _Doc(*_bodies(60, "A")), "B": _Doc(*_bodies(60, "B"))}
        self.assertFalse(index.prime(docs, reads, 100))
        self.assertEqual(len(reads.names), 100)
        self.assertTrue(index.prime(docs, reads, 100))
        self.assertEqual(len(reads.names), 120)

    def test_a_press_finishes_a_partly_read_document(self):
        index, reads = SheetIndex(), _Reads()
        doc = _Doc(*(_bodies(150) + [_Obj("Sheet", sheet=True)]))
        index.prime({"A": doc}, reads, 100)
        self.assertTrue(index.any_sheet({"A": doc}, reads))
        self.assertEqual(sorted(reads.names), sorted(doc.objects), "an object was read twice or not at all")

    def test_a_document_being_restored_waits(self):
        index, reads = SheetIndex(), _Reads()
        doc = _Doc(*_bodies(10), restoring=True)
        self.assertFalse(index.prime({"A": doc}, reads, 100))
        self.assertEqual(reads.names, [])
        doc.Restoring = False
        self.assertTrue(index.prime({"A": doc}, reads, 100))
        self.assertEqual(len(reads.names), 10)

    def test_objects_deleted_or_created_while_priming(self):
        index, reads = SheetIndex(), _Reads()
        doc = _Doc(*_bodies(200))
        index.prime({"A": doc}, reads, 100)
        del doc.objects["Body150"]  # not read yet: skipped
        doc.objects["Sheet"] = _Obj("Sheet", sheet=True)
        index.changed("A", "Sheet")  # the observer's created-object report
        self.assertFalse(index.prime({"A": doc}, reads, 100))  # the slice is spent on the last 99 bodies
        self.assertTrue(index.prime({"A": doc}, reads, 100))
        self.assertEqual(reads.names[-1], "Sheet")
        self.assertNotIn("Body150", reads.names)
        self.assertTrue(index.any_sheet({"A": doc}, reads))

    def test_changes_reported_while_restoring_are_read_by_the_slices(self):
        index, reads = SheetIndex(), _Reads()
        doc = _Doc(*_bodies(300), restoring=True)
        for name in doc.objects:  # restoring sets every object's Shape
            index.changed("A", name)
        self.assertFalse(index.prime({"A": doc}, reads, 100))
        doc.Restoring = False
        for _ in range(10):
            if index.prime({"A": doc}, reads, 100):
                break
        self.assertEqual(len(reads.names), 300, "an object was read twice or not at all")
        self.assertEqual(index.stale, set())
        index.changed("A", "Body7")  # a later edit
        self.assertFalse(index.prime({"A": doc}, reads, 0))
        self.assertTrue(index.prime({"A": doc}, reads, 100))
        self.assertEqual(reads.names[-1], "Body7")
        del reads.names[:]
        self.assertFalse(index.any_sheet({"A": doc}, reads))
        self.assertEqual(reads.names, [], "the press read objects again")

    def test_a_closed_document_is_forgotten(self):
        index, reads = SheetIndex(), _Reads()
        index.prime({"A": _Doc(*_bodies(200))}, reads, 100)
        self.assertTrue(index.prime({}, reads, 100))
        self.assertEqual(index.known, {})
        self.assertEqual(index.pending, {})


class TestPrimingIsWired(unittest.TestCase):
    def test_gestures_install_the_observer_and_documents_start_the_primer(self):
        source = (_HERE.parent / "Gui" / "gestures.py").read_text(encoding="utf-8")
        install = source[source.index("def install_gestures("):]
        install = install[:install.index("class GestureFilter")]
        self.assertIn("_install_sheet_observer()", install)
        observer = source[source.index("def _install_sheet_observer("):source.index("def _sheet_possible(")]
        self.assertRegex(observer, re.compile(r"def slotCreatedDocument\(.*\n.*_schedule_sheet_prime\(\)"))
        self.assertIn("_SHEETS.prime(FoamApp.listDocuments(), _shape_is_sheet, SHEET_PRIME_SLICE)", source)


if __name__ == "__main__":
    unittest.main()
