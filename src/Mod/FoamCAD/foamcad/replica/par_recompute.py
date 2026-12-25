# SPDX-License-Identifier: LGPL-2.1-or-later
"""Parallel recompute of independent branches (PLAN-019 P6-HIST H3-H4, design P6 section 4).

Not delivered in the application: only the tests call this module and `task_recompute`; every recompute there is
serial (BUG-4815).

`Document.recompute` is serial over the whole dependency list. Most of a large model's recompute set splits into
branches that do not read each other (24 bodies, each Box + Cylinder + Cut). This module

1. **partitions** the recompute set R (the touched objects plus everything built from them): objects that more than
   one member of R is built from ("hubs", typically a shared Spreadsheet) and everything they are built from form a
   dependency-closed serial *prefix*; the weakly connected components of the rest are independent of each other;
2. **routes** each component: all members of a whitelisted feature type go to the worker replicas, a component with
   any other member (Python proxies, TechDraw, Spreadsheet, links, unknown types) stays on the master;
3. **runs** the prefix, then one task per bin of components (LPT bin packing) on the replicas at the master's
   sequence, merges each change set back with `ReplicaMaster.merge_task_result` and marks the merged objects up to
   date. A bin whose worker failed, resynced, reported an invalid object or conflicted is recomputed on the master.

Everything that touches the document runs on the thread that owns it. This module never imports `FoamApp` or `Gui`;
the document and the replica master are handed in. The partition (`partition`, `make_plan`, `assign`) is pure data.

The blocking `recompute_parallel` is for headless callers and tests. A GUI caller drives the same steps from the
scheduler (`make_plan`, `prepare_bins`, `merge_bin`) without waiting; see REPORT for the hook this needs.
"""

from __future__ import annotations

import time
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from . import spool
from .errors import ChangeSetConflict
from .messages import RelaySet, TaskReport, TaskRequest, TaskResult

#: Task kind carried in `TaskRequest.body["task"]`.
TASK_KIND = "recompute"

#: Feature types whose recompute reads only their own properties and the shapes of the objects they link to, and
#: that a replica rebuilds identically. Exercised by the parity harness: Box, Cylinder, Cut, Fuse, Feature. The others
#: share the mechanism (Part shape features) and are listed so a model made of them parallelises; extend only with
#: a parity run. Anything else (Spreadsheet, App::Link, TechDraw, PartDesign, a Python proxy) runs serially.
WHITELIST = frozenset({
    "Part::Feature", "Part::Box", "Part::Cylinder", "Part::Sphere", "Part::Cone", "Part::Torus", "Part::Wedge",
    "Part::Prism", "Part::Cut", "Part::Fuse", "Part::Common", "Part::MultiFuse", "Part::MultiCommon",
    "Part::Extrusion", "Part::Revolution", "Part::Fillet", "Part::Chamfer", "Part::Offset", "Part::Mirroring",
    "Sketcher::SketchObject",
})


@dataclass(frozen=True)
class Node:
    name: str
    type_id: str
    out: tuple          # names of the objects this one is built from (OutList)
    touched: bool
    proxy: bool = False  # a Python feature: its code is not on the replica
    order: int = 0       # position in Document.Objects


def graph_from_document(doc) -> dict:
    """{name: Node} read from a document (cost: one pass over the objects, about 5 ms per 2000)."""
    graph = {}
    for index, obj in enumerate(doc.Objects):
        graph[obj.Name] = Node(obj.Name, str(obj.TypeId), tuple(o.Name for o in obj.OutList),
                               "Touched" in obj.State, getattr(obj, "Proxy", None) is not None, index)
    return graph


@dataclass
class Partition:
    recompute: list          # R, document order
    prefix: list             # dependency-closed serial prefix (hubs and what they are built from)
    components: list         # lists of names, each internally document-ordered; independent of one another


