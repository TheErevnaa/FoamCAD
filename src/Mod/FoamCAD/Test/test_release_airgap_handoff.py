# SPDX-License-Identifier: LGPL-2.1-or-later
"""Offline runtime and cross-functional handoff tests."""

from __future__ import annotations

import unittest

from foamcad.release.airgap import AirgapError, NetworkAttempt, OfflineObservation, OfflineScenario, campaign as airgap_campaign, evaluate as evaluate_airgap
from foamcad.release.handoff import REQUIRED_RECIPIENT_ROLES, Acknowledgement, HandoffArtifact, HandoffError, HandoffPacket, evaluate as evaluate_handoff, packet_digest


ZERO = "0" * 64
ONE = "1" * 64
NOW = 10_000_000_000


def scenario(profile="standard", **changes):
    values = dict(scenario_id=f"offline-{profile}", profile=profile, operation="document-roundtrip", input_sha256=ZERO, maximum_seconds=60, permitted_loopback_ports=(8123,))
    values.update(changes)
    return OfflineScenario(**values)


def observation(profile="standard", **changes):
    values = dict(observation_id=f"obs-{profile}", scenario_id=f"offline-{profile}", candidate_id="rc-1", environment_sha256=ZERO, firewall_policy_sha256=ONE, dns_disabled=True, default_route_absent=True, network_attempts=(), exit_code=0, output_sha256=ONE, duration_seconds=10, external_dependency_prompts=(), started_ns=NOW, ended_ns=NOW + 1)
    values.update(changes)
    return OfflineObservation(**values)


class AirgapTests(unittest.TestCase):
    def test_clean_offline_operation_passes(self):
        self.assertEqual(evaluate_airgap(scenario(), observation())["decision"], "pass")

    def test_external_network_attempt_fails(self):
        attempt = NetworkAttempt("gui", "tcp", "example.com", 443, False, 0, 0)
        result = evaluate_airgap(scenario(), observation(network_attempts=(attempt,)))
        self.assertTrue(any("network attempt" in item for item in result["failures"]))

    def test_permitted_loopback_passes(self):
        attempt = NetworkAttempt("worker", "tcp", "127.0.0.1", 8123, True, 100, 200)
        self.assertEqual(evaluate_airgap(scenario(), observation(network_attempts=(attempt,)))["decision"], "pass")

    def test_default_route_fails(self):
        self.assertTrue(any("route" in item for item in evaluate_airgap(scenario(), observation(default_route_absent=False))["failures"]))

    def test_dependency_prompt_fails(self):
        result = evaluate_airgap(scenario(), observation(external_dependency_prompts=("Download package?",)))
        self.assertTrue(any("prompted" in item for item in result["failures"]))

    def test_all_profiles_campaign_passes(self):
        scenarios = tuple(scenario(item) for item in ("standard", "full", "worker"))
        observations = tuple(observation(item) for item in ("standard", "full", "worker"))
        self.assertEqual(airgap_campaign(scenarios, observations)["decision"], "pass")

    def test_missing_profile_fails_campaign(self):
        result = airgap_campaign((scenario(),), (observation(),))
        self.assertTrue(any("three production profiles" in item for item in result["failures"]))


def packet():
    artifact = HandoffArtifact("archive", "release-archive", ZERO, 100, "release", False)
    return HandoffPacket("packet-1", "rc-1", "abcdef0", ONE, (artifact,), REQUIRED_RECIPIENT_ROLES, "release-manager", NOW)


def acknowledgement(role, **changes):
    current = packet()
    values = dict(acknowledgement_id=f"ack-{role}", packet_id=current.packet_id, recipient_role=role, recipient_id=f"person-{role}", packet_sha256=packet_digest(current), accepted=True, exceptions=(), signed_record_sha256=ZERO, acknowledged_ns=NOW + 1)
    values.update(changes)
    return Acknowledgement(**values)


class HandoffTests(unittest.TestCase):
    def test_all_roles_accept_passes(self):
        acknowledgements = tuple(acknowledgement(role) for role in REQUIRED_RECIPIENT_ROLES)
        self.assertEqual(evaluate_handoff(packet(), acknowledgements)["decision"], "pass")

    def test_missing_role_is_incomplete(self):
        acknowledgements = tuple(acknowledgement(role) for role in REQUIRED_RECIPIENT_ROLES[:-1])
        self.assertTrue(any("missing acknowledgement" in item for item in evaluate_handoff(packet(), acknowledgements)["failures"]))

    def test_packet_digest_mismatch_is_incomplete(self):
        acknowledgements = [acknowledgement(role) for role in REQUIRED_RECIPIENT_ROLES]
        acknowledgements[0] = acknowledgement(REQUIRED_RECIPIENT_ROLES[0], packet_sha256=ZERO)
        self.assertTrue(any("digest mismatch" in item for item in evaluate_handoff(packet(), acknowledgements)["failures"]))

    def test_rejection_requires_exception(self):
        with self.assertRaises(HandoffError):
            acknowledgement("support", accepted=False, exceptions=())

    def test_acceptance_cannot_have_exception(self):
        with self.assertRaises(HandoffError):
            acknowledgement("support", accepted=True, exceptions=("missing runbook",))

    def test_packet_requires_all_mandatory_roles(self):
        current = packet()
        with self.assertRaises(HandoffError):
            HandoffPacket(current.packet_id, current.candidate_id, current.source_revision, current.archive_sha256, current.artifacts, ("support",), current.issued_by, current.issued_ns)


if __name__ == "__main__":
    unittest.main()
