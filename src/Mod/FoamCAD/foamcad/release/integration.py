# SPDX-License-Identifier: LGPL-2.1-or-later
"""Versioned release-journey contracts and result qualification.

This module does not impersonate a build that it did not run.  It creates
signed-by-digest requests, validates responses against exact journey
expectations, and refuses results that identify a test double or an
unapproved environment.  Execution of a journey belongs to its environment.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Iterable, Mapping, Sequence

from .model import Decision, ReleaseDataError, digest_value, identifier, sha256_text, unique, utc_ns


class IntegrationError(ReleaseDataError):
    """An integration request or response violates the product contract."""


class Product(str, Enum):
    FOAMCAD = "FoamCAD"
    FOAMAGENT = "FoamAgent"


@dataclass(frozen=True)
class ProductEnvironment:
    product: Product
    version: str
    environment_id: str
    executable_sha256: str
    contract_versions: tuple[int, ...]
    owner: str
    production_like: bool
    test_double: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "environment_id", identifier(self.environment_id))
        object.__setattr__(self, "executable_sha256", sha256_text(self.executable_sha256))
        if not self.version.strip() or self.version.casefold() in {"latest", "unknown"}:
            raise IntegrationError("product environment version must be pinned")
        if not self.owner.strip():
            raise IntegrationError("product environment must name its owner")
        if not self.contract_versions or any(value < 1 for value in self.contract_versions):
            raise IntegrationError("product environment needs supported contract versions")

    @property
    def qualified_environment(self) -> bool:
        return self.production_like and not self.test_double

    def to_dict(self) -> dict:
        return asdict(self) | {
            "product": self.product.value,
            "qualified_environment": self.qualified_environment,
        }


@dataclass(frozen=True)
class JourneyStep:
    step_id: str
    product: Product
    action: str
    input_artifacts: tuple[str, ...]
    output_artifacts: tuple[str, ...]
    assertions: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "step_id", identifier(self.step_id))
        object.__setattr__(self, "action", identifier(self.action, field_name="action"))
        object.__setattr__(self, "input_artifacts", unique(self.input_artifacts, what="input artifacts"))
        object.__setattr__(self, "output_artifacts", unique(self.output_artifacts, what="output artifacts"))
        if not self.assertions:
            raise IntegrationError(f"journey step {self.step_id} needs assertions")

    def to_dict(self) -> dict:
        return asdict(self) | {"product": self.product.value}


@dataclass(frozen=True)
class Journey:
    journey_id: str
    contract_version: int
    steps: tuple[JourneyStep, ...]
    description: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "journey_id", identifier(self.journey_id))
        if self.contract_version < 1 or not self.steps:
            raise IntegrationError("journey needs a positive contract version and steps")
        try:
            unique((item.step_id for item in self.steps), what="journey step IDs")
        except ReleaseDataError as exc:
            raise IntegrationError(str(exc)) from exc
        available = {"foamcad.package"}
        for step in self.steps:
            missing = set(step.input_artifacts) - available
            if missing:
                raise IntegrationError(f"step {step.step_id} consumes unavailable artifacts: {sorted(missing)}")
            available.update(step.output_artifacts)

    @property
    def contract_sha256(self) -> str:
        return digest_value(self.to_dict())

    def to_dict(self) -> dict:
        return {
            "journey_id": self.journey_id, "contract_version": self.contract_version,
            "description": self.description, "steps": [item.to_dict() for item in self.steps],
        }


@dataclass(frozen=True)
class StepRequest:
    journey_id: str
    step_id: str
    contract_version: int
    contract_sha256: str
    environment_id: str
    inputs: Mapping[str, str]
    nonce: str
    created_ns: int = field(default_factory=utc_ns)

    @property
    def request_sha256(self) -> str:
        return digest_value(asdict(self))

    def to_dict(self) -> dict:
        return asdict(self) | {"request_sha256": self.request_sha256}


@dataclass(frozen=True)
class AssertionResult:
    assertion: str
    passed: bool
    observed: Any
    detail: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class StepResponse:
    request_sha256: str
    environment: ProductEnvironment
    outputs: Mapping[str, str]
    assertions: tuple[AssertionResult, ...]
    started_ns: int
    finished_ns: int
    logs_sha256: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "request_sha256", sha256_text(self.request_sha256))
        object.__setattr__(self, "logs_sha256", sha256_text(self.logs_sha256))
        if self.started_ns <= 0 or self.finished_ns < self.started_ns:
            raise IntegrationError("response timestamps are invalid")

    @property
    def decision(self) -> Decision:
        if not self.environment.qualified_environment:
            return Decision.BLOCKED
        return Decision.PASS if self.assertions and all(item.passed for item in self.assertions) else Decision.FAIL

    def to_dict(self) -> dict:
        return {
            "request_sha256": self.request_sha256,
            "environment": self.environment.to_dict(), "outputs": dict(self.outputs),
            "assertions": [item.to_dict() for item in self.assertions],
            "started_ns": self.started_ns, "finished_ns": self.finished_ns,
            "logs_sha256": self.logs_sha256, "decision": self.decision.value,
        }


def make_request(
    journey: Journey,
    step: JourneyStep,
    environment: ProductEnvironment,
    inputs: Mapping[str, str],
    *,
    nonce: str,
) -> StepRequest:
    if step not in journey.steps:
        raise IntegrationError("step does not belong to journey")
    if environment.product is not step.product:
        raise IntegrationError(f"step requires {step.product.value}, got {environment.product.value}")
    if journey.contract_version not in environment.contract_versions:
        raise IntegrationError("environment does not support the journey contract version")
    missing = set(step.input_artifacts) - set(inputs)
    extra = set(inputs) - set(step.input_artifacts)
    if missing or extra:
        raise IntegrationError(f"request inputs differ: missing={sorted(missing)}, extra={sorted(extra)}")
    for digest in inputs.values():
        sha256_text(digest, field_name="input artifact digest")
    return StepRequest(
        journey_id=journey.journey_id, step_id=step.step_id,
        contract_version=journey.contract_version, contract_sha256=journey.contract_sha256,
        environment_id=environment.environment_id, inputs=dict(sorted(inputs.items())),
        nonce=identifier(nonce, field_name="nonce"),
    )


def validate_response(
    step: JourneyStep, request: StepRequest, response: StepResponse
) -> tuple[str, ...]:
    errors = []
    if response.request_sha256 != request.request_sha256:
        errors.append("response is not bound to this request")
    if response.environment.environment_id != request.environment_id:
        errors.append("response came from a different environment")
    missing_outputs = set(step.output_artifacts) - set(response.outputs)
    extra_outputs = set(response.outputs) - set(step.output_artifacts)
    if missing_outputs or extra_outputs:
        errors.append(f"output set differs: missing={sorted(missing_outputs)}, extra={sorted(extra_outputs)}")
    assertions = [item.assertion for item in response.assertions]
    if set(assertions) != set(step.assertions) or len(assertions) != len(set(assertions)):
        errors.append("assertion set differs from contract")
    if not response.environment.qualified_environment:
        errors.append("environment is a test double or is not production-like")
    return tuple(errors)


def reference_journeys() -> tuple[Journey, ...]:
    """Package-export journeys required by Gate H, plus the governed-agent journey."""
    def step(sid, product, action, ins, outs, assertions):
        return JourneyStep(sid, product, action, tuple(ins), tuple(outs), tuple(assertions))
    journeys = [
        Journey("package-export-complete", 1, (step("export", Product.FOAMCAD, "export-package", ["foamcad.package"], ["foamcad.export-validation"], ["geometry-manifest-package-written", "manifest-digests-match"]),), "a valid model exports a complete package"),
        Journey("package-export-refused", 1, (step("export", Product.FOAMCAD, "export-package", ["foamcad.package"], ["foamcad.export-validation"], ["unpublishable-refused", "nothing-written"]),), "an unpublishable model is refused and writes nothing"),
        Journey("package-export-confidential", 1, (step("export", Product.FOAMCAD, "export-package", ["foamcad.package"], ["foamcad.export-validation"], ["no-authoring-history", "no-topological-tokens"]),), "the exported package carries no authoring history"),
        Journey("agent-governed-job", 1, (step("agent", Product.FOAMAGENT, "execute", ["foamcad.package"], ["foamagent.result"], ["facade-only", "confirmation-enforced"]),), "governed agent execution"),
    ]
    return tuple(journeys)
