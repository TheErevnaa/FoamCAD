# SPDX-License-Identifier: LGPL-2.1-or-later
"""CR-07 / Q06: published-geometry master layout, the pure half (plain CPython).

Digests, cycle search, the update-mode decision table, record schemas, the
FCStd property reader (a hand-built zip with FoamCAD's Document.xml shape), the
where-used scan and the repair locate. The kernel half is `q06_layout_check.py`.
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from xml.sax.saxutils import quoteattr

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.cad import layout_model as M  # noqa: E402


def _fcstd(path, uid, interfaces=None, links=None):
    """A minimal FCStd: Document.xml with the Uid and the two FoamCAD string properties."""
    props = ['<Property name="Uid" type="App::PropertyUUID"><Uuid value=%s/></Property>' % quoteattr(uid)]
    objects = []
    if interfaces is not None:
        objects.append('<Object name="MasterLayout"><Properties Count="1"><Property name="%s" '
                       'type="App::PropertyString"><String value=%s/></Property></Properties></Object>'
                       % (M.MASTER_PROPERTY, quoteattr(json.dumps(interfaces))))
    if links is not None:
        objects.append('<Object name="LayoutReferences"><Properties Count="1"><Property name="%s" '
                       'type="App::PropertyString"><String value=%s/></Property></Properties></Object>'
                       % (M.LINKS_PROPERTY, quoteattr(json.dumps(links))))
    xml = ('<?xml version="1.0" encoding="utf-8"?><Document SchemaVersion="4"><Properties Count="1">%s</Properties>'
           '<ObjectData Count="%d">%s</ObjectData></Document>' % ("".join(props), len(objects), "".join(objects)))
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("Document.xml", xml)


def _link(source, **kw):
    row = {"local": "Plane", "object": "Plane", "interface": "Mid", "kind": "datum_plane", "source": source,
           "source_uid": "U1", "version": "aaaa", "mode": "automatic", "state": "current", "note": ""}
    row.update(kw)
    return row


class Digest(unittest.TestCase):
    def test_stable_and_order_independent(self):
        self.assertEqual(M.digest({"a": 1, "b": [1, 2]}), M.digest({"b": [1, 2], "a": 1}))

    def test_changes_with_content(self):
        self.assertNotEqual(M.digest({"a": 1}), M.digest({"a": 2}))

    def test_round_for_digest_absorbs_noise(self):
        self.assertEqual(M.rounded([1.0000000000001, 2.0]), M.rounded([1.0, 2.0]))

    def test_quaternion_sign_normalised(self):
        self.assertEqual(M.canonical_quaternion((0.0, 0.0, -0.6, -0.8)), M.canonical_quaternion((0.0, 0.0, 0.6, 0.8)))


class Cycles(unittest.TestCase):
    def test_none(self):
        edges = {"S": ["T"], "T": []}
        self.assertIsNone(M.find_cycle("S", "D", lambda n: edges.get(n, [])))

    def test_self(self):
        self.assertEqual(M.find_cycle("D", "D", lambda n: []), ["D"])

    def test_direct(self):
        self.assertEqual(M.find_cycle("S", "D", {"S": ["D"]}.get), ["S", "D"])

    def test_indirect_path_reported(self):
        edges = {"S": ["A"], "A": ["B"], "B": ["D"]}
        self.assertEqual(M.find_cycle("S", "D", lambda n: edges.get(n, [])), ["S", "A", "B", "D"])

    def test_loop_elsewhere_terminates(self):
        edges = {"S": ["A", "B"], "A": ["S"], "B": ["A"]}
        self.assertIsNone(M.find_cycle("S", "D", lambda n: edges.get(n, [])))

    def test_key_matches_case_insensitively_and_keeps_original_names(self):
        edges = {"S.fcstd": ["Mid.FCStd"], "Mid.FCStd": ["D.FCSTD"]}
        chain = M.find_cycle("S.fcstd", "d.fcstd", lambda n: edges.get(n, []), key=str.lower)
        self.assertEqual(chain, ["S.fcstd", "Mid.FCStd", "D.FCSTD"])

    def test_message_names_the_chain(self):
        text = M.cycle_message("Part.FCStd", ["Master.FCStd", "Part.FCStd"], "Mid")
        self.assertIn("Part.FCStd", text)
        self.assertIn("Master.FCStd", text)
        self.assertIn("->", text)
        self.assertIn("Mid", text)


class Decision(unittest.TestCase):
    def d(self, mode, source_version, version="aaaa", explicit=False, force=False):
        return M.decide(mode, version, source_version, explicit=explicit, force=force)

    def test_missing_keeps_geometry_whatever_the_mode(self):
        for mode in M.MODES:
            self.assertEqual(self.d(mode, None), ("keep", "missing"))
            self.assertEqual(self.d(mode, None, explicit=True, force=True), ("keep", "missing"))

    def test_same_version_is_current(self):
        for mode in ("automatic", "manual"):
            self.assertEqual(self.d(mode, "aaaa"), ("keep", "current"))
        self.assertEqual(self.d("frozen", "aaaa"), ("keep", "frozen"))

    def test_automatic_applies(self):
        self.assertEqual(self.d("automatic", "bbbb"), ("apply", "current"))

    def test_manual_waits_for_an_explicit_update(self):
        self.assertEqual(self.d("manual", "bbbb"), ("keep", "stale"))
        self.assertEqual(self.d("manual", "bbbb", explicit=True), ("apply", "current"))

    def test_frozen_never_propagates_without_force(self):
        self.assertEqual(self.d("frozen", "bbbb"), ("keep", "frozen"))
        self.assertEqual(self.d("frozen", "bbbb", explicit=True), ("keep", "frozen"))
        self.assertEqual(self.d("frozen", "bbbb", explicit=True, force=True), ("apply", "current"))

    def test_force_without_names_does_not_thaw(self):
        self.assertEqual(self.d("frozen", "bbbb", explicit=False, force=True), ("keep", "frozen"))


class Records(unittest.TestCase):
    def test_roundtrip(self):
        text = M.dumps_store({"Mid": {"kind": "datum_plane"}})
        self.assertEqual(M.loads_store(text), {"Mid": {"kind": "datum_plane"}})

    def test_empty_and_garbage_read_as_empty(self):
        self.assertEqual(M.loads_store(""), {})
        self.assertEqual(M.loads_store("not json"), {})
        self.assertEqual(M.loads_store('{"schema": 99, "rows": {"x": 1}}'), {})

    def test_interface_name_rules(self):
        for ok in ("Mid", "Wing_Root", "rib 3"):
            self.assertEqual(M.check_interface_name(ok), ok)
        for bad in ("", "  ", "a.b", "x" * 200):
            with self.assertRaises(M.LayoutRefusal):
                M.check_interface_name(bad)

    def test_kind_and_mode_validation(self):
        self.assertEqual(M.check_kind("datum_plane"), "datum_plane")
        self.assertEqual(M.check_mode("Frozen"), "frozen")
        with self.assertRaises(M.LayoutRefusal) as cm:
            M.check_kind("solid")
        self.assertIn("datum_plane", str(cm.exception))
        with self.assertRaises(M.LayoutRefusal):
            M.check_mode("sometimes")

    def test_parameter_source_split(self):
        self.assertEqual(M.split_parameter_source("Sheet.width"), ("Sheet", "width"))
        with self.assertRaises(M.LayoutRefusal):
            M.split_parameter_source("Sheet")


class FcstdReader(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="foamcad_layout_"))

    def test_reads_uid_interfaces_and_links(self):
        path = self.dir / "a.FCStd"
        _fcstd(path, "U-A", interfaces={"schema": 1, "rows": {"Mid": {"kind": "datum_plane"}}},
               links={"schema": 1, "rows": {"Plane": _link("m.FCStd")}})
        info = M.read_fcstd(path)
        self.assertEqual(info["uid"], "U-A")
        self.assertEqual(info["interfaces"], {"Mid": {"kind": "datum_plane"}})
        self.assertEqual(info["links"]["Plane"]["interface"], "Mid")

    def test_plain_document_has_none(self):
        path = self.dir / "b.FCStd"
        _fcstd(path, "U-B")
        info = M.read_fcstd(path)
        self.assertEqual((info["uid"], info["interfaces"], info["links"]), ("U-B", {}, {}))

    def test_unreadable_is_none(self):
        bad = self.dir / "c.FCStd"
        bad.write_bytes(b"not a zip")
        self.assertIsNone(M.read_fcstd(bad))
        self.assertIsNone(M.read_fcstd(self.dir / "absent.FCStd"))


class WhereUsed(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="foamcad_layout_"))
        self.master = str(self.dir / "master.FCStd")
        _fcstd(self.master, "U-M", interfaces={"schema": 1, "rows": {"Mid": {}}})
        _fcstd(self.dir / "p1.FCStd", "U-1", links={"schema": 1, "rows": {"Plane": _link(self.master, source_uid="U-M")}})
        # p2 points at a stale path but carries the master's uid (the master moved)
        _fcstd(self.dir / "p2.FCStd", "U-2", links={"schema": 1, "rows": {
            "Plane": _link(str(self.dir / "old" / "master.FCStd"), source_uid="U-M", mode="frozen")}})
        _fcstd(self.dir / "other.FCStd", "U-3", links={"schema": 1, "rows": {"X": _link("elsewhere.FCStd", source_uid="U-Z")}})

    def test_finds_consumers_by_path_and_uid(self):
        found = M.consumers_of(self.master, "U-M", sorted(self.dir.glob("*.FCStd")), M.links_of_path)
        names = sorted((Path(c["document"]).name, c["local"], c["mode"]) for c in found)
        self.assertEqual(names, [("p1.FCStd", "Plane", "automatic"), ("p2.FCStd", "Plane", "frozen")])
        self.assertEqual({c["matched_by"] for c in found}, {"path", "uid"})

    def test_the_master_is_not_its_own_consumer(self):
        found = M.consumers_of(self.master, "U-M", [Path(self.master)], M.links_of_path)
        self.assertEqual(found, [])

    def test_edges_of_follow_links(self):
        edges = M.edges_of_path(str(self.dir / "p1.FCStd"))
        self.assertEqual([os.path.abspath(self.master)], edges)


class Locate(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="foamcad_layout_"))
        (self.dir / "moved").mkdir()
        _fcstd(self.dir / "moved" / "renamed.FCStd", "U-M")
        _fcstd(self.dir / "moved" / "master.FCStd", "U-OTHER")
        _fcstd(self.dir / "unrelated.FCStd", "U-Q")

    def test_uid_match_beats_name_match(self):
        found = M.locate_candidates(str(self.dir / "master.FCStd"), "U-M", [self.dir, self.dir / "moved"])
        self.assertEqual(Path(found[0]["path"]).name, "renamed.FCStd")
        self.assertTrue(found[0]["uid_match"])
        self.assertEqual([c["uid_match"] for c in found], [True, False])
        self.assertEqual(Path(found[1]["path"]).name, "master.FCStd")

    def test_nothing_found(self):
        self.assertEqual(M.locate_candidates(str(self.dir / "zzz.FCStd"), "U-NONE", [self.dir]), [])


class Registration(unittest.TestCase):
    OPS = ("CAD.LAYOUT.PUBLISH", "CAD.LAYOUT.UNPUBLISH", "CAD.LAYOUT.CONSUME", "CAD.LAYOUT.UPDATE",
           "CAD.LAYOUT.UPDATE_MODE", "CAD.LAYOUT.WHERE_USED", "CAD.LAYOUT.REPAIR")

    def test_handlers_are_exported(self):
        from foamcad.cad import layout
        self.assertEqual(sorted(layout.LAYOUT_HANDLERS), sorted(self.OPS))

    def test_handlers_reach_the_cad_set(self):
        from foamcad.cad import features
        for op in self.OPS:
            self.assertIn(op, features.FEATURE_HANDLERS)

    def test_every_op_has_a_matrix_row_and_a_spec(self):
        from foamcad.capability import CapabilityRegistry
        from foamcad.facade import param_spec
        registry = CapabilityRegistry.from_csv()
        for op in self.OPS:
            self.assertIn(op, registry)
            self.assertIn(op, param_spec.SPEC)


if __name__ == "__main__":
    unittest.main()
