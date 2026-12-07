"""Plain-CPython tests of the replica sync messages (PLAN-019 P2-TEST, DESIGN section 2).

Subject: foamcad/replica/messages.py (P2-SYNC).  Pure data, no FoamApp.
"""
import dataclasses
import hashlib
import json
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from foamcad.replica import errors  # noqa: E402
from foamcad.replica import messages as M  # noqa: E402


def sha(b):
    return hashlib.sha256(b).hexdigest()


def samples(rng=None):
    rng = rng or random.Random(1)
    blob = bytes(rng.randrange(256) for _ in range(300))
    return [
        M.Hello(doc_uuid="u-1", seq=7, root_digest="ab" * 32, adopt=True),
        M.Hello(doc_uuid="u-2", seq=0),
        M.ChangeSetMsg.make(3, 9, 4, 1, blob),
        M.ChangeSetMsg.make(0, 0, 0, 0, b""),
        M.Ack(seq=9, root_digest="cd" * 32),
        M.ResyncRequest(reason=errors.RESYNC_SEQ, have_seq=3, detail="expected 4"),
        M.ResyncRequest(reason=errors.RESYNC_DIGEST),
        M.Snapshot(seq=12, path="snapshots/s12.FCStd", sha256=sha(b"zip")),
        M.TaskResult.make(5, blob, n_objects=2, n_deleted=1),
        M.ChangeSetMsg.make(9, 12, 2, 0, blob),
        M.TaskRequest("t1", "u-1", 7, {"command": {"command_id": "x"}}, occt_threads=2, id_base=1000, deadline_s=5.0),
        M.TaskReport.make("t1", "done", base_seq=7, committed=True, report={"result": {}}, changeset=blob, n_objects=1),
        M.TaskReport.make("t2", "resync", base_seq=-1),
        M.RelaySet.make(7, 15, [[9, 2, 0, 100], [11, 2, 1, 200]], [blob[:100], blob[100:]], skip=0, root_digest="ef" * 32),
    ]


