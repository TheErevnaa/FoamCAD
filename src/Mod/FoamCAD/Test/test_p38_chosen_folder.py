# SPDX-License-Identifier: LGPL-2.1-or-later
"""F-26-1: files put into a folder the user chose touch only what an earlier write put there and nobody changed."""
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.publish import foammesh_handoff as fh  # noqa: E402
from foamcad.publish.chosen_folder import place_files  # noqa: E402
from foamcad.publish.handlers import PublishError  # noqa: E402


class Placed(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="chosen-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.out = self.tmp / "out"
        self.out.mkdir()

    def write(self, text, *surfaces):
        """One section with these surfaces, each file holding *text*."""
        built = Path(tempfile.mkdtemp(dir=self.tmp))
        (built / "surfaces").mkdir()
        for name in ("geometry.brep", *("surfaces/%s.stl" % s for s in surfaces)):
            (built / name).write_text(text + name, encoding="utf-8")
        (built / "handoff.json").write_text(json.dumps({"schema": fh.SCHEMA_ID, "geometry": [
            {"file": "geometry.brep", "sha256": fh.file_sha256(str(built / "geometry.brep"))},
            {"sha256ByFile": {s + ".stl": fh.file_sha256(str(built / "surfaces" / (s + ".stl"))) for s in surfaces}},
        ]}), encoding="utf-8")
        place_files(str(built), str(self.out), fh._earlier_files(str(self.out)), "handoff.json")

    def tree(self):
        return {p.relative_to(self.out).as_posix(): p.read_bytes() for p in self.out.rglob("*") if p.is_file()}

    def refused(self, *args):
        before = self.tree()
        with self.assertRaises(PublishError) as raised:
            self.write(*args)
        self.assertEqual(self.tree(), before)
        self.assertEqual([p.name for p in self.out.iterdir() if p.name.startswith(".")], [])
        return str(raised.exception)

    def test_an_earlier_section_is_replaced_and_its_unneeded_files_go(self):
        self.write("one ", "lid", "walls")
        (self.out / "surfaces" / "scan.stl").write_text("the user's", encoding="utf-8")
        self.write("two ", "top", "walls")
        self.assertEqual(sorted(self.tree()), ["geometry.brep", "handoff.json", "surfaces/scan.stl", "surfaces/top.stl",
                                               "surfaces/walls.stl"])
        self.assertTrue(self.tree()["surfaces/walls.stl"].startswith(b"two "))

    def test_a_folder_left_empty_goes(self):
        self.write("one ", "lid")
        self.write("two ")
        self.assertFalse((self.out / "surfaces").exists())

    def test_a_file_the_user_changed_stays_when_it_is_not_needed(self):
        self.write("one ", "lid")
        (self.out / "surfaces" / "lid.stl").write_text("repaired by hand", encoding="utf-8")
        self.write("two ", "top")
        self.assertEqual(self.tree()["surfaces/lid.stl"], b"repaired by hand")

    def test_a_file_the_user_changed_or_put_there_refuses_its_replacement(self):
        (self.out / "geometry.brep").write_text("the user's", encoding="utf-8")
        self.assertIn("geometry.brep", self.refused("one ", "lid"))
        (self.out / "geometry.brep").unlink()
        self.write("one ", "lid")
        (self.out / "surfaces" / "lid.stl").write_text("repaired by hand", encoding="utf-8")
        self.assertIn("surfaces/lid.stl", self.refused("two ", "lid"))

    def test_a_handoff_of_another_program_is_not_ours(self):
        (self.out / "handoff.json").write_text('{"geometry": [{"file": "geometry.brep"}]}', encoding="utf-8")
        self.assertIn("handoff.json", self.refused("one "))

    def test_a_record_cannot_name_a_file_outside(self):
        (self.tmp / "mine.txt").write_text("x", encoding="utf-8")
        digest = fh.file_sha256(str(self.tmp / "mine.txt"))
        (self.out / "handoff.json").write_text(json.dumps({"schema": fh.SCHEMA_ID, "geometry": [
            {"file": "../mine.txt", "sha256": digest}, {"sha256ByFile": {"../../mine.txt": digest}}]}), encoding="utf-8")
        self.assertEqual(fh._earlier_files(str(self.out)), {"handoff.json"})

    @unittest.skipUnless(os.name == "nt", "an open file blocks its replacement on Windows only")
    def test_a_file_in_use_leaves_the_folder_as_it_was(self):
        self.write("one ", "lid", "walls")
        with open(self.out / "surfaces" / "walls.stl", "rb"):
            self.assertIn("as it was", self.refused("two ", "top", "walls"))


if __name__ == "__main__":
    unittest.main()
