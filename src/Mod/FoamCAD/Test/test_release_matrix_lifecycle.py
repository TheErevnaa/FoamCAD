# SPDX-License-Identifier: LGPL-2.1-or-later
"""Qualification-matrix and transactional lifecycle tests."""

from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from foamcad.release.lifecycle import (
    BundleManifest,
    InstallState,
    LifecycleError,
    LifecycleManager,
    read_manifest,
    verify_bundle,
)
from foamcad.release.matrix import (
    CellResult,
    CheckResult,
    Dimension,
    MatrixError,
    MatrixSpec,
    assemble_campaign,
    recovery_spec,
    windows_lifecycle_spec,
)
from foamcad.release.model import Decision, digest_file, digest_value


class TestMatrixDefinition(unittest.TestCase):
    def test_windows_lifecycle_matrix_has_exactly_thirty_cells(self):
        spec = windows_lifecycle_spec()
        self.assertEqual(len(spec.cells()), 30)
        self.assertEqual(len({item.cell_id for item in spec.cells()}), 30)

    def test_recovery_matrix_has_exactly_twenty_seven_cells(self):
        spec = recovery_spec()
        self.assertEqual(len(spec.cells()), 27)

    def test_dimension_rejects_empty_and_duplicate_values(self):
        with self.assertRaises(MatrixError):
            Dimension("x", ())
        with self.assertRaises(MatrixError):
            Dimension("x", ("a", "a"))

    def test_matrix_rejects_empty_checks(self):
        with self.assertRaises(MatrixError):
            MatrixSpec("m", (Dimension("x", ("a",)),), ())

    def test_exclusion_removes_matching_product_cells(self):
        spec = MatrixSpec(
            "m", (Dimension("a", ("x", "y")), Dimension("b", ("1", "2"))),
            ("check",), exclusions=((('a', 'x'), ('b', '2')),),
        )
        self.assertEqual(len(spec.cells()), 3)
        self.assertFalse(any(dict(item.axes) == {"a": "x", "b": "2"} for item in spec.cells()))

    def test_exclusion_rejects_unknown_dimension_and_value(self):
        dims = (Dimension("a", ("x",)),)
        with self.assertRaises(MatrixError):
            MatrixSpec("m", dims, ("c",), exclusions=((('missing', 'x'),),))
        with self.assertRaises(MatrixError):
            MatrixSpec("m", dims, ("c",), exclusions=((('a', 'z'),),))

    def test_spec_round_trip_preserves_digest_and_cells(self):
        original = windows_lifecycle_spec()
        loaded = MatrixSpec.from_dict(original.to_dict())
        self.assertEqual(original.spec_sha256, loaded.spec_sha256)
        self.assertEqual(original.cells(), loaded.cells())

    def test_cell_ids_are_axis_order_independent(self):
        spec1 = MatrixSpec("m", (Dimension("a", ("x",)), Dimension("b", ("y",))), ("c",))
        spec2 = MatrixSpec("m", (Dimension("b", ("y",)), Dimension("a", ("x",))), ("c",))
        self.assertEqual(spec1.cells()[0].cell_id, spec2.cells()[0].cell_id)


def result_for(spec, cell, decision=Decision.PASS, *, digest=None, missing_check=False):
    checks = cell.required_checks[:-1] if missing_check else cell.required_checks
    return CellResult(
        cell.cell_id, digest or spec.spec_sha256,
        tuple(CheckResult(item, decision, 1) for item in checks),
        {"host": "vm-1", "os": "windows"}, 1, 2,
    )


