# SPDX-License-Identifier: LGPL-2.1-or-later
"""IO-5 / CR-18 / Q15: Pack and Go planning, rewriting and the missing-reference scan (plain CPython).

The documents are synthetic .FCStd archives whose Document.xml carries the same XLink records FoamCAD
writes (``<XLink file="parts/A.FCStd" stamp="" name="Box"/>`` inside an object's property), so the whole
planner runs without FoamCAD. The native half is Test/q15_pack_and_go_check.py.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import pack_and_go as pg  # noqa: E402


def make_fcstd(path, objects=None, payload=b"payload"):
    """objects: {object name: [(property, file attribute, linked object name), ...]}"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    body = []
    for name, links in (objects or {}).items():
        props = "".join(
            '<Property name="%s" type="App::PropertyXLink" status="0">'
            '<XLink file="%s" stamp="" name="%s"/></Property>' % (prop, file, linked)
            for prop, file, linked in links)
        body.append('<Object name="%s"><Properties Count="%d">%s'
                    '<Property name="Label" type="App::PropertyString"><String value="%s"/></Property>'
                    "</Properties></Object>" % (name, len(links) + 1, props, name))
    xml = ('<?xml version="1.0" encoding="utf-8" standalone="no" ?><Document SchemaVersion="4">'
           '<Objects Count="%d"></Objects><ObjectData Count="%d">%s</ObjectData></Document>'
           % (len(body), len(body), "".join(body)))
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("Document.xml", xml)
        z.writestr("PlacementList", payload)
    return path


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="foamcad_pack_"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.src = self.tmp / "src"
        self.out = self.tmp / "out"

    def tree(self):
        """Top -> parts/A (x2 occurrences) and ../lib/B; A -> ../lib/B (shared)."""
        make_fcstd(self.src / "lib" / "B.FCStd", {"Body": []})
        make_fcstd(self.src / "proj" / "parts" / "A.FCStd", {"Box": [], "LinkB": [("LinkedObject", "../../lib/B.FCStd", "Body")]})
        make_fcstd(self.src / "proj" / "Top.FCStd", {
            "A1": [("LinkedObject", "parts/A.FCStd", "Box")],
            "A2": [("LinkedObject", "parts/A.FCStd", "Box")],
            "B1": [("LinkedObject", "../lib/B.FCStd", "Body")]})
        return self.src / "proj" / "Top.FCStd"


class Scan(Base):
    def test_links_are_listed_with_owner_property_and_expected_path(self):
        top = self.tree()
        scan = pg.scan_document(top)
        self.assertTrue(scan.readable)
        got = sorted((l.owner, l.prop, l.name, l.file) for l in scan.links)
        self.assertEqual(got, [("A1", "LinkedObject", "Box", "parts/A.FCStd"),
                               ("A2", "LinkedObject", "Box", "parts/A.FCStd"),
                               ("B1", "LinkedObject", "Body", "../lib/B.FCStd")])
        self.assertEqual(Path(scan.links[0].resolved), self.src / "proj" / "parts" / "A.FCStd")

    def test_empty_file_attribute_is_not_a_link(self):
        top = make_fcstd(self.src / "T.FCStd", {"X": [("Source", "", "")]})
        self.assertEqual(pg.scan_document(top).links, [])

    def test_not_a_zip_is_unreadable_not_a_crash(self):
        bad = self.src / "bad.FCStd"
        bad.parent.mkdir(parents=True)
        bad.write_bytes(b"not a zip")
        scan = pg.scan_document(bad)
        self.assertFalse(scan.readable)
        self.assertTrue(scan.error)

    def test_doctype_is_refused(self):
        bad = self.src / "dt.FCStd"
        bad.parent.mkdir(parents=True)
        with zipfile.ZipFile(bad, "w") as z:
            z.writestr("Document.xml", '<!DOCTYPE d [<!ENTITY a "b">]><Document/>')
        self.assertFalse(pg.scan_document(bad).readable)


class Missing(Base):
    def test_missing_file_is_named_with_object_and_last_known_name(self):
        top = self.tree()
        (self.src / "lib" / "B.FCStd").unlink()
        rows = pg.missing_references(top)
        owners = sorted((r["owner"], r["name"], r["reason"]) for r in rows)
        self.assertEqual(owners, [("B1", "Body", "file_missing")])
        self.assertTrue(rows[0]["expected_path"].endswith("B.FCStd"))
        self.assertEqual(rows[0]["document"], str(top))

    def test_object_missing_inside_existing_file(self):
        top = make_fcstd(self.src / "T.FCStd", {"L": [("LinkedObject", "P.FCStd", "Gone")]})
        make_fcstd(self.src / "P.FCStd", {"Other": []})
        rows = pg.missing_references(top)
        self.assertEqual([(r["owner"], r["reason"]) for r in rows], [("L", "object_missing")])

    def test_nothing_missing(self):
        self.assertEqual(pg.missing_references(self.tree()), [])


