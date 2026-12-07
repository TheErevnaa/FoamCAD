# SPDX-License-Identifier: LGPL-2.1-or-later
"""External journey protocol and RC aggregation tests."""

from __future__ import annotations

import unittest

from foamcad.release.candidate import (
    CandidateError,
    RequirementResult,
    aggregate,
    hardened_v1_requirements,
)
from foamcad.release.integration import (
    AssertionResult,
    IntegrationError,
    Journey,
    JourneyStep,
    Product,
    ProductEnvironment,
    StepResponse,
    make_request,
    reference_journeys,
    validate_response,
)
from foamcad.release.model import (
    Approval,
    Decision,
    EvidenceRef,
    Finding,
    Provenance,
    Requirement,
    Severity,
    digest_value,
)


ZERO = "0" * 64
ONE = "1" * 64


def environment(product=Product.FOAMCAD, *, double=False, production=True, versions=(1,)):
    return ProductEnvironment(
        product, "2026.1", f"{product.value.lower()}-lab", ZERO, tuple(versions),
        "Product owner", production, double,
    )


def provenance(clean=True):
    return Provenance("abcdef1", not clean, "standard", "win11", ZERO, ZERO, ONE, 1)


class TestIntegrationContracts(unittest.TestCase):
    def setUp(self):
        self.journey = reference_journeys()[0]
        self.step = self.journey.steps[0]
        self.env = environment()
        self.request = make_request(
            self.journey, self.step, self.env, {"foamcad.package": ZERO}, nonce="n-1"
        )

    def response(self, *, env=None, request_sha=None, outputs=None, assertions=None):
        return StepResponse(
            request_sha or self.request.request_sha256, env or self.env,
            outputs or {"foamcad.export-validation": ONE},
            assertions or tuple(AssertionResult(item, True, True) for item in self.step.assertions),
            1, 2, ZERO,
        )

    def test_reference_set_contains_exactly_four_unique_journeys(self):
        journeys = reference_journeys()
        self.assertEqual(len(journeys), 4)
        self.assertEqual(len({item.journey_id for item in journeys}), 4)

    def test_every_journey_is_digest_stable(self):
        for journey in reference_journeys():
            self.assertEqual(len(journey.contract_sha256), 64)
            self.assertEqual(journey.contract_sha256, digest_value(journey.to_dict()))

    def test_environment_requires_pinned_version(self):
        with self.assertRaises(IntegrationError):
            ProductEnvironment(Product.FOAMCAD, "latest", "env", ZERO, (1,), "owner", True)

    def test_test_double_is_not_qualified_environment(self):
        self.assertFalse(environment(double=True).qualified_environment)

    def test_nonproduction_environment_is_not_qualified(self):
        self.assertFalse(environment(production=False).qualified_environment)

    def test_journey_rejects_duplicate_step_ids(self):
        with self.assertRaises(IntegrationError):
            Journey("bad", 1, (self.step, self.step), "duplicate")

    def test_journey_rejects_unavailable_input_dependency(self):
        bad = JourneyStep("bad", Product.FOAMAGENT, "agent", ("missing",), ("out",), ("assert",))
        with self.assertRaises(IntegrationError):
            Journey("bad", 1, (bad,), "bad dependency")

    def test_request_is_bound_to_contract_environment_inputs_and_nonce(self):
        value = self.request.to_dict()
        self.assertEqual(value["contract_sha256"], self.journey.contract_sha256)
        self.assertEqual(value["environment_id"], self.env.environment_id)
        self.assertEqual(len(value["request_sha256"]), 64)

    def test_request_rejects_wrong_product(self):
        with self.assertRaises(IntegrationError):
            make_request(self.journey, self.step, environment(Product.FOAMAGENT), {"foamcad.package": ZERO}, nonce="n")

    def test_request_rejects_unsupported_contract_version(self):
        with self.assertRaises(IntegrationError):
            make_request(self.journey, self.step, environment(versions=(2,)), {"foamcad.package": ZERO}, nonce="n")

    def test_request_rejects_missing_or_extra_inputs(self):
        with self.assertRaises(IntegrationError):
            make_request(self.journey, self.step, self.env, {}, nonce="n")
        with self.assertRaises(IntegrationError):
            make_request(self.journey, self.step, self.env, {"foamcad.package": ZERO, "extra": ONE}, nonce="n")

    def test_valid_response_passes_contract_validation(self):
        response = self.response()
        self.assertEqual(response.decision, Decision.PASS)
        self.assertEqual(validate_response(self.step, self.request, response), ())

    def test_failed_assertion_fails_response(self):
        results = tuple(AssertionResult(item, item != self.step.assertions[0], False) for item in self.step.assertions)
        self.assertEqual(self.response(assertions=results).decision, Decision.FAIL)

    def test_double_response_is_blocked_and_rejected(self):
        response = self.response(env=environment(double=True))
        self.assertEqual(response.decision, Decision.BLOCKED)
        self.assertTrue(any("test double" in item for item in validate_response(self.step, self.request, response)))

    def test_response_request_digest_must_match(self):
        errors = validate_response(self.step, self.request, self.response(request_sha=ONE))
        self.assertIn("response is not bound to this request", errors)

    def test_response_environment_must_match(self):
        other = ProductEnvironment(Product.FOAMCAD, "2026.1", "other", ZERO, (1,), "owner", True)
        errors = validate_response(self.step, self.request, self.response(env=other))
        self.assertIn("response came from a different environment", errors)

    def test_response_output_set_is_exact(self):
        errors = validate_response(self.step, self.request, self.response(outputs={"extra": ZERO}))
        self.assertTrue(any("output set differs" in item for item in errors))

    def test_response_assertion_set_is_exact(self):
        errors = validate_response(
            self.step, self.request,
            self.response(assertions=(AssertionResult("other", True, True),)),
        )
        self.assertIn("assertion set differs from contract", errors)


