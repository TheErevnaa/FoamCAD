# SPDX-License-Identifier: LGPL-2.1-or-later
"""`PoolExecutor`: scheduler tasks on subprocess workers through a `Host/worker_pool.WorkerPool` (PLAN-019 P3).

The pool is duck-typed (`slots`, `send(name, msg, callback)`, `kill(name)`, `usable()`, `close()`), so
`foamcad/` never imports `Host/`. Replies arrive on the pool's reader thread; every one is posted to the owner
thread through `scheduler.post` before it touches the master document, the replica records or the scheduler.

Sync is non-blocking: the sync messages and the `TaskRequest` are written back to back (the spool is ordered, so
the worker applies the sync first), the replica is recorded as in step optimistically, and a bad ack or a
`resync` answer corrects the record.
"""

from __future__ import annotations

import logging
import os
import threading
import uuid
import weakref

from .executors import ExecutorBase
from .scheduler import START_FAILED, ExecutorReport


def _inline(work, then) -> None:
    """`work()` then `then(result)` on the calling thread (an executor made without __init__, as the fakes are)."""
    try:
        result = work()
    except OSError:
        result = None
    then(result)


def _warm_task(task) -> bool:
    """Q-A8: the legacy-body repair warm-up, a preview-lane task that leaves preview-warmed slots to previews."""
    return getattr(task, "kind", "") == "preview" and not _slot_preview(task)


def _slot_preview(task) -> bool:
    """Whether ``task`` takes (and marks) a preview-warmed slot. Q-A8: a legacy-body repair warm-up
    (`task_preview.WARM_COMMAND`, a preview-lane task of 25 s or more) does not: it took the warmed slot, and the
    user's first preview waited for the whole repair (`can_start` waits for a warmed slot once one exists)."""
    if getattr(task, "kind", "") != "preview":
        return False
    from ..replica.task_preview import WARM_COMMAND  # noqa: PLC0415

    return getattr(getattr(task, "command", None), "command_id", "") != WARM_COMMAND


