# SPDX-License-Identifier: LGPL-2.1-or-later
"""Recall, moved-path runtime, and certified-scope tests."""

from __future__ import annotations

import csv
import json
import unittest
from pathlib import Path

from foamcad.release.limitations import LimitationError, ScopeClaim, catalog, render_markdown
from foamcad.release.recall import RecallDeclaration, RecallEndpointObservation, RecallError, evaluate as evaluate_recall
from foamcad.release.relocation import RelocationCase, RelocationError, RelocationObservation, campaign as relocation_campaign, evaluate as evaluate_relocation
from foamcad.release.schemas import SchemaRegistry


ZERO = "0" * 64
ONE = "1" * 64
TWO = "2" * 64
NOW = 10_000_000_000
MODULE = Path(__file__).parents[1]


def declaration(**changes):
    values = dict(recall_id="recall-1", candidate_id="rc-1", artifact_name="FoamCAD.zip", artifact_sha256=ZERO, severity="critical", reason_code="SIGNING-KEY", summary="Signing credential compromise", replacement_candidate_id="rc-2", declared_by="release-manager", declared_ns=NOW)
    values.update(changes)
    return RecallDeclaration(**values)


def endpoint(endpoint_id="primary", **changes):
    values = dict(observation_id=f"obs-{endpoint_id}", recall_id="recall-1", endpoint_id=endpoint_id, channel="download", artifact_available=False, advisory_available=True, advisory_sha256=ONE, cache_purged=True, replacement_available=True, replacement_sha256=TWO, observed_ns=NOW + 1)
    values.update(changes)
    return RecallEndpointObservation(**values)


class RecallTests(unittest.TestCase):
    def test_complete_recall_passes(self):
        observations = (endpoint("primary"), endpoint("mirror"))
        result = evaluate_recall(declaration(), observations, ("primary", "mirror"), expected_advisory_sha256=ONE, expected_replacement_sha256=TWO)
        self.assertEqual(result["decision"], "pass")

    def test_missing_endpoint_fails(self):
        result = evaluate_recall(declaration(), (endpoint(),), ("primary", "mirror"), expected_advisory_sha256=ONE, expected_replacement_sha256=TWO)
        self.assertTrue(any("not observed" in item for item in result["failures"]))

    def test_available_recalled_artifact_fails(self):
        result = evaluate_recall(declaration(), (endpoint(artifact_available=True),), ("primary",), expected_advisory_sha256=ONE, expected_replacement_sha256=TWO)
        self.assertTrue(any("remains available" in item for item in result["failures"]))

    def test_advisory_digest_mismatch_fails(self):
        result = evaluate_recall(declaration(), (endpoint(advisory_sha256=ZERO),), ("primary",), expected_advisory_sha256=ONE, expected_replacement_sha256=TWO)
        self.assertTrue(any("advisory" in item for item in result["failures"]))

    def test_late_endpoint_fails(self):
        late = endpoint(observed_ns=NOW + 61 * 60 * 1_000_000_000)
        self.assertTrue(any("time objective" in item for item in evaluate_recall(declaration(), (late,), ("primary",), expected_advisory_sha256=ONE, expected_replacement_sha256=TWO)["failures"]))

    def test_replacement_digest_mismatch_fails(self):
        result = evaluate_recall(declaration(), (endpoint(replacement_sha256=ZERO),), ("primary",), expected_advisory_sha256=ONE, expected_replacement_sha256=TWO)
        self.assertTrue(any("replacement" in item for item in result["failures"]))

    def test_same_replacement_candidate_rejected(self):
        with self.assertRaises(RecallError):
            declaration(replacement_candidate_id="rc-1")


def relocation_case(case_id="short", path_class="short-local", **changes):
    values = dict(case_id=case_id, path_class=path_class, destination_path_sha256=ZERO, contains_spaces=False, contains_non_ascii=False, path_length=20, read_only_parent=False, network_location=False)
    values.update(changes)
    return RelocationCase(**values)


def relocation_observation(case_id="short", **changes):
    values = dict(observation_id=f"obs-{case_id}", case_id=case_id, candidate_id="rc-1", source_manifest_sha256=ZERO, copied_manifest_sha256=ZERO, gui_exit_code=0, headless_exit_code=0, document_roundtrip_sha256=ONE, plugin_discovery_sha256=TWO, absolute_source_path_leaks=(), writes_outside_allowed_roots=(), started_ns=NOW, ended_ns=NOW + 1)
    values.update(changes)
    return RelocationObservation(**values)


