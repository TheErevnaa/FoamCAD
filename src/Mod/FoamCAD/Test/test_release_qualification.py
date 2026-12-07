# SPDX-License-Identifier: LGPL-2.1-or-later
"""Tests for evidence acceptance rules and closure gap reporting."""

from __future__ import annotations

import unittest
from dataclasses import replace

from foamcad.release.model import Decision
from foamcad.release.qualification import (
    AcceptanceRule,
    ArtifactObservation,
    QualificationError,
    evaluate_programme,
    evaluate_rule,
)


ZERO = "0" * 64
NOW = 10_000_000_000_000


def rule(**changes):
    values = dict(
        requirement_id="I.LIFECYCLE",
        title="Windows lifecycle matrix",
        gate="I",
        formats=("foamcad.matrix-campaign",),
        minimum_artifacts=1,
        distinct_producers=1,
        distinct_environments=1,
        maximum_age_seconds=3600,
        require_external=True,
        require_clean_source=True,
        require_real_environment=True,
    )
    values.update(changes)
    return AcceptanceRule(**values)


def observation(**changes):
    values = dict(
        artifact_id="matrix-1",
        artifact_format="foamcad.matrix-campaign",
        artifact_sha256=ZERO,
        candidate_id="rc-1",
        source_revision="abcdef0",
        producer_id="release-lab",
        environment_id="win11-clean-1",
        decision=Decision.PASS,
        created_ns=NOW - 1_000_000_000,
        imported_ns=NOW,
        verified=True,
        clean_source=True,
        real_environment=True,
        external=True,
    )
    values.update(changes)
    return ArtifactObservation(**values)


class RuleValidationTests(unittest.TestCase):
    def test_gate_must_be_a_through_i(self):
        with self.assertRaises(QualificationError):
            rule(gate="J")

    def test_rule_requires_format(self):
        with self.assertRaises(QualificationError):
            rule(formats=())

    def test_duplicate_format_is_rejected(self):
        with self.assertRaises(ValueError):
            rule(formats=("foamcad.matrix-campaign", "foamcad.matrix-campaign"))

    def test_minima_are_positive(self):
        with self.assertRaises(QualificationError):
            rule(minimum_artifacts=0)
        with self.assertRaises(QualificationError):
            rule(distinct_producers=0)
        with self.assertRaises(QualificationError):
            rule(distinct_environments=0)

    def test_age_policy_has_minimum_resolution(self):
        with self.assertRaises(QualificationError):
            rule(maximum_age_seconds=59)

    def test_import_cannot_predate_creation(self):
        with self.assertRaises(QualificationError):
            observation(created_ns=NOW, imported_ns=NOW - 1)


