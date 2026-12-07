# SPDX-License-Identifier: LGPL-2.1-or-later
"""Sliced recovery checkpoints: payload validation and the store's promote-or-keep behaviour."""
import itertools
import tempfile
import types
import unittest
import zipfile
from pathlib import Path

from foamcad.release.recovery import RecoveryError
from foamcad.release.recovery_store import RecoveryStore
from foamcad.release.recovery_validate import validate_payload

_OBJECTS = [("Part::Box", "Box", 0), ("App::Link", "Link", 1), ("Part::Cut", "Cut", 2)]


def _digest(objects):
    value = 14695981039346656037
    for kind, name, ident in objects:
        for byte in f"{name}|{kind}|{ident}\n".encode():
            value = ((value ^ byte) * 1099511628211) & ((1 << 64) - 1)
    return "%016x" % value


def _document_xml(objects=_OBJECTS, data=None):
    listed = "".join(f'<Object type="{k}" name="{n}" id="{i}" />' for k, n, i in objects)
    shown = objects if data is None else data
    body = "".join(f'<Object name="{n}"><Properties Count="0"/></Object>' for _, n, _ in shown)
    return (f'<?xml version="1.0"?><Document SchemaVersion="4"><Objects Count="{len(objects)}">{listed}'
            f'</Objects><ObjectData Count="{len(shown)}">{body}</ObjectData></Document>').encode()


def _write(path, xml=None, extra=None):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("Document.xml", _document_xml() if xml is None else xml)
        for name, data in (extra or {"Box.brp": b"shape" * 5000}).items():
            z.writestr(name, data)
    return path


MANIFEST = {"objects": len(_OBJECTS), "digest": _digest(_OBJECTS)}


class ValidatePayloadTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def test_accepts_a_matching_payload(self):
        found = validate_payload(_write(self.dir / "a.FCStd"), MANIFEST)
        self.assertEqual((found["listed"], found["declared"], found["data"]), (3, 3, 3))

    def test_refuses_digest_and_count_mismatch(self):
        path = _write(self.dir / "a.FCStd")
        with self.assertRaises(RecoveryError):
            validate_payload(path, dict(MANIFEST, digest="0" * 16))
        with self.assertRaises(RecoveryError):
            validate_payload(path, dict(MANIFEST, objects=4))

    def test_refuses_a_missing_object_record(self):
        path = _write(self.dir / "a.FCStd", xml=_document_xml(data=_OBJECTS[:2]))
        with self.assertRaises(RecoveryError):
            validate_payload(path, MANIFEST)

    def test_refuses_damaged_archives(self):
        good = _write(self.dir / "a.FCStd")
        raw = good.read_bytes()
        cases = {
            "garbage": b"nope",
            "truncated": raw[: len(raw) // 2],
            "flipped": raw[:200] + bytes([raw[200] ^ 0xFF]) + raw[201:],
        }
        for label, data in cases.items():
            with self.subTest(label):
                path = self.dir / f"{label}.FCStd"
                path.write_bytes(data)
                with self.assertRaises(RecoveryError):
                    validate_payload(path, MANIFEST)

    def test_refuses_truncated_or_missing_document_xml(self):
        with self.assertRaises(RecoveryError):
            validate_payload(_write(self.dir / "t.FCStd", xml=_document_xml()[:-30]), MANIFEST)
        path = self.dir / "n.FCStd"
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("other.txt", b"x")
        with self.assertRaises(RecoveryError):
            validate_payload(path, MANIFEST)

    def test_large_document_across_chunk_boundaries(self):
        objects = [("App::Link", "L%06d" % i, i) for i in range(40000)]
        path = _write(self.dir / "big.FCStd", xml=_document_xml(objects))
        found = validate_payload(path, {"objects": len(objects), "digest": _digest(objects)})
        self.assertEqual(found["listed"], 40000)


class FakeDocument:
    """Stands in for App.Document's session API: writes a real archive on the last step."""

    def __init__(self, steps=3, outcome="done", tamper=None):
        self.Label = self.Name = "Model"
        self.FileName = ""
        self.steps, self.outcome, self.tamper = steps, outcome, tamper
        self.path = None
        self.calls = 0

    def beginSaveCopy(self, path, skip_thumbnail):
        self.path, self.calls = path, 0
        return dict(MANIFEST)

    def stepSaveCopy(self, budget):
        self.calls += 1
        if self.calls < self.steps:
            return "running"
        if self.outcome == "aborted":
            return "aborted"
        _write(self.path, xml=self.tamper)
        return "done"

    def saveCopyAbortReason(self):
        return "object property changed"

    def abortSaveCopy(self, reason=""):
        self.outcome = "aborted"


class SlicedStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        ticks = itertools.count(1_000_000_000_000)
        self.store = RecoveryStore(Path(self.tmp.name) / "rec", keep=3, clock_ns=lambda: next(ticks))
        self.addCleanup(lambda: self.store.flush(10))

    def _run(self, document, manifest=None):
        results = []
        job = self.store.begin_sliced(document, on_done=lambda record, error: results.append((record, error)))
        if manifest is not None:
            job.manifest = manifest
        state = "running"
        while state == "running":
            state = job.step(30.0)
        self.assertTrue(self.store.flush(10))
        return job, state, results

    def test_good_session_is_recorded(self):
        job, state, results = self._run(FakeDocument())
        self.assertEqual(state, "done")
        self.assertEqual(len(job.slice_ms), 3)
        self.assertIsNone(results[0][1])
        self.assertEqual(len(self.store.list(job.label)), 1)

    def test_aborted_session_leaves_no_file_and_no_record(self):
        job, state, results = self._run(FakeDocument(outcome="aborted"))
        self.assertEqual((state, job.abort_reason), ("aborted", "object property changed"))
        self.assertFalse(job.payload.exists())
        self.assertEqual(results, [])
        self.assertEqual(self.store.list(job.label), ())

    def test_failed_validation_keeps_the_previous_checkpoint(self):
        first, _, _ = self._run(FakeDocument())
        before = self.store.list(first.label)
        second, state, results = self._run(FakeDocument(), manifest=dict(MANIFEST, digest="f" * 16))
        self.assertEqual(state, "done")
        self.assertIsInstance(results[0][1], RecoveryError)
        self.assertIsNone(results[0][0])
        self.assertFalse(second.payload.exists())
        self.assertEqual([r.file for r in self.store.list(second.label)], [r.file for r in before])

    def test_truncated_document_xml_is_not_promoted(self):
        job, _, results = self._run(FakeDocument(tamper=_document_xml()[:-20]))
        self.assertIsInstance(results[0][1], RecoveryError)
        self.assertEqual(self.store.list(job.label), ())

    def test_begin_failure_leaves_nothing_behind(self):
        document = FakeDocument()

        def boom(path, skip):
            Path(path).write_bytes(b"partial")
            raise RuntimeError("disk full")

        document.beginSaveCopy = boom
        with self.assertRaises(RuntimeError):
            self.store.begin_sliced(document)
        leftovers = [p for p in (Path(self.tmp.name) / "rec").rglob("*.FCStd*")]
        self.assertEqual(leftovers, [])

    def test_caller_abort_discards_the_payload(self):
        document = FakeDocument(steps=5)
        job = self.store.begin_sliced(document)
        self.assertEqual(job.step(10.0), "running")
        job.abort("test")
        self.assertEqual((job.state, job.abort_reason), ("aborted", "test"))
        self.assertFalse(job.payload.exists())


if __name__ == "__main__":
    unittest.main()
