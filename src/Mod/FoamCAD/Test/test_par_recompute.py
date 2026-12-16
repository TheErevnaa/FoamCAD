# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-019 P6-HIST H3/H4: partition, hub peel, routing, bin packing and the master-side flow with stand-ins."""
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from foamcad.replica import par_recompute as pr  # noqa: E402
from foamcad.replica.errors import ChangeSetConflict  # noqa: E402
from foamcad.replica.messages import TaskReport  # noqa: E402
from foamcad.replica.task_recompute import RecomputeWorker, handle_task, is_recompute  # noqa: E402


def graph(*rows):
    """rows: (name, type, out-names, touched[, proxy])."""
    return {r[0]: pr.Node(r[0], r[1], tuple(r[2]), r[3], bool(r[4:] and r[4]), i) for i, r in enumerate(rows)}


def bodies(n, hub="Part::Feature", touched_hub=True):
    rows = [("Params", "Spreadsheet::Sheet", (), touched_hub)]
    for i in range(n):
        rows += [(f"Box{i}", "Part::Box", ("Params",), False), (f"Cyl{i}", "Part::Cylinder", ("Params",), False),
                 (f"Cut{i}", "Part::Cut", (f"Box{i}", f"Cyl{i}"), False)]
    return graph(*rows)


class PartitionTests(unittest.TestCase):
    def test_a_shared_sheet_is_peeled_and_every_body_is_its_own_branch(self):
        part = pr.partition(bodies(24))
        self.assertEqual(part.prefix, ["Params"])
        self.assertEqual(len(part.recompute), 73)
        self.assertEqual(len(part.components), 24)
        self.assertTrue(all(len(c) == 3 for c in part.components))

    def test_without_the_peel_one_component_would_remain(self):
        g = bodies(3)
        reach = set(g)
        self.assertEqual(len(pr.partition(g).components), 3)
        self.assertEqual(len(reach), 10)

    def test_only_the_dependents_of_a_touched_object_are_in_the_recompute_set(self):
        g = graph(("A", "Part::Box", (), False), ("B", "Part::Cut", ("A",), True), ("C", "Part::Cut", ("B",), False),
                  ("D", "Part::Box", (), False))
        part = pr.partition(g)
        self.assertEqual(part.recompute, ["B", "C"])
        self.assertEqual(part.prefix, [])
        self.assertEqual(part.components, [["B", "C"]])

    def test_a_diamond_stays_in_one_component(self):
        g = graph(("T", "Part::Box", (), True), ("L", "Part::Cut", ("T",), False), ("R", "Part::Cut", ("T",), False),
                  ("J", "Part::Fuse", ("L", "R"), False))
        part = pr.partition(g)
        self.assertEqual(part.prefix, ["T"])   # T has two dependents: it is a hub
        self.assertEqual(part.components, [["L", "R", "J"]])

    def test_what_a_hub_is_built_from_joins_the_prefix(self):
        g = graph(("S", "Part::Box", (), True), ("H", "Part::Cut", ("S",), False),
                  ("X", "Part::Cut", ("H",), False), ("Y", "Part::Cut", ("H",), False))
        part = pr.partition(g)
        self.assertEqual(part.prefix, ["S", "H"])
        self.assertEqual(sorted(map(tuple, part.components)), [("X",), ("Y",)])

    def test_untouched_document_has_nothing_to_do(self):
        self.assertEqual(pr.partition(bodies(3, touched_hub=False)).recompute, [])

    def test_a_cycle_does_not_hang(self):
        g = graph(("A", "Part::Box", ("B",), True), ("B", "Part::Box", ("A",), False))
        self.assertEqual(sorted(pr.partition(g).recompute), ["A", "B"])


