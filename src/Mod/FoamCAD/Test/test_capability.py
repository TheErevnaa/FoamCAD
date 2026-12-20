# SPDX-License-Identifier: LGPL-2.1-or-later
"""Tests for the capability registry and mode governance (15.6, 15.8, 21.4).

Also validates the Capability Assurance Matrix CSV structurally, per artifact 1
section 7. That artifact says CI must enforce those rules; this is where.

Runs without FoamCAD.
"""

from __future__ import annotations

import sys
import unittest
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from foamcad.capability import (  # noqa: E402
    DEFAULT_WORKSPACES,
    HIDDEN_WORKBENCHES,
    RETAINED_WORKBENCHES,
    AutomationSafety,
    Availability,
    BuildProfile,
    CapabilityRegistry,
    Extension,
    ExtensionTrust,
    MutationClass,
    OperatingMode,
    RegistryError,
    ReleaseClass,
    default_matrix_path,
    default_policy,
    registry,
    resolve,
)


class TestMatrixIntegrity(unittest.TestCase):
    """Artifact 1 section 7: CI validation of the matrix."""

    @classmethod
    def setUpClass(cls):
        cls.reg = CapabilityRegistry.from_csv()

    def test_matrix_is_findable_and_loads(self):
        self.assertTrue(default_matrix_path().exists())
        self.assertGreater(len(self.reg), 100)

    def test_operation_ids_unique(self):
        """Enforced at load; assert the loaded count matches raw row count."""
        import csv

        with default_matrix_path().open(newline="", encoding="utf-8") as handle:
            rows = [r for r in csv.DictReader(handle) if r["operation_id"].strip()]
        self.assertEqual(len(rows), len(self.reg))

    def test_v1_rows_declare_a_corpus(self):
        """Artifact 1 section 7: release_class=V1 implies non-empty corpus."""
        offenders = [
            c.operation_id
            for c in self.reg.by_release_class(ReleaseClass.V1)
            if not c.certification_corpus or c.certification_corpus == "none"
        ]
        self.assertEqual(offenders, [], f"V1 rows without a corpus: {offenders}")

    def test_automation_safe_implies_rollback(self):
        """Artifact 1 section 7: automation_safe implies undo_rollback=required.

        An unattended job that cannot roll back cannot satisfy 3.12's "publish
        atomically or discard the failed copy without changing the parent".
        """
        offenders = [
            c.operation_id
            for c in self.reg.automation_safe()
            if c.undo_rollback not in ("required", "n/a")
        ]
        self.assertEqual(offenders, [], f"automation_safe without rollback: {offenders}")

    def test_inherited_rows_are_never_certified(self):
        """3.10: inherited availability must not be presented as certification."""
        for capability in self.reg.by_release_class(ReleaseClass.INHERITED):
            with self.subTest(op=capability.operation_id):
                self.assertFalse(capability.is_certified)
                self.assertFalse(capability.is_automation_safe)
                self.assertIn("not foamcad-certified", capability.disclosure().lower())

    def test_excluded_rows_are_hidden_and_uncertified(self):
        for capability in self.reg.by_release_class(ReleaseClass.EXCLUDED):
            with self.subTest(op=capability.operation_id):
                self.assertFalse(capability.is_certified)
                self.assertIs(capability.gui, Availability.HIDDEN)

    def test_research_rows_are_not_committed_headless(self):
        """6.8: a research row is 'not committed until gate'.

        6.8's own example, NURBS Replace Face, left research when ADR-RG7-001
        closed RG7, so the live set may be empty; the semantics are checked on
        a built row as well as on whatever live rows remain.
        """
        built = replace(
            self.reg.get("DIRECT.REPLACE_FACE.NURBS"),
            release_class=ReleaseClass.RESEARCH,
            headless=Availability.NOT_COMMITTED,
            automation_safety=AutomationSafety.NOT_CERTIFIED,
        )
        research = [built, *self.reg.by_release_class(ReleaseClass.RESEARCH)]
        for capability in research:
            with self.subTest(op=capability.operation_id):
                self.assertFalse(capability.is_certified)
                self.assertFalse(capability.is_automation_safe)

    def test_workspace_operations_all_exist_in_matrix(self):
        """Every operation a workspace advertises must be a real matrix row.

        Catches drift between InitGui.py and the matrix, which would otherwise
        surface as a GUI claiming an operation nobody certified.
        """
        init_gui = (Path(__file__).resolve().parents[1] / "InitGui.py").read_text(
            encoding="utf-8"
        )
        import re

        advertised = set(re.findall(r'"([A-Z][A-Z_]+\.[A-Z_.]+)"', init_gui))
        self.assertGreater(len(advertised), 40, "did not parse operation IDs")
        missing = sorted(op for op in advertised if op not in self.reg)
        self.assertEqual(missing, [], f"workspaces advertise unknown operations: {missing}")

    def test_gate_blockers_are_visible(self):
        """Artifact 2 section 5 rule 1: `target` is a blocker, not a pass.

        This asserted `len(blockers) > 0` while V1 rows still carried `target`.
        Zero blockers is the *goal* state, and it was reached when the last 16
        V1 `headless=target` rows were promoted on evidence -- so that
        assertion would now fail for the best possible reason.

        Simply deleting it would leave the query untested: a `gate_blockers()`
        that returned an empty list unconditionally would look identical to a
        clean matrix. So the expected set is recomputed here straight from the
        registry rows, independently of the query, and the two must agree.
        That stays meaningful at zero and catches the query silently going
        blind if a row ever regresses to `target`.
        """
        expected = {
            capability.operation_id
            for capability in self.reg
            if capability.release_class is ReleaseClass.V1
            and Availability.TARGET
            in (capability.headless, capability.gui, capability.facade)
        }
        blockers = self.reg.gate_blockers()
        self.assertEqual({item.operation_id for item in blockers}, expected)
        for capability in blockers:
            with self.subTest(op=capability.operation_id):
                self.assertIs(capability.release_class, ReleaseClass.V1)
                self.assertIn(Availability.TARGET, (capability.headless, capability.gui, capability.facade))

    def test_summary_covers_every_row(self):
        self.assertEqual(sum(self.reg.summary().values()), len(self.reg))


