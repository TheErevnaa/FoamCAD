# SPDX-License-Identifier: LGPL-2.1-or-later
"""Clean-build, Windows lab, platform, trust, tutorial, and review tests."""

from __future__ import annotations

import unittest

from foamcad.release.cleanbuild import BuildArtifactObservation, BuildCommand, CleanBuildError, CleanBuildObservation, CleanBuildRequest, CommandObservation, evaluate_campaign as evaluate_build_campaign, evaluate_observation
from foamcad.release.lab import AssertionObservation, CellObservation, EnvironmentIdentity, LabError, evaluate_campaign as evaluate_lab_campaign, evaluate_cell, issue_lease
from foamcad.release.matrix import Dimension, MatrixSpec
from foamcad.release.platforms import PlatformError, WindowsObservation, WindowsPolicy, evaluate as evaluate_platform, evaluate_coverage
from foamcad.release.reviews import Disposition, ReviewAnswer, ReviewError, ReviewInput, ReviewPacket, ReviewQuestion, ReviewRecord, campaign as review_campaign, evaluate as evaluate_review
from foamcad.release.threats import Mitigation, Threat, ThreatModelError, ThreatState, TrustBoundary, default_boundaries, evaluate as evaluate_threats
from foamcad.release.trust import SignatureObservation, TrustError, TrustPolicy, TrustRoot, evaluate as evaluate_trust, evaluate_bundle
from foamcad.release.tutorials import Tutorial, TutorialAssertion, TutorialError, TutorialRehearsal, TutorialStep, campaign as tutorial_campaign, default_tutorials, evaluate as evaluate_tutorial


ZERO = "0" * 64
ONE = "1" * 64
TWO = "2" * 64
NOW = 10_000_000_000_000


def command(command_id="configure"):
    return BuildCommand(command_id, ("C:/tools/cmake.exe", "--version"), "source", 60)


def request(profile="standard", **changes):
    values = dict(request_id=f"request-{profile}", candidate_id="rc-1", source_revision="abcdef0", source_archive_sha256=ZERO, profile=profile, architecture="x64", commands=(command(),), expected_artifacts=(f"out/{profile}.zip",), environment_allowlist=("PATH", "SYSTEMROOT", "TEMP"))
    values.update(changes)
    return CleanBuildRequest(**values)


def observation(build_request, suffix="1", **changes):
    values = dict(
        observation_id=f"observation-{build_request.profile}-{suffix}",
        request_sha256=build_request.request_sha256,
        host_id=f"host-{suffix}",
        root_id=f"root-{suffix}",
        image_id=f"image-{suffix}",
        source_clean=True,
        source_revision="abcdef0",
        environment=(("PATH", "C:/tools"),),
        commands=(CommandObservation("configure", 0, 10, ZERO, ONE),),
        artifacts=(BuildArtifactObservation(f"out/{build_request.profile}.zip", TWO, 100),),
        started_ns=NOW,
        ended_ns=NOW + 10,
    )
    values.update(changes)
    return CleanBuildObservation(**values)