def partition(graph: dict) -> Partition:
    dependents = defaultdict(set)
    for node in graph.values():
        for source in node.out:
            if source in graph:
                dependents[source].add(node.name)
    reach = {name for name, node in graph.items() if node.touched}
    stack = list(reach)
    while stack:
        for dep in dependents.get(stack.pop(), ()):
            if dep not in reach:
                reach.add(dep)
                stack.append(dep)
    inside = {n: {d for d in dependents.get(n, ()) if d in reach} for n in reach}
    hubs = {n for n, deps in inside.items() if len(deps) >= 2}
    prefix, stack = set(hubs), list(hubs)
    while stack:  # what a hub is built from (inside R) must be computed before it
        for source in graph[stack.pop()].out:
            if source in reach and source not in prefix:
                prefix.add(source)
                stack.append(source)
    rest = reach - prefix
    parent = {n: n for n in rest}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for name in rest:
        for dep in inside[name]:
            if dep in rest:
                parent[find(name)] = find(dep)
    groups = defaultdict(list)
    for name in rest:
        groups[find(name)].append(name)
    order = lambda n: graph[n].order  # noqa: E731
    components = sorted((sorted(g, key=order) for g in groups.values()), key=lambda g: order(g[0]))
    return Partition(sorted(reach, key=order), sorted(prefix, key=order), components)


def eligible(node: Node, whitelist=WHITELIST) -> bool:
    return node.type_id in whitelist and not node.proxy


@dataclass
class Plan:
    recompute: list
    prefix: list
    prefix_parallel: bool = False   # the prefix may run on a replica (every member whitelisted)
    parallel: list = field(default_factory=list)   # components for the replicas
    serial: list = field(default_factory=list)     # components with a member that must stay on the master
    reason: str = ""                # why `recompute_parallel` falls back to one serial recompute

    @property
    def worth_it(self) -> bool:
        return len(self.parallel) >= 2


def make_plan(graph: dict, whitelist=WHITELIST) -> Plan:
    part = partition(graph)
    plan = Plan(part.recompute, part.prefix,
                prefix_parallel=bool(part.prefix) and all(eligible(graph[n], whitelist) for n in part.prefix))
    for comp in part.components:
        (plan.parallel if all(eligible(graph[n], whitelist) for n in comp) else plan.serial).append(comp)
    if not plan.recompute:
        plan.reason = "nothing to recompute"
    elif len(plan.parallel) < 2:
        plan.reason = f"{len(plan.parallel)} independent branch(es) eligible for workers"
    return plan


def assign(components: list, workers: int, weights: dict | None = None) -> list:
    """Longest-processing-time bin packing: `workers` bins of components. Cost of a component is the sum of its
    members' `weights` (measured seconds) or, without a measurement, its member count."""
    weights = weights or {}
    cost = lambda comp: sum(weights.get(n, 1.0) for n in comp)  # noqa: E731
    bins = [[] for _ in range(max(1, min(workers, len(components))))]
    loads = [0.0] * len(bins)
    for comp in sorted(components, key=cost, reverse=True):
        i = loads.index(min(loads))
        bins[i].append(comp)
        loads[i] += cost(comp)
    return [b for b in bins if b]


# -- running ------------------------------------------------------------------------------------------------------
@dataclass
class Result:
    mode: str                                   # serial | parallel
    recomputed: int = 0                         # objects the document reports it recomputed (master side)
    plan: Plan | None = None
    on_workers: list = field(default_factory=list)      # names recomputed by a replica and merged
    fallback: list = field(default_factory=list)        # (names, reason) recomputed on the master after a failure
    timings: dict = field(default_factory=dict)
    workers: list = field(default_factory=list)          # BUG-4635: each merged bin's worker timings (recompute_s ...)


def _objects(doc, names):
    return [o for o in (doc.getObject(n) for n in names) if o is not None]


def _submit(transport, messages):
    if hasattr(transport, "send"):                       # spool: write now, collect later
        return ["spool", transport, [transport.send(m) for m in messages], []]
    return ["done", None, [], [transport.request(m) for m in messages]]   # loopback: already answered


