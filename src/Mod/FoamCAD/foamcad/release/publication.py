# SPDX-License-Identifier: LGPL-2.1-or-later
"""Immutable publication request and receipt verification."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Mapping, Sequence

from .model import Decision, ReleaseDataError, digest_value, identifier, sha256_text, utc_ns, unique


class PublicationError(ReleaseDataError):
    """Publication request or receipt is invalid."""


@dataclass(frozen=True)
class PublicationArtifact:
    name: str
    sha256: str
    size: int
    media_type: str
    signature_sha256: str = ""

    def __post_init__(self) -> None:
        if not self.name.strip() or not self.media_type.strip():
            raise PublicationError("publication artifact name and media type are required")
        object.__setattr__(self, "sha256", sha256_text(self.sha256))
        if self.signature_sha256:
            object.__setattr__(self, "signature_sha256", sha256_text(self.signature_sha256))
        if self.size < 0:
            raise PublicationError("publication artifact size cannot be negative")


@dataclass(frozen=True)
class PublicationRequest:
    request_id: str
    candidate_id: str
    channel: str
    repository_id: str
    artifacts: tuple[PublicationArtifact, ...]
    retention_class: str
    immutable: bool
    created_ns: int

    def __post_init__(self) -> None:
        for field in ("request_id", "candidate_id", "repository_id"):
            object.__setattr__(self, field, identifier(getattr(self, field)))
        if self.channel not in {"internal", "release-candidate", "stable"}:
            raise PublicationError("unknown publication channel")
        if self.retention_class not in {"temporary", "candidate", "release", "audit"}:
            raise PublicationError("unknown publication retention class")
        unique((item.name.casefold() for item in self.artifacts), what="publication artifact names")
        unique((item.sha256 for item in self.artifacts), what="publication artifact digests")
        if not self.artifacts or self.created_ns <= 0:
            raise PublicationError("publication request needs artifacts and creation time")
        if self.channel in {"release-candidate", "stable"} and not self.immutable:
            raise PublicationError("candidate and stable publications must be immutable")

    @property
    def request_sha256(self) -> str:
        return digest_value(asdict(self))


@dataclass(frozen=True)
class PublicationObject:
    name: str
    source_sha256: str
    stored_sha256: str
    size: int
    object_id: str
    version_id: str
    immutable: bool

    def __post_init__(self) -> None:
        object.__setattr__(self, "source_sha256", sha256_text(self.source_sha256))
        object.__setattr__(self, "stored_sha256", sha256_text(self.stored_sha256))
        if self.size < 0 or not self.object_id.strip() or not self.version_id.strip():
            raise PublicationError("publication object metadata is incomplete")


@dataclass(frozen=True)
class PublicationReceipt:
    receipt_id: str
    request_sha256: str
    repository_id: str
    channel: str
    objects: tuple[PublicationObject, ...]
    published_ns: int
    operator_id: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "receipt_id", identifier(self.receipt_id))
        object.__setattr__(self, "request_sha256", sha256_text(self.request_sha256))
        object.__setattr__(self, "repository_id", identifier(self.repository_id))
        object.__setattr__(self, "operator_id", identifier(self.operator_id))
        unique((item.name.casefold() for item in self.objects), what="published object names")
        if self.published_ns <= 0:
            raise PublicationError("publication receipt time must be positive")


def evaluate(request: PublicationRequest, receipt: PublicationReceipt) -> dict:
    failures = []
    if receipt.request_sha256 != request.request_sha256:
        failures.append("publication request digest mismatch")
    if receipt.repository_id != request.repository_id:
        failures.append("publication repository mismatch")
    if receipt.channel != request.channel:
        failures.append("publication channel mismatch")
    if receipt.published_ns < request.created_ns:
        failures.append("publication receipt predates request")
    expected = {item.name.casefold(): item for item in request.artifacts}
    actual = {item.name.casefold(): item for item in receipt.objects}
    for missing in sorted(set(expected) - set(actual)):
        failures.append(f"publication artifact missing: {missing}")
    for extra in sorted(set(actual) - set(expected)):
        failures.append(f"unexpected publication artifact: {extra}")
    for name in sorted(set(expected) & set(actual)):
        source = expected[name]
        stored = actual[name]
        if source.sha256 != stored.source_sha256 or stored.source_sha256 != stored.stored_sha256:
            failures.append(f"published bytes changed: {source.name}")
        if source.size != stored.size:
            failures.append(f"published size changed: {source.name}")
        if request.immutable and not stored.immutable:
            failures.append(f"published object is mutable: {source.name}")
    body = {
        "format": "foamcad.publication-evaluation",
        "version": 1,
        "request": asdict(request) | {"request_sha256": request.request_sha256},
        "receipt": asdict(receipt),
        "failures": failures,
        "decision": (Decision.PASS if not failures else Decision.FAIL).value,
        "created_ns": utc_ns(),
    }
    return body | {"evaluation_sha256": digest_value(body)}
