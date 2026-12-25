# SPDX-License-Identifier: LGPL-2.1-or-later
"""Chunked parameter study (PLAN-019 BUG-2212): finished rows survive a cancel and progress is rows done / total.

A scheduled `PARAM.STUDY.RUN` runs in one worker, and cancelling it kills the worker with every row it had
finished (`study._PARTIAL` lives in the worker's memory). `StudyRun` instead runs the study as a chain of
ordinary `PARAM.STUDY.RUN` commands, each over a few design points of one configuration, and merges their tables
on the owner thread. Nothing in the scheduler changes: every chunk is a normal submitted command, and a study
changes no document state (it restores the model), so adopting a chunk is cheap.

    run = StudyRun(params, submit, on_progress=..., on_done=...)
    run.start()          # submits chunk 1; each chunk's completion submits the next
    run.cancel()         # cancels the chunk in flight; rows of the finished chunks are kept, marked partial

`submit(chunk_params, then)` runs one chunk and returns the scheduler's `Receipt` (`Gui.commands_param.run_study`
does this); `then(result)` is called with the chunk's `CommandResult` when it succeeds. A chunk that is cancelled,
crashes or is refused has no result: the receipt's done callback reports it. Inline (no scheduler) `submit` may
finish before it returns; the loop is iterative, so many chunks do not nest.

Cancel granularity is one chunk: the chunk in flight is lost with its worker, the earlier ones are kept
(`default_chunk_size` trades round trips against that loss). Inline mode needs none of this: the study polls its
cancellation token per point and `study._PARTIAL` keeps the rows.
"""

from __future__ import annotations

from ..param import study

#: Per-chunk limit; the caller's ``max_points`` is checked against the whole study in `plan`.
_CHUNK_LIMIT = study.HARD_MAX_POINTS
_NOT_PASSED = ("grid", "points", "configurations", "export_path", "max_points")


