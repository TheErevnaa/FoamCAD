# SPDX-License-Identifier: LGPL-2.1-or-later
"""Pinned build-toolchain policy and clean-host observation evaluation."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Sequence

from .model import Decision, ReleaseDataError, digest_value, relative_path, sha256_text, utc_ns, unique


class ToolchainError(ReleaseDataError):
    """Toolchain policy or observation is incomplete or inconsistent."""


@dataclass(frozen=True)
class ToolRequirement:
    tool_id: str
    product: str
    version: str
    executable: str
    executable_sha256: str
    architecture: str
    purpose: str
    redistributable: bool = False

    def __post_init__(self) -> None:
        if not all(item.strip() for item in (self.tool_id, self.product, self.version, self.purpose)):
            raise ToolchainError("tool identity, product, version, and purpose are required")
        object.__setattr__(self, "executable", relative_path(self.executable, field_name="tool executable"))
        object.__setattr__(self, "executable_sha256", sha256_text(self.executable_sha256, field_name="tool executable sha256"))
        if self.architecture not in {"x64", "arm64", "any"}:
            raise ToolchainError("tool architecture must be x64, arm64, or any")


@dataclass(frozen=True)
class ToolObservation:
    tool_id: str
    product: str
    version: str
    executable: str
    executable_sha256: str
    architecture: str
    signature_valid: bool
    publisher: str
    version_output_sha256: str

    def __post_init__(self) -> None:
        if not self.tool_id.strip() or not self.product.strip() or not self.version.strip():
            raise ToolchainError("observed tool identity, product, and version are required")
        object.__setattr__(self, "executable", relative_path(self.executable, field_name="observed tool executable"))
        object.__setattr__(self, "executable_sha256", sha256_text(self.executable_sha256, field_name="observed executable sha256"))
        object.__setattr__(self, "version_output_sha256", sha256_text(self.version_output_sha256, field_name="version output sha256"))
        if self.architecture not in {"x64", "arm64", "any"}:
            raise ToolchainError("observed tool architecture is invalid")


@dataclass(frozen=True)
class HostToolchainObservation:
    observation_id: str
    host_id: str
    image_id: str
    environment_sha256: str
    tools: tuple[ToolObservation, ...]
    captured_ns: int

    def __post_init__(self) -> None:
        if not all(item.strip() for item in (self.observation_id, self.host_id, self.image_id)) or self.captured_ns < 1:
            raise ToolchainError("toolchain observation, host, image, and timestamp are required")
        object.__setattr__(self, "environment_sha256", sha256_text(self.environment_sha256, field_name="toolchain environment sha256"))
        unique((item.tool_id for item in self.tools), what="observed tools")


def evaluate_host(requirements: Sequence[ToolRequirement], observation: HostToolchainObservation) -> dict:
    unique((item.tool_id for item in requirements), what="tool requirements")
    required = {item.tool_id: item for item in requirements}
    observed = {item.tool_id: item for item in observation.tools}
    findings = []
    for tool_id in sorted(set(required) - set(observed)):
        findings.append(f"missing required tool: {tool_id}")
    for tool_id in sorted(set(observed) - set(required)):
        findings.append(f"unapproved observed tool: {tool_id}")
    for tool_id in sorted(set(required) & set(observed)):
        expected = required[tool_id]
        actual = observed[tool_id]
        for field in ("product", "version", "executable", "executable_sha256", "architecture"):
            if getattr(actual, field) != getattr(expected, field):
                findings.append(f"{tool_id}: {field} mismatch")
        if not actual.signature_valid:
            findings.append(f"{tool_id}: executable signature invalid")
        if not actual.publisher.strip():
            findings.append(f"{tool_id}: publisher identity missing")
    return {"observation": asdict(observation), "findings": findings, "decision": (Decision.PASS if requirements and not findings else Decision.FAIL).value}


def campaign(requirements: Sequence[ToolRequirement], observations: Sequence[HostToolchainObservation], *, minimum_hosts: int = 2) -> dict:
    unique((item.observation_id for item in observations), what="host toolchain observations")
    results = [evaluate_host(requirements, item) for item in observations]
    failures = []
    hosts = {item.host_id for item in observations}
    images = {item.image_id for item in observations}
    if len(hosts) < minimum_hosts:
        failures.append(f"toolchain observed on only {len(hosts)} independent hosts")
    if len(images) < minimum_hosts:
        failures.append(f"toolchain observed on only {len(images)} independent images")
    failures.extend(f"{result['observation']['observation_id']}: {finding}" for result in results for finding in result["findings"])
    body = {
        "format": "foamcad.toolchain-campaign", "version": 1,
        "requirements": [asdict(item) for item in requirements], "results": results,
        "minimum_hosts": minimum_hosts, "failures": failures,
        "decision": (Decision.PASS if observations and not failures else Decision.FAIL).value,
        "created_ns": utc_ns(),
    }
    return body | {"campaign_sha256": digest_value(body)}


def compare_host_tools(left: HostToolchainObservation, right: HostToolchainObservation) -> tuple[str, ...]:
    left_tools = {item.tool_id: item for item in left.tools}
    right_tools = {item.tool_id: item for item in right.tools}
    findings = []
    for tool_id in sorted(set(left_tools) | set(right_tools)):
        if left_tools.get(tool_id) != right_tools.get(tool_id):
            findings.append(f"tool observation differs between hosts: {tool_id}")
    return tuple(findings)