def _poll(handle):
    """All replies once every one has arrived, else None. A spool reply is read once, so it is kept in the handle."""
    kind, transport, pending, replies = handle
    while pending:
        reply = transport.poll(pending[0])
        if reply is None:
            return None
        replies.append(reply)
        pending.pop(0)
    return replies


class _Bin:
    def __init__(self, slot, names, touch, plan, handle, task_id):
        self.slot, self.names, self.touch, self.plan, self.handle, self.task_id = slot, names, touch, plan, handle, task_id
        self.applied = None     # (result, info, seq before, seq after) once `merge_bin` applied it (BUG-2240 relay)
        self.prepared = None    # the TaskResult `_prepare_early` queued for decoding when it arrived (BUG-4511)


def _prepare_early(master, item: _Bin, replies: list) -> None:
    """BUG-4511: queue a reply's decode (shapes, string table, element maps) the moment it arrives, so replies that
    arrive together decode side by side on the C++ threads while the master merges the first of them."""
    report = replies[-1]
    prepare = getattr(master.api, "prepare", None)
    if prepare is None or not isinstance(report, TaskReport) or report.status != "done":
        return
    item.prepared = TaskResult.make(report.base_seq, report.changeset, report.n_objects, report.n_deleted)
    prepare(item.prepared.changeset, item.prepared.changeset_sha256)


def _release_early(master, item: _Bin) -> None:
    """A bin `merge_bin` refused before its apply: forget what `_prepare_early` queued for it."""
    release = getattr(master.api, "release", None)
    if release is not None and item.prepared is not None:
        release(item.prepared.changeset_sha256)


def prepare_bins(doc, master, graph, bins, slots, *, tag="r") -> list:
    """Sync a replica per bin and send it its task, back to back (the spool is ordered). Does not wait.

    BUG-2240: the master's root digest (every object of the document) is taken once, not once per bin: nothing here
    changes the document between the bins (acks, sync planning and sends only), so every plan carries the same one.
    A slot's pending settle ack is not waited for here (`merge_bin` checks it): the replica takes its settle and then
    this task in spool order, and the next slots are sent while it applies the settle."""
    sent = []
    digest_now = master.root_digest()
    for i, (comps, slot) in enumerate(zip(bins, slots)):
        names = [n for comp in comps for n in comp]
        touch = list(names)   # every member of R is rebuilt by a serial recompute: it is touched here too
        plan = master.plan_sync(slot, digest_now=digest_now)
        request = TaskRequest(f"{tag}{i}-{int(time.monotonic() * 1000) % 10 ** 8}", master.api.doc_uuid(doc),
                              plan.to_seq, body={"task": TASK_KIND, "objects": names, "touch": touch})
        transport = master.replicas[slot].transport
        handle = _submit(transport, list(plan.messages) + [request])
        if plan.messages:
            master.optimistic(slot, plan)
        sent.append(_Bin(slot, names, touch, plan, handle, request.task_id))
    return sent