class CleanBuildTests(unittest.TestCase):
    def test_valid_observation_passes(self):
        build_request = request()
        self.assertEqual(evaluate_observation(build_request, observation(build_request)), ())

    def test_shell_command_rejected(self):
        with self.assertRaises(CleanBuildError):
            BuildCommand("bad", ("cmd.exe", "/c", "build"), "source", 60)

    def test_absolute_working_directory_rejected(self):
        with self.assertRaises(CleanBuildError):
            BuildCommand("bad", ("C:/tools/cmake.exe",), "C:/source", 60)

    def test_forbidden_environment_allowlist_rejected(self):
        with self.assertRaises(CleanBuildError):
            request(environment_allowlist=("PATH", "PYTHONPATH"))

    def test_wrong_request_digest_fails(self):
        build_request = request()
        result = evaluate_observation(build_request, observation(build_request, request_sha256=ONE))
        self.assertIn("request digest mismatch", result)

    def test_dirty_source_fails(self):
        build_request = request()
        self.assertIn("source was dirty", evaluate_observation(build_request, observation(build_request, source_clean=False)))

    def test_unapproved_environment_fails(self):
        build_request = request()
        result = evaluate_observation(build_request, observation(build_request, environment=(("HOME", "x"),)))
        self.assertTrue(any("unapproved environment" in item for item in result))

    def test_command_order_must_match(self):
        build_request = request(commands=(command("first"), command("second")))
        observed = observation(build_request, commands=(CommandObservation("second", 0, 1, ZERO, ONE), CommandObservation("first", 0, 1, ZERO, ONE)))
        self.assertIn("command observations do not exactly match request order", evaluate_observation(build_request, observed))

    def test_timeout_fails(self):
        build_request = request()
        observed = observation(build_request, commands=(CommandObservation("configure", -1, 1, ZERO, ONE, True),))
        self.assertTrue(any("timed out" in item for item in evaluate_observation(build_request, observed)))

    def test_artifact_digest_must_reproduce_across_hosts(self):
        requests = tuple(request(profile) for profile in ("standard", "full", "worker"))
        observations = []
        for item in requests:
            observations.extend((observation(item, "1"), observation(item, "2")))
        changed = observation(requests[0], "2", artifacts=(BuildArtifactObservation("out/standard.zip", ONE, 100),))
        observations[1] = changed
        result = evaluate_build_campaign(requests, tuple(observations))
        self.assertTrue(any("not reproducible" in item for item in result["failures"]))

    def test_complete_two_host_three_profile_campaign_passes(self):
        requests = tuple(request(profile) for profile in ("standard", "full", "worker"))
        observations = tuple(observation(item, suffix) for item in requests for suffix in ("1", "2"))
        self.assertEqual(evaluate_build_campaign(requests, observations)["decision"], "pass")

    def test_missing_profile_is_incomplete(self):
        build_request = request()
        result = evaluate_build_campaign((build_request,), (observation(build_request, "1"), observation(build_request, "2")))
        self.assertEqual(result["decision"], "incomplete")


def matrix():
    return MatrixSpec("lab-mini", (Dimension("operation", ("install", "uninstall")),), ("files.valid", "launch.valid"))


def environment(**changes):
    values = dict(environment_id="env-1", image_id="image-1", snapshot_id="snapshot-1", windows_edition="Professional", windows_release="11", windows_build="22631", architecture="x64", locale="en-US", account_id="operator-1", integrity_level="high", filesystem="NTFS", pristine=True, inventory_sha256=ZERO)
    values.update(changes)
    return EnvironmentIdentity(**values)


