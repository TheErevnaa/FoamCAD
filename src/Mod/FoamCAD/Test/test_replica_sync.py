# SPDX-License-Identifier: LGPL-2.1-or-later
"""Replica sync protocol (master / worker / spool), over the in-memory fake in replica_fakes.py. Plain CPython."""

import dataclasses
import os
import random
import shutil
import sys
import tempfile
import threading
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from foamcad.replica import (  # noqa: E402
    ChangeSetConflict, DigestMismatch, LoopbackTransport, ProtocolMismatch, ReplicaMaster, ReplicaWorker,
)
from foamcad.replica import digest, errors, messages, par_recompute, spool  # noqa: E402
from foamcad.replica.task_recompute import RecomputeWorker  # noqa: E402
from replica_fakes import FakeApi, FakeDoc, content  # noqa: E402


def setup(verify=True, tomb_cap=100000, ops=0, seed=1):
    api = FakeApi()
    master_doc = FakeDoc(tomb_cap=tomb_cap)
    rng = random.Random(seed)
    for i in range(ops):
        master_doc.random_op(rng, i)
    master = ReplicaMaster(master_doc, api, verify=verify)
    worker = ReplicaWorker(api, verify_digest=verify)
    return api, master_doc, master, worker


class MessageTests(unittest.TestCase):
    def test_round_trip_every_kind(self):
        cs = messages.ChangeSetMsg.make(3, 9, 2, 1, b"payload")
        tr = messages.TaskResult.make(4, b"result", 5, 1)
        for msg in (messages.Hello("u", 1, "d", True), cs, messages.Ack(9, "d"),
                    messages.ResyncRequest("seq_mismatch", 2, "x"), messages.Snapshot(9, "p", "s"), tr):
            header, payload = messages.to_wire(msg)
            self.assertEqual(messages.from_wire(header, payload), msg)

    def test_relay_set_round_trip_and_chunks(self):
        msg = messages.RelaySet.make(4, 9, [[6, 1, 0, 3], [8, 2, 1, 2]], [b"abc", b"de"], skip=1, root_digest="r")
        header, payload = messages.to_wire(msg)
        back = messages.from_wire(header, payload)
        self.assertEqual(back, msg)
        self.assertEqual(list(back.chunks()), [(0, 6, b"abc"), (1, 8, b"de")])
        with self.assertRaises(errors.PayloadCorrupt):
            messages.from_wire(header, b"abcdf")

    def test_corrupt_payload_and_unknown_proto(self):
        header, payload = messages.to_wire(messages.ChangeSetMsg.make(0, 1, 1, 0, b"abc"))
        with self.assertRaises(errors.PayloadCorrupt):
            messages.from_wire(header, b"abd")
        with self.assertRaises(ProtocolMismatch):
            messages.from_wire(dict(header, proto=99), payload)
        with self.assertRaises(ProtocolMismatch):
            messages.from_wire({"kind": "nope", "proto": 1})
        with self.assertRaises(ProtocolMismatch):
            messages.from_wire({"kind": "ack", "proto": 1})  # missing fields

    def test_payload_is_not_in_the_header(self):
        header, _ = messages.to_wire(messages.ChangeSetMsg.make(0, 1, 1, 0, b"abc"))
        self.assertNotIn("payload", header)
        self.assertIn("payload_sha256", header)


class DigestTests(unittest.TestCase):
    def test_root_digest_is_order_free_and_sensitive(self):
        a = {2: "x", 1: "y"}
        self.assertEqual(digest.root_digest(a), digest.root_digest({1: "y", 2: "x"}))
        self.assertNotEqual(digest.root_digest(a), digest.root_digest({1: "y", 2: "z"}))
        self.assertEqual(digest.differing(a, {1: "y", 3: "q"}), [2, 3])