def merge_bin(master, item: _Bin, replies: list, merged: list | None = None) -> str:
    """Merge one finished bin on the master. "" when merged, else the reason it must be recomputed there.

    `merged` (BUG-2266): a list the caller settles once at the end (`settle_replicas`). The merge then only applies the
    result; without it the replica is settled here, one blocking round trip and one export per bin (the serial merge
    cost that grew with the workers)."""
    sync_replies = replies[:-1]
    report = replies[-1]
    if not resolve_pending(master, item.slot):       # BUG-2240: answered before the task's replies (spool order)
        return "replica did not take the last settle"
    if item.plan.messages and not master.note_ack(item.slot, item.plan, sync_replies[-1]):
        return "replica did not accept the sync"
    if not isinstance(report, TaskReport) or report.status != "done":
        detail = report.report.get("error", "") if isinstance(report, TaskReport) else type(report).__name__
        if isinstance(report, TaskReport) and report.status == "resync":
            master.replicas[item.slot].acked_seq = None
        return f"worker {getattr(report, 'status', 'failed')}: {detail}"[:300]
    bad = [n for n, state in report.report.get("states", {}).items() if "Invalid" in state or "Error" in state]
    if bad:
        # The replica's state is fine; the master repeats it to produce (and show) the real error.
        master.replicas[item.slot].acked_seq = None
        return "worker reported invalid object(s): " + ", ".join(sorted(bad))[:200]
    result = item.prepared or TaskResult.make(report.base_seq, report.changeset, report.n_objects, report.n_deleted)
    prepare = getattr(master.api, "prepare", None)
    if prepare is not None and item.prepared is None:   # BUG-2240: the shapes decode on Part's threads meanwhile
        prepare(result.changeset, result.changeset_sha256)
    try:
        if merged is None:
            master.merge_task_result(item.slot, result)
        else:
            info, before, after = master.apply_result(item.slot, result)
            master.replicas[item.slot].acked_seq = None      # holds base + its own changes until settled
            merged.append((item.slot, report.base_seq))
            item.applied = (result, info or {}, before, after)
    except ChangeSetConflict as exc:
        master.replicas[item.slot].acked_seq = None
        return f"merge conflict: {exc}"[:300]
    return ""


def _pending(master) -> dict:
    return master.__dict__.setdefault("par_pending", {})


def resolve_pending(master, slot, timeout: float = 60.0, poll: float = 0.001) -> bool:
    """The ack of the last `settle_replicas` message to `slot`, checked before a result of the slot is used (it was
    optimistic). A wrong or missing ack leaves the replica to be re-snapshotted and returns False."""
    entry = _pending(master).pop(slot, None)
    if entry is None:
        return True
    transport, n, to, root = entry
    deadline = time.monotonic() + timeout
    reply = None
    while time.monotonic() < deadline:
        try:
            reply = transport.poll(n)
        except Exception:  # noqa: BLE001 - a broken transport: the replica is re-snapshotted
            break
        if reply is not None:
            break
        time.sleep(poll)
    rs = master.replicas[slot]
    if reply is None or master._check_ack(reply, to, root) is not None:
        rs.acked_seq = None
        return False
    return True


