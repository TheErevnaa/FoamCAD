# SPDX-License-Identifier: LGPL-2.1-or-later
"""Worker side of the scheduler (PLAN-019 P3, design 3.4).

`TaskWorker.handle(msg)` answers every replica message (sync, snapshot, hello) and `TaskRequest`: it builds a
`Facade` over the replica document from the mirrored state, runs the command through the *unmodified*
`Facade.execute` (validation, handler, recompute, reconciliation, publication check), exports what the replica
changed, and replies with a `TaskReport`. Nothing here knows about processes: `Host/worker_pool_entry.py` serves it
over the spool, `LoopbackExecutor` calls it in process.
"""

from __future__ import annotations

import os
import time
import traceback
from collections.abc import Mapping
from dataclasses import replace

from ..facade.dispatch import NO_UNDO_OPERATIONS
from ..facade.envelope import ExecutionMode, LifecycleState
from ..facade.result_codec import decode_command, encode_result
from ..replica import header as doc_header
from ..replica import messages
from ..replica.messages import TaskReport, TaskRequest
from ..replica.worker import ReplicaWorker
from . import adopt, state_mirror


#: The keys whose value is a document's name, in command params and in the references inside them.
_DOCUMENT_KEYS = frozenset(("document", "source_document"))


def _missing_names(doc, names) -> list:
    """BUG-4691: the master's object `names` the replica `doc` does not hold (objects only the replica has are
    left alone, as before)."""
    if not names:
        return []
    held = {o.Name for o in getattr(doc, "Objects", ())}
    return [name for name in names if name not in held]


def rebind_document(value, old: str, new: str):
    """BUG-2234: `value` (command params) with references to the master document `old` pointed at the replica
    `new`: the value of a document key, or a string that starts with ``old#`` ("Doc#Body.Face3"), through dicts,
    lists and tuples. Other strings are left alone: an object, label or file may have the document's own name
    (BUG-4654: a sketch "Sketch" in a document "Sketch")."""
    if isinstance(value, str):
        return new + value[len(old):] if value.startswith(old + "#") else value
    if isinstance(value, Mapping):
        return {k: new if k in _DOCUMENT_KEYS and v == old else rebind_document(v, old, new)
                for k, v in value.items()}
    if isinstance(value, list):
        return [rebind_document(v, old, new) for v in value]
    if isinstance(value, tuple):
        return tuple(rebind_document(v, old, new) for v in value)
    return value

_COMMITTED = (LifecycleState.COMMITTED, LifecycleState.REQUIRES_REVIEW)


_OPERAND_PROPS = ("Base", "Tool", "Shapes")
#: Draft objects whose GUI command leaves the Base shown (stock make_hatch hides nothing; a hatch is drawn on it).
_SHOWN_BASE = frozenset(("Hatch",))
#: W7-X32 (BUG-123): a section curve does not consume its bodies: CAD.CURVE.INTERSECT of two whole bodies is a stock
#: Part::Section (a Part boolean by type), whose Base and Tool stay shown.
_SHOWN_OPERANDS = frozenset(("Part::Section",))


def hide_boolean_operands(doc, known, objects=None) -> list:
    """BUG-2247: in the GUI the Part boolean view provider hides a new boolean's operands; a headless replica has
    no view provider, so its operands stay visible and the change set carried that to the master. Hide them through
    the App `Visibility` property (as BUG-2237 does for the other consumed sources). Only booleans created by this
    task, only operands that are visible; returns the names hidden. `objects` (BUG-4528): the objects the task
    created, in document order, when the caller knows them; otherwise the whole document is looked at."""
    hidden = []
    for obj in (list(doc.Objects) if objects is None else objects):
        if obj.Name in known or not str(getattr(obj, "TypeId", "")).startswith("Part::"):
            continue
        if getattr(obj, "TypeId", "") in _SHOWN_OPERANDS:
            continue
        if getattr(getattr(obj, "Proxy", None), "Type", None) in _SHOWN_BASE:  # P24-W1B2: as the GUI leaves it
            continue
        for prop in _OPERAND_PROPS:
            if prop not in getattr(obj, "PropertiesList", ()):
                continue
            value = getattr(obj, prop, None)
            for operand in (value if isinstance(value, (list, tuple)) else [value]):
                operand = getattr(operand, "BoundInput", None) or operand  # F-21-1: a stand-in is always hidden
                if operand is not None and getattr(operand, "Visibility", False):
                    operand.Visibility = False
                    hidden.append(operand.Name)
    return hidden


def hide_new_origins(doc, known, objects=None) -> list:
    """Found tracing BUG-2543: the GUI's coordinate-system view provider starts an Origin hidden; a headless replica
    has none, so a Body made in a worker carried a visible Origin (its axes and planes drawn on the master). Hide the
    Origins this task created through the App `Visibility` property; returns the names hidden. `objects`: as in
    `hide_boolean_operands`."""
    hidden = []
    for obj in (list(doc.Objects) if objects is None else objects):
        if obj.Name not in known and getattr(obj, "TypeId", "") == "App::Origin" and getattr(obj, "Visibility", False):
            obj.Visibility = False
            hidden.append(obj.Name)
    return hidden


