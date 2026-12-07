# SPDX-License-Identifier: LGPL-2.1-or-later
"""Offline trust-root, Authenticode, and RFC3161 observation evaluation."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Sequence

from .model import Decision, ReleaseDataError, digest_value, sha256_text, utc_ns, unique


class TrustError(ReleaseDataError):
    """Trust policy or signature observation is malformed."""


@dataclass(frozen=True)
class TrustRoot:
    subject: str
    thumbprint_sha256: str
    purpose: str
    not_before_ns: int
    not_after_ns: int

    def __post_init__(self) -> None:
        if not self.subject.strip() or not self.purpose.strip():
            raise TrustError("trust root subject and purpose are required")
        object.__setattr__(self, "thumbprint_sha256", sha256_text(self.thumbprint_sha256))
        if self.not_before_ns <= 0 or self.not_after_ns <= self.not_before_ns:
            raise TrustError("trust root validity range is invalid")


@dataclass(frozen=True)
class SignatureObservation:
    artifact_path: str
    artifact_sha256: str
    signature_valid: bool
    signer_subject: str
    signer_thumbprint_sha256: str
    digest_algorithm: str
    chain_root_thumbprint_sha256: str
    signing_time_ns: int
    timestamp_valid: bool
    timestamp_subject: str
    timestamp_root_thumbprint_sha256: str
    timestamp_time_ns: int
    revocation_state: str
    offline_verified: bool

    def __post_init__(self) -> None:
        for field in ("artifact_sha256", "signer_thumbprint_sha256", "chain_root_thumbprint_sha256", "timestamp_root_thumbprint_sha256"):
            object.__setattr__(self, field, sha256_text(getattr(self, field), field_name=field))
        if self.digest_algorithm.lower() != "sha256":
            raise TrustError("only SHA-256 signatures are accepted")
        if self.revocation_state not in {"good", "revoked", "unknown", "offline-cache-miss"}:
            raise TrustError("unknown revocation state")
        if self.signing_time_ns <= 0 or self.timestamp_time_ns <= 0:
            raise TrustError("signature times must be positive")


@dataclass(frozen=True)
class TrustPolicy:
    code_signing_roots: tuple[TrustRoot, ...]
    timestamp_roots: tuple[TrustRoot, ...]
    allowed_signers: tuple[str, ...]
    require_timestamp: bool = True
    require_offline_verification: bool = True
    require_revocation_good: bool = True

    def __post_init__(self) -> None:
        unique((item.thumbprint_sha256 for item in self.code_signing_roots), what="code-signing roots")
        unique((item.thumbprint_sha256 for item in self.timestamp_roots), what="timestamp roots")
        if not self.code_signing_roots or not self.timestamp_roots or not self.allowed_signers:
            raise TrustError("trust policy needs roots and allowed signers")


def evaluate(policy: TrustPolicy, observation: SignatureObservation) -> dict:
    failures = []
    code_roots = {item.thumbprint_sha256: item for item in policy.code_signing_roots}
    time_roots = {item.thumbprint_sha256: item for item in policy.timestamp_roots}
    if not observation.signature_valid:
        failures.append("Authenticode signature is invalid")
    if observation.signer_thumbprint_sha256 not in policy.allowed_signers:
        failures.append("signer is not allowlisted")
    root = code_roots.get(observation.chain_root_thumbprint_sha256)
    if root is None:
        failures.append("code-signing chain root is untrusted")
    elif not (root.not_before_ns <= observation.signing_time_ns <= root.not_after_ns):
        failures.append("code-signing root was not valid at signing time")
    if policy.require_timestamp:
        if not observation.timestamp_valid:
            failures.append("RFC3161 timestamp is invalid")
        time_root = time_roots.get(observation.timestamp_root_thumbprint_sha256)
        if time_root is None:
            failures.append("timestamp chain root is untrusted")
        elif not (time_root.not_before_ns <= observation.timestamp_time_ns <= time_root.not_after_ns):
            failures.append("timestamp root was not valid at timestamp time")
        if observation.timestamp_time_ns < observation.signing_time_ns:
            failures.append("timestamp predates signing")
    if policy.require_revocation_good and observation.revocation_state != "good":
        failures.append(f"revocation state is {observation.revocation_state}")
    if policy.require_offline_verification and not observation.offline_verified:
        failures.append("signature was not verified offline")
    return {
        "artifact_path": observation.artifact_path,
        "artifact_sha256": observation.artifact_sha256,
        "failures": failures,
        "decision": (Decision.PASS if not failures else Decision.FAIL).value,
    }


def evaluate_bundle(policy: TrustPolicy, observations: Sequence[SignatureObservation], expected: Sequence[str]) -> dict:
    unique((item.artifact_sha256 for item in observations), what="signature observations")
    expected_set = {sha256_text(item) for item in expected}
    supplied = {item.artifact_sha256 for item in observations}
    failures = []
    for missing in sorted(expected_set - supplied):
        failures.append(f"signable artifact lacks observation: {missing}")
    for extra in sorted(supplied - expected_set):
        failures.append(f"signature observation is unexpected: {extra}")
    results = [evaluate(policy, item) for item in observations]
    failures.extend(
        f"{result['artifact_path']}: {failure}"
        for result in results
        for failure in result["failures"]
    )
    body = {
        "format": "foamcad.trust-evaluation",
        "version": 1,
        "policy": asdict(policy),
        "observations": [asdict(item) for item in observations],
        "results": results,
        "failures": failures,
        "decision": (Decision.PASS if expected_set and not failures else Decision.INCOMPLETE).value,
        "created_ns": utc_ns(),
    }
    return body | {"evaluation_sha256": digest_value(body)}
