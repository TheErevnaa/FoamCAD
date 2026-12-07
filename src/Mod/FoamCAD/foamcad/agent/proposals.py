# SPDX-License-Identifier: LGPL-2.1-or-later
"""Agent proposals for human_review_required operations (MCP plan P7, owner decision D4).

DIRECT.SECTION_EDIT and SEM.AUTO_GROUP must not complete unattended, so an
agent may not execute them. It may *propose* one: `SessionService.propose`
dry-runs it as the agent (the Facade admits only that mode for these ops) and
queues the result here. Nothing commits until a FoamCAD user presses Confirm in
the GUI's proposals panel, which runs the op once as the user, against the
revision the dry run saw. SEM.REVIEW.RESOLVE (a human decision) is never
proposable.

Pure: the queue holds the state machine; the session runs both halves through
`job.JobManager` (propose = a Facade dry run, confirm = a run carrying the
user's Confirmation).
"""
from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable

from .errors import CadApiError, ErrorCode

PENDING, CONFIRMING, COMMITTED, FAILED, REJECTED, STALE = (
    "pending", "confirming", "committed", "failed", "rejected", "stale")


@dataclass
class Proposal:
    proposal_id: str
    operation_id: str
    params: dict[str, Any]
    revision: str                 # the head the dry run ran against
    rationale: str
    preview: dict[str, Any]       # the dry run's response
    status: str = PENDING
    decided_by: str = ""
    reason: str = ""
    result: dict[str, Any] | None = field(default=None)

    def to_dict(self) -> dict[str, Any]:
        from .codec import encode  # noqa: PLC0415

        return {"proposal_id": self.proposal_id, "operation_id": self.operation_id,
                "params": encode(self.params), "revision": self.revision, "rationale": self.rationale,
                "preview": self.preview, "status": self.status, "decided_by": self.decided_by,
                "reason": self.reason, "result": self.result}


def new_proposal_id() -> str:
    return f"prop-{uuid.uuid4().hex[:12]}"


class ProposalQueue:
    """Pending proposals of one session; confirm and reject are the GUI's."""

    def __init__(self) -> None:
        self._items: dict[str, Proposal] = {}
        self._lock = threading.Lock()
        #: Called with the Proposal after submit and after each decision (the GUI panel).
        self.listener: Callable[[Proposal], None] | None = None

    def add(self, operation_id: str, params: dict[str, Any], revision: str, rationale: str,
            preview: dict[str, Any], *, proposal_id: str = "") -> Proposal:
        proposal = Proposal(proposal_id or new_proposal_id(), operation_id, dict(params), revision,
                            rationale, preview)
        with self._lock:
            self._items[proposal.proposal_id] = proposal
        self._notify(proposal)
        return proposal

    def get(self, proposal_id: str) -> Proposal:
        with self._lock:
            proposal = self._items.get(proposal_id)
        if proposal is None:
            raise CadApiError(ErrorCode.MISSING_REFERENCE, f"no proposal {proposal_id!r} in this session")
        return proposal

    def list(self) -> list[Proposal]:
        with self._lock:
            return list(self._items.values())

    def begin(self, proposal_id: str, head: str) -> Proposal:
        """Claim a pending proposal for its one execution, or refuse."""
        proposal = self.get(proposal_id)
        with self._lock:
            if proposal.status != PENDING:
                raise CadApiError(ErrorCode.INVALID_INPUT,
                                  f"proposal {proposal_id} is {proposal.status}; it runs at most once")
            if head != proposal.revision:
                proposal.status, proposal.reason = STALE, (
                    f"the model moved from {proposal.revision} to {head} since the proposal was made")
            else:
                proposal.status = CONFIRMING
        if proposal.status == STALE:
            self._notify(proposal)
            raise CadApiError(ErrorCode.STALE_REVISION,
                              f"proposal {proposal_id} is stale: {proposal.reason}; the agent must propose again")
        return proposal

    def expire(self, head: str) -> None:
        """BUG-3007: a pending proposal whose base revision is no longer the head reads stale at once,
        not only when someone tries to confirm it."""
        moved = []
        with self._lock:
            for proposal in self._items.values():
                if proposal.status == PENDING and head and head != proposal.revision:
                    proposal.status, proposal.reason = STALE, (
                        f"the model moved from {proposal.revision} to {head} since the proposal was made")
                    moved.append(proposal)
        for proposal in moved:
            self._notify(proposal)

    def finish(self, proposal: Proposal, result: dict[str, Any], *, committed: bool, decided_by: str) -> None:
        with self._lock:
            proposal.status = COMMITTED if committed else FAILED
            proposal.result, proposal.decided_by = result, decided_by
            proposal.reason = "" if committed else str(result.get("message", ""))
        self._notify(proposal)

    def reject(self, proposal_id: str, *, decided_by: str, reason: str = "") -> Proposal:
        proposal = self.get(proposal_id)
        with self._lock:
            if proposal.status != PENDING:
                raise CadApiError(ErrorCode.INVALID_INPUT, f"proposal {proposal_id} is {proposal.status}")
            proposal.status, proposal.decided_by, proposal.reason = REJECTED, decided_by, reason
        self._notify(proposal)
        return proposal

    def _notify(self, proposal: Proposal) -> None:
        if self.listener is not None:
            try:
                self.listener(proposal)
            except Exception:  # noqa: BLE001 - a panel failure never changes a proposal
                pass


__all__ = ["COMMITTED", "CONFIRMING", "FAILED", "PENDING", "REJECTED", "STALE", "Proposal", "ProposalQueue", "new_proposal_id"]
