# SPDX-License-Identifier: LGPL-2.1-or-later
"""Replica side of the parallel recompute (PLAN-019 P6-HIST H4): recompute named objects, report what changed.
Not delivered in the application: only the tests use it (BUG-4815).

A `TaskRequest` with ``body["task"] == "recompute"`` carries the objects of one bin of independent branches and the
subset the master has touched. The replica (at the master's sequence, checked) touches that subset, recomputes the
objects, exports the change set relative to the sequence it started at and answers a `TaskReport`; the master merges
it (`par_recompute.merge_bin`). It does not run the facade: nothing here is an edit, there is no revision or journal
entry, only the geometry that a recompute produces.

`handle_task(api, doc, req)` is the whole task. `RecomputeWorker` wraps a `ReplicaWorker` so a worker process that
serves the spool answers sync messages as before and recompute tasks with this. `foamcad.sched.worker_facade.
TaskWorker.run_task` should call `handle_task` for a request with that `body["task"]` (a three-line hook; see REPORT).
"""

from __future__ import annotations

import os
import time
import traceback

from .errors import RESYNC_APPLY_ERROR
from .messages import ChangeSetMsg, RelaySet, Snapshot, TaskReport, TaskRequest
from .par_recompute import TASK_KIND
from .worker import ReplicaWorker


def is_recompute(msg) -> bool:
    return isinstance(msg, TaskRequest) and msg.body.get("task") == TASK_KIND


def handle_task(api, doc, req: TaskRequest) -> TaskReport:
    """Run one recompute task on `doc`, a replica that must stand at `req.base_seq`."""
    if doc is None or api.doc_uuid(doc) != req.doc_uuid or api.seq(doc) != req.base_seq:
        return TaskReport.make(req.task_id, "resync", base_seq=api.seq(doc) if doc is not None else -1)
    started = time.perf_counter()
    try:
        names = list(req.body["objects"])
        for name in req.body.get("touch", ()):
            obj = doc.getObject(name)
            if obj is not None:
                obj.touch()
        objs = [o for o in (doc.getObject(n) for n in names) if o is not None]
        t = time.perf_counter()
        count = int(doc.recompute(objs))
        recompute_s = time.perf_counter() - t
        states = {o.Name: list(o.State) for o in objs}
        t = time.perf_counter()
        data, info = api.export(doc, req.base_seq)
        export_s = time.perf_counter() - t
        if getattr(doc, "UndoMode", 0):
            doc.UndoMode = 0
        return TaskReport.make(
            req.task_id, "done", base_seq=req.base_seq, committed=True,
            report={"states": states, "recomputed": count, "pid": os.getpid(),
                    "timings": {"recompute_s": recompute_s, "export_s": export_s,
                                "worker_s": time.perf_counter() - started}},
            changeset=data, n_objects=info.get("nObjects", 0), n_deleted=info.get("nDeleted", 0))
    except Exception as exc:  # noqa: BLE001 - reported; the master recomputes the bin itself
        return TaskReport.make(req.task_id, "error", base_seq=req.base_seq,
                               report={"error": f"{type(exc).__name__}: {exc}", "trace": traceback.format_exc()[-3000:]})