class RelocationTests(unittest.TestCase):
    def test_passing_case(self):
        self.assertEqual(evaluate_relocation(relocation_case(), relocation_observation())["decision"], "pass")

    def test_manifest_change_fails(self):
        result = evaluate_relocation(relocation_case(), relocation_observation(copied_manifest_sha256=ONE))
        self.assertTrue(any("manifest" in item for item in result["failures"]))

    def test_source_path_leak_fails(self):
        result = evaluate_relocation(relocation_case(), relocation_observation(absolute_source_path_leaks=("D:/build/root",)))
        self.assertTrue(any("source paths" in item for item in result["failures"]))

    def test_outside_write_fails(self):
        result = evaluate_relocation(relocation_case(), relocation_observation(writes_outside_allowed_roots=("C:/Windows/file",)))
        self.assertTrue(any("outside" in item for item in result["failures"]))

    def test_worker_can_omit_gui(self):
        observation = relocation_observation(gui_exit_code=1)
        self.assertEqual(evaluate_relocation(relocation_case(), observation, gui_required=False)["decision"], "pass")

    def test_complete_path_class_campaign_passes(self):
        classes = ("short-local", "spaced-local", "unicode-local", "long-local")
        cases = tuple(relocation_case(f"case-{number}", item) for number, item in enumerate(classes))
        observations = tuple(relocation_observation(item.case_id) for item in cases)
        self.assertEqual(relocation_campaign(cases, observations)["decision"], "pass")

    def test_missing_path_class_fails(self):
        result = relocation_campaign((relocation_case(),), (relocation_observation(),))
        self.assertTrue(any("path class" in item for item in result["failures"]))

    def test_case_mismatch_rejected(self):
        with self.assertRaises(RelocationError):
            evaluate_relocation(relocation_case(), relocation_observation(case_id="other"))


class LimitationTests(unittest.TestCase):
    def test_certified_claim_requires_evidence(self):
        with self.assertRaises(LimitationError):
            ScopeClaim("FC1", "Open document", "certified", "standard", "", ())

    def test_noncertified_claim_requires_limitation(self):
        with self.assertRaises(LimitationError):
            ScopeClaim("RG7", "NURBS Replace Face", "research", "full", "", ())

    def test_truthful_catalog_and_markdown(self):
        claims = (
            ScopeClaim("FC1", "Open document", "certified", "standard", "Frozen to supported formats", ("evidence-fc1",)),
            ScopeClaim("RG7", "NURBS Replace Face", "research", "full", "Research only; not Hardened-V1 certified", ()),
            ScopeClaim("ASM-1000", "Interactive assembly", "certified", "standard", "Certified up to the frozen 1,000-part limit", ("viewport-campaign",)),
        )
        value = catalog(claims, candidate_id="rc-1", source_revision="abcdef0")
        text = render_markdown(value)
        self.assertIn("Certified Scope", text)
        self.assertIn("NURBS Replace Face", text)
        self.assertIn("not Hardened-V1", text)

    def test_duplicate_capability_rejected(self):
        claim = ScopeClaim("FC1", "Open", "certified", "standard", "", ("ev-1",))
        with self.assertRaises(ValueError):
            catalog((claim, claim), candidate_id="rc", source_revision="abcdef0")

    def test_inherited_claim_requires_boundary(self):
        claim = ScopeClaim("UPSTREAM", "Upstream tool", "inherited", "full", "", ())
        value = catalog((claim,), candidate_id="rc", source_revision="abcdef0")
        self.assertTrue(value["failures"])

    def test_invalid_catalog_rejected_by_renderer(self):
        with self.assertRaises(LimitationError):
            render_markdown({"format": "wrong", "version": 1})

    def test_shipped_schema_accepts_the_complete_matrix_scope_catalog(self):
        statuses = {
            "V1": "certified",
            "post_v1": "preview",
            "research": "research",
            "inherited": "inherited",
            "excluded": "unsupported",
        }
        boundaries = {
            "post_v1": "Post-V1; not Hardened-V1 release-certified.",
            "research": "Research only; not Hardened-V1 release-certified.",
            "inherited": "Inherited from upstream FoamCAD within its qualification boundary.",
            "excluded": "Excluded from Hardened-V1 release scope.",
        }
        with (MODULE / "Resources" / "capability-assurance-matrix.csv").open(
            encoding="utf-8-sig", newline=""
        ) as stream:
            rows = list(csv.DictReader(stream))
        claims = []
        for row in rows:
            release_class = row["release_class"]
            details = "; ".join(
                item.strip()
                for item in (
                    boundaries.get(release_class, ""),
                    row["known_limitations"],
                    f"Fallback: {row['fallback']}"
                    if row["fallback"] and row["fallback"] != "none"
                    else "",
                )
                if item.strip()
            )
            claims.append(
                ScopeClaim(
                    row["operation_id"],
                    row["operation_id"],
                    statuses[release_class],
                    "all",
                    details,
                    (f"matrix:{row['operation_id']}", row["certification_corpus"]),
                )
            )
        value = catalog(
            claims,
            candidate_id="foamcad-hardened-v1-test",
            source_revision="a" * 40,
        )
        # The artifact crosses a JSON boundary before schema validation; this
        # also normalizes dataclass tuples to JSON arrays like a real worker.
        value = json.loads(json.dumps(value))
        self.assertEqual(
            len(value["claims"]),
            len(claims),
            "the scope catalog must retain every capability-matrix claim",
        )
        self.assertEqual(
            SchemaRegistry(MODULE / "Resources" / "schemas").validate(value),
            (),
        )


if __name__ == "__main__":
    unittest.main()