class TestMatrixCampaign(unittest.TestCase):
    def setUp(self):
        self.spec = MatrixSpec("small", (Dimension("x", ("a", "b")),), ("one", "two"))
        self.cells = self.spec.cells()

    def test_complete_passing_campaign_passes(self):
        report = assemble_campaign(self.spec, [result_for(self.spec, item) for item in self.cells])
        self.assertTrue(report.complete)
        self.assertEqual(report.decision, Decision.PASS)

    def test_missing_cell_is_incomplete(self):
        report = assemble_campaign(self.spec, [result_for(self.spec, self.cells[0])])
        self.assertEqual(report.decision, Decision.INCOMPLETE)
        self.assertEqual(report.missing_cells, (self.cells[1].cell_id,))

    def test_failed_check_fails_campaign(self):
        results = [result_for(self.spec, self.cells[0], Decision.FAIL), result_for(self.spec, self.cells[1])]
        self.assertEqual(assemble_campaign(self.spec, results).decision, Decision.FAIL)

    def test_blocked_check_blocks_campaign(self):
        results = [result_for(self.spec, self.cells[0], Decision.BLOCKED), result_for(self.spec, self.cells[1])]
        self.assertEqual(assemble_campaign(self.spec, results).decision, Decision.BLOCKED)

    def test_stale_spec_digest_is_invalid_and_fails(self):
        results = [result_for(self.spec, self.cells[0], digest="0" * 64), result_for(self.spec, self.cells[1])]
        report = assemble_campaign(self.spec, results)
        self.assertEqual(report.decision, Decision.FAIL)
        self.assertIn(f"{self.cells[0].cell_id}:spec-digest", report.invalid_cells)

    def test_missing_required_check_is_invalid(self):
        results = [result_for(self.spec, self.cells[0], missing_check=True), result_for(self.spec, self.cells[1])]
        report = assemble_campaign(self.spec, results)
        self.assertIn(f"{self.cells[0].cell_id}:checks", report.invalid_cells)

    def test_duplicate_cell_result_is_invalid(self):
        one = result_for(self.spec, self.cells[0])
        report = assemble_campaign(self.spec, [one, one, result_for(self.spec, self.cells[1])])
        self.assertIn(f"{self.cells[0].cell_id}:duplicate", report.invalid_cells)

    def test_unexpected_cell_is_reported(self):
        other = MatrixSpec("small", (Dimension("x", ("c",)),), ("one", "two"))
        unexpected = result_for(other, other.cells()[0])
        report = assemble_campaign(self.spec, [unexpected])
        self.assertEqual(report.unexpected_cells, (unexpected.cell_id,))


def make_bundle(root: Path, version="v1", content=b"application", *, revision="abcdef1") -> Path:
    bundle = root / f"bundle-{version}"
    bundle.mkdir()
    binary = bundle / "FoamCAD.exe"
    binary.write_bytes(content)
    manifest = {
        "version": version, "source_revision": revision,
        "entries": [{"path": "FoamCAD.exe", "sha256": digest_file(binary), "size": len(content)}],
    }
    (bundle / "manifest.json").write_text(json.dumps(manifest), "utf-8")
    return bundle


class LifecycleCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.app = self.root / "app"
        self.user = self.root / "user"
        self.user.mkdir()
        (self.user / "project.FCStd").write_bytes(b"user project")
        self.manager = LifecycleManager(self.app, self.user, clock_ns=lambda: 100)

    def tearDown(self):
        self.temp.cleanup()


class TestBundleVerification(LifecycleCase):
    def test_valid_bundle_passes(self):
        bundle = make_bundle(self.root)
        manifest = read_manifest(bundle / "manifest.json")
        self.assertEqual(verify_bundle(bundle, manifest), ())

    def test_tampered_bundle_fails_digest(self):
        bundle = make_bundle(self.root)
        manifest = read_manifest(bundle / "manifest.json")
        (bundle / "FoamCAD.exe").write_bytes(b"tampered")
        self.assertTrue(any("mismatch" in item for item in verify_bundle(bundle, manifest)))

    def test_undeclared_file_is_refused(self):
        bundle = make_bundle(self.root)
        manifest = read_manifest(bundle / "manifest.json")
        (bundle / "surprise.dll").write_bytes(b"x")
        self.assertIn("surprise.dll: undeclared file", verify_bundle(bundle, manifest))

    def test_missing_file_is_reported(self):
        bundle = make_bundle(self.root)
        manifest = read_manifest(bundle / "manifest.json")
        (bundle / "FoamCAD.exe").unlink()
        self.assertIn("FoamCAD.exe: missing", verify_bundle(bundle, manifest))

    def test_parent_traversal_is_refused(self):
        bundle = make_bundle(self.root)
        value = json.loads((bundle / "manifest.json").read_text("utf-8"))
        value["entries"][0]["path"] = "../outside.exe"
        (bundle / "manifest.json").write_text(json.dumps(value), "utf-8")
        with self.assertRaises(LifecycleError):
            read_manifest(bundle / "manifest.json")

    def test_casefold_duplicate_paths_are_refused(self):
        bundle = make_bundle(self.root)
        value = json.loads((bundle / "manifest.json").read_text("utf-8"))
        value["entries"].append({**value["entries"][0], "path": "foamcad.EXE"})
        (bundle / "manifest.json").write_text(json.dumps(value), "utf-8")
        with self.assertRaises(LifecycleError):
            read_manifest(bundle / "manifest.json")