class SyncTests(unittest.TestCase):
    def test_attach_empty_replica_gets_a_snapshot(self):
        api, doc, master, worker = setup(ops=40)
        result = master.attach("r1", LoopbackTransport(worker))
        self.assertEqual(result.kind, "snapshot")
        self.assertEqual(result.reason, errors.RESYNC_NO_DOCUMENT)
        self.assertEqual(content(worker.doc), content(doc))
        self.assertEqual(worker.seq(), doc.seq)

    def test_noop_fast_path_exports_nothing(self):
        api, doc, master, worker = setup(ops=10)
        master.attach("r1", LoopbackTransport(worker))
        before = api.exports
        self.assertEqual(master.sync()[0].kind, "noop")
        self.assertEqual(api.exports, before)

    def test_mixed_operations_keep_digests_equal(self):
        for seed, every in ((1, 1), (2, 7), (3, 50)):
            api, doc, master, worker = setup(ops=20, seed=seed)
            master.attach("r1", LoopbackTransport(worker))
            rng = random.Random(seed * 100)
            for i in range(400):
                doc.random_op(rng, 1000 + i)
                if (i + 1) % every == 0:
                    result = master.sync()[0]
                    self.assertIn(result.kind, ("delta", "noop"), (seed, i, result))
                    self.assertEqual(worker.root_digest(), master.root_digest(), (seed, i))
                    self.assertEqual(worker.seq(), doc.seq)
            master.sync()
            self.assertEqual(content(worker.doc), content(doc))
            self.assertEqual(worker.snapshots, 1)  # only the initial one

    def test_deleted_then_recreated_ids_and_names(self):
        api, doc, master, worker = setup()
        master.attach("r1", LoopbackTransport(worker))
        a = doc.add("Box", Length=1)
        master.sync()
        doc.delete(a)
        b = doc.add("Box", Length=2)
        master.sync()
        self.assertEqual(content(worker.doc), content(doc))
        self.assertNotEqual(a, b)

    def test_two_replicas_independent(self):
        api, doc, master, w1 = setup(ops=5)
        w2 = ReplicaWorker(api)
        master.attach("r1", LoopbackTransport(w1))
        doc.add("A", Length=1)
        master.sync("r1")
        master.attach("r2", LoopbackTransport(w2))
        self.assertEqual(master.acked_seq("r2"), doc.seq)
        doc.add("B", Length=2)
        results = master.sync()
        self.assertEqual({r.kind for r in results}, {"delta"})
        self.assertEqual(content(w1.doc), content(w2.doc))
        self.assertEqual(content(w1.doc), content(doc))

    def test_forced_hash_mismatch_triggers_full_resync(self):
        api, doc, master, worker = setup(ops=15)
        master.attach("r1", LoopbackTransport(worker))
        victim = sorted(worker.doc.objects)[0]
        worker.doc.objects[victim]["props"]["Corrupt"] = "yes"  # replica drift the seq cannot see
        doc.add("New", Length=3)
        result = master.sync()[0]
        self.assertEqual((result.kind, result.reason), ("snapshot", errors.RESYNC_DIGEST))
        self.assertEqual(content(worker.doc), content(doc))
        self.assertEqual(worker.snapshots, 2)
        self.assertEqual(master.sync()[0].kind, "noop")

    def test_replica_behind_the_acked_seq_resyncs(self):
        api, doc, master, worker = setup(ops=5)
        master.attach("r1", LoopbackTransport(worker))
        doc.add("A", Length=1)
        master.sync()
        worker.doc.seq -= 1  # replica lost a step the master thinks it has
        doc.add("B", Length=2)
        result = master.sync()[0]
        self.assertEqual((result.kind, result.reason), ("snapshot", errors.RESYNC_SEQ))
        self.assertEqual(content(worker.doc), content(doc))

    def test_apply_exception_resyncs(self):
        api, doc, master, worker = setup(ops=5)
        master.attach("r1", LoopbackTransport(worker))
        doc.add("A", Length=1)
        api.fail_next_apply = RuntimeError("boom")
        result = master.sync()[0]
        self.assertEqual((result.kind, result.reason), ("snapshot", errors.RESYNC_APPLY_ERROR))
        self.assertEqual(content(worker.doc), content(doc))

    def test_strict_conflict_resyncs(self):
        from replica_fakes import ApiConflict
        api, doc, master, worker = setup(ops=5)
        master.attach("r1", LoopbackTransport(worker))
        doc.add("A", Length=1)
        api.fail_next_apply = ApiConflict("base moved")
        result = master.sync()[0]
        self.assertEqual((result.kind, result.reason), ("snapshot", errors.RESYNC_CONFLICT))

    def test_tombstone_cap_exceeded_resyncs(self):
        api, doc, master, worker = setup(tomb_cap=5, ops=0)
        ids = [doc.add(f"O{i}", Length=i) for i in range(30)]
        master.attach("r1", LoopbackTransport(worker))
        for oid in ids[:20]:
            doc.delete(oid)  # 20 tombstones, cap 5: the floor moves past the replica's seq
        result = master.sync()[0]
        self.assertEqual((result.kind, result.reason), ("snapshot", errors.RESYNC_TOMBSTONES))
        self.assertEqual(content(worker.doc), content(doc))

    def test_export_refusal_resyncs(self):
        api, doc, master, worker = setup(ops=5)
        master.attach("r1", LoopbackTransport(worker))
        doc.add("A", Length=1)
        original = api.export

        def refuse(d, from_seq):
            raise __import__("foamcad.replica.changeset_api", fromlist=["x"]).ApiResyncRequired(errors.RESYNC_JOURNAL)
        api.export = refuse
        result = master.sync()[0]
        api.export = original
        self.assertEqual((result.kind, result.reason), ("snapshot", errors.RESYNC_JOURNAL))

    def test_unrecoverable_mismatch_raises(self):
        api, doc, master, worker = setup(ops=5)
        master.attach("r1", LoopbackTransport(worker))
        doc.add("A", Length=1)
        real_open = api.open_snapshot

        def bad_open(path, name):
            d = real_open(path, name)
            next(iter(d.objects.values()))["props"]["Bad"] = 1
            return d
        api.open_snapshot = bad_open
        worker.doc.objects[sorted(worker.doc.objects)[0]]["props"]["Drift"] = 1
        with self.assertRaises(DigestMismatch):
            master.sync()
        self.assertIsNone(master.acked_seq("r1"))

    def test_unknown_protocol_is_refused(self):
        _api, _doc, _master, worker = setup()
        with self.assertRaises(ProtocolMismatch):
            worker.handle(object())
        reply = worker.handle(messages.Hello("u", 0, "", proto=7))
        self.assertEqual(reply.reason, errors.RESYNC_PROTO)

    def test_verify_off_compares_seq_only(self):
        api, doc, master, worker = setup(verify=False, ops=5)
        master.attach("r1", LoopbackTransport(worker))
        doc.add("A", Length=1)
        self.assertEqual(master.sync()[0].kind, "delta")


