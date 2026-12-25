# SPDX-License-Identifier: LGPL-2.1-or-later
"""2D.2a / 2D.2 (PLAN-021), plain CPython: the application pool's document lanes, the background warmer turn, the
worker preference, the pinned exceptions and the deferred `then` of a wrapper without one. All on fakes."""
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

_MODULE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _MODULE not in sys.path:
    sys.path.insert(0, _MODULE)
if os.path.join(_MODULE, "Gui") not in sys.path:
    sys.path.insert(0, os.path.join(_MODULE, "Gui"))
if os.path.join(_MODULE, "Test") not in sys.path:
    sys.path.insert(0, os.path.join(_MODULE, "Test"))

from Host import worker_pool as wp  # noqa: E402
from foamcad.facade.envelope import ExecutionMode  # noqa: E402
from foamcad.replica import spool  # noqa: E402
from foamcad.compute import budget  # noqa: E402
from foamcad.sched import scheduler as sched  # noqa: E402
from foamcad.sched.pool_executor import PoolExecutor  # noqa: E402
from foamcad.sched.worker_facade import LaneWorker  # noqa: E402
from test_prime_preview import ROUTED, Later, executor  # noqa: E402

import family_async  # noqa: E402


class _Lane:
    def __init__(self, lane):
        self.lane, self.closed, self.handled = lane, False, []

    def close(self):
        self.closed = True


class LaneWorkerTests(unittest.TestCase):
    def test_each_document_gets_its_own_replica_and_close_lane_drops_only_it(self):
        made = []
        worker = LaneWorker(lambda lane: made.append(_Lane(lane)) or made[-1])
        worker.lanes["d1"] = first = _Lane("d1")
        worker.lanes["d2"] = second = _Lane("d2")
        reply, payload = worker.handle_wire({"kind": "close_lane", "lane": "d1"}, None)
        self.assertEqual((reply, payload), ({"kind": "bye", "lane": "d1"}, None))
        self.assertTrue(first.closed)
        self.assertFalse(second.closed)
        self.assertEqual(sorted(worker.lanes), ["d2"])
        self.assertEqual(made, [])                 # closing an unknown or known lane never makes one

    def test_closing_a_lane_the_worker_never_held_is_harmless(self):
        worker = LaneWorker(lambda lane: self.fail("made a replica to close it"))
        self.assertEqual(worker.handle_wire({"kind": "close_lane", "lane": "d9"}, None)[0]["kind"], "bye")


class LaneTransportTests(unittest.TestCase):
    def test_a_lane_request_names_its_document_in_the_header(self):
        with tempfile.TemporaryDirectory() as tmp:
            transport = wp.LaneTransport(tmp)
            self.assertEqual(transport.send({"kind": "ping"}, "d3"), 0)
            self.assertEqual(transport.send({"kind": "ping"}), 1)
            first, _payload = spool.read(Path(tmp), "req", 0)
            second, _payload = spool.read(Path(tmp), "req", 1)
            self.assertEqual(first.get("lane"), "d3")
            self.assertNotIn("lane", second)


class PoolLaneTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.pool = wp.WorkerPool(self.tmp.name, sys.executable, Path(self.tmp.name), {}, 2,
                                  memory_bytes=1 << 30, enforce_os_limits=False)
        self.sent = []
        self.pool.send = lambda name, msg, callback, lane=None: self.sent.append((name, msg, lane))

    def test_lanes_share_the_pools_busy_and_claimed_records(self):
        a, b = self.pool.lane("d1"), self.pool.lane("d2")
        self.assertIs(a.busy, b.busy)
        self.assertIs(a.claimed, self.pool.claimed)
        a.busy["p0"] = "task"
        self.assertIn("p0", b.busy)              # a worker busy for one document is busy for every document

    def test_two_heavy_edits_of_two_documents_share_the_core_budget(self):
        """BUG-4808: each document counted only its own tasks, so both edits got the whole budget."""
        executors = []
        for lane in ("d1", "d2"):
            ex = object.__new__(PoolExecutor)
            ex.pool = self.pool.lane(lane)
            ex.busy, ex.shares = ex.pool.busy, ex.pool.shares
            executors.append(ex)
        given = []
        with mock.patch.object(budget, "core_budget", return_value=8):
            for name, ex in zip(("p0", "p1"), executors):
                scheduler = types.SimpleNamespace(executor=ex, _running=[])
                threads = sched.Scheduler._threads(scheduler)
                ex.busy[name], ex.shares[name] = "task-" + name, threads
                given.append(threads)
            self.assertEqual(sum(given), 8, given)
            del executors[0].busy["p0"]              # the first ended: its threads are free again
            self.assertEqual(sched.Scheduler._threads(types.SimpleNamespace(executor=executors[1])), 4)

    def test_lane_messages_carry_the_lane_and_close_drops_the_replicas_not_the_workers(self):
        lane = self.pool.lane("d1")
        lane.send("p1", {"kind": "x"}, None)
        self.assertEqual(self.sent, [("p1", {"kind": "x"}, "d1")])
        for slot in self.pool.slots.values():
            slot.alive = True
        lane.close()
        self.assertEqual(sorted(s[0] for s in self.sent[1:]), ["p0", "p1"])
        self.assertTrue(all(s[1] == {"kind": "close_lane"} and s[2] == "d1" for s in self.sent[1:]))
        self.assertFalse(self.pool.closed)
        self.assertIsNone(lane.discard_root())   # the directory is the application pool's


class KeepWarmTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.later = Later()

    def test_two_copies_are_made_one_at_a_time_then_the_document_is_warm(self):
        ex = executor(self.tmp.name)
        self.assertEqual(ex.keep_warm(self.later, 2), "sliced")
        self.assertEqual(ex.keep_warm(self.later, 2), "priming")   # one copy at a time
        self.later.run()
        self.assertEqual(ex.keep_warm(self.later, 2), "sliced")
        self.later.run()
        self.assertEqual(ex.keep_warm(self.later, 2), "warm")
        self.assertTrue(ex._holding("p0") and ex._holding("p1"))

    def test_the_copy_goes_to_the_worker_holding_fewest_other_documents(self):
        ex = executor(self.tmp.name)
        ex.keep_warm(self.later, 1, load={"p0": 3, "p1": 0}.get)
        self.later.run()
        self.assertTrue(ex._holding("p1"))
        self.assertFalse(ex._holding("p0"))
        self.assertEqual(ex.keep_warm(self.later, 1), "warm")

    def test_an_idle_copy_behind_the_master_gets_a_delta_never_a_snapshot(self):
        ex = executor(self.tmp.name)
        ex.keep_warm(self.later, 1)
        self.later.run()
        synced = []
        ex._sync_slot = lambda name, allow_snapshot=True: synced.append((name, allow_snapshot))
        ex.master.api.seqno = 9                      # the document moved on
        ex.master.seq = lambda: ex.master.api.seqno
        self.assertEqual(ex.keep_warm(self.later, 1), "warm")
        self.assertEqual(synced, [("p0", False)])
        ex.busy["p0"] = "task"                       # a busy holder is left alone
        synced.clear()
        ex.keep_warm(self.later, 1)
        self.assertEqual(synced, [])

    def test_bug4810_no_copies_wanted_drops_the_idle_ones_and_a_later_turn_makes_one_again(self):
        ex = executor(self.tmp.name)
        for _ in range(2):
            ex.keep_warm(self.later, 2)
            self.later.run()
        sent = []
        ex.pool.send = lambda name, msg, callback: sent.append((name, msg["kind"]))
        ex.busy["p1"] = "task"
        self.assertEqual(ex.keep_warm(self.later, 0), "warm")
        self.assertEqual(sent, [("p0", "close_lane")])                # the busy one is left alone
        self.assertFalse(ex._holding("p0"))
        self.assertTrue(ex._holding("p1"))
        ex.busy.clear()
        self.assertEqual(ex.keep_warm(self.later, 2), "sliced")

    def test_a_routed_task_goes_to_the_worker_that_holds_the_copy(self):
        ex = executor(self.tmp.name)
        ex.keep_warm(self.later, 1, load={"p0": 1, "p1": 0}.get)
        self.later.run()
        self.assertEqual(ex._free_slot(ROUTED), "p1")