class Pack(Base):
    def test_tree_layout_is_kept_and_links_rewritten(self):
        top = self.tree()
        before = {p: digest(p) for p in self.src.rglob("*.FCStd")}
        result = pg.pack(top, self.out)
        self.assertEqual({p: digest(p) for p in self.src.rglob("*.FCStd")}, before)  # sources untouched
        self.assertEqual(result["summary"]["copied"], 3)
        self.assertEqual(result["summary"]["missing"], 0)
        self.assertTrue((self.out / "proj" / "Top.FCStd").exists())
        self.assertTrue((self.out / "proj" / "parts" / "A.FCStd").exists())
        self.assertTrue((self.out / "lib" / "B.FCStd").exists())
        files = {(l.owner, l.file) for l in pg.scan_document(self.out / "proj" / "Top.FCStd").links}
        self.assertIn(("B1", "../lib/B.FCStd"), files)
        self.assertEqual(pg.missing_references(self.out / "proj" / "Top.FCStd"), [])

    def test_repeated_part_is_copied_once_and_both_occurrences_kept(self):
        top = self.tree()
        result = pg.pack(top, self.out)
        a = [f for f in result["files"] if f["source"].endswith("A.FCStd")]
        self.assertEqual(len(a), 1)
        links = pg.scan_document(self.out / "proj" / "Top.FCStd").links
        self.assertEqual(sorted(l.owner for l in links), ["A1", "A2", "B1"])

    def test_flatten_puts_everything_in_one_folder(self):
        top = self.tree()
        pg.pack(top, self.out, flatten=True)
        self.assertEqual(sorted(p.name for p in self.out.iterdir() if p.suffix == ".FCStd"),
                         ["A.FCStd", "B.FCStd", "Top.FCStd"])
        links = pg.scan_document(self.out / "Top.FCStd").links
        self.assertEqual(sorted({l.file for l in links}), ["A.FCStd", "B.FCStd"])
        self.assertEqual(pg.missing_references(self.out / "Top.FCStd"), [])

    def test_prefix_and_suffix_rename_every_file_and_the_links(self):
        top = self.tree()
        result = pg.pack(top, self.out, flatten=True, prefix="job7_", suffix="_v2")
        names = sorted(p.name for p in self.out.iterdir() if p.suffix == ".FCStd")
        self.assertEqual(names, ["job7_A_v2.FCStd", "job7_B_v2.FCStd", "job7_Top_v2.FCStd"])
        self.assertTrue(all(f["renamed"] for f in result["files"]))
        self.assertEqual(pg.missing_references(self.out / "job7_Top_v2.FCStd"), [])

    def test_flatten_collision_gets_a_numbered_name_and_is_reported(self):
        make_fcstd(self.src / "x" / "P.FCStd", {"O": []})
        make_fcstd(self.src / "y" / "P.FCStd", {"O": []})
        top = make_fcstd(self.src / "T.FCStd", {"L1": [("LinkedObject", "x/P.FCStd", "O")],
                                                "L2": [("LinkedObject", "y/P.FCStd", "O")]})
        result = pg.pack(top, self.out, flatten=True)
        names = sorted(p.name for p in self.out.iterdir() if p.suffix == ".FCStd")
        self.assertEqual(names, ["P.FCStd", "P_2.FCStd", "T.FCStd"])
        self.assertEqual([f["target_name"] for f in result["files"] if f["renamed"]], ["P_2.FCStd"])
        links = {l.owner: l.file for l in pg.scan_document(self.out / "T.FCStd").links}
        self.assertNotEqual(links["L1"], links["L2"])

    def test_missing_file_is_reported_and_the_rest_is_packed(self):
        top = self.tree()
        (self.src / "lib" / "B.FCStd").unlink()
        result = pg.pack(top, self.out)
        self.assertEqual(result["summary"]["missing"], 1)
        self.assertEqual(result["summary"]["copied"], 2)
        miss = result["missing"]
        self.assertTrue(miss[0]["source"].endswith("B.FCStd"))
        self.assertIn("B1", {r["owner"] for r in miss[0]["referenced_by"]})
        self.assertTrue((self.out / "proj" / "parts" / "A.FCStd").exists())
        # the packed copy reports the same hole at the place the file belongs
        rows = pg.missing_references(self.out / "proj" / "Top.FCStd")
        self.assertEqual(sorted(r["owner"] for r in rows), ["B1"])
        self.assertTrue(any(r["owner"] == "LinkB" for r in pg.missing_references(self.out / "proj" / "parts" / "A.FCStd")))

    def test_dropping_the_missing_file_into_the_packed_place_repairs_the_copy(self):
        top = self.tree()
        saved = (self.src / "lib" / "B.FCStd").read_bytes()
        (self.src / "lib" / "B.FCStd").unlink()
        pg.pack(top, self.out)
        (self.out / "lib").mkdir(exist_ok=True)
        (self.out / "lib" / "B.FCStd").write_bytes(saved)
        self.assertEqual(pg.missing_references(self.out / "proj" / "Top.FCStd"), [])

    def test_cycle_between_documents_terminates(self):
        make_fcstd(self.src / "A.FCStd", {"O": [], "L": [("LinkedObject", "T.FCStd", "O")]})
        top = make_fcstd(self.src / "T.FCStd", {"O": [], "L": [("LinkedObject", "A.FCStd", "O")]})
        result = pg.pack(top, self.out)
        self.assertEqual(result["summary"]["copied"], 2)

    def test_relocated_folder_still_resolves(self):
        top = self.tree()
        pg.pack(top, self.out)
        moved = self.tmp / "elsewhere" / "deep" / "moved"
        moved.parent.mkdir(parents=True)
        shutil.move(str(self.out), str(moved))
        self.assertEqual(pg.missing_references(moved / "proj" / "Top.FCStd"), [])

    def test_manifest_json_is_written_beside_the_pack(self):
        top = self.tree()
        (self.src / "lib" / "B.FCStd").unlink()
        result = pg.pack(top, self.out)
        data = json.loads((self.out / pg.MANIFEST_NAME).read_text(encoding="utf-8"))
        self.assertEqual(data["summary"], result["summary"])
        self.assertEqual(data["options"], {"flatten": False, "prefix": "", "suffix": ""})
        self.assertEqual(len(data["missing"]), 1)
        self.assertEqual(data["files"][0]["role"], "top")
        self.assertTrue(all("sha256" in f for f in data["files"] if f["status"] == "copied"))

    def test_dry_run_writes_nothing_but_reports_the_same_plan(self):
        top = self.tree()
        result = pg.pack(top, self.out, dry_run=True)
        self.assertFalse(self.out.exists())
        self.assertEqual(result["summary"]["copied"], 3)
        self.assertTrue(result["dry_run"])

    def test_existing_target_file_is_refused_unless_overwrite(self):
        top = self.tree()
        pg.pack(top, self.out)
        with self.assertRaises(pg.PackError) as ctx:
            pg.pack(top, self.out)
        self.assertIn("overwrite", str(ctx.exception))
        pg.pack(top, self.out, overwrite=True)

    def test_target_that_would_overwrite_a_source_is_always_refused(self):
        top = self.tree()
        with self.assertRaises(pg.PackError) as ctx:
            pg.pack(top, self.src / "proj", flatten=True, overwrite=True)
        self.assertIn("source", str(ctx.exception))
        self.assertEqual(sorted(p.name for p in (self.src / "proj").iterdir()), ["Top.FCStd", "parts"])

    def test_missing_top_is_refused(self):
        with self.assertRaises(pg.PackError):
            pg.pack(self.src / "nope.FCStd", self.out)

    def test_failed_pack_leaves_no_partial_files(self):
        top = self.tree()
        real = pg._write_rewritten
        calls = []

        def boom(*args, **kwargs):
            calls.append(1)
            if len(calls) == 2:
                raise OSError("disk full")
            return real(*args, **kwargs)

        pg._write_rewritten = boom
        try:
            with self.assertRaises(pg.PackError):
                pg.pack(top, self.out)
        finally:
            pg._write_rewritten = real
        self.assertEqual([p for p in self.out.rglob("*") if p.is_file()] if self.out.exists() else [], [])

    def test_backslash_and_absolute_link_paths(self):
        make_fcstd(self.src / "lib" / "B.FCStd", {"O": []})
        top = make_fcstd(self.src / "T.FCStd", {
            "L1": [("LinkedObject", "lib\\B.FCStd", "O")],
            "L2": [("LinkedObject", str(self.src / "lib" / "B.FCStd"), "O")]})
        result = pg.pack(top, self.out)
        self.assertEqual(result["summary"]["copied"], 2)
        self.assertEqual(pg.missing_references(self.out / "T.FCStd"), [])