class RoutingTests(unittest.TestCase):
    def test_whitelisted_components_go_to_the_workers_and_the_sheet_prefix_stays_here(self):
        plan = pr.make_plan(bodies(4))
        self.assertEqual(len(plan.parallel), 4)
        self.assertEqual(plan.serial, [])
        self.assertFalse(plan.prefix_parallel)       # a Spreadsheet is not whitelisted
        self.assertTrue(plan.worth_it)

    def test_a_python_proxy_or_unknown_type_keeps_its_component_serial(self):
        g = graph(("P", "Part::Box", (), True), ("A", "Part::Cut", ("P",), False), ("B", "Part::Cut", ("P",), False),
                  ("A2", "Part::Cut", ("A",), False), ("B2", "App::FeaturePython", ("B",), False, True))
        plan = pr.make_plan(g)
        self.assertEqual([c for c in plan.parallel], [["A", "A2"]])
        self.assertEqual(plan.serial, [["B", "B2"]])
        self.assertTrue(plan.prefix_parallel)
        self.assertFalse(plan.worth_it)              # one eligible branch is not worth a worker round trip
        self.assertIn("1 independent", plan.reason)

    def test_a_proxied_object_of_a_whitelisted_type_is_still_serial(self):
        self.assertFalse(pr.eligible(pr.Node("X", "Part::Feature", (), True, True)))

    def test_bin_packing_balances_by_weight(self):
        comps = [["a"], ["b"], ["c"], ["d"]]
        bins = pr.assign(comps, 2, {"a": 5.0, "b": 3.0, "c": 3.0, "d": 1.0})
        loads = sorted(sum({"a": 5.0, "b": 3.0, "c": 3.0, "d": 1.0}[n] for comp in b for n in comp) for b in bins)
        self.assertEqual(loads, [6.0, 6.0])

    def test_more_workers_than_branches_makes_one_bin_per_branch(self):
        self.assertEqual(len(pr.assign([["a"], ["b"]], 8)), 2)


# -- the master-side flow with stand-ins ---------------------------------------------------------------------------
class FObj:
    def __init__(self, doc, name, type_id, out=(), touched=False):
        self.Document, self.Name, self.TypeId, self.OutList = doc, name, type_id, list(out)
        self.State = ["Touched"] if touched else []
        self.Proxy = None

    def touch(self):
        self.State = ["Touched"]

    def purgeTouched(self):
        self.State = []


class FDoc:
    def __init__(self, spec):
        self.Objects = []
        self.by = {}
        for name, type_id, out, touched in spec:
            obj = FObj(self, name, type_id, [self.by[o] for o in out], touched)
            self.Objects.append(obj)
            self.by[name] = obj
        self.recomputed = []
        self.seq = 5

    def getObject(self, name):
        return self.by.get(name)

    def recompute(self, objs=None):
        names = [o.Name for o in (objs if objs is not None else self.Objects) if "Touched" in o.State]
        self.recomputed.append(names)
        for n in names:
            self.by[n].State = []
        return len(names)


class FApi:
    def doc_uuid(self, doc):
        return "uuid"

    def seq(self, doc):
        return doc.seq

    def export(self, doc, from_seq):
        doc.seq += 1
        return b"cs", {"nObjects": 1, "nDeleted": 0, "to": doc.seq}


class FMaster:
    """Enough of ReplicaMaster for the flow: plan_sync with nothing to send, merge records the result."""

    def __init__(self, doc, fail=None, conflict=None):
        self.api, self.doc = FApi(), doc
        self.replicas, self.merged, self.fail, self.conflict = {}, [], fail or set(), conflict or set()
        self.settled_inline, self.groups = [], []
        self.digests, self.plan_digests = 0, []

    def attach(self, name, worker):
        self.replicas[name] = types.SimpleNamespace(transport=_Loop(worker, self), acked_seq=None)

    def plan_sync(self, slot, digest_now=None):
        self.plan_digests.append(digest_now)
        return types.SimpleNamespace(messages=[], to_seq=self.doc.seq, bytes=0)

    def optimistic(self, *_):
        pass

    def note_ack(self, *_):
        return True

    def merge_task_result(self, slot, result):
        self.apply_result(slot, result)
        self.settled_inline.append(slot)

    def apply_result(self, slot, result):
        if slot in self.conflict:
            raise ChangeSetConflict("id 3 changed")
        self.merged.append(slot)
        return {}, self.doc.seq, self.doc.seq

    def seq(self):
        return self.doc.seq

    def root_digest(self):
        self.digests += 1
        return "root"

    def settle_group(self, base):
        self.groups.append(base)
        return types.SimpleNamespace(to_seq=self.doc.seq, base=base)

    def _check_ack(self, reply, to, root):
        return None if reply == "ack" else "bad"


class _Loop:
    def __init__(self, worker, master):
        self.worker, self.master = worker, master
        self.requests = []

    def request(self, msg):
        if hasattr(msg, "base"):          # a settle message from the fake master
            self.requests.append(msg)
            return "ack"
        return self.worker.handle(msg)