class MergeTests(unittest.TestCase):
    def _task(self, worker, label="Task"):
        def work(doc):
            doc.add(label, Length=9)
            doc.set(sorted(doc.objects)[0], "Length", 77)
        return worker.run_task(work)[0]

    def test_merge_without_intervening_commit_adopts_the_sender(self):
        api, doc, master, worker = setup(ops=8)
        master.attach("r1", LoopbackTransport(worker))
        result = self._task(worker)
        master.merge_task_result("r1", result)
        self.assertEqual(content(worker.doc), content(doc))
        self.assertEqual(master.acked_seq("r1"), doc.seq)
        self.assertEqual(worker.seq(), doc.seq)
        self.assertEqual(master.sync()[0].kind, "noop")

    def test_merge_after_an_intervening_commit_keeps_the_sender_in_step(self):
        """BUG-2197: the master moving on no longer forces a snapshot; the sender is rewound and re-synced by delta."""
        api, doc, master, worker = setup(ops=8)
        master.attach("r1", LoopbackTransport(worker))
        result = self._task(worker)
        doc.set(sorted(doc.objects)[1], "Width", 1)  # a commit the task did not see, on other data
        master.merge_task_result("r1", result)
        self.assertEqual(master.acked_seq("r1"), doc.seq)
        self.assertEqual(master.sync()[0].kind, "noop")
        self.assertEqual(content(worker.doc), content(doc))

    def test_conflicting_merge_changes_nothing(self):
        api, doc, master, worker = setup(ops=8)
        master.attach("r1", LoopbackTransport(worker))
        result = self._task(worker)
        first = sorted(doc.objects)[0]
        doc.set(first, "Length", 5)  # the master edited what the task edited
        before, seq = content(doc), doc.seq
        with self.assertRaises(ChangeSetConflict):
            master.merge_task_result("r1", result)
        self.assertEqual(content(doc), before)
        self.assertEqual(doc.seq, seq)

    def test_merge_other_replica_gets_it_as_a_delta(self):
        api, doc, master, w1 = setup(ops=8)
        w2 = ReplicaWorker(api)
        master.attach("r1", LoopbackTransport(w1))
        master.attach("r2", LoopbackTransport(w2))
        master.merge_task_result("r1", self._task(w1))
        results = {r.replica: r.kind for r in master.sync()}
        self.assertEqual(results, {"r1": "noop", "r2": "delta"})
        self.assertEqual(content(w2.doc), content(doc))


class RelayTests(unittest.TestCase):
    """BUG-2240: the replicas of a parallel run settled by the workers' own change sets (`RelaySet`), with no
    export on the master; anything else falls back to the BUG-2266 group export."""

    def _run(self, n=3):
        api, doc, master, _w = setup(ops=8)
        bodies = [doc.add(f"Body{i}", "Part::Box", Length=1) for i in range(n)]
        workers = [ReplicaWorker(api) for _ in range(n)]
        for i, w in enumerate(workers):
            master.attach(f"r{i}", LoopbackTransport(w))
        master.sync()
        base = doc.seq
        relay, merged = par_recompute.Relay(master, base), []
        for i, w in enumerate(workers):          # disjoint objects, as the independent branches of a run are
            result = w.run_task(lambda d, oid=bodies[i], v=1000 + i: d.set(oid, "Length", v))[0]
            info, before, after = master.apply_result(f"r{i}", result)
            master.replicas[f"r{i}"].acked_seq = None
            merged.append((f"r{i}", base))
            relay.merged(types.SimpleNamespace(slot=f"r{i}", applied=(result, info, before, after)))
        return api, doc, master, workers, relay, merged

    def assert_in_step(self, doc, master, workers):
        for i, w in enumerate(workers):
            self.assertEqual(content(w.doc), content(doc))
            self.assertEqual(master.acked_seq(f"r{i}"), doc.seq)
        self.assertEqual({r.kind for r in master.sync()}, {"noop"})

    def test_each_replica_takes_the_other_sets_and_no_export_is_made(self):
        api, doc, master, workers, relay, merged = self._run()
        exports = api.exports
        timings = par_recompute.settle_replicas(master, merged, relay)
        self.assertEqual((timings["relayed"], timings["settle_exports"]), (3, 0))
        self.assertEqual(api.exports, exports)
        self.assertTrue(all(w.log[-1][0] == "relay" for w in workers))
        self.assert_in_step(doc, master, workers)

    def test_a_master_commit_after_the_merges_falls_back_to_the_group_export(self):
        api, doc, master, workers, relay, merged = self._run()
        doc.set(sorted(doc.objects)[-1], "Width", 3)          # the master moved by something other than the merges
        self.assertFalse(relay.contiguous())
        timings = par_recompute.settle_replicas(master, merged, relay)
        self.assertNotIn("relayed", timings)
        self.assertEqual(timings["settle_exports"], 1)
        self.assert_in_step(doc, master, workers)

    def test_a_bin_merged_from_another_base_falls_back(self):
        api, doc, master, workers, relay, merged = self._run()
        relay.base -= 1
        self.assertIsNone(relay.settle(merged))

    def test_a_replica_that_left_its_own_result_resyncs_and_is_resnapshotted(self):
        api, doc, master, workers, relay, merged = self._run()
        api.adopt_seq(workers[1].doc, 1)                       # no longer where its task left it
        par_recompute.settle_replicas(master, merged, relay)
        self.assertIsNone(master.acked_seq("r1"))
        self.assertEqual(master.acked_seq("r0"), doc.seq)
        master.sync()
        self.assertEqual(content(workers[1].doc), content(doc))

    def test_a_failed_apply_resyncs(self):
        api, doc, master, workers, relay, merged = self._run()
        api.fail_next_apply = RuntimeError("boom")
        par_recompute.settle_replicas(master, merged, relay)
        self.assertIsNone(master.acked_seq("r0"))
        self.assertEqual(master.acked_seq("r2"), doc.seq)


