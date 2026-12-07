# SPDX-License-Identifier: LGPL-2.1-or-later
"""Hash-chained release publication log and independently witnessed checkpoints."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Sequence

from .model import Decision, ReleaseDataError, digest_value, sha256_text, utc_ns, unique


class TransparencyError(ReleaseDataError):
    """A transparency log entry or checkpoint is inconsistent."""


GENESIS = "0" * 64


@dataclass(frozen=True)
class LogEntry:
    sequence: int
    candidate_id: str
    artifact_name: str
    artifact_sha256: str
    artifact_size: int
    publication_receipt_sha256: str
    previous_entry_sha256: str
    published_ns: int

    def __post_init__(self) -> None:
        if self.sequence < 0 or self.artifact_size < 1 or self.published_ns < 1:
            raise TransparencyError("log sequence, artifact size, and publication time are invalid")
        if not self.candidate_id.strip() or not self.artifact_name.strip():
            raise TransparencyError("candidate and artifact names are required")
        for field in ("artifact_sha256", "publication_receipt_sha256", "previous_entry_sha256"):
            object.__setattr__(self, field, sha256_text(getattr(self, field), field_name=field))

    @property
    def entry_sha256(self) -> str:
        return digest_value(asdict(self))

    def to_dict(self) -> dict:
        return asdict(self) | {"entry_sha256": self.entry_sha256}


@dataclass(frozen=True)
class Witness:
    witness_id: str
    organization: str
    checkpoint_sha256: str
    signature_sha256: str
    witnessed_ns: int

    def __post_init__(self) -> None:
        if not self.witness_id.strip() or not self.organization.strip() or self.witnessed_ns < 1:
            raise TransparencyError("witness identity, organization, and time are required")
        object.__setattr__(self, "checkpoint_sha256", sha256_text(self.checkpoint_sha256, field_name="checkpoint sha256"))
        object.__setattr__(self, "signature_sha256", sha256_text(self.signature_sha256, field_name="witness signature sha256"))


def append(entries: Sequence[LogEntry], *, candidate_id: str, artifact_name: str, artifact_sha256: str, artifact_size: int, publication_receipt_sha256: str, published_ns: int | None = None) -> LogEntry:
    failures = verify_chain(entries)
    if failures:
        raise TransparencyError("cannot append to invalid log: " + "; ".join(failures))
    return LogEntry(
        sequence=len(entries), candidate_id=candidate_id, artifact_name=artifact_name,
        artifact_sha256=artifact_sha256, artifact_size=artifact_size,
        publication_receipt_sha256=publication_receipt_sha256,
        previous_entry_sha256=entries[-1].entry_sha256 if entries else GENESIS,
        published_ns=published_ns or utc_ns(),
    )


def verify_chain(entries: Sequence[LogEntry]) -> tuple[str, ...]:
    failures = []
    seen_artifacts = set()
    previous = GENESIS
    last_time = 0
    for expected, entry in enumerate(entries):
        if entry.sequence != expected:
            failures.append(f"sequence {expected}: found {entry.sequence}")
        if entry.previous_entry_sha256 != previous:
            failures.append(f"sequence {expected}: previous-entry digest mismatch")
        artifact_key = (entry.candidate_id, entry.artifact_name.casefold())
        if artifact_key in seen_artifacts:
            failures.append(f"sequence {expected}: candidate artifact published twice")
        seen_artifacts.add(artifact_key)
        if entry.published_ns < last_time:
            failures.append(f"sequence {expected}: publication time moved backwards")
        previous = entry.entry_sha256
        last_time = entry.published_ns
    return tuple(failures)


def checkpoint(entries: Sequence[LogEntry]) -> dict:
    failures = verify_chain(entries)
    if failures:
        raise TransparencyError("invalid log chain: " + "; ".join(failures))
    body = {"format": "foamcad.transparency-checkpoint", "version": 1, "tree_size": len(entries), "head_sha256": entries[-1].entry_sha256 if entries else GENESIS, "entries_sha256": digest_value([item.to_dict() for item in entries]), "created_ns": utc_ns()}
    return body | {"checkpoint_sha256": digest_value(body)}


def evaluate_witnesses(checkpoint_record: dict, witnesses: Sequence[Witness], *, minimum_organizations: int = 2) -> dict:
    unique((item.witness_id for item in witnesses), what="transparency witnesses")
    expected = checkpoint_record.get("checkpoint_sha256")
    failures = []
    for witness in witnesses:
        if witness.checkpoint_sha256 != expected:
            failures.append(f"{witness.witness_id}: checkpoint digest mismatch")
        if witness.witnessed_ns < checkpoint_record.get("created_ns", 0):
            failures.append(f"{witness.witness_id}: witness predates checkpoint")
    organizations = {item.organization.casefold() for item in witnesses}
    if len(organizations) < minimum_organizations:
        failures.append(f"only {len(organizations)} independent witness organizations")
    body = {"format": "foamcad.transparency-witness-evaluation", "version": 1, "checkpoint": checkpoint_record, "witnesses": [asdict(item) for item in witnesses], "failures": failures, "decision": (Decision.PASS if not failures else Decision.FAIL).value, "created_ns": utc_ns()}
    return body | {"evaluation_sha256": digest_value(body)}
