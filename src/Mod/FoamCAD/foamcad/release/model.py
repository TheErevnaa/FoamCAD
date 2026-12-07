# SPDX-License-Identifier: LGPL-2.1-or-later
"""Shared immutable release-domain types and canonical serialization.

Release evidence is a security boundary.  The types in this module therefore
avoid permissive coercion: unknown enum values, malformed digests, duplicate
identifiers, non-finite numbers, and relative-path escapes are errors rather
than warnings.  A qualification tool must fail closed when it cannot
understand its input.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import tempfile
import time
from dataclasses import asdict, dataclass, field, is_dataclass
from enum import Enum
from pathlib import Path, PurePosixPath
from typing import Any, Iterable, Mapping


class ReleaseDataError(ValueError):
    """Release data is malformed, ambiguous, or unsafe."""


class GateStatus(str, Enum):
    OPEN = "open"
    BLOCKED = "blocked"
    PARTIAL = "partial"
    MET_LOCAL = "met_local"
    MET = "met"
    WAIVED = "waived"


class Severity(str, Enum):
    INFO = "info"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"

    @property
    def rank(self) -> int:
        return list(Severity).index(self)


class Decision(str, Enum):
    PASS = "pass"
    FAIL = "fail"
    BLOCKED = "blocked"
    INCOMPLETE = "incomplete"


_DIGEST = re.compile(r"^[0-9a-f]{64}$")
_IDENTIFIER = re.compile(r"^[A-Za-z][A-Za-z0-9_.:/-]{0,127}$")
_REVISION = re.compile(r"^[0-9a-f]{7,64}$|^unknown$")


def identifier(value: object, *, field_name: str = "identifier") -> str:
    text = str(value)
    if not _IDENTIFIER.fullmatch(text):
        raise ReleaseDataError(
            f"{field_name} must match {_IDENTIFIER.pattern!r}, got {text!r}"
        )
    return text


def sha256_text(value: object, *, field_name: str = "sha256") -> str:
    text = str(value)
    if not _DIGEST.fullmatch(text):
        raise ReleaseDataError(f"{field_name} must be 64 lowercase hexadecimal characters")
    return text


def revision_text(value: object) -> str:
    text = str(value).lower()
    if not _REVISION.fullmatch(text):
        raise ReleaseDataError(f"invalid source revision {text!r}")
    return text


def relative_path(value: object, *, field_name: str = "path") -> str:
    text = str(value).replace("\\", "/")
    raw_parts = text.split("/")
    if any(part in {"", ".", ".."} for part in raw_parts):
        raise ReleaseDataError(f"{field_name} contains an unsafe segment: {text!r}")
    candidate = PurePosixPath(text)
    if candidate.is_absolute() or not candidate.parts:
        raise ReleaseDataError(f"{field_name} must be a non-empty relative path")
    if ":" in candidate.parts[0]:
        raise ReleaseDataError(f"{field_name} must not contain a drive prefix")
    return candidate.as_posix()


def utc_ns() -> int:
    return time.time_ns()


def _plain(value: Any) -> Any:
    if is_dataclass(value):
        return _plain(asdict(value))
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Path):
        return value.as_posix()
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    if isinstance(value, set):
        return sorted((_plain(item) for item in value), key=repr)
    if isinstance(value, float) and not math.isfinite(value):
        raise ReleaseDataError("canonical release JSON cannot contain NaN or infinity")
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    raise ReleaseDataError(f"value of type {type(value).__name__} is not release-serializable")


def canonical_bytes(value: Any) -> bytes:
    return json.dumps(
        _plain(value),
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def digest_value(value: Any) -> str:
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


def digest_file(path: Path, *, block_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(block_size), b""):
            digest.update(block)
    return digest.hexdigest()


def load_json(path: Path) -> Any:
    try:
        with path.open("r", encoding="utf-8") as stream:
            return json.load(stream)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ReleaseDataError(f"cannot read release JSON {path}: {exc}") from exc


def atomic_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(
        _plain(value), ensure_ascii=False, allow_nan=False, indent=2, sort_keys=True
    ) + "\n"
    handle, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent)
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def unique(values: Iterable[str], *, what: str) -> tuple[str, ...]:
    result = tuple(values)
    duplicates = sorted({item for item in result if result.count(item) > 1})
    if duplicates:
        raise ReleaseDataError(f"duplicate {what}: {duplicates}")
    return result


@dataclass(frozen=True)
class Provenance:
    source_revision: str
    dirty: bool
    profile: str
    platform: str
    matrix_sha256: str
    corpus_sha256: str
    build_sha256: str = ""
    created_ns: int = field(default_factory=utc_ns)

    def __post_init__(self) -> None:
        object.__setattr__(self, "source_revision", revision_text(self.source_revision))
        object.__setattr__(self, "profile", identifier(self.profile, field_name="profile"))
        if not self.platform.strip():
            raise ReleaseDataError("platform must not be empty")
        for name in ("matrix_sha256", "corpus_sha256"):
            object.__setattr__(self, name, sha256_text(getattr(self, name), field_name=name))
        if self.build_sha256:
            object.__setattr__(
                self, "build_sha256", sha256_text(self.build_sha256, field_name="build_sha256")
            )
        if self.created_ns <= 0:
            raise ReleaseDataError("created_ns must be positive")

    @property
    def promotable(self) -> bool:
        return not self.dirty and self.source_revision != "unknown" and bool(self.build_sha256)

    @property
    def identity(self) -> str:
        stable = asdict(self)
        stable.pop("created_ns", None)
        return digest_value(stable)

    def to_dict(self) -> dict:
        return asdict(self) | {"promotable": self.promotable, "identity": self.identity}

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "Provenance":
        allowed = {item.name for item in cls.__dataclass_fields__.values()}
        unknown = set(value) - allowed - {"promotable", "identity"}
        if unknown:
            raise ReleaseDataError(f"unknown provenance fields: {sorted(unknown)}")
        return cls(**{key: value[key] for key in allowed if key in value})


@dataclass(frozen=True)
class EvidenceRef:
    evidence_id: str
    path: str
    sha256: str
    format: str
    version: int
    provenance_identity: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "evidence_id", identifier(self.evidence_id))
        object.__setattr__(self, "path", relative_path(self.path))
        object.__setattr__(self, "sha256", sha256_text(self.sha256))
        object.__setattr__(self, "format", identifier(self.format, field_name="format"))
        if self.version < 1:
            raise ReleaseDataError("evidence version must be >= 1")
        if self.provenance_identity:
            object.__setattr__(
                self,
                "provenance_identity",
                sha256_text(self.provenance_identity, field_name="provenance_identity"),
            )

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class Finding:
    finding_id: str
    severity: Severity
    title: str
    detail: str
    requirement_id: str = ""
    evidence: tuple[str, ...] = ()
    waiver: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "finding_id", identifier(self.finding_id))
        if self.requirement_id:
            object.__setattr__(
                self, "requirement_id", identifier(self.requirement_id, field_name="requirement_id")
            )
        if not self.title.strip() or not self.detail.strip():
            raise ReleaseDataError("finding title and detail must not be empty")
        object.__setattr__(self, "evidence", unique(self.evidence, what="finding evidence IDs"))

    @property
    def blocking(self) -> bool:
        return self.severity.rank >= Severity.HIGH.rank and not self.waiver

    def to_dict(self) -> dict:
        return asdict(self) | {"severity": self.severity.value, "blocking": self.blocking}


@dataclass(frozen=True)
class Requirement:
    requirement_id: str
    title: str
    gate: str
    required_evidence: tuple[str, ...] = ()
    authorities: tuple[str, ...] = ()
    external: bool = False
    waivable: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "requirement_id", identifier(self.requirement_id))
        object.__setattr__(self, "gate", identifier(self.gate, field_name="gate"))
        if not self.title.strip():
            raise ReleaseDataError("requirement title must not be empty")
        object.__setattr__(
            self, "required_evidence", unique(self.required_evidence, what="required evidence formats")
        )
        object.__setattr__(self, "authorities", unique(self.authorities, what="authorities"))

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class Approval:
    authority: str
    subject_sha256: str
    decision: Decision
    approver: str
    approved_ns: int
    note: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "authority", identifier(self.authority))
        object.__setattr__(self, "subject_sha256", sha256_text(self.subject_sha256))
        if not self.approver.strip():
            raise ReleaseDataError("approver must not be empty")
        if self.approved_ns <= 0:
            raise ReleaseDataError("approved_ns must be positive")

    def to_dict(self) -> dict:
        return asdict(self) | {"decision": self.decision.value}


def decision_from_findings(
    findings: Iterable[Finding], *, complete: bool, externally_blocked: bool = False
) -> Decision:
    items = tuple(findings)
    if any(item.blocking for item in items):
        return Decision.FAIL
    if externally_blocked:
        return Decision.BLOCKED
    if not complete:
        return Decision.INCOMPLETE
    return Decision.PASS
