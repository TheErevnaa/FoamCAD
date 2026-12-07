# SPDX-License-Identifier: LGPL-2.1-or-later
"""Large-assembly viewport responsiveness evidence."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Sequence

from .model import Decision, ReleaseDataError, digest_value, identifier, sha256_text, utc_ns, unique


class ViewportError(ReleaseDataError):
    """Viewport policy or measurement is invalid."""


@dataclass(frozen=True)
class ViewportPolicy:
    policy_id: str
    maximum_parts: int
    minimum_frames_per_second: float
    maximum_p95_frame_ms: float
    maximum_input_p95_ms: float
    maximum_load_seconds: float
    warmup_seconds: int
    sample_seconds: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "policy_id", identifier(self.policy_id))
        if self.maximum_parts < 1 or self.minimum_frames_per_second <= 0 or self.maximum_p95_frame_ms <= 0 or self.maximum_input_p95_ms <= 0 or self.maximum_load_seconds <= 0:
            raise ViewportError("viewport thresholds must be positive")
        if self.warmup_seconds < 1 or self.sample_seconds < 10:
            raise ViewportError("viewport warmup and sample durations are too short")


@dataclass(frozen=True)
class ViewportMeasurement:
    measurement_id: str
    candidate_id: str
    environment_sha256: str
    model_sha256: str
    parts: int
    visible_parts: int
    triangles: int
    load_seconds: float
    frames_per_second: float
    p95_frame_ms: float
    input_p95_ms: float
    crashes: int
    remote_session: bool
    vsync_enabled: bool
    duration_seconds: int
    captured_ns: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "measurement_id", identifier(self.measurement_id))
        object.__setattr__(self, "candidate_id", identifier(self.candidate_id))
        object.__setattr__(self, "environment_sha256", sha256_text(self.environment_sha256))
        object.__setattr__(self, "model_sha256", sha256_text(self.model_sha256))
        if min(self.parts, self.visible_parts, self.triangles, self.crashes, self.duration_seconds) < 0:
            raise ViewportError("viewport counts cannot be negative")
        if self.visible_parts > self.parts or min(self.load_seconds, self.frames_per_second, self.p95_frame_ms, self.input_p95_ms) < 0:
            raise ViewportError("viewport dimensions are inconsistent")
        if self.captured_ns <= 0:
            raise ViewportError("viewport capture time is required")


def evaluate(policy: ViewportPolicy, measurement: ViewportMeasurement) -> dict:
    failures = []
    if measurement.parts > policy.maximum_parts:
        failures.append("measurement exceeds supported interactive part limit")
    if measurement.visible_parts != measurement.parts:
        failures.append("not all assembly parts were visible")
    if measurement.frames_per_second < policy.minimum_frames_per_second:
        failures.append("frame rate is below threshold")
    if measurement.p95_frame_ms > policy.maximum_p95_frame_ms:
        failures.append("p95 frame time exceeds threshold")
    if measurement.input_p95_ms > policy.maximum_input_p95_ms:
        failures.append("p95 input latency exceeds threshold")
    if measurement.load_seconds > policy.maximum_load_seconds:
        failures.append("assembly load time exceeds threshold")
    if measurement.crashes:
        failures.append("viewport campaign observed crashes")
    if measurement.remote_session:
        failures.append("remote session cannot qualify viewport performance")
    if measurement.duration_seconds < policy.sample_seconds:
        failures.append("viewport measurement duration is too short")
    return {
        "policy_id": policy.policy_id,
        "measurement_id": measurement.measurement_id,
        "failures": failures,
        "decision": (Decision.PASS if not failures else Decision.FAIL).value,
    }


def campaign(policy: ViewportPolicy, measurements: Sequence[ViewportMeasurement], required_models: Sequence[str]) -> dict:
    unique((item.measurement_id for item in measurements), what="viewport measurements")
    required = {sha256_text(item) for item in required_models}
    results = [evaluate(policy, item) for item in measurements]
    passed = {item.model_sha256 for item, result in zip(measurements, results) if result["decision"] == "pass"}
    failures = [f"model lacks passing viewport measurement: {item}" for item in sorted(required - passed)]
    body = {
        "format": "foamcad.viewport-campaign",
        "version": 1,
        "policy": asdict(policy),
        "measurements": [asdict(item) for item in measurements],
        "results": results,
        "failures": failures,
        "decision": (Decision.PASS if required and not failures else Decision.INCOMPLETE).value,
        "created_ns": utc_ns(),
    }
    return body | {"campaign_sha256": digest_value(body)}
