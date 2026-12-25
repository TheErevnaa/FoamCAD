# SPDX-License-Identifier: LGPL-2.1-or-later
"""F-1-1 / F-1-2: recovery copies of one document never push out, hide or retire those of another.

Two unsaved models share the label Design_00 (every first model has it), or two sessions edit one file: retention and
"restored" counted them as one document. Each document has a ``Uid`` of its own, as ``App.Document`` has. An ended
session is an owner token nobody runs.
"""
import json
import os
import tempfile
import time
import types
import unittest
import uuid
from pathlib import Path

from foamcad.release.recovery_store import RecoveryStore

KEEP = 3


def document(text, label="Design_00", path=""):
    return types.SimpleNamespace(Name=label, Label=label, FileName=str(path), Uid=str(uuid.uuid4()),
                                 saveCopy=lambda target: Path(target).write_bytes(text.encode()))


class RecoveryKeys(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.clock = iter(range(10**18, 10**18 + 10_000))

    def session(self, number):
        return RecoveryStore(self.root / "Recovery", keep=KEEP, clock_ns=self.clock.__next__, owner="%d:1" % number,
                             alive=lambda token: False)

    def offered(self):
        """{what the copy holds: how many copies} of a later session's offer."""
        store, found = self.session(99), {}
        for record in store.pending().records:
            text = store.verify(record).read_text()
            found[text] = found.get(text, 0) + 1
        return found

    def test_control_one_document_keeps_the_newest_copies_only(self):
        store, doc = self.session(1), document("first")
        for _ in range(KEEP + 4):
            store.checkpoint(doc)
        self.assertEqual(self.offered(), {"first": KEEP})

    def test_the_next_session_does_not_push_out_a_crashed_model_of_the_same_label(self):
        for number, text, copies in ((1, "crashed", 2), (2, "next", KEEP + 1)):
            store, doc = self.session(number), document(text)
            for _ in range(copies):
                store.checkpoint(doc)
        self.assertEqual(self.offered(), {"crashed": 2, "next": KEEP})

    def test_two_open_models_of_one_label_do_not_push_out_each_other(self):
        store, a, b = self.session(1), document("a"), document("b")
        store.checkpoint(a)
        for _ in range(KEEP + 1):
            store.checkpoint(b)
        self.assertEqual(self.offered(), {"a": 1, "b": KEEP})

    def test_the_next_session_of_one_file_does_not_push_out_the_crashed_one(self):
        path = self.root / "Part.foamcad"
        path.write_bytes(b"saved")
        os.utime(path, ns=(10**17, 10**17))
        for number, text, copies in ((1, "crashed", 2), (2, "next", KEEP + 1)):
            store, doc = self.session(number), document(text, "Part", path)
            for _ in range(copies):
                store.checkpoint(doc)
        self.assertEqual(self.offered(), {"crashed": 2, "next": KEEP})

    def test_restoring_one_model_leaves_the_other_of_the_same_label_on_offer(self):
        for number, text in ((1, "crashed"), (2, "next")):
            store, doc = self.session(number), document(text)
            store.checkpoint(doc)
            store.checkpoint(doc)
        store = self.session(3)
        newest = store.pending().records[0]
        self.assertEqual(store.verify(newest).read_text(), "next")
        store.mark_recovered(newest, "elsewhere")
        self.assertEqual(self.offered(), {"crashed": 2})

    def test_copies_of_1_1_6_are_kept_and_offered(self):
        """1.1.6 names a payload by its time alone and writes the owner; its records must read as before."""
        folder = self.root / "Recovery" / "Design_00"
        folder.mkdir(parents=True)
        from foamcad.release.model import digest_file

        for stamp in (10**17, 10**17 + 1):
            payload = folder / ("%d.foamcad" % stamp)
            payload.write_text("of 1.1.6")
            (folder / ("%d.json" % stamp)).write_text(json.dumps(dict(
                document="Design_00", created_ns=stamp, file=payload.name, sha256=digest_file(payload),
                size=payload.stat().st_size, reason="autosave", source_path="", source_mtime_ns=0, owner="7:1")))
        self.assertEqual(self.offered(), {"of 1.1.6": 2})
        store, doc = self.session(1), document("next")
        for _ in range(KEEP + 1):
            store.checkpoint(doc)
        self.assertEqual(self.offered(), {"of 1.1.6": 2, "next": KEEP})

    def test_a_copy_whose_record_cannot_be_read_is_not_swept(self):
        """A record with a field this version does not know (written by a newer one) still names its payload."""
        store = self.session(1)
        record = store.checkpoint(document("newer"))
        folder = self.root / "Recovery" / "Design_00"
        payload, metadata = folder / record.file, folder / ("%d.json" % record.created_ns)
        metadata.write_text(json.dumps(record.to_dict() | {"field_of_a_newer_version": 1}))
        stray = folder / "123.foamcad"  # CONTROL: a payload without any record
        stray.write_bytes(b"left by a killed save")
        old = time.time() - 2 * RecoveryStore._ORPHAN_AGE_S
        for path in (payload, stray):
            os.utime(path, (old, old))
        self.session(2).checkpoint(document("next"))
        self.assertFalse(stray.exists())
        self.assertTrue(payload.is_file())


if __name__ == "__main__":
    unittest.main()
