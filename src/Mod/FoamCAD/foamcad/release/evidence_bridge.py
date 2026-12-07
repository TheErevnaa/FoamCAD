# SPDX-License-Identifier: LGPL-2.1-or-later
"""Bind semantic evidence acceptance to durable campaign state.

The bridge keeps the ordering fail-safe: evaluate first, place immutable bytes
and the evaluation in custody second, import the campaign attachment third,
then append the receipt to campaign state.  A failure can leave extra immutable
custody data, but can never leave an accepted receipt without its proof bytes.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Mapping, Sequence

from .control import EvidenceReceipt, attach_receipt, pass_task
from .control_store import CampaignStore
from .evidence_contract import ContractCatalog, ContractError
from .evidence_contract_store import EvidenceContractStore
from .evidence_evaluator import (
    ArtifactEvaluation,
    AttachmentObservation,
    EvaluatedReceipt,
    EvaluationContext,
    TaskProofEvaluation,
    evaluate_artifact,
    evaluate_task_proof,
    receipt_from_evaluation,
)
from .model import Decision, digest_file, load_json, utc_ns
from .schemas import SchemaRegistry


@dataclass(frozen=True)
class AcceptedEvidence:
    task_id: str
    artifact_path: str
    artifact_custody: Mapping[str, Any]
    evaluation_custody: Mapping[str, Any]
    campaign_attachment: Mapping[str, Any]
    evaluation: ArtifactEvaluation
    receipt: EvidenceReceipt
    campaign_generation: int

    def to_dict(self) -> dict:
        return {
            "format": "foamcad.contracted-evidence-acceptance",
            "version": 1,
            "task_id": self.task_id,
            "artifact_path": self.artifact_path,
            "artifact_custody": dict(self.artifact_custody),
            "evaluation_custody": dict(self.evaluation_custody),
            "campaign_attachment": dict(self.campaign_attachment),
            "evaluation": self.evaluation.to_dict(),
            "receipt": self.receipt.to_dict(),
            "campaign_generation": self.campaign_generation,
            "decision": "pass",
        }


def accept_artifact_into_campaign(
    campaign_store: CampaignStore,
    evidence_store: EvidenceContractStore,
    catalog: ContractCatalog,
    task_id: str,
    artifact_path: str | Path,
    context: EvaluationContext,
    *,
    schemas: SchemaRegistry,
    receipt_id: str,
    actor: str,
    attachments: Sequence[AttachmentObservation] = (),
    expected_generation: int | None = None,
) -> AcceptedEvidence:
    spec = campaign_store.load_spec()
    if context.candidate_id != spec.candidate_id or context.source_revision != spec.source_revision:
        raise ContractError("evaluation context differs from campaign candidate or revision")
    if context.policy_sha256 != spec.policy_sha256 or context.spec_sha256 != spec.spec_sha256:
        raise ContractError("evaluation context differs from campaign policy or specification")
    if catalog.policy_sha256 != spec.policy_sha256:
        raise ContractError("evidence catalog differs from campaign policy")
    task = spec.task(task_id)
    path = Path(artifact_path).resolve()
    value = load_json(path)
    if not isinstance(value, Mapping):
        raise ContractError("evidence artifact must be a JSON object")
    actual_format = "CycloneDX" if value.get("bomFormat") == "CycloneDX" else value.get("format")
    if actual_format not in task.required_formats:
        raise ContractError(f"artifact format {actual_format!r} is not accepted by {task_id}")
    contract = catalog.artifact(str(actual_format))
    evaluation = evaluate_artifact(
        value, contract, context, schemas=schemas, attachments=attachments,
        artifact_sha256=digest_file(path),
    )
    if evaluation.decision is not Decision.PASS:
        raise ContractError(f"artifact failed contract evaluation with {len(evaluation.findings)} finding(s)")

    artifact_custody = evidence_store.put_artifact(path, artifact_format=contract.artifact_format, owner=actor)
    evaluation_custody = evidence_store.put_evaluation(evaluation.to_dict(), owner=actor)
    campaign_attachment = campaign_store.import_attachment(path, expected_sha256=evaluation.artifact_sha256)
    receipt = receipt_from_evaluation(evaluation, context, receipt_id=receipt_id)
    receipt = replace(
        receipt,
        attachment_sha256=campaign_attachment.sha256,
        evaluation_sha256=evaluation.evaluation_sha256,
        contract_sha256=contract.contract_sha256,
        catalog_sha256=catalog.catalog_sha256,
    )
    snapshot = campaign_store.update(
        lambda loaded_spec, current: attach_receipt(
            loaded_spec, current, task_id, receipt, actor=actor, now_ns=context.now_ns,
        ),
        actor=actor,
        expected_generation=expected_generation,
    )
    return AcceptedEvidence(
        task_id, str(path), artifact_custody, evaluation_custody,
        campaign_attachment.to_dict(), evaluation, receipt, snapshot.generation,
    )


def evaluated_receipts_for_task(
    task_id: str,
    receipts: Sequence[EvidenceReceipt],
    evaluations: Mapping[str, ArtifactEvaluation],
    *,
    host_by_receipt: Mapping[str, str],
    operator_by_receipt: Mapping[str, str] | None = None,
    organization_by_receipt: Mapping[str, str] | None = None,
    toolchain_by_receipt: Mapping[str, str] | None = None,
) -> tuple[EvaluatedReceipt, ...]:
    operator_by_receipt = operator_by_receipt or {}
    organization_by_receipt = organization_by_receipt or {}
    toolchain_by_receipt = toolchain_by_receipt or {}
    result = []
    for receipt in receipts:
        if not receipt.evaluation_sha256 or receipt.evaluation_sha256 not in evaluations:
            raise ContractError(f"receipt {receipt.receipt_id} has no available contract evaluation")
        evaluation = evaluations[receipt.evaluation_sha256]
        host = host_by_receipt.get(receipt.receipt_id)
        if not host or host != evaluation.host_id:
            raise ContractError(f"receipt {receipt.receipt_id} host metadata differs from evaluation")
        result.append(EvaluatedReceipt(
            receipt, evaluation,
            operator_by_receipt.get(receipt.receipt_id, ""),
            organization_by_receipt.get(receipt.receipt_id, ""),
            toolchain_by_receipt.get(receipt.receipt_id, ""),
        ))
    return tuple(result)


def finish_task_with_contract(
    campaign_store: CampaignStore,
    catalog: ContractCatalog,
    task_id: str,
    evaluations: Mapping[str, ArtifactEvaluation],
    *,
    host_by_receipt: Mapping[str, str],
    actor: str,
    detail: str,
    operator_by_receipt: Mapping[str, str] | None = None,
    organization_by_receipt: Mapping[str, str] | None = None,
    toolchain_by_receipt: Mapping[str, str] | None = None,
    expected_generation: int | None = None,
    now_ns: int | None = None,
) -> tuple[TaskProofEvaluation, int]:
    now_ns = now_ns or utc_ns()
    spec = campaign_store.load_spec()
    snapshot = campaign_store.load_snapshot()
    if expected_generation is not None and snapshot.generation != expected_generation:
        raise ContractError("campaign generation changed before contracted finish")
    record = snapshot.record(task_id)
    if record.lease is None:
        raise ContractError("contracted task has no active lease")
    receipts = tuple(snapshot.receipt(receipt_id) for receipt_id in record.receipt_ids)
    evaluated = evaluated_receipts_for_task(
        task_id, receipts, evaluations, host_by_receipt=host_by_receipt,
        operator_by_receipt=operator_by_receipt,
        organization_by_receipt=organization_by_receipt,
        toolchain_by_receipt=toolchain_by_receipt,
    )
    proof = catalog.task(task_id)
    proof_evaluation = evaluate_task_proof(proof, evaluated, now_ns=now_ns)
    if proof_evaluation.decision is not Decision.PASS:
        raise ContractError(f"task proof failed with {len(proof_evaluation.findings)} finding(s)")
    updated = campaign_store.update(
        lambda loaded_spec, current: pass_task(
            loaded_spec, current, task_id, record.lease.lease_sha256,
            detail=detail, actor=actor, now_ns=now_ns,
        ),
        actor=actor,
        expected_generation=snapshot.generation,
    )
    return proof_evaluation, updated.generation