class OverAnEarlierPackage(Base):
    """F-26-2: a package that cannot be replaced stays as it was."""

    def package(self):
        return {p.relative_to(self.out).as_posix(): p.read_bytes() for p in self.out.rglob("*") if p.is_file()}

    def test_control_the_earlier_package_is_replaced(self):
        top = self.tree()
        pg.pack(top, self.out)
        make_fcstd(self.src / "lib" / "B.FCStd", {"Body": []}, payload=b"newer")
        pg.pack(top, self.out, overwrite=True)
        with zipfile.ZipFile(self.out / "lib" / "B.FCStd") as archive:
            self.assertEqual(archive.read("PlacementList"), b"newer")

    @unittest.skipUnless(os.name == "nt", "an open file blocks its replacement on Windows only")
    def test_a_file_in_use_leaves_every_file_of_the_earlier_package(self):
        top, folder = self.tree(), self.out
        for name in ("proj/Top.FCStd", "lib/B.FCStd", pg.MANIFEST_NAME):  # the first, a later and the last one
            self.out = folder / Path(name).stem
            pg.pack(top, self.out)
            (self.out / "notes.txt").write_text("the user's own")
            before = self.package()
            with self.subTest(in_use=name), open(self.out / name, "rb"):
                with self.assertRaises(pg.PackError):
                    pg.pack(top, self.out, overwrite=True)
                self.assertEqual(sorted(self.package()), sorted(before))
                self.assertEqual(self.package(), before)


