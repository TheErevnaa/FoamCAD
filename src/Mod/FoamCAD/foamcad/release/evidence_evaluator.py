# SPDX-License-Identifier: LGPL-2.1-or-later
"""Fail-closed semantic evaluation for closure evidence contracts."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from .control import CampaignSpec, EvidenceReceipt
from .evidence_contract import (
    ArtifactContract,
    Binding,
    ContractCatalog,
    ContractError,
    FieldRule,
    Operator,
    Severity,
    TaskProofContract,
)
from .model import Decision, digest_file, digest_value, identifier, sha256_text, utc_ns, unique
from .schemas import SchemaRegistry


MISSING = object()


@dataclass(frozen=True)
class EvaluationContext:
    candidate_id: str
    source_revision: str
    policy_sha256: str
    spec_sha256: str
    now_ns: int
    producer_id: str
    environment_id: str
    host_id: str
    operator_id: str = ""
    organization_id: str = ""
    toolchain_sha256: str = ""
    external: bool = False
    clean_source: bool = False
    real_environment: bool = False

    def __post_init__(self) -> None:
        for field in ("candidate_id", "producer_id", "environment_id", "host_id"):
            object.__setattr__(self, field, identifier(getattr(self, field), field_name=field))
        for field in ("operator_id", "organization_id"):
            if getattr(self, field):
                object.__setattr__(self, field, identifier(getattr(self, field), field_name=field))
        for field in ("policy_sha256", "spec_sha256"):
            object.__setattr__(self, field, sha256_text(getattr(self, field), field_name=field))
        if self.toolchain_sha256:
            object.__setattr__(self, "toolchain_sha256", sha256_text(self.toolchain_sha256, field_name="toolchain_sha256"))
        if self.now_ns <= 0:
            raise ContractError("evaluation time must be positive")

    @classmethod
    def for_campaign(
        cls,
        spec: CampaignSpec,
        *,
        producer_id: str,
        environment_id: str,
        host_id: str,
        now_ns: int | None = None,
        **values: Any,
    ) -> "EvaluationContext":
        return cls(
            spec.candidate_id, spec.source_revision, spec.policy_sha256, spec.spec_sha256,
            now_ns or utc_ns(), producer_id, environment_id, host_id, **values,
        )


@dataclass(frozen=True)
class AttachmentObservation:
    attachment_id: str
    path: str
    sha256: str
    size: int
    media_type: str = "application/octet-stream"

    def __post_init__(self) -> None:
        object.__setattr__(self, "attachment_id", identifier(self.attachment_id))
        object.__setattr__(self, "sha256", sha256_text(self.sha256))
        if self.size < 0:
            raise ContractError("attachment size cannot be negative")
        if not self.path or len(self.path) > 4096:
            raise ContractError("attachment path is invalid")

    @classmethod
    def inspect(cls, attachment_id: str, path: str | Path, media_type: str = "application/octet-stream") -> "AttachmentObservation":
        resolved = Path(path).resolve()
        if resolved.is_symlink() or not resolved.is_file():
            raise ContractError(f"attachment must be a regular file: {resolved}")
        return cls(attachment_id, str(resolved), digest_file(resolved), resolved.stat().st_size, media_type)


@dataclass(frozen=True)
class EvidenceFinding:
    finding_id: str
    code: str
    severity: Severity
    path: str
    message: str
    expected: Any = None
    observed: Any = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "finding_id", identifier(self.finding_id))
        object.__setattr__(self, "code", identifier(self.code))
        if not isinstance(self.severity, Severity):
            object.__setattr__(self, "severity", Severity(self.severity))

    def to_dict(self) -> dict:
        return asdict(self) | {"severity": self.severity.value}


@dataclass(frozen=True)
class ArtifactEvaluation:
    contract_id: str
    artifact_format: str
    artifact_sha256: str
    producer_id: str
    environment_id: str
    host_id: str
    operator_id: str
    organization_id: str
    toolchain_sha256: str
    created_ns: int
    evaluated_ns: int
    findings: tuple[EvidenceFinding, ...]
    decision: Decision

    def __post_init__(self) -> None:
        for field in ("contract_id", "artifact_format", "producer_id", "environment_id", "host_id"):
            object.__setattr__(self, field, identifier(getattr(self, field), field_name=field))
        for field in ("operator_id", "organization_id"):
            if getattr(self, field):
                object.__setattr__(self, field, identifier(getattr(self, field), field_name=field))
        object.__setattr__(self, "artifact_sha256", sha256_text(self.artifact_sha256))
        if self.toolchain_sha256:
            object.__setattr__(self, "toolchain_sha256", sha256_text(self.toolchain_sha256, field_name="toolchain_sha256"))
        if self.created_ns <= 0 or self.evaluated_ns <= 0:
            raise ContractError("artifact evaluation timestamps are invalid")
        if not isinstance(self.decision, Decision):
            object.__setattr__(self, "decision", Decision(self.decision))

    @property
    def evaluation_sha256(self) -> str:
        return digest_value(self.to_dict(include_digest=False))

    def to_dict(self, *, include_digest: bool = True) -> dict:
        body = {
            "contract_id": self.contract_id,
            "artifact_format": self.artifact_format,
            "artifact_sha256": self.artifact_sha256,
            "producer_id": self.producer_id,
            "environment_id": self.environment_id,
            "host_id": self.host_id,
            "operator_id": self.operator_id,
            "organization_id": self.organization_id,
            "toolchain_sha256": self.toolchain_sha256,
            "created_ns": self.created_ns,
            "evaluated_ns": self.evaluated_ns,
            "findings": [item.to_dict() for item in self.findings],
            "decision": self.decision.value,
        }
        return body | ({"evaluation_sha256": digest_value(body)} if include_digest else {})


@dataclass(frozen=True)
class EvaluatedReceipt:
    receipt: EvidenceReceipt
    evaluation: ArtifactEvaluation
    operator_id: str = ""
    organization_id: str = ""
    toolchain_sha256: str = ""

    def __post_init__(self) -> None:
        if self.receipt.artifact_sha256 != self.evaluation.artifact_sha256:
            raise ContractError("receipt and evaluation artifact digests differ")
        if self.receipt.producer_id != self.evaluation.producer_id:
            raise ContractError("receipt and evaluation producers differ")
        if self.receipt.environment_id != self.evaluation.environment_id:
            raise ContractError("receipt and evaluation environments differ")


@dataclass(frozen=True)
class TaskProofEvaluation:
    task_id: str
    receipt_ids: tuple[str, ...]
    findings: tuple[EvidenceFinding, ...]
    decision: Decision
    evaluated_ns: int

    @property
    def proof_sha256(self) -> str:
        return digest_value(self.to_dict(include_digest=False))

    def to_dict(self, *, include_digest: bool = True) -> dict:
        body = {
            "task_id": self.task_id,
            "receipt_ids": list(self.receipt_ids),
            "findings": [item.to_dict() for item in self.findings],
            "decision": self.decision.value,
            "evaluated_ns": self.evaluated_ns,
        }
        return body | ({"proof_sha256": digest_value(body)} if include_digest else {})


def _walk(value: Any, segments: Sequence[str]) -> tuple[Any, ...]:
    if not segments:
        return (value,)
    head, *tail = segments
    if head == "*":
        if isinstance(value, Mapping):
            values: Iterable[Any] = (value[key] for key in sorted(value))
        elif isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
            values = value
        else:
            return ()
        return tuple(item for child in values for item in _walk(child, tail))
    if isinstance(value, Mapping) and head in value:
        return _walk(value[head], tail)
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)) and head.isdigit():
        index = int(head)
        if index < len(value):
            return _walk(value[index], tail)
    return ()


def values_at(value: Mapping[str, Any], path: str) -> tuple[Any, ...]:
    return _walk(value, path.split("."))


def first_at(value: Mapping[str, Any], paths: Sequence[str]) -> Any:
    observed = []
    for path in paths:
        observed.extend(values_at(value, path))
    concrete = [item for item in observed if item is not None and item != ""]
    if not concrete:
        return MISSING
    if any(item != concrete[0] for item in concrete[1:]):
        raise ContractError(f"binding paths contain contradictory values: {paths}")
    return concrete[0]


def _numeric(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _rule_passes(rule: FieldRule, values: tuple[Any, ...]) -> bool:
    if rule.operator is Operator.EXISTS:
        return bool(values)
    if rule.operator is Operator.ABSENT:
        return not values
    if not values:
        return False
    if rule.operator is Operator.EQUALS:
        return all(value == rule.expected for value in values)
    if rule.operator is Operator.NOT_EQUALS:
        return all(value != rule.expected for value in values)
    if rule.operator is Operator.IN:
        return all(value in rule.expected for value in values)
    if rule.operator is Operator.NOT_IN:
        return all(value not in rule.expected for value in values)
    if rule.operator is Operator.MINIMUM:
        return all(_numeric(value) and value >= rule.expected for value in values)
    if rule.operator is Operator.MAXIMUM:
        return all(_numeric(value) and value <= rule.expected for value in values)
    if rule.operator is Operator.LENGTH_MINIMUM:
        return all(hasattr(value, "__len__") and len(value) >= rule.expected for value in values)
    if rule.operator is Operator.LENGTH_MAXIMUM:
        return all(hasattr(value, "__len__") and len(value) <= rule.expected for value in values)
    if rule.operator is Operator.EMPTY:
        return all(hasattr(value, "__len__") and len(value) == 0 for value in values)
    if rule.operator is Operator.NONEMPTY:
        return all(hasattr(value, "__len__") and len(value) > 0 for value in values)
    if rule.operator is Operator.TRUTHY:
        return all(bool(value) for value in values)
    if rule.operator is Operator.FALSEY:
        return all(not value for value in values)
    if rule.operator is Operator.MATCHES:
        try:
            expression = re.compile(str(rule.expected))
        except re.error as exc:
            raise ContractError(f"invalid contract regular expression: {exc}") from exc
        return all(isinstance(value, str) and expression.fullmatch(value) is not None for value in values)
    if rule.operator is Operator.SHA256:
        return all(isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None for value in values)
    raise ContractError(f"unsupported field operator: {rule.operator}")


def _finding(rule: FieldRule, observed: tuple[Any, ...], ordinal: int) -> EvidenceFinding:
    return EvidenceFinding(
        f"field-{ordinal:04d}-{rule.rule_id}", "field-rule-failed", rule.severity, rule.path,
        rule.message or f"{rule.path} must satisfy {rule.operator.value}", rule.expected,
        list(observed) if observed else None,
    )


def _created_ns(artifact: Mapping[str, Any], fallback: int) -> int:
    for path in ("created_ns", "captured_ns", "vcs.captured_ns", "finished_ns", "ended_ns", "completed_ns"):
        observed = first_at(artifact, (path,))
        if isinstance(observed, int) and not isinstance(observed, bool) and observed > 0:
            return observed
    return fallback


def _decision(artifact: Mapping[str, Any]) -> str:
    for path in ("decision", "status", "result", "overall"):
        value = first_at(artifact, (path,))
        if isinstance(value, str):
            return value.strip().lower().replace("_", "-")
        if isinstance(value, bool):
            return "pass" if value else "fail"
    failures = artifact.get("failures")
    if isinstance(failures, list):
        return "pass" if not failures else "fail"
    return "unknown"


def evaluate_artifact(
    artifact: Mapping[str, Any],
    contract: ArtifactContract,
    context: EvaluationContext,
    *,
    schemas: SchemaRegistry | None = None,
    attachments: Sequence[AttachmentObservation] = (),
    artifact_sha256: str = "",
) -> ArtifactEvaluation:
    if not isinstance(artifact, Mapping):
        raise ContractError("artifact must be an object")
    artifact_sha256 = artifact_sha256 or digest_value(dict(artifact))
    findings: list[EvidenceFinding] = []
    ordinal = 1

    if schemas is not None:
        try:
            descriptor = schemas.check_envelope(artifact)
            if descriptor.name != contract.schema_name:
                findings.append(EvidenceFinding("schema-0001", "schema-mismatch", Severity.BLOCKER, "$", f"schema is {descriptor.name}, expected {contract.schema_name}", contract.schema_name, descriptor.name))
            for error in schemas.validate(artifact):
                findings.append(EvidenceFinding(f"schema-{len(findings)+1:04d}", "schema-validation", Severity.BLOCKER, "$", error))
        except Exception as exc:  # noqa: BLE001 - all validator failures fail closed
            findings.append(EvidenceFinding("schema-0001", "schema-validation", Severity.BLOCKER, "$", str(exc)))

    actual_format = "CycloneDX" if artifact.get("bomFormat") == "CycloneDX" else artifact.get("format")
    if actual_format != contract.artifact_format:
        findings.append(EvidenceFinding("envelope-format", "format-mismatch", Severity.BLOCKER, "format", "artifact format does not match contract", contract.artifact_format, actual_format))
    if contract.artifact_format != "CycloneDX" and artifact.get("version") != contract.version:
        findings.append(EvidenceFinding("envelope-version", "version-mismatch", Severity.BLOCKER, "version", "artifact version does not match contract", contract.version, artifact.get("version")))
    observed_decision = _decision(artifact)
    if observed_decision not in contract.allowed_decisions:
        findings.append(EvidenceFinding("envelope-decision", "decision-rejected", Severity.BLOCKER, "decision", "artifact decision is not acceptable", list(contract.allowed_decisions), observed_decision))

    expected_bindings = {
        Binding.SOURCE_REVISION: context.source_revision,
        Binding.CANDIDATE_ID: context.candidate_id,
        Binding.POLICY_SHA256: context.policy_sha256,
        Binding.SPEC_SHA256: context.spec_sha256,
        Binding.ARTIFACT_SHA256: artifact_sha256,
    }
    for binding in contract.bindings:
        try:
            observed = first_at(artifact, binding.paths)
        except ContractError as exc:
            findings.append(EvidenceFinding(f"binding-{binding.binding.value}", "binding-contradiction", Severity.BLOCKER, ",".join(binding.paths), str(exc)))
            continue
        if observed is MISSING:
            if binding.required:
                findings.append(EvidenceFinding(f"binding-{binding.binding.value}", "binding-missing", Severity.BLOCKER, ",".join(binding.paths), f"required {binding.binding.value} binding is missing", expected_bindings[binding.binding], None))
        elif observed != expected_bindings[binding.binding]:
            findings.append(EvidenceFinding(f"binding-{binding.binding.value}", "binding-mismatch", Severity.BLOCKER, ",".join(binding.paths), f"{binding.binding.value} differs from campaign", expected_bindings[binding.binding], observed))

    created_ns = _created_ns(artifact, context.now_ns)
    age_ns = context.now_ns - created_ns
    if age_ns < 0:
        findings.append(EvidenceFinding("freshness-future", "future-artifact", Severity.BLOCKER, "created_ns", "artifact creation time is in the future", context.now_ns, created_ns))
    elif age_ns > contract.maximum_age_seconds * 1_000_000_000:
        findings.append(EvidenceFinding("freshness-stale", "stale-artifact", Severity.BLOCKER, "created_ns", "artifact exceeds the contract freshness window", contract.maximum_age_seconds, age_ns // 1_000_000_000))
    if contract.require_clean_source and not context.clean_source:
        findings.append(EvidenceFinding("context-clean-source", "unclean-source", Severity.BLOCKER, "$context.clean_source", "contract requires a clean source revision", True, False))
    if contract.require_real_environment and not context.real_environment:
        findings.append(EvidenceFinding("context-real-environment", "simulated-environment", Severity.BLOCKER, "$context.real_environment", "contract requires a real qualification environment", True, False))
    if contract.require_external_producer and not context.external:
        findings.append(EvidenceFinding("context-external", "nonexternal-producer", Severity.BLOCKER, "$context.external", "contract requires an external producer", True, False))

    for rule in contract.rules:
        observed = values_at(artifact, rule.path)
        if not _rule_passes(rule, observed):
            findings.append(_finding(rule, observed, ordinal))
        ordinal += 1

    observed_attachments = {item.attachment_id: item for item in attachments}
    for rule in contract.attachments:
        observation = observed_attachments.get(rule.attachment_id)
        if observation is None:
            if rule.required:
                findings.append(EvidenceFinding(f"attachment-{rule.attachment_id}", "attachment-missing", Severity.BLOCKER, rule.path, "required attachment is missing"))
            continue
        if not rule.minimum_bytes <= observation.size <= rule.maximum_bytes:
            findings.append(EvidenceFinding(f"attachment-{rule.attachment_id}-size", "attachment-size", Severity.BLOCKER, rule.path, "attachment size is outside contract bounds", [rule.minimum_bytes, rule.maximum_bytes], observation.size))
        if rule.media_types and observation.media_type not in rule.media_types:
            findings.append(EvidenceFinding(f"attachment-{rule.attachment_id}-media", "attachment-media-type", Severity.BLOCKER, rule.path, "attachment media type is not accepted", list(rule.media_types), observation.media_type))
        if rule.sha256_path:
            expected = first_at(artifact, (rule.sha256_path,))
            if expected is MISSING or expected != observation.sha256:
                findings.append(EvidenceFinding(f"attachment-{rule.attachment_id}-digest", "attachment-digest", Severity.BLOCKER, rule.sha256_path, "attachment digest does not match artifact", observation.sha256, None if expected is MISSING else expected))

    blocking = any(item.severity in {Severity.BLOCKER, Severity.ERROR} for item in findings)
    return ArtifactEvaluation(
        contract.contract_id, contract.artifact_format, artifact_sha256, context.producer_id,
        context.environment_id, context.host_id, context.operator_id, context.organization_id,
        context.toolchain_sha256, created_ns, context.now_ns, tuple(findings),
        Decision.FAIL if blocking else Decision.PASS,
    )


def evaluation_from_dict(value: Mapping[str, Any]) -> ArtifactEvaluation:
    if not isinstance(value, Mapping):
        raise ContractError("artifact evaluation must be an object")
    findings = tuple(EvidenceFinding(
        item["finding_id"], item["code"], Severity(item["severity"]), item["path"],
        item["message"], item.get("expected"), item.get("observed"),
    ) for item in value.get("findings", ()))
    evaluation = ArtifactEvaluation(
        value["contract_id"], value["artifact_format"], value["artifact_sha256"],
        value["producer_id"], value["environment_id"], value["host_id"],
        value.get("operator_id", ""), value.get("organization_id", ""),
        value.get("toolchain_sha256", ""), value["created_ns"], value["evaluated_ns"],
        findings, Decision(value["decision"]),
    )
    supplied = value.get("evaluation_sha256")
    if supplied and supplied != evaluation.evaluation_sha256:
        raise ContractError("artifact evaluation digest mismatch")
    return evaluation


def receipt_from_evaluation(
    evaluation: ArtifactEvaluation,
    context: EvaluationContext,
    *,
    receipt_id: str,
) -> EvidenceReceipt:
    if evaluation.decision is not Decision.PASS:
        raise ContractError("a failing artifact evaluation cannot become a receipt")
    return EvidenceReceipt(
        receipt_id, evaluation.artifact_format, evaluation.artifact_sha256,
        context.candidate_id, context.source_revision, context.producer_id,
        context.environment_id, evaluation.created_ns, evaluation.evaluated_ns,
        Decision.PASS, True, context.external, context.clean_source,
        context.real_environment, evaluation.artifact_sha256,
    )


def _proof_finding(task_id: str, suffix: str, message: str, expected: Any = None, observed: Any = None) -> EvidenceFinding:
    return EvidenceFinding(f"proof-{task_id}-{suffix}", f"proof-{suffix}", Severity.BLOCKER, "$receipts", message, expected, observed)


def evaluate_task_proof(
    proof: TaskProofContract,
    receipts: Sequence[EvaluatedReceipt],
    *,
    now_ns: int | None = None,
) -> TaskProofEvaluation:
    now_ns = now_ns or utc_ns()
    findings: list[EvidenceFinding] = []
    if not proof.minimum_receipts <= len(receipts) <= proof.maximum_receipts:
        findings.append(_proof_finding(proof.task_id, "receipt-count", "receipt count is outside contract bounds", [proof.minimum_receipts, proof.maximum_receipts], len(receipts)))
    identifiers = [item.receipt.receipt_id for item in receipts]
    if len(set(identifiers)) != len(identifiers):
        findings.append(_proof_finding(proof.task_id, "duplicate-receipts", "receipt IDs must be unique"))
    allowed = set(proof.artifact_contract_ids)
    for item in receipts:
        if item.evaluation.contract_id not in allowed:
            findings.append(_proof_finding(proof.task_id, "contract", "receipt uses an unaccepted artifact contract", sorted(allowed), item.evaluation.contract_id))
        if item.evaluation.decision is not Decision.PASS or item.receipt.decision is not Decision.PASS:
            findings.append(_proof_finding(proof.task_id, "decision", "all receipt evaluations must pass", "pass", item.evaluation.decision.value))
        if proof.require_verified and not item.receipt.verified:
            findings.append(_proof_finding(proof.task_id, "verified", "receipt is not verified", True, False))
        if proof.require_external and not item.receipt.external:
            findings.append(_proof_finding(proof.task_id, "external", "receipt is not externally produced", True, False))
        if proof.require_clean_source and not item.receipt.clean_source:
            findings.append(_proof_finding(proof.task_id, "clean-source", "receipt was not produced from clean source", True, False))
        if proof.require_real_environment and not item.receipt.real_environment:
            findings.append(_proof_finding(proof.task_id, "real-environment", "receipt was not produced in a real environment", True, False))
        age = now_ns - item.receipt.created_ns
        if age < 0 or age > proof.evidence_window_seconds * 1_000_000_000:
            findings.append(_proof_finding(proof.task_id, "freshness", "receipt falls outside the evidence window", proof.evidence_window_seconds, age // 1_000_000_000))
    dimensions = (
        ("producers", proof.distinct_producers, {item.receipt.producer_id for item in receipts}),
        ("environments", proof.distinct_environments, {item.receipt.environment_id for item in receipts}),
        ("hosts", proof.distinct_hosts, {item.evaluation.host_id for item in receipts}),
    )
    for name, minimum, values in dimensions:
        if len(values) < minimum:
            findings.append(_proof_finding(proof.task_id, f"distinct-{name}", f"insufficient distinct {name}", minimum, len(values)))
    if proof.authorities:
        represented = {item.operator_id for item in receipts if item.operator_id}
        missing = set(proof.authorities) - represented
        if missing:
            findings.append(_proof_finding(proof.task_id, "authorities", "required authorities are not represented", sorted(proof.authorities), sorted(represented)))
    decision = Decision.FAIL if findings else Decision.PASS
    return TaskProofEvaluation(proof.task_id, tuple(identifiers), tuple(findings), decision, now_ns)


def evaluate_catalog_coverage(spec: CampaignSpec, catalog: ContractCatalog) -> dict:
    task_ids = {item.task_id for item in spec.tasks}
    proof_ids = {item.task_id for item in catalog.task_contracts}
    required_formats = {value for task in spec.tasks for value in task.required_formats}
    contract_formats = {item.artifact_format for item in catalog.artifact_contracts}
    failures = []
    if catalog.policy_sha256 != spec.policy_sha256:
        failures.append("catalog policy digest differs from campaign")
    for task_id in sorted(task_ids - proof_ids):
        failures.append(f"task has no proof contract: {task_id}")
    for task_id in sorted(proof_ids - task_ids):
        failures.append(f"proof contract has no campaign task: {task_id}")
    for artifact_format in sorted(required_formats - contract_formats):
        failures.append(f"required format has no artifact contract: {artifact_format}")
    for task in spec.tasks:
        if task.task_id not in proof_ids:
            continue
        accepted = {catalog.artifact_contracts_by_id[item].artifact_format for item in catalog.task(task.task_id).artifact_contract_ids} if hasattr(catalog, "artifact_contracts_by_id") else {
            contract.artifact_format for contract in catalog.artifact_contracts if contract.contract_id in catalog.task(task.task_id).artifact_contract_ids
        }
        missing = set(task.required_formats) - accepted
        if missing:
            failures.append(f"{task.task_id} proof omits required formats: {sorted(missing)}")
    body = {
        "format": "foamcad.evidence-contract-coverage",
        "version": 1,
        "campaign_id": spec.campaign_id,
        "spec_sha256": spec.spec_sha256,
        "catalog_sha256": catalog.catalog_sha256,
        "task_count": len(task_ids),
        "proof_count": len(proof_ids),
        "required_format_count": len(required_formats),
        "contract_format_count": len(contract_formats),
        "failures": failures,
        "decision": "pass" if not failures else "fail",
    }
    return body | {"coverage_sha256": digest_value(body)}
