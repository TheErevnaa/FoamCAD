# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-2256, plain CPython: the first preview of a tool session finds a warm replica.

`SlicedSnapshot` (the whole-document snapshot in short slices), `PoolExecutor.prime_slot` (warm a slot at tool open
without a long GUI-thread turn) and the scheduler rules around it, all on fakes."""
import os
import sys
import tempfile
import types
import unittest

_MODULE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _MODULE not in sys.path:
    sys.path.insert(0, _MODULE)

from foamcad.replica.sliced_snapshot import SlicedSnapshot  # noqa: E402
from foamcad.replica.task_preview import WARM_COMMAND  # noqa: E402
from foamcad.sched.pool_executor import PoolExecutor  # noqa: E402


class FakeApi:
    """A document whose save-copy session finishes after `steps` slices; `script` lists verdicts per slice."""

    def __init__(self, steps=3, script=None):
        self.seqno, self.steps, self.script = 4, steps, list(script or [])
        self.session = None
        self.begun, self.aborted = 0, []

    def seq(self, doc):
        return self.seqno

    def snapshot_busy(self, doc):
        return False

    def begin_snapshot(self, doc, path, omit=()):
        self.begun += 1
        self.omit = tuple(omit)     # BUG-2661: what the copy leaves out
        self.session = 0
        self.path = path

    def step_snapshot(self, doc, ms):
        verdict = self.script.pop(0) if self.script else None
        if verdict == "aborted":
            self.session = None
            return "aborted"
        self.session += 1
        if self.session >= self.steps:
            with open(self.path, "wb") as handle:
                handle.write(b"FCStd")
            self.session = None
            return "done"
        return "running"

    def abort_snapshot(self, doc, reason=""):
        self.aborted.append(reason)
        self.session = None


class Later:
    def __init__(self):
        self.queue = []

    def __call__(self, fn):
        self.queue.append(fn)

    def run(self, limit=100):
        while self.queue and limit:
            limit -= 1
            self.queue.pop(0)()


class SlicedSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.done, self.failed, self.later = [], [], Later()

    def snap(self, api, **kw):
        return SlicedSnapshot(api, object(), os.path.join(self.tmp.name, "s.FCStd"), self.later, self.done.append,
                              self.failed.append, **kw)

    def test_slices_run_on_separate_turns_and_the_file_holds_the_revision_at_the_start(self):
        api = FakeApi(steps=3)
        s = self.snap(api)
        self.assertTrue(s.start())
        self.assertEqual(len(self.later.queue), 1)      # nothing ran yet: one turn per slice
        self.later.run()
        self.assertEqual((s.state, s.slices, s.seq, len(self.done)), ("done", 3, 4, 1))
        self.assertTrue(os.path.isfile(s.path))

    def test_an_edit_restarts_the_session_then_gives_up(self):
        api = FakeApi(steps=2, script=["aborted"])
        s = self.snap(api)
        s.start()
        self.later.run()
        self.assertEqual((s.state, s.aborts, api.begun), ("done", 1, 2))
        api = FakeApi(steps=2, script=["aborted"] * 9)
        s = self.snap(api, max_aborts=2)
        s.start()
        self.later.run()
        self.assertEqual((s.state, len(self.failed)), ("failed", 1))
        self.assertIn("interrupting", s.reason)

    def test_a_revision_that_moved_without_aborting_is_not_accepted(self):
        api = FakeApi(steps=2)
        s = self.snap(api)
        s.start()
        api.seqno = 5            # an edit the session did not notice
        self.later.run(limit=2)
        self.assertEqual(s.aborts, 1)
        self.assertEqual(s.state, "running")

    def test_a_slice_that_waits_for_a_background_serialiser_takes_one_cheap_turn_each(self):
        """BUG-2256: a large shape's BREP is written by a background thread; the session answers "running" on every
        slice until it is ready (the C++ side polls, it never blocks), then copies the bytes in chunks."""
        api = FakeApi(steps=60)
        s = self.snap(api)
        s.start()
        turns = 0
        while self.later.queue:
            self.later.queue.pop(0)()
            turns += 1
        self.assertEqual((s.state, s.slices, len(self.done)), ("done", 60, 1))
        self.assertEqual(turns, 60)       # one slice per turn: no turn loops waiting for the thread

    def test_cancel_aborts_the_session(self):
        api = FakeApi(steps=5)
        s = self.snap(api)
        s.start()
        s.cancel()
        self.later.run()
        self.assertEqual((s.state, api.aborted[-1], len(self.done)), ("cancelled", "cancelled", 0))


# ------------------------------------------------------------------------------------------ the executor
class _Plan:
    kind, bytes, cleanup, messages, to_seq = "snapshot", 0, "", ["m"], 4


class _Master:
    def __init__(self, names, api, tmp, file_base=False, file_ok=True):
        self.api = api
        self.doc = object()
        self.snapshot_dir = tmp
        self.file_base = file_base
        self.file_ok = file_ok
        self.replicas = {n: types.SimpleNamespace(acked_seq=None) for n in names}
        self.planned = []

    def plan_sync(self, name, allow_snapshot=True):
        if not allow_snapshot and not self.file_ok:
            return None
        self.planned.append(name)
        plan = _Plan()
        plan.messages = []
        return plan

    def plan_from_snapshot_file(self, name, path, seq, sha256=None):
        self.sha256 = sha256   # BUG-2652: read off the owner thread by the executor
        plan = _Plan()
        plan.cleanup, plan.to_seq = path, seq
        return plan

    def optimistic(self, name, plan):
        self.replicas[name].acked_seq = plan.to_seq


def executor(tmp, names=("p0", "p1"), **kw):
    ex = object.__new__(PoolExecutor)
    slots = {n: types.SimpleNamespace(ready=True, generation=1, alive=True) for n in names}
    ex.pool = types.SimpleNamespace(usable=lambda: list(names), slots=slots, sent=[],
                                    send=lambda *a: ex.pool.sent.append(a))
    ex.busy, ex.preview_slots, ex.claimed, ex.priming, ex.deferred = {}, [], {}, {}, {}
    ex.shares = {}
    ex.seen = {n: 1 for n in names}
    ex.file_synced, ex.sync_log = set(), []
    ex.master = _Master(names, FakeApi(), tmp, **kw)
    ex.admits = []
    ex.scheduler = types.SimpleNamespace(post=lambda fn: ex.admits.append(fn), _admit=lambda: None)
    return ex


PREVIEW = types.SimpleNamespace(kind="preview")
ROUTED = types.SimpleNamespace(kind="routed")


class PrimeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.later = Later()

    def test_priming_snapshots_in_slices_then_the_slot_is_warm_for_previews(self):
        ex = executor(self.tmp.name)
        self.assertEqual(ex.prime_slot(self.later), "sliced")
        self.assertFalse(ex.can_start(PREVIEW))          # a preview waits for the priming, not for a second snapshot
        # 2D.2a: a compute task waits for the copy being made rather than snapshot the document onto p1 now
        self.assertFalse(ex.can_start(ROUTED))
        self.later.run()
        self.assertTrue(ex.can_start(ROUTED))
        self.assertEqual(ex._free_slot(ROUTED), "p0")    # the worker that holds the copy
        self.assertEqual(ex.master.replicas["p0"].acked_seq, 4)
        self.assertEqual(ex.preview_slots, ["p0"])
        self.assertEqual(ex._free_slot(PREVIEW), "p0")
        self.assertTrue(ex.can_start(PREVIEW))
        self.assertEqual(ex.sync_log[-1][:2], ("p0", "snapshot"))
        self.assertEqual(len(ex.pool.sent), 1)           # the snapshot message went out; no whole-document saveCopy
        self.assertTrue(ex.admits)                       # the scheduler is asked to admit the waiting preview

    def test_a_task_for_a_blank_worker_waits_for_a_sliced_copy_not_a_whole_save(self):
        """2D.5: no prime ran (or the worker was replaced after a cancel): the copy is still made in slices."""
        for task in (PREVIEW, ROUTED):
            ex = executor(self.tmp.name)
            ex.schedule = self.later
            self.assertFalse(ex.can_start(task))
            self.assertEqual(list(ex.priming), ["p0"])
            self.assertEqual(ex.master.planned, [])          # no plan_sync: no whole-document saveCopy
            self.later.run()
            self.assertTrue(ex.can_start(task))
            self.assertEqual(ex.sync_log[-1][:2], ("p0", "snapshot"))

    def test_a_waiting_task_does_not_wait_for_the_display_too(self):
        """BUG-4773: the warmer's copy yields to the display (BUG-4500); a command that needed it waited a minute."""
        warm = types.SimpleNamespace(kind="preview", command=types.SimpleNamespace(command_id=WARM_COMMAND))
        for task in (PREVIEW, ROUTED):
            ex = executor(self.tmp.name)
            ex.schedule, held = Later(), Later()             # `held`: the background turns, which do not come
            self.assertEqual(ex._prime("p0", held, background=True), "sliced")
            self.assertFalse(ex.can_start(warm))
            self.assertEqual(ex.schedule.queue, [])          # background work goes on waiting
            self.assertFalse(ex.can_start(task))
            self.assertFalse(ex.can_start(task))
            self.assertEqual(len(ex.schedule.queue), 1)
            ex.schedule.run()
            self.assertTrue(ex.can_start(task))
            begun = ex.master.api.begun
            held.run()                                       # the old turn comes at last: nothing left to do
            self.assertEqual((ex.master.api.begun, len(ex.pool.sent)), (begun, 1))

    def test_an_already_warm_slot_is_left_alone(self):
        ex = executor(self.tmp.name)
        ex.master.replicas["p0"].acked_seq = 4
        self.assertEqual(ex.prime_slot(self.later), "warm")

    def test_a_file_backed_document_syncs_from_its_file_without_a_snapshot(self):
        ex = executor(self.tmp.name, file_base=True)
        self.assertEqual(ex.prime_slot(self.later), "file")
        self.assertEqual((ex.master.planned, ex.preview_slots), (["p0"], ["p0"]))
        self.assertEqual(ex.master.api.begun, 0)
        ex = executor(self.tmp.name, file_base=True, file_ok=False)     # the file no longer matches: slices
        self.assertEqual(ex.prime_slot(self.later), "sliced")

    def test_failed_priming_frees_the_slot_and_removes_the_file(self):
        ex = executor(self.tmp.name)
        ex.master.api.script = ["aborted"] * 9
        ex.prime_slot(self.later)
        self.later.run()
        self.assertEqual(ex.priming, {})
        self.assertEqual(os.listdir(self.tmp.name), [])
        # BUG-4504: given up only because edits kept aborting it, the copy is not a failure: the preview waits for a
        # new sliced copy instead of falling back to a whole-document saveCopy on the GUI thread
        self.assertEqual(getattr(ex, "prime_failures", 0), 0)
        self.assertFalse(ex.can_start(PREVIEW))
        self.assertEqual(list(ex.priming), ["p0"])

    def test_a_slot_replaced_meanwhile_does_not_get_the_stale_snapshot(self):
        ex = executor(self.tmp.name)
        ex.prime_slot(self.later)
        ex.pool.slots["p0"].generation = 2               # the worker was replaced during the slices
        self.later.run()
        self.assertEqual(ex.pool.sent, [])
        self.assertEqual(ex.priming, {})

    def test_only_one_priming_at_a_time_and_none_without_the_api(self):
        ex = executor(self.tmp.name)
        ex.prime_slot(self.later)
        self.assertEqual(ex.prime_slot(self.later), "busy")
        ex = executor(self.tmp.name)
        ex.master.api = types.SimpleNamespace()
        self.assertEqual(ex.prime_slot(self.later), "unsupported")

    def test_shutdown_cancels_a_priming_in_flight(self):
        ex = executor(self.tmp.name)
        ex.pool.close = lambda: None
        ex.master.close = lambda: None
        ex.prime_slot(self.later)
        ex.shutdown()
        self.later.run()
        self.assertEqual(ex.priming, {})
        self.assertEqual(ex.pool.sent, [])


if __name__ == "__main__":
    unittest.main()