class Wiring(unittest.TestCase):
    def test_operations_are_registered_everywhere(self):
        from foamcad.cad import features
        from foamcad.facade import param_spec
        matrix = (Path(__file__).resolve().parents[1] / "Resources"
                  / "capability-assurance-matrix.csv").read_text(encoding="utf-8")
        for op in ("DOC.PACK_AND_GO", "DOC.REFERENCES.QUERY", "DOC.REFERENCES.LOCATE"):
            self.assertIn(op, features.FEATURE_HANDLERS)
            self.assertIn(op, param_spec.SPEC)
            self.assertIn("\n%s," % op, matrix)

    def test_locate_runs_where_the_document_is_open(self):
        """Locate opens the file it links to; in a worker the user's own link stayed unresolved."""
        from types import SimpleNamespace

        from foamcad.facade.envelope import ExecutionMode
        from foamcad.sched.scheduler import Scheduler
        command = SimpleNamespace(command_id="DOC.REFERENCES.LOCATE", mode=ExecutionMode.EXECUTE,
                                  params={"path": "C:/work/PartB.FCStd"})
        self.assertEqual(Scheduler.classify(SimpleNamespace(facade=None), command), "pinned")


class SaveFirstWithAPendingReceipt(unittest.TestCase):
    """RCPT B1: "Save first" reads DOC.SAVE's outcome in its callback, never from a pending Receipt."""

    class _Pending:
        done = False

        def add_done_callback(self, _fn):
            pass

        @property
        def succeeded(self):  # the 2D tripwire: reading a pending Receipt raises
            raise AssertionError("read .succeeded on a pending Receipt")

    def run_save(self, outcome):
        from types import SimpleNamespace

        from Gui.pack_and_go_dialog import save_then

        calls, events = [], []

        def fake_invoke(op, document=None, then=None, **params):
            calls.append((op, document))
            calls.append(then)
            return self._Pending()

        save_then(fake_invoke, "Doc", lambda: events.append("packed"), lambda text: events.append(text))
        self.assertEqual(calls[0], ("DOC.SAVE", "Doc"))
        self.assertEqual(events, [], "nothing happens before the save settles")
        calls[1](SimpleNamespace(**outcome) if outcome is not None else None)
        return events

    def test_the_pack_follows_a_committed_save(self):
        self.assertEqual(self.run_save({"succeeded": True, "message": ""}), ["packed"])

    def test_a_refused_save_names_why_and_packs_nothing(self):
        self.assertEqual(self.run_save({"succeeded": False, "message": "read-only file"}), ["read-only file"])
        self.assertEqual(self.run_save(None), ["the document could not be saved"])


class LaneRDialogs(unittest.TestCase):
    """M7 D-B024-5 / D-B024-7: pure halves of the Pack and Go / Missing References dialogs."""

    def test_default_target_has_one_separator_style(self):
        from Gui.pack_and_go_dialog import default_target
        target = default_target("N:/work/B024/wpack/Top.foamcad")
        self.assertTrue(target.endswith("Top_packed"))
        self.assertFalse("/" in target and "\\" in target, target)

    def test_dialogs_of_another_document_are_stale(self):
        from types import SimpleNamespace
        from Gui.pack_and_go_dialog import stale_dialogs
        dialogs = {"missing": SimpleNamespace(document="Top"), "pack": SimpleNamespace(document="Temp_R")}
        self.assertEqual(stale_dialogs(dialogs, "Temp_R"), ["missing"])
        self.assertEqual(stale_dialogs(dialogs, ""), ["missing", "pack"])
        self.assertEqual(stale_dialogs({"missing": SimpleNamespace(document="")}, "Top"), [])


if __name__ == "__main__":
    unittest.main()