class PoolExecutor(ExecutorBase):
    def __init__(self, api, pool, *, verify: bool = False):
        super().__init__(api, verify=verify)
        self.pool = pool
        self.capacity = pool.size
        # slot name -> task_id. 2D.2a: an application pool shares one record between every document's executor (a
        # worker runs one task at a time whichever document it is for); a private pool has none.
        self.busy: dict = getattr(pool, "busy", None) if isinstance(getattr(pool, "busy", None), dict) else {}
        # slot name -> threads of the task it runs (or last ran), shared like `busy` (BUG-4808)
        self.shares: dict = getattr(pool, "shares", None) if isinstance(getattr(pool, "shares", None), dict) else {}
        self.seen: dict = {}      # slot name -> pool generation the replica record belongs to
        self.killed: list = []
        self.file_synced: set = set()   # slots whose replica was built from the master's file (BUG-2218)
        self.preview_slots: list = []   # PLAN-019 P5: slots that served a preview, most recent first
        self.priming: dict = {}   # BUG-2256: slot name -> SlicedSnapshot in flight
        self.off_thread = self._run_off_thread   # BUG-2652: where a finished snapshot is read and hashed
        # BUG-2253: slot name -> owner of a slot reserved outside the scheduler (shared like `busy`)
        self.claimed: dict = getattr(pool, "claimed", None) if isinstance(getattr(pool, "claimed", None), dict) else {}
        self.deferred: dict = {}  # BUG-2240: slot name -> (result, before, after) of a merge whose settle export waits
        # BUG-3299: slot name -> (PendingPlan, acked seq, generation, deferred item) whose export is being written
        self.exporting: dict = {}
        #: BUG-4381: called when a worker of the shared pool is freed (job_host: admit every document's queue, since
        #: a task of another document may be waiting for that worker). None: only this document's queue is admitted.
        self.slot_freed = None

    def bind(self, scheduler) -> None:
        super().bind(scheduler)
        from ..replica.sliced_snapshot import register_copy_dir  # noqa: PLC0415
        register_copy_dir(self.master.snapshot_dir)   # BUG-2663: its copies are not saves for the save observers
        self.master.arm_file_base()
        if getattr(self.master, "linked", None) is not None:                 # the fakes have none
            self.master.linked.done = lambda: scheduler.post(scheduler._admit)   # BUG-4773: tasks wait for the copies
        for name in self.pool.slots:
            self.master.attach_nowait(name)
            self.seen[name] = self.pool.slots[name].generation

    def replica_name(self, task) -> str:
        return task.handle

    def link_state(self) -> tuple:
        """BUG-4773: whether the workers can stand for a document that links to other files (`LinkedFiles.state`)."""
        master = self.master
        folder = master.snapshot_dir
        state, why = master.link_state()
        if master.snapshot_dir != folder:       # every replica is made again: nothing planned for the old ones counts
            self.deferred.clear()
            self.yield_priming("the linked files changed")
        return state, why

    # -- dispatch ------------------------------------------------------------------------------------------
    def _unclaimed(self, usable):
        held = self._held()
        return [n for n in usable if n not in held]

    def _held(self) -> dict:
        """Slots the scheduler must not dispatch to: claimed (BUG-2253) or being primed with a snapshot (BUG-2256)."""
        return {**(getattr(self, "priming", None) or {}), **(getattr(self, "claimed", None) or {})}

    def can_start(self, task) -> bool:
        """A preview waits for a slot whose replica it already warmed (a first use of another slot costs the GUI
        thread a whole-document snapshot); it takes a fresh slot only when none has served a preview yet, and it
        waits for a slot that is being primed. Any task waits while every slot that is not busy is held (BUG-2253),
        until the claim or the priming ends. 2D.2a: any task also waits while every worker is busy (with this or
        another document), and while this document's copy is being made and every free worker lacks one (a
        snapshot now would be a `saveCopy` on the GUI thread). With no worker alive at all it starts, so `start`
        reports why."""
        usable = self._unclaimed(self.pool.usable())
        if not _slot_preview(task):
            if not self.pool.usable():
                return True
            free = [n for n in usable if n not in self.busy]
            if not free:
                return False
            if getattr(self, "priming", None) and not any(self._holding(n) for n in free):
                return self.hurry_priming(task)
            return self._copy_ready(task)
        if getattr(self, "priming", None):
            return self.hurry_priming(task)
        warmed = [n for n in self.preview_slots if n in usable]
        return any(n not in self.busy for n in (warmed or usable)) and self._copy_ready(task)

    def hurry_priming(self, task) -> bool:
        """False: the task waits for the copy under way. The warmer's copy gives way to the display (BUG-4500), which
        builds meshes for a minute after a large model was opened; a command or preview waited as long (BUG-4773)."""
        schedule = getattr(self, "schedule", None) or self.scheduler.post
        for snap in () if _warm_task(task) else (getattr(self, "priming", None) or {}).values():
            if hasattr(snap, "hurry"):      # the fakes have none
                snap.hurry(schedule)
        return False

    #: 2D.5: after a sliced copy failed (it already retried `MAX_ABORTS` times), a task takes the whole-document
    #: snapshot on the owner thread (as before BUG-2256) rather than wait for ever; a copy that lands resets it.
    MAX_PRIME_FAILURES = 1

    def _copy_ready(self, task) -> bool:
        """2D.5: whether the slot `start` would use can be brought up to the master without a whole-document
        `saveCopy` on the owner thread (235-1053 ms on the pavilion, every time a superseded preview's worker was
        replaced). If not, its copy is started in slices (`_prime`) and the task waits; `_primed` admits it again."""
        api = getattr(getattr(self, "master", None), "api", None)
        if not hasattr(api, "begin_snapshot") or getattr(self, "prime_failures", 0) >= self.MAX_PRIME_FAILURES:
            return True
        name = self._free_slot(task)
        if name is None or not self._needs_snapshot(name):
            return True
        # "sliced": wait for `_primed`; "busy" (another save-copy session is open) would never admit it again: go on.
        # BUG-4504: a copy made for the repair warm-up does not mark the worker as preview-warmed, or the warm-up
        # (which leaves such workers to previews, `_free_slot`) skipped the copy it waited for and made another
        # BUG-4500 (lane H run 6n): the repair warm-up's copy is background work; its slices use the host's
        # `background_schedule` (waits while the display pipeline has work) when one is set
        background = getattr(self, "background_schedule", None) if _warm_task(task) else None
        return self._prime(name, background or getattr(self, "schedule", None) or self.scheduler.post,
                           for_previews=not _warm_task(task)) != "sliced"

    def _needs_snapshot(self, name) -> bool:
        """Read-only: only a whole-document snapshot would bring slot `name` to the master (it holds no copy, or a
        copy older than the change journal reaches) and the document's file cannot seed it."""
        master = self.master
        if not self._holding(name):
            path = getattr(master.doc, "FileName", "") or ""
            return not (master.file_base and path and os.path.isfile(path))
        acked = master.replicas[name].acked_seq
        floor = getattr(master.api, "tomb_floor", None)
        return acked != self._master_seq() and floor is not None and floor(master.doc) > acked

    def _free_slot(self, task=None):
        usable = self._unclaimed(self.pool.usable())
        if task is not None and _slot_preview(task):
            # BUG-3756/4381: any idle warmed slot, as `can_start` admits; only the most recent one made a preview
            # admitted beside a busy one (the Pull's BUG-3762 repair warm task) fail with "no worker is available"
            warmed = [n for n in self.preview_slots if n in usable]
            if warmed:
                return next((n for n in warmed if n not in self.busy), None)
        # BUG-2453: a killed worker not reaped yet is still "ready", but its replacement starts blank: last resort
        killed = [n for n in usable if n not in self.busy and getattr(self.pool.slots[n], "killed", False)]
        ready = [n for n in usable if n not in self.busy and self.pool.slots[n].ready and n not in killed]
        warming = [n for n in usable if n not in self.busy and not self.pool.slots[n].ready] + killed
        # 2D.2a: the worker that already holds the current copy first, then one that needs a delta, then a blank one
        current = self._master_seq()
        ready.sort(key=lambda n: 0 if self._holding(n) and self.master.replicas[n].acked_seq == current
                   else 1 if self._holding(n) else 2)
        if task is not None and getattr(task, "kind", "") == "preview":   # Q-A8: a warm-up keeps them for previews
            ready.sort(key=lambda n: n in self.preview_slots)
        return (ready or warming or [None])[0]

    def _master_seq(self):
        seq = getattr(getattr(self, "master", None), "seq", None)
        return seq() if callable(seq) else None

    def _document_gone(self) -> bool:
        """BUG-4308: whether the master document was closed (reading it raises ReferenceError "deleted object")."""
        try:
            self._master_seq()
        except (ReferenceError, RuntimeError):
            return True
        return False

    def _holding(self, name) -> bool:
        """Whether slot `name`'s worker holds a copy of this document (not reset by a respawn or a kill)."""
        slot = self.pool.slots[name]
        record = getattr(getattr(self, "master", None), "replicas", {}).get(name)
        return (record is not None and record.acked_seq is not None and not getattr(slot, "killed", False)
                and getattr(self, "seen", {}).get(name, slot.generation) == slot.generation)

    def threads_given(self) -> int:
        """The threads of every task the pool runs now, whichever document it is for."""
        return sum(self.shares.get(name, 0) for name in self.busy)

    def start(self, task, threads: int) -> None:
        name = self._free_slot(task)
        if name is None:
            raise RuntimeError("no worker is available (all are busy, starting, or disabled after repeated crashes)")
        plan = self._dispatch_plan(name)
        task.handle = name
        if _slot_preview(task):
            if name in self.preview_slots:
                self.preview_slots.remove(name)
            self.preview_slots.insert(0, name)
        self.busy[name] = task.task_id
        self.__dict__.setdefault("shares", {})[name] = threads   # setdefault: the fakes have no __init__
        if getattr(plan, "pending", False):
            self._await_dispatch(name, task, plan, threads)
            return
        self._send_request(name, task, plan, threads)

    def _send_request(self, name, task, plan, threads) -> None:
        request = self.make_request(task, plan, threads)
        self.pool.send(name, request, lambda reply, tid=task.task_id: self._post_reply(tid, name, reply))

    # -- dispatch without a change-set export on the owner thread (BUG-3282) --------------------------------
    def _dispatching(self) -> dict:
        """BUG-3282: slot name -> (task, PendingPlan, threads, acked seq, generation) of a dispatch whose sync is
        being exported; the slot is busy with the task, and its request goes out in `_dispatch_done`."""
        return self.__dict__.setdefault("dispatching", {})

    def _dispatch_plan(self, name):
        """BUG-3282: `_sync_slot(name)` for a task dispatch, without writing the change set on the owner thread: a
        delta is taken now and its ZIP (the new shapes' BREP and the deflate: a ~1.2 s GUI turn after a Paste of the
        pavilion's 2172-face body, whose recompute was dispatched 150 ms later) is written on a C++ thread, as the
        warmer's `_warm_slot` does (BUG-3299). Returns the plan sent now, or a PendingPlan (not sent). A merge's
        deferred settle, a slot that needs a snapshot, and an api without the asynchronous export sync as before."""
        if not self._async_export() or self.deferred.get(name) is not None:
            return self._sync_slot(name)
        self._note_generation(name)
        plan = self.master.begin_plan(name)
        if plan is None:                 # only a snapshot would do: as before, on this thread
            return self._sync_slot(name)
        if getattr(plan, "pending", False):
            return plan
        return self._send_plan(name, plan)

    def _await_dispatch(self, name, task, pending, threads) -> None:
        self._dispatching()[name] = (task, pending, threads, self.master.replicas[name].acked_seq, self.seen.get(name))
        run = getattr(self, "off_thread", None) or _inline
        run(lambda: pending.wait(self.EXPORT_WAIT_S), lambda done: self._dispatch_done(name, pending, done))

    def _dispatch_done(self, name, pending, done) -> None:
        """Owner thread: the export of a dispatch's sync landed (`done`) or was given up. A dispatch cancelled or shut
        down meanwhile is gone (a finished export is still kept for the next sync, `_export_memo`). Otherwise the
        plan, then the task's request, go to the slot; when the export failed, or the slot's process or record changed
        meanwhile, the slot is synced as before and the request follows."""
        entry = self._dispatching().get(name)
        plan = pending.finish() if done else None
        if not done:
            pending.discard()
        if entry is None or entry[1] is not pending:
            return
        del self._dispatching()[name]
        task, _, threads, expect, generation = entry
        if self.busy.get(name) != task.task_id or self._document_gone():
            return
        try:
            slot = self.pool.slots.get(name)
            stale = (slot is None or getattr(slot, "killed", False) or self.seen.get(name) != generation
                     or slot.generation != generation or self.master.replicas[name].acked_seq != expect)
            if plan is not None and not stale:
                pending.claim()
                plan = self._send_plan(name, plan)
            else:
                plan = self._sync_slot(name)
            self._send_request(name, task, plan, threads)
        except Exception as exc:  # noqa: BLE001 - a dispatch failure is a failed task, never an exception in the UI
            self.busy.pop(name, None)
            # BUG-4512 (lane D run 7): a sync that found the document writing ("exportChangeSet: the document is
            # being saved or written": a save copy, or a landing being applied, after the asynchronous export) is
            # waited out by the scheduler (`_wait_for_writing`), as a refused start is; Cut's delete was lost so.
            self.scheduler.on_report(task.task_id, ExecutorReport(
                "crashed", detail=f"{START_FAILED}{type(exc).__name__}: {exc}", retriable=False, worker=name))
            self._wake(freed=True)

    def _note_generation(self, name) -> None:
        """Forget what a slot's replica held when the process behind it was replaced (or is about to be)."""
        slot = self.pool.slots[name]
        generation = slot.generation
        if getattr(slot, "killed", False):
            # BUG-2267: killed but not reaped yet: the replacement (next generation) takes whatever is sent now and is
            # blank, so the old record (which would plan a delta or a noop) must not be trusted
            self.master.replicas[name].acked_seq = None
            self.deferred.pop(name, None)
            generation += 1
            self.seen[name] = generation
        elif self.seen.get(name) != generation:       # the process behind this slot was replaced: its replica is blank
            self.master.replicas[name].acked_seq = None
            self.seen[name] = generation
            self.deferred.pop(name, None)
        else:
            self._flush_settle(name)

    def _sync_slot(self, name, allow_snapshot: bool = True):
        """Bring slot `name`'s replica up to the master (non-blocking sync messages). None: `allow_snapshot` is False
        and only a snapshot would do. Shared by task dispatch and by a claimed slot's save (BUG-2253)."""
        self._note_generation(name)
        plan = self.master.plan_sync(name, allow_snapshot=allow_snapshot)
        if plan is None:
            return None
        return self._send_plan(name, plan)

    def _send_plan(self, name, plan):
        self.sync_log.append((name, plan.kind, plan.bytes))
        if plan.kind == "snapshot" and not plan.cleanup:
            self.file_synced.add(name)
        else:
            self.file_synced.discard(name)
        for i, msg in enumerate(plan.messages):
            last = i == len(plan.messages) - 1
            self.pool.send(name, msg, self._weak_ack("_ack", name, plan) if last else None)
        if plan.messages:
            self.master.optimistic(name, plan)
        return plan

    # -- priming (BUG-2256) --------------------------------------------------------------------------------
    def prime_slot(self, schedule) -> str:
        """Warm a slot's replica ahead of the first preview, without a long turn of the owner thread: a file-backed
        document is synced from its file (delta only); otherwise the snapshot is written in short slices
        (`sliced_snapshot`, one slice per `schedule(fn)` turn) and sent when it completes. The first preview then
        finds a current replica instead of paying a whole-document `saveCopy`. Returns what was started: "warm"
        (nothing to do), "file", "sliced", or why not ("busy", "no slot", "unsupported")."""
        if self.priming or not hasattr(self.master.api, "begin_snapshot"):
            return "busy" if self.priming else "unsupported"
        self.schedule = schedule      # 2D.5: `_copy_ready` slices a task's copy on the same event-loop turns
        usable = self._unclaimed(self.pool.usable())
        candidates = [n for n in self.preview_slots if n in usable] or usable
        name = next((n for n in candidates if n not in self.busy), None)
        if name is None:
            return "no slot"
        return self._prime(name, schedule)

    def _prime(self, name, schedule, background: bool = False, for_previews: bool = True) -> str:
        from ..replica.sliced_snapshot import REPLICA_OMIT, SlicedSnapshot  # noqa: PLC0415

        if background and self._async_export():   # BUG-3299: the warmer's copy from the file, written off-thread
            sent = self._warm_slot(name)
            if sent == "exporting":
                return "exporting"
            if sent is not None and sent.kind == "snapshot":
                self._warmed(name)
                return "file"
            if self.master.replicas[name].acked_seq is not None:
                return "warm"
        else:
            self._note_generation(name)
            if self.master.replicas[name].acked_seq is not None:
                return "warm"
            if self.master.file_base and self._sync_slot(name, allow_snapshot=False) is not None:
                self._warmed(name)
                return "file"
        path = os.path.join(self.master.snapshot_dir, f"prime-{name}-{uuid.uuid4().hex[:8]}.FCStd")
        snap = SlicedSnapshot(self.master.api, self.master.doc, path, schedule,
                              lambda s, name=name: self._primed(name, s),
                              lambda s, name=name: self._prime_failed(name, s), omit=REPLICA_OMIT)
        snap.for_previews = for_previews
        self.priming[name] = snap
        if not snap.start():
            self.priming.pop(name, None)
            return "busy"
        return "sliced"

    #: BUG-3757: after this many refused copies in a row the warmer stops for this document until it changes; one
    #: more refusal then stops it again. A copy that never verifies was re-made every 250 ms turn, and the workers
    #: opened a 30 MB model for ever at full CPU. A command that needs a worker still syncs it itself.
    MAX_SYNC_FAILURES = 3

    def _sync_failed(self) -> None:
        self.sync_failures = getattr(self, "sync_failures", 0) + 1
        self.failed_seq = self._master_seq()

    def keep_warm(self, schedule, copies: int, load=lambda _name: 0) -> str:
        """2D.2a, one turn of the background warmer (owner thread, never a long turn): bring every idle worker that
        holds a copy of this document up to the master with a delta, and when fewer than `copies` workers hold one,
        start a copy on the idle ready worker with the lowest `load` (copies of other documents): from the file for
        a saved document, else a snapshot written in slices (`prime_slot`). Returns what it did.

        BUG-3299: the change sets it sends are written off the owner thread (`_warm_slot`); a slot whose export is in
        flight is left alone until it lands."""
        if self.priming or not hasattr(self.master.api, "begin_snapshot"):
            return "priming" if self.priming else "unsupported"
        linked = self.link_state()[0] if hasattr(self.master, "link_state") else "none"
        if linked in ("copying", "refused"):     # BUG-4773/4810: no command could use a copy made now
            return linked
        if (getattr(self, "sync_failures", 0) >= self.MAX_SYNC_FAILURES
                and self._master_seq() == getattr(self, "failed_seq", None)):
            return "gave up"
        exporting = self._exporting()
        usable = [n for n in self._unclaimed(self.pool.usable())
                  if self.pool.slots[n].ready and not getattr(self.pool.slots[n], "killed", False)]
        holding = [n for n in usable if self._holding(n)]
        if not copies:      # BUG-4810: nobody has used the document for a while; the next use makes a copy again
            for name in holding:
                if name not in self.busy and name not in exporting:
                    self.pool.send(name, {"kind": "close_lane"}, None)
                    self.master.replicas[name].acked_seq = None
                    self.deferred.pop(name, None)
                    if name in self.preview_slots:
                        self.preview_slots.remove(name)
            return "warm"
        current = self._master_seq()
        for name in holding:
            if name not in self.busy and name not in exporting and self.master.replicas[name].acked_seq != current:
                self._warm_slot(name)
        if len(holding) >= min(copies, len(usable)):
            return "warm"
        cold = sorted((n for n in usable if n not in holding and n not in self.busy and n not in exporting), key=load)
        if not cold:
            return "exporting" if exporting else "no slot"
        return self._prime(cold[0], schedule, background=True)

    #: BUG-3299: how long the waiting thread gives one export before it is given up (the job is discarded)
    EXPORT_WAIT_S = 120.0

    def _exporting(self) -> dict:
        return self.__dict__.setdefault("exporting", {})

    def _async_export(self) -> bool:
        master = self.master
        return hasattr(master, "begin_plan") and getattr(master.api, "begin_export", None) is not None

    def _warm_slot(self, name):
        """BUG-3299: `_sync_slot(name, allow_snapshot=False)` for the warmer, without writing a change set on the owner
        thread (0.3-1.5 s GUI turns on the pavilion): the set's data is taken now, its ZIP is written on a C++ thread,
        and `_export_done` sends it when it lands. A merge's deferred settle is exported the same way. Returns the
        plan sent now, "exporting", or None (only a snapshot would do). An api or master without the asynchronous
        export syncs as before."""
        master = self.master
        if not self._async_export():
            return self._sync_slot(name, allow_snapshot=False)
        slot = self.pool.slots[name]
        item = self.deferred.get(name)
        if (item is not None and not getattr(slot, "killed", False)
                and self.seen.get(name, slot.generation) == slot.generation):
            pending = master.begin_settle(name, *item, trust=not self.verify)
            if getattr(pending, "pending", False):
                self._await_export(name, pending, item)
                return "exporting"
        self._note_generation(name)      # flushes a settle that needs no export (or a refused one), as before
        plan = master.begin_plan(name)
        if plan is None:
            return None
        if not getattr(plan, "pending", False):
            return self._send_plan(name, plan)
        self._await_export(name, plan)
        return "exporting"

    def _await_export(self, name, pending, item=None) -> None:
        self._exporting()[name] = (pending, self.master.replicas[name].acked_seq, self.seen.get(name), item)
        run = getattr(self, "off_thread", None) or _inline
        run(lambda: pending.wait(self.EXPORT_WAIT_S), lambda done: self._export_done(name, pending, done))

    def _export_done(self, name, pending, done) -> None:
        """Owner thread: the export of `pending` landed (`done`) or was given up. It is sent only to the replica it was
        planned for: the slot is idle, not held, the same process, and its record has not moved meanwhile (a dispatch
        synced it itself); otherwise it is dropped. Either way a finished export is kept for the next sync at the same
        revision (`_export_memo`), so a dispatch right after pays nothing."""
        exporting = self._exporting()
        entry = exporting.get(name)
        if entry is not None and entry[0] is pending:
            del exporting[name]
        else:
            entry = None
        if not done:
            pending.discard()
            return
        plan = pending.finish()
        if entry is None:
            return                       # shut down, or superseded
        _, expect, generation, item = entry
        slot = self.pool.slots.get(name)
        stale = (name in self.busy or name in self._held() or slot is None or getattr(slot, "killed", False)
                 or self.seen.get(name) != generation or slot.generation != generation)
        if item is not None:
            if stale or self.deferred.get(name) is not item:
                return                   # the next dispatch / warm turn settles it (the export is memoised)
            self.deferred.pop(name, None)
            rs = self.master.replicas[name]
            if plan is None:
                rs.acked_seq = None
                return
            to = int(getattr(plan, "to_seq", item[2]))
            rs.acked_seq, rs.root_digest = to, pending.digest_now
            self.pool.send(name, plan, self._weak_ack("_settle_ack", name, to, pending.digest_now))
            return
        if plan is None or stale or self.master.replicas[name].acked_seq != expect:
            return
        pending.claim()
        self._send_plan(name, plan)
        if plan.kind == "snapshot":
            self._warmed(name)
            self._wake()                         # BUG-4381: a preview waiting for a warmed worker can take this one

    def _warmed(self, name) -> None:
        if name not in self.preview_slots:
            self.preview_slots.append(name)

    def _prime_unwanted(self, name) -> bool:
        slot = self.pool.slots[name]
        # 2D.2a: a slot busy with another document's task still takes the copy (it is queued behind that task); this
        # document never dispatches to a slot it is priming (`_held`)
        return bool(name in self.claimed or not slot.alive or getattr(slot, "killed", False)
                    or self.seen.get(name) != slot.generation)

    def _run_off_thread(self, work, then) -> None:
        """BUG-2652: `work()` on its own thread (file reads and hashlib release the GIL), then `then(result)` on the
        owner thread through the scheduler's post; an OSError gives None."""
        post = self.scheduler.post

        def run():
            try:
                result = work()
            except OSError:
                result = None
            post(lambda: then(result))

        threading.Thread(target=run, name="foamcad-prime-digest", daemon=True).start()

    def _primed(self, name, snap) -> None:
        if self._prime_unwanted(name):
            self._prime_failed(name, snap)       # the slot was used or replaced meanwhile: the file is not wanted
            return
        # BUG-2652: the finished snapshot is read and hashed off the owner (GUI) thread: on the pavilion, under a busy
        # disk, that read was an 873 ms GUI turn. The slot stays in `priming` (held) until its plan is sent.
        from ..replica.master import snapshot_digest  # noqa: PLC0415

        run = getattr(self, "off_thread", None) or _inline
        run(lambda: snapshot_digest(snap.path), lambda sha256: self._primed_digest(name, snap, sha256))

    def _primed_digest(self, name, snap, sha256) -> None:
        if self.priming.get(name) is not snap:   # yielded or shut down while it was read: nothing to send
            try:
                os.remove(snap.path)
            except OSError:
                pass
            self._wake()                         # BUG-4381: a task waiting for this copy looks again
            return
        if sha256 is None or self._prime_unwanted(name):
            self._prime_failed(name, snap)
            return
        self.priming.pop(name, None)
        plan = self.master.plan_from_snapshot_file(name, snap.path, snap.seq, sha256=sha256)
        self._send_plan(name, plan)
        self.prime_failures = 0
        if getattr(snap, "for_previews", True):
            self._warmed(name)
        self.scheduler.post(self.scheduler._admit)

    def _prime_failed(self, name, snap) -> None:
        from ..replica.sliced_snapshot import EDITS_REASON  # noqa: PLC0415

        self.priming.pop(name, None)
        # BUG-4504: a copy given up only because edits kept aborting it is not a failure: counted, it sent the task
        # waiting for it to a whole-document `saveCopy` on the GUI thread (4.6-5.7 s on five pavilion bodies). The
        # task's next admit starts the copy again in slices; a copy that fails for any other reason still counts.
        if getattr(snap, "reason", "") != EDITS_REASON:
            self.prime_failures = getattr(self, "prime_failures", 0) + 1
        try:
            os.remove(snap.path)
        except OSError:
            pass
        if getattr(self, "scheduler", None) is not None:
            self.scheduler.post(self.scheduler._admit)     # a preview that waited for the priming runs (inline sync)

    def yield_priming(self, reason: str) -> int:
        """BUG-2597: end every replica copy in flight, so the master document can take a finished user command now.

        A priming snapshot is a save-copy session on the master; while it is open `applyChangeSet` refuses ("the
        document is busy"). On the pavilion one copy runs for seconds and the warmer starts the next, so a worker
        result waited behind cache warming. The copy is only a head start: it is dropped (not counted as a failure)
        and the warmer starts it again later. Returns how many were ended."""
        ended = 0
        for name, snap in list(self.priming.items()):
            self.priming.pop(name, None)
            snap.cancel(reason)
            try:
                os.remove(snap.path)
            except OSError:
                pass
            ended += 1
        if ended:
            # BUG-4381: a preview queued behind this copy (`can_start` waits while `priming`) had no other wake-up: a
            # recovery checkpoint or a save yields the copy and nothing admitted the queue again, so the preview sat
            # at "Calculating exact preview" until the next value was typed.
            self._wake()
        return ended

    # -- slot claims (BUG-2253) ----------------------------------------------------------------------------
    def claim_slot(self, owner):
        """Reserve one idle, ready worker for a user outside the scheduler (the save driver writes the document
        from it) so the document needs no private worker process. The scheduler dispatches around claimed slots.
        Returns the slot name, or None when no slot is idle (the caller falls back or retries)."""
        claimed = self.claimed
        held = self._held()
        usable = self.pool.usable()
        free = [n for n in usable if n not in self.busy and n not in held and self.pool.slots[n].ready
                and not getattr(self.pool.slots[n], "killed", False)]
        if not free:
            return None
        free.sort(key=lambda n: n in self.preview_slots)   # keep a preview-warmed slot for previews
        if getattr(self.master, "companions", None):       # BUG-4810: another worker would load every linked file too
            free.sort(key=lambda n: not self._holding(n))
        name = free[0]
        claimed[name] = owner
        return name

    def release_slot(self, name) -> None:
        if self.claimed.pop(name, None) is not None:
            self._wake(freed=True)                         # a task that waited for the slot can go now

    def _wake(self, freed: bool = False) -> None:
        """BUG-4381: admit the queue again after a change that can let a waiting task start; `freed`: a worker of the
        shared pool was freed, so every document's queue (`slot_freed`), not only this one."""
        hook = getattr(self, "slot_freed", None)
        if freed and callable(hook):
            hook()
        if getattr(self, "scheduler", None) is not None:
            self.scheduler.post(self.scheduler._admit)

    def sync_claimed(self, name, allow_snapshot: bool = False):
        """Sync a claimed slot's replica (see `_sync_slot`); only the claim holder may call it."""
        if name not in self.claimed:
            raise RuntimeError(f"slot {name} is not claimed")
        return self._sync_slot(name, allow_snapshot)

    def abort_claimed(self, name) -> None:
        """Kill a claimed slot's worker (a hung save); the pool starts a fresh one and the replica is re-synced."""
        if name in self.claimed:
            self.master.replicas[name].acked_seq = None
            self.pool.kill(name)

    def _post_reply(self, task_id, name, reply) -> None:
        # BUG-2219 (a): the prepare step of the staged apply, here on the pool's reader thread: the result's shape
        # files start decoding before the GUI turn that merges it (`master.apply_result` is the commit step).
        prepare = getattr(getattr(self, "api", None), "prepare", None)
        if prepare is not None and not isinstance(reply, Exception) and getattr(reply, "committed", False):
            try:
                prepare(reply.changeset, reply.changeset_sha256)
            except Exception:  # noqa: BLE001 - a missed prepare only means the apply decodes the shapes itself
                pass
        self.scheduler.post(lambda: self._reply(task_id, name, reply))

    def _weak_ack(self, method, *args):
        """BUG-2530: a sync ack callback that does not keep this executor (and through its scheduler the document's
        Facade) alive: a closed document's Facade lived until its pending acks arrived, up to about 5 s. An ack
        for an executor already gone is dropped. BUG-5052: nor does the ack that waits in the GUI's event queue."""
        ref = weakref.ref(self)

        def handle(reply):
            executor = ref()
            if executor is not None:
                getattr(executor, method)(*args, reply)

        def callback(reply):
            executor = ref()
            post = executor and executor.scheduler.post
            executor = None     # this thread may wait in `post` while the owner thread collects
            if post is not None:
                post(lambda: handle(reply))
        return callback

    def _file_base_failed(self, name) -> None:
        if name in self.file_synced:   # the file did not reproduce the master: use `saveCopy` snapshots from now on
            self.file_synced.discard(name)
            self.master.file_base = False

    def _ack(self, name, plan, reply) -> None:
        if self._document_gone():
            # BUG-4308: the document closed with this sync in flight; its late ack has nothing to update
            logging.getLogger(__name__).debug("pool: sync ack from %s after its document closed: dropped", name)
            return
        if isinstance(reply, Exception):
            self.master.replicas[name].acked_seq = None
            self._sync_failed()
            self._file_base_failed(name)
            if plan.cleanup:
                self.master.note_ack(name, plan, None)
            return
        if self.master.note_ack(name, plan, reply):
            self.sync_failures = 0
        else:
            if "linked file" in getattr(reply, "detail", ""):
                self.master.linked.refuse()      # BUG-4773: its commands run in this process
            self._sync_failed()
            self._file_base_failed(name)

    def _reply(self, task_id, name, reply) -> None:
        if self.busy.get(name) == task_id:
            del self.busy[name]
            hook = getattr(self, "slot_freed", None)
            if callable(hook):
                hook()       # BUG-4381: another document's task may wait for this worker; on_report admits this one
        if isinstance(reply, Exception):
            self.master.replicas[name].acked_seq = None
            gone = getattr(reply, "detail", str(reply))
            final = getattr(reply, "memory", False) or getattr(reply, "stopped", False)
            report = ExecutorReport("crashed", detail=gone, retriable=not final, worker=name)
        else:
            report = self.to_report(None, reply, worker=name)
            if report.kind == "linked":
                self.master.replicas[name].acked_seq = None
                if report.detail.startswith("links lead"):
                    self.master.linked.refuse()
            if report.kind == "resync":
                self.master.replicas[name].acked_seq = None
                self._file_base_failed(name)
        self.scheduler.on_report(task_id, report)

    def cancel(self, task) -> None:
        """Cancel = kill the worker (design 4.5); the pool starts a fresh one and its replica is re-snapshotted.
        BUG-3282: a task whose request has not gone out (its sync is being exported) only frees the slot."""
        name = getattr(task, "handle", None)
        if name is None or self.busy.get(name) != task.task_id:
            return
        waiting = self._dispatching().get(name)
        if waiting is not None and waiting[0] is task:
            del self._dispatching()[name]
            del self.busy[name]
            self._wake(freed=True)
            return
        del self.busy[name]
        self.master.replicas[name].acked_seq = None
        if name in self.preview_slots:   # BUG-2453: its copy dies with it; the next preview takes a free warm worker
            self.preview_slots.remove(name)
        self.killed.append(task.task_id)
        self.pool.kill(name)
        hook = getattr(self, "slot_freed", None)
        if callable(hook):
            hook()           # BUG-4381: the replacement worker can serve another document's queued task

    def settled(self, task, report) -> None:
        """BUG-2240: a merge that came after other commits needs a rewind export (a whole export from the task's base
        seq, on the GUI thread, once per result: the serial merge cost that grows with the workers). Its replica is
        settled when that slot is next dispatched instead, so one export covers every merge in between and a slot that
        is not used again costs nothing. FOAMCAD_SETTLE_EAGER=1 restores the immediate export."""
        merged = task.extra.get("merged")
        if (report.committed and merged and not task.extra.get("parked") and merged[0] is not None and merged[0] != report.changeset.base_seq
                and os.environ.get("FOAMCAD_SETTLE_EAGER") != "1" and task.handle in self.master.replicas):
            task.extra.pop("merged", None)
            self.deferred[task.handle] = (report.changeset, merged[0], merged[1])
            self.master.replicas[task.handle].acked_seq = None   # nothing else may plan a delta for it meanwhile
            return
        super().settled(task, report)

    def _flush_settle(self, name) -> None:
        item = self.deferred.pop(name, None)
        if item is None:
            return
        result, before, after = item
        rs = self.master.replicas[name]
        msg = self.master.settle_message(name, result, before, after, trust=not self.verify)
        if msg is None:
            rs.acked_seq = None
            return
        to = int(getattr(msg, "to_seq", after))
        root = self.master.root_digest()
        rs.acked_seq, rs.root_digest = to, root
        self.pool.send(name, msg, self._weak_ack("_settle_ack", name, to, root))

    def discard(self, task, report) -> None:
        self.deferred.pop(getattr(task, "handle", None), None)
        super().discard(task, report)

    def send_settle(self, task, msg, after: int) -> None:
        name = task.handle
        rs = self.master.replicas[name]
        if msg is None:
            rs.acked_seq = None
            return
        root = self.master.root_digest()
        rs.acked_seq, rs.root_digest = after, root
        self.pool.send(name, msg, self._weak_ack("_settle_ack", name, after, root))

    def _settle_ack(self, name, after, root, reply) -> None:
        rs = self.master.replicas[name]
        if isinstance(reply, Exception) or self.master._check_ack(reply, after, root) is not None:
            rs.acked_seq = None

    def shutdown(self) -> None:
        for snap in list(self.priming.values()):
            snap.cancel("the scheduler is shutting down")
        self.priming.clear()
        self._exporting().clear()        # BUG-3299: an export that lands later is dropped (`_export_done`)
        self._dispatching().clear()      # BUG-3282: likewise a dispatch's (`_dispatch_done`)
        self.pool.close()
        master = getattr(self, "master", None)
        if master is not None:
            from ..replica.sliced_snapshot import unregister_copy_dir  # noqa: PLC0415
            unregister_copy_dir(master.snapshot_dir)
        super().shutdown()
