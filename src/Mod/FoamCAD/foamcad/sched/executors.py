# SPDX-License-Identifier: LGPL-2.1-or-later
"""Executors: how a scheduler task reaches a worker replica and its answer comes back (PLAN-019 P3).

`ExecutorBase` holds what is the same for every transport: one `ReplicaMaster` for the master document, building a
`TaskRequest` (the sync plan, the id block, the state mirror), and turning a `TaskReport` into the scheduler's
`ExecutorReport`. `LoopbackExecutor` runs workers in this process (tests, and `FOAMCAD_EXECUTION=loopback`);
`PoolExecutor` talks to subprocess workers through a pool port (see `Host/worker_pool.py`).
"""

from __future__ import annotations

import os
import time
import uuid
from typing import Any, Callable

from ..facade.result_codec import encode_command, split_large_params
from ..replica import messages
from ..replica.master import ReplicaMaster
from ..replica.linked_files import linked_documents
from ..replica.messages import TaskReport, TaskRequest, TaskResult
from . import state_mirror
from .scheduler import ExecutorReport

#: Object ids the master reserves for each task, so ids a worker mints can never collide with the master's.
ID_BLOCK = 1024


class ExecutorBase:
    capacity = 1

    def __init__(self, api, *, verify: bool = False):
        self.api = api
        self.verify = verify
        self.scheduler = None
        self.master: ReplicaMaster | None = None
        self.sync_log: list = []

    def bind(self, scheduler) -> None:
        self.scheduler = scheduler
        facade = scheduler.facade
        self.master = ReplicaMaster(facade.document, self.api, verify=self.verify,
                                    suspend=lambda doc: scheduler._suspend(doc))

    # -- request -------------------------------------------------------------------------------------------
    def make_request(self, task, plan, threads: int) -> TaskRequest:
        facade = self.scheduler.facade
        doc = facade.document
        preview = getattr(task, "kind", "") == "preview"   # PLAN-019 P5: reads the replica, mints no ids
        reserve = getattr(doc, "reserveObjectIds", None)
        id_base = int(reserve(ID_BLOCK)) if reserve is not None and not preview else 0
        if not preview:
            # BUG-5010: stamped again with the head the worker is sent below. A native edit (a sketch just closed) is
            # recorded as its own revision a moment later, while the dispatch's change set is still being written:
            # the worker then refused the command ("revision conflict") although it holds that very edit.
            task.command = self.scheduler._stamped(task)
        large, blobs = split_large_params(task.command.params)   # BUG-2668: big params go in the payload file
        body = {"command": encode_command(task.command, omit=large), "state": state_mirror.export_state(facade),
                "doc_name": getattr(doc, "Name", ""),  # BUG-2234: the worker rebinds params onto its replica
                # BUG-2804, BUG-2970: files the task writes, and defaults it reads, name the user's document
                "doc_label": getattr(doc, "Label", ""), "doc_file": getattr(doc, "FileName", "")}
        from ..cad import worker_preferences  # noqa: PLC0415 - imports the kernel package

        body["preferences"] = worker_preferences.export()   # BUG-4766: as they are now, not at the worker's start
        body["linked"] = [d.Name for d in linked_documents(doc)]   # BUG-4773: where the replica's links must lead
        if preview:
            body["task"] = "preview"
        else:
            # BUG-4691: the master's object names; a replica lacking one is out of step whatever its seq says (Edit
            # 3D Sketch was refused "No object named 'Sketch3D'" on a replica at the master's seq)
            body["names"] = sorted(o.Name for o in getattr(doc, "Objects", ()))
        task.base_seq = plan.to_seq
        return TaskRequest(task.task_id, self.api.doc_uuid(doc), plan.to_seq, body, int(threads), id_base,
                           float(getattr(task.command, "timeout_s", 0.0) or 0.0),
                           blobs=blobs, blobs_sha256=messages.sha256(blobs) if blobs else "")

    # -- report --------------------------------------------------------------------------------------------
    def to_report(self, task, reply: TaskReport, worker=None) -> ExecutorReport:
        if reply.status == "done":
            merged = TaskResult(reply.base_seq, reply.changeset, reply.changeset_sha256, reply.n_objects,
                                reply.n_deleted) if reply.committed else None
            return ExecutorReport("done", reply.report["result"], reply.report["outcome"], reply.committed, merged,
                                  dict(reply.report.get("timings", {})), worker=worker)
        if reply.status == "resync":
            if (reply.report or {}).get("linked"):
                return ExecutorReport("linked", detail=reply.report["linked"], worker=worker)   # BUG-4773
            missing = (reply.report or {}).get("missing")
            detail = "replica lacks %s" % ", ".join(missing) if missing else "replica not at base_seq"
            return ExecutorReport("resync", detail=detail, worker=worker)
        return ExecutorReport("error", detail=reply.report.get("error", "worker error"), worker=worker)

    # -- adopt hooks ---------------------------------------------------------------------------------------
    def replica_name(self, task) -> str:
        raise NotImplementedError

    def merge_function(self, task, report: ExecutorReport) -> Callable[[], Any]:
        def merge():
            started = time.perf_counter()
            info, before, after = self.master.apply_result(self.replica_name(task), report.changeset)
            applied = time.perf_counter()
            rebind_proxies(self.scheduler.facade.document, before)
            task.extra["merged"] = (before, after)
            if os.environ.get("FOAMCAD_MERGE_TIMING"):   # BUG-2240: where the serial merge goes (ms, per result)
                task.extra["merge_ms"] = {"apply": (applied - started) * 1000.0,
                                          "rebind": (time.perf_counter() - applied) * 1000.0}
                print("[merge-timing] %s apply %.1f ms rebind %.1f ms" % (
                    self.replica_name(task), *task.extra["merge_ms"].values()), flush=True)
            return info
        return merge

    def parked(self, task) -> None:
        """F-17-4: the result of `task` waits for a dialog of the user. Its replica holds changes the master does not
        and may serve other tasks meanwhile: it is copied again before the next one."""
        task.extra["parked"] = True
        name = self.replica_name(task)
        if name in self.master.replicas:
            self.master.replicas[name].acked_seq = None

    def settled(self, task, report: ExecutorReport) -> None:
        """After a successful adopt: put the worker's replica in step. Non-blocking in the pool."""
        if not report.committed:
            return
        before, after = task.extra.pop("merged", (None, None))
        if before is None or task.extra.get("parked"):
            return
        msg = self.master.settle_message(self.replica_name(task), report.changeset, before, after,
                                         trust=not self.verify)
        self.send_settle(task, msg, after)

    def discard(self, task, report: ExecutorReport) -> None:
        """The adopt was refused: the replica holds changes the master does not, so it is re-snapshotted next."""
        name = self.replica_name(task)
        if name in self.master.replicas:
            self.master.replicas[name].acked_seq = None
        # BUG-2219: what its prepare step decoded is never applied
        release = getattr(getattr(self, "api", None), "release", None)
        if release is not None and report.changeset is not None:
            release(report.changeset.changeset_sha256)

    def send_settle(self, task, msg, after: int) -> None:
        raise NotImplementedError

    def shutdown(self) -> None:
        if self.master is not None:
            self.master.close()


