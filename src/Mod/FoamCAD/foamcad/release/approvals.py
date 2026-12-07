# SPDX-License-Identifier: LGPL-2.1-or-later
"""Independent approval ledger with subject binding and separation of duties."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Mapping, Sequence

from .model import Approval, Decision, ReleaseDataError, digest_value, identifier, utc_ns


class ApprovalError(ReleaseDataError):
    """Approval policy or record violates authority rules."""


@dataclass(frozen=True)
class AuthorityPolicy:
    authority: str
    minimum_approvers: int
    allowed_identities: tuple[str, ...]
    forbidden_roles: tuple[str, ...] = ()
    expires_after_seconds: int = 30 * 24 * 60 * 60

    def __post_init__(self) -> None:
        object.__setattr__(self, "authority", identifier(self.authority))
        if self.minimum_approvers < 1 or not self.allowed_identities:
            raise ApprovalError("authority needs at least one permitted approver")
        if self.expires_after_seconds < 60:
            raise ApprovalError("approval expiry must be at least one minute")

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class ApproverIdentity:
    identity: str
    roles: tuple[str, ...]


def evaluate(
    subject_sha256: str,
    policies: Sequence[AuthorityPolicy],
    approvals: Sequence[Approval],
    identities: Mapping[str, ApproverIdentity],
    *,
    now_ns: int | None = None,
) -> dict:
    now_ns = now_ns or utc_ns()
    failures = []
    results = []
    used_approvers: dict[str, set[str]] = {}
    for policy in policies:
        valid = []
        for approval in approvals:
            if approval.authority != policy.authority:
                continue
            reason = ""
            identity = identities.get(approval.approver)
            if approval.subject_sha256 != subject_sha256:
                reason = "approval binds another subject"
            elif approval.decision is not Decision.PASS:
                reason = "approval decision is not pass"
            elif approval.approver not in policy.allowed_identities:
                reason = "approver is not authorized"
            elif identity is None:
                reason = "approver identity record is missing"
            elif set(identity.roles) & set(policy.forbidden_roles):
                reason = "approver has a forbidden conflicting role"
            elif now_ns - approval.approved_ns > policy.expires_after_seconds * 1_000_000_000:
                reason = "approval expired"
            if reason:
                failures.append(f"{policy.authority}/{approval.approver}: {reason}")
            else:
                valid.append(approval.approver)
        unique_valid = sorted(set(valid))
        if len(unique_valid) < policy.minimum_approvers:
            failures.append(f"{policy.authority}: needs {policy.minimum_approvers}, has {len(unique_valid)}")
        used_approvers[policy.authority] = set(unique_valid)
        results.append({
            "authority": policy.authority, "required": policy.minimum_approvers,
            "valid_approvers": unique_valid, "met": len(unique_valid) >= policy.minimum_approvers,
        })
    # No single identity may be the sole authority for every independent role.
    if len(policies) > 1:
        common = set.intersection(*(used_approvers[item.authority] for item in policies)) if policies else set()
        if common and all(len(used_approvers[item.authority]) == 1 for item in policies):
            failures.append(f"separation of duties violated by {sorted(common)}")
    return {
        "format": "foamcad.approval-ledger", "version": 1,
        "subject_sha256": subject_sha256, "policies": [item.to_dict() for item in policies],
        "results": results, "failures": failures,
        "decision": (Decision.PASS if not failures and policies else Decision.INCOMPLETE).value,
        "created_ns": now_ns,
    }


def hardened_authorities() -> tuple[AuthorityPolicy, ...]:
    roles = ("architect", "qa", "release", "security", "licensing", "product")
    return tuple(AuthorityPolicy(role, 1, (f"{role}-authority",), forbidden_roles=("implementer",)) for role in roles)