class PinnedTests(unittest.TestCase):
    def test_known_changeset_gaps_are_pinned_and_other_commands_are_not(self):
        s = object.__new__(sched.Scheduler)
        s._is_instant = lambda _id: False
        command = lambda cid: types.SimpleNamespace(command_id=cid, mode=ExecutionMode.EXECUTE)  # noqa: E731
        for cid in sched.CHANGESET_GAPS:
            self.assertEqual(s.classify(command(cid)), "pinned", cid)
        for cid in ("DRAWING.EXPORT.SVG", "DRAWING.EXPORT.PDF"):  # BUG-2445: TechDrawGui is in the GUI process only
            self.assertEqual(s.classify(command(cid)), "pinned", cid)
        # M7 D-B076-2: Print hands the sheet to the GUI print form, so it stays in the GUI process
        self.assertEqual(s.classify(command("DRAWING.PRINT")), "pinned")
        # BUG-2458: the journal now carries AssemblyLink.Rigid (Test/changeset_gaps_check.py), so Flexible routes
        self.assertEqual(s.classify(command("CAD.ASSEMBLY.FLEXIBLE")), "routed")
        self.assertEqual(s.classify(command("DIRECT.PULL.PLANAR")), "routed")
        for cid in ("CFD.PERIODIC_SECTOR", "PREP.AUTO", "CAD.ANALYZE.CONTINUITY"):   # 2D.4: no gap on a worker
            self.assertEqual(s.classify(command(cid)), "routed", cid)

    def test_older_region_members_reach_the_worker_once_each(self):
        """2D.4: Auto-Prep may protect a region by an older revision's members; the worker's table has them."""
        from foamcad.sched import state_mirror
        from foamcad.semantic import NameTriple, PublishIntent, RegionTable, SemanticRegion, SemanticRole
        from foamcad.semantic.ids import new_revision_id, new_surface_region_id
        from foamcad.semantic.region import TopologicalEntityRef

        table, r1, r2, head = RegionTable(), new_revision_id(), new_revision_id(), new_revision_id()
        region = SemanticRegion(sem_id=new_surface_region_id(), names=NameTriple.from_display("Passage"),
                                role=SemanticRole.WALL, intent=PublishIntent.PUBLISH_AS_SURFACE)
        table.add_region(region)
        for rev in (r1, r2):    # r2 carried r1's members: one entry travels
            table.membership(region.sem_id, rev).add(TopologicalEntityRef("Dirty", "Face7", "Doc"))
        table.membership(region.sem_id, head)   # unmapped at the head
        history = state_mirror._older_members(table, head)
        self.assertEqual(len(history), 1)
        worker = RegionTable()
        state_mirror._restore_older_members(worker, history)
        self.assertEqual(worker.memberships, {})     # no region at the head: nothing revived
        worker.add_region(region)
        state_mirror._restore_older_members(worker, history)
        (key, membership), = worker.memberships.items()
        self.assertEqual(key, (region.sem_id, r1))
        self.assertEqual([(m.object_name, m.subelement) for m in membership.members], [("Dirty", "Face7")])


class _Receipt:
    def __init__(self):
        self.done, self.result, self.callbacks = False, None, []

    def add_done_callback(self, fn):
        self.callbacks.append(fn)

    def finish(self, result):
        self.done, self.result = True, result
        for fn in self.callbacks:
            fn(self)


class FamilyAsyncTests(unittest.TestCase):
    def test_a_wrapper_without_then_that_returns_a_receipt_defers_then(self):
        receipt, seen = _Receipt(), []

        def wrapper(command_id, **params):           # no `then` in its signature
            return receipt

        self.assertIs(family_async.call(wrapper, "X", then=seen.append), receipt)
        self.assertEqual(seen, [])                   # not with the Receipt, and not yet
        receipt.finish("result")
        self.assertEqual(seen, ["result"])

    def test_a_synchronous_wrapper_still_calls_then_at_once(self):
        seen = []
        family_async.call(lambda command_id, **params: "now", "X", then=seen.append)
        self.assertEqual(seen, ["now"])


if __name__ == "__main__":
    unittest.main()