class RuleEvaluationTests(unittest.TestCase):
    def execute(self, policy=None, observations=None):
        return evaluate_rule(
            policy or rule(),
            observations if observations is not None else (observation(),),
            candidate_id="rc-1",
            source_revision="abcdef0",
            now_ns=NOW,
        )

    def test_valid_observation_passes(self):
        result = self.execute()
        self.assertEqual(result.decision, Decision.PASS)
        self.assertEqual(result.accepted_artifact_ids, ("matrix-1",))

    def test_missing_external_observation_is_blocked(self):
        result = self.execute(observations=())
        self.assertEqual(result.decision, Decision.BLOCKED)
        self.assertTrue(result.gaps)

    def test_missing_local_observation_is_incomplete(self):
        result = self.execute(policy=rule(require_external=False), observations=())
        self.assertEqual(result.decision, Decision.INCOMPLETE)

    def test_wrong_candidate_is_rejected(self):
        result = self.execute(observations=(observation(candidate_id="rc-2"),))
        self.assertEqual(result.decision, Decision.BLOCKED)
        self.assertIn("different candidate", result.rejected[0][1])

    def test_wrong_revision_is_rejected(self):
        result = self.execute(observations=(observation(source_revision="1234567"),))
        self.assertIn("different source revision", result.rejected[0][1])

    def test_dirty_source_is_rejected(self):
        result = self.execute(observations=(observation(clean_source=False),))
        self.assertIn("source was dirty", result.rejected[0][1])

    def test_test_environment_is_rejected(self):
        result = self.execute(observations=(observation(real_environment=False),))
        self.assertTrue(any("test double" in item for item in result.rejected[0][1]))

    def test_internal_result_cannot_satisfy_external_rule(self):
        result = self.execute(observations=(observation(external=False),))
        self.assertIn("external production result is required", result.rejected[0][1])

    def test_unverified_artifact_is_rejected(self):
        result = self.execute(observations=(observation(verified=False),))
        self.assertIn("artifact verification failed", result.rejected[0][1])

    def test_stale_artifact_is_rejected(self):
        old = observation(created_ns=NOW - 3601 * 1_000_000_000)
        result = self.execute(observations=(old,))
        self.assertIn("artifact is stale", result.rejected[0][1])

    def test_future_artifact_is_rejected(self):
        future = observation(created_ns=NOW + 1, imported_ns=NOW + 2)
        result = self.execute(observations=(future,))
        self.assertIn("artifact timestamp is in the future", result.rejected[0][1])

    def test_current_failure_makes_rule_fail(self):
        failed = observation(decision=Decision.FAIL)
        result = self.execute(observations=(failed,))
        self.assertEqual(result.decision, Decision.FAIL)

    def test_distinct_environment_minimum_is_enforced(self):
        first = observation(artifact_id="matrix-1")
        second = observation(artifact_id="matrix-2")
        result = self.execute(
            policy=rule(minimum_artifacts=2, distinct_environments=2),
            observations=(first, second),
        )
        self.assertTrue(any("distinct environment" in item for item in result.gaps))

    def test_distinct_producer_minimum_is_enforced(self):
        first = observation(artifact_id="matrix-1", environment_id="env-1")
        second = observation(artifact_id="matrix-2", environment_id="env-2")
        result = self.execute(
            policy=rule(minimum_artifacts=2, distinct_producers=2),
            observations=(first, second),
        )
        self.assertTrue(any("distinct producer" in item for item in result.gaps))

    def test_new_observation_can_supersede_old_failure(self):
        failed = observation(artifact_id="matrix-old", decision=Decision.FAIL, created_ns=NOW - 2_000_000_000)
        passed = observation(artifact_id="matrix-new", supersedes="matrix-old")
        result = self.execute(observations=(failed, passed))
        self.assertEqual(result.decision, Decision.PASS)
        self.assertEqual(result.accepted_artifact_ids, ("matrix-new",))

    def test_unknown_superseded_artifact_is_rejected(self):
        with self.assertRaises(QualificationError):
            self.execute(observations=(observation(supersedes="missing"),))

    def test_cross_format_supersession_is_rejected(self):
        old = observation(artifact_id="old", artifact_format="foamcad.soak")
        new = observation(artifact_id="new", supersedes="old")
        with self.assertRaises(QualificationError):
            self.execute(observations=(old, new))


class ProgrammeTests(unittest.TestCase):
    def test_all_nine_gates_are_emitted(self):
        result = evaluate_programme(
            (rule(),),
            (observation(),),
            candidate_id="rc-1",
            source_revision="abcdef0",
            now_ns=NOW,
        )
        self.assertEqual(set(result["gates"]), set("ABCDEFGHI"))
        self.assertEqual(result["gates"]["I"], "pass")
        self.assertEqual(result["decision"], "incomplete")

    def test_duplicate_rules_are_rejected(self):
        with self.assertRaises(ValueError):
            evaluate_programme(
                (rule(), rule()),
                (),
                candidate_id="rc-1",
                source_revision="abcdef0",
                now_ns=NOW,
            )

    def test_duplicate_observations_are_rejected(self):
        with self.assertRaises(ValueError):
            evaluate_programme(
                (rule(),),
                (observation(), observation()),
                candidate_id="rc-1",
                source_revision="abcdef0",
                now_ns=NOW,
            )

    def test_report_digest_is_stable_for_fixed_time(self):
        first = evaluate_programme(
            (rule(),),
            (observation(),),
            candidate_id="rc-1",
            source_revision="abcdef0",
            now_ns=NOW,
        )
        second = evaluate_programme(
            (rule(),),
            (observation(),),
            candidate_id="rc-1",
            source_revision="abcdef0",
            now_ns=NOW,
        )
        self.assertEqual(first["report_sha256"], second["report_sha256"])


if __name__ == "__main__":
    unittest.main()
