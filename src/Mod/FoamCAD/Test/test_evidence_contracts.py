# SPDX-License-Identifier: LGPL-2.1-or-later
"""Evidence acceptance contract, compiler, evaluator, and custody tests."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from io import StringIO
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODULE = HERE.parent
if str(MODULE) not in sys.path:
    sys.path.insert(0, str(MODULE))
if str(MODULE / "Distribution") not in sys.path:
    sys.path.insert(0, str(MODULE / "Distribution"))

from compile_evidence_contracts import generated_schemas  # noqa: E402
from evidence_acceptance import main as acceptance_main  # noqa: E402
from foamcad.release.control import (  # noqa: E402
    CampaignSpec,
    EvidenceReceipt,
    RetryPolicy,
    TaskSpec,
    create_snapshot,
    lease,
    start,
)
from foamcad.release.control_codec import receipt_from_dict  # noqa: E402
from foamcad.release.control_store import CampaignStore  # noqa: E402
from foamcad.release.control_policy import ClosurePolicy, campaign_spec, hardened_v1_tasks  # noqa: E402
from foamcad.release.evidence_campaign import (  # noqa: E402
    CampaignEvidenceError,
    campaign_dashboard,
    evaluate_aggregate,
    evaluate_campaign_evidence,
    evaluate_independence,
)
from foamcad.release.evidence_bridge import (  # noqa: E402
    accept_artifact_into_campaign,
    evaluated_receipts_for_task,
    finish_task_with_contract,
)
from foamcad.release.evidence_contract import (  # noqa: E402
    AggregateContract,
    ArtifactContract,
    AttachmentRule,
    Binding,
    BindingRule,
    ContractCatalog,
    ContractError,
    FieldRule,
    IndependenceDimension,
    IndependenceRule,
    Operator,
    Severity,
    TaskProofContract,
    catalog_from_dict,
    contract_from_dict,
    proof_from_dict,
)
from foamcad.release.evidence_contract_policy import (  # noqa: E402
    FORMAT_SCHEMA_NAMES,
    MISSING_SCHEMA_NAMES,
    artifact_contracts,
    build_contract_catalog,
    compiled_contract_catalog,
    contract_inventory,
)
from foamcad.release.evidence_contract_store import ContractStoreError, EvidenceContractStore  # noqa: E402
from foamcad.release.evidence_evaluator import (  # noqa: E402
    ArtifactEvaluation,
    AttachmentObservation,
    EvaluatedReceipt,
    EvaluationContext,
    EvidenceFinding,
    TaskProofEvaluation,
    evaluate_artifact,
    evaluate_catalog_coverage,
    evaluate_task_proof,
    first_at,
    receipt_from_evaluation,
    values_at,
)
from foamcad.release.model import Decision, digest_file, digest_value  # noqa: E402
from foamcad.release.schemas import SCHEMAS, SchemaRegistry, audit_schema_directory  # noqa: E402


REVISION = "a" * 40
SHA_A = "a" * 64
SHA_B = "b" * 64
NOW = 1_800_000_000_000_000_000


def tiny_spec() -> CampaignSpec:
    return CampaignSpec(
        "contract-campaign", "candidate-one", REVISION, SHA_A,
        (
            TaskSpec("proof-one", "First proof", "baseline", "A", required_formats=("foamcad.test-one",)),
            TaskSpec("proof-two", "Second proof", "promotion", "I", ("proof-one",), ("foamcad.test-two",), external=True),
        ),
        NOW - 100,
    )


def base_contract(
    artifact_format: str = "foamcad.test-one",
    *,
    rules=(),
    bindings=(),
    attachments=(),
    external=False,
) -> ArtifactContract:
    return ArtifactContract(
        f"contract-{artifact_format.replace('.', '-')}", artifact_format, "test-schema",
        rules=tuple(rules), bindings=tuple(bindings), attachments=tuple(attachments),
        require_external_producer=external,
    )


def context(spec=None, **updates) -> EvaluationContext:
    spec = spec or tiny_spec()
    values = dict(
        producer_id="producer-one", environment_id="environment-one", host_id="host-one",
        now_ns=NOW, clean_source=True, real_environment=True,
    )
    values.update(updates)
    return EvaluationContext.for_campaign(spec, **values)


def artifact(artifact_format="foamcad.test-one", **updates):
    value = {
        "format": artifact_format, "version": 1, "candidate_id": "candidate-one",
        "source_revision": REVISION, "created_ns": NOW - 1_000_000_000,
        "decision": "pass", "failures": [],
    }
    value.update(updates)
    return value


def passing_evaluation(contract=None, ctx=None, value=None):
    contract = contract or base_contract()
    ctx = ctx or context()
    value = value or artifact(contract.artifact_format)
    return evaluate_artifact(value, contract, ctx)


def evaluated_receipt(
    receipt_id="receipt-one",
    *,
    contract=None,
    ctx=None,
    operator_id="",
    organization_id="",
    toolchain_sha256="",
):
    contract = contract or base_contract()
    ctx = ctx or context()
    evaluation = passing_evaluation(contract, ctx)
    receipt = receipt_from_evaluation(evaluation, ctx, receipt_id=receipt_id)
    return EvaluatedReceipt(receipt, evaluation, operator_id, organization_id, toolchain_sha256)


def run_cli(argv):
    output = StringIO()
    with redirect_stdout(output), redirect_stderr(output):
        return acceptance_main(argv)


class FieldRuleModelTests(unittest.TestCase):
    def test_minimum(self):
        value = FieldRule("minimum", "cycles", Operator.MINIMUM, 50)
        self.assertEqual(value.operator, Operator.MINIMUM)

    def test_operator_string_coerced(self):
        value = FieldRule("exists", "field", "exists")
        self.assertEqual(value.operator, Operator.EXISTS)

    def test_severity_string_coerced(self):
        value = FieldRule("exists", "field", Operator.EXISTS, severity="warning")
        self.assertEqual(value.severity, Severity.WARNING)

    def test_invalid_path_empty(self):
        with self.assertRaises(ContractError):
            FieldRule("rule", "", Operator.EXISTS)

    def test_invalid_path_double_dot(self):
        with self.assertRaises(ContractError):
            FieldRule("rule", "one..two", Operator.EXISTS)

    def test_invalid_path_character(self):
        with self.assertRaises(ContractError):
            FieldRule("rule", "one[two]", Operator.EXISTS)

    def test_wildcard_path(self):
        value = FieldRule("rule", "rows.*.decision", Operator.EQUALS, "pass")
        self.assertEqual(value.path, "rows.*.decision")

    def test_expected_required(self):
        with self.assertRaises(ContractError):
            FieldRule("rule", "field", Operator.EQUALS)

    def test_in_requires_sequence(self):
        with self.assertRaises(ContractError):
            FieldRule("rule", "field", Operator.IN, "pass")

    def test_minimum_requires_number(self):
        with self.assertRaises(ContractError):
            FieldRule("rule", "field", Operator.MINIMUM, "50")

    def test_minimum_rejects_bool(self):
        with self.assertRaises(ContractError):
            FieldRule("rule", "field", Operator.MINIMUM, True)

    def test_length_rejects_negative(self):
        with self.assertRaises(ContractError):
            FieldRule("rule", "field", Operator.LENGTH_MINIMUM, -1)

    def test_noncanonical_expected(self):
        with self.assertRaises(ContractError):
            FieldRule("rule", "field", Operator.EQUALS, object())

    def test_long_message(self):
        with self.assertRaises(ContractError):
            FieldRule("rule", "field", Operator.EXISTS, message="x" * 1001)

    def test_to_dict_is_portable(self):
        value = FieldRule("rule", "field", Operator.EQUALS, "expected", Severity.ERROR)
        self.assertEqual(value.to_dict()["operator"], "equals")
        self.assertEqual(value.to_dict()["severity"], "error")


class ContractModelTests(unittest.TestCase):
    def test_binding_requires_path(self):
        with self.assertRaises(ContractError):
            BindingRule(Binding.SOURCE_REVISION, ())

    def test_binding_path_unique(self):
        with self.assertRaises(Exception):
            BindingRule(Binding.SOURCE_REVISION, ("revision", "revision"))

    def test_attachment_size_bounds(self):
        with self.assertRaises(ContractError):
            AttachmentRule("log", "logs", 10, 1)

    def test_attachment_media_type(self):
        with self.assertRaises(ContractError):
            AttachmentRule("log", "logs", media_types=("text",))

    def test_attachment_digest_path(self):
        value = AttachmentRule("log", "logs", sha256_path="attachments.log.sha256")
        self.assertEqual(value.sha256_path, "attachments.log.sha256")

    def test_contract_digest_deterministic(self):
        value = base_contract()
        self.assertEqual(value.contract_sha256, value.contract_sha256)
        self.assertEqual(len(value.contract_sha256), 64)

    def test_contract_duplicate_rules(self):
        item = FieldRule("same", "field", Operator.EXISTS)
        with self.assertRaises(Exception):
            base_contract(rules=(item, item))

    def test_contract_duplicate_bindings(self):
        one = BindingRule(Binding.SOURCE_REVISION, ("revision",))
        two = BindingRule(Binding.SOURCE_REVISION, ("source_revision",))
        with self.assertRaises(Exception):
            base_contract(bindings=(one, two))

    def test_contract_duplicate_attachments(self):
        item = AttachmentRule("log", "logs")
        with self.assertRaises(Exception):
            base_contract(attachments=(item, item))

    def test_contract_requires_decision(self):
        with self.assertRaises(ContractError):
            ArtifactContract("contract", "foamcad.test", "test", allowed_decisions=())

    def test_contract_age_floor(self):
        with self.assertRaises(ContractError):
            ArtifactContract("contract", "foamcad.test", "test", maximum_age_seconds=1)

    def test_contract_round_trip(self):
        original = base_contract(
            rules=(FieldRule("rule", "field", Operator.EQUALS, True),),
            bindings=(BindingRule(Binding.SOURCE_REVISION, ("source_revision",)),),
            attachments=(AttachmentRule("log", "attachments.log", media_types=("text/plain",)),),
        )
        loaded = contract_from_dict(original.to_dict())
        self.assertEqual(loaded, original)

    def test_proof_receipt_bounds(self):
        with self.assertRaises(ContractError):
            TaskProofContract("task", ("contract",), 2, 1)

    def test_proof_distinct_bound(self):
        with self.assertRaises(ContractError):
            TaskProofContract("task", ("contract",), 1, distinct_hosts=2)

    def test_proof_round_trip(self):
        original = TaskProofContract("task", ("contract",), authorities=("qa",))
        self.assertEqual(proof_from_dict(original.to_dict()), original)

    def test_aggregate_requires_tasks(self):
        with self.assertRaises(ContractError):
            AggregateContract("aggregate", "Aggregate", (), 1)

    def test_aggregate_require_all_minimum(self):
        with self.assertRaises(ContractError):
            AggregateContract("aggregate", "Aggregate", ("one", "two"), 1, require_all=True)

    def test_independence_requires_filter(self):
        with self.assertRaises(ContractError):
            IndependenceRule(IndependenceDimension.HOST, 2)

    def test_catalog_unknown_contract(self):
        with self.assertRaises(ContractError):
            ContractCatalog("catalog", SHA_A, (base_contract(),), (TaskProofContract("task", ("missing",)),), ())

    def test_catalog_unknown_aggregate_task(self):
        contract = base_contract()
        proof = TaskProofContract("task", (contract.contract_id,))
        with self.assertRaises(ContractError):
            ContractCatalog("catalog", SHA_A, (contract,), (proof,), (AggregateContract("aggregate", "A", ("missing",), 1),))

    def test_catalog_lookup(self):
        contract = base_contract()
        proof = TaskProofContract("proof-one", (contract.contract_id,))
        catalog = ContractCatalog("catalog", SHA_A, (contract,), (proof,), (AggregateContract("aggregate", "A", ("proof-one",), 1),))
        self.assertEqual(catalog.artifact("foamcad.test-one"), contract)
        self.assertEqual(catalog.task("proof-one"), proof)

    def test_catalog_round_trip_and_digest(self):
        catalog = build_contract_catalog()
        loaded = catalog_from_dict(json.loads(json.dumps(catalog.to_dict())))
        self.assertEqual(loaded.catalog_sha256, catalog.catalog_sha256)
        self.assertEqual(loaded.to_dict(), catalog.to_dict())

    def test_catalog_digest_tamper(self):
        value = build_contract_catalog().to_dict()
        value["catalog_sha256"] = SHA_B
        with self.assertRaises(ContractError):
            catalog_from_dict(value)


class PathEvaluationTests(unittest.TestCase):
    def test_direct(self):
        self.assertEqual(values_at({"one": 2}, "one"), (2,))

    def test_nested(self):
        self.assertEqual(values_at({"one": {"two": 3}}, "one.two"), (3,))

    def test_array_index(self):
        self.assertEqual(values_at({"rows": [{"value": 4}]}, "rows.0.value"), (4,))

    def test_array_wildcard(self):
        value = {"rows": [{"value": 1}, {"value": 2}]}
        self.assertEqual(values_at(value, "rows.*.value"), (1, 2))

    def test_mapping_wildcard_is_sorted(self):
        value = {"rows": {"b": {"value": 2}, "a": {"value": 1}}}
        self.assertEqual(values_at(value, "rows.*.value"), (1, 2))

    def test_missing(self):
        self.assertEqual(values_at({}, "missing"), ())

    def test_first_at_fallback(self):
        self.assertEqual(first_at({"revision": REVISION}, ("source_revision", "revision")), REVISION)

    def test_first_at_contradiction(self):
        with self.assertRaises(ContractError):
            first_at({"revision": REVISION, "source_revision": "b" * 40}, ("revision", "source_revision"))


class ArtifactEvaluationTests(unittest.TestCase):
    def _decision(self, rule, value, **artifact_updates):
        contract = base_contract(rules=(rule,))
        return evaluate_artifact(artifact(**artifact_updates), contract, context()).decision

    def test_exists(self):
        self.assertEqual(self._decision(FieldRule("rule", "field", Operator.EXISTS), True, field=1), Decision.PASS)

    def test_absent(self):
        self.assertEqual(self._decision(FieldRule("rule", "field", Operator.ABSENT), True), Decision.PASS)

    def test_equals(self):
        self.assertEqual(self._decision(FieldRule("rule", "field", Operator.EQUALS, 2), True, field=2), Decision.PASS)

    def test_not_equals(self):
        self.assertEqual(self._decision(FieldRule("rule", "field", Operator.NOT_EQUALS, 2), True, field=3), Decision.PASS)

    def test_in(self):
        self.assertEqual(self._decision(FieldRule("rule", "field", Operator.IN, [1, 2]), True, field=2), Decision.PASS)

    def test_not_in(self):
        self.assertEqual(self._decision(FieldRule("rule", "field", Operator.NOT_IN, [1, 2]), True, field=3), Decision.PASS)

    def test_minimum(self):
        self.assertEqual(self._decision(FieldRule("rule", "field", Operator.MINIMUM, 2), True, field=2), Decision.PASS)

    def test_maximum(self):
        self.assertEqual(self._decision(FieldRule("rule", "field", Operator.MAXIMUM, 2), True, field=2), Decision.PASS)

    def test_length_minimum(self):
        self.assertEqual(self._decision(FieldRule("rule", "field", Operator.LENGTH_MINIMUM, 2), True, field=[1, 2]), Decision.PASS)

    def test_length_maximum(self):
        self.assertEqual(self._decision(FieldRule("rule", "field", Operator.LENGTH_MAXIMUM, 2), True, field=[1]), Decision.PASS)

    def test_empty(self):
        self.assertEqual(self._decision(FieldRule("rule", "field", Operator.EMPTY), True, field=[]), Decision.PASS)

    def test_nonempty(self):
        self.assertEqual(self._decision(FieldRule("rule", "field", Operator.NONEMPTY), True, field=[1]), Decision.PASS)

    def test_truthy(self):
        self.assertEqual(self._decision(FieldRule("rule", "field", Operator.TRUTHY), True, field=True), Decision.PASS)

    def test_falsey(self):
        self.assertEqual(self._decision(FieldRule("rule", "field", Operator.FALSEY), True, field=False), Decision.PASS)

    def test_matches(self):
        self.assertEqual(self._decision(FieldRule("rule", "field", Operator.MATCHES, r"a+"), True, field="aaa"), Decision.PASS)

    def test_sha256(self):
        self.assertEqual(self._decision(FieldRule("rule", "field", Operator.SHA256), True, field=SHA_A), Decision.PASS)

    def test_failed_rule_has_finding(self):
        contract = base_contract(rules=(FieldRule("minimum", "cycles", Operator.MINIMUM, 50),))
        result = evaluate_artifact(artifact(cycles=49), contract, context())
        self.assertEqual(result.decision, Decision.FAIL)
        self.assertEqual(result.findings[0].code, "field-rule-failed")

    def test_warning_does_not_fail(self):
        contract = base_contract(rules=(FieldRule("warning", "missing", Operator.EXISTS, severity=Severity.WARNING),))
        result = evaluate_artifact(artifact(), contract, context())
        self.assertEqual(result.decision, Decision.PASS)
        self.assertEqual(len(result.findings), 1)

    def test_format_mismatch(self):
        result = evaluate_artifact(artifact("foamcad.other"), base_contract(), context())
        self.assertEqual(result.decision, Decision.FAIL)

    def test_version_mismatch(self):
        result = evaluate_artifact(artifact(version=2), base_contract(), context())
        self.assertEqual(result.decision, Decision.FAIL)

    def test_decision_rejected(self):
        result = evaluate_artifact(artifact(decision="fail"), base_contract(), context())
        self.assertEqual(result.decision, Decision.FAIL)

    def test_bool_decision(self):
        result = evaluate_artifact(artifact(decision=True), base_contract(), context())
        self.assertEqual(result.decision, Decision.PASS)

    def test_failures_decision(self):
        value = artifact()
        value.pop("decision")
        result = evaluate_artifact(value, base_contract(), context())
        self.assertEqual(result.decision, Decision.PASS)

    def test_unknown_decision(self):
        value = artifact()
        value.pop("decision")
        value.pop("failures")
        result = evaluate_artifact(value, base_contract(), context())
        self.assertEqual(result.decision, Decision.FAIL)

    def test_source_binding(self):
        contract = base_contract(bindings=(BindingRule(Binding.SOURCE_REVISION, ("source_revision",)),))
        self.assertEqual(evaluate_artifact(artifact(), contract, context()).decision, Decision.PASS)

    def test_missing_binding(self):
        contract = base_contract(bindings=(BindingRule(Binding.SOURCE_REVISION, ("source_revision",)),))
        value = artifact()
        value.pop("source_revision")
        self.assertEqual(evaluate_artifact(value, contract, context()).decision, Decision.FAIL)

    def test_optional_binding(self):
        contract = base_contract(bindings=(BindingRule(Binding.SOURCE_REVISION, ("other_revision",), False),))
        self.assertEqual(evaluate_artifact(artifact(), contract, context()).decision, Decision.PASS)

    def test_binding_mismatch(self):
        contract = base_contract(bindings=(BindingRule(Binding.SOURCE_REVISION, ("source_revision",)),))
        self.assertEqual(evaluate_artifact(artifact(source_revision="b" * 40), contract, context()).decision, Decision.FAIL)

    def test_stale(self):
        old = NOW - 31 * 24 * 60 * 60 * 1_000_000_000
        self.assertEqual(evaluate_artifact(artifact(created_ns=old), base_contract(), context()).decision, Decision.FAIL)

    def test_future(self):
        self.assertEqual(evaluate_artifact(artifact(created_ns=NOW + 1), base_contract(), context()).decision, Decision.FAIL)

    def test_unclean_source(self):
        self.assertEqual(evaluate_artifact(artifact(), base_contract(), context(clean_source=False)).decision, Decision.FAIL)

    def test_simulated_environment(self):
        self.assertEqual(evaluate_artifact(artifact(), base_contract(), context(real_environment=False)).decision, Decision.FAIL)

    def test_external_required(self):
        contract = base_contract(external=True)
        self.assertEqual(evaluate_artifact(artifact(), contract, context(external=False)).decision, Decision.FAIL)

    def test_external_passes(self):
        contract = base_contract(external=True)
        self.assertEqual(evaluate_artifact(artifact(), contract, context(external=True)).decision, Decision.PASS)

    def test_evaluation_digest(self):
        result = passing_evaluation()
        self.assertEqual(len(result.evaluation_sha256), 64)
        self.assertEqual(result.to_dict()["evaluation_sha256"], result.evaluation_sha256)

    def test_receipt_from_failure_rejected(self):
        result = evaluate_artifact(artifact(decision="fail"), base_contract(), context())
        with self.assertRaises(ContractError):
            receipt_from_evaluation(result, context(), receipt_id="receipt")

    def test_receipt_from_evaluation(self):
        ctx = context(external=True)
        result = passing_evaluation(ctx=ctx)
        receipt = receipt_from_evaluation(result, ctx, receipt_id="receipt")
        self.assertTrue(receipt.verified)
        self.assertTrue(receipt.external)


class AttachmentEvaluationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.path = self.root / "log.txt"
        self.path.write_text("qualification log", "utf-8")
        self.observation = AttachmentObservation.inspect("log", self.path, "text/plain")

    def tearDown(self):
        self.temporary.cleanup()

    def test_inspection(self):
        self.assertEqual(self.observation.sha256, digest_file(self.path))
        self.assertEqual(self.observation.size, len("qualification log"))

    def test_missing_file(self):
        with self.assertRaises(ContractError):
            AttachmentObservation.inspect("log", self.root / "missing")

    def test_missing_required_attachment(self):
        contract = base_contract(attachments=(AttachmentRule("log", "attachments.log"),))
        self.assertEqual(evaluate_artifact(artifact(), contract, context()).decision, Decision.FAIL)

    def test_optional_attachment(self):
        contract = base_contract(attachments=(AttachmentRule("log", "attachments.log", required=False),))
        self.assertEqual(evaluate_artifact(artifact(), contract, context()).decision, Decision.PASS)

    def test_size_rejected(self):
        contract = base_contract(attachments=(AttachmentRule("log", "attachments.log", 100, 1000),))
        result = evaluate_artifact(artifact(), contract, context(), attachments=(self.observation,))
        self.assertEqual(result.decision, Decision.FAIL)

    def test_media_type_rejected(self):
        contract = base_contract(attachments=(AttachmentRule("log", "attachments.log", media_types=("application/json",)),))
        result = evaluate_artifact(artifact(), contract, context(), attachments=(self.observation,))
        self.assertEqual(result.decision, Decision.FAIL)

    def test_digest_passes(self):
        contract = base_contract(attachments=(AttachmentRule("log", "attachments.log", sha256_path="attachments.log.sha256"),))
        value = artifact(attachments={"log": {"sha256": self.observation.sha256}})
        result = evaluate_artifact(value, contract, context(), attachments=(self.observation,))
        self.assertEqual(result.decision, Decision.PASS)

    def test_digest_rejected(self):
        contract = base_contract(attachments=(AttachmentRule("log", "attachments.log", sha256_path="attachments.log.sha256"),))
        value = artifact(attachments={"log": {"sha256": SHA_A}})
        result = evaluate_artifact(value, contract, context(), attachments=(self.observation,))
        self.assertEqual(result.decision, Decision.FAIL)


class TaskProofTests(unittest.TestCase):
    def test_pass(self):
        item = evaluated_receipt()
        proof = TaskProofContract("proof-one", (item.evaluation.contract_id,))
        self.assertEqual(evaluate_task_proof(proof, (item,), now_ns=NOW).decision, Decision.PASS)

    def test_receipt_count(self):
        proof = TaskProofContract("proof-one", (base_contract().contract_id,))
        self.assertEqual(evaluate_task_proof(proof, (), now_ns=NOW).decision, Decision.FAIL)

    def test_duplicate_receipt(self):
        item = evaluated_receipt()
        proof = TaskProofContract("proof-one", (item.evaluation.contract_id,), 2)
        self.assertEqual(evaluate_task_proof(proof, (item, item), now_ns=NOW).decision, Decision.FAIL)

    def test_wrong_contract(self):
        item = evaluated_receipt()
        proof = TaskProofContract("proof-one", ("contract-other",))
        self.assertEqual(evaluate_task_proof(proof, (item,), now_ns=NOW).decision, Decision.FAIL)

    def test_unverified(self):
        item = evaluated_receipt()
        item = replace(item, receipt=replace(item.receipt, verified=False))
        proof = TaskProofContract("proof-one", (item.evaluation.contract_id,))
        self.assertEqual(evaluate_task_proof(proof, (item,), now_ns=NOW).decision, Decision.FAIL)

    def test_external_required(self):
        item = evaluated_receipt()
        proof = TaskProofContract("proof-one", (item.evaluation.contract_id,), require_external=True)
        self.assertEqual(evaluate_task_proof(proof, (item,), now_ns=NOW).decision, Decision.FAIL)

    def test_clean_required(self):
        item = evaluated_receipt()
        item = replace(item, receipt=replace(item.receipt, clean_source=False))
        proof = TaskProofContract("proof-one", (item.evaluation.contract_id,))
        self.assertEqual(evaluate_task_proof(proof, (item,), now_ns=NOW).decision, Decision.FAIL)

    def test_environment_required(self):
        item = evaluated_receipt()
        item = replace(item, receipt=replace(item.receipt, real_environment=False))
        proof = TaskProofContract("proof-one", (item.evaluation.contract_id,))
        self.assertEqual(evaluate_task_proof(proof, (item,), now_ns=NOW).decision, Decision.FAIL)

    def test_stale_receipt(self):
        item = evaluated_receipt()
        old = NOW - 31 * 24 * 60 * 60 * 1_000_000_000
        item = replace(item, receipt=replace(item.receipt, created_ns=old))
        proof = TaskProofContract("proof-one", (item.evaluation.contract_id,))
        self.assertEqual(evaluate_task_proof(proof, (item,), now_ns=NOW).decision, Decision.FAIL)

    def test_distinct_producers(self):
        one = evaluated_receipt("one")
        two = evaluated_receipt("two")
        proof = TaskProofContract("proof-one", (one.evaluation.contract_id,), 2, distinct_producers=2)
        self.assertEqual(evaluate_task_proof(proof, (one, two), now_ns=NOW).decision, Decision.FAIL)

    def test_distinct_hosts_pass(self):
        one = evaluated_receipt("one", ctx=context(host_id="host-one"))
        two = evaluated_receipt("two", ctx=context(host_id="host-two", producer_id="producer-two", environment_id="environment-two"))
        proof = TaskProofContract("proof-one", (one.evaluation.contract_id,), 2, distinct_producers=2, distinct_environments=2, distinct_hosts=2)
        self.assertEqual(evaluate_task_proof(proof, (one, two), now_ns=NOW).decision, Decision.PASS)

    def test_authority(self):
        item = evaluated_receipt(operator_id="qa")
        proof = TaskProofContract("proof-one", (item.evaluation.contract_id,), authorities=("qa",))
        self.assertEqual(evaluate_task_proof(proof, (item,), now_ns=NOW).decision, Decision.PASS)

    def test_missing_authority(self):
        item = evaluated_receipt(operator_id="release")
        proof = TaskProofContract("proof-one", (item.evaluation.contract_id,), authorities=("qa",))
        self.assertEqual(evaluate_task_proof(proof, (item,), now_ns=NOW).decision, Decision.FAIL)


class PolicyCompilerTests(unittest.TestCase):
    def setUp(self):
        self.policy = ClosurePolicy()
        self.tasks = hardened_v1_tasks(self.policy)
        self.catalog = build_contract_catalog(self.policy)

    def test_all_tasks_covered(self):
        self.assertEqual({item.task_id for item in self.tasks}, {item.task_id for item in self.catalog.task_contracts})

    def test_all_formats_covered(self):
        required = {value for task in self.tasks for value in task.required_formats}
        self.assertEqual(required, {item.artifact_format for item in self.catalog.artifact_contracts})

    def test_all_formats_have_schemas(self):
        required = {value for task in self.tasks for value in task.required_formats}
        self.assertTrue(required <= set(FORMAT_SCHEMA_NAMES))

    def test_counts(self):
        inventory = contract_inventory(self.policy)
        self.assertEqual(inventory["artifact_contracts"], 48)
        self.assertEqual(inventory["task_contracts"], 162)
        self.assertEqual(inventory["aggregates"], 24)

    def test_external_task_contracts(self):
        by_task = {item.task_id: item for item in self.catalog.task_contracts}
        for task in self.tasks:
            self.assertEqual(by_task[task.task_id].require_external, task.external, task.task_id)

    def test_manual_authorities(self):
        by_task = {item.task_id: item for item in self.catalog.task_contracts}
        for task in self.tasks:
            if task.manual:
                self.assertEqual(by_task[task.task_id].authorities, task.authorities)

    def test_gate_aggregates(self):
        gates = {item.aggregate_id for item in self.catalog.aggregates if item.aggregate_id.startswith("gate-")}
        self.assertEqual(gates, {f"gate-{value.lower()}" for value in "ABCDEFGHI"})

    def test_release_candidate_aggregates(self):
        ids = {item.aggregate_id for item in self.catalog.aggregates}
        self.assertTrue({"rc1-functional", "rc2-certification", "rc3-release", "hardened-v1"} <= ids)

    def test_package_export_journeys_remain_external(self):
        by_task = {item.task_id: item for item in self.catalog.task_contracts}
        integration = [task for task in self.tasks if task.task_id.startswith("integration-") and task.task_id != "integration-campaign"]
        self.assertEqual(len(integration), 3)
        self.assertTrue(all(by_task[item.task_id].require_external for item in integration))

    def test_soak_threshold(self):
        contract = self.catalog.artifact("foamcad.release-soak")
        rules = {item.rule_id: item for item in contract.rules}
        self.assertEqual(rules["cycles"].expected, 50)
        self.assertEqual(rules["duration"].expected, 28800)

    def test_release_soak_runner_shape_passes_its_compiled_contract(self):
        policy = {
            "name": "foamcad-release-duration",
            "qualification_class": "release",
            "command": ["FoamCADCmd", "qualification_soak_probe.py"],
            "duration_s": 28800,
            "cycle_timeout_s": 900,
            "minimum_cycles": 50,
            "maximum_failures": 0,
            "sample_interval_s": 1.0,
            "max_working_set_bytes": 8 * 1024**3,
            "max_handle_count": 10000,
            "max_child_count": 32,
            "require_deterministic_artifacts": True,
            "artifact_globs": ["result.brep", "result.json"],
            "expected_markers": ["[PASS] qualification soak deterministic geometry"],
            "forbidden_markers": ["[FAIL]"],
            "output_limit_bytes": 8 * 1024**2,
        }
        cycle = {
            "index": 1,
            "command": ["FoamCADCmd", "qualification_soak_probe.py"],
            "workspace": "cycle-000001",
            "started_ns": NOW - 30_000_000_000,
            "finished_ns": NOW - 29_000_000_000,
            "returncode": 0,
            "timed_out": False,
            "limit_violation": "",
            "stdout_bytes": 4,
            "stderr_bytes": 0,
            "stdout_sha256": SHA_A,
            "stderr_sha256": SHA_B,
            "output_tail": "PASS",
            "samples": [{
                "time_ns": NOW - 30_000_000_000,
                "working_set_bytes": 1024,
                "handle_count": 10,
                "child_count": 0,
            }],
            "sample_summary": {
                "count": 1,
                "peak_working_set_bytes": 1024,
                "peak_handle_count": 10,
                "peak_child_count": 0,
            },
            "artifacts": [{"path": "result.json", "size": 2, "sha256": SHA_A}],
            "artifact_set_sha256": SHA_B,
            "missing_markers": [],
            "forbidden_markers": [],
            "failures": [],
            "status": "pass",
        }
        cycles = [
            {
                **cycle,
                "index": index,
                "workspace": f"cycle-{index:06d}",
                "started_ns": cycle["started_ns"] + index,
                "finished_ns": cycle["finished_ns"] + index,
            }
            for index in range(1, 51)
        ]
        value = {
            "format": "foamcad.release-soak",
            "version": 1,
            "policy": policy,
            "policy_sha256": SHA_A,
            "sut_sha256": SHA_B,
            "sut_changed_at": [],
            "started_ns": NOW - 28_800_000_000_000,
            "finished_ns": NOW,
            "cycles": cycles,
            "summary": {
                "required_duration_s": 28800,
                "elapsed_s": 28800.0,
                "minimum_cycles": 50,
                "completed_cycles": 50,
                "passed_cycles": 50,
                "failed_cycles": 0,
                "peak_working_set_bytes": 1024,
                "peak_handle_count": 10,
                "deterministic_artifacts": True,
            },
            "failures": [],
            "status": "pass",
            "soak_sha256": SHA_A,
        }
        schemas = SchemaRegistry(MODULE / "Resources" / "schemas")
        self.assertEqual(schemas.validate(value), ())
        contract = self.catalog.artifact("foamcad.release-soak")
        self.assertEqual(
            evaluate_artifact(value, contract, context(), schemas=schemas).decision,
            Decision.PASS,
        )

    def test_repetition_threshold(self):
        contract = self.catalog.artifact("foamcad.corpus-repetitions")
        rules = {item.rule_id: item for item in contract.rules}
        self.assertEqual(rules["repetitions"].expected, 3)

    def test_scope_catalog_passes_its_compiled_contract(self):
        spec = campaign_spec("candidate", REVISION, policy=self.policy, created_ns=NOW)
        body = {
            "format": "foamcad.scope-catalog",
            "version": 1,
            "candidate_id": "candidate",
            "source_revision": REVISION,
            "claims": [
                {
                    "capability_id": f"operation-{index:03d}",
                    "public_name": f"Operation {index:03d}",
                    "status": "certified",
                    "profile": "all",
                    "limit_text": "",
                    "evidence_ids": [f"matrix:operation-{index:03d}"],
                }
                for index in range(127)
            ],
            "failures": [],
        }
        value = body | {"catalog_sha256": digest_value(body)}
        schemas = SchemaRegistry(MODULE / "Resources" / "schemas")
        self.assertEqual(schemas.validate(value), ())
        contract = self.catalog.artifact("foamcad.scope-catalog")
        self.assertEqual(contract.allowed_decisions, ("pass",))
        self.assertEqual(
            evaluate_artifact(value, contract, context(spec), schemas=schemas).decision,
            Decision.PASS,
        )

    def test_migration_threshold(self):
        contract = self.catalog.artifact("foamcad.migration-campaign")
        rules = {item.rule_id: item for item in contract.rules}
        self.assertEqual(rules["cells"].expected, 30)

    def test_recovery_threshold(self):
        contract = self.catalog.artifact("foamcad.recovery-campaign")
        rules = {item.rule_id: item for item in contract.rules}
        self.assertEqual(rules["cells"].expected, 27)

    def test_integration_threshold(self):
        contract = self.catalog.artifact("foamcad.integration-campaign")
        rules = {item.rule_id: item for item in contract.rules}
        self.assertEqual(rules["journeys"].expected, 3)

    def test_compiled_resource_matches(self):
        path = MODULE / "Resources" / "evidence-contract-catalog.json"
        self.assertEqual(json.loads(path.read_text("utf-8")), compiled_contract_catalog())

    def test_contract_paths_exist_in_registered_schemas(self):
        root = MODULE / "Resources" / "schemas"
        for contract in self.catalog.artifact_contracts:
            schema = json.loads((root / f"{contract.schema_name}.schema.json").read_text("utf-8"))
            properties = set(schema.get("properties", {}))
            for field_rule in contract.rules:
                self.assertIn(field_rule.path.split(".")[0], properties, f"{contract.artifact_format}: {field_rule.path}")
            for binding in contract.bindings:
                self.assertTrue(any(path.split(".")[0] in properties for path in binding.paths), f"{contract.artifact_format}: {binding.binding.value}")

    def test_generated_schemas_match(self):
        for filename, expected in generated_schemas().items():
            path = MODULE / "Resources" / "schemas" / filename
            self.assertEqual(json.loads(path.read_text("utf-8")), expected, filename)

    def test_policy_change_changes_catalog(self):
        changed = build_contract_catalog(ClosurePolicy(include_product_integration=False))
        self.assertNotEqual(changed.catalog_sha256, self.catalog.catalog_sha256)
        self.assertEqual(len(changed.task_contracts), 158)

    def test_coverage_passes(self):
        spec = campaign_spec("candidate", REVISION, policy=self.policy, created_ns=NOW)
        self.assertEqual(evaluate_catalog_coverage(spec, self.catalog)["decision"], "pass")

    def test_coverage_policy_mismatch(self):
        spec = campaign_spec("candidate", REVISION, policy=self.policy, created_ns=NOW)
        changed = replace(self.catalog, policy_sha256=SHA_B)
        self.assertEqual(evaluate_catalog_coverage(spec, changed)["decision"], "fail")


class CampaignEvaluationTests(unittest.TestCase):
    def setUp(self):
        self.spec = tiny_spec()
        one = base_contract("foamcad.test-one")
        two = base_contract("foamcad.test-two", external=True)
        self.catalog = ContractCatalog(
            "catalog", SHA_A, (one, two),
            (
                TaskProofContract("proof-one", (one.contract_id,)),
                TaskProofContract("proof-two", (two.contract_id,), require_external=True),
            ),
            (
                AggregateContract("gate-a", "Gate A", ("proof-one",), 1),
                AggregateContract("gate-i", "Gate I", ("proof-two",), 1),
                AggregateContract("rc1-functional", "RC1", ("proof-one",), 1),
                AggregateContract("rc3-release", "RC3", ("proof-two",), 1),
                AggregateContract("hardened-v1", "Hardened", ("proof-one", "proof-two"), 2),
            ),
        )

    def evaluation(self, task_id, decision=Decision.PASS):
        return TaskProofEvaluation(task_id, (f"receipt-{task_id}",), (), decision, NOW)

    def test_aggregate_missing(self):
        result = evaluate_aggregate(self.catalog.aggregates[-1], {"proof-one": self.evaluation("proof-one")})
        self.assertEqual(result.decision, Decision.INCOMPLETE)
        self.assertEqual(result.missing_tasks, ("proof-two",))

    def test_aggregate_pass(self):
        values = {task: self.evaluation(task) for task in ("proof-one", "proof-two")}
        result = evaluate_aggregate(self.catalog.aggregates[-1], values)
        self.assertEqual(result.decision, Decision.PASS)
        self.assertEqual(result.completion_percent, 100.0)

    def test_campaign_incomplete_without_independence(self):
        values = (self.evaluation("proof-one"), self.evaluation("proof-two"))
        result = evaluate_campaign_evidence(self.spec, self.catalog, values, now_ns=NOW)
        self.assertEqual(result.decision, Decision.PASS)

    def test_campaign_missing(self):
        result = evaluate_campaign_evidence(self.spec, self.catalog, (self.evaluation("proof-one"),), now_ns=NOW)
        self.assertEqual(result.decision, Decision.INCOMPLETE)

    def test_unknown_task(self):
        with self.assertRaises(CampaignEvidenceError):
            evaluate_campaign_evidence(self.spec, self.catalog, (self.evaluation("unknown"),), now_ns=NOW)

    def test_policy_mismatch(self):
        with self.assertRaises(CampaignEvidenceError):
            evaluate_campaign_evidence(self.spec, replace(self.catalog, policy_sha256=SHA_B), (), now_ns=NOW)

    def test_dashboard(self):
        values = (self.evaluation("proof-one"), self.evaluation("proof-two"))
        evaluation = evaluate_campaign_evidence(self.spec, self.catalog, values, now_ns=NOW)
        dashboard = campaign_dashboard(evaluation)
        self.assertEqual(dashboard["completion_percent"], 100.0)
        self.assertEqual(dashboard["decision"], "pass")
        self.assertEqual(len(dashboard["dashboard_sha256"]), 64)

    def test_independence_host(self):
        catalog = replace(self.catalog, independence=(IndependenceRule(IndependenceDimension.HOST, 2, task_ids=("proof-one",)),))
        one = evaluated_receipt("one", ctx=context(self.spec, host_id="host-one"))
        two = evaluated_receipt("two", ctx=context(self.spec, host_id="host-two", producer_id="producer-two", environment_id="environment-two"))
        result = evaluate_independence(catalog, {"proof-one": (one, two)})
        self.assertEqual(result[0].decision, Decision.PASS)

    def test_independence_missing_task(self):
        catalog = replace(self.catalog, independence=(IndependenceRule(IndependenceDimension.HOST, 2, task_ids=("proof-one",)),))
        result = evaluate_independence(catalog, {})
        self.assertEqual(result[0].decision, Decision.INCOMPLETE)


class ContractStoreTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.store = EvidenceContractStore(self.root / "store")
        self.catalog = build_contract_catalog(ClosurePolicy(include_product_integration=False))
        self.store.initialize(self.catalog, created_ns=NOW)
        self.artifact = self.root / "artifact.json"
        self.artifact.write_text(json.dumps(artifact("foamcad.source-baseline", clean=True, dirty_paths=[])), "utf-8")

    def tearDown(self):
        self.temporary.cleanup()

    def test_initialize_audit(self):
        audit = self.store.audit()
        self.assertEqual(audit["decision"], "pass")
        self.assertEqual(audit["artifacts"], 0)

    def test_duplicate_initialize(self):
        with self.assertRaises(ContractStoreError):
            self.store.initialize(self.catalog)

    def test_load_catalog(self):
        self.assertEqual(self.store.load_catalog().catalog_sha256, self.catalog.catalog_sha256)

    def test_import_artifact(self):
        record = self.store.put_artifact(self.artifact, artifact_format="foamcad.source-baseline")
        self.assertEqual(record["sha256"], digest_file(self.artifact))
        self.assertEqual(self.store.audit()["decision"], "pass")

    def test_import_idempotent(self):
        one = self.store.put_artifact(self.artifact, artifact_format="foamcad.source-baseline")
        two = self.store.put_artifact(self.artifact, artifact_format="foamcad.source-baseline")
        self.assertEqual(one["sha256"], two["sha256"])
        self.assertEqual(self.store.audit()["artifacts"], 1)

    def test_import_unknown_format(self):
        with self.assertRaises(ContractError):
            self.store.put_artifact(self.artifact, artifact_format="foamcad.unknown")

    def test_import_missing(self):
        with self.assertRaises(ContractStoreError):
            self.store.put_artifact(self.root / "missing", artifact_format="foamcad.source-baseline")

    def test_store_evaluation(self):
        record = self.store.put_artifact(self.artifact, artifact_format="foamcad.source-baseline")
        contract = self.catalog.artifact("foamcad.source-baseline")
        ctx = context(campaign_spec("candidate-one", REVISION, policy=ClosurePolicy(include_product_integration=False), created_ns=NOW), now_ns=NOW)
        value = artifact("foamcad.source-baseline", clean=True, dirty_paths=[])
        evaluation = evaluate_artifact(value, contract, ctx, artifact_sha256=record["sha256"])
        stored = self.store.put_evaluation(evaluation.to_dict())
        self.assertEqual(stored["evaluation_sha256"], evaluation.evaluation_sha256)
        self.assertEqual(self.store.audit()["evaluations"], 1)

    def test_store_evaluation_requires_artifact(self):
        evaluation = passing_evaluation()
        with self.assertRaises(ContractStoreError):
            self.store.put_evaluation(evaluation.to_dict())

    def test_store_evaluation_tamper(self):
        value = passing_evaluation().to_dict()
        value["decision"] = "fail"
        with self.assertRaises(ContractStoreError):
            self.store.put_evaluation(value)

    def test_index_tamper_detected(self):
        value = json.loads(self.store.index_path.read_text("utf-8"))
        value["sequence"] += 1
        self.store.index_path.write_text(json.dumps(value), "utf-8")
        self.assertEqual(self.store.audit()["decision"], "fail")

    def test_event_tamper_detected(self):
        rows = self.store.events_path.read_text("utf-8").splitlines()
        value = json.loads(rows[0])
        value["kind"] = "tampered"
        self.store.events_path.write_text(json.dumps(value) + "\n", "utf-8")
        self.assertEqual(self.store.audit()["decision"], "fail")

    def test_artifact_tamper_detected(self):
        record = self.store.put_artifact(self.artifact, artifact_format="foamcad.source-baseline")
        path = self.store.root / record["path"]
        path.write_text("tampered", "utf-8")
        self.assertEqual(self.store.audit()["decision"], "fail")

    def test_lock_exclusion(self):
        with self.store.lock(owner="one"):
            with self.assertRaises(ContractStoreError):
                with self.store.lock(owner="two"):
                    pass

    def test_recover_no_lock(self):
        self.assertEqual(self.store.recover_lock(), {"recovered": False, "reason": "no-lock"})

    def test_recover_fresh_lock_rejected(self):
        self.store.lock_path.write_text(json.dumps({"owner": "test"}), "utf-8")
        with self.assertRaises(ContractStoreError):
            self.store.recover_lock(minimum_age_seconds=3600)

    def test_recover_stale_lock(self):
        self.store.lock_path.write_text(json.dumps({"owner": "test"}), "utf-8")
        old = time.time() - 7200
        os.utime(self.store.lock_path, (old, old))
        self.assertTrue(self.store.recover_lock(minimum_age_seconds=3600)["recovered"])


class CampaignBridgeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.spec = CampaignSpec(
            "bridge-campaign", "candidate-one", REVISION, SHA_A,
            (TaskSpec("documentation", "Documentation", "operations", "I", required_formats=("foamcad.documentation-audit",), capabilities=("python",)),),
            NOW - 10,
        )
        contract = ArtifactContract(
            "contract-documentation", "foamcad.documentation-audit", "documentation-audit",
            rules=(
                FieldRule("tutorials", "tutorials_validated", Operator.EQUALS, True),
                FieldRule("support", "support_procedures_validated", Operator.EQUALS, True),
                FieldRule("failures", "failures", Operator.EMPTY),
            ),
            bindings=(
                BindingRule(Binding.SOURCE_REVISION, ("source_revision",)),
                BindingRule(Binding.CANDIDATE_ID, ("candidate_id",)),
            ),
        )
        proof = TaskProofContract("documentation", (contract.contract_id,))
        self.catalog = ContractCatalog(
            "bridge-catalog", SHA_A, (contract,), (proof,),
            (AggregateContract("hardened-v1", "Hardened", ("documentation",), 1),),
        )
        self.campaign_store = CampaignStore(self.root / "campaign")
        snapshot = create_snapshot(self.spec, now_ns=NOW)
        self.campaign_store.initialize(self.spec, snapshot)
        snapshot = self.campaign_store.update(
            lambda spec, current: lease(
                spec, current, "documentation", worker_id="worker-one",
                worker_environment_sha256=SHA_A, nonce_sha256=SHA_B,
                worker_capabilities=("python",), now_ns=NOW + 1,
            ), actor="scheduler",
        )
        lease_sha = snapshot.record("documentation").lease.lease_sha256
        self.campaign_store.update(
            lambda spec, current: start(spec, current, "documentation", lease_sha, actor="worker", now_ns=NOW + 2),
            actor="worker",
        )
        self.evidence_store = EvidenceContractStore(self.root / "evidence")
        self.evidence_store.initialize(self.catalog, created_ns=NOW)
        self.artifact = self.root / "documentation.json"
        self.artifact.write_text(json.dumps({
            "format": "foamcad.documentation-audit", "version": 1,
            "candidate_id": "candidate-one", "source_revision": REVISION,
            "created_ns": NOW - 1, "decision": "pass",
            "tutorials_validated": True, "support_procedures_validated": True,
            "failures": [],
        }), "utf-8")
        self.context = EvaluationContext.for_campaign(
            self.spec, producer_id="producer-one", environment_id="environment-one",
            host_id="host-one", now_ns=NOW + 3, clean_source=True,
            real_environment=True,
        )

    def tearDown(self):
        self.temporary.cleanup()

    def accept(self):
        return accept_artifact_into_campaign(
            self.campaign_store, self.evidence_store, self.catalog,
            "documentation", self.artifact, self.context,
            schemas=SchemaRegistry(MODULE / "Resources" / "schemas"),
            receipt_id="receipt-documentation", actor="worker",
        )

    def test_accept_links_all_digests(self):
        accepted = self.accept()
        self.assertEqual(accepted.receipt.evaluation_sha256, accepted.evaluation.evaluation_sha256)
        self.assertEqual(accepted.receipt.contract_sha256, self.catalog.artifact("foamcad.documentation-audit").contract_sha256)
        self.assertEqual(accepted.receipt.catalog_sha256, self.catalog.catalog_sha256)
        self.assertEqual(accepted.receipt.attachment_sha256, digest_file(self.artifact))
        self.assertEqual(self.evidence_store.audit()["decision"], "pass")
        self.assertEqual(self.campaign_store.audit()["decision"], "pass")

    def test_receipt_codec_preserves_contract_links(self):
        receipt = self.accept().receipt
        self.assertEqual(receipt_from_dict(receipt.to_dict()), receipt)

    def test_finish_with_contract(self):
        accepted = self.accept()
        proof, generation = finish_task_with_contract(
            self.campaign_store, self.catalog, "documentation",
            {accepted.evaluation.evaluation_sha256: accepted.evaluation},
            host_by_receipt={accepted.receipt.receipt_id: "host-one"},
            actor="worker", detail="contract satisfied", now_ns=NOW + 4,
        )
        self.assertEqual(proof.decision, Decision.PASS)
        self.assertGreater(generation, accepted.campaign_generation)
        self.assertEqual(self.campaign_store.load_snapshot().record("documentation").state.value, "passed")

    def test_finish_rejects_missing_evaluation(self):
        accepted = self.accept()
        with self.assertRaises(ContractError):
            finish_task_with_contract(
                self.campaign_store, self.catalog, "documentation", {},
                host_by_receipt={accepted.receipt.receipt_id: "host-one"},
                actor="worker", detail="invalid", now_ns=NOW + 4,
            )

    def test_finish_rejects_host_mismatch(self):
        accepted = self.accept()
        with self.assertRaises(ContractError):
            finish_task_with_contract(
                self.campaign_store, self.catalog, "documentation",
                {accepted.evaluation.evaluation_sha256: accepted.evaluation},
                host_by_receipt={accepted.receipt.receipt_id: "host-two"},
                actor="worker", detail="invalid", now_ns=NOW + 4,
            )

    def test_accept_rejects_context_policy(self):
        with self.assertRaises(ContractError):
            accept_artifact_into_campaign(
                self.campaign_store, self.evidence_store, self.catalog,
                "documentation", self.artifact, replace(self.context, policy_sha256=SHA_B),
                schemas=SchemaRegistry(MODULE / "Resources" / "schemas"),
                receipt_id="receipt", actor="worker",
            )

    def test_accept_rejects_failing_artifact(self):
        value = json.loads(self.artifact.read_text("utf-8"))
        value["tutorials_validated"] = False
        self.artifact.write_text(json.dumps(value), "utf-8")
        with self.assertRaises(ContractError):
            self.accept()

    def test_evaluated_receipts_requires_host(self):
        accepted = self.accept()
        with self.assertRaises(ContractError):
            evaluated_receipts_for_task(
                "documentation", (accepted.receipt,),
                {accepted.evaluation.evaluation_sha256: accepted.evaluation},
                host_by_receipt={},
            )


class SchemaAndCliTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def test_schema_directory_audit(self):
        self.assertEqual(audit_schema_directory(MODULE / "Resources" / "schemas"), ())

    def test_new_schemas_registered(self):
        formats = {item.artifact_format for item in SCHEMAS}
        self.assertTrue(set(MISSING_SCHEMA_NAMES) <= formats)
        self.assertIn("foamcad.evidence-contract-catalog", formats)

    def test_catalog_schema_validation(self):
        registry = SchemaRegistry(MODULE / "Resources" / "schemas")
        value = compiled_contract_catalog()
        self.assertEqual(registry.validate(value), ())

    def test_cli_catalog(self):
        output = self.root / "catalog.json"
        self.assertEqual(run_cli(["catalog", "--output", str(output)]), 0)
        self.assertEqual(json.loads(output.read_text("utf-8")), compiled_contract_catalog())

    def test_cli_inventory(self):
        output = self.root / "inventory.json"
        self.assertEqual(run_cli(["inventory", "--output", str(output)]), 0)
        self.assertEqual(json.loads(output.read_text("utf-8"))["task_contracts"], 162)

    def test_cli_coverage(self):
        output = self.root / "coverage.json"
        result = run_cli([
            "coverage", "--candidate", "candidate", "--revision", REVISION,
            "--output", str(output),
        ])
        self.assertEqual(result, 0)
        self.assertEqual(json.loads(output.read_text("utf-8"))["decision"], "pass")

    def test_cli_store_lifecycle(self):
        store = self.root / "store"
        self.assertEqual(run_cli(["store-init", "--store", str(store)]), 0)
        audit = self.root / "audit.json"
        self.assertEqual(run_cli(["store-audit", "--store", str(store), "--store-output", str(audit)]), 0)
        self.assertEqual(json.loads(audit.read_text("utf-8"))["decision"], "pass")

    def test_cli_error_is_nonzero(self):
        self.assertEqual(run_cli(["store-audit", "--store", str(self.root / "missing")]), 1)


if __name__ == "__main__":
    unittest.main()
