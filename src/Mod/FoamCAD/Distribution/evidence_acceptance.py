# SPDX-License-Identifier: LGPL-2.1-or-later
"""Compile and evaluate Hardened-V1 production evidence contracts."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODULE = HERE.parent
if str(MODULE) not in sys.path:
    sys.path.insert(0, str(MODULE))

from foamcad.release.control_policy import ClosurePolicy, campaign_spec  # noqa: E402
from foamcad.release.control_store import CampaignStore  # noqa: E402
from foamcad.release.evidence_bridge import (  # noqa: E402
    accept_artifact_into_campaign,
    finish_task_with_contract,
)
from foamcad.release.evidence_contract import catalog_from_dict  # noqa: E402
from foamcad.release.evidence_contract_policy import (  # noqa: E402
    build_contract_catalog,
    compiled_contract_catalog,
    contract_inventory,
)
from foamcad.release.evidence_contract_store import EvidenceContractStore  # noqa: E402
from foamcad.release.evidence_evaluator import (  # noqa: E402
    EvaluationContext,
    evaluate_artifact,
    evaluate_catalog_coverage,
    evaluation_from_dict,
)
from foamcad.release.model import atomic_json, digest_file, load_json  # noqa: E402
from foamcad.release.schemas import SchemaRegistry  # noqa: E402


def _write(value: dict, output: Path | None) -> None:
    if output is not None:
        atomic_json(output, value)
    print(json.dumps(value, indent=2, sort_keys=True))


def _policy(args) -> ClosurePolicy:
    return ClosurePolicy(
        build_hosts=tuple(args.build_host) if getattr(args, "build_host", None) else ("windows-host-a", "windows-host-b"),
        linux_worker_required=bool(getattr(args, "linux_worker_required", False)),
        predecessor_versions=tuple(args.predecessor) if getattr(args, "predecessor", None) else ("1.0.0",),
        migration_fixtures=tuple(args.migration_fixture) if getattr(args, "migration_fixture", None) else ("minimal", "representative", "adversarial"),
        include_completed_soak=not bool(getattr(args, "omit_soak", False)),
        include_product_integration=not bool(getattr(args, "omit_integration", False)),
    )


def _load_catalog(path: Path | None, policy: ClosurePolicy):
    if path is None:
        return build_contract_catalog(policy)
    value = load_json(path)
    if not isinstance(value, dict):
        raise ValueError("catalog must be a JSON object")
    return catalog_from_dict(value)


def command_catalog(args) -> int:
    value = compiled_contract_catalog(_policy(args))
    _write(value, args.output)
    return 0


def command_inventory(args) -> int:
    value = contract_inventory(_policy(args))
    _write(value, args.output)
    return 0 if value["artifact_contracts"] and value["task_contracts"] else 1


def command_coverage(args) -> int:
    policy = _policy(args)
    spec = campaign_spec(args.candidate, args.revision, campaign_id=args.campaign, policy=policy)
    catalog = _load_catalog(args.catalog, policy)
    value = evaluate_catalog_coverage(spec, catalog)
    _write(value, args.output)
    return 0 if value["decision"] == "pass" else 1


def command_evaluate(args) -> int:
    policy = _policy(args)
    spec = campaign_spec(args.candidate, args.revision, campaign_id=args.campaign, policy=policy)
    catalog = _load_catalog(args.catalog, policy)
    artifact = load_json(args.artifact)
    if not isinstance(artifact, dict):
        raise ValueError("artifact must be a JSON object")
    actual_format = "CycloneDX" if artifact.get("bomFormat") == "CycloneDX" else artifact.get("format")
    contract = catalog.artifact(actual_format)
    context = EvaluationContext.for_campaign(
        spec,
        producer_id=args.producer,
        environment_id=args.environment,
        host_id=args.host,
        operator_id=args.operator,
        organization_id=args.organization,
        toolchain_sha256=args.toolchain_sha256,
        external=args.external,
        clean_source=args.clean_source,
        real_environment=args.real_environment,
    )
    schemas = SchemaRegistry(args.schemas) if args.schemas else None
    evaluation = evaluate_artifact(
        artifact, contract, context, schemas=schemas,
        artifact_sha256=digest_file(args.artifact),
    )
    value = {
        "format": "foamcad.evidence-acceptance-result",
        "version": 1,
        "campaign_id": spec.campaign_id,
        "candidate_id": spec.candidate_id,
        "source_revision": spec.source_revision,
        "spec_sha256": spec.spec_sha256,
        "catalog_sha256": catalog.catalog_sha256,
        "artifact": str(args.artifact.resolve()),
        "evaluation": evaluation.to_dict(),
        "decision": evaluation.decision.value,
    }
    _write(value, args.output)
    return 0 if value["decision"] == "pass" else 1


def command_store_init(args) -> int:
    catalog = _load_catalog(args.catalog, _policy(args))
    value = EvidenceContractStore(args.store).initialize(catalog, owner=args.owner)
    _write(value, args.output)
    return 0 if value["decision"] == "pass" else 1


def command_store_import(args) -> int:
    value = EvidenceContractStore(args.store).put_artifact(args.artifact, artifact_format=args.artifact_format, owner=args.owner)
    _write(value, args.output)
    return 0


def command_store_evaluation(args) -> int:
    value = load_json(args.evaluation)
    if isinstance(value, dict) and "evaluation" in value:
        value = value["evaluation"]
    if not isinstance(value, dict):
        raise ValueError("evaluation must be a JSON object")
    record = EvidenceContractStore(args.store).put_evaluation(value, owner=args.owner)
    _write(record, args.output)
    return 0


def command_store_audit(args) -> int:
    value = EvidenceContractStore(args.store).audit()
    _write(value, args.output)
    return 0 if value["decision"] == "pass" else 1


def command_store_recover(args) -> int:
    value = EvidenceContractStore(args.store).recover_lock(minimum_age_seconds=args.minimum_age_seconds)
    _write(value, args.output)
    return 0


def command_campaign_accept(args) -> int:
    campaign = CampaignStore(args.campaign_store)
    evidence = EvidenceContractStore(args.evidence_store)
    spec = campaign.load_spec()
    catalog = evidence.load_catalog()
    context = EvaluationContext.for_campaign(
        spec, producer_id=args.producer, environment_id=args.environment,
        host_id=args.host, operator_id=args.operator,
        organization_id=args.organization, toolchain_sha256=args.toolchain_sha256,
        external=args.external, clean_source=args.clean_source,
        real_environment=args.real_environment,
    )
    accepted = accept_artifact_into_campaign(
        campaign, evidence, catalog, args.task, args.artifact, context,
        schemas=SchemaRegistry(args.schemas), receipt_id=args.receipt,
        actor=args.actor, expected_generation=args.expected_generation,
    )
    _write(accepted.to_dict(), args.output)
    return 0


def command_campaign_finish(args) -> int:
    campaign = CampaignStore(args.campaign_store)
    evidence = EvidenceContractStore(args.evidence_store)
    catalog = evidence.load_catalog()
    snapshot = campaign.load_snapshot()
    record = snapshot.record(args.task)
    evaluations = {}
    hosts = {}
    operators = {}
    organizations = {}
    toolchains = {}
    for receipt_id in record.receipt_ids:
        receipt = snapshot.receipt(receipt_id)
        value = evidence.load_evaluation(receipt.evaluation_sha256)
        evaluation = evaluation_from_dict(value)
        evaluations[evaluation.evaluation_sha256] = evaluation
        hosts[receipt_id] = evaluation.host_id
        operators[receipt_id] = evaluation.operator_id
        organizations[receipt_id] = evaluation.organization_id
        toolchains[receipt_id] = evaluation.toolchain_sha256
    proof, generation = finish_task_with_contract(
        campaign, catalog, args.task, evaluations, host_by_receipt=hosts,
        operator_by_receipt=operators, organization_by_receipt=organizations,
        toolchain_by_receipt=toolchains, actor=args.actor, detail=args.detail,
        expected_generation=args.expected_generation,
    )
    value = {
        "format": "foamcad.contracted-task-finish", "version": 1,
        "task_id": args.task, "proof": proof.to_dict(),
        "campaign_generation": generation, "decision": "pass",
    }
    _write(value, args.output)
    return 0


def _policy_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--build-host", action="append", default=[])
    parser.add_argument("--linux-worker-required", action="store_true")
    parser.add_argument("--predecessor", action="append", default=[])
    parser.add_argument("--migration-fixture", action="append", default=[])
    parser.add_argument("--omit-soak", action="store_true")
    parser.add_argument("--omit-integration", action="store_true")


def _campaign_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--campaign", default="hardened-v1")
    parser.add_argument("--catalog", type=Path)
    _policy_arguments(parser)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    subparsers = parser.add_subparsers(dest="command", required=True)

    catalog = subparsers.add_parser("catalog", help="compile the portable evidence contract catalog")
    catalog.add_argument("--output", type=Path)
    _policy_arguments(catalog)
    catalog.set_defaults(func=command_catalog)

    inventory = subparsers.add_parser("inventory", help="summarize evidence contract coverage")
    inventory.add_argument("--output", type=Path)
    _policy_arguments(inventory)
    inventory.set_defaults(func=command_inventory)

    coverage = subparsers.add_parser("coverage", help="audit catalog coverage against a campaign")
    coverage.add_argument("--output", type=Path)
    _campaign_arguments(coverage)
    coverage.set_defaults(func=command_coverage)

    evaluate = subparsers.add_parser("evaluate", help="evaluate one artifact without mutating campaign state")
    evaluate.add_argument("artifact", type=Path)
    evaluate.add_argument("--artifact-output", dest="output", type=Path)
    _campaign_arguments(evaluate)
    evaluate.add_argument("--schemas", type=Path)
    evaluate.add_argument("--producer", required=True)
    evaluate.add_argument("--environment", required=True)
    evaluate.add_argument("--host", required=True)
    evaluate.add_argument("--operator", default="")
    evaluate.add_argument("--organization", default="")
    evaluate.add_argument("--toolchain-sha256", default="")
    evaluate.add_argument("--external", action="store_true")
    evaluate.add_argument("--clean-source", action="store_true")
    evaluate.add_argument("--real-environment", action="store_true")
    evaluate.set_defaults(func=command_evaluate)

    initialize = subparsers.add_parser("store-init", help="initialize an evidence custody store")
    initialize.add_argument("--store", type=Path, required=True)
    initialize.add_argument("--catalog", type=Path)
    initialize.add_argument("--owner", default="initializer")
    initialize.add_argument("--store-output", dest="output", type=Path)
    _policy_arguments(initialize)
    initialize.set_defaults(func=command_store_init)

    store_import = subparsers.add_parser("store-import", help="import an artifact into digest-addressed custody")
    store_import.add_argument("--store", type=Path, required=True)
    store_import.add_argument("--artifact", type=Path, required=True)
    store_import.add_argument("--artifact-format", required=True)
    store_import.add_argument("--owner", default="importer")
    store_import.add_argument("--store-output", dest="output", type=Path)
    store_import.set_defaults(func=command_store_import)

    store_evaluation = subparsers.add_parser("store-evaluation", help="store a passing or failing immutable evaluation")
    store_evaluation.add_argument("--store", type=Path, required=True)
    store_evaluation.add_argument("--evaluation", type=Path, required=True)
    store_evaluation.add_argument("--owner", default="evaluator")
    store_evaluation.add_argument("--store-output", dest="output", type=Path)
    store_evaluation.set_defaults(func=command_store_evaluation)

    audit = subparsers.add_parser("store-audit", help="audit catalog, custody, index, and event chain")
    audit.add_argument("--store", type=Path, required=True)
    audit.add_argument("--store-output", dest="output", type=Path)
    audit.set_defaults(func=command_store_audit)

    recover = subparsers.add_parser("store-recover", help="remove a verified stale store lock")
    recover.add_argument("--store", type=Path, required=True)
    recover.add_argument("--minimum-age-seconds", type=int, default=3600)
    recover.add_argument("--store-output", dest="output", type=Path)
    recover.set_defaults(func=command_store_recover)

    accept = subparsers.add_parser("campaign-accept", help="evaluate, custody, and attach one contracted artifact")
    accept.add_argument("--campaign-store", type=Path, required=True)
    accept.add_argument("--evidence-store", type=Path, required=True)
    accept.add_argument("--schemas", type=Path, required=True)
    accept.add_argument("--task", required=True)
    accept.add_argument("--artifact", type=Path, required=True)
    accept.add_argument("--receipt", required=True)
    accept.add_argument("--producer", required=True)
    accept.add_argument("--environment", required=True)
    accept.add_argument("--host", required=True)
    accept.add_argument("--operator", default="")
    accept.add_argument("--organization", default="")
    accept.add_argument("--toolchain-sha256", default="")
    accept.add_argument("--external", action="store_true")
    accept.add_argument("--clean-source", action="store_true")
    accept.add_argument("--real-environment", action="store_true")
    accept.add_argument("--actor", default="evidence-importer")
    accept.add_argument("--expected-generation", type=int)
    accept.add_argument("--accept-output", dest="output", type=Path)
    accept.set_defaults(func=command_campaign_accept)

    finish = subparsers.add_parser("campaign-finish", help="prove all attached receipts and finish a task")
    finish.add_argument("--campaign-store", type=Path, required=True)
    finish.add_argument("--evidence-store", type=Path, required=True)
    finish.add_argument("--task", required=True)
    finish.add_argument("--detail", default="evidence contract satisfied")
    finish.add_argument("--actor", default="evidence-importer")
    finish.add_argument("--expected-generation", type=int)
    finish.add_argument("--finish-output", dest="output", type=Path)
    finish.set_defaults(func=command_campaign_finish)
    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except Exception as exc:  # noqa: BLE001 - CLI emits a stable failure envelope
        print(json.dumps({"error": type(exc).__name__, "message": str(exc)}, sort_keys=True), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