class TaskWorker:
    def __init__(self, api, *, name: str = "Replica", register=None, verify_digest: bool = False, cap_threads=None):
        self.replica = ReplicaWorker(api, name=name, verify_digest=verify_digest)
        self.api = api
        self._register = register
        self._cap_threads = cap_threads
        #: After an exception inside a task the replica's content is unknown: every task answers `resync` until
        #: the master sends a snapshot.
        self.dirty = False
        self.tasks_run = 0
        #: (UndoMode seen before a task, after it): the P3 check that replicas end every task with undo off.
        self.undo_modes: list = []

    # -- messages --------------------------------------------------------------------------------------------
    def handle(self, msg):
        if isinstance(msg, TaskRequest):
            return self.run_task(msg)
        if isinstance(msg, messages.Snapshot):
            self.dirty = False
        return self.replica.handle(msg)

    # -- the task --------------------------------------------------------------------------------------------
    def run_task(self, req: TaskRequest) -> TaskReport:
        replica = self.replica
        doc = replica.doc
        if (self.dirty or doc is None or self.api.doc_uuid(doc) != req.doc_uuid
                or replica.seq() != req.base_seq):
            return TaskReport.make(req.task_id, "resync", base_seq=replica.seq() if doc is not None else -1,
                                   report={"dirty": self.dirty})
        missing = _missing_names(doc, req.body.get("names"))
        if missing:                              # BUG-4691: out of step under a matching seq: re-snapshot it
            self.dirty = True
            return TaskReport.make(req.task_id, "resync", base_seq=replica.seq(),
                                   report={"dirty": True, "missing": missing[:20]})
        linked = req.body.get("linked")
        wrong = replica.links_wrong(linked) if linked else ""    # BUG-4773: its shapes would be wrong
        if wrong:
            self.dirty = True
            return TaskReport.make(req.task_id, "resync", base_seq=replica.seq(),
                                   report={"dirty": True, "linked": wrong})
        if req.occt_threads and self._cap_threads is not None:   # BUG-4774: before anything computes, previews too
            self._cap_threads(int(req.occt_threads))
        from ..cad import worker_preferences  # noqa: PLC0415 - imports the kernel package

        worker_preferences.apply(req.body.get("preferences"))   # BUG-4766
        if req.body.get("task") == "preview":    # PLAN-019 P5: read-only; the replica and its seq stay as they were
            from ..replica import task_preview  # noqa: PLC0415

            delay = float(os.environ.get("FOAMCAD_PREVIEW_DELAY_S", "0") or 0)  # test hook (BUG-2454): a slow preview
            if delay:
                time.sleep(delay)
            return task_preview.handle_task(self.api, doc, req, register=self._register)
        started = time.perf_counter()
        timings: dict = {}
        delay = float(os.environ.get("FOAMCAD_TASK_DELAY_S", "0") or 0)  # test hook: keeps a task running for cancel/kill checks
        if delay:
            time.sleep(delay)
        try:
            self._prepare(doc, req)
            facade = state_mirror.build_facade(req.body["state"], doc, register=self._register)
            command = decode_command(req.body["command"], req.blobs)
            master_name = req.body.get("doc_name", "")
            if master_name and master_name != getattr(doc, "Name", master_name):
                command = replace(command, params=rebind_document(command.params, master_name, doc.Name))
            if command.mode is ExecutionMode.PREVIEW_ONLY:   # BUG-4778: measure on a copy of what the edit touches
                from ..facade import preview  # noqa: PLC0415
                from ..replica.task_preview import compute_scope  # noqa: PLC0415

                preview.SCOPE_PROVIDER = compute_scope
            timings["setup_s"] = time.perf_counter() - started
            t = time.perf_counter()
            known = {o.Name for o in doc.Objects}
            props_before = doc_header.collect(doc)
            with doc_header.standing_in(doc, master_name, req.body.get("doc_label", ""),
                                        req.body.get("doc_file", "")):  # BUG-2804, BUG-2970
                result = facade.execute(command)
            timings["execute_s"] = time.perf_counter() - t
            if linked and replica.companions_changed():          # BUG-4773: only a copy of the linked file has it
                self.dirty = True
                return TaskReport.make(req.task_id, "resync", base_seq=req.base_seq,
                                       report={"dirty": True, "linked": "the command changes a linked file"})
            if result.status in _COMMITTED:
                hide_boolean_operands(doc, known)
                hide_new_origins(doc, known)
            outcome = state_mirror.export_outcome(facade, command, result, req.body["state"]["regions"])
            outcome["doc_props"] = doc_header.changed(props_before, doc_header.collect(doc))  # BUG-2254
            outcome["doc_name"] = getattr(doc, "Name", "")  # BUG-2216: the master renames it in messages
            outcome["linked_names"] = replica.linked_names() if linked else {}
            committed = result.status in _COMMITTED and outcome["child"] is not None
            if committed:
                outcome["valid_shapes"] = adopt.validated_names(doc, result)  # BUG-4288: the master records them
            # A no-revision refresh (DOC.RECOMPUTE) still rebuilt objects here: the master gets them as a change set
            # with no revision and no undo step (BUG-2209, BUG-2260), or it would stay Touched and stale.
            refresh = (not committed and result.status in _COMMITTED and command.command_id in NO_UNDO_OPERATIONS)
            t = time.perf_counter()
            if committed or refresh:
                data, info = self.api.export(doc, req.base_seq)
                if refresh:
                    committed = bool(info.get("nObjects", 0) or info.get("nDeleted", 0))
                    outcome["refresh"] = committed
                    if not committed:
                        self.api.adopt_seq(doc, req.base_seq)
                        data, info = b"", {}
            else:
                data, info = b"", {}
                # The rollback (or the read-only abort) put the content back; only the seq counter moved.
                self.api.adopt_seq(doc, req.base_seq)
            timings["export_s"] = time.perf_counter() - t
            self._finish(doc)
            self.tasks_run += 1
            timings["worker_s"] = time.perf_counter() - started
            return TaskReport.make(
                req.task_id, "done", base_seq=req.base_seq, committed=committed,
                report={"result": encode_result(result), "outcome": outcome, "timings": timings,
                        "pid": os.getpid(), "to_seq": info.get("to", req.base_seq)},
                changeset=data, n_objects=info.get("nObjects", 0), n_deleted=info.get("nDeleted", 0))
        except Exception as exc:  # noqa: BLE001 - reported, then the replica is re-synced
            self.dirty = True
            return TaskReport.make(req.task_id, "error", base_seq=req.base_seq,
                                   report={"error": f"{type(exc).__name__}: {exc}",
                                           "trace": traceback.format_exc()[-4000:]})

    # -- per-task housekeeping ---------------------------------------------------------------------------------
    def _prepare(self, doc, req: TaskRequest) -> None:
        if req.id_base and hasattr(doc, "setNextObjectId"):
            doc.setNextObjectId(int(req.id_base))
        self._undo_before = getattr(doc, "UndoMode", None)

    def _finish(self, doc) -> None:
        """Replicas run with undo off (no history growth): the facade turned it on for its rollback, turn it off."""
        after = getattr(doc, "UndoMode", None)
        if after:
            doc.UndoMode = 0
        self.undo_modes.append((self._undo_before, after, getattr(doc, "UndoMode", None)))

    def close(self) -> None:
        """Close the replica document (its master document closed; 2D.2a)."""
        self.replica.close()


