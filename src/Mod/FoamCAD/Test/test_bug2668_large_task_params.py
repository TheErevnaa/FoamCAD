# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2668: a task request's large parameters travel in its payload file, not in its JSON header.

The master builds and writes a task request on the GUI thread (JobHost.submit -> PoolExecutor.start ->
worker_pool send -> spool.write -> messages.header_json). A CAD.CURVATURE read of the pavilion sends its 59027
view-mesh vertices; in the header that was a 325 ms json.dumps on the GUI thread (CXX r12 g1, STACK in iterencode).
Plain CPython, no FoamApp.
"""
import json
import os
import random
import struct
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from foamcad.facade import Actor, Command, CommandResult, EntityRef, Source  # noqa: E402
from foamcad.facade import result_codec as rc  # noqa: E402
from foamcad.facade.envelope import LifecycleState  # noqa: E402
from foamcad.replica import messages, spool, task_preview  # noqa: E402
from foamcad.replica.errors import PayloadCorrupt  # noqa: E402
from foamcad.semantic.ids import new_revision_id  # noqa: E402
from foamcad.sched import executors, state_mirror  # noqa: E402

_REV = new_revision_id()
FACES, VERTICES = 2172, 59027       # the pavilion's view mesh
HEADER_LIMIT = 4096                 # "a few KB"


def _vertices(seed=2668):
    """{face index as text: [[x, y, z, u, v], ...]}, 59027 vertices over 2172 faces, as curvature_map.Site sends."""
    rnd = random.Random(seed)
    per, extra = divmod(VERTICES, FACES)
    return {str(i): [[rnd.uniform(-5e3, 5e3) for _ in range(5)] for _ in range(per + (i < extra))]
            for i in range(FACES)}


def _command(**params):
    return Command(command_id="CAD.CURVATURE", actor=Actor.USER, source=Source.GUI, expected_revision=_REV,
                   idempotency_key="k-2668", params=params)


class _Api:
    def doc_uuid(self, _doc):
        return "u"

    def seq(self, _doc):
        return 7


class RequestTests(unittest.TestCase):
    def setUp(self):
        self.ex = object.__new__(executors.ExecutorBase)
        self.ex.api = _Api()
        self.ex.scheduler = types.SimpleNamespace(facade=types.SimpleNamespace(document=types.SimpleNamespace(Name="D")),
                                                  _stamped=lambda task: task.command)
        patch = mock.patch.object(state_mirror, "export_state", lambda _facade: {"head": "r1"})
        patch.start()
        self.addCleanup(patch.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def request(self, command):
        task = types.SimpleNamespace(task_id="t1", command=command, kind="routed", base_seq=None)
        return self.ex.make_request(task, types.SimpleNamespace(to_seq=7), 1)

    def through_spool(self, request, n=1):
        """What the calling thread serializes, and what the worker reads back (the worker_pool transport)."""
        written = []
        real = messages.header_json

        def record(header):
            text = real(header)
            written.append(len(text))
            return text

        with mock.patch.object(messages, "header_json", record):
            spool.write(self.tmp.name, "req", n, *messages.to_wire(request))
        header, payload = spool.read(self.tmp.name, "req", n)
        return written, messages.from_wire(header, payload), payload

    def test_59k_vertices_leave_a_small_header_and_reach_the_worker_unchanged(self):
        vertices = _vertices()
        written, received, payload = self.through_spool(self.request(_command(vertices=vertices, quantity="gauss")))
        self.assertEqual(len(written), 1)
        self.assertLessEqual(written[0], HEADER_LIMIT, "the JSON header written on the calling thread")
        self.assertIsNotNone(payload)
        command = rc.decode_command(received.body["command"], received.blobs)
        self.assertEqual(command.params["vertices"], vertices)          # every float, bit for bit
        self.assertEqual(command.params["quantity"], "gauss")            # small params stay inline
        self.assertEqual(sum(len(v) for v in command.params["vertices"].values()), VERTICES)

    def test_a_small_request_writes_no_payload_file(self):
        written, received, payload = self.through_spool(self.request(_command(faces=[1, 2, 3])))
        self.assertIsNone(payload)
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "req-00000001.bin")))
        self.assertNotIn("blob_params", received.body["command"])
        self.assertEqual(rc.decode_command(received.body["command"], received.blobs).params["faces"], [1, 2, 3])

    def test_a_large_value_the_payload_cannot_carry_stays_inline_and_round_trips(self):
        refs = [EntityRef("face", "Box#Face%d" % i) for i in range(600)]
        _written, received, payload = self.through_spool(self.request(_command(refs=refs)))
        self.assertIsNone(payload)
        self.assertEqual(rc.decode_command(received.body["command"], received.blobs).params["refs"], refs)

    def test_the_worker_checks_a_payload_value_as_an_inline_one(self):
        bad = {str(i): [[float("nan"), 0.0, 0.0]] * 2 for i in range(400)}
        with self.assertRaises(ValueError):
            rc.encode_command(_command(vertices=bad))                   # inline: refused when it is encoded
        _written, received, _payload = self.through_spool(self.request(_command(vertices=bad)))
        with self.assertRaisesRegex(ValueError, "finite"):
            rc.decode_command(received.body["command"], received.blobs)  # from the payload: refused as well

    def test_a_damaged_payload_is_refused(self):
        request = self.request(_command(vertices=_vertices()))
        header, payload = messages.to_wire(request)
        with self.assertRaises(PayloadCorrupt):
            messages.from_wire(header, payload[:-1] + bytes([payload[-1] ^ 1]))


class WorkerSideTests(unittest.TestCase):
    """The worker's command (task_preview, as worker_facade) holds the vertices the master sent."""

    def test_the_preview_task_runs_with_the_payload_vertices(self):
        import foamcad.facade.preview as fp
        seen = []
        vertices = _vertices(7)
        names, blob = rc.split_large_params({"vertices": vertices, "quantity": "mean"})
        self.assertEqual(names, ["vertices"])
        cmd = _command(vertices=vertices, quantity="mean")
        req = messages.TaskRequest("t1", "u", 7, {"task": "preview", "state": {}, "doc_name": "Replica",
                                                  "command": rc.encode_command(cmd, omit=names)},
                                   blobs=blob, blobs_sha256=messages.sha256(blob))
        req = messages.from_wire(*messages.to_wire(req))

        def run(_facade, command, **_kw):
            seen.append(command)
            return CommandResult(status=LifecycleState.PLANNED, command_id=command.command_id, message="Preview")

        with mock.patch.object(fp, "geometry_preview", run), \
                mock.patch.object(state_mirror, "build_facade", lambda s, d, register=None: types.SimpleNamespace()):
            report = task_preview.handle_task(_Api(), types.SimpleNamespace(Name="Replica"), req)
        self.assertEqual(report.status, "done", report.report)
        self.assertEqual(seen[0].params["vertices"], vertices)
        self.assertEqual(seen[0].params["quantity"], "mean")

    def test_the_payload_gives_back_exactly_what_was_sent(self):
        value = {1: [(0.5, -0.0, 1e300)] * 300, "k": [1, 2, True, None, "s"], "m": [[1.0, 2], [3.0, 4]] * 200,
                 "t": tuple(float(i) for i in range(600)), "e": [], "n": [[], []], "f": {"x": [float("inf")]}}
        names, blob = rc.split_large_params({"v": value})
        self.assertEqual(names, ["v"])
        back = rc._unpack_blob(blob)[0]
        self.assertEqual(repr(back), repr(value))           # same values and the same types (int, bool, tuple...)
        (size,) = struct.unpack_from("<I", blob)
        self.assertNotIn(b"1e+300", blob[4:4 + size])           # the float matrix is binary, not JSON text
        for broken in (blob[:3], blob[:-1], blob + b"x", b"\x05\x00\x00\x00[1,2]"):
            with self.assertRaises(ValueError):
                rc._unpack_blob(broken)

    def test_split_counts_items_to_any_depth_and_stops_early(self):
        self.assertEqual(rc.split_large_params({"a": [[0.0] * 3] * 100})[0], [])        # 400 items: inline
        self.assertEqual(rc.split_large_params({"a": [[0.0] * 3] * 200})[0], ["a"])     # 800 items: payload
        self.assertEqual(rc.split_large_params({"s": "x" * 100000})[0], [])             # text is one value


if __name__ == "__main__":
    unittest.main()
