# SPDX-License-Identifier: LGPL-2.1-or-later
"""Autosave discovery, quarantine, restore, and recovery evidence."""

from __future__ import annotations

import os
import shutil
import time
import uuid
from dataclasses import asdict, dataclass
from enum import Enum
from pathlib import Path
from typing import Iterable, Mapping

from .model import ReleaseDataError, atomic_json, digest_file, digest_value, load_json


class RecoveryError(ReleaseDataError):
    """Recovery input is unsafe or internally inconsistent."""


class CandidateState(str, Enum):
    RECOVERABLE = "recoverable"
    STALE = "stale"
    CORRUPT = "corrupt"
    SUPERSEDED = "superseded"
    RESTORED = "restored"
    QUARANTINED = "quarantined"


@dataclass(frozen=True)
class RecoveryCandidate:
    candidate_id: str
    document_id: str
    autosave_path: str
    metadata_path: str
    autosave_sha256: str
    source_sha256: str
    source_path: str
    created_ns: int
    revision: str
    state: CandidateState
    reason: str

    def to_dict(self) -> dict:
        return asdict(self) | {"state": self.state.value}


@dataclass(frozen=True)
class RestoreReceipt:
    candidate_id: str
    restored_path: str
    restored_sha256: str
    backup_path: str
    created_ns: int
    verified: bool

    def to_dict(self) -> dict:
        return asdict(self)


def _candidate_id(document_id: str, created_ns: int, digest: str) -> str:
    return f"{document_id}-{created_ns}-{digest[:12]}"


def write_autosave(
    source: Path,
    recovery_root: Path,
    *,
    document_id: str,
    revision: str,
    sequence: int,
    created_ns: int | None = None,
) -> RecoveryCandidate:
    if not source.is_file():
        raise RecoveryError(f"autosave source is not a file: {source}")
    if sequence < 1:
        raise RecoveryError("autosave sequence must be positive")
    created_ns = created_ns or time.time_ns()
    folder = recovery_root / document_id
    folder.mkdir(parents=True, exist_ok=True)
    temporary = folder / f".{sequence}.{uuid.uuid4().hex}.tmp"
    destination = folder / f"{sequence:08d}.foamcad"
    shutil.copy2(source, temporary)
    with temporary.open("r+b") as stream:
        os.fsync(stream.fileno())
    os.replace(temporary, destination)
    digest = digest_file(destination)
    metadata_path = destination.with_suffix(".recovery.json")
    metadata = {
        "format": "foamcad.recovery-candidate", "version": 1,
        "document_id": document_id, "source_path": str(source.resolve()),
        "source_sha256": digest_file(source), "autosave_path": destination.name,
        "autosave_sha256": digest, "created_ns": created_ns,
        "revision": revision, "sequence": sequence,
    }
    metadata["metadata_sha256"] = digest_value(metadata)
    atomic_json(metadata_path, metadata)
    return RecoveryCandidate(
        candidate_id=_candidate_id(document_id, created_ns, digest),
        document_id=document_id, autosave_path=str(destination),
        metadata_path=str(metadata_path), autosave_sha256=digest,
        source_sha256=metadata["source_sha256"], source_path=metadata["source_path"],
        created_ns=created_ns, revision=revision, state=CandidateState.RECOVERABLE,
        reason="autosave and metadata are complete and digest-matched",
    )


def inspect_candidate(metadata_path: Path) -> RecoveryCandidate:
    document_id = metadata_path.parent.name
    try:
        value = load_json(metadata_path)
        claimed = value.pop("metadata_sha256")
        if claimed != digest_value(value):
            raise RecoveryError("metadata digest mismatch")
        autosave = metadata_path.parent / value["autosave_path"]
        if not autosave.is_file():
            raise RecoveryError("autosave payload is missing")
        actual = digest_file(autosave)
        if actual != value["autosave_sha256"]:
            raise RecoveryError("autosave payload digest mismatch")
        source = Path(value["source_path"])
        source_digest = digest_file(source) if source.is_file() else ""
        state = CandidateState.RECOVERABLE
        reason = "autosave is newer or source is unavailable"
        if source_digest == actual:
            state, reason = CandidateState.STALE, "source already contains these bytes"
        return RecoveryCandidate(
            candidate_id=_candidate_id(document_id, int(value["created_ns"]), actual),
            document_id=document_id, autosave_path=str(autosave),
            metadata_path=str(metadata_path), autosave_sha256=actual,
            source_sha256=str(value.get("source_sha256", "")),
            source_path=str(source), created_ns=int(value["created_ns"]),
            revision=str(value.get("revision", "unknown")), state=state, reason=reason,
        )
    except Exception as exc:  # noqa: BLE001 - discovery records corrupt metadata
        return RecoveryCandidate(
            candidate_id=f"corrupt-{digest_value(str(metadata_path))[:16]}",
            document_id=document_id, autosave_path="", metadata_path=str(metadata_path),
            autosave_sha256="", source_sha256="", source_path="", created_ns=0,
            revision="unknown", state=CandidateState.CORRUPT, reason=str(exc),
        )


