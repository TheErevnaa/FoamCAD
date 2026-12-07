# SPDX-License-Identifier: LGPL-2.1-or-later
"""Append-only finding lifecycle and release burn-down metrics."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum
from typing import Mapping, Sequence

from .model import ReleaseDataError, Severity, digest_value, identifier, sha256_text, utc_ns, unique


class FindingLedgerError(ReleaseDataError):
    """Finding history contains an invalid or unverifiable transition."""


class FindingState(str, Enum):
    OPEN = "open"
    INVESTIGATING = "investigating"
    REMEDIATED = "remediated"
    VERIFIED = "verified"
    CLOSED = "closed"
    WAIVED = "waived"


ALLOWED_TRANSITIONS = {
    FindingState.OPEN: {FindingState.INVESTIGATING, FindingState.REMEDIATED, FindingState.WAIVED},
    FindingState.INVESTIGATING: {FindingState.REMEDIATED, FindingState.WAIVED},
    FindingState.REMEDIATED: {FindingState.INVESTIGATING, FindingState.VERIFIED},
    FindingState.VERIFIED: {FindingState.REMEDIATED, FindingState.CLOSED},
    FindingState.CLOSED: {FindingState.OPEN},
    FindingState.WAIVED: {FindingState.OPEN},
}


@dataclass(frozen=True)
class FindingDefinition:
    finding_id: str
    title: str
    severity: Severity
    requirement_id: str
    blocking: bool
    opened_ns: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "finding_id", identifier(self.finding_id))
        object.__setattr__(self, "requirement_id", identifier(self.requirement_id))
        if not self.title.strip():
            raise FindingLedgerError("finding title must not be empty")
        if self.opened_ns <= 0:
            raise FindingLedgerError("finding open time must be positive")


@dataclass(frozen=True)
class FindingTransition:
    finding_id: str
    sequence: int
    from_state: FindingState
    to_state: FindingState
    actor: str
    occurred_ns: int
    note: str
    evidence_sha256: str = ""
    expires_ns: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "finding_id", identifier(self.finding_id))
        if self.sequence < 1:
            raise FindingLedgerError("transition sequence must be positive")
        if not self.actor.strip() or not self.note.strip():
            raise FindingLedgerError("transition actor and note are required")
        if self.occurred_ns <= 0:
            raise FindingLedgerError("transition time must be positive")
        if self.evidence_sha256:
            object.__setattr__(self, "evidence_sha256", sha256_text(self.evidence_sha256))
        if self.to_state in {FindingState.VERIFIED, FindingState.CLOSED} and not self.evidence_sha256:
            raise FindingLedgerError("verified and closed transitions require evidence")
        if self.to_state is FindingState.WAIVED and self.expires_ns <= self.occurred_ns:
            raise FindingLedgerError("waiver needs a future expiry")
        if self.to_state is not FindingState.WAIVED and self.expires_ns:
            raise FindingLedgerError("only a waiver may carry expiry")

    def to_dict(self) -> dict:
        return asdict(self) | {
            "from_state": self.from_state.value,
            "to_state": self.to_state.value,
        }


@dataclass(frozen=True)
class FindingStatus:
    definition: FindingDefinition
    state: FindingState
    transitions: tuple[FindingTransition, ...]
    effective_blocking: bool
    stale_waiver: bool

    def to_dict(self) -> dict:
        return {
            "definition": asdict(self.definition) | {"severity": self.definition.severity.value},
            "state": self.state.value,
            "transitions": [item.to_dict() for item in self.transitions],
            "effective_blocking": self.effective_blocking,
            "stale_waiver": self.stale_waiver,
        }


def evaluate(
    definitions: Sequence[FindingDefinition],
    transitions: Sequence[FindingTransition],
    *,
    now_ns: int | None = None,
) -> tuple[FindingStatus, ...]:
    now_ns = now_ns or utc_ns()
    unique((item.finding_id for item in definitions), what="finding definitions")
    known = {item.finding_id: item for item in definitions}
    grouped: dict[str, list[FindingTransition]] = {item: [] for item in known}
    for transition in transitions:
        if transition.finding_id not in known:
            raise FindingLedgerError(f"transition references unknown finding {transition.finding_id}")
        grouped[transition.finding_id].append(transition)
    result = []
    for finding_id in sorted(known):
        definition = known[finding_id]
        history = sorted(grouped[finding_id], key=lambda item: item.sequence)
        state = FindingState.OPEN
        previous_time = definition.opened_ns
        for expected, transition in enumerate(history, 1):
            if transition.sequence != expected:
                raise FindingLedgerError(f"{finding_id}: transition sequence has a gap")
            if transition.from_state is not state:
                raise FindingLedgerError(f"{finding_id}: expected from_state {state.value}")
            if transition.to_state not in ALLOWED_TRANSITIONS[state]:
                raise FindingLedgerError(
                    f"{finding_id}: transition {state.value} -> {transition.to_state.value} is forbidden"
                )
            if transition.occurred_ns < previous_time:
                raise FindingLedgerError(f"{finding_id}: transition time moved backwards")
            state = transition.to_state
            previous_time = transition.occurred_ns
        stale = bool(history and state is FindingState.WAIVED and history[-1].expires_ns < now_ns)
        effectively_open = state not in {FindingState.CLOSED, FindingState.WAIVED} or stale
        result.append(FindingStatus(
            definition,
            state,
            tuple(history),
            definition.blocking and effectively_open,
            stale,
        ))
    return tuple(result)


def report(
    definitions: Sequence[FindingDefinition],
    transitions: Sequence[FindingTransition],
    *,
    now_ns: int | None = None,
) -> dict:
    statuses = evaluate(definitions, transitions, now_ns=now_ns)
    by_state = {state.value: sum(item.state is state for item in statuses) for state in FindingState}
    by_severity = {
        severity.value: sum(item.definition.severity is severity for item in statuses)
        for severity in Severity
    }
    body = {
        "format": "foamcad.findings-ledger",
        "version": 1,
        "findings": [item.to_dict() for item in statuses],
        "summary": {
            "total": len(statuses),
            "blocking": sum(item.effective_blocking for item in statuses),
            "stale_waivers": sum(item.stale_waiver for item in statuses),
            "by_state": by_state,
            "by_severity": by_severity,
        },
        "created_ns": now_ns or utc_ns(),
    }
    return body | {"ledger_sha256": digest_value(body)}


def delta(previous: Mapping, current: Mapping) -> dict:
    old = {item["definition"]["finding_id"]: item for item in previous.get("findings", [])}
    new = {item["definition"]["finding_id"]: item for item in current.get("findings", [])}
    opened = sorted(set(new) - set(old))
    removed = sorted(set(old) - set(new))
    changed = sorted(
        finding_id
        for finding_id in set(old) & set(new)
        if old[finding_id].get("state") != new[finding_id].get("state")
        or old[finding_id].get("effective_blocking") != new[finding_id].get("effective_blocking")
    )
    return {
        "opened": opened,
        "removed_without_history": removed,
        "changed": changed,
        "blocking_before": previous.get("summary", {}).get("blocking", 0),
        "blocking_after": current.get("summary", {}).get("blocking", 0),
    }