class LabTests(unittest.TestCase):
    def lease_and_observation(self, cell_index=0, **changes):
        spec = matrix()
        cell = spec.cells()[cell_index]
        lease = issue_lease("campaign-1", spec, cell, ZERO, "env-1", ONE, issued_ns=NOW)
        values = dict(observation_id=f"obs-{cell_index}", lease_sha256=lease.lease_sha256, environment=environment(), coordinates=cell.axes, assertions=(AssertionObservation("files.valid", True, "files pass", ZERO), AssertionObservation("launch.valid", True, "launch passes", ONE)), started_ns=NOW + 1, ended_ns=NOW + 2, operator_id="operator-1")
        values.update(changes)
        return spec, lease, CellObservation(**values)

    def test_valid_cell_passes(self):
        spec, lease, observed = self.lease_and_observation()
        self.assertEqual(evaluate_cell(spec, lease, observed, now_ns=NOW + 3)["decision"], "pass")

    def test_lease_ttl_bounded(self):
        spec = matrix()
        with self.assertRaises(LabError):
            issue_lease("campaign-1", spec, spec.cells()[0], ZERO, "env-1", ONE, issued_ns=NOW, ttl_seconds=1)

    def test_nonpristine_environment_fails(self):
        spec, lease, observed = self.lease_and_observation(environment=environment(pristine=False))
        self.assertEqual(evaluate_cell(spec, lease, observed, now_ns=NOW + 3)["decision"], "fail")

    def test_wrong_coordinates_fail(self):
        spec, lease, observed = self.lease_and_observation(coordinates=(("operation", "uninstall"),))
        self.assertTrue(any("coordinates" in item for item in evaluate_cell(spec, lease, observed, now_ns=NOW + 3)["failures"]))

    def test_assertion_set_exact(self):
        spec, lease, observed = self.lease_and_observation(assertions=(AssertionObservation("files.valid", True, "ok", ZERO),))
        self.assertTrue(any("assertion identifiers" in item for item in evaluate_cell(spec, lease, observed, now_ns=NOW + 3)["failures"]))

    def test_failed_assertion_fails(self):
        spec, lease, observed = self.lease_and_observation(assertions=(AssertionObservation("files.valid", False, "bad", ZERO), AssertionObservation("launch.valid", True, "ok", ONE)))
        self.assertEqual(evaluate_cell(spec, lease, observed, now_ns=NOW + 3)["decision"], "fail")

    def test_infrastructure_failure_is_incomplete(self):
        spec, lease, observed = self.lease_and_observation(infrastructure_failure="VM connection lost")
        self.assertEqual(evaluate_cell(spec, lease, observed, now_ns=NOW + 3)["decision"], "incomplete")

    def test_complete_campaign_passes(self):
        spec = matrix()
        leases, observations = [], []
        for index, cell in enumerate(spec.cells()):
            lease = issue_lease("campaign-1", spec, cell, ZERO, "env-1", str(index).zfill(64), issued_ns=NOW)
            leases.append(lease)
            observations.append(CellObservation(f"obs-{index}", lease.lease_sha256, environment(), cell.axes, (AssertionObservation("files.valid", True, "ok", ZERO), AssertionObservation("launch.valid", True, "ok", ONE)), NOW + 1, NOW + 2, "operator-1"))
        result = evaluate_lab_campaign("campaign-1", spec, tuple(leases), tuple(observations), now_ns=NOW + 3)
        self.assertEqual(result["decision"], "pass")

    def test_missing_cell_is_incomplete(self):
        spec, lease, observed = self.lease_and_observation()
        result = evaluate_lab_campaign("campaign-1", spec, (lease,), (observed,), now_ns=NOW + 3)
        self.assertEqual(result["decision"], "incomplete")


def windows_policy(**changes):
    values = dict(policy_id="windows-11-en", edition="Professional", release="11", minimum_build=(10, 0, 22631), architectures=("x64",), locales=("en-US",), filesystems=("NTFS",), long_paths_required=True, secure_boot_required=True, minimum_free_bytes=10 * 1024**3, allowed_integrity_levels=("medium", "high"))
    values.update(changes)
    return WindowsPolicy(**values)


def windows_observation(**changes):
    values = dict(observation_id="win-1", environment_id="env-1", edition="Professional", release="11", build="10.0.22631", architecture="x64", locale="en-US", filesystem="NTFS", long_paths_enabled=True, secure_boot_enabled=True, free_bytes=20 * 1024**3, integrity_level="high", elevated=True, pending_reboot=False, interactive_session=True, remote_session=False, inventory_sha256=ZERO, captured_ns=NOW)
    values.update(changes)
    return WindowsObservation(**values)


class PlatformTests(unittest.TestCase):
    def test_supported_platform_passes(self):
        self.assertEqual(evaluate_platform(windows_policy(), windows_observation())["decision"], "pass")

    def test_old_build_fails(self):
        result = evaluate_platform(windows_policy(), windows_observation(build="10.0.22000"))
        self.assertIn("Windows build is below minimum", result["failures"])

    def test_pending_reboot_fails(self):
        self.assertIn("pending reboot", evaluate_platform(windows_policy(), windows_observation(pending_reboot=True))["failures"][0])

    def test_remote_session_warns(self):
        self.assertTrue(evaluate_platform(windows_policy(), windows_observation(remote_session=True))["warnings"])

    def test_coverage_passes(self):
        self.assertEqual(evaluate_coverage((windows_policy(),), (windows_observation(),))["decision"], "pass")

    def test_missing_locale_coverage_incomplete(self):
        policy = windows_policy(locales=("en-US", "de-DE"))
        self.assertEqual(evaluate_coverage((policy,), (windows_observation(),))["decision"], "incomplete")

    def test_minimum_disk_policy_enforced(self):
        with self.assertRaises(PlatformError):
            windows_policy(minimum_free_bytes=1)