class LoopbackExecutor(ExecutorBase):
    """In-process workers, each with its own replica document. Reports are delivered through
    `scheduler.post`; with `deferred=True` they wait for `complete()` so a test controls the order."""

    def __init__(self, api, workers: int = 2, *, verify: bool = True, deferred: bool = False, register=None,
                 worker_factory=None):
        super().__init__(api, verify=verify)
        from .worker_facade import TaskWorker  # noqa: PLC0415

        self.capacity = workers
        self.deferred = deferred
        make = worker_factory or (lambda i: TaskWorker(api, name=f"Replica{i}", register=register,
                                                       verify_digest=verify))
        self.workers = {f"w{i}": make(i) for i in range(workers)}
        self.busy: set = set()
        self.pending: dict = {}
        self.killed: list = []

    def bind(self, scheduler) -> None:
        super().bind(scheduler)
        for name in self.workers:
            self.master.attach_nowait(name)

    def replica_name(self, task) -> str:
        return task.handle

    def start(self, task, threads: int) -> None:
        name = next((n for n in self.workers if n not in self.busy), None)
        if name is None:
            raise RuntimeError("no free loopback worker")
        worker = self.workers[name]
        plan = self.master.plan_sync(name)
        for msg in plan.messages:
            reply = messages.from_wire(*messages.to_wire(worker.handle(messages.from_wire(*messages.to_wire(msg)))))
            if msg is plan.messages[-1]:
                self.master.note_ack(name, plan, reply)
        self.sync_log.append((name, plan.kind, plan.bytes))
        request = self.make_request(task, plan, threads)
        task.handle = name
        self.busy.add(name)
        self.pending[task.task_id] = (name, request)
        if not self.deferred:
            self.complete(task.task_id)

    def complete(self, task_id: str | None = None) -> None:
        """Run the pending task `task_id` (default: the oldest) in its worker and post its report."""
        if task_id is None:
            task_id = next(iter(self.pending))
        name, request = self.pending.pop(task_id)
        worker = self.workers[name]
        reply = messages.from_wire(*messages.to_wire(worker.handle(messages.from_wire(*messages.to_wire(request)))))
        prepare = getattr(self.api, "prepare", None)   # BUG-2219: the staged apply's prepare step, as the pool does
        if prepare is not None and reply.committed:
            try:
                prepare(reply.changeset, reply.changeset_sha256)
            except Exception:  # noqa: BLE001 - a missed prepare only means the apply decodes the shapes itself
                pass
        self.busy.discard(name)
        report = self.to_report(type("T", (), {"task_id": task_id})(), reply, worker=name)
        self.scheduler.post(lambda: self.scheduler.on_report(task_id, report))

    def complete_all(self) -> None:
        while self.pending:
            self.complete()

    def cancel(self, task) -> None:
        """Cancel = the worker is gone: its replica is dropped and re-snapshotted on next use."""
        entry = self.pending.pop(task.task_id, None)
        if entry:
            self.busy.discard(entry[0])
            self.master.replicas[entry[0]].acked_seq = None
            self.killed.append(task.task_id)

    def send_settle(self, task, msg, after: int) -> None:
        name = task.handle
        rs = self.master.replicas[name]
        if msg is None:
            rs.acked_seq = None
            return
        reply = messages.from_wire(*messages.to_wire(self.workers[name].handle(
            messages.from_wire(*messages.to_wire(msg)))))
        root = self.master.root_digest()
        if self.master._check_ack(reply, after, root) is None:
            rs.acked_seq, rs.root_digest = after, root
        else:
            rs.acked_seq = None


