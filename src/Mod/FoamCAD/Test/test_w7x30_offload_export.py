# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3299 / BUG-2226 / BUG-2243 (W7-X30), plain CPython on fakes.

Row 1: the background warmer no longer writes change sets on the GUI thread. `FoamAppApi.begin_export` wraps
`Document.beginExportChangeSet` (the set's data is taken at once, its ZIP is written on a C++ thread);
`ReplicaMaster.begin_plan` / `begin_settle` return a `PendingPlan` for it; `PoolExecutor.keep_warm` waits for it off the
owner thread and sends it only to the replica it was planned for.
Row 3: the armed file's sha256 is read on its own thread (`arm_file_base`), with the same digest as before.
"""
import hashlib
import os
import random
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from foamcad.replica import LoopbackTransport, ReplicaMaster, ReplicaWorker, master as master_mod, messages  # noqa: E402
from foamcad.replica.changeset_api import ApiResyncRequired, ExportJob, FoamAppApi  # noqa: E402
from foamcad.replica.errors import RESYNC_TOMBSTONES  # noqa: E402
from foamcad.sched.pool_executor import PoolExecutor  # noqa: E402
from replica_fakes import FakeApi, FakeDoc, content  # noqa: E402


class _Job:
    """An export whose data was taken at `begin` (like the C++ snapshot) and that lands when `release` is called."""

    def __init__(self, outcome):
        self.outcome, self.landed, self.discarded = outcome, threading.Event(), False

    def release(self):
        self.landed.set()

    def wait(self, timeout_s=None):
        return self.landed.wait(timeout_s)

    def result(self):
        if not self.landed.is_set():
            return None
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return self.outcome

    def discard(self):
        self.discarded = True


class AsyncApi(FakeApi):
    def __init__(self, fail=None):
        super().__init__()
        self.jobs, self.fail = [], fail

    def begin_export(self, doc, from_seq):
        outcome = self.fail if self.fail is not None else self.export(doc, from_seq)   # raises ApiResyncRequired
        self.jobs.append(_Job(outcome))
        return self.jobs[-1]

    def begin_snapshot(self, doc, path, omit=()):    # keep_warm runs only with the sliced snapshot
        raise AssertionError("no snapshot expected")

    def release_all(self):
        for job in self.jobs:
            job.release()


def _edit(doc, n, seed=5):
    """Adds and property edits (what the fake's delta models exactly)."""
    rng = random.Random(seed)
    for i in range(n):
        ids = sorted(doc.objects)
        if not ids or rng.random() < 0.3:
            doc.add(f"Obj{seed}_{i}", "Part::Box", Label=f"L{seed}_{i}", Length=rng.random())
        else:
            doc.set(rng.choice(ids), rng.choice(["Length", "Width", "Label"]), rng.random())


class _Binding:
    """The four C++ bindings, for `ExportJob`."""

    def __init__(self, outcome=None, poll_error=None):
        self.outcome, self.poll_error, self.ready, self.discarded, self.waits = outcome, poll_error, False, [], []

    def beginExportChangeSet(self, from_seq):
        return 7

    def waitExportChangeSet(self, job, wait_ms=-1):
        self.waits.append((job, wait_ms))
        return self.ready

    def pollExportChangeSet(self, job):
        if self.poll_error is not None:
            raise self.poll_error
        return self.outcome if self.ready else None

    def discardExportChangeSet(self, job):
        self.discarded.append(job)


class ExportJobTests(unittest.TestCase):
    def test_result_is_normalised_like_export_and_kept(self):
        doc = _Binding((b"zip", {"from": 2, "to": 5, "objects": 3, "deleted": 1, "created": 0}))
        job = FoamAppApi(types.SimpleNamespace()).begin_export(doc, 2)
        self.assertIsInstance(job, ExportJob)
        self.assertFalse(job.wait(0.25))
        self.assertEqual(doc.waits, [(7, 250)])
        self.assertIsNone(job.result())                       # still being written
        doc.ready = True
        self.assertTrue(job.wait())
        payload, info = job.result()
        self.assertEqual((payload, info["nObjects"], info["nDeleted"], info["nCreated"]), (b"zip", 3, 1, 0))
        doc.outcome = None                                     # taken once: a shared job answers from its own record
        self.assertEqual(job.result()[0], b"zip")

    def test_a_failed_write_raises_runtime_error_and_wait_never_raises(self):
        doc = _Binding(poll_error=RuntimeError("exportChangeSet: disk full"))
        job = ExportJob(doc, 7)
        doc.waitExportChangeSet = lambda *a: (_ for _ in ()).throw(ReferenceError("document closed"))
        self.assertTrue(job.wait(1))
        with self.assertRaises(RuntimeError):
            job.result()

    def test_discard_frees_the_job_once(self):
        doc = _Binding()
        job = ExportJob(doc, 7)
        job.discard()
        job.discard()
        self.assertEqual(doc.discarded, [7])
        with self.assertRaises(RuntimeError):
            job.result()

    def test_a_binding_without_the_call_gives_none_and_resync_is_mapped(self):
        self.assertIsNone(FoamAppApi(types.SimpleNamespace()).begin_export(object(), 0))

        class Resync(Exception):
            pass

        doc = _Binding()
        doc.beginExportChangeSet = lambda seq: (_ for _ in ()).throw(Resync("tombstone floor"))
        with self.assertRaises(ApiResyncRequired) as caught:
            FoamAppApi(types.SimpleNamespace(ResyncRequired=Resync)).begin_export(doc, 0)
        self.assertEqual(caught.exception.reason, RESYNC_TOMBSTONES)


class BeginPlanTests(unittest.TestCase):
    def setUp(self):
        self.api = AsyncApi()
        self.doc = FakeDoc()
        _edit(self.doc, 20, seed=1)
        self.master = ReplicaMaster(self.doc, self.api, verify=True)
        self.workers = {n: ReplicaWorker(self.api, verify_digest=True) for n in ("a", "b")}
        for name, worker in self.workers.items():
            self.master.attach(name, LoopbackTransport(worker))

    def _deliver(self, name, plan):
        reply = None
        for msg in plan.messages:
            reply = self.workers[name].handle(messages.from_wire(*messages.to_wire(msg)))
        return self.master.note_ack(name, plan, reply)

    def test_a_delta_is_planned_without_writing_it_and_converges_when_it_lands(self):
        _edit(self.doc, 6)
        exports = self.api.exports
        pending = self.master.begin_plan("a")
        self.assertTrue(getattr(pending, "pending", False))
        self.assertFalse(pending.wait(0))
        self.api.release_all()
        self.assertTrue(pending.wait(1))
        plan = pending.finish()
        self.assertEqual((plan.kind, plan.to_seq), ("delta", self.doc.seq))
        self.assertTrue(self._deliver("a", plan))
        self.assertEqual(content(self.workers["a"].doc), content(self.doc))
        # the landed export is kept: the second replica at the same revision takes it with no export at all
        plan_b = self.master.begin_plan("b")
        self.assertFalse(getattr(plan_b, "pending", False))
        self.assertEqual(self.api.exports, exports + 1)
        self.assertTrue(self._deliver("b", plan_b))

    def test_replicas_at_the_same_revision_share_one_export_job(self):
        _edit(self.doc, 4)
        first, second = self.master.begin_plan("a"), self.master.begin_plan("b")
        self.assertEqual(len(self.api.jobs), 1)
        self.assertIs(first.job, second.job)
        self.api.release_all()
        self.assertEqual(first.finish().messages[0].payload, second.finish().messages[0].payload)

    def test_nothing_to_write_is_answered_at_once(self):
        self.assertEqual(self.master.begin_plan("a").kind, "noop")
        self.assertEqual(self.api.jobs, [])

    def test_an_edit_while_it_is_written_does_not_leak_into_it(self):
        _edit(self.doc, 3)
        at_begin = self.doc.seq
        pending = self.master.begin_plan("a")
        _edit(self.doc, 3, seed=9)                       # the user goes on editing
        self.api.release_all()
        plan = pending.finish()
        self.assertEqual(plan.to_seq, at_begin)
        self.assertTrue(self._deliver("a", plan))
        nxt = self.master.begin_plan("a")                # the rest follows on the next turn
        self.api.release_all()
        self.assertTrue(self._deliver("a", nxt.finish()))
        self.assertEqual(content(self.workers["a"].doc), content(self.doc))

    def test_a_failed_write_gives_no_plan_and_frees_the_key(self):
        api = AsyncApi(fail=RuntimeError("disk full"))
        master = ReplicaMaster(self.doc, api, verify=False)
        master.attach("a", LoopbackTransport(ReplicaWorker(api)))
        _edit(self.doc, 2)
        pending = master.begin_plan("a")
        api.release_all()
        self.assertIsNone(pending.finish())
        self.assertEqual(master._exports, {})
        self.assertEqual(master.events[-1]["kind"], "export-failed")

    def test_a_refused_export_is_none_and_an_api_without_begin_export_plans_as_before(self):
        _edit(self.doc, 2)
        self.doc.floor = self.doc.seq                   # tombstones past the replica: only a snapshot would do
        self.assertIsNone(self.master.begin_plan("a"))
        self.doc.floor = 0
        api = FakeApi()
        master = ReplicaMaster(self.doc, api, verify=False)
        master.attach("a", LoopbackTransport(ReplicaWorker(api)))
        _edit(self.doc, 2, seed=3)
        self.assertEqual(master.begin_plan("a").kind, "delta")

    def test_a_deferred_settle_is_written_off_thread_and_rewinds(self):
        base = self.doc.seq
        result = messages.TaskResult.make(base, b"{}", 0, 0)
        _edit(self.doc, 3)
        pending = self.master.begin_settle("a", result, base + 1, self.doc.seq)
        self.assertEqual(pending.kind, "settle")
        self.api.release_all()
        msg = pending.finish()
        self.assertTrue(msg.rewind)
        self.assertEqual((msg.base_seq, msg.to_seq), (base, self.doc.seq))
        hello = self.master.begin_settle("a", result, base, base + 1)      # no commit between: a Hello, no export
        self.assertIsInstance(hello, messages.Hello)


class FileBaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.api = AsyncApi()
        self.doc = FakeDoc()
        self.doc.FileName = os.path.join(self.tmp.name, "doc.json")
        self.api.save_snapshot(self.doc, self.doc.FileName)     # the file holds the document at seq 0
        _edit(self.doc, 8)
        self.master = ReplicaMaster(self.doc, self.api, verify=False)

    def _sha(self):
        return hashlib.sha256(Path(self.doc.FileName).read_bytes()).hexdigest()

    def test_the_file_digest_is_read_off_the_owner_thread_with_the_same_value(self):
        threads = []
        real, real_copy = master_mod.snapshot_digest, master_mod.copy_with_digest

        def spy(path, stop=None):
            threads.append(threading.current_thread() is threading.main_thread())
            return real(path, stop)

        def spy_copy(path, dest, stop=None):     # BUG-4548: the digest thread reads the file once, copying it
            threads.append(threading.current_thread() is threading.main_thread())
            return real_copy(path, dest, stop)

        master_mod.snapshot_digest, master_mod.copy_with_digest = spy, spy_copy
        self.addCleanup(setattr, master_mod, "snapshot_digest", real)
        self.addCleanup(setattr, master_mod, "copy_with_digest", real_copy)
        self.master.arm_file_base()
        self.master._file_job.wait(5)
        self.master.attach_nowait("a")
        plan = self.master.plan_sync("a", allow_snapshot=False)
        self.assertEqual(plan.messages[0].sha256, self._sha())
        self.assertEqual(threads, [False])                # read once, on the digest thread

    def test_a_file_changed_after_arming_is_read_again(self):
        self.master.arm_file_base()
        self.master._file_job.wait(5)
        key = self.master._file_armed
        stale = master_mod._FileDigest(key)
        stale.wait(5)
        stale.value = "0" * 64                              # a job whose key no longer matches is not trusted
        stale.key = (key[0], key[1], key[2] + 1)
        self.master._file_job = stale
        self.assertEqual(self.master._file_digest(key), self._sha())

    def test_a_save_stops_the_digest_read_of_its_file_first(self):
        """W7-X38 (BUG-3516): a save's write test opens the file with no sharing; the digest thread must have closed it."""
        started, release = threading.Event(), threading.Event()
        real_open = open

        class SlowFile:
            def __init__(self, handle):
                self.handle = handle

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                self.handle.close()
                return False

            def read(self, n):
                started.set()
                release.wait(5)   # the read is held open until the save stops it
                return self.handle.read(n)

        def slow_open(path, mode="r", *a, **kw):
            handle = real_open(path, mode, *a, **kw)
            return SlowFile(handle) if threading.current_thread().name == "foamcad-file-digest" else handle

        master_mod.open = slow_open
        self.addCleanup(lambda: delattr(master_mod, "open"))
        guard = master_mod._SaveGuard()
        self.master.arm_file_base()
        job = self.master._file_job
        self.assertTrue(started.wait(5))
        self.assertIn(master_mod._path_key(self.doc.FileName), master_mod._READING)
        stopper = threading.Thread(target=guard.slotStartSaveDocument, args=(self.doc, self.doc.FileName))
        stopper.start()
        self.assertTrue(job._stop.wait(5))                  # the save asked the read to stop ...
        release.set()                                       # ... while its block was still being read
        stopper.join(5)
        self.assertTrue(job.wait(0))                        # closed before the save goes on
        self.assertIsNone(job.value)                        # a stopped read is never trusted
        self.assertNotIn(master_mod._path_key(self.doc.FileName), master_mod._READING)
        self.assertEqual(self.master._file_digest(self.master._file_armed), self._sha())   # the owner reads it itself

    def test_a_save_of_another_file_leaves_the_read_alone(self):
        self.master.arm_file_base()
        job = self.master._file_job
        self.assertEqual(master_mod.stop_file_reads(os.path.join(self.tmp.name, "other.json")), 0)
        self.assertTrue(job.wait(5))
        self.assertEqual(job.value, self._sha())

    def test_a_cold_replica_is_seeded_from_the_file_with_the_delta_written_off_thread(self):
        self.master.arm_file_base()
        self.master.attach_nowait("a")
        pending = self.master.begin_plan("a")
        self.assertTrue(getattr(pending, "pending", False))
        self.assertTrue(self.master.replicas["a"].blank is False)
        self.api.release_all()
        self.assertTrue(pending.wait(5))
        plan = pending.finish()
        snap, delta = plan.messages
        # BUG-4548: the replica reads a private copy of the file (same bytes), never the user's file
        self.assertEqual((snap.seq, snap.sha256), (0, self._sha()))
        self.assertNotEqual(os.path.normcase(snap.path), os.path.normcase(self.doc.FileName))
        self.assertEqual(Path(snap.path).read_bytes(), Path(self.doc.FileName).read_bytes())
        self.assertEqual((plan.kind, plan.to_seq, delta.base_seq), ("snapshot", self.doc.seq, 0))
        worker = ReplicaWorker(self.api)
        reply = None
        for msg in plan.messages:
            reply = worker.handle(messages.from_wire(*messages.to_wire(msg)))
        self.assertIsInstance(reply, messages.Ack)
        self.assertEqual(content(worker.doc), content(self.doc))


# -------------------------------------------------------------------------------------------- the executor
class _Pool:
    def __init__(self, names):
        self.slots = {n: types.SimpleNamespace(ready=True, generation=1, alive=True) for n in names}
        self.sent = []

    def usable(self):
        return list(self.slots)

    def send(self, name, msg, callback=None):
        self.sent.append((name, msg))


class KeepWarmOffThreadTests(unittest.TestCase):
    def setUp(self):
        self.api = AsyncApi()
        self.doc = FakeDoc()
        _edit(self.doc, 10, seed=2)
        ex = PoolExecutor.__new__(PoolExecutor)
        ex.pool = _Pool(("p0",))
        ex.busy, ex.preview_slots, ex.claimed, ex.priming, ex.deferred = {}, [], {}, {}, {}
        ex.seen, ex.file_synced, ex.sync_log, ex.verify = {"p0": 1}, set(), [], False
        ex.master = ReplicaMaster(self.doc, self.api, verify=False)
        ex.master.attach_nowait("p0")
        ex.master.replicas["p0"].acked_seq = self.doc.seq            # p0 holds a copy at this revision
        self.waiting = []
        ex.off_thread = lambda work, then: self.waiting.append((work, then))
        ex.scheduler = types.SimpleNamespace(post=lambda fn: fn(), _admit=lambda: None)
        self.ex = ex

    def _land(self):
        self.api.release_all()
        for work, then in self.waiting:
            then(work())
        self.waiting.clear()

    def test_the_delta_is_sent_when_it_lands_not_on_the_warm_turn(self):
        _edit(self.doc, 3)
        self.assertEqual(self.ex.keep_warm(lambda fn: None, 1), "warm")
        self.assertEqual(self.ex.pool.sent, [])                       # nothing written or sent on this turn
        self.assertIn("p0", self.ex.exporting)
        self.ex.keep_warm(lambda fn: None, 1)
        self.assertEqual(len(self.api.jobs), 1)                       # an export in flight is not started again
        self._land()
        self.assertEqual([type(m).__name__ for _n, m in self.ex.pool.sent], ["ChangeSetMsg"])
        self.assertEqual(self.ex.master.replicas["p0"].acked_seq, self.doc.seq)
        self.assertEqual(self.ex.exporting, {})

    def test_a_slot_dispatched_meanwhile_does_not_get_the_stale_delta(self):
        _edit(self.doc, 3)
        self.ex.keep_warm(lambda fn: None, 1)
        self.ex.busy["p0"] = "task"
        self._land()
        self.assertEqual(self.ex.pool.sent, [])
        self.assertIsNotNone(self.ex.master._export_memo)              # but the export is kept for the dispatch

    def test_a_replica_record_that_moved_meanwhile_drops_it(self):
        _edit(self.doc, 3)
        self.ex.keep_warm(lambda fn: None, 1)
        self.ex.master.replicas["p0"].acked_seq = None                 # e.g. a resync answer came in
        self._land()
        self.assertEqual(self.ex.pool.sent, [])

    def test_an_export_given_up_is_discarded(self):
        _edit(self.doc, 3)
        self.ex.keep_warm(lambda fn: None, 1)
        work, then = self.waiting.pop()
        then(False)
        self.assertTrue(self.api.jobs[0].discarded)
        self.assertEqual((self.ex.pool.sent, self.ex.exporting), ([], {}))

    def test_a_deferred_settle_is_exported_off_thread_then_sent(self):
        base = self.doc.seq
        result = messages.TaskResult.make(base, b"{}", 0, 0)
        _edit(self.doc, 3)
        self.ex.deferred["p0"] = (result, base + 1, self.doc.seq)
        self.ex.master.replicas["p0"].acked_seq = None                 # `settled` cleared it
        self.ex.keep_warm(lambda fn: None, 1)
        self.assertEqual(self.ex.pool.sent, [])
        self.assertIn("p0", self.ex.deferred)                          # a dispatch meanwhile still settles it itself
        self._land()
        (name, msg), = self.ex.pool.sent
        self.assertTrue(msg.rewind)
        self.assertEqual(self.ex.master.replicas["p0"].acked_seq, self.doc.seq)
        self.assertEqual(self.ex.deferred, {})


if __name__ == "__main__":
    unittest.main()