class DeferredRelayTests(unittest.TestCase):
    """BUG-2240: a recompute replica keeps the other bins' sets of a relay instead of restoring them, drops kept sets a
    later relay replaces, and applies them before anything could read them."""

    def _round(self, api, doc, master, workers, bodies, value, prop="Length"):
        base = doc.seq
        relay, merged = par_recompute.Relay(master, base), []
        for i, w in enumerate(workers):
            result = w.run_task(lambda d, oid=bodies[i], v=value + i: d.set(oid, prop, v))[0]
            info, before, after = master.apply_result(f"r{i}", result)
            master.replicas[f"r{i}"].acked_seq = None
            merged.append((f"r{i}", base))
            relay.merged(types.SimpleNamespace(slot=f"r{i}", applied=(result, info, before, after)))
        return par_recompute.settle_replicas(master, merged, relay)

    def _setup(self, n=3):
        api, doc, master, _w = setup(verify=False, ops=8)
        bodies = [doc.add(f"Body{i}", "Part::Box", Length=1) for i in range(n)]
        workers = [RecomputeWorker(api, verify_digest=False) for _ in range(n)]
        for i, w in enumerate(workers):
            master.attach(f"r{i}", LoopbackTransport(w))
        master.sync()
        return api, doc, master, workers, bodies

    def test_the_other_sets_are_kept_unapplied_and_replaced_by_the_next_relay(self):
        api, doc, master, workers, bodies = self._setup()
        applies = api.applies
        timings = self._round(api, doc, master, workers, bodies, 1000)
        self.assertEqual(timings["relayed"], 3)
        self.assertEqual(api.applies, applies + 3)               # the three merges on the master, nothing on a replica
        for i, w in enumerate(workers):
            self.assertEqual(w.log[-1][0], "relay-deferred")
            self.assertEqual(len(w.deferred), 2)
            self.assertEqual(master.acked_seq(f"r{i}"), doc.seq)
            self.assertEqual(w.doc.objects[bodies[i]], doc.objects[bodies[i]])
            self.assertNotEqual(content(w.doc), content(doc))
        applies = api.applies
        self._round(api, doc, master, workers, bodies, 2000)
        self.assertEqual(api.applies, applies + 3)
        for w in workers:
            self.assertEqual(len(w.deferred), 2)
            self.assertIn("2 replaced", w.log[-1][1])
            self.assertTrue(w.apply_deferred())
            self.assertEqual(content(w.doc), content(doc))
            self.assertEqual(w.seq(), doc.seq)

    def test_a_set_the_next_relay_replaces_only_in_part_is_kept_and_applied_in_order(self):
        api, doc, master, workers, bodies = self._setup()
        self._round(api, doc, master, workers, bodies, 1000)
        self._round(api, doc, master, workers, bodies, 7, prop="Width")
        for w in workers:
            self.assertEqual(len(w.deferred), 4)
            self.assertTrue(w.apply_deferred())
            self.assertEqual(content(w.doc), content(doc))

    def test_a_change_set_that_meets_a_kept_set_applies_it_first_and_one_that_does_not_passes(self):
        api, doc, master, workers, bodies = self._setup()
        self._round(api, doc, master, workers, bodies, 1000)
        sheet = doc.add("Params", "Spreadsheet::Sheet")
        doc.set(sheet, "A1", 5)
        master.sync()                                            # creates an object: every replica applies first
        self.assertTrue(all(not w.deferred and content(w.doc) == content(doc) for w in workers))
        self._round(api, doc, master, workers, bodies, 2000)
        doc.set(sheet, "A1", 6)
        master.sync()                                            # touches nothing kept: passes
        self.assertTrue(all(len(w.deferred) == 2 for w in workers))
        doc.set(bodies[0], "Label", "renamed")
        master.sync()                                            # Body0 is kept by r1 and r2, not by r0
        self.assertEqual(len(workers[0].deferred), 2)
        self.assertEqual([len(w.deferred) for w in workers[1:]], [0, 0])
        for i, w in enumerate(workers):
            self.assertEqual(master.acked_seq(f"r{i}"), doc.seq)
            w.apply_deferred()
            self.assertEqual(content(w.doc), content(doc))

    def test_a_kept_set_that_fails_to_apply_resyncs_and_the_snapshot_clears_it(self):
        api, doc, master, workers, bodies = self._setup()
        self._round(api, doc, master, workers, bodies, 1000)
        api.fail_next_apply = RuntimeError("boom")
        doc.set(bodies[0], "Label", "renamed")
        master.sync("r1")
        self.assertEqual((workers[1].deferred, workers[1].dirty), ([], False))   # resynced: the snapshot cleared it
        self.assertEqual(content(workers[1].doc), content(doc))
        self.assertTrue(any(kind == "snapshot" for kind, _d in workers[1].log))

    def test_a_relay_asking_for_a_digest_or_a_digesting_replica_applies_at_once(self):
        api, doc, master, workers, bodies = self._setup()
        for w in workers:
            w.verify_digest = True
        self._round(api, doc, master, workers, bodies, 1000)
        self.assertTrue(all(w.log[-1][0] == "relay" and not w.deferred for w in workers))

    def test_changed_objects_reads_the_head_of_a_native_set(self):
        import io
        import zipfile
        from foamcad.replica.changeset_api import changed_objects

        def zipped(deleted="", objects=""):
            count = objects.count("<Object ")
            nl = chr(10)
            xml = nl.join([
                "<?xml version='1.0' encoding='utf-8'?>",
                '<Document SchemaVersion="4" FileVersion="1">',
                '<ChangeSet proto="1" from="4" to="9" baseDocUuid="u" nExpectedObjects="7"/>',
                '<Deleted Count="%d">' % deleted.count("<Obj "), deleted + "</Deleted>",
                '<Objects Count="%d">' % count, objects + "</Objects>",
                '<ObjectData Count="%d">' % count, '<Object name="Fake">', "x" * 70000, "</Object>",
                "</ObjectData>", "</Document>", ""])
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
                archive.writestr("Document.xml", xml)
                archive.writestr("PartShape.bin", b"brep")
            return buffer.getvalue()

        nl = chr(10)
        box = '<Object type="Part::Box" name="Box01" id="3" Touched="1" Props="Length,Placement,Shape" Removed="0">' + nl + "</Object>" + nl
        cut = '<Object type="Part::Cut" name="Cut01" id="5" Props="" Removed="0">' + nl + "</Object>" + nl
        bad = '<Object type="Part::Cut" name="Cut02" id="6" Invalid="1" Error="a &gt; b" Props="" Removed="0">' + nl + "</Object>" + nl
        self.assertEqual(changed_objects(zipped(objects=box + cut + bad)),
                         {"Box01": frozenset({"Length", "Placement", "Shape"}), "Cut01": frozenset(),
                          "Cut02": frozenset({"#invalid"})})
        self.assertIsNone(changed_objects(zipped(objects=box.replace(' Touched="1"', ' Created="1"'))))
        self.assertIsNone(changed_objects(zipped(objects=box.replace('Removed="0">', 'Removed="1">'))))
        self.assertIsNone(changed_objects(zipped(deleted='<Obj id="8" name="Old"/>' + nl, objects=box)))
        self.assertIsNone(changed_objects(b"not a zip"))

    def test_a_change_set_listing_a_kept_object_for_its_touched_flag_alone_passes(self):
        api, doc, master, workers, bodies = self._setup(n=2)
        self._round(api, doc, master, workers, bodies, 1000)
        w = workers[0]
        heads = {"touch": {"Body1": frozenset(), "Params": frozenset({"A1"})},
                 "invalid": {"Body1": frozenset({"#invalid"})}, "write": {"Body1": frozenset({"Length"})}}
        w.api = types.SimpleNamespace(changed_objects=lambda data: heads[data.decode()])
        msg = lambda head: messages.ChangeSetMsg.make(4, 5, 1, 0, head.encode())
        self.assertTrue(w._passes(msg("touch")))
        self.assertFalse(w._passes(msg("invalid")))
        self.assertFalse(w._passes(msg("write")))
        self.assertFalse(w._passes(dataclasses.replace(msg("touch"), rewind=True)))

    def test_a_task_reading_a_kept_object_applies_the_kept_sets_first(self):
        api, doc, master, workers, bodies = self._setup(n=2)
        self._round(api, doc, master, workers, bodies, 1000)
        w = workers[0]
        names = {oid: o["name"] for oid, o in w.doc.objects.items()}
        objs = {name: types.SimpleNamespace(Name=name, OutList=[]) for name in names.values()}
        objs["Cut0"] = types.SimpleNamespace(Name="Cut0", OutList=[objs["Body0"]])
        objs["Cut9"] = types.SimpleNamespace(Name="Cut9", OutList=[objs["Body1"]])
        w.doc.getObject = objs.get
        request = lambda name: messages.TaskRequest("t", "uid-1", w.seq(), body={"task": "recompute", "objects": [name]})
        self.assertFalse(w._reads_deferred(request("Cut0")))
        self.assertTrue(w._reads_deferred(request("Cut9")))
        self.assertTrue(w._reads_deferred(request("Body1")))