class Relay:
    """BUG-2240: the replicas of one parallel run brought in step by the workers' own change sets.

    Each merged bin's change set (the bytes its worker exported from the run's base seq, already in memory) is kept.
    When the master moved only by these merges (`contiguous`), its content is the base plus every set, and a replica
    that holds the base plus its own set needs only the others: the settle is one `RelaySet` per replica (all sets
    in one payload; the replica skips its own, applies the rest after a rewind to the base, and adopts the master's
    seq). The group export it replaces re-encoded every merged result on the master and made every replica decode
    all of them again, its own included, on the next run's critical path (the replica's ack is checked before the
    slot's next task). When the master moved otherwise (a bin recomputed here, a serial component, the safety-net
    recompute), `settle_replicas` falls back to the group export."""

    def __init__(self, master, base_seq: int):
        self.master, self.base = master, int(base_seq)
        self.chain: list = []        # (seq before, seq after) of each merge, in merge order
        self.sets: list = []         # (slot, [to_seq, n_objects, n_deleted, length], change set bytes)
        self.usable = True

    def merged(self, item: _Bin) -> None:
        result, info, before, after = item.applied
        self.chain.append((before, after))
        to = info.get("to")
        if result.base_seq != self.base or to is None:
            self.usable = False
            return
        self.sets.append((item.slot, [int(to), int(result.n_objects), int(result.n_deleted), len(result.changeset)],
                          result.changeset))

    def contiguous(self) -> bool:
        """The master's content is the base plus the merged sets: the merges followed one another from the base and
        nothing moved the master after the last one."""
        if not self.usable or not self.chain or self.chain[0][0] != self.base:
            return False
        if any(after != before for (_b, after), (before, _a) in zip(self.chain, self.chain[1:])):
            return False
        return self.master.seq() == self.chain[-1][1]

    def settle(self, merged: list):
        """Timings of the settle by `RelaySet`s, or None when the group export must do it."""
        slots = [slot for slot, _entry, _data in self.sets]
        if len(slots) < 2 or len(set(slots)) != len(slots) or {slot for slot, _base in merged} != set(slots):
            return None
        if not self.contiguous():
            return None
        started = time.perf_counter()
        root = self.master.root_digest()
        cur = self.master.seq()
        entries = [entry for _slot, entry, _data in self.sets]
        chunks = [data for _slot, _entry, data in self.sets]
        for index, slot in enumerate(slots):
            rs = self.master.replicas[slot]
            # the replica's own set is sent empty: it holds it already
            msg = RelaySet.make(self.base, cur, [e if i != index else e[:3] + [0] for i, e in enumerate(entries)],
                                [c if i != index else b"" for i, c in enumerate(chunks)], skip=index, root_digest=root)
            transport = rs.transport
            if hasattr(transport, "send"):
                _pending(self.master)[slot] = (transport, transport.send(msg), cur, root)
                rs.acked_seq, rs.root_digest = cur, root
            elif self.master._check_ack(transport.request(msg), cur, root) is None:
                rs.acked_seq, rs.root_digest = cur, root
            else:
                rs.acked_seq = None
        return {"settle_s": time.perf_counter() - started, "settle_exports": 0, "relayed": len(slots)}


def settle_replicas(master, merged: list, relay: Relay | None = None) -> dict:
    """BUG-2266: bring every replica of `merged` ((slot, base_seq) per merged bin) in step with the master with ONE
    export per distinct base seq, written to each replica without waiting (the replica adopts it while the master
    goes on; `resolve_pending` checks the ack before the slot's next use). Returns timings.

    BUG-2240: with a `relay` holding every bin's own change set, one `RelaySet` per replica does it, no export."""
    if relay is not None:
        done = relay.settle(merged)
        if done is not None:
            return done
    started = time.perf_counter()
    root = master.root_digest()
    by_base: dict = {}
    for slot, base in merged:
        by_base.setdefault(base, []).append(slot)
    exports = 0
    for base, slots in by_base.items():
        msg = master.settle_group(base)
        exports += 1
        for slot in slots:
            rs = master.replicas[slot]
            if msg is None:
                rs.acked_seq = None
                continue
            to = int(getattr(msg, "to_seq", master.seq()))
            transport = rs.transport
            if hasattr(transport, "send"):
                _pending(master)[slot] = (transport, transport.send(msg), to, root)
                rs.acked_seq, rs.root_digest = to, root
            else:                                            # loopback: answered at once
                reply = transport.request(msg)
                if master._check_ack(reply, to, root) is None:
                    rs.acked_seq, rs.root_digest = to, root
                else:
                    rs.acked_seq = None
    return {"settle_s": time.perf_counter() - started, "settle_exports": exports}


def _master_recompute(doc, names) -> int:
    objs = _objects(doc, names)
    return int(doc.recompute(objs)) if objs else 0


