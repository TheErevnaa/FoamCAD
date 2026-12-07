# SPDX-License-Identifier: LGPL-2.1-or-later
"""Authenticode inventory, signing plan, and verification-result policy."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable, Mapping, Sequence

from .model import Decision, ReleaseDataError, digest_file, relative_path, sha256_text, utc_ns


class SigningError(ReleaseDataError):
    """Signing configuration or verification evidence is unsafe."""


SIGNABLE_SUFFIXES = {".exe", ".dll", ".pyd", ".msi", ".cab"}
_THUMBPRINT = re.compile(r"^[0-9A-F]{40,128}$")


@dataclass(frozen=True)
class SignableArtifact:
    path: str
    sha256: str
    size: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "path", relative_path(self.path))
        object.__setattr__(self, "sha256", sha256_text(self.sha256))
        if self.size < 1:
            raise SigningError("signable artifact must be non-empty")

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class SigningPolicy:
    certificate_thumbprint: str
    timestamp_url: str
    digest_algorithm: str = "SHA256"
    timestamp_algorithm: str = "SHA256"
    require_all_native: bool = True

    def __post_init__(self) -> None:
        thumbprint = self.certificate_thumbprint.replace(" ", "").upper()
        if not _THUMBPRINT.fullmatch(thumbprint):
            raise SigningError("certificate thumbprint must be a full hexadecimal fingerprint")
        object.__setattr__(self, "certificate_thumbprint", thumbprint)
        if not self.timestamp_url.lower().startswith("https://"):
            raise SigningError("timestamp URL must use HTTPS")
        if self.digest_algorithm.upper() != "SHA256" or self.timestamp_algorithm.upper() != "SHA256":
            raise SigningError("release signing requires SHA-256 for file and timestamp digests")


@dataclass(frozen=True)
class SignatureObservation:
    path: str
    unsigned_sha256: str
    signed_sha256: str
    valid: bool
    trusted: bool
    timestamped: bool
    timestamp_utc: str
    signer_thumbprint: str
    verification_host: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "path", relative_path(self.path))
        object.__setattr__(self, "unsigned_sha256", sha256_text(self.unsigned_sha256))
        object.__setattr__(self, "signed_sha256", sha256_text(self.signed_sha256))

    def to_dict(self) -> dict:
        return asdict(self)


def inventory(root: Path) -> tuple[SignableArtifact, ...]:
    root = root.resolve()
    return tuple(
        SignableArtifact(path.relative_to(root).as_posix(), digest_file(path), path.stat().st_size)
        for path in sorted(item for item in root.rglob("*") if item.is_file() and item.suffix.lower() in SIGNABLE_SUFFIXES)
    )


def signtool_commands(
    artifacts: Sequence[SignableArtifact], policy: SigningPolicy, *, stage: Path
) -> tuple[tuple[str, ...], ...]:
    commands = []
    for artifact in artifacts:
        path = (stage / artifact.path).resolve()
        if not str(path).startswith(str(stage.resolve())):
            raise SigningError("artifact escapes signing stage")
        commands.append((
            "signtool.exe", "sign", "/sha1", policy.certificate_thumbprint,
            "/fd", policy.digest_algorithm, "/tr", policy.timestamp_url,
            "/td", policy.timestamp_algorithm, "/v", str(path),
        ))
    return tuple(commands)


def evaluate(
    artifacts: Sequence[SignableArtifact], observations: Sequence[SignatureObservation], policy: SigningPolicy
) -> dict:
    expected = {item.path: item for item in artifacts}
    actual = {item.path: item for item in observations}
    failures = []
    if set(expected) != set(actual):
        failures.append(f"signature result set differs: missing={sorted(set(expected)-set(actual))}, extra={sorted(set(actual)-set(expected))}")
    for path in sorted(set(expected) & set(actual)):
        artifact, observation = expected[path], actual[path]
        if observation.unsigned_sha256 != artifact.sha256:
            failures.append(f"{path}: signed input differs from inventoried bytes")
        if observation.signer_thumbprint.replace(" ", "").upper() != policy.certificate_thumbprint:
            failures.append(f"{path}: wrong signer")
        if not observation.valid or not observation.trusted:
            failures.append(f"{path}: signature is invalid or untrusted")
        if not observation.timestamped or not observation.timestamp_utc:
            failures.append(f"{path}: RFC3161 timestamp missing")
        if not observation.verification_host:
            failures.append(f"{path}: clean verification host not identified")
    return {
        "format": "foamcad.signature", "version": 1,
        "policy": asdict(policy), "artifacts": [item.to_dict() for item in artifacts],
        "observations": [item.to_dict() for item in observations], "failures": failures,
        "decision": (Decision.PASS if not failures and observations else Decision.INCOMPLETE).value,
        "created_ns": utc_ns(),
    }