class SpoolTests(unittest.TestCase):
    def test_master_and_worker_through_a_spool_directory(self):
        api, doc, master, worker = setup(ops=12)
        directory = tempfile.mkdtemp(prefix="replica-spool-test-")
        thread = threading.Thread(target=spool.serve, args=(worker, directory), kwargs={"poll": 0.002}, daemon=True)
        thread.start()
        try:
            transport = spool.SpoolTransport(directory, timeout=30, poll=0.002)
            self.assertEqual(master.attach("r1", transport).kind, "snapshot")
            rng = random.Random(5)
            for i in range(60):
                doc.random_op(rng, 500 + i)
                if i % 10 == 9:
                    self.assertEqual(master.sync()[0].kind, "delta")
            self.assertEqual(content(worker.doc), content(doc))
            self.assertEqual(transport.shutdown()["kind"], "bye")
            thread.join(10)
            self.assertFalse(thread.is_alive())
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def test_shared_memory_payloads_round_trip_and_are_freed_once_taken(self):
        """BUG-2240: with `shared` both sides pass payloads in named blocks; no .bin file is written, and a block is
        closed once its reader has the message."""
        if not spool.SHARED_MEMORY:
            self.skipTest("shared-memory spool is Windows only")
        api, doc, master, worker = setup(ops=12)
        directory = tempfile.mkdtemp(prefix="replica-spool-test-")
        thread = threading.Thread(target=spool.serve, args=(worker, directory),
                                  kwargs={"poll": 0.002, "shared": True}, daemon=True)
        thread.start()
        try:
            transport = spool.SpoolTransport(directory, timeout=30, poll=0.002, shared=True)
            self.assertEqual(master.attach("r1", transport).kind, "snapshot")
            rng = random.Random(7)
            for i in range(30):
                doc.random_op(rng, 700 + i)
                if i % 10 == 9:
                    self.assertEqual(master.sync()[0].kind, "delta")
            self.assertEqual(content(worker.doc), content(doc))
            self.assertEqual(transport._blocks, {})          # every request block freed when its reply came
            self.assertEqual([f for f in os.listdir(directory) if f.endswith(".bin")], [])
            self.assertEqual(transport.shutdown()["kind"], "bye")
            thread.join(10)
            self.assertFalse(thread.is_alive())
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def test_a_shared_payload_whose_block_is_gone_reads_as_none(self):
        if not spool.SHARED_MEMORY:
            self.skipTest("shared-memory spool is Windows only")
        directory = tempfile.mkdtemp(prefix="replica-spool-test-")
        try:
            block = spool.write(directory, "req", 0, {"kind": "x"}, b"payload", shared=True)
            self.assertIsNotNone(block)
            self.assertEqual(spool.read(directory, "req", 0), ({"kind": "x"}, b"payload"))
            block.close()
            self.assertEqual(spool.read(directory, "req", 0), ({"kind": "x"}, None))
            self.assertIsNone(spool.write(directory, "req", 1, {"kind": "y"}, b"", shared=True))   # empty: no block
            self.assertIsNone(spool.write(directory, "req", 2, {"kind": "z"}, b"file"))           # not opted in
            self.assertEqual(spool.read(directory, "req", 2), ({"kind": "z"}, b"file"))
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def test_a_master_waiting_on_several_folders_wakes_on_a_reply_in_any_of_them(self):
        import time
        root = tempfile.mkdtemp()
        folders = [os.path.join(root, f"w{i}") for i in range(3)]
        for folder in folders:
            os.makedirs(folder)
        waiter = spool.DirectoriesWaiter(folders)
        try:
            if not waiter.os_wait:
                self.skipTest("no OS change notifications here")
            timer = threading.Timer(0.2, lambda: open(os.path.join(folders[2], "rep-00000000.json"), "w").close())
            timer.start()
            started = time.monotonic()
            waiter.wait(5.0)
            waited = time.monotonic() - started
            timer.join()
            self.assertGreater(waited, 0.1)          # it slept ...
            self.assertLess(waited, 2.0)             # ... until the reply, not the timeout
        finally:
            waiter.close()
            shutil.rmtree(root)
        self.assertFalse(spool.DirectoriesWaiter([]).os_wait)   # nothing to wait on: the caller polls

    def test_serve_stops_when_idle(self):
        _api, _doc, _master, worker = setup()
        directory = tempfile.mkdtemp(prefix="replica-spool-test-")
        try:
            self.assertEqual(spool.serve(worker, directory, poll=0.001, idle_timeout=0.05), 0)
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def test_read_retries_a_windows_sharing_violation(self):
        """BUG-2196: a transient PermissionError on the header or payload read is retried, not raised."""
        from pathlib import Path
        directory = tempfile.mkdtemp(prefix="replica-spool-test-")
        try:
            spool.write(directory, "req", 0, {"kind": "x"}, b"payload")
            real_text, real_bytes = Path.read_text, Path.read_bytes
            failures = {"text": 3, "bytes": 3}

            def flaky_text(self, *a, **k):
                if failures["text"] > 0:
                    failures["text"] -= 1
                    raise PermissionError(13, "sharing violation")
                return real_text(self, *a, **k)

            def flaky_bytes(self, *a, **k):
                if failures["bytes"] > 0:
                    failures["bytes"] -= 1
                    raise PermissionError(13, "sharing violation")
                return real_bytes(self, *a, **k)

            Path.read_text, Path.read_bytes = flaky_text, flaky_bytes
            try:
                header, payload = spool.read(directory, "req", 0)
            finally:
                Path.read_text, Path.read_bytes = real_text, real_bytes
            self.assertEqual((header["kind"], payload), ("x", b"payload"))
        finally:
            shutil.rmtree(directory, ignore_errors=True)

    def test_read_gives_up_on_a_persistent_permission_error(self):
        from pathlib import Path
        directory = tempfile.mkdtemp(prefix="replica-spool-test-")
        old, real = spool.READ_RETRY_SECONDS, Path.read_text
        try:
            spool.write(directory, "req", 0, {"kind": "x"})
            spool.READ_RETRY_SECONDS = 0.02

            def denied(self, *a, **k):
                raise PermissionError(13, "denied")

            Path.read_text = denied
            try:
                with self.assertRaises(PermissionError):
                    spool.read(directory, "req", 0)
            finally:
                Path.read_text = real
        finally:
            spool.READ_RETRY_SECONDS = old
            shutil.rmtree(directory, ignore_errors=True)

    def test_serve_polls_fast_while_requests_are_arriving(self):
        """BUG-2198: after the first request the idle poll drops from 10 ms to ~1 ms (HOT_POLL)."""
        self.assertLessEqual(spool.HOT_POLL, 0.0011)
        _api, _doc, master, worker = setup()
        directory = tempfile.mkdtemp(prefix="replica-spool-test-")
        sleeps = []
        real_sleep = spool.time.sleep
        try:
            thread = threading.Thread(target=spool.serve, args=(worker, directory), daemon=True)
            # BUG-2670: time.sleep is process-wide; record only the server thread's sleeps
            spool.time.sleep = lambda s: (threading.current_thread() is thread and sleeps.append(s), real_sleep(s))[1]
            thread.start()
            transport = spool.SpoolTransport(directory, timeout=30)
            transport.request(messages.Hello("u", 0, ""))
            sleeps.clear()
            real_sleep(0.05)
            probe = spool.DirectoryWaiter(directory)
            if probe.os_wait:   # BUG-2483: the server blocks in the OS until the next rename; it does not poll at all
                probe.close()
                self.assertEqual(sleeps, [])
            else:
                self.assertTrue(sleeps and max(sleeps) <= 0.0011, sleeps[:5])
            transport.shutdown()
            thread.join(10)
        finally:
            spool.time.sleep = real_sleep
            shutil.rmtree(directory, ignore_errors=True)