def recompute_parallel(doc, master, slots, *, whitelist=WHITELIST, weights=None, timeout: float = 600.0,
                       poll: float = 0.001) -> Result:
    """Recompute `doc` with its independent branches spread over the replicas `slots` (names attached to `master`).

    Blocking: for headless callers and tests, never the GUI thread. Equal in outcome to `doc.recompute()`.
    """
    clock = time.perf_counter
    started = clock()
    graph = graph_from_document(doc)
    plan = make_plan(graph, whitelist)
    result = Result("serial", plan=plan)
    result.timings["plan_s"] = clock() - started
    if not plan.worth_it or len(slots) < 2:
        t = clock()
        result.recomputed = int(doc.recompute())
        result.timings["serial_s"] = clock() - t
        result.timings["total_s"] = clock() - started
        return result
    result.mode = "parallel"
    merged: list = []       # (slot, base seq) of every merged bin, settled once at the end (BUG-2266)
    # 1. the prefix: one replica when it can, else here
    if plan.prefix:
        t = clock()
        done = ""
        if plan.prefix_parallel:
            item = prepare_bins(doc, master, graph, [[plan.prefix]], slots[:1], tag="p")[0]
            replies = _wait(item, timeout, poll)
            done = merge_bin(master, item, replies) if replies else "no reply"   # settled now: the bins sync from it next
            if not done:
                result.on_workers += item.names
                _purge(doc, item.names)
            else:
                result.fallback.append((list(plan.prefix), done))
        if plan.prefix_parallel is False or done:
            result.recomputed += _master_recompute(doc, plan.prefix)
        result.timings["prefix_s"] = clock() - t
    # 2. the branches
    t = clock()
    bins = assign(plan.parallel, len(slots), weights)
    sent = prepare_bins(doc, master, graph, bins, slots[:len(bins)])
    relay = Relay(master, master.seq())     # BUG-2240: every bin started at this seq
    result.timings["dispatch_s"] = clock() - t
    t = clock()
    for comp in plan.serial:        # what must stay here runs while the replicas work
        result.recomputed += _master_recompute(doc, comp)
    result.timings["master_serial_s"] = clock() - t
    t = clock()
    deadline = time.monotonic() + timeout
    waiting = list(sent)
    merge_s = 0.0
    folders = [getattr(master.replicas[item.slot].transport, "directory", None) for item in sent]
    waiter = spool.DirectoriesWaiter(folders) if folders and all(folders) else None   # BUG-2240: no busy polling
    ready = []      # BUG-4511: arrived and decoding, merged one at a time; every arrival is queued before each merge
    while waiting or ready:
        for item in list(waiting):
            replies = _poll(item.handle)
            if replies is None:
                continue
            waiting.remove(item)
            _prepare_early(master, item, replies)
            ready.append((item, replies))
        if ready:
            item, replies = ready.pop(0)
            m = clock()
            reason = merge_bin(master, item, replies, merged)
            if reason:
                _release_early(master, item)
                result.fallback.append((item.names, reason))
                result.recomputed += _master_recompute(doc, item.names)
            else:
                result.on_workers += item.names
                _purge(doc, item.names)
                relay.merged(item)
                report = getattr(replies[-1], "report", None) or {}
                result.workers.append(dict(report.get("timings") or {}, slot=item.slot))
            merge_s += clock() - m
            continue
        if time.monotonic() > deadline:
            for item in waiting:
                master.replicas[item.slot].acked_seq = None
                result.fallback.append((item.names, "timeout"))
                result.recomputed += _master_recompute(doc, item.names)
            break
        if waiter is not None and waiter.os_wait:
            waiter.wait(min(0.1, max(0.0, deadline - time.monotonic())))
        else:
            time.sleep(poll)
    if waiter is not None:
        waiter.close()
    result.timings["collect_s"] = clock() - t
    result.timings["merge_s"] = merge_s
    # 3. safety net: anything still touched (an object outside R, a purge that did not apply) recomputes here
    t = clock()
    result.recomputed += int(doc.recompute())
    result.timings["final_s"] = clock() - t
    result.timings.update(settle_replicas(master, merged, relay))
    result.timings["total_s"] = clock() - started
    return result


def _wait(item: _Bin, timeout: float, poll: float):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        replies = _poll(item.handle)
        if replies is not None:
            return replies
        time.sleep(poll)
    return None


def _purge(doc, names) -> None:
    """The replica computed these and the merge brought the result: they are up to date here."""
    for obj in _objects(doc, names):
        if "Touched" in obj.State:
            obj.purgeTouched()