def default_chunk_size(total: int) -> int:
    """About twenty progress steps, between one and twenty-five points per chunk."""
    return max(1, min(25, -(-total // 20)))


def plan(params: dict, chunk_size: int | None = None):
    """(configuration names, chunks) for a `PARAM.STUDY.RUN` request; `StudyError` for a malformed one.

    `chunks` is a list of ``(configuration_name, [points])`` in the order a single run visits them. The size
    limit is checked here against the whole study, so a too-large study is refused before anything is submitted.
    """
    points = study.expand(params.get("grid"), params.get("points"))
    limit = params.get("max_points", study.DEFAULT_MAX_POINTS)
    if isinstance(limit, bool) or not isinstance(limit, (int, float)) or not 1 <= limit <= study.HARD_MAX_POINTS:
        raise study.StudyError(f"max_points must be between 1 and {study.HARD_MAX_POINTS}, got {limit!r}")
    chosen = params.get("configurations")
    names = [str(c) for c in (chosen if isinstance(chosen, (list, tuple)) else [chosen])] if chosen else [""]
    total = len(points) * len(names)
    if total > limit:
        raise study.StudyError(f"{total} design points exceed max_points={int(limit)}; narrow the grid or raise "
                               f"max_points (at most {study.HARD_MAX_POINTS})")
    size = int(chunk_size) if chunk_size else default_chunk_size(total)
    return names, [(name, points[i:i + size]) for name in names for i in range(0, len(points), size)]


class _Slot:
    """The outcome of one submitted chunk."""

    def __init__(self):
        self.settled = False
        self.result = None
        self.lost = ""            # why there is no result (cancelled / crashed / refused), "" when there is one
        self.submitting = True    # still inside `submit`, so a completion here is picked up by the loop


class StudyRun:
    """One chunked study. Single-threaded: every method and callback runs on the owner (GUI) thread."""

    def __init__(self, params: dict, submit, *, on_progress=None, on_done=None, chunk_size: int | None = None):
        self.params = dict(params)
        self._submit = submit
        self._on_progress = on_progress
        self._on_done = on_done
        self.names, self._chunks = plan(self.params, chunk_size)
        self.total = sum(len(points) for _, points in self._chunks)
        self.rows: list[dict] = []
        self.done_rows = 0          # design points whose chunk finished
        self.cancelled = False      # cancel() was called
        self.finished = False
        self.payload: dict | None = None
        self.result = None          # the last chunk result; the refusal when nothing ran
        self._next = 0
        self._stop_reason = ""
        self._slot: _Slot | None = None
        self._measures: list = []
        self._pumping = False
        self._callbacks: list = []

    # ---- Receipt-shaped, so `Test/job_wait.resolve` and `add_done_callback` users treat a run like a task -----
    @property
    def done(self) -> bool:
        return self.finished

    # BUG-2877 (part 2): `commands.receipt_result` reads these of a Receipt that ended with no result; a run
    # cancelled before any chunk result arrived has none, so the run says so itself.
    command_id = "PARAM.STUDY.RUN"

    @property
    def outcome(self) -> str:
        return "cancelled" if self.cancelled else self._stop_reason

    @property
    def detail(self) -> str:
        return ""

    def add_done_callback(self, callback) -> None:
        if self.finished:
            callback(self)
        else:
            self._callbacks.append(callback)

    # ---------------------------------------------------------------------------------------------- control
    def start(self) -> "StudyRun":
        self._pump()
        return self

    def cancel(self) -> None:
        """Cancel the chunk in flight and run nothing more; the rows already merged are kept."""
        if self.finished or self.cancelled:
            return
        self.cancelled = True
        slot = self._slot
        if slot is not None and not slot.settled and getattr(slot, "receipt", None) is not None:
            slot.receipt.cancel()      # its done callback resumes the loop with a lost chunk
        elif not self._pumping:
            self._pump()

    # ---------------------------------------------------------------------------------------------- loop
    def _chunk_params(self, name: str, points: list) -> dict:
        out = {k: v for k, v in self.params.items() if k not in _NOT_PASSED}
        out["points"] = [dict(p) for p in points]
        out["max_points"] = _CHUNK_LIMIT
        if name:
            out["configurations"] = [name]
        return out

    def _pump(self) -> None:
        """Submit chunks until one is in flight or the run is over."""
        if self._pumping or self.finished:
            return
        self._pumping = True
        try:
            while True:
                if self.cancelled or self._stop_reason or self._next >= len(self._chunks):
                    self._finish()
                    return
                name, points = self._chunks[self._next]
                slot = _Slot()
                slot.receipt = None
                self._slot = slot

                def then(result, slot=slot):
                    if not slot.settled:
                        slot.settled, slot.result = True, result

                def done(receipt, slot=slot):
                    if not slot.settled:        # no result: cancelled, crashed or refused
                        slot.settled, slot.lost = True, getattr(receipt, "outcome", "") or "no result"
                        slot.result = getattr(receipt, "result", None)    # a refusal / rollback carries its result
                    if not slot.submitting:     # arrived later, on its own: resume
                        self._absorb(slot)
                        self._pump()

                receipt = self._submit(self._chunk_params(name, points), then)
                if hasattr(receipt, "add_done_callback"):
                    slot.receipt = receipt
                    receipt.add_done_callback(done)
                elif not slot.settled:          # an inline submit that never called `then`
                    slot.settled, slot.lost = True, "no result"
                slot.submitting = False
                if not slot.settled:
                    return                      # in flight: `done` resumes the loop
                self._absorb(slot)
        finally:
            self._pumping = False

    def _absorb(self, slot: _Slot) -> None:
        """Merge a finished chunk and advance, or record why the run stops here."""
        name, points = self._chunks[self._next]
        chunk = _chunk_payload(slot.result)
        if chunk is None:
            if slot.result is not None:
                self.result = slot.result
            # A command that ended with its own result (refused, rolled back, failed) is a refusal; one that
            # ended with none (cancelled, crashed) is a lost worker.
            self._stop_reason = "refused" if slot.result is not None else (slot.lost or "refused")
            return
        self.result = slot.result
        self._measures = chunk.get("measures", self._measures)
        for row in chunk["rows"]:
            row = dict(row)
            row["index"] = len(self.rows) + 1
            row["configuration"] = name
            self.rows.append(row)
        self.done_rows += len(points)
        self._next += 1
        if self._on_progress is not None:
            self._on_progress(self.done_rows, self.total)

    # ---------------------------------------------------------------------------------------------- result
    def _finish(self) -> None:
        if self.finished:
            return
        self.finished = True
        remaining = [name for name, points in self._chunks[self._next:] for _ in points]
        partial = bool(remaining)
        if partial:
            why = ("the study was cancelled before this point ran" if self.cancelled else
                   f"the study stopped before this point ran ({self._stop_reason})")
            for name in remaining:
                self.rows.append({"index": len(self.rows) + 1, "configuration": name, "status": "cancelled",
                                  "reason": why, "point": {}, "resolved": {}, "outputs": {}})
        rows = self.rows
        failed = sum(1 for r in rows if r["status"] == "failed")
        ok = sum(1 for r in rows if r["status"] == "ok")
        payload = {
            "measures": list(self._measures),
            "parameters": sorted({k for r in rows for k in r["point"]}),
            "configurations": [n for n in self.names if n],
            "rows": rows,
            "summary": {"points": len(rows), "ok": ok, "failed": failed, "cancelled": len(rows) - ok - failed},
            "cancelled": partial,
            "digest": study.digest(rows),
        }
        if partial:
            payload["partial"] = True
        export = self.params.get("export_path")
        if export and self.done_rows:
            try:
                payload["exported_to"] = study.write(str(export), payload)
            except OSError as exc:  # the table is kept and `on_done` still runs (F-12-24)
                payload["export_error"] = f"{export}: {exc.strerror or exc}"
        # Nothing ran and the first chunk was refused (bad parameter name ...): no table, only the refusal.
        refused = self.done_rows == 0 and not self.cancelled and self._stop_reason == "refused"
        self.payload = None if refused else payload
        if self._on_done is not None:
            self._on_done(self.payload, self.result)
        callbacks, self._callbacks = self._callbacks, []
        for callback in callbacks:
            callback(self)


def _chunk_payload(result) -> dict | None:
    if result is None or not getattr(result, "succeeded", False):
        return None
    for artifact in getattr(result, "artifacts", ()) or ():
        if getattr(artifact, "kind", "") == "parameter_study":
            return artifact.payload
    return None