class FWorker(RecomputeWorker):
    """A replica whose document is a second FDoc built from the same spec."""

    def __init__(self, spec, bad=()):
        self.api, self.doc, self.dirty, self.deferred = FApi(), FDoc(spec), False, []
        self.bad = set(bad)

    def seq(self):
        return self.doc.seq

    def handle(self, msg):
        report = super().handle(msg)
        for n in self.bad:
            if report.status == "done" and n in report.report["states"]:
                report.report["states"][n] = ["Invalid"]
        return report


SPEC = [("Params", "Spreadsheet::Sheet", (), True)] + [
    item for i in range(3) for item in ((f"Box{i}", "Part::Box", ("Params",), False),
                                        (f"Cyl{i}", "Part::Cylinder", ("Params",), False),
                                        (f"Cut{i}", "Part::Cut", (f"Box{i}", f"Cyl{i}"), False))]


class FlowTests(unittest.TestCase):
    def run_flow(self, **kw):
        doc = FDoc(SPEC)
        master = FMaster(doc, **{k: v for k, v in kw.items() if k in ("fail", "conflict")})
        workers = {f"w{i}": FWorker(SPEC, bad=kw.get("bad", ())) for i in range(3)}
        for name, worker in workers.items():
            master.attach(name, worker)
        return doc, master, workers, pr.recompute_parallel(doc, master, list(workers))

    def test_branches_run_on_the_workers_and_are_purged_here(self):
        doc, master, workers, res = self.run_flow()
        self.assertEqual(res.mode, "parallel")
        self.assertEqual(sorted(res.on_workers), sorted(n for n in doc.by if n != "Params"))
        self.assertEqual(sorted(master.merged), ["w0", "w1", "w2"])
        self.assertEqual(res.fallback, [])
        self.assertTrue(all("Touched" not in o.State for o in doc.Objects))
        self.assertEqual(doc.recomputed[0], ["Params"])       # the prefix ran here, before the branches
        self.assertTrue(all(w.doc.recomputed for w in workers.values()))

    def test_each_merged_bin_reports_its_workers_own_recompute_time(self):
        """BUG-4635: the weak-scaling gate compares against the body time the workers measured at the same
        concurrency, so each merged bin's worker timings are on the result."""
        doc, master, workers, res = self.run_flow()
        self.assertEqual(sorted(w["slot"] for w in res.workers), ["w0", "w1", "w2"])
        self.assertTrue(all(w["recompute_s"] >= 0.0 and w["worker_s"] >= w["recompute_s"] for w in res.workers))

    def test_a_bin_that_fell_back_reports_no_worker_time(self):
        doc, master, workers, res = self.run_flow(conflict={"w1"})
        self.assertEqual(sorted(w["slot"] for w in res.workers), ["w0", "w2"])

    def test_merges_are_settled_once_per_base_not_once_per_bin(self):
        """BUG-2266: no per-bin blocking settle; one group export, one message per replica."""
        doc, master, workers, res = self.run_flow()
        self.assertEqual(master.settled_inline, [])
        self.assertEqual(master.groups, [5])                               # three bins, one export
        self.assertEqual([len(master.replicas[w].transport.requests) for w in sorted(workers)], [1, 1, 1])
        self.assertEqual(res.timings["settle_exports"], 1)
        self.assertTrue(all(master.replicas[w].acked_seq == doc.seq for w in workers))

    def test_the_root_digest_is_taken_once_per_dispatch_not_once_per_bin(self):
        """BUG-2240: dispatch cost must not grow with the workers; the digest reads every object."""
        doc, master, workers, res = self.run_flow()
        self.assertEqual(master.plan_digests, ["root", "root", "root"])     # three bins, one digest handed to each
        self.assertEqual(master.digests, 2)                                 # dispatch once + settle once

    def test_a_failed_bin_is_not_settled(self):
        doc, master, workers, res = self.run_flow(conflict={"w1"})
        self.assertEqual(len(master.replicas["w1"].transport.requests), 0)
        self.assertIsNone(master.replicas["w1"].acked_seq)

    def test_a_wrong_pending_ack_forces_a_resnapshot(self):
        master = FMaster(FDoc(SPEC))

        class T:
            def poll(self, n):
                return "nack"

        master.replicas["w0"] = types.SimpleNamespace(transport=T(), acked_seq=7)
        pr._pending(master)["w0"] = (master.replicas["w0"].transport, 0, 7, "root")
        pr.resolve_pending(master, "w0")
        self.assertIsNone(master.replicas["w0"].acked_seq)
        pr.resolve_pending(master, "w0")                                    # nothing pending: no-op

    def test_a_pending_settle_ack_is_checked_at_the_merge_not_waited_for_at_dispatch(self):
        """BUG-2240: the next slots are sent while a replica applies its settle; a refused settle rejects its bin."""
        doc = FDoc(SPEC)
        master = FMaster(doc)
        workers = {f"w{i}": FWorker(SPEC) for i in range(3)}
        for name, worker in workers.items():
            master.attach(name, worker)

        class T:
            def __init__(self, answer):
                self.answer = answer

            def poll(self, n):
                return self.answer

        pr._pending(master)["w0"] = (T("ack"), 0, doc.seq, "root")
        pr._pending(master)["w1"] = (T("nack"), 0, doc.seq, "root")
        res = pr.recompute_parallel(doc, master, list(workers))
        self.assertEqual(pr._pending(master), {})
        self.assertEqual(sorted(master.merged), ["w0", "w2"])
        self.assertEqual([(names, why) for names, why in res.fallback if "settle" in why],
                         [(res.fallback[0][0], "replica did not take the last settle")])
        self.assertTrue(all("Touched" not in o.State for o in doc.Objects))
        self.assertIsNone(master.replicas["w1"].acked_seq)

    def test_a_worker_reporting_an_invalid_object_is_recomputed_here_and_not_merged(self):
        doc, master, _w, res = self.run_flow(bad={"Cut1"})
        self.assertEqual(len(res.fallback), 1)
        self.assertIn("invalid", res.fallback[0][1])
        self.assertEqual(len(master.merged), 2)
        self.assertTrue(all("Touched" not in o.State for o in doc.Objects))

    def test_replies_that_arrive_together_are_all_queued_for_decoding_before_the_first_merge(self):
        """BUG-4511: the master merges one bin at a time; the others decode on the C++ threads meanwhile."""
        log = []
        doc = FDoc(SPEC)
        master = FMaster(doc)
        master.api.prepare = lambda data, key: log.append(("prepare", key))
        master.api.release = lambda key: log.append(("release", key))
        apply_result = master.apply_result
        master.apply_result = lambda slot, result: (log.append(("merge", slot)), apply_result(slot, result))[1]
        for i in range(3):
            master.attach(f"w{i}", FWorker(SPEC, bad={"Cut1"}))
        res = pr.recompute_parallel(doc, master, ["w0", "w1", "w2"])
        kinds = [kind for kind, _ in log]
        self.assertEqual(kinds[:3], ["prepare"] * 3)
        self.assertEqual(kinds.count("prepare"), 3)     # merge_bin does not queue a prepared bin again
        self.assertEqual(kinds.count("merge"), 2)
        self.assertEqual(kinds.count("release"), 1)     # the bin refused before its apply forgets its decode
        self.assertEqual(len(res.fallback), 1)
        self.assertTrue(all("Touched" not in o.State for o in doc.Objects))

    def test_a_merge_conflict_falls_back_to_the_master(self):
        doc, master, _w, res = self.run_flow(conflict={"w1"})
        self.assertEqual([r for _n, r in res.fallback], [res.fallback[0][1]])
        self.assertIn("conflict", res.fallback[0][1])
        self.assertTrue(all("Touched" not in o.State for o in doc.Objects))

    def test_one_branch_or_one_worker_is_a_plain_recompute(self):
        doc = FDoc(SPEC)
        master = FMaster(doc)
        res = pr.recompute_parallel(doc, master, ["w0"])
        self.assertEqual(res.mode, "serial")
        self.assertEqual(len(doc.recomputed), 1)