def discover(recovery_root: Path) -> tuple[RecoveryCandidate, ...]:
    if not recovery_root.exists():
        return ()
    candidates = [inspect_candidate(path) for path in recovery_root.rglob("*.recovery.json")]
    by_document: dict[str, list[RecoveryCandidate]] = {}
    for item in candidates:
        by_document.setdefault(item.document_id, []).append(item)
    result = []
    for document_id, items in by_document.items():
        recoverable = [item for item in items if item.state is CandidateState.RECOVERABLE]
        newest = max(recoverable, key=lambda item: item.created_ns, default=None)
        for item in items:
            if item.state is CandidateState.RECOVERABLE and newest and item != newest:
                item = RecoveryCandidate(
                    **{**asdict(item), "state": CandidateState.SUPERSEDED,
                       "reason": f"newer candidate {newest.candidate_id} exists"}
                )
            result.append(item)
    return tuple(sorted(result, key=lambda item: (item.document_id, -item.created_ns)))


def restore(candidate: RecoveryCandidate, destination: Path) -> RestoreReceipt:
    if candidate.state is not CandidateState.RECOVERABLE:
        raise RecoveryError(f"candidate {candidate.candidate_id} is {candidate.state.value}")
    autosave = Path(candidate.autosave_path)
    if not autosave.is_file() or digest_file(autosave) != candidate.autosave_sha256:
        raise RecoveryError("candidate changed after discovery")
    destination.parent.mkdir(parents=True, exist_ok=True)
    backup = ""
    if destination.exists():
        backup_path = destination.with_name(f"{destination.name}.before-recovery.{time.time_ns()}")
        shutil.copy2(destination, backup_path)
        backup = str(backup_path)
    temporary = destination.with_name(f".{destination.name}.{uuid.uuid4().hex}.restore")
    try:
        shutil.copy2(autosave, temporary)
        if digest_file(temporary) != candidate.autosave_sha256:
            raise RecoveryError("restored temporary bytes do not match candidate")
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)
    return RestoreReceipt(
        candidate_id=candidate.candidate_id, restored_path=str(destination),
        restored_sha256=digest_file(destination), backup_path=backup,
        created_ns=time.time_ns(), verified=digest_file(destination) == candidate.autosave_sha256,
    )


def quarantine(candidate: RecoveryCandidate, quarantine_root: Path) -> Path:
    quarantine_root.mkdir(parents=True, exist_ok=True)
    folder = quarantine_root / candidate.candidate_id
    if folder.exists():
        raise RecoveryError(f"quarantine destination exists: {folder}")
    folder.mkdir()
    for raw in (candidate.autosave_path, candidate.metadata_path):
        if raw and Path(raw).is_file():
            shutil.move(raw, folder / Path(raw).name)
    atomic_json(folder / "quarantine.json", {
        "format": "foamcad.recovery-quarantine", "version": 1,
        "candidate": candidate.to_dict(), "quarantined_ns": time.time_ns(),
    })
    return folder


def retention_plan(
    candidates: Iterable[RecoveryCandidate], *, keep_per_document: int = 5
) -> tuple[str, ...]:
    if keep_per_document < 1:
        raise RecoveryError("keep_per_document must be positive")
    grouped: dict[str, list[RecoveryCandidate]] = {}
    for item in candidates:
        grouped.setdefault(item.document_id, []).append(item)
    discard = []
    for items in grouped.values():
        eligible = sorted(
            (item for item in items if item.state in {CandidateState.STALE, CandidateState.SUPERSEDED}),
            key=lambda item: item.created_ns, reverse=True,
        )
        discard.extend(item.candidate_id for item in eligible[keep_per_document:])
    return tuple(sorted(discard))
