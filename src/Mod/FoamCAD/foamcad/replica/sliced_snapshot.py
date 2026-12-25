# SPDX-License-Identifier: LGPL-2.1-or-later
"""A replica snapshot written in short slices on the owner thread (BUG-2256).

`ReplicaMaster.plan_sync` snapshots a blank replica with `Document.saveCopy`, one call that holds the GUI thread for
the whole document (72 ms on a box, 127-182 ms on a 900-face plate: the first handle preview of a tool session missed
the 33 ms frame gap). `SlicedSnapshot` writes the same file with the cooperative save-copy session (`beginSaveCopy`
/ `stepSaveCopy`, `FoamAppApi.begin_snapshot` ...) in `slice_ms` slices, each on a later turn of the event loop
(`schedule`), so no turn holds longer than a slice. An edit aborts the session; it is started again `max_aborts`
times, then `on_failed` runs (the caller falls back to the one-call snapshot when the snapshot is first needed).

Plain data and callbacks: no Qt, no FoamApp. Everything runs on the thread that owns the document.
"""

from __future__ import annotations

import os
import time

SLICE_MS = 8.0
MAX_ABORTS = 3

#: BUG-4504: the reason of a session given up because edits kept aborting it (not a fault of the copy: the caller
#: starts it again once the document is quiet, rather than write the whole document in one turn).
EDITS_REASON = "edits kept interrupting the snapshot"

#: BUG-2663: folders that hold replica copies (a `ReplicaMaster.snapshot_dir`, registered by the executor that owns
#: it). A copy written there (`beginSaveCopy` or `saveCopy`) fires StartSave/FinishSave like a user save, but it is
#: not one: save observers ask `is_replica_copy(filename)` and do nothing for it (no workflow persist on the GUI
#: thread, no crash-recovery retirement, no preview clearing, no checkpoint migration beside a temporary file).
_COPY_DIRS: set = set()

#: BUG-2664: document properties a replica copy leaves out. FoamCADWorkflow (foamcad.agent.persistence.PROPERTY) is the
#: editable workflow history, often many MB, which `beginSaveCopy` writes in one unsliced call (~170 ms per MB). No
#: worker reads it: a worker facade is built from the request's state (`sched.state_mirror`: a stub graph, no
#: history), replica digests cover objects only, and a worker-written save gets the document properties its replica
#: lacks through `replica.header` (it asks for every hash it cannot match).
REPLICA_OMIT = ("FoamCADWorkflow",)


def _norm(path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def register_copy_dir(path) -> None:
    if path:
        _COPY_DIRS.add(_norm(path))


def unregister_copy_dir(path) -> None:
    if path:
        _COPY_DIRS.discard(_norm(path))


def is_replica_copy(filename) -> bool:
    """True when `filename` is a replica copy being written, not a save of the document."""
    if not filename or not _COPY_DIRS:
        return False
    try:
        return os.path.dirname(_norm(filename)) in _COPY_DIRS
    except (TypeError, ValueError):
        return False


class SlicedSnapshot:
    def __init__(self, api, doc, path, schedule, on_done, on_failed, *, slice_ms: float = SLICE_MS,
                 max_aborts: int = MAX_ABORTS, omit=()):
        self.api, self.doc, self.path = api, doc, str(path)
        self.omit = tuple(omit)     # BUG-2664: document properties left out of the copy
        self.schedule, self.on_done, self.on_failed = schedule, on_done, on_failed
        self.slice_ms, self.max_aborts = slice_ms, max_aborts
        self.seq = -1               # the document revision the file holds
        self.aborts = 0
        self.slices = 0
        self.max_slice_ms = 0.0
        self.state = "new"          # new | running | done | failed | cancelled
        self.reason = ""
        self._next = None           # what the turn asked for last will do

    def _later(self, step) -> None:
        self._next = turn = [step]
        self.schedule(lambda: step() if self._next is turn else None)

    def hurry(self, schedule) -> None:
        """A user's command waits for this copy: its next slices run on `schedule`, whatever turn was asked for."""
        if self.state == "running" and self.schedule != schedule:
            self.schedule = schedule
            self._later(self._next[0])

    def start(self) -> bool:
        """False (and nothing started) when another save-copy session is already open on the document."""
        if self.api.snapshot_busy(self.doc):
            self.state, self.reason = "failed", "a save-copy session is already open on the document"
            return False
        return self._begin()

    def _begin(self) -> bool:
        try:
            self.seq = self.api.seq(self.doc)
            if self.omit:
                self.api.begin_snapshot(self.doc, self.path, omit=self.omit)
            else:
                self.api.begin_snapshot(self.doc, self.path)
        except Exception as exc:  # noqa: BLE001
            self._fail(f"begin: {type(exc).__name__}: {exc}")
            return False
        self.state = "running"
        self._later(self._step)
        return True

    def cancel(self, reason: str = "cancelled") -> None:
        if self.state != "running":
            return
        self.state, self.reason = "cancelled", reason
        try:
            self.api.abort_snapshot(self.doc, reason)
        except Exception:  # noqa: BLE001
            pass

    def _step(self) -> None:
        if self.state != "running":
            return
        started = time.perf_counter()
        try:
            state = self.api.step_snapshot(self.doc, self.slice_ms)
        except Exception as exc:  # noqa: BLE001
            return self._fail(f"step: {type(exc).__name__}: {exc}")
        self.slices += 1
        self.max_slice_ms = max(self.max_slice_ms, (time.perf_counter() - started) * 1000.0)
        if state == "running":
            return self._later(self._step)
        if state == "done":
            if self.api.seq(self.doc) != self.seq:      # defensive: an edit that did not abort the session
                return self._aborted()
            self.state = "done"
            return self.on_done(self)
        return self._aborted()                           # aborted by an edit, or the session vanished

    def _aborted(self) -> None:
        self.aborts += 1
        if self.aborts > self.max_aborts:
            return self._fail(EDITS_REASON)
        try:
            self.api.abort_snapshot(self.doc, "restart")
        except Exception:  # noqa: BLE001
            pass
        self._later(self._begin)

    def _fail(self, reason: str) -> None:
        self.state, self.reason = "failed", reason
        try:
            self.api.abort_snapshot(self.doc, reason)
        except Exception:  # noqa: BLE001
            pass
        self.on_failed(self)
