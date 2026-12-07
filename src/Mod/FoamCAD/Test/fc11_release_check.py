# SPDX-License-Identifier: LGPL-2.1-or-later
"""FC11 automatable resilience and release-readiness evidence."""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(Path(__file__).resolve().parent))  # Test/ for _evidence

from _evidence import source_root  # noqa: E402

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.release import RecoveryStore  # noqa: E402
from foamcad import __version__ as FOAMCAD_VERSION  # noqa: E402
from foamcad.revision.persistence import decode  # noqa: E402
from foamcad.semantic import new_surface_region_id  # noqa: E402

_failures = []


def check(condition, description):
    print("  [%s] %s" % ("PASS" if condition else "FAIL", description))
    if not condition:
        _failures.append(description)


def _repository_root():
    # Anchor-based discovery (corpus/ + src/), shared with every other check.
    return source_root(_HERE)


def _section(label, fn):
    """Run one section, converting an abort into a visible failure of THAT section.

    This was one straight-line main(), so the first unexpected exception ended
    the check -- and foamcadcmd runs a script as a non-__main__ module and
    exits 0 after printing the traceback, so the runner graded it PASS on the
    partial [PASS] count already printed. Section [1] is the live hazard: it
    opens documents and writes a recovery checkpoint to a temporary directory,
    so a disk or permissions problem there would have taken the 82 shipped-asset
    assertions of [3] with it, and FC11 would have reported a clean partial pass
    on a release whose assets were never looked at.

    Same containment as cad_corpus_check._section and fc1_distribution_check.
    """
    print("")
    print(label)
    try:
        fn()
    except Exception as exc:  # noqa: BLE001 - reported, never fatal
        check(False, "%s: aborted with %s: %s" % (label, type(exc).__name__, exc))


def _recovery():
    """FC11: a checkpoint must restore a document byte-faithfully."""
    with tempfile.TemporaryDirectory(prefix="foamcad_fc11_") as temporary:
        doc = FoamApp.newDocument("FC11Recovery")
        box = doc.addObject("Part::Feature", "RecoveryBox")
        box.Shape = Part.makeBox(10, 20, 30)
        doc.recompute()
        store = RecoveryStore(Path(temporary) / "recovery", clock_ns=lambda: 11)
        record = store.checkpoint(doc, reason="fc11 check")
        check(record.size > 0, "checkpoint is non-empty")
        check(bool(record.sha256), "checkpoint carries a SHA-256 integrity hash")
        restored_path = store.restore(record, Path(temporary) / "restored.FCStd")
        FoamApp.closeDocument(doc.Name)
        reopened = FoamApp.openDocument(str(restored_path))
        check(reopened.getObject("RecoveryBox") is not None, "checkpoint restores and opens")
        check(abs(reopened.RecoveryBox.Shape.Volume - 6000.0) < 1e-9, "restored geometry is intact")
        FoamApp.closeDocument(reopened.Name)


def _migration():
    """A schema-0 document migrates without inventing review acceptance (3.10)."""
    sem_id = str(new_surface_region_id())
    legacy = {
        "schema_version": 0,
        "regions": [{
            "sem_id": sem_id,
            "display_name": "Inlet",
            "export_name": "inlet",
            "role": "inlet",
        }],
        "memberships": [],
    }
    migrated = decode(legacy)
    region = migrated.find_by_export_name("inlet")
    check(region is not None, "schema-0 semantic region migrates")
    check(region.review_state.value == "unreviewed", "migration does not invent review acceptance")


