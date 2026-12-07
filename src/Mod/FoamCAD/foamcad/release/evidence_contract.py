# SPDX-License-Identifier: LGPL-2.1-or-later
"""Typed, portable acceptance contracts for production-closure evidence.

JSON Schema answers whether an artifact has the expected shape.  A release
decision also needs semantic questions answered: was the run clean, long
enough, independent, complete, bound to this candidate, and produced by an
appropriate authority?  The immutable models in this module describe those
questions without executing tools or manufacturing evidence.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from enum import Enum
from typing import Any, Iterable, Mapping, Sequence

from .model import ReleaseDataError, digest_value, identifier, relative_path, unique


class ContractError(ReleaseDataError):
    """An evidence contract or evaluated value is invalid."""


class Operator(str, Enum):
    EXISTS = "exists"
    ABSENT = "absent"
    EQUALS = "equals"
    NOT_EQUALS = "not-equals"
    IN = "in"
    NOT_IN = "not-in"
    MINIMUM = "minimum"
    MAXIMUM = "maximum"
    LENGTH_MINIMUM = "length-minimum"
    LENGTH_MAXIMUM = "length-maximum"
    EMPTY = "empty"
    NONEMPTY = "nonempty"
    TRUTHY = "truthy"
    FALSEY = "falsey"
    MATCHES = "matches"
    SHA256 = "sha256"


class Severity(str, Enum):
    BLOCKER = "blocker"
    ERROR = "error"
    WARNING = "warning"


class Binding(str, Enum):
    SOURCE_REVISION = "source-revision"
    CANDIDATE_ID = "candidate-id"
    POLICY_SHA256 = "policy-sha256"
    SPEC_SHA256 = "spec-sha256"
    ARTIFACT_SHA256 = "artifact-sha256"


class IndependenceDimension(str, Enum):
    HOST = "host"
    ROOT = "root"
    OPERATOR = "operator"
    ORGANIZATION = "organization"
    TOOLCHAIN = "toolchain"
    ENVIRONMENT = "environment"


def _json_value(value: Any, *, field: str) -> Any:
    """Reject values that cannot participate in canonical release JSON."""
    try:
        digest_value(value)
    except Exception as exc:  # noqa: BLE001 - model errors are normalized here
        raise ContractError(f"{field} is not canonical JSON: {exc}") from exc
    return value


def _field_path(value: str) -> str:
    if not isinstance(value, str) or not value or len(value) > 512:
        raise ContractError("field path must be a non-empty string of at most 512 characters")
    if value.startswith(".") or value.endswith(".") or ".." in value:
        raise ContractError(f"invalid field path: {value!r}")
    for segment in value.split("."):
        if segment == "*":
            continue
        if not segment or not all(character.isalnum() or character in "_-" for character in segment):
            raise ContractError(f"invalid field path segment: {segment!r}")
    return value


@dataclass(frozen=True)
class FieldRule:
    rule_id: str
    path: str
    operator: Operator
    expected: Any = None
    severity: Severity = Severity.BLOCKER
    message: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "rule_id", identifier(self.rule_id))
        object.__setattr__(self, "path", _field_path(self.path))
        if not isinstance(self.operator, Operator):
            object.__setattr__(self, "operator", Operator(self.operator))
        if not isinstance(self.severity, Severity):
            object.__setattr__(self, "severity", Severity(self.severity))
        _json_value(self.expected, field=f"{self.rule_id}.expected")
        if self.message and len(self.message) > 1000:
            raise ContractError("rule message is too long")
        requires_expected = {
            Operator.EQUALS, Operator.NOT_EQUALS, Operator.IN, Operator.NOT_IN,
            Operator.MINIMUM, Operator.MAXIMUM, Operator.LENGTH_MINIMUM,
            Operator.LENGTH_MAXIMUM, Operator.MATCHES,
        }
        if self.operator in requires_expected and self.expected is None:
            raise ContractError(f"{self.operator.value} rule requires an expected value")
        if self.operator in {Operator.IN, Operator.NOT_IN} and not isinstance(self.expected, (list, tuple)):
            raise ContractError(f"{self.operator.value} expected value must be a sequence")
        if self.operator in {Operator.MINIMUM, Operator.MAXIMUM} and (
            isinstance(self.expected, bool) or not isinstance(self.expected, (int, float))
        ):
            raise ContractError(f"{self.operator.value} expected value must be numeric")
        if self.operator in {Operator.LENGTH_MINIMUM, Operator.LENGTH_MAXIMUM} and (
            isinstance(self.expected, bool) or not isinstance(self.expected, int) or self.expected < 0
        ):
            raise ContractError(f"{self.operator.value} expected value must be a non-negative integer")

    def to_dict(self) -> dict:
        return asdict(self) | {"operator": self.operator.value, "severity": self.severity.value}


@dataclass(frozen=True)
class BindingRule:
    binding: Binding
    paths: tuple[str, ...]
    required: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.binding, Binding):
            object.__setattr__(self, "binding", Binding(self.binding))
        paths = unique(self.paths, what=f"{self.binding.value} binding paths")
        if not paths:
            raise ContractError("binding rule requires at least one candidate path")
        object.__setattr__(self, "paths", tuple(_field_path(item) for item in paths))

    def to_dict(self) -> dict:
        return {"binding": self.binding.value, "paths": list(self.paths), "required": self.required}


@dataclass(frozen=True)
class AttachmentRule:
    attachment_id: str
    path: str
    minimum_bytes: int = 1
    maximum_bytes: int = 64 * 1024 * 1024 * 1024
    media_types: tuple[str, ...] = ()
    sha256_path: str = ""
    required: bool = True

    def __post_init__(self) -> None:
        object.__setattr__(self, "attachment_id", identifier(self.attachment_id))
        object.__setattr__(self, "path", _field_path(self.path))
        if self.minimum_bytes < 0 or self.maximum_bytes < self.minimum_bytes:
            raise ContractError("attachment size bounds are invalid")
        if self.maximum_bytes > 1024 * 1024 * 1024 * 1024:
            raise ContractError("attachment maximum exceeds one tebibyte")
        media_types = unique(self.media_types, what="attachment media types")
        for media_type in media_types:
            if "/" not in media_type or len(media_type) > 127:
                raise ContractError(f"invalid media type: {media_type!r}")
        object.__setattr__(self, "media_types", media_types)
        if self.sha256_path:
            object.__setattr__(self, "sha256_path", _field_path(self.sha256_path))


@dataclass(frozen=True)
class ArtifactContract:
    contract_id: str
    artifact_format: str
    schema_name: str
    version: int = 1
    rules: tuple[FieldRule, ...] = ()
    bindings: tuple[BindingRule, ...] = ()
    attachments: tuple[AttachmentRule, ...] = ()
    allowed_decisions: tuple[str, ...] = ("pass",)
    maximum_age_seconds: int = 30 * 24 * 60 * 60
    require_clean_source: bool = True
    require_real_environment: bool = True
    require_external_producer: bool = False
    description: str = ""

    def __post_init__(self) -> None:
        for field in ("contract_id", "artifact_format", "schema_name"):
            object.__setattr__(self, field, identifier(getattr(self, field), field_name=field))
        if not 1 <= self.version <= 100:
            raise ContractError("artifact contract version must be between 1 and 100")
        unique((item.rule_id for item in self.rules), what="field rule IDs")
        unique((item.binding for item in self.bindings), what="artifact bindings")
        unique((item.attachment_id for item in self.attachments), what="attachment rule IDs")
        decisions = unique(self.allowed_decisions, what="allowed decisions")
        if not decisions:
            raise ContractError("artifact contract requires an allowed decision")
        for decision in decisions:
            identifier(decision, field_name="allowed decision")
        object.__setattr__(self, "allowed_decisions", decisions)
        if not 60 <= self.maximum_age_seconds <= 2 * 365 * 24 * 60 * 60:
            raise ContractError("artifact maximum age must be between one minute and two years")
        if self.description and len(self.description) > 4000:
            raise ContractError("artifact contract description is too long")

    @property
    def contract_sha256(self) -> str:
        return digest_value(self.to_dict(include_digest=False))

    def to_dict(self, *, include_digest: bool = True) -> dict:
        body = {
            "contract_id": self.contract_id,
            "artifact_format": self.artifact_format,
            "schema_name": self.schema_name,
            "version": self.version,
            "rules": [item.to_dict() for item in self.rules],
            "bindings": [item.to_dict() for item in self.bindings],
            "attachments": [asdict(item) for item in self.attachments],
            "allowed_decisions": list(self.allowed_decisions),
            "maximum_age_seconds": self.maximum_age_seconds,
            "require_clean_source": self.require_clean_source,
            "require_real_environment": self.require_real_environment,
            "require_external_producer": self.require_external_producer,
            "description": self.description,
        }
        return body | ({"contract_sha256": digest_value(body)} if include_digest else {})


@dataclass(frozen=True)
class IndependenceRule:
    dimension: IndependenceDimension
    minimum_distinct: int
    task_ids: tuple[str, ...] = ()
    formats: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.dimension, IndependenceDimension):
            object.__setattr__(self, "dimension", IndependenceDimension(self.dimension))
        if not 1 <= self.minimum_distinct <= 100:
            raise ContractError("minimum distinct producers must be between 1 and 100")
        if not self.task_ids and not self.formats:
            raise ContractError("independence rule requires task IDs or formats")
        for field in ("task_ids", "formats"):
            values = unique(getattr(self, field), what=f"independence {field}")
            for value in values:
                identifier(value, field_name=field)
            object.__setattr__(self, field, values)

    def to_dict(self) -> dict:
        return {
            "dimension": self.dimension.value,
            "minimum_distinct": self.minimum_distinct,
            "task_ids": list(self.task_ids),
            "formats": list(self.formats),
        }


@dataclass(frozen=True)
class TaskProofContract:
    task_id: str
    artifact_contract_ids: tuple[str, ...]
    minimum_receipts: int = 1
    maximum_receipts: int = 1000
    require_verified: bool = True
    require_external: bool = False
    require_clean_source: bool = True
    require_real_environment: bool = True
    distinct_producers: int = 1
    distinct_environments: int = 1
    distinct_hosts: int = 1
    authorities: tuple[str, ...] = ()
    evidence_window_seconds: int = 30 * 24 * 60 * 60

    def __post_init__(self) -> None:
        object.__setattr__(self, "task_id", identifier(self.task_id))
        contracts = unique(self.artifact_contract_ids, what="task artifact contracts")
        if not contracts:
            raise ContractError("task proof contract requires at least one artifact contract")
        for value in contracts:
            identifier(value, field_name="artifact contract ID")
        object.__setattr__(self, "artifact_contract_ids", contracts)
        if not 1 <= self.minimum_receipts <= self.maximum_receipts <= 10000:
            raise ContractError("task receipt bounds are invalid")
        for field in ("distinct_producers", "distinct_environments", "distinct_hosts"):
            if not 1 <= getattr(self, field) <= self.minimum_receipts:
                raise ContractError(f"{field} must be between one and minimum receipts")
        authorities = unique(self.authorities, what="proof authorities")
        for authority in authorities:
            identifier(authority, field_name="authority")
        object.__setattr__(self, "authorities", authorities)
        if not 60 <= self.evidence_window_seconds <= 2 * 365 * 24 * 60 * 60:
            raise ContractError("evidence window must be between one minute and two years")

    @property
    def proof_sha256(self) -> str:
        return digest_value(self.to_dict(include_digest=False))

    def to_dict(self, *, include_digest: bool = True) -> dict:
        body = asdict(self)
        return body | ({"proof_sha256": digest_value(body)} if include_digest else {})


@dataclass(frozen=True)
class AggregateContract:
    aggregate_id: str
    title: str
    task_ids: tuple[str, ...]
    minimum_passed: int
    blockers_must_be_zero: bool = True
    require_all: bool = True

    def __post_init__(self) -> None:
        object.__setattr__(self, "aggregate_id", identifier(self.aggregate_id))
        if not self.title.strip():
            raise ContractError("aggregate title must not be empty")
        tasks = unique(self.task_ids, what="aggregate task IDs")
        if not tasks:
            raise ContractError("aggregate contract requires tasks")
        for task_id in tasks:
            identifier(task_id, field_name="aggregate task ID")
        object.__setattr__(self, "task_ids", tasks)
        if not 1 <= self.minimum_passed <= len(tasks):
            raise ContractError("aggregate minimum passed is outside its task set")
        if self.require_all and self.minimum_passed != len(tasks):
            raise ContractError("require-all aggregate minimum must equal task count")

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class ContractCatalog:
    catalog_id: str
    policy_sha256: str
    artifact_contracts: tuple[ArtifactContract, ...]
    task_contracts: tuple[TaskProofContract, ...]
    aggregates: tuple[AggregateContract, ...]
    independence: tuple[IndependenceRule, ...] = ()
    version: int = 1

    def __post_init__(self) -> None:
        object.__setattr__(self, "catalog_id", identifier(self.catalog_id))
        if len(self.policy_sha256) != 64 or any(c not in "0123456789abcdef" for c in self.policy_sha256):
            raise ContractError("catalog policy SHA-256 is invalid")
        unique((item.contract_id for item in self.artifact_contracts), what="artifact contract IDs")
        unique((item.artifact_format for item in self.artifact_contracts), what="artifact contract formats")
        unique((item.task_id for item in self.task_contracts), what="task proof IDs")
        unique((item.aggregate_id for item in self.aggregates), what="aggregate IDs")
        known_contracts = {item.contract_id for item in self.artifact_contracts}
        for proof in self.task_contracts:
            missing = set(proof.artifact_contract_ids) - known_contracts
            if missing:
                raise ContractError(f"{proof.task_id} references unknown artifact contracts: {sorted(missing)}")
        known_tasks = {item.task_id for item in self.task_contracts}
        for aggregate in self.aggregates:
            missing = set(aggregate.task_ids) - known_tasks
            if missing:
                raise ContractError(f"{aggregate.aggregate_id} references unknown tasks: {sorted(missing)}")

    def artifact(self, artifact_format: str) -> ArtifactContract:
        for contract in self.artifact_contracts:
            if contract.artifact_format == artifact_format:
                return contract
        raise ContractError(f"no artifact contract for format: {artifact_format}")

    def task(self, task_id: str) -> TaskProofContract:
        for contract in self.task_contracts:
            if contract.task_id == task_id:
                return contract
        raise ContractError(f"no task proof contract for: {task_id}")

    @property
    def catalog_sha256(self) -> str:
        return digest_value(self.to_dict(include_digest=False))

    def to_dict(self, *, include_digest: bool = True) -> dict:
        body = {
            "format": "foamcad.evidence-contract-catalog",
            "version": self.version,
            "catalog_id": self.catalog_id,
            "policy_sha256": self.policy_sha256,
            "artifact_contracts": [item.to_dict() for item in self.artifact_contracts],
            "task_contracts": [item.to_dict() for item in self.task_contracts],
            "aggregates": [item.to_dict() for item in self.aggregates],
            "independence": [item.to_dict() for item in self.independence],
        }
        return body | ({"catalog_sha256": digest_value(body)} if include_digest else {})


def contract_from_dict(value: Mapping[str, Any]) -> ArtifactContract:
    return ArtifactContract(
        value["contract_id"], value["artifact_format"], value["schema_name"], value.get("version", 1),
        tuple(FieldRule(item["rule_id"], item["path"], Operator(item["operator"]), item.get("expected"), Severity(item.get("severity", "blocker")), item.get("message", "")) for item in value.get("rules", ())),
        tuple(BindingRule(Binding(item["binding"]), tuple(item["paths"]), item.get("required", True)) for item in value.get("bindings", ())),
        tuple(AttachmentRule(**item) for item in value.get("attachments", ())),
        tuple(value.get("allowed_decisions", ("pass",))), value.get("maximum_age_seconds", 30 * 24 * 60 * 60),
        value.get("require_clean_source", True), value.get("require_real_environment", True),
        value.get("require_external_producer", False), value.get("description", ""),
    )


def proof_from_dict(value: Mapping[str, Any]) -> TaskProofContract:
    fields = dict(value)
    fields.pop("proof_sha256", None)
    fields["artifact_contract_ids"] = tuple(fields["artifact_contract_ids"])
    fields["authorities"] = tuple(fields.get("authorities", ()))
    return TaskProofContract(**fields)


def catalog_from_dict(value: Mapping[str, Any]) -> ContractCatalog:
    if value.get("format") != "foamcad.evidence-contract-catalog" or value.get("version") != 1:
        raise ContractError("unsupported evidence contract catalog envelope")
    catalog = ContractCatalog(
        value["catalog_id"], value["policy_sha256"],
        tuple(contract_from_dict(item) for item in value["artifact_contracts"]),
        tuple(proof_from_dict(item) for item in value["task_contracts"]),
        tuple(AggregateContract(**(dict(item) | {"task_ids": tuple(item["task_ids"])})) for item in value["aggregates"]),
        tuple(IndependenceRule(IndependenceDimension(item["dimension"]), item["minimum_distinct"], tuple(item.get("task_ids", ())), tuple(item.get("formats", ()))) for item in value.get("independence", ())),
        value.get("version", 1),
    )
    supplied = value.get("catalog_sha256")
    if supplied and supplied != catalog.catalog_sha256:
        raise ContractError("evidence contract catalog digest mismatch")
    return catalog