class LaneWorker:
    """2D.2a: one worker process of the application pool holds a replica per open document. A request names its
    document by the header's ``lane`` (`Host/worker_pool.LaneTransport`); a request without one goes to lane "" (the
    single-replica worker of a private pool). ``close_lane`` drops that document's replica."""

    def __init__(self, make):
        self.make = make             # lane -> TaskWorker
        self.lanes: dict = {}

    def handle_wire(self, header: dict, payload):
        lane = str(header.get("lane") or "")
        if header.get("kind") == "close_lane":
            worker = self.lanes.pop(lane, None)
            if worker is not None:
                worker.close()
            return {"kind": "bye", "lane": lane}, None
        worker = self.lanes.get(lane)
        if worker is None:
            worker = self.lanes[lane] = self.make(lane)
        return messages.to_wire(worker.handle(messages.from_wire(header, payload)))


def serve_lanes(worker: LaneWorker, directory, *, idle_timeout: float | None = None, key: str = "") -> int:
    """`foamcad.replica.spool.serve` for a `LaneWorker`: answer requests in order until a shutdown request. `key`
    (BUG-4732): messages travel in shared memory (`spool.write`); a reply's block is kept until the master took it."""
    from ..replica import spool  # noqa: PLC0415
    from ..replica.errors import PayloadCorrupt, ProtocolMismatch  # noqa: PLC0415

    n = served = 0
    idle_since = time.monotonic()
    waiter = spool.DirectoryWaiter(directory)   # BUG-2483: an idle worker blocks in the OS, it does not poll
    blocks: dict = {}
    while True:
        spool.release_taken(directory, blocks)
        item = spool.read(directory, "req", n, key)
        if item is None:
            now = time.monotonic()
            if idle_timeout is not None and now - idle_since > idle_timeout:
                waiter.close()
                return served
            spool.idle_wait(waiter, served, idle_since, now, idle_timeout, 0.01)
            continue
        idle_since = time.monotonic()
        header, payload = item
        if header.get("kind") == spool.SHUTDOWN["kind"]:
            spool.write(directory, "rep", n, spool.BYE)
            spool.remove(directory, "req", n)
            waiter.close()
            return served
        try:
            reply_header, reply_payload = worker.handle_wire(header, payload)
        except (ProtocolMismatch, PayloadCorrupt) as exc:
            reply_header, reply_payload = {"kind": "error", "error": type(exc).__name__, "detail": str(exc)}, None
        block = spool.write(directory, "rep", n, reply_header, reply_payload, shared=key)
        if block is not None:
            blocks[n] = block
        spool.remove(directory, "req", n)
        n += 1
        served += 1