class TestCandidateAggregation(unittest.TestCase):
    def setUp(self):
        self.requirements = (
            Requirement("A.ONE", "One", "A", ("foamcad.one",), ("qa",)),
            Requirement("I.TWO", "Two", "I", ("foamcad.two",), ("release",), external=True),
        )
        self.evidence = (
            EvidenceRef("ev-one", "records/one.json", ZERO, "foamcad.one", 1, ZERO),
            EvidenceRef("ev-two", "records/two.json", ONE, "foamcad.two", 1, ZERO),
        )
        self.results = (
            RequirementResult("A.ONE", Decision.PASS, ("ev-one",)),
            RequirementResult("I.TWO", Decision.PASS, ("ev-two",)),
        )

    def test_hardened_requirements_cover_gates_a_through_i(self):
        requirements = hardened_v1_requirements()
        self.assertEqual({item.gate for item in requirements}, set("ABCDEFGHI"))
        self.assertGreaterEqual(len(requirements), 16)

    def test_missing_result_is_incomplete(self):
        report = aggregate("rc", provenance(), self.requirements, self.results[:1], self.evidence)
        self.assertEqual(report.decision, Decision.INCOMPLETE)
        missing = next(item for item in report.requirements if item.requirement_id == "I.TWO")
        self.assertEqual(missing.status, Decision.INCOMPLETE)

    def test_missing_required_evidence_format_is_incomplete(self):
        wrong = (RequirementResult("A.ONE", Decision.PASS, ("ev-two",)), self.results[1])
        report = aggregate("rc", provenance(), self.requirements, wrong, self.evidence)
        self.assertEqual(report.requirements[0].status, Decision.INCOMPLETE)

    def test_unknown_evidence_id_fails(self):
        bad = (RequirementResult("A.ONE", Decision.PASS, ("unknown",)), self.results[1])
        report = aggregate("rc", provenance(), self.requirements, bad, self.evidence)
        self.assertEqual(report.requirements[0].status, Decision.FAIL)
        self.assertEqual(report.decision, Decision.FAIL)

    def test_blocking_finding_overrides_pass(self):
        finding = Finding("SEC-1", Severity.HIGH, "Bad", "Detail")
        bad = (RequirementResult("A.ONE", Decision.PASS, ("ev-one",), (finding,)), self.results[1])
        report = aggregate("rc", provenance(), self.requirements, bad, self.evidence)
        self.assertEqual(report.decision, Decision.FAIL)

    def test_dirty_provenance_blocks_even_with_all_results(self):
        report = aggregate("rc", provenance(clean=False), self.requirements, self.results, self.evidence)
        self.assertEqual(report.decision, Decision.BLOCKED)

    def test_missing_approvals_keeps_complete_candidate_incomplete(self):
        report = aggregate("rc", provenance(), self.requirements, self.results, self.evidence)
        self.assertEqual(report.decision, Decision.INCOMPLETE)

    def test_approvals_must_bind_exact_subject(self):
        wrong = Approval("qa", ZERO, Decision.PASS, "Q", 1)
        wrong2 = Approval("release", ZERO, Decision.PASS, "R", 1)
        report = aggregate("rc", provenance(), self.requirements, self.results, self.evidence, (wrong, wrong2))
        self.assertEqual(report.decision, Decision.INCOMPLETE)

    def test_unexpected_requirement_result_is_refused(self):
        extra = (*self.results, RequirementResult("X.EXTRA", Decision.PASS, ()))
        with self.assertRaises(CandidateError):
            aggregate("rc", provenance(), self.requirements, extra, self.evidence)

    def test_gate_failure_precedes_other_incomplete_gate(self):
        failed = (
            RequirementResult("A.ONE", Decision.FAIL, ("ev-one",)),
            RequirementResult("I.TWO", Decision.INCOMPLETE, ()),
        )
        report = aggregate("rc", provenance(), self.requirements, failed, self.evidence)
        self.assertEqual(report.decision, Decision.FAIL)

    def test_report_digest_covers_decision_body(self):
        report = aggregate("rc", provenance(), self.requirements, self.results, self.evidence)
        value = report.to_dict()
        digest = value.pop("report_sha256")
        self.assertEqual(digest, digest_value(value))


if __name__ == "__main__":
    unittest.main()
