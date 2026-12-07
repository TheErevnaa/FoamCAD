# SPDX-License-Identifier: LGPL-2.1-or-later
"""Recovery and supply-chain qualification tests."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from foamcad.release.model import Decision, atomic_json, digest_file
from foamcad.release.recovery import (
    CandidateState,
    RecoveryError,
    discover,
    inspect_candidate,
    quarantine,
    restore,
    retention_plan,
    write_autosave,
)
from foamcad.release.supply_chain import (
    Component,
    SupplyChainError,
    audit,
    classify,
    cyclonedx,
    inventory,
    load_components,
)


class RecoveryCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.source = self.root / "project.FCStd"
        self.source.write_bytes(b"original")
        self.recovery = self.root / "recovery"

    def tearDown(self):
        self.temp.cleanup()


class TestAutosaveRecovery(RecoveryCase):
    def test_write_autosave_is_digest_bound(self):
        candidate = write_autosave(
            self.source, self.recovery, document_id="doc-1", revision="abc1234",
            sequence=1, created_ns=10,
        )
        self.assertEqual(candidate.state, CandidateState.RECOVERABLE)
        self.assertEqual(digest_file(Path(candidate.autosave_path)), candidate.autosave_sha256)

    def test_write_autosave_requires_existing_source(self):
        with self.assertRaises(RecoveryError):
            write_autosave(self.root / "missing", self.recovery, document_id="d", revision="r", sequence=1)

    def test_write_autosave_requires_positive_sequence(self):
        with self.assertRaises(RecoveryError):
            write_autosave(self.source, self.recovery, document_id="d", revision="r", sequence=0)

    def test_unchanged_source_makes_candidate_stale(self):
        candidate = write_autosave(self.source, self.recovery, document_id="doc", revision="r", sequence=1)
        inspected = inspect_candidate(Path(candidate.metadata_path))
        self.assertEqual(inspected.state, CandidateState.STALE)

    def test_changed_source_leaves_candidate_recoverable(self):
        candidate = write_autosave(self.source, self.recovery, document_id="doc", revision="r", sequence=1)
        self.source.write_bytes(b"later unsaved or damaged state")
        inspected = inspect_candidate(Path(candidate.metadata_path))
        self.assertEqual(inspected.state, CandidateState.RECOVERABLE)

    def test_missing_source_leaves_candidate_recoverable(self):
        candidate = write_autosave(self.source, self.recovery, document_id="doc", revision="r", sequence=1)
        self.source.unlink()
        self.assertEqual(inspect_candidate(Path(candidate.metadata_path)).state, CandidateState.RECOVERABLE)

    def test_tampered_autosave_is_corrupt(self):
        candidate = write_autosave(self.source, self.recovery, document_id="doc", revision="r", sequence=1)
        Path(candidate.autosave_path).write_bytes(b"tampered")
        inspected = inspect_candidate(Path(candidate.metadata_path))
        self.assertEqual(inspected.state, CandidateState.CORRUPT)
        self.assertIn("digest", inspected.reason)

    def test_tampered_metadata_is_corrupt(self):
        candidate = write_autosave(self.source, self.recovery, document_id="doc", revision="r", sequence=1)
        value = json.loads(Path(candidate.metadata_path).read_text("utf-8"))
        value["revision"] = "lie"
        atomic_json(Path(candidate.metadata_path), value)
        self.assertEqual(inspect_candidate(Path(candidate.metadata_path)).state, CandidateState.CORRUPT)

    def test_discovery_returns_newest_recoverable_candidate(self):
        first = write_autosave(self.source, self.recovery, document_id="doc", revision="r1", sequence=1, created_ns=10)
        self.source.write_bytes(b"second")
        second = write_autosave(self.source, self.recovery, document_id="doc", revision="r2", sequence=2, created_ns=20)
        self.source.write_bytes(b"third")
        found = discover(self.recovery)
        states = {item.candidate_id: item.state for item in found}
        self.assertEqual(states[first.candidate_id], CandidateState.SUPERSEDED)
        self.assertEqual(states[second.candidate_id], CandidateState.RECOVERABLE)

    def test_restore_creates_verified_copy_and_backup(self):
        candidate = write_autosave(self.source, self.recovery, document_id="doc", revision="r", sequence=1)
        self.source.write_bytes(b"changed")
        candidate = inspect_candidate(Path(candidate.metadata_path))
        destination = self.root / "restored.FCStd"
        destination.write_bytes(b"existing")
        receipt = restore(candidate, destination)
        self.assertTrue(receipt.verified)
        self.assertEqual(destination.read_bytes(), b"original")
        self.assertEqual(Path(receipt.backup_path).read_bytes(), b"existing")

    def test_restore_refuses_stale_or_corrupt_candidate(self):
        candidate = write_autosave(self.source, self.recovery, document_id="doc", revision="r", sequence=1)
        stale = inspect_candidate(Path(candidate.metadata_path))
        with self.assertRaises(RecoveryError):
            restore(stale, self.root / "out")

    def test_restore_rechecks_bytes_after_discovery(self):
        candidate = write_autosave(self.source, self.recovery, document_id="doc", revision="r", sequence=1)
        self.source.write_bytes(b"changed")
        candidate = inspect_candidate(Path(candidate.metadata_path))
        Path(candidate.autosave_path).write_bytes(b"changed after discovery")
        with self.assertRaisesRegex(RecoveryError, "changed"):
            restore(candidate, self.root / "out")

    def test_quarantine_moves_payload_and_metadata(self):
        candidate = write_autosave(self.source, self.recovery, document_id="doc", revision="r", sequence=1)
        folder = quarantine(candidate, self.root / "quarantine")
        self.assertTrue((folder / "quarantine.json").is_file())
        self.assertFalse(Path(candidate.autosave_path).exists())
        self.assertFalse(Path(candidate.metadata_path).exists())

    def test_quarantine_refuses_existing_destination(self):
        candidate = write_autosave(self.source, self.recovery, document_id="doc", revision="r", sequence=1)
        root = self.root / "quarantine"
        (root / candidate.candidate_id).mkdir(parents=True)
        with self.assertRaises(RecoveryError):
            quarantine(candidate, root)

    def test_retention_discards_only_old_stale_or_superseded(self):
        candidates = []
        for index in range(4):
            self.source.write_bytes(f"v{index}".encode())
            item = write_autosave(self.source, self.recovery, document_id="doc", revision="r", sequence=index + 1, created_ns=index + 1)
            self.source.write_bytes(f"after{index}".encode())
            candidates.append(inspect_candidate(Path(item.metadata_path)))
        discovered = discover(self.recovery)
        discard = retention_plan(discovered, keep_per_document=1)
        self.assertGreaterEqual(len(discard), 1)
        newest = max(discovered, key=lambda item: item.created_ns)
        self.assertNotIn(newest.candidate_id, discard)


class SupplyCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.stage = Path(self.temp.name) / "stage"
        self.stage.mkdir()
        (self.stage / "bin").mkdir()
        (self.stage / "bin" / "FoamCAD.exe").write_bytes(b"exe")
        (self.stage / "LICENSE.txt").write_text("LGPL", "utf-8")

    def tearDown(self):
        self.temp.cleanup()

    def component(self, **changes):
        values = dict(
            name="FoamCAD", version="1.0", license="LGPL-2.1-or-later",
            supplier="FoamCAD contributors", homepage="https://example.invalid",
            source="Source/README.md", files=("bin/*", "LICENSE.txt"),
            notices=("LICENSE.txt",),
        )
        values.update(changes)
        return Component(**values)


class TestSupplyInventory(SupplyCase):
    def test_classify_common_file_kinds(self):
        self.assertEqual(classify(Path("x.dll")), "native")
        self.assertEqual(classify(Path("x.py")), "script")
        self.assertEqual(classify(Path("x.zip")), "archive")
        self.assertEqual(classify(Path("LICENSE")), "license")
        self.assertEqual(classify(Path("x.json")), "data")

    def test_inventory_hashes_and_assigns_files(self):
        files = inventory(self.stage, (("bin/*", "FoamCAD"), ("LICENSE.txt", "FoamCAD")))
        self.assertEqual(len(files), 2)
        self.assertEqual({item.component for item in files}, {"FoamCAD"})
        self.assertTrue(all(len(item.sha256) == 64 for item in files))

    def test_inventory_rejects_missing_stage(self):
        with self.assertRaises(SupplyChainError):
            inventory(self.stage / "missing", ())

    def test_clean_component_audit_passes(self):
        (self.stage / "Source").mkdir()
        (self.stage / "Source" / "README.md").write_text("source", "utf-8")
        report = audit(self.stage, (self.component(files=("bin/*", "LICENSE.txt", "Source/*")),))
        self.assertEqual(report.decision, Decision.PASS)

    def test_unowned_native_file_is_blocking(self):
        report = audit(self.stage, (self.component(files=("LICENSE.txt",)),))
        self.assertEqual(report.decision, Decision.FAIL)
        finding = next(item for item in report.findings if item.code == "SBOM-UNOWNED")
        self.assertTrue(finding.blocking)

    def test_unowned_data_is_medium_nonblocking(self):
        (self.stage / "extra.json").write_text("{}", "utf-8")
        component = self.component(files=("bin/*", "LICENSE.txt"))
        report = audit(self.stage, (component,))
        finding = next(item for item in report.findings if item.subject == "extra.json")
        self.assertEqual(finding.severity, "medium")

    def test_unpinned_component_version_blocks(self):
        report = audit(self.stage, (self.component(version="latest"),))
        self.assertEqual(report.decision, Decision.FAIL)
        self.assertIn("SBOM-VERSION", {item.code for item in report.findings})

    def test_unknown_license_blocks(self):
        report = audit(self.stage, (self.component(license="unknown"),))
        self.assertIn("SBOM-LICENSE-UNKNOWN", {item.code for item in report.findings})

    def test_forbidden_license_is_critical(self):
        report = audit(self.stage, (self.component(license="GPL-3.0-only"),), forbidden_licenses=("GPL-3.0-only",))
        finding = next(item for item in report.findings if item.code == "SBOM-LICENSE-FORBIDDEN")
        self.assertEqual(finding.severity, "critical")

    def test_copyleft_without_source_instructions_blocks(self):
        report = audit(self.stage, (self.component(source=""),))
        self.assertIn("SBOM-SOURCE-MISSING", {item.code for item in report.findings})

    def test_missing_notice_blocks(self):
        report = audit(self.stage, (self.component(notices=("MISSING.txt",)),))
        self.assertIn("SBOM-NOTICE-MISSING", {item.code for item in report.findings})

    def test_empty_component_is_reported(self):
        report = audit(self.stage, (self.component(files=("does-not-match/*",)),))
        self.assertIn("SBOM-COMPONENT-EMPTY", {item.code for item in report.findings})

    def test_component_catalog_loads(self):
        path = Path(self.temp.name) / "components.json"
        path.write_text(json.dumps({"components": [self.component().to_dict()]}), "utf-8")
        loaded = load_components(path)
        self.assertEqual(loaded[0].name, "FoamCAD")

    def test_duplicate_component_catalog_is_refused(self):
        path = Path(self.temp.name) / "components.json"
        path.write_text(json.dumps({"components": [self.component().to_dict(), self.component(name="foamcad").to_dict()]}), "utf-8")
        with self.assertRaises(SupplyChainError):
            load_components(path)

    def test_cyclonedx_contains_component_and_license(self):
        report = audit(self.stage, (self.component(),))
        bom = cyclonedx(report)
        self.assertEqual(bom["bomFormat"], "CycloneDX")
        self.assertEqual(bom["components"][0]["licenses"][0]["license"]["id"], "LGPL-2.1-or-later")


if __name__ == "__main__":
    unittest.main()
