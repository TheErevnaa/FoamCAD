# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4381 / BUG-3756 (R15-A N3), plain CPython: a preview queued behind a worker copy is admitted when the copy
ends, without a newer value.

On the pavilion the first preview after Pull opened sat at "Calculating exact preview in background" for 6+ min with
the worker idle; typing another value started it at once. `PoolExecutor.can_start` holds a preview while a copy of
the document is being written for a worker (`priming`). A recovery checkpoint or a save ends that copy
(`yield_priming`, BUG-2597) and nothing admitted the queue again: the next admit came only from the next submit.
The same held for a copy yielded while its digest was read, a worker warmed by the background export, and a shared
worker freed by one document while another document's preview waited for it.

A real `Scheduler` drives the BUG-2256 executor fakes (Test/test_prime_preview.py); `Later` is the owner loop.
"""
import os
import sys
import tempfile
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from test_prime_preview import Later, executor  # noqa: E402
from test_sched_preview import _Journal, _command  # noqa: E402

from foamcad.sched.scheduler import Scheduler  # noqa: E402


class _Facade:
    def __init__(self):
        self.journal, self.head, self.scheduler = _Journal(), "r1", None
        self.document = types.SimpleNamespace(Name="pav")


def lane(tmp, ex=None):
    """A scheduler on the fake pool executor; returns (scheduler, executor, owner loop, started tasks)."""
    ex = ex or executor(tmp)
    loop, started = Later(), []
    ex.bind = lambda scheduler: setattr(ex, "scheduler", scheduler)
    ex.start = lambda task, threads: (started.append(task), ex.busy.__setitem__(ex._free_slot(task), task.task_id))
    ex.schedule = loop                     # the copy's slices run on the owner loop too (2D.5)
    scheduler = Scheduler(_Facade(), ex, post=loop, defer=lambda seconds, fn: loop(fn))
    return scheduler, ex, loop, started


class LostWakeUp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_a_preview_held_by_a_copy_a_checkpoint_yields_starts_without_a_new_value(self):
        scheduler, ex, loop, started = lane(self.tmp.name)
        receipt = scheduler.submit_preview(_command(op="DIRECT.PULL.OFFSET_FACE", obj="Roof"))
        self.assertEqual((receipt.state, list(ex.priming)), ("queued", ["p0"]))  # held for the sliced copy
        ex.yield_priming("a recovery checkpoint is starting")                   # autosave._yield_replica_copy
        loop.run()
        self.assertEqual([t.receipt for t in started], [receipt], "the preview waited for a newer value")
        self.assertEqual(receipt.state, "running")

    def test_a_copy_yielded_while_its_digest_is_read_wakes_the_queue(self):
        ex = executor(self.tmp.name)
        snap = types.SimpleNamespace(path=os.path.join(self.tmp.name, "gone.FCStd"))
        ex._primed_digest("p0", snap, "sha")          # `priming` no longer holds it (yielded meanwhile)
        self.assertTrue(ex.admits)

    def test_a_worker_warmed_by_the_background_export_wakes_the_queue(self):
        ex = executor(self.tmp.name)
        plan = types.SimpleNamespace(kind="snapshot", bytes=0, cleanup="", messages=[], to_seq=4)
        pending = types.SimpleNamespace(finish=lambda: plan, claim=lambda: None, discard=lambda: None)
        ex.exporting = {"p1": (pending, None, 1, None)}
        ex._export_done("p1", pending, True)
        self.assertIn("p1", ex.preview_slots)
        self.assertTrue(ex.admits)

    def test_a_shared_worker_freed_by_one_document_wakes_the_others(self):
        ex = executor(self.tmp.name)
        freed = []
        ex.slot_freed = lambda: freed.append("admit all")
        ex.busy["p0"] = "t1"
        ex.scheduler = types.SimpleNamespace(post=lambda fn: None, _admit=lambda: None, on_report=lambda *a: None)
        ex.to_report = lambda _r, reply, worker=None: types.SimpleNamespace(kind="done")
        ex._reply("t1", "p0", object())
        self.assertEqual(freed, ["admit all"])
        ex.claimed["p1"] = "save"
        ex.release_slot("p1")
        self.assertEqual(freed, ["admit all"] * 2)

    def test_a_preview_admitted_beside_the_repair_warm_task_starts_on_the_other_warmed_worker(self):
        """The lead-PC trace (run 5): both workers hold the document's copy (preview_slots p0, p1); Pull opens and its
        BUG-3762 repair warm task (a preview-class task) takes p0; 15 + Tab asks the preview. `can_start` admitted it
        (p1 idle and warmed) but `_free_slot` looked only at p0, so `start` raised "no worker is available" and the
        preview ended as crashed while it was asked."""
        ex = executor(self.tmp.name)
        ex.capacity = 2                           # the pool's size (4 on the lead PC)
        scheduler, ex, loop, started = lane(self.tmp.name, ex)
        ex.preview_slots[:] = ["p0", "p1"]
        for name in ("p0", "p1"):
            ex.master.replicas[name].acked_seq = 4

        def start(task, threads):                 # what PoolExecutor.start does with the slot it is given
            name = ex._free_slot(task)
            if name is None:
                raise RuntimeError("no worker is available")
            task.handle = name
            ex.preview_slots.remove(name)
            ex.preview_slots.insert(0, name)
            ex.busy[name] = task.task_id
            started.append(task)
        ex.start = start
        warm = scheduler.submit_preview(_command(op="FOAMCAD.REPAIR.WARM", obj="Pavilion_Shell_vents50"))
        preview = scheduler.submit_preview(_command(op="DIRECT.OFFSET.FACE", obj="Pavilion_Shell_vents50"))
        loop.run()
        self.assertEqual((warm.state, preview.state), ("running", "running"), preview.detail)
        self.assertEqual([t.handle for t in started], ["p0", "p1"])

    def test_a_preview_refused_while_it_is_asked_reaches_the_card(self):
        """The second half of the trace: the refusal landed inside `show_in_lane`, before it returned "Calculating
        exact preview in background", and that result replaced it on the card for good (300+ s on ERE-3)."""
        from Gui import preview as P
        from Gui import preview_jobs
        from foamcad.facade.envelope import CommandResult, LifecycleState

        refused = CommandResult(status=LifecycleState.FAILED, command_id="DIRECT.OFFSET.FACE", message="refused")

        class Refusing:
            def submit_preview(self, document, facade, command_id, params, then):
                then(refused, None)

        lane = P.PreviewLane(Refusing(), lambda *_a: None)
        called = []
        saved = (P.lane_for, P._context, preview_jobs._CALLBACK)
        P.lane_for, P._context = (lambda _d, _b: lane), (lambda _d, _f: "ctx")
        preview_jobs._CALLBACK = called.append
        try:
            answer = P.show_in_lane("pav", None, "DIRECT.OFFSET.FACE", {"distance": 15}, Refusing())
        finally:
            P.lane_for, P._context, preview_jobs._CALLBACK = saved
        self.assertIs(answer, refused, "the card was left at 'Calculating exact preview'")
        self.assertEqual(called, [])               # answered once, as the call's result

    def test_the_job_host_admits_every_document_when_a_worker_is_freed(self):
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "Gui", "job_host.py")
        with open(path, encoding="utf-8") as handle:
            source = handle.read()
        self.assertTrue("scheduler.executor.slot_freed = lambda: self.owner.call.emit(self._admit_all)" in source)


if __name__ == "__main__":
    unittest.main()
