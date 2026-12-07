# SPDX-License-Identifier: LGPL-2.1-or-later
"""Fail-closed qualification of an externally compiled NSIS installer."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Sequence

from .model import Decision, ReleaseDataError, digest_file, digest_value, sha256_text, utc_ns, unique


class InstallerCompileError(ReleaseDataError):
    """Installer compilation evidence is inconsistent or incomplete."""


@dataclass(frozen=True)
class CompilerIdentity:
    product: str
    version: str
    executable_sha256: str
    plugins_sha256: str

    def __post_init__(self) -> None:
        if self.product != "NSIS" or not self.version.strip():
            raise InstallerCompileError("compiler must be a versioned NSIS installation")
        object.__setattr__(self, "executable_sha256", sha256_text(self.executable_sha256, field_name="compiler sha256"))
        object.__setattr__(self, "plugins_sha256", sha256_text(self.plugins_sha256, field_name="compiler plugins sha256"))


@dataclass(frozen=True)
class CompileObservation:
    observation_id: str
    candidate_id: str
    source_sha256: str
    payload_manifest_sha256: str
    compiler: CompilerIdentity
    argv: tuple[str, ...]
    exit_code: int
    stdout_sha256: str
    stderr_sha256: str
    output_sha256: str
    output_size: int
    duration_ms: int
    host_id: str
    started_ns: int
    ended_ns: int

    def __post_init__(self) -> None:
        if not self.observation_id.strip() or not self.candidate_id.strip() or not self.host_id.strip():
            raise InstallerCompileError("observation, candidate, and host identities are required")
        for field in ("source_sha256", "payload_manifest_sha256", "stdout_sha256", "stderr_sha256", "output_sha256"):
            object.__setattr__(self, field, sha256_text(getattr(self, field), field_name=field))
        if not self.argv or self.argv[0].casefold() not in {"makensis.exe", "makensis"}:
            raise InstallerCompileError("compile argv must invoke makensis directly")
        if any(any(token in argument for token in ("&&", "||", "|", ">", "<")) for argument in self.argv):
            raise InstallerCompileError("shell metacharacters are forbidden in compiler argv")
        if self.output_size < 1 or self.duration_ms < 0 or self.started_ns < 1 or self.ended_ns < self.started_ns:
            raise InstallerCompileError("compile sizes, duration, or timestamps are invalid")


def evaluate(observation: CompileObservation, output: Path, *, expected_candidate: str, expected_source_sha256: str, expected_payload_sha256: str) -> dict:
    failures = []
    if observation.candidate_id != expected_candidate:
        failures.append("candidate identity mismatch")
    if observation.source_sha256 != expected_source_sha256:
        failures.append("NSIS source digest mismatch")
    if observation.payload_manifest_sha256 != expected_payload_sha256:
        failures.append("payload manifest digest mismatch")
    if observation.exit_code != 0:
        failures.append(f"makensis exited with {observation.exit_code}")
    if not output.is_file():
        failures.append("compiled installer is missing")
    elif output.stat().st_size != observation.output_size or digest_file(output) != observation.output_sha256:
        failures.append("compiled installer bytes do not match observation")
    body = {
        "format": "foamcad.installer-compile",
        "version": 1,
        "observation": asdict(observation),
        "output_path": output.name,
        "failures": failures,
        "decision": (Decision.PASS if not failures else Decision.FAIL).value,
        "created_ns": utc_ns(),
    }
    return body | {"evaluation_sha256": digest_value(body)}


def reproducibility(observations: Sequence[CompileObservation]) -> dict:
    unique((item.observation_id for item in observations), what="installer compile observations")
    failures = []
    if len(observations) < 2:
        failures.append("at least two independent compiler observations are required")
    if observations:
        reference = observations[0]
        for item in observations[1:]:
            for field in ("candidate_id", "source_sha256", "payload_manifest_sha256", "output_sha256", "output_size"):
                if getattr(item, field) != getattr(reference, field):
                    failures.append(f"{item.observation_id}: {field} differs")
        if len({item.host_id for item in observations}) < 2:
            failures.append("compiler observations do not cover two independent hosts")
    body = {
        "format": "foamcad.installer-reproducibility",
        "version": 1,
        "observations": [asdict(item) for item in observations],
        "failures": failures,
        "decision": (Decision.PASS if not failures else Decision.FAIL).value,
        "created_ns": utc_ns(),
    }
    return body | {"evaluation_sha256": digest_value(body)}