class SettleTransportTests(unittest.TestCase):
    def test_a_spool_replica_is_sent_without_waiting_and_checked_before_its_next_use(self):
        master = FMaster(FDoc(SPEC))

        class Spool:
            def __init__(self):
                self.sent, self.answers = [], {}

            def send(self, msg):
                self.sent.append(msg)
                return len(self.sent) - 1

            def poll(self, n):
                return self.answers.get(n)

        a, b = Spool(), Spool()
        master.replicas["a"] = types.SimpleNamespace(transport=a, acked_seq=None, root_digest="")
        master.replicas["b"] = types.SimpleNamespace(transport=b, acked_seq=None, root_digest="")
        timings = pr.settle_replicas(master, [("a", 5), ("b", 5)])
        self.assertEqual((len(a.sent), len(b.sent), master.groups), (1, 1, [5]))   # one export for both
        self.assertEqual(timings["settle_exports"], 1)
        self.assertEqual(master.replicas["a"].acked_seq, master.doc.seq)           # optimistic, not yet confirmed
        a.answers[0] = "ack"
        pr.resolve_pending(master, "a", timeout=0.2)
        self.assertEqual(master.replicas["a"].acked_seq, master.doc.seq)
        pr.resolve_pending(master, "b", timeout=0.05)                              # never answered
        self.assertIsNone(master.replicas["b"].acked_seq)

    def test_different_bases_are_exported_separately(self):
        master = FMaster(FDoc(SPEC))
        master.replicas["a"] = types.SimpleNamespace(transport=_Loop(None, master), acked_seq=None, root_digest="")
        master.replicas["b"] = types.SimpleNamespace(transport=_Loop(None, master), acked_seq=None, root_digest="")
        pr.settle_replicas(master, [("a", 4), ("b", 5)])
        self.assertEqual(sorted(master.groups), [4, 5])


