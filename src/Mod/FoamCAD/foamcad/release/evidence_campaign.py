# SPDX-License-Identifier: LGPL-2.1-or-later
"""Aggregate task-proof evaluations into gates, release candidates, and parity."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Mapping, Sequence

from .control import CampaignSpec, CampaignSnapshot, TaskState
from .evidence_contract import ContractCatalog, IndependenceDimension
from .evidence_evaluator import EvaluatedReceipt, TaskProofEvaluation
from .model import Decision, ReleaseDataError, digest_value, identifier, utc_ns, unique


class CampaignEvidenceError(ReleaseDataError):
    """Campaign proof inputs are inconsistent or incomplete."""


@dataclass(frozen=True)
class AggregateEvaluation:
    aggregate_id: str
    title: str
    required_tasks: int
    passed_tasks: int
    failed_tasks: tuple[str, ...]
    missing_tasks: tuple[str, ...]
    blocked_tasks: tuple[str, ...]
    decision: Decision

    @property
    def completion_percent(self) -> float:
        return round(100.0 * self.passed_tasks / self.required_tasks, 2) if self.required_tasks else 0.0

    def to_dict(self) -> dict:
        return {
            "aggregate_id": self.aggregate_id,
            "title": self.title,
            "required_tasks": self.required_tasks,
            "passed_tasks": self.passed_tasks,
            "failed_tasks": list(self.failed_tasks),
            "missing_tasks": list(self.missing_tasks),
            "blocked_tasks": list(self.blocked_tasks),
            "completion_percent": self.completion_percent,
            "decision": self.decision.value,
        }


@dataclass(frozen=True)
class IndependenceEvaluation:
    rule_id: str
    dimension: str
    minimum_distinct: int
    observed_values: tuple[str, ...]
    missing_tasks: tuple[str, ...]
    decision: Decision

    def to_dict(self) -> dict:
        return asdict(self) | {"decision": self.decision.value}


@dataclass(frozen=True)
class CampaignEvidenceEvaluation:
    campaign_id: str
    candidate_id: str
    source_revision: str
    spec_sha256: str
    catalog_sha256: str
    task_evaluations: tuple[TaskProofEvaluation, ...]
    aggregates: tuple[AggregateEvaluation, ...]
    independence: tuple[IndependenceEvaluation, ...]
    evaluated_ns: int
    decision: Decision

    @property
    def evaluation_sha256(self) -> str:
        return digest_value(self.to_dict(include_digest=False))

    def to_dict(self, *, include_digest: bool = True) -> dict:
        body = {
            "format": "foamcad.evidence-campaign-evaluation",
            "version": 1,
            "campaign_id": self.campaign_id,
            "candidate_id": self.candidate_id,
            "source_revision": self.source_revision,
            "spec_sha256": self.spec_sha256,
            "catalog_sha256": self.catalog_sha256,
            "task_evaluations": [item.to_dict() for item in self.task_evaluations],
            "aggregates": [item.to_dict() for item in self.aggregates],
            "independence": [item.to_dict() for item in self.independence],
            "evaluated_ns": self.evaluated_ns,
            "decision": self.decision.value,
        }
        return body | ({"evaluation_sha256": digest_value(body)} if include_digest else {})


def evaluate_aggregate(
    contract,
    evaluations: Mapping[str, TaskProofEvaluation],
    snapshot: CampaignSnapshot | None = None,
) -> AggregateEvaluation:
    passed = []
    failed = []
    missing = []
    blocked = []
    for task_id in contract.task_ids:
        evaluation = evaluations.get(task_id)
        if evaluation is None:
            missing.append(task_id)
        elif evaluation.decision is Decision.PASS:
            passed.append(task_id)
        else:
            failed.append(task_id)
        if snapshot is not None:
            state = snapshot.record(task_id).state
            if state in {TaskState.BLOCKED, TaskState.FAILED, TaskState.CANCELLED, TaskState.INVALIDATED}:
                blocked.append(task_id)
    enough = len(passed) >= contract.minimum_passed
    all_required = not missing and not failed if contract.require_all else True
    no_blockers = not blocked if contract.blockers_must_be_zero else True
    decision = Decision.PASS if enough and all_required and no_blockers else Decision.INCOMPLETE
    return AggregateEvaluation(
        contract.aggregate_id, contract.title, len(contract.task_ids), len(passed),
        tuple(failed), tuple(missing), tuple(blocked), decision,
    )


def _dimension_value(item: EvaluatedReceipt, dimension: IndependenceDimension) -> str:
    if dimension is IndependenceDimension.HOST:
        return item.evaluation.host_id
    if dimension is IndependenceDimension.ENVIRONMENT:
        return item.receipt.environment_id
    if dimension is IndependenceDimension.OPERATOR:
        return item.operator_id
    if dimension is IndependenceDimension.ORGANIZATION:
        return item.organization_id
    if dimension is IndependenceDimension.TOOLCHAIN:
        return item.toolchain_sha256
    if dimension is IndependenceDimension.ROOT:
        # Environment IDs are deliberately immutable fingerprints of a clean
        # root.  A distinct root therefore needs a distinct environment ID.
        return item.receipt.environment_id
    raise CampaignEvidenceError(f"unsupported independence dimension: {dimension}")


def evaluate_independence(
    catalog: ContractCatalog,
    receipts_by_task: Mapping[str, Sequence[EvaluatedReceipt]],
) -> tuple[IndependenceEvaluation, ...]:
    rows = []
    for ordinal, rule in enumerate(catalog.independence, 1):
        selected = []
        missing_tasks = []
        task_filter = set(rule.task_ids)
        format_filter = set(rule.formats)
        for task_id in sorted(task_filter):
            values = tuple(receipts_by_task.get(task_id, ()))
            if not values:
                missing_tasks.append(task_id)
            selected.extend(values)
        if format_filter:
            for values in receipts_by_task.values():
                selected.extend(item for item in values if item.receipt.artifact_format in format_filter)
        observed = tuple(sorted({value for item in selected if (value := _dimension_value(item, rule.dimension))}))
        decision = Decision.PASS if len(observed) >= rule.minimum_distinct and not missing_tasks else Decision.INCOMPLETE
        rows.append(IndependenceEvaluation(
            f"independence-{ordinal:02d}-{rule.dimension.value}", rule.dimension.value,
            rule.minimum_distinct, observed, tuple(missing_tasks), decision,
        ))
    return tuple(rows)


def evaluate_campaign_evidence(
    spec: CampaignSpec,
    catalog: ContractCatalog,
    task_evaluations: Sequence[TaskProofEvaluation],
    *,
    receipts_by_task: Mapping[str, Sequence[EvaluatedReceipt]] | None = None,
    snapshot: CampaignSnapshot | None = None,
    now_ns: int | None = None,
) -> CampaignEvidenceEvaluation:
    if catalog.policy_sha256 != spec.policy_sha256:
        raise CampaignEvidenceError("catalog policy digest differs from campaign")
    unique((item.task_id for item in task_evaluations), what="task evaluation IDs")
    known = {item.task_id for item in spec.tasks}
    unknown = {item.task_id for item in task_evaluations} - known
    if unknown:
        raise CampaignEvidenceError(f"task evaluations contain unknown tasks: {sorted(unknown)}")
    by_task = {item.task_id: item for item in task_evaluations}
    aggregates = tuple(evaluate_aggregate(item, by_task, snapshot) for item in catalog.aggregates)
    independence = evaluate_independence(catalog, receipts_by_task or {})
    hardened = next((item for item in aggregates if item.aggregate_id == "hardened-v1"), None)
    complete = hardened is not None and hardened.decision is Decision.PASS
    independent = all(item.decision is Decision.PASS for item in independence)
    decision = Decision.PASS if complete and independent else Decision.INCOMPLETE
    return CampaignEvidenceEvaluation(
        spec.campaign_id, spec.candidate_id, spec.source_revision, spec.spec_sha256,
        catalog.catalog_sha256, tuple(sorted(task_evaluations, key=lambda item: item.task_id)),
        aggregates, independence, now_ns or utc_ns(), decision,
    )


def campaign_dashboard(evaluation: CampaignEvidenceEvaluation) -> dict:
    gates = {item.aggregate_id: item.to_dict() for item in evaluation.aggregates if item.aggregate_id.startswith("gate-")}
    release_candidates = {item.aggregate_id: item.to_dict() for item in evaluation.aggregates if item.aggregate_id.startswith("rc")}
    stages = {item.aggregate_id: item.to_dict() for item in evaluation.aggregates if item.aggregate_id.startswith("stage-")}
    hardened = next(item for item in evaluation.aggregates if item.aggregate_id == "hardened-v1")
    blockers = sorted({task_id for item in evaluation.aggregates for task_id in (*item.failed_tasks, *item.blocked_tasks)})
    missing = sorted({task_id for item in evaluation.aggregates for task_id in item.missing_tasks})
    body = {
        "format": "foamcad.evidence-campaign-dashboard",
        "version": 1,
        "campaign_id": evaluation.campaign_id,
        "candidate_id": evaluation.candidate_id,
        "source_revision": evaluation.source_revision,
        "evaluation_sha256": evaluation.evaluation_sha256,
        "completion_percent": hardened.completion_percent,
        "passed_tasks": hardened.passed_tasks,
        "required_tasks": hardened.required_tasks,
        "gates": gates,
        "release_candidates": release_candidates,
        "stages": stages,
        "independence": [item.to_dict() for item in evaluation.independence],
        "blockers": blockers,
        "missing": missing,
        "decision": evaluation.decision.value,
    }
    return body | {"dashboard_sha256": digest_value(body)}