class BlankBaseTests(unittest.TestCase):
    """BUG-2586: a never-saved document seeds a replica from an empty document plus the delta from seq 0."""

    def _send(self, worker, plan):
        reply = None
        for msg in plan.messages:
            reply = messages.from_wire(*messages.to_wire(worker.handle(messages.from_wire(*messages.to_wire(msg)))))
        return reply

    def _armed(self, ops=30):
        api, doc, master, worker = setup(ops=ops)
        master.file_base = True
        master.attach_nowait("r")
        return api, doc, master, worker

    def test_blank_base_reproduces_the_document_without_a_snapshot(self):
        api, doc, master, worker = self._armed()
        master.blank_base = True
        plan = master.plan_sync("r", allow_snapshot=False)
        self.assertIsNotNone(plan)
        first = plan.messages[0]
        self.assertEqual((first.blank_uid, first.path, first.sha256), (doc.Uid, "", ""))
        self.assertTrue(master.note_ack("r", plan, self._send(worker, plan)))
        self.assertEqual(content(worker.doc), content(doc))
        self.assertEqual(worker.seq(), doc.seq)
        self.assertEqual(api.doc_uuid(worker.doc), doc.Uid)
        self.assertTrue(master.replicas["r"].blank)
        self.assertIn(("snapshot", "%d blank" % 0), worker.log)
        rng = random.Random(5)
        for i in range(20):     # later edits are ordinary deltas on the blank-based replica
            doc.random_op(rng, 500 + i)
        plan = master.plan_sync("r", allow_snapshot=False)
        self.assertEqual(plan.kind, "delta")
        self.assertTrue(master.note_ack("r", plan, self._send(worker, plan)))
        self.assertEqual(content(worker.doc), content(doc))

    def test_off_by_default_and_never_past_a_tombstone_floor(self):
        api, doc, master, worker = self._armed()
        self.assertIsNone(master.plan_sync("r", allow_snapshot=False))     # blank_base not switched on
        master.blank_base = True
        doc.floor = 3
        self.assertIsNone(master.plan_sync("r", allow_snapshot=False))     # seq 0 is no longer reachable

    def test_a_save_drops_a_blank_based_replica(self):
        api, doc, master, worker = self._armed()
        master.blank_base = True
        plan = master.plan_sync("r", allow_snapshot=False)
        master.note_ack("r", plan, self._send(worker, plan))
        master.blank_base = False
        master.drop_blank("r")
        self.assertIsNone(master.replicas["r"].acked_seq)
        self.assertIsNone(master.plan_sync("r", allow_snapshot=False))     # no file: the save falls back
        full = master.plan_sync("r")                                       # a real snapshot clears the mark
        self.assertFalse(master.replicas["r"].blank)
        self.assertEqual(full.messages[0].blank_uid, "")

    def test_snapshot_wire_keeps_blank_uid_and_reads_an_old_header(self):
        msg = messages.Snapshot(0, "", "", blank_uid="u-1")
        self.assertEqual(messages.from_wire(*messages.to_wire(msg)), msg)
        header, _ = messages.to_wire(messages.Snapshot(4, "p", "s"))
        header.pop("blank_uid")
        self.assertEqual(messages.from_wire(header).blank_uid, "")

    def test_foamapp_api_answers_with_the_alias_until_closed(self):
        from foamcad.replica.changeset_api import FoamAppApi

        made, closed = [], []

        class Doc:
            def __init__(self, name):
                self.Name, self.Uid = name, "own-" + name

        app = types.SimpleNamespace(newDocument=lambda name, label, hidden: made.append((name, hidden)) or Doc(name),
                                    closeDocument=closed.append)
        api = FoamAppApi(app)
        doc = api.new_blank("Replica", "master-uid")
        self.assertEqual(made, [("Replica", True)])
        self.assertEqual(api.doc_uuid(doc), "master-uid")
        self.assertEqual(api.doc_uuid(Doc("Other")), "own-Other")
        api.close(doc)
        self.assertEqual(closed, ["Replica"])
        self.assertEqual(api.doc_uuid(doc), "own-Replica")