class ExportSharingTests(unittest.TestCase):
    """BUG-2266: replicas at the same revision share one delta export."""

    def test_two_replicas_at_the_same_seq_cost_one_export(self):
        from foamcad.replica.master import ReplicaMaster

        class Api:
            def __init__(self):
                self.exports = 0
                self.now = 9

            def seq(self, doc):
                return self.now

            def tomb_floor(self, doc):
                return 0

            def export(self, doc, from_seq):
                self.exports += 1
                return b"x" * 4, {"to": self.now, "nObjects": 1, "nDeleted": 0}

        api = Api()
        master = ReplicaMaster(object(), api, verify=False)
        try:
            for name in ("a", "b"):
                master.attach_nowait(name)
                master.replicas[name].acked_seq = 5
            plans = [master.plan_sync(n) for n in ("a", "b")]
            self.assertEqual([p.kind for p in plans], ["delta", "delta"])
            self.assertEqual(api.exports, 1)
            api.now = 10                                   # the document moved: the memo does not apply
            master.plan_sync("a")
            self.assertEqual(api.exports, 2)
            master.verify = True                           # BUG-2240: a digest handed in is used, not recomputed
            api.object_digests = lambda doc: self.fail("root digest recomputed")
            master.replicas["b"].acked_seq = 5
            self.assertEqual(master.plan_sync("b", digest_now="given").root_digest, "given")
        finally:
            master.close()


class TaskTests(unittest.TestCase):
    def request(self, **kw):
        from foamcad.replica.messages import TaskRequest
        body = {"task": "recompute", "objects": ["Box0", "Cut0"], "touch": ["Box0", "Cut0"]}
        return TaskRequest("t1", kw.get("uuid", "uuid"), kw.get("base", 5), body=body)

    def test_recognises_its_requests(self):
        self.assertTrue(is_recompute(self.request()))
        self.assertFalse(is_recompute(object()))

    def test_runs_the_named_objects_and_exports_from_the_base(self):
        worker = FWorker(SPEC)
        report = worker.handle(self.request())
        self.assertEqual(report.status, "done")
        self.assertEqual(report.base_seq, 5)
        self.assertEqual(report.changeset, b"cs")
        self.assertEqual(worker.doc.recomputed, [["Box0", "Cut0"]])

    def test_a_replica_at_another_sequence_asks_for_a_resync(self):
        report = handle_task(FApi(), FDoc(SPEC), self.request(base=4))
        self.assertEqual(report.status, "resync")

    def test_an_error_marks_the_replica_dirty_until_a_snapshot(self):
        worker = FWorker(SPEC)
        worker.doc.recompute = lambda objs=None: (_ for _ in ()).throw(RuntimeError("boom"))
        self.assertEqual(worker.handle(self.request()).status, "error")
        self.assertEqual(worker.handle(self.request()).status, "resync")
        self.assertIsInstance(worker.handle(self.request()), TaskReport)


if __name__ == "__main__":
    unittest.main()
