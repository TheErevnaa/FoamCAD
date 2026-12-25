# SPDX-License-Identifier: LGPL-2.1-or-later
"""F-1-4 / F-26-3, plain CPython: whether the file of an open document is still the one this window read or wrote."""
import os
import sys
import tempfile
import types
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from foamcad.replica import master  # noqa: E402
from foamcad.support import file_stamps as fs  # noqa: E402


class Doc:
    """A document that tells the observer about its name, as FoamCAD does: an opened one is named before it is read,
    then the properties in the file follow (*stored*: the path in it, when the file was moved)."""

    def __init__(self, watch, name="Stamped", file="", restoring=False, stored=""):
        self.__dict__.update(Name=name, Label=name, FileName="", Restoring=False, watch=watch)
        watch.slotCreatedDocument(self)
        if file:
            self.FileName = str(file)
        if restoring:
            self.__dict__["Restoring"] = True
            self.Uid = "1"
            if stored:
                self.FileName = str(stored)
                self.FileName = str(file)
        self.__dict__["Restoring"] = False

    def __setattr__(self, name, value):
        self.__dict__[name] = value
        self.watch.slotChangedDocument(self, name)

    def save(self, text):
        Path(self.FileName).write_text(text, encoding="utf-8")
        self.watch.slotFinishSaveDocument(self, self.FileName)


class FileStampsTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.file = self.folder / "Design_00.foamcad"
        self.watch = fs._Observer()

    def doc(self, **more):
        doc = Doc(self.watch, **more)
        self.addCleanup(self.watch.slotDeletedDocument, doc)
        return doc

    def test_an_opened_file_somebody_else_wrote_is_refused_until_accepted(self):
        self.file.write_text("one", encoding="utf-8")
        doc = self.doc(file=self.file, restoring=True)
        self.assertEqual((fs.changed(doc), fs.refusal(doc), fs.never_had_file(doc)), (False, "", False))
        self.file.write_text("theirs", encoding="utf-8")
        self.assertTrue(fs.changed(doc))
        self.assertIn("Design_00.foamcad was changed on disk", fs.refusal(doc))
        fs.accept(doc)
        self.assertFalse(fs.changed(doc))

    def test_a_moved_file_is_the_base_not_the_path_stored_in_it(self):
        self.file.write_text("one", encoding="utf-8")
        doc = self.doc(file=self.file, restoring=True, stored=self.folder / "Before.foamcad")
        self.assertEqual(fs.base(doc), (str(self.file), fs.stamp(str(self.file))))
        self.assertFalse(fs.changed(doc))

    def test_an_accepted_file_is_still_no_base(self):
        """A yes to the question replaces the file; it does not make somebody else's model the base of this one."""
        self.file.write_text("one", encoding="utf-8")
        doc = self.doc(file=self.file, restoring=True)
        base = types.SimpleNamespace(doc=doc)
        self.assertEqual(master.ReplicaMaster._base_file(base), str(self.file))
        self.file.write_text("theirs", encoding="utf-8")
        fs.accept(doc)
        self.assertEqual(master.ReplicaMaster._base_file(base), "")
        doc.save("ours, all of it")
        self.assertEqual(master.ReplicaMaster._base_file(base), str(self.file))

    def test_the_content_decides_not_the_time(self):
        self.file.write_text("one", encoding="utf-8")
        doc = self.doc(file=self.file, restoring=True)
        was = os.stat(self.file)
        os.utime(self.file, (was.st_atime, was.st_mtime + 3600))    # what a cloud or network folder does
        self.assertFalse(fs.changed(doc))
        self.file.write_text("two", encoding="utf-8")
        os.utime(self.file, ns=(was.st_atime_ns, was.st_mtime_ns))
        self.assertTrue(fs.changed(doc))

    def test_the_mark_of_an_archive_is_of_all_its_entries(self):
        marks = set()
        for first in ("a", "b", "a"):
            with zipfile.ZipFile(self.file, "w") as archive:
                archive.writestr(zipfile.ZipInfo("Document.xml"), first)
                archive.writestr(zipfile.ZipInfo("Shape.brp"), "0" * 300000)
            marks.add(fs.stamp(str(self.file))[2])
        self.assertEqual(len(marks), 2)

    def test_the_copy_a_worker_starts_from_is_judged(self):
        """Somebody writes the file after it was found unchanged and before it was copied for the worker."""
        self.file.write_text("one", encoding="utf-8")
        doc = self.doc(file=self.file, restoring=True)
        replicas = master.ReplicaMaster(doc, api=None, snapshot_dir=str(self.folder / "work"))
        os.makedirs(self.folder / "work", exist_ok=True)
        self.file.write_text("two", encoding="utf-8")
        found = os.stat(self.file)
        with self.assertRaises(OSError):
            replicas._file_snapshot((str(self.file), found.st_size, found.st_mtime_ns))
        self.assertEqual(os.listdir(self.folder / "work"), [])

    def test_a_sample_without_a_name_is_no_empty_model(self):
        """A model read from a file that then lost its name (a sample) does not start a worker from an empty document."""
        self.file.write_text("one", encoding="utf-8")
        doc = self.doc(file=self.file, restoring=True)
        doc.FileName = ""
        replicas = master.ReplicaMaster(doc, api=types.SimpleNamespace(tomb_floor=lambda d: 0), snapshot_dir=str(self.folder))
        replicas.blank_base, plans = True, []
        replicas._blank_base_plan = lambda *a: plans.append("empty")
        replicas._base_plan = lambda *a: plans.append("file")
        replicas._file_base_plan("w", 0, "", 0.0)
        self.assertEqual(plans, ["file"])

    def test_our_own_saves_and_a_deleted_file_are_no_change(self):
        doc = self.doc(file=self.file)
        doc.save("one")
        doc.save("one and two")
        self.assertFalse(fs.changed(doc))
        os.remove(self.file)
        self.assertFalse(fs.changed(doc))

    def test_a_new_model_whose_name_was_taken_gets_the_next_free_one(self):
        doc = self.doc(name="Design_00", file=self.file)
        self.assertTrue(fs.never_had_file(doc))
        self.assertFalse(fs.changed(doc))
        self.file.write_text("theirs", encoding="utf-8")
        (self.folder / "Design_01.foamcad").write_text("theirs too", encoding="utf-8")
        self.assertTrue(fs.changed(doc))
        self.assertEqual(Path(fs.take_free_name(doc)).name, "Design_02.foamcad")
        self.assertEqual((doc.Label, fs.changed(doc)), ("Design_02", False))

    def test_a_label_of_the_users_own_stays(self):
        doc = self.doc(name="Bracket", file=self.file)
        self.file.write_text("theirs", encoding="utf-8")
        fs.take_free_name(doc)
        self.assertEqual(doc.Label, "Bracket")

    def test_a_save_as_that_fails_puts_the_old_stamp_back(self):
        self.file.write_text("one", encoding="utf-8")
        doc = self.doc(file=self.file, restoring=True)
        self.file.write_text("theirs", encoding="utf-8")
        doc.FileName = str(self.folder / "Other.foamcad")
        self.assertFalse(fs.changed(doc))
        doc.FileName = str(self.file)
        self.assertTrue(fs.changed(doc))

    def test_save_as_over_a_file_that_was_there_keeps_the_old_base(self):
        self.file.write_text("one", encoding="utf-8")
        other = self.folder / "Other.foamcad"
        other.write_text("another model", encoding="utf-8")
        doc = self.doc(file=self.file, restoring=True)
        doc.FileName = str(other)
        self.assertEqual(fs.base(doc)[0], str(self.file))

    def test_free_path(self):
        taken = {"Part.foamcad", "Part_01.foamcad", "A9.foamcad"}
        self.assertEqual(fs.free_path("Part.foamcad", taken.__contains__), "Part_02.foamcad")
        self.assertEqual(fs.free_path("A9.foamcad", taken.__contains__), "A10.foamcad")
        self.assertEqual(fs.free_path("New.foamcad", taken.__contains__), "New.foamcad")


if __name__ == "__main__":
    unittest.main()
