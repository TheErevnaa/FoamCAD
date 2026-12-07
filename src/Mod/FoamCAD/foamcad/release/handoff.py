# SPDX-License-Identifier: LGPL-2.1-or-later
"""Cross-functional release hand-off packets and acknowledgements."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Sequence

from .model import Decision, ReleaseDataError, digest_value, sha256_text, utc_ns, unique


class HandoffError(ReleaseDataError):
    """A release hand-off packet or acknowledgement is invalid."""


REQUIRED_RECIPIENT_ROLES = ("release-operations", "support", "security", "records-management", "product-owner")


@dataclass(frozen=True)
class HandoffArtifact:
    artifact_id: str
    kind: str
    sha256: str
    size: int
    retention_class: str
    confidential: bool

    def __post_init__(self) -> None:
        if not self.artifact_id.strip() or not self.kind.strip() or not self.retention_class.strip() or self.size < 1:
            raise HandoffError("handoff artifact identity, kind, retention, and size are required")
        object.__setattr__(self, "sha256", sha256_text(self.sha256, field_name="handoff artifact sha256"))


@dataclass(frozen=True)
class HandoffPacket:
    packet_id: str
    candidate_id: str
    source_revision: str
    archive_sha256: str
    artifacts: tuple[HandoffArtifact, ...]
    required_recipient_roles: tuple[str, ...]
    issued_by: str
    issued_ns: int

    def __post_init__(self) -> None:
        if not all(item.strip() for item in (self.packet_id, self.candidate_id, self.source_revision, self.issued_by)) or self.issued_ns < 1:
            raise HandoffError("handoff packet, candidate, revision, issuer, and time are required")
        object.__setattr__(self, "archive_sha256", sha256_text(self.archive_sha256, field_name="handoff archive sha256"))
        unique((item.artifact_id for item in self.artifacts), what="handoff artifacts")
        unique(self.required_recipient_roles, what="handoff recipient roles")
        missing = set(REQUIRED_RECIPIENT_ROLES) - set(self.required_recipient_roles)
        if missing:
            raise HandoffError(f"handoff packet lacks mandatory recipient roles: {sorted(missing)}")


@dataclass(frozen=True)
class Acknowledgement:
    acknowledgement_id: str
    packet_id: str
    recipient_role: str
    recipient_id: str
    packet_sha256: str
    accepted: bool
    exceptions: tuple[str, ...]
    signed_record_sha256: str
    acknowledged_ns: int

    def __post_init__(self) -> None:
        if not all(item.strip() for item in (self.acknowledgement_id, self.packet_id, self.recipient_role, self.recipient_id)) or self.acknowledged_ns < 1:
            raise HandoffError("acknowledgement identities, role, recipient, and time are required")
        object.__setattr__(self, "packet_sha256", sha256_text(self.packet_sha256, field_name="acknowledged packet sha256"))
        object.__setattr__(self, "signed_record_sha256", sha256_text(self.signed_record_sha256, field_name="acknowledgement signature record"))
        if self.accepted and self.exceptions:
            raise HandoffError("accepted acknowledgement cannot contain exceptions")
        if not self.accepted and not self.exceptions:
            raise HandoffError("rejected acknowledgement must explain exceptions")


def packet_digest(packet: HandoffPacket) -> str:
    return digest_value(asdict(packet))


def evaluate(packet: HandoffPacket, acknowledgements: Sequence[Acknowledgement]) -> dict:
    unique((item.acknowledgement_id for item in acknowledgements), what="handoff acknowledgements")
    unique((item.recipient_role for item in acknowledgements), what="acknowledgement recipient roles")
    expected = packet_digest(packet)
    failures = []
    by_role = {item.recipient_role: item for item in acknowledgements}
    for role in packet.required_recipient_roles:
        acknowledgement = by_role.get(role)
        if acknowledgement is None:
            failures.append(f"missing acknowledgement: {role}")
            continue
        if acknowledgement.packet_id != packet.packet_id or acknowledgement.packet_sha256 != expected:
            failures.append(f"{role}: packet identity or digest mismatch")
        if acknowledgement.acknowledged_ns < packet.issued_ns:
            failures.append(f"{role}: acknowledgement predates packet")
        if not acknowledgement.accepted:
            failures.append(f"{role}: hand-off rejected")
    body = {"format": "foamcad.handoff-evaluation", "version": 1, "packet": asdict(packet), "packet_sha256": expected, "acknowledgements": [asdict(item) for item in acknowledgements], "failures": failures, "decision": (Decision.PASS if not failures else Decision.INCOMPLETE).value, "created_ns": utc_ns()}
    return body | {"evaluation_sha256": digest_value(body)}