#: The sketch properties its solver reads (as `Document::afterApplyChangeSet` lists them).
SKETCH_SOLVER_INPUTS = frozenset({"Geometry", "Constraints", "ExternalGeo", "ExternalGeometry"})


def resolve_edited_sketch(obj) -> bool:
    """BUG-4202: a routed sketch op (CAD.SKETCH.FILLET, MIRROR, CONSTRAIN...) arrives as data; the change set applies
    no solve, so a sketch open in edit kept its old solver and its view redrew nothing (the Elements list showed the
    new arc, the canvas the old corner, until the sketch was left). Undo solves the sketch for the same reason
    (`SketchObject::onUndoRedoFinished`). Solve a sketch the merge changed while it is in edit: its solver update
    redraws the edit view. Inside the adopt's transaction, so it is part of that one undo step."""
    if not str(getattr(obj, "TypeId", "")).startswith("Sketcher::SketchObject"):
        return False
    try:
        view = obj.ViewObject
        in_edit = view.Document.getInEdit() if view is not None else None
    except Exception:  # noqa: BLE001 - headless (no view) or a closing document: nothing to redraw
        return False
    if getattr(getattr(in_edit, "Object", None), "Name", None) != getattr(obj, "Name", ""):
        return False
    try:
        obj.solve()
    except Exception:  # noqa: BLE001 - the solver reports through the sketch's own status
        return False
    return True


def rebind_proxies(doc, since: int) -> int:
    """BUG-2213: a FeaturePython object that arrives in a change set has its Proxy restored as data, but its C++ side
    does not execute it until the Proxy is assigned again. Rebind every proxied object the merge touched."""
    try:
        changed = doc.changedSince(since)["changed"]
    except Exception:  # noqa: BLE001 - a document without the journal has nothing to rebind
        return 0
    count = 0
    for row in changed:
        obj = doc.getObject(row[1])
        if obj is not None and len(row) > 2 and "FileColours" in (row[2] or ()):
            # BUG-2444: a worker has no view, so an import's file colours arrive as data only; show them here,
            # only where this merge set them (a later op on a recoloured object leaves its colour alone).
            from ..cad.appearance_style import show_file_colours  # noqa: PLC0415

            show_file_colours(obj)
        if obj is not None and len(row) > 2 and {"FoamCADColor", "FoamCADTransparency"} & set(row[2] or ()):
            # BUG-3550/3575/3770: `carry_appearance` gives a Fillet or Pull result its body's colour as data, but in
            # the worker `apply_appearance` finds no view, so the result showed grey; show it here, as the op would.
            from ..cad.assembly_operations import apply_appearance  # noqa: PLC0415

            apply_appearance([obj], force=True)
        if obj is not None and len(row) > 2 and "FoamCADFaceColors" in (row[2] or ()):
            from ..cad.face_values import show  # noqa: PLC0415 - F-10-3: the worker moved them with their faces

            show(obj)
        if obj is not None and len(row) > 2 and SKETCH_SOLVER_INPUTS & set(row[2] or ()):
            resolve_edited_sketch(obj)
        proxy = getattr(obj, "Proxy", None) if obj is not None else None
        if proxy is not None:
            # BUG-2633: the assignment marks the object Touched although the worker recomputed it; keep its state
            touched = "Touched" in getattr(obj, "State", ("Touched",))
            obj.Proxy = proxy
            if not touched and callable(getattr(obj, "purgeTouched", None)):
                obj.purgeTouched()
            count += 1
            # BUG-2236: the headless worker never gave it a view provider; inline handlers set Proxy = 0 for the
            # stock Part display, without which the object draws nothing and cannot be picked.
            view = getattr(obj, "ViewObject", None)
            if view is not None and getattr(view, "Proxy", None) is None:
                from ..cad.appearance_style import set_view_proxy  # noqa: PLC0415

                set_view_proxy(view, 0)  # BUG-3550: keeps the colour painted above
    return count


def new_task_id() -> str:
    return uuid.uuid4().hex[:12]