class TestRegistryQueries(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reg = CapabilityRegistry.from_csv()

    def test_target_is_not_available(self):
        """Artifact 1: `target` means committed but not achieved.

        This pinned `DIRECT.FILL.ROUND` as its example of a `target` row, so
        promoting that row on evidence broke a test about the *meaning* of
        `target` rather than about that operation. The semantics are what
        matter and they must stay tested even when no live row is `target`
        (which is the goal), so the case is built rather than borrowed.
        """
        capability = replace(
            self.reg.get("DIRECT.FILL.ROUND"), headless=Availability.TARGET
        )
        self.assertIs(capability.headless, Availability.TARGET)
        self.assertFalse(capability.is_available_headless)

    def test_no_v1_row_is_target(self):
        """The promotion this programme just earned, guarded against regression.

        Closure plan Phase 3 exit criterion: "No V1 row remains
        `headless=target`". Asserted directly so a future row cannot quietly
        reintroduce one.
        """
        offenders = sorted(
            capability.operation_id
            for capability in self.reg
            if capability.release_class is ReleaseClass.V1
            and capability.headless is Availability.TARGET
        )
        self.assertEqual(offenders, [], f"V1 rows regressed to target: {offenders}")

    def test_unknown_operation_raises_clearly(self):
        with self.assertRaises(RegistryError) as ctx:
            self.reg.get("NO.SUCH.OPERATION")
        self.assertIn("NO.SUCH.OPERATION", str(ctx.exception))

    def test_geometry_and_source_matching(self):
        pull = self.reg.get("DIRECT.PULL.PLANAR")
        self.assertTrue(pull.supports_geometry("analytic_solid"))
        self.assertFalse(pull.supports_geometry("mesh"))
        self.assertTrue(pull.supports_source("step"))

        analyze = self.reg.get("PREP.ANALYZE")
        self.assertTrue(analyze.supports_geometry("anything"))  # 'any'

    def test_semantically_inert_operations_identified(self):
        self.assertTrue(self.reg.get("CAD.MEASURE").is_semantically_inert)
        self.assertFalse(self.reg.get("DIRECT.PULL.PLANAR").is_semantically_inert)

    def test_registry_is_cached(self):
        self.assertIs(registry(), registry())


class TestPermission(unittest.TestCase):
    """15.5: agent safety. Automation is held to a stricter standard."""

    @classmethod
    def setUpClass(cls):
        cls.reg = CapabilityRegistry.from_csv()

    def test_agent_blocked_from_human_review_operations(self):
        """12.11: automatic naming is advisory. An agent must not finish it."""
        permitted, reason = self.reg.is_permitted("SEM.AUTO_GROUP", actor="agent")
        self.assertFalse(permitted)
        self.assertIn("human", reason.lower())

    def test_user_may_use_what_the_agent_may_not(self):
        permitted, _ = self.reg.is_permitted("SEM.AUTO_GROUP", actor="user")
        self.assertTrue(permitted)

    def test_agent_blocked_from_operations_without_facade(self):
        """3.5: automated clients must not manipulate internal FoamCAD paths."""
        permitted, reason = self.reg.is_permitted("NATIVE.PART", actor="agent")
        self.assertFalse(permitted)
        self.assertIn("Facade", reason)

    def test_agent_allowed_automation_safe_operations(self):
        permitted, _ = self.reg.is_permitted("CFD.ENCLOSURE.BOX", actor="agent")
        self.assertTrue(permitted)

    def test_review_required_runs_but_is_flagged(self):
        permitted, reason = self.reg.is_permitted("PREP.HEAL", actor="study")
        self.assertTrue(permitted)
        self.assertIn("review", reason.lower())

    def test_research_operation_blocked_for_automation(self):
        row = replace(
            self.reg.get("DIRECT.REPLACE_FACE.NURBS"),
            release_class=ReleaseClass.RESEARCH,
            gui=Availability.RESEARCH,
            facade=Availability.RESEARCH,
            headless=Availability.NOT_COMMITTED,
            automation_safety=AutomationSafety.NOT_CERTIFIED,
        )
        reg = CapabilityRegistry({row.operation_id: row})
        permitted, _ = reg.is_permitted(row.operation_id, actor="agent")
        self.assertFalse(permitted)

    def test_promoted_nurbs_replace_runs_for_agents_but_is_flagged(self):
        """ADR-RG7-001: post_v1, review_required -- runs, and is flagged."""
        capability = self.reg.get("DIRECT.REPLACE_FACE.NURBS")
        self.assertIs(capability.release_class, ReleaseClass.POST_V1)
        self.assertFalse(capability.is_automation_safe)
        permitted, reason = self.reg.is_permitted(capability.operation_id, actor="agent")
        self.assertTrue(permitted)
        self.assertIn("review", reason.lower())

    def test_user_is_never_stricter_gated_than_the_agent(self):
        """15.5 runs the other way too: a GUI user got 'not available in the GUI' for
        CAD.VISIBILITY.SET, CAD.GROUP.ASSIGN, CAD.COMPONENT.CREATE and CAD.APPEARANCE.SET
        (gui=n/a) while an agent could run all four."""
        refused = [c.operation_id for c in self.reg
                   if self.reg.is_permitted(c.operation_id, actor="agent")[0]
                   and not self.reg.is_permitted(c.operation_id, actor="user")[0]]
        self.assertEqual(refused, [])


class TestModePolicy(unittest.TestCase):
    """15.8 operating modes, 19.5 build profiles."""

    def test_default_is_the_safest_cell(self):
        policy = default_policy()
        self.assertIs(policy.profile, BuildProfile.STANDARD)
        self.assertIs(policy.mode, OperatingMode.STANDARD)
        self.assertFalse(policy.python_console)
        self.assertFalse(policy.unrestricted_python)
        self.assertFalse(policy.native_workbenches)

    def test_standard_mode_shows_only_curated_workspaces(self):
        policy = default_policy()
        self.assertEqual(policy.visible_workbenches, DEFAULT_WORKSPACES)

    def test_advanced_mode_restores_native_workbenches(self):
        """FC1 exit criterion 3: advanced FoamCAD capabilities remain accessible."""
        policy = resolve(BuildProfile.STANDARD, OperatingMode.ADVANCED)
        self.assertTrue(policy.native_workbenches)
        for workbench in RETAINED_WORKBENCHES:
            self.assertIn(workbench, policy.visible_workbenches)

    def test_full_profile_advanced_exposes_hidden_workbenches(self):
        """19.3: hidden, not deleted. A Full build may expose them."""
        policy = resolve(BuildProfile.FULL, OperatingMode.ADVANCED)
        for workbench in HIDDEN_WORKBENCHES:
            self.assertIn(workbench, policy.visible_workbenches)

    def test_standard_profile_never_exposes_hidden_workbenches(self):
        policy = resolve(BuildProfile.STANDARD, OperatingMode.ADVANCED)
        for workbench in HIDDEN_WORKBENCHES:
            self.assertNotIn(workbench, policy.visible_workbenches)

    def test_developer_mode_marks_revisions(self):
        """15.8: developer-modified revisions need full recertification."""
        policy = resolve(BuildProfile.FULL, OperatingMode.DEVELOPER)
        self.assertTrue(policy.python_console)
        self.assertTrue(policy.marks_revision_developer_modified)
        needs_cert, reason = policy.requires_full_certification()
        self.assertTrue(needs_cert)
        self.assertIn("developer", reason.lower())

    def test_worker_profile_rejects_interactive_modes(self):
        """19.5 (no unrestricted console) vs 15.8 (developer console) cannot
        both hold; the contradiction must be loud."""
        for mode in (OperatingMode.ADVANCED, OperatingMode.DEVELOPER):
            with self.subTest(mode=mode):
                with self.assertRaises(ValueError) as ctx:
                    resolve(BuildProfile.WORKER, mode)
                self.assertIn("Worker", str(ctx.exception))

    def test_standard_profile_rejects_developer_mode(self):
        with self.assertRaises(ValueError):
            resolve(BuildProfile.STANDARD, OperatingMode.DEVELOPER)

    def test_worker_profile_requires_locked_manifest(self):
        policy = resolve(BuildProfile.WORKER, OperatingMode.STANDARD)
        self.assertTrue(policy.requires_locked_manifest)
        self.assertFalse(policy.python_console)


class TestOfferedModes(unittest.TestCase):  # D-B093-3
    def test_each_profile_offers_only_the_modes_it_can_run(self):
        from foamcad.capability.modes import BuildProfile, OperatingMode, offered_modes
        self.assertEqual(offered_modes(BuildProfile.STANDARD), (OperatingMode.STANDARD, OperatingMode.ADVANCED))
        self.assertEqual(offered_modes(BuildProfile.FULL), tuple(OperatingMode))
        self.assertEqual(offered_modes(BuildProfile.WORKER), (OperatingMode.STANDARD,))


class TestExtensionGovernance(unittest.TestCase):
    """21.4: extension and plugin governance."""

    def _ext(self, trust, name="thirdparty_addon"):
        return Extension(name=name, version="1.0", trust=trust)

    def test_worker_rejects_unapproved_extensions(self):
        """21.4: Standard and Worker builds load only approved modules."""
        policy = resolve(BuildProfile.WORKER, OperatingMode.STANDARD)
        for trust in (ExtensionTrust.DECLARED, ExtensionTrust.UNKNOWN):
            with self.subTest(trust=trust):
                with self.assertRaises(PermissionError):
                    policy.register(self._ext(trust))

    def test_worker_accepts_approved_extensions(self):
        policy = resolve(BuildProfile.WORKER, OperatingMode.STANDARD)
        policy.register(self._ext(ExtensionTrust.APPROVED, "foamcad_core"))
        self.assertEqual(len(policy.extensions), 1)
        self.assertFalse(policy.marks_externally_modified)

    def test_unknown_extension_marks_externally_modified(self):
        """21.4 + 3.5 class 3: unknown plugins mark the revision."""
        policy = resolve(BuildProfile.FULL, OperatingMode.ADVANCED)
        policy.register(self._ext(ExtensionTrust.UNKNOWN))
        self.assertTrue(policy.marks_externally_modified)

        needs_cert, reason = policy.requires_full_certification()
        self.assertTrue(needs_cert)
        self.assertIn("unknown extensions", reason)

    def test_external_mutation_class_wins(self):
        """3.5: an externally modified document cannot claim governed status
        just because the last edit went through the Facade."""
        policy = resolve(BuildProfile.FULL, OperatingMode.ADVANCED)
        policy.register(self._ext(ExtensionTrust.UNKNOWN))
        self.assertIs(policy.mutation_class(via_facade=True), MutationClass.EXTERNAL)

    def test_mutation_classes_without_extensions(self):
        policy = default_policy()
        self.assertIs(policy.mutation_class(via_facade=True), MutationClass.GOVERNED)
        self.assertIs(
            policy.mutation_class(via_facade=False), MutationClass.OBSERVED_NATIVE
        )

    def test_clean_standard_policy_needs_no_recertification(self):
        policy = default_policy()
        policy.register(self._ext(ExtensionTrust.CORE, "foamcad"))
        needs_cert, _ = policy.requires_full_certification()
        self.assertFalse(needs_cert)

    def test_provenance_records_extensions(self):
        """21.4 / 16.2: enabled extensions recorded in revision provenance."""
        policy = resolve(BuildProfile.FULL, OperatingMode.ADVANCED)
        policy.register(self._ext(ExtensionTrust.APPROVED, "approved_addon"))
        policy.register(self._ext(ExtensionTrust.UNKNOWN, "mystery_addon"))

        provenance = policy.provenance()
        self.assertEqual(provenance["build_profile"], "full")
        self.assertEqual(provenance["operating_mode"], "advanced")
        self.assertTrue(provenance["externally_modified"])
        self.assertEqual(len(provenance["extensions"]), 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