class TestLifecycleManager(LifecycleCase):
    def test_roots_must_be_disjoint(self):
        with self.assertRaises(LifecycleError):
            LifecycleManager(self.root / "both", self.root / "both" / "user")

    def test_clean_install_activates_verified_slot(self):
        state = self.manager.install(make_bundle(self.root, "v1"))
        self.assertEqual(state.state, InstallState.INSTALLED)
        self.assertEqual(state.active, "v1")
        self.assertTrue((self.app / "versions" / "v1" / "FoamCAD.exe").is_file())

    def test_second_clean_install_is_refused(self):
        self.manager.install(make_bundle(self.root, "v1"))
        with self.assertRaisesRegex(LifecycleError, "absent"):
            self.manager.install(make_bundle(self.root, "v2"))

    def test_upgrade_preserves_old_slot_for_rollback(self):
        self.manager.install(make_bundle(self.root, "v1"))
        state = self.manager.upgrade(make_bundle(self.root, "v2", b"two"))
        self.assertEqual((state.active, state.rollback), ("v2", "v1"))
        self.assertTrue((self.app / "versions" / "v1").is_dir())

    def test_upgrade_without_install_is_refused(self):
        with self.assertRaises(LifecycleError):
            self.manager.upgrade(make_bundle(self.root, "v2"))

    def test_rollback_swaps_active_and_rollback(self):
        self.manager.install(make_bundle(self.root, "v1"))
        self.manager.upgrade(make_bundle(self.root, "v2", b"two"))
        state = self.manager.rollback_active()
        self.assertEqual((state.active, state.rollback), ("v1", "v2"))

    def test_rollback_without_slot_is_refused(self):
        self.manager.install(make_bundle(self.root, "v1"))
        with self.assertRaisesRegex(LifecycleError, "no rollback"):
            self.manager.rollback_active()

    def test_corrupt_active_slot_reports_degraded(self):
        self.manager.install(make_bundle(self.root, "v1"))
        (self.app / "versions" / "v1" / "FoamCAD.exe").write_bytes(b"bad")
        self.assertEqual(self.manager.snapshot().state, InstallState.DEGRADED)

    def test_repair_replaces_corrupt_active_slot(self):
        bundle = make_bundle(self.root, "v1")
        self.manager.install(bundle)
        (self.app / "versions" / "v1" / "FoamCAD.exe").write_bytes(b"bad")
        state = self.manager.repair(bundle)
        self.assertEqual(state.state, InstallState.INSTALLED)

    def test_repair_refuses_intact_slot(self):
        bundle = make_bundle(self.root, "v1")
        self.manager.install(bundle)
        with self.assertRaisesRegex(LifecycleError, "intact"):
            self.manager.repair(bundle)

    def test_repair_bundle_must_match_active_version(self):
        self.manager.install(make_bundle(self.root, "v1"))
        (self.app / "versions" / "v1" / "FoamCAD.exe").write_bytes(b"bad")
        with self.assertRaisesRegex(LifecycleError, "match"):
            self.manager.repair(make_bundle(self.root, "v2"))

    def test_uninstall_preserves_user_data_by_default(self):
        self.manager.install(make_bundle(self.root, "v1"))
        state = self.manager.uninstall()
        self.assertEqual(state.state, InstallState.ABSENT)
        self.assertTrue((self.user / "project.FCStd").is_file())

    def test_explicit_exact_token_purges_user_data(self):
        self.manager.install(make_bundle(self.root, "v1"))
        self.manager.uninstall(purge_token=LifecycleManager.PURGE_TOKEN)
        self.assertFalse(self.user.exists())

    def test_wrong_purge_token_is_refused(self):
        self.manager.install(make_bundle(self.root, "v1"))
        with self.assertRaisesRegex(LifecycleError, "token"):
            self.manager.uninstall(purge_token="yes")

    def test_single_writer_lock_is_enforced(self):
        self.app.mkdir()
        (self.app / ".lifecycle.lock").write_text("held", "utf-8")
        with self.assertRaisesRegex(LifecycleError, "another"):
            self.manager.install(make_bundle(self.root, "v1"))

    def test_recover_removes_abandoned_staging_slot(self):
        self.manager.install(make_bundle(self.root, "v1"))
        abandoned = self.app / "versions" / ".v2.abandoned.staging"
        abandoned.mkdir()
        (abandoned / "partial").write_bytes(b"x")
        self.manager.recover()
        self.assertFalse(abandoned.exists())

    def test_journal_records_ordered_transition_phases(self):
        self.manager.install(make_bundle(self.root, "v1"))
        events = json.loads((self.app / "lifecycle-journal.json").read_text("utf-8"))["events"]
        self.assertEqual([item["phase"] for item in events], ["begin", "staged", "activated", "complete"])
        self.assertEqual([item["sequence"] for item in events], [1, 2, 3, 4])


if __name__ == "__main__":
    unittest.main()