class TutorialTests(unittest.TestCase):
    def tutorial(self):
        return Tutorial("TUT.ONE", "Example", "operator", (), (TutorialStep("step.one", "Do it", "It works", ("assert.one",)),))

    def rehearsal(self, tutorial, **changes):
        values = dict(rehearsal_id="rehearsal-1", tutorial_sha256=tutorial.tutorial_sha256, candidate_id="rc-1", environment_id="env-1", clean_install=True, operator_id="operator-1", assertions=(TutorialAssertion("assert.one", True, "passed", ZERO),), started_ns=NOW, ended_ns=NOW + 1)
        values.update(changes)
        return TutorialRehearsal(**values)

    def test_valid_rehearsal_passes(self):
        tutorial = self.tutorial()
        self.assertEqual(evaluate_tutorial(tutorial, self.rehearsal(tutorial))["decision"], "pass")

    def test_clean_install_required(self):
        tutorial = self.tutorial()
        result = evaluate_tutorial(tutorial, self.rehearsal(tutorial, clean_install=False))
        self.assertTrue(any("clean installation" in item for item in result["failures"]))

    def test_destructive_step_requires_recovery(self):
        with self.assertRaises(TutorialError):
            TutorialStep("bad", "Delete", "Deleted", ("deleted",), destructive=True)

    def test_missing_assertion_fails(self):
        tutorial = self.tutorial()
        rehearsal = self.rehearsal(tutorial, assertions=())
        self.assertEqual(evaluate_tutorial(tutorial, rehearsal)["decision"], "fail")

    def test_campaign_requires_every_tutorial(self):
        tutorial = self.tutorial()
        extra = Tutorial("TUT.TWO", "Second", "operator", (), (TutorialStep("step.two", "Do two", "Two", ("assert.two",)),))
        self.assertEqual(tutorial_campaign((tutorial, extra), (self.rehearsal(tutorial),))["decision"], "incomplete")

    def test_default_tutorials_cover_install_model_recovery(self):
        self.assertEqual({item.tutorial_id for item in default_tutorials()}, {"TUT.INSTALL", "TUT.MODEL", "TUT.RECOVERY"})


class TrustTests(unittest.TestCase):
    def root(self, digest=ZERO, purpose="code-signing"):
        return TrustRoot("Root CA", digest, purpose, NOW - 100, NOW + 1000)

    def policy(self):
        return TrustPolicy((self.root(),), (self.root(ONE, "timestamp"),), (TWO,))

    def observed(self, **changes):
        values = dict(artifact_path="FoamCAD.exe", artifact_sha256=ZERO, signature_valid=True, signer_subject="FoamCAD", signer_thumbprint_sha256=TWO, digest_algorithm="sha256", chain_root_thumbprint_sha256=ZERO, signing_time_ns=NOW, timestamp_valid=True, timestamp_subject="TSA", timestamp_root_thumbprint_sha256=ONE, timestamp_time_ns=NOW + 1, revocation_state="good", offline_verified=True)
        values.update(changes)
        return SignatureObservation(**values)

    def test_valid_signature_passes(self):
        self.assertEqual(evaluate_trust(self.policy(), self.observed())["decision"], "pass")

    def test_untrusted_signer_fails(self):
        self.assertIn("signer is not allowlisted", evaluate_trust(self.policy(), self.observed(signer_thumbprint_sha256=ONE))["failures"])

    def test_bad_timestamp_fails(self):
        self.assertTrue(evaluate_trust(self.policy(), self.observed(timestamp_valid=False))["failures"])

    def test_unknown_revocation_fails(self):
        self.assertTrue(evaluate_trust(self.policy(), self.observed(revocation_state="unknown"))["failures"])

    def test_bundle_requires_every_expected_digest(self):
        result = evaluate_bundle(self.policy(), (self.observed(),), (ZERO, ONE))
        self.assertEqual(result["decision"], "incomplete")

    def test_non_sha256_signature_rejected(self):
        with self.assertRaises(TrustError):
            self.observed(digest_algorithm="sha1")