class RecomputeWorker(ReplicaWorker):
    """A replica that also runs recompute tasks. A failed task leaves the content unknown: it answers `resync`
    until the master sends a snapshot.

    BUG-2240: the other bins' results a `RelaySet` brings are kept, not applied (`deferred`), while nothing this replica
    does reads them: restoring them (BREP and element maps, 15-25 ms a body) delayed its next task by K-1 restores.
    A later relay that carries the same properties of the same objects replaces them unread. They are applied, in
    order, each after a rewind to its base and with the seq put back after, before anything that could see them: a
    recompute task whose objects or their inputs are among them, a change set that writes a property of them, marks
    one Invalid, creates or deletes, and every other message. A change set that lists a kept object for its Touched
    flag alone (the master's edit of a sheet touches every body built from it) passes: the kept set, applied later,
    purges that flag, which only a recompute reads, and a task touches every object it recomputes itself. Only sets
    that change existing objects are kept (`api.changed_objects`), only when no digest is asked for (the ack would
    describe the content), and at most `DEFER_BYTES` of them."""

    DEFER_BYTES = 64 << 20

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.dirty = False
        self.deferred: list = []      # (base seq, to seq, change set, {object: carried properties}), oldest first

    def handle(self, msg):
        if is_recompute(msg):
            if not self.dirty and self.deferred and self._reads_deferred(msg):
                self.apply_deferred()
            if self.dirty:
                return TaskReport.make(msg.task_id, "resync", base_seq=self.seq(), report={"dirty": True})
            report = handle_task(self.api, self.doc, msg)
            if report.status == "error":
                self.dirty = True
            return report
        if isinstance(msg, Snapshot):
            self.deferred = []
            self.dirty = False
            return super().handle(msg)
        if isinstance(msg, RelaySet):
            reply = self._defer(msg)
            if reply is not None:
                return reply
        if self.deferred and not self._passes(msg) and not self.apply_deferred():
            return self._resync(RESYNC_APPLY_ERROR, "deferred relay sets did not apply")
        return super().handle(msg)

    def _held(self) -> set:
        return {name for _b, _t, _d, objects in self.deferred for name in objects}

    def _reads_deferred(self, msg) -> bool:
        """The task's objects and everything they are built from (what `doc.recompute(objs)` reads) meet a kept set."""
        held, seen = self._held(), set()
        stack = list(msg.body.get("objects", ())) + list(msg.body.get("touch", ()))
        while stack:
            name = stack.pop()
            if name in seen:
                continue
            if name in held:
                return True
            seen.add(name)
            obj = self.doc.getObject(name) if self.doc is not None else None
            stack.extend(o.Name for o in (getattr(obj, "OutList", None) or ()))
        return False

    def _passes(self, msg) -> bool:
        """A change set that may apply before the kept sets: not a rewind, it changes existing objects only, and lists
        a kept one for its Touched flag alone if at all."""
        if not isinstance(msg, ChangeSetMsg) or msg.rewind:
            return False
        reader = getattr(self.api, "changed_objects", None)
        objects = reader(msg.payload) if reader is not None else None
        return objects is not None and not any(objects[name] for name in objects.keys() & self._held())

    def _defer(self, msg: RelaySet):
        """Keep the relay's sets instead of applying them; None when they must be applied now (`ReplicaWorker._relay`)."""
        reader = getattr(self.api, "changed_objects", None)
        start = msg.sets[msg.skip][0] if 0 <= msg.skip < len(msg.sets) else msg.base_seq
        if reader is None or self.doc is None or self.verify_digest or msg.root_digest or self.seq() != start:
            return None
        entries = []
        for index, to, data in msg.chunks():
            if index == msg.skip:
                continue
            objects = reader(data)
            if objects is None:
                return None
            entries.append((msg.base_seq, to, data, objects))
        carried: dict = {}
        for _b, _t, _d, objects in entries:
            for name, props in objects.items():
                carried.setdefault(name, set()).update(props)
        # a set writes the status flags of every object it lists: only the properties decide what it replaces
        kept = [entry for entry in self.deferred if not all(
            name in carried and {p for p in props if p[:1] != "#"} <= carried[name] for name, props in entry[3].items())]
        dropped = len(self.deferred) - len(kept)
        self.deferred = kept + entries
        self.api.adopt_seq(self.doc, msg.seq)
        self.log.append(("relay-deferred", f"{msg.base_seq}->{msg.seq} ({len(entries)} kept, {dropped} replaced)"))
        if sum(len(entry[2]) for entry in self.deferred) > self.DEFER_BYTES and not self.apply_deferred():
            return self._resync(RESYNC_APPLY_ERROR, "deferred relay sets did not apply")
        return self._ack()

    def apply_deferred(self) -> bool:
        """Apply the kept sets in order, each after a rewind to its base, then put the seq back. False (and dirty: the
        content is unknown, a snapshot replaces it) when one does not apply."""
        pending, self.deferred = self.deferred, []
        if not pending:
            return True
        cur = self.seq()
        try:
            for base, to, data, _objects in pending:
                self.api.adopt_seq(self.doc, base)
                self.api.apply(self.doc, data, strict=True, record=False, adopt_seq=True)
                self.applied += 1
                if self.seq() != to:
                    raise RuntimeError(f"after apply seq {self.seq()} != {to}")
        except Exception as exc:  # noqa: BLE001 - ApiConflict or a failed apply: a snapshot replaces the state
            self.dirty = True
            self.log.append(("resync", f"deferred relay: {type(exc).__name__}: {exc}"))
            return False
        self.api.adopt_seq(self.doc, cur)
        self.log.append(("apply-deferred", f"{len(pending)} sets"))
        return True