class OffloadHookTests(unittest.TestCase):
    def _service(self, master):
        from foamcad.offload.service import OffloadService
        service = OffloadService.__new__(OffloadService)
        service.replica_master, service.replica_errors = master, []
        return service

    def test_sync_runs_before_staging_and_records_timings(self):
        api, doc, master, worker = setup(ops=5)
        master.attach("r1", LoopbackTransport(worker))
        doc.add("A", Length=1)
        job = types.SimpleNamespace(timings={}, job_id="job-1")
        self._service(master)._sync_replicas(job)
        self.assertEqual(content(worker.doc), content(doc))
        self.assertGreater(job.timings["replica_sync_bytes"], 0)

    def test_inline_execution_and_failures_fall_back(self):
        api, doc, master, worker = setup(ops=5)
        master.attach("r1", LoopbackTransport(worker))
        doc.add("A", Length=1)
        job = types.SimpleNamespace(timings={}, job_id="job-1")
        old = os.environ.get("FOAMCAD_EXECUTION")
        os.environ["FOAMCAD_EXECUTION"] = "inline"
        try:
            self._service(master)._sync_replicas(job)
        finally:
            if old is None:
                del os.environ["FOAMCAD_EXECUTION"]
            else:
                os.environ["FOAMCAD_EXECUTION"] = old
        self.assertEqual(job.timings, {})
        self.assertNotEqual(content(worker.doc), content(doc))  # nothing was sent
        master.sync = lambda: (_ for _ in ()).throw(RuntimeError("down"))
        service = self._service(master)
        service._sync_replicas(job)
        self.assertEqual(job.timings["replica_sync_failed"], 1.0)
        self.assertIn("operand snapshot", service.replica_errors[0])

    def test_no_master_is_a_no_op(self):
        job = types.SimpleNamespace(timings={}, job_id="j")
        self._service(None)._sync_replicas(job)
        self.assertEqual(job.timings, {})


