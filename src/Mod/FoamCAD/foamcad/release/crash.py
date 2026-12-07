# SPDX-License-Identifier: LGPL-2.1-or-later
"""Crash/forced-termination evidence and recovery linkage."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Sequence

from .model import Decision, ReleaseDataError, digest_value, identifier, sha256_text, utc_ns, unique


class CrashError(ReleaseDataError):
    """Crash record or recovery linkage is malformed."""


@dataclass(frozen=True)
class CrashRecord:
    crash_id: str
    candidate_id: str
    process_role: str
    executable_sha256: str
    environment_sha256: str
    exit_code: int
    exception_code: str
    dump_sha256: str
    dump_size: int
    contains_user_geometry: bool
    contains_secrets: bool
    forced_termination: bool
    occurred_ns: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "crash_id", identifier(self.crash_id))
        object.__setattr__(self, "candidate_id", identifier(self.candidate_id))
        if self.process_role not in {"gui", "headless", "worker", "installer", "uninstaller"}:
            raise CrashError("unknown crashed process role")
        for field in ("executable_sha256", "environment_sha256", "dump_sha256"):
            object.__setattr__(self, field, sha256_text(getattr(self, field), field_name=field))
        if not self.exception_code.strip() or self.dump_size < 0 or self.occurred_ns <= 0:
            raise CrashError("crash exception, dump size, and time are required")


@dataclass(frozen=True)
class RecoveryLink:
    recovery_id: str
    crash_id: str
    discovery_sha256: str
    restored_document_sha256: str
    backup_sha256: str
    original_preserved: bool
    structure_valid: bool
    semantic_loss_count: int
    recovered_ns: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "recovery_id", identifier(self.recovery_id))
        object.__setattr__(self, "crash_id", identifier(self.crash_id))
        for field in ("discovery_sha256", "restored_document_sha256", "backup_sha256"):
            object.__setattr__(self, field, sha256_text(getattr(self, field), field_name=field))
        if self.semantic_loss_count < 0 or self.recovered_ns <= 0:
            raise CrashError("recovery semantic loss and time are invalid")


def evaluate(crash: CrashRecord, recovery: RecoveryLink | None, *, allow_geometry_dump: bool = False) -> dict:
    failures = []
    incomplete = []
    if crash.contains_secrets:
        failures.append("crash dump contains secrets")
    if crash.contains_user_geometry and not allow_geometry_dump:
        failures.append("crash dump contains user geometry without approval")
    if crash.forced_termination and recovery is None:
        incomplete.append("forced termination lacks recovery evidence")
    if recovery is not None:
        if recovery.crash_id != crash.crash_id:
            failures.append("recovery links another crash")
        if recovery.recovered_ns < crash.occurred_ns:
            failures.append("recovery predates crash")
        if not recovery.original_preserved:
            failures.append("original document was not preserved")
        if not recovery.structure_valid:
            failures.append("restored document is structurally invalid")
        if recovery.semantic_loss_count:
            failures.append(f"recovery lost {recovery.semantic_loss_count} semantic object(s)")
    decision = Decision.FAIL if failures else (Decision.INCOMPLETE if incomplete else Decision.PASS)
    return {
        "format": "foamcad.crash-recovery",
        "version": 1,
        "crash": asdict(crash),
        "recovery": asdict(recovery) if recovery else None,
        "failures": failures,
        "incomplete": incomplete,
        "decision": decision.value,
        "created_ns": utc_ns(),
    }


def campaign(crashes: Sequence[CrashRecord], recoveries: Sequence[RecoveryLink]) -> dict:
    unique((item.crash_id for item in crashes), what="crash records")
    unique((item.recovery_id for item in recoveries), what="crash recoveries")
    by_crash = {}
    for recovery in recoveries:
        if recovery.crash_id in by_crash:
            raise CrashError(f"multiple recoveries reference {recovery.crash_id}")
        by_crash[recovery.crash_id] = recovery
    results = [evaluate(item, by_crash.get(item.crash_id)) for item in crashes]
    unknown = sorted(set(by_crash) - {item.crash_id for item in crashes})
    failures = [f"recovery references unknown crash: {item}" for item in unknown]
    if any(item["decision"] == "fail" for item in results):
        decision = Decision.FAIL
    elif failures or any(item["decision"] == "incomplete" for item in results) or not crashes:
        decision = Decision.INCOMPLETE
    else:
        decision = Decision.PASS
    body = {
        "format": "foamcad.crash-recovery-campaign",
        "version": 1,
        "results": results,
        "failures": failures,
        "decision": decision.value,
        "created_ns": utc_ns(),
    }
    return body | {"campaign_sha256": digest_value(body)}