class ThreatTests(unittest.TestCase):
    def boundary(self):
        return TrustBoundary("TB.ONE", "source", "destination", ("jobs",), "identity", "allowlist", "encrypted", "digest")

    def mitigation(self, evidence=("EV-1",)):
        return Mitigation("MIT.ONE", "Validate", "strict parser", "unit tests", evidence)

    def threat(self, **changes):
        values = dict(threat_id="THREAT.ONE", title="Tampered job", category="tampering", boundary_id="TB.ONE", asset="worker", preconditions="attacker controls request", impact="arbitrary output", likelihood="possible", severity="high", mitigation_ids=("MIT.ONE",), state=ThreatState.MITIGATED, owner="security")
        values.update(changes)
        return Threat(**values)

    def test_mitigated_threat_passes(self):
        result = evaluate_threats((self.boundary(),), (self.mitigation(),), (self.threat(),), now_ns=NOW)
        self.assertEqual(result["decision"], "pass")

    def test_unknown_boundary_fails(self):
        result = evaluate_threats((self.boundary(),), (self.mitigation(),), (self.threat(boundary_id="TB.MISSING"),), now_ns=NOW)
        self.assertEqual(result["decision"], "fail")

    def test_mitigation_requires_evidence_for_closed_threat(self):
        result = evaluate_threats((self.boundary(),), (self.mitigation(evidence=()),), (self.threat(),), now_ns=NOW)
        self.assertTrue(any("lacks evidence" in item for item in result["findings"]))

    def test_expired_acceptance_fails(self):
        accepted = self.threat(state=ThreatState.ACCEPTED, mitigation_ids=(), acceptance_authority="security", expires_ns=NOW - 1)
        result = evaluate_threats((self.boundary(),), (), (accepted,), now_ns=NOW)
        self.assertTrue(any("expired" in item for item in result["findings"]))

    def test_uncovered_boundary_fails(self):
        self.assertEqual(evaluate_threats((self.boundary(),), (), (), now_ns=NOW)["decision"], "fail")

    def test_same_zone_boundary_rejected(self):
        with self.assertRaises(ThreatModelError):
            TrustBoundary("TB.BAD", "same", "same", ("data",), "a", "b", "c", "d")

    def test_default_model_has_six_boundaries(self):
        self.assertEqual(len(default_boundaries()), 6)


class ReviewTests(unittest.TestCase):
    def packet(self, review_type="security", role="security-authority"):
        return ReviewPacket(f"packet-{review_type}", review_type, ZERO, (ReviewInput("input-1", "Audit", ONE),), (ReviewQuestion("question-1", "Are blockers closed?"),), role, NOW)

    def record(self, packet, **changes):
        values = dict(review_id=f"review-{packet.review_type}", packet_sha256=packet.packet_sha256, candidate_sha256=ZERO, reviewer_id=f"reviewer-{packet.review_type}", reviewer_role=packet.reviewer_role, answers=(ReviewAnswer("question-1", Disposition.ACCEPTED, "Evidence reviewed", ("EV-1",)),), signed_record_sha256=TWO, reviewed_ns=NOW + 1)
        values.update(changes)
        return ReviewRecord(**values)

    def test_valid_review_passes(self):
        packet = self.packet()
        self.assertEqual(evaluate_review(packet, self.record(packet))["decision"], "pass")

    def test_wrong_candidate_fails(self):
        packet = self.packet()
        self.assertTrue(evaluate_review(packet, self.record(packet, candidate_sha256=ONE))["failures"])

    def test_blocking_question_requires_acceptance(self):
        packet = self.packet()
        answer = ReviewAnswer("question-1", Disposition.CHANGES_REQUIRED, "Fix issue")
        result = evaluate_review(packet, self.record(packet, answers=(answer,)))
        self.assertEqual(result["decision"], "fail")

    def test_accepted_answer_requires_evidence(self):
        with self.assertRaises(ReviewError):
            ReviewAnswer("question-1", Disposition.ACCEPTED, "looks good")

    def test_campaign_requires_eight_review_types(self):
        packet = self.packet()
        self.assertEqual(review_campaign((packet,), (self.record(packet),))["decision"], "incomplete")

    def test_complete_campaign_passes(self):
        types = ("security", "confidentiality", "extensions", "licensing", "architecture", "quality", "product", "release")
        packets = tuple(self.packet(item, f"{item}-authority") for item in types)
        records = tuple(self.record(item) for item in packets)
        self.assertEqual(review_campaign(packets, records)["decision"], "pass")


if __name__ == "__main__":
    unittest.main()