class WireTests(unittest.TestCase):
    def test_every_message_type_is_registered_once(self):
        self.assertEqual(set(M.MESSAGE_TYPES),
                         {"hello", "changeset", "ack", "resync", "snapshot", "taskresult", "taskrequest", "taskreport",
                          "saverequest", "savereport", "relayset"})
        for kind, cls in M.MESSAGE_TYPES.items():
            self.assertEqual(cls.KIND, kind)
            self.assertTrue(dataclasses.is_dataclass(cls))

    def test_round_trip_every_sample(self):
        for msg in samples():
            header, payload = M.to_wire(msg)
            self.assertEqual(header["kind"], type(msg).KIND)
            self.assertEqual(header["proto"], M.PROTO)
            self.assertEqual(M.from_wire(header, payload), msg, type(msg).__name__)

    def test_round_trip_through_json_text(self):
        for msg in samples():
            header, payload = M.to_wire(msg)
            text = M.header_json(header)
            self.assertEqual(M.from_wire(M.header_from_json(text), payload), msg)
            # canonical text: sorted keys, no spaces, so equal messages give equal bytes
            self.assertEqual(text, M.header_json(json.loads(text)))
            self.assertNotIn(": ", text)
            self.assertNotIn(", ", text)

    def test_payload_never_enters_the_header(self):
        for msg in samples():
            header, payload = M.to_wire(msg)
            self.assertNotIn("payload", header)
            self.assertNotIn("changeset", header)
            self.assertTrue(all(not isinstance(v, (bytes, bytearray)) for v in header.values()))
            json.dumps(header)                                       # must be serialisable
            self.assertEqual(payload is not None, type(msg) in (M.ChangeSetMsg, M.TaskResult, M.TaskReport, M.RelaySet))

    def test_payload_sha_is_recorded_and_verified(self):
        blob = b"change set bytes" * 50
        cs = M.ChangeSetMsg.make(1, 2, 3, 4, blob)
        header, payload = M.to_wire(cs)
        self.assertEqual(header["payload_sha256"], sha(blob))
        tr = M.TaskResult.make(1, blob)
        self.assertEqual(M.to_wire(tr)[0]["changeset_sha256"], sha(blob))

    def test_flipped_payload_byte_is_detected(self):
        for msg in (M.ChangeSetMsg.make(1, 2, 3, 4, b"abcdef" * 20), M.TaskResult.make(1, b"abcdef" * 20)):
            header, payload = M.to_wire(msg)
            bad = bytearray(payload)
            bad[10] ^= 0x01
            with self.assertRaises(errors.PayloadCorrupt):
                M.from_wire(header, bytes(bad))
            with self.assertRaises(errors.PayloadCorrupt):
                M.from_wire(header, payload + b"x")                  # truncation / extension
            with self.assertRaises(errors.PayloadCorrupt):
                M.from_wire(header, payload[:-1])

    def test_missing_payload_is_a_protocol_error(self):
        header, _ = M.to_wire(M.ChangeSetMsg.make(1, 2, 3, 4, b"x"))
        with self.assertRaises(errors.ProtocolMismatch):
            M.from_wire(header, None)

    def test_unknown_kind_and_non_dict_header(self):
        for bad in ({"kind": "bogus", "proto": 1}, {"proto": 1}, [], "hello", None, 7):
            with self.assertRaises(errors.ProtocolMismatch):
                M.from_wire(bad, None)

    def test_unknown_protocol_version(self):
        header, payload = M.to_wire(M.Ack(seq=1, root_digest="x"))
        for proto in (0, 2, 99, None, "1"):
            h = dict(header, proto=proto)
            with self.assertRaises(errors.ProtocolMismatch):
                M.from_wire(h, payload)
        h = dict(header)
        del h["proto"]
        with self.assertRaises(errors.ProtocolMismatch):
            M.from_wire(h, payload)

    def test_missing_required_field(self):
        header, _ = M.to_wire(M.Ack(seq=1, root_digest="x"))
        h = dict(header)
        del h["root_digest"]
        with self.assertRaises(errors.ProtocolMismatch):
            M.from_wire(h, None)
        header, _ = M.to_wire(M.Snapshot(seq=1, path="p", sha256="s"))
        h = dict(header)
        del h["path"]
        with self.assertRaises(errors.ProtocolMismatch):
            M.from_wire(h, None)

    def test_defaults_survive_a_sparse_header(self):
        h = {"kind": "hello", "proto": 1, "doc_uuid": "u", "seq": 5}
        m = M.from_wire(h, None)
        self.assertEqual((m.root_digest, m.adopt), ("", False))
        m = M.from_wire({"kind": "resync", "proto": 1, "reason": errors.RESYNC_CONFLICT}, None)
        self.assertEqual((m.have_seq, m.detail), (-1, ""))

    def test_messages_are_immutable(self):
        for msg in samples():
            with self.assertRaises(dataclasses.FrozenInstanceError):
                msg.proto = 2

    def test_to_wire_rejects_foreign_objects(self):
        for bad in (object(), {"kind": "ack"}, "ack", None, M.Ack):
            with self.assertRaises(errors.ProtocolMismatch):
                M.to_wire(bad)

    def test_header_from_json_rejects_garbage(self):
        for bad in ("", "{", "[1,2]", "7", "null", '"s"'):
            with self.assertRaises(errors.ProtocolMismatch):
                M.header_from_json(bad)

    def test_large_and_empty_payloads(self):
        big = os.urandom(3 * 1024 * 1024)
        m = M.ChangeSetMsg.make(0, 1, 1, 0, big)
        h, p = M.to_wire(m)
        self.assertEqual(M.from_wire(h, p).payload, big)
        e = M.ChangeSetMsg.make(0, 0, 0, 0, b"")
        h, p = M.to_wire(e)
        self.assertEqual(p, b"")
        self.assertEqual(M.from_wire(h, p), e)

    def test_make_coerces_and_copies(self):
        buf = bytearray(b"mutable")
        m = M.ChangeSetMsg.make("3", "9", "4", "1", buf)
        self.assertEqual((m.base_seq, m.to_seq, m.n_objects, m.n_deleted), (3, 9, 4, 1))
        self.assertIsInstance(m.payload, bytes)
        buf[0] = 0
        self.assertEqual(m.payload, b"mutable")
        self.assertEqual(m.payload_sha256, sha(b"mutable"))

    def test_randomised_round_trip(self):
        rng = random.Random(20261107)
        for _ in range(300):
            blob = bytes(rng.randrange(256) for _ in range(rng.randrange(0, 400)))
            msg = rng.choice([
                M.ChangeSetMsg.make(rng.randrange(10 ** 6), rng.randrange(10 ** 6), rng.randrange(1000),
                                    rng.randrange(1000), blob),
                M.TaskResult.make(rng.randrange(10 ** 6), blob, rng.randrange(1000), rng.randrange(1000)),
                M.Hello(doc_uuid="%032x" % rng.getrandbits(128), seq=rng.randrange(10 ** 9),
                        root_digest="%064x" % rng.getrandbits(256), adopt=rng.random() < 0.5),
                M.ResyncRequest(reason=rng.choice(sorted(errors.RESYNC_REASONS)), have_seq=rng.randrange(-1, 99),
                                detail="détail <&>"),
            ])
            h, p = M.to_wire(msg)
            self.assertEqual(M.from_wire(json.loads(M.header_json(h)), p), msg)


class ErrorTaxonomyTests(unittest.TestCase):
    def test_resync_reasons_are_distinct_strings(self):
        reasons = [getattr(errors, n) for n in dir(errors) if n.startswith("RESYNC_") and n != "RESYNC_REASONS"]
        self.assertEqual(len(reasons), len(set(reasons)))
        self.assertEqual(set(reasons), set(errors.RESYNC_REASONS))
        # DESIGN section 2 lists these triggers; each needs a reason code
        for needed in (errors.RESYNC_SEQ, errors.RESYNC_DIGEST, errors.RESYNC_CONFLICT,
                       errors.RESYNC_APPLY_ERROR, errors.RESYNC_PROTO, errors.RESYNC_JOURNAL):
            self.assertIn(needed, errors.RESYNC_REASONS)

    def test_every_error_is_a_replica_error(self):
        for cls in (errors.ProtocolMismatch, errors.PayloadCorrupt, errors.ResyncRequired,
                    errors.ChangeSetConflict, errors.ApplyFailed, errors.DigestMismatch,
                    errors.TransportError):
            self.assertTrue(issubclass(cls, errors.ReplicaError))

    def test_resync_required_carries_reason(self):
        e = errors.ResyncRequired(errors.RESYNC_SEQ, "have 3")
        self.assertEqual((e.reason, e.detail), (errors.RESYNC_SEQ, "have 3"))
        self.assertIn("have 3", str(e))

    def test_digest_mismatch_carries_ids(self):
        self.assertEqual(errors.DigestMismatch("x", [3, 4]).differing, (3, 4))


if __name__ == "__main__":
    unittest.main()