class ObserverSkipTests(unittest.TestCase):
    """Applying a change set must not trigger the master-only observers."""

    class Doc:
        Transacting = False
        Restoring = False
        ApplyingChangeSet = True
        Name = "D"

    def test_merge_observer_skips(self):
        from foamcad.cad import merge_observer
        observer = merge_observer.MergeFrameObserver.__new__(merge_observer.MergeFrameObserver)
        observer._syncing, observer.skip, observer._moved = False, None, {}

        class Obj:
            TypeId = "PartDesign::Body"
            Document = ObserverSkipTests.Doc()
        import foamcad.cad.partdesign as partdesign
        called = []
        original = partdesign.sync_merge_frames
        partdesign.sync_merge_frames = lambda doc: called.append(doc) or []
        stub = types.ModuleType("FoamApp")
        stub.getActiveTransaction = lambda: None
        had = sys.modules.get("FoamApp")
        sys.modules["FoamApp"] = stub
        try:
            observer.slotChangedObject(Obj(), "Placement")
            self.assertEqual(called, [])
            Obj.Document.ApplyingChangeSet = False
            observer.slotChangedObject(Obj(), "Placement")
            self.assertEqual(len(called), 1)
        finally:
            partdesign.sync_merge_frames = original
            if had is None:
                del sys.modules["FoamApp"]
            else:
                sys.modules["FoamApp"] = had

    def test_sources_carry_the_skip(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        for rel in ("foamcad/cad/merge_observer.py", "foamcad/cad/assembly_configs.py", "Gui/history_observer.py"):
            with open(os.path.join(root, rel), encoding="utf-8") as handle:
                self.assertIn("ApplyingChangeSet", handle.read(), rel)


if __name__ == "__main__":
    unittest.main()