def _assets():
    """Every artifact the release protocol references is actually shipped."""
    required = (
        "Distribution/package_windows.py",
        "Distribution/FoamCAD-installer.nsi",
        "Distribution/upgrade_windows.py",
        "Distribution/release_evidence.py",
        "Distribution/sign_release.py",
        "Distribution/lifecycle_windows.py",
        "Distribution/lifecycle_matrix.py",
        "Distribution/security_audit.py",
        "Distribution/license_audit.py",
        "Distribution/signature_policy.py",
        "Distribution/installer_audit.py",
        "Distribution/soak_runner.py",
        "Distribution/release_qualification.py",
        "Distribution/evidence_chain.py",
        "Distribution/qualification_runner.py",
        "Distribution/lifecycle_fuzz.py",
        "Distribution/release_protocol.py",
        "Distribution/profile_attestation.py",
        "Distribution/corpus_campaign.py",
        "Distribution/release_soak.py",
        "Distribution/windows_qualification.py",
        "Distribution/package_export.py",
        "Distribution/approval_records.py",
        "Distribution/package_qualification.py",
        "Distribution/migration_qualification.py",
        "Distribution/documentation_audit.py",
        "Distribution/release_candidate.py",
        "Distribution/release_lab.py",
        "Distribution/confidentiality_audit.py",
        "Distribution/extension_qualification.py",
        "Distribution/finding_registry.py",
        "Distribution/artifact_reproducibility.py",
        "Distribution/evidence_archive.py",
        "Distribution/recovery_drill.py",
        "Distribution/release_invalidation.py",
        "Distribution/operational_readiness.py",
        "Distribution/NOTICE.txt",
        "Documentation/CERTIFIED_SCOPE.md",
        "Documentation/TUTORIAL_QUICK_START.md",
        "Documentation/MIGRATION.md",
        "Documentation/RELEASE_CHECKLIST.md",
        "Documentation/INSTALL_LIFECYCLE.md",
        "Documentation/SECURITY_MODEL.md",
        "Documentation/RELEASE_QUALIFICATION.md",
        "Documentation/RELEASE_OPERATIONS_RUNBOOK.md",
        "Documentation/EVIDENCE_CHAIN.md",
        "Documentation/LIFECYCLE_RECOVERY.md",
        "Documentation/RELEASE_LAB.md",
        "Documentation/PROFILE_REPRODUCIBILITY.md",
        "Documentation/CORPUS_AND_SOAK.md",
        "Documentation/WINDOWS_QUALIFICATION.md",
        "Documentation/PACKAGE_EXPORT_QUALIFICATION.md",
        "Documentation/RELEASE_APPROVALS.md",
        "Documentation/MIGRATION_QUALIFICATION.md",
        "Documentation/CONFIDENTIALITY_AND_EXTENSIONS.md",
        "Documentation/EVIDENCE_ARCHIVE_AND_INVALIDATION.md",
        "Documentation/RELEASE_LAB_OPERATOR_CHECKLIST.md",
        "Documentation/OPERATIONAL_READINESS.md",
        "Resources/release-soak-policy.json",
        "Resources/release-soak-preflight.json",
        "Resources/windows-qualification-policy.json",
        "Resources/extension-registry.json",
        "Resources/finding-dispositions.json",
        "Resources/release-invalidation-policy.json",
        "Resources/schemas/windows-cell-result.schema.json",
        "Resources/schemas/package-export-journey.schema.json",
        "Resources/schemas/release-approval.schema.json",
        "Resources/schemas/migration-cell-result.schema.json",
        "Resources/schemas/release-soak.schema.json",
        "Resources/schemas/corpus-campaign.schema.json",
        "Resources/schemas/profile-attestation.schema.json",
        "Resources/schemas/release-candidate.schema.json",
        "Resources/schemas/extension-registry.schema.json",
        "Resources/schemas/finding-dispositions.schema.json",
        "Resources/schemas/evidence-archive.schema.json",
        "Resources/schemas/recovery-drill-result.schema.json",
        "Resources/schemas/release-input-manifest.schema.json",
        "Resources/schemas/recovery-drill-plan.schema.json",
        "Resources/schemas/release-invalidation.schema.json",
        "Resources/schemas/operational-readiness-input.schema.json",
        "Resources/schemas/release-invalidation-policy.schema.json",
    )
    for relative in required:
        check((_HERE / relative).is_file(), relative + " ships")


def _readiness():
    """What is unmeasured stays visible instead of being quietly claimed."""
    thresholds = json.loads((_HERE / "Resources/performance-thresholds.json").read_text("utf-8"))
    if thresholds.get("frozen") is True:
        # RG6 was frozen (ADR-RG6-001). A freeze is only honest if it names the
        # evidence it was derived from and still discloses what remains
        # unmeasured -- otherwise "frozen" could be a fabricated claim.
        check(bool(thresholds.get("frozen_from_evidence")),
              "the RG6 freeze cites the evidence it was derived from")
        check(bool(thresholds.get("deferred_dimensions")),
              "still-deferred RG6 dimensions remain machine-readable")
    else:
        check(bool(thresholds.get("missing_evidence")),
              "provisional RG6 thresholds list their missing evidence, not fabricated")
    repository = _repository_root()
    if repository is not None:
        case_count = len(list((repository / "corpus").rglob("case.yaml")))
        print("  [INFO] authored case.yaml files currently found: %d / 109 minimum" % case_count)
    print("  [INFO] beta-corpus and viewport criteria remain release-gate evidence, not code claims")
    print("  [INFO] certificate signing and formal legal approval require external authorities")


def main():
    print("=" * 72)
    print("FoamCAD FC11 release implementation check")
    print("runtime: FoamCAD %s" % FOAMCAD_VERSION)
    print("=" * 72)

    _section("[1] Autosave and recovery", _recovery)
    _section("[2] Metadata migration", _migration)
    _section("[3] Release assets", _assets)
    _section("[4] Performance and corpus readiness are reported honestly", _readiness)

    print("\n" + "=" * 72)
    if _failures:
        print("FC11 IMPLEMENTATION CHECK: FAILED (%d)" % len(_failures))
        return 1
    print("FC11 IMPLEMENTATION CHECK: AUTOMATABLE COMPONENTS PASSED")
    print("FC11 RELEASE GATE: OPEN pending beta corpus, RG6/GUI evidence, signing,")
    print("formal reviews, and full install/upgrade matrices.")
    return 0



# Run when launched directly, and under the release runner, which executes the
# file through runpy under its module stem rather than __main__ (see
# run_checks.py's _SINGLE_EXECUTION_WRAPPER). Without the second clause the
# sys.exit never fired and the check exited 0 while reporting failures.
# Keyed on argv[0] rather than __name__ so that a plain import -- a sibling
# check reusing a helper, or a unit test using this file as a fixture -- still
# does not run the check.
if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
