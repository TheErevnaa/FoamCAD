# SPDX-License-Identifier: LGPL-2.1-or-later
"""Evidence retention, legal-hold, replication, and deletion eligibility."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Sequence

from .model import Decision, ReleaseDataError, digest_value, identifier, sha256_text, utc_ns, unique


class RetentionError(ReleaseDataError):
    """Retention policy or storage observation is invalid."""


@dataclass(frozen=True)
class RetentionClass:
    class_id: str
    minimum_seconds: int
    minimum_replicas: int
    immutable_required: bool
    deletion_approval_role: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "class_id", identifier(self.class_id))
        if self.minimum_seconds < 60 or self.minimum_replicas < 1 or not self.deletion_approval_role.strip():
            raise RetentionError("retention duration, replicas, and approval role are required")


@dataclass(frozen=True)
class StoredObject:
    object_id: str
    sha256: str
    retention_class: str
    created_ns: int
    immutable_until_ns: int
    replica_ids: tuple[str, ...]
    legal_holds: tuple[str, ...] = ()
    superseded: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "object_id", identifier(self.object_id))
        object.__setattr__(self, "sha256", sha256_text(self.sha256))
        object.__setattr__(self, "retention_class", identifier(self.retention_class))
        if self.created_ns <= 0 or self.immutable_until_ns < self.created_ns:
            raise RetentionError("stored-object time range is invalid")
        object.__setattr__(self, "replica_ids", unique(self.replica_ids, what="storage replicas"))
        object.__setattr__(self, "legal_holds", unique(self.legal_holds, what="legal holds"))


def evaluate(retention_class: RetentionClass, stored: StoredObject, *, now_ns: int | None = None) -> dict:
    now_ns = now_ns or utc_ns()
    failures = []
    if stored.retention_class != retention_class.class_id:
        failures.append("stored object uses another retention class")
    required_until = stored.created_ns + retention_class.minimum_seconds * 1_000_000_000
    if retention_class.immutable_required and stored.immutable_until_ns < required_until:
        failures.append("object immutability expires before retention minimum")
    if len(stored.replica_ids) < retention_class.minimum_replicas:
        failures.append("object has insufficient replicas")
    deletion_eligible = (
        now_ns >= required_until
        and now_ns >= stored.immutable_until_ns
        and not stored.legal_holds
        and stored.superseded
        and not failures
    )
    return {
        "object_id": stored.object_id,
        "failures": failures,
        "legal_holds": list(stored.legal_holds),
        "deletion_eligible": deletion_eligible,
        "decision": (Decision.PASS if not failures else Decision.FAIL).value,
    }


def inventory(classes: Sequence[RetentionClass], objects: Sequence[StoredObject], *, now_ns: int | None = None) -> dict:
    now_ns = now_ns or utc_ns()
    unique((item.class_id for item in classes), what="retention classes")
    unique((item.object_id for item in objects), what="stored objects")
    by_class = {item.class_id: item for item in classes}
    results = []
    failures = []
    for stored in objects:
        retention_class = by_class.get(stored.retention_class)
        if retention_class is None:
            failures.append(f"{stored.object_id}: unknown retention class")
            continue
        result = evaluate(retention_class, stored, now_ns=now_ns)
        results.append(result)
        failures.extend(f"{stored.object_id}: {item}" for item in result["failures"])
    body = {
        "format": "foamcad.retention-inventory",
        "version": 1,
        "classes": [asdict(item) for item in classes],
        "objects": [asdict(item) for item in objects],
        "results": results,
        "failures": failures,
        "decision": (Decision.PASS if classes and not failures else Decision.FAIL).value,
        "created_ns": now_ns,
    }
    return body | {"inventory_sha256": digest_value(body)}
