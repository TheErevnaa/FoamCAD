# SPDX-License-Identifier: LGPL-2.1-or-later
"""Tasks and receipts (PLAN-019 P3)."""

from __future__ import annotations

import itertools
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable


class Priority:
    """Three classes (design 4.3). Within a class: submission order. A running task is never pre-empted."""
    PREVIEW = 5
    USER = 3
    BACKGROUND = 1


#: Receipt.outcome values. COMMITTED / REQUIRES_REVIEW / ROLLED_BACK / FAILED / PLANNED mirror the command's
#: `LifecycleState`; the rest say how the *scheduling* ended and carry no `CommandResult` of the command.
COMMITTED = "committed"
REQUIRES_REVIEW = "requires_review"
ROLLED_BACK = "rolled_back"
FAILED = "failed"
PLANNED = "planned"
CANCELLED = "cancelled"
SUPERSEDED = "superseded"
CRASHED = "crashed"
REFUSED = "refused"
STALE = "stale"

_ids = itertools.count(1)

#: BUG-2421: the `CommandResult` fields a caller may read on what `invoke` returned. A Receipt answers them from its
#: final result once done and raises `ResultPending` before. `to_dict` is left out on purpose: serialisers probe it
#: with hasattr. `timings`, `command_id` and `outcome` are the Receipt's own.
RESULT_FIELDS = frozenset({
    "status", "new_revision", "created", "modified", "deleted", "semantic_impacts", "findings", "warnings",
    "artifacts", "recovery", "journal_entry", "history", "message", "error_code", "succeeded", "is_terminal",
    "needs_review"})


class ResultPending(RuntimeError):
    """A result field was read on a Receipt whose command is still queued or running (BUG-2421).

    Not an AttributeError, so `getattr(receipt, "created", default)` and hasattr() cannot hide the wrong read.
    Settle first: `then=`, `add_done_callback`, or `commands.when_done`.
    """


class Receipt:
    """Handle on one submitted command. Created done (inline) or pending (routed).

    `then` callbacks and `add_done_callback` callbacks run on the owner thread when the task finishes. `wait()`
    blocks and so is for worker threads and tests only, never the GUI thread.
    """

    def __init__(self, command, task_id: str | None = None):
        self.task_id = task_id or f"t{next(_ids):06d}"
        self.command = command
        self.command_id = getattr(command, "command_id", "")
        self.state = "queued"           # queued | running | cancelling | done
        self.outcome: str | None = None
        self.result = None              # the final CommandResult, None for cancelled / superseded / crashed
        self.detail = ""
        self.rebases = 0
        self.timings: dict = {}
        self.cancel_hook: Callable[["Receipt"], None] | None = None
        self._callbacks: list = []
        self._event = threading.Event()
        self.submitted = time.monotonic()
        self.finished: float | None = None

    @classmethod
    def completed(cls, command, result):
        receipt = cls(command)
        receipt._finish(result.status.value if result is not None else FAILED, result, "inline")
        return receipt

    # -- state ---------------------------------------------------------------------------------------------
    @property
    def done(self) -> bool:
        return self.state == "done"

    def _finish(self, outcome: str, result=None, detail: str = "") -> None:
        if self.state == "done":
            return
        self.state, self.outcome, self.result, self.detail = "done", outcome, result, detail
        self.finished = time.monotonic()
        self._event.set()
        callbacks, self._callbacks = self._callbacks, []
        for callback in callbacks:
            callback(self)

    def add_done_callback(self, callback: Callable[["Receipt"], None]) -> None:
        if self.done:
            callback(self)
        else:
            self._callbacks.append(callback)

    def cancel(self) -> None:
        if self.cancel_hook is not None and not self.done:
            self.cancel_hook(self)

    def wait(self, timeout: float | None = None) -> bool:
        """Block until done. Not for the GUI thread."""
        return self._event.wait(timeout)

    @property
    def elapsed(self) -> float:
        return (self.finished or time.monotonic()) - self.submitted

    def final_result(self):
        """The command's final `CommandResult` once done. A cancelled, superseded, crashed or refused task has none of
        its own: it gives a CANCELLED / FAILED result whose message names why, never None (BUG-2421, as BUG-2338)."""
        if not self.done:
            raise ResultPending(f"{self.command_id} ({self.task_id}) is still {self.state}: settle the Receipt first")
        if self.result is not None:
            return self.result
        from ..facade.envelope import CommandResult, LifecycleState  # noqa: PLC0415 - facade imports this module

        why = self.detail or self.outcome or "no result"
        state = LifecycleState.CANCELLED if self.outcome in (CANCELLED, SUPERSEDED) else LifecycleState.FAILED
        return CommandResult(status=state, command_id=self.command_id,
                             message=f"{self.command_id} did not finish in its worker: {why}")

    def __getattr__(self, name):
        # Only reached for names the Receipt does not have itself.
        if name not in RESULT_FIELDS:
            raise AttributeError(f"{type(self).__name__!r} object has no attribute {name!r}")
        return getattr(self.final_result(), name)

    def __repr__(self) -> str:
        return f"<Receipt {self.task_id} {self.command_id} {self.state}/{self.outcome}>"


@dataclass
class Task:
    command: Any
    footprint: Any
    priority: int
    seq: int
    kind: str                     # routed | pinned
    receipt: Receipt
    then: Callable | None = None
    key: tuple | None = None      # D2 replacement key
    base_seq: int = -1
    attempts: int = 0
    rebases: int = 0
    state: str = "queued"
    started: float = 0.0
    handle: Any = None            # whatever the executor needs to cancel it (a worker id)
    extra: dict = field(default_factory=dict)

    @property
    def task_id(self) -> str:
        return self.receipt.task_id
