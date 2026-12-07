# SPDX-License-Identifier: LGPL-2.1-or-later
"""Assemble a complete release-lab workspace from local and external evidence."""

from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path

try:
    import approval_records
    import corpus_campaign
    import documentation_audit
    import migration_qualification
    import package_export
    import profile_attestation
    import release_candidate
    import windows_qualification
    from release_protocol import atomic_json, digest_file, digest_value, load_json, summarize_failures
except ImportError:
    from . import approval_records
    from . import corpus_campaign
    from . import documentation_audit
    from . import migration_qualification
    from . import package_export
    from . import profile_attestation
    from . import release_candidate
    from . import windows_qualification
    from .release_protocol import atomic_json, digest_file, digest_value, load_json, summarize_failures


class ReleaseLabError(RuntimeError):
    pass


def _copy_evidence_reference(path: Path | None) -> dict | None:
    if path is None:
        return None
    path = path.resolve()
    if not path.is_file():
        raise ReleaseLabError(f"declared evidence is missing: {path}")
    value = load_json(path)
    return {
        "path": str(path), "sha256": digest_file(path),
        "format": value.get("format", ""),
        "status": value.get("status", "pass" if value.get("overall_ok") is True else "unknown"),
    }


def run(
    *, output: str | Path, module_root: str | Path, capability_matrix: str | Path,
    release_version: str, installer_sha256: str, source_revision: str,
    plan_revision: str, windows_policy: str | Path,
    predecessors: list[str], migration_fixture_classes: list[str],
    headless: Path | None = None, gui: Path | None = None,
    qualification: Path | None = None, installer: Path | None = None,
    package: Path | None = None, signatures: Path | None = None,
    release_soak: Path | None = None,
    recovery: Path | None = None, confidentiality: Path | None = None,
    extensions: Path | None = None, findings: Path | None = None,
    invalidation: Path | None = None, operations: Path | None = None,
    primary_profiles: Path | None = None, independent_profiles: Path | None = None,
    corpus_evidence: list[Path] | None = None, integration_journeys: list[Path] | None = None,
    migration_results: list[Path] | None = None, windows_results: list[Path] | None = None,
    approval_paths: list[Path] | None = None, verify_approval_signatures: bool = False,
) -> dict:
    output = Path(output).resolve()
    module_root = Path(module_root).resolve()
    if output.exists() and any(output.iterdir()):
        raise ReleaseLabError(f"release-lab output must be new or empty: {output}")
    output.mkdir(parents=True, exist_ok=True)
    started_ns = time.time_ns()
    artifacts = {}
    failures = []

    docs = documentation_audit.audit(
        module_root / "Documentation", Path(capability_matrix).resolve()
    )
    docs_path = atomic_json(output / "documentation-audit.json", docs)
    artifacts["documentation"] = docs_path
    if docs["status"] != "pass":
        failures.extend(f"documentation: {item}" for item in docs["failures"])

    windows_matrix = windows_qualification.build_matrix(
        windows_qualification.load_policy(windows_policy),
        release_version=release_version, installer_sha256=installer_sha256,
    )
    windows_matrix_path = atomic_json(output / "windows-matrix.json", windows_matrix)
    artifacts["windows_matrix"] = windows_matrix_path
    windows_result = windows_qualification.assess_matrix(
        windows_matrix_path, [Path(path).resolve() for path in windows_results or []]
    )
    windows_path = atomic_json(output / "windows-qualification.json", windows_result)
    artifacts["windows"] = windows_path

    migration_matrix = migration_qualification.build_matrix(
        predecessors=predecessors, target=release_version,
        fixture_classes=migration_fixture_classes,
    )
    migration_matrix_path = atomic_json(output / "migration-matrix.json", migration_matrix)
    artifacts["migration_matrix"] = migration_matrix_path
    migration_result = migration_qualification.assess(
        migration_matrix_path, [Path(path).resolve() for path in migration_results or []]
    )
    migration_path = atomic_json(output / "migration-qualification.json", migration_result)
    artifacts["migration"] = migration_path

    profile_path = None
    if primary_profiles:
        profile_result = profile_attestation.audit_matrices(
            primary_profiles, independent_profiles, require_production=True
        )
        profile_path = atomic_json(output / "profile-attestation.json", profile_result)
        artifacts["profiles"] = profile_path

    corpus_path = None
    if corpus_evidence:
        corpus_result = corpus_campaign.assess_existing(corpus_evidence)
        corpus_path = atomic_json(output / "corpus-campaign.json", corpus_result)
        artifacts["corpus"] = corpus_path

    integration_path = None
    if integration_journeys:
        integration_result = package_export.assess_campaign(integration_journeys)
        integration_path = atomic_json(output / "package-export.json", integration_result)
        artifacts["integration"] = integration_path

    approvals_path = None
    if approval_paths:
        approval_result = approval_records.assess_approvals(
            approval_paths, verify_signatures=verify_approval_signatures
        )
        approvals_path = atomic_json(output / "release-approvals.json", approval_result)
        artifacts["approvals"] = approvals_path

    candidate_inputs = {
        "headless": headless, "gui": gui, "qualification": qualification,
        "documentation": docs_path, "corpus": corpus_path,
        "integration": integration_path, "profiles": profile_path,
        "package": package, "installer": installer, "windows": windows_path,
        "migration": migration_path, "signatures": signatures,
        "recovery": recovery, "soak": release_soak,
        "confidentiality": confidentiality, "extensions": extensions,
        "findings": findings, "invalidation": invalidation, "operations": operations,
        "approvals": approvals_path,
    }
    candidate = release_candidate.assemble(
        candidate_inputs, source_revision=source_revision, plan_revision=plan_revision
    )
    candidate_path = atomic_json(output / "release-candidate.json", candidate)
    artifacts["candidate"] = candidate_path
    failures.extend(candidate["failures"])

    references = {
        key: _copy_evidence_reference(Path(path)) for key, path in artifacts.items()
    }
    result = {
        "format": "foamcad.release-lab", "version": 1,
        "started_ns": started_ns, "finished_ns": time.time_ns(),
        "release_version": release_version, "source_revision": source_revision,
        "plan_revision": plan_revision, "artifacts": references,
        "summary": {
            "artifact_count": len(references),
            "candidate_requirements": candidate["summary"]["requirements"],
            "candidate_met": candidate["summary"]["met"],
            "release_blockers": candidate["summary"]["release_blockers"],
        },
        "failures": summarize_failures(failures),
        "status": "release-ready" if candidate["release_ready"] else "open",
        "release_ready": candidate["release_ready"],
    }
    result["lab_sha256"] = digest_value({key: value for key, value in result.items() if key not in {"started_ns", "finished_ns"}})
    atomic_json(output / "release-lab.json", result)
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--module-root", type=Path, required=True)
    parser.add_argument("--capability-matrix", type=Path, required=True)
    parser.add_argument("--release-version", required=True)
    parser.add_argument("--installer-sha256", required=True)
    parser.add_argument("--source-revision", required=True)
    parser.add_argument("--plan-revision", required=True)
    parser.add_argument("--windows-policy", type=Path, required=True)
    parser.add_argument("--predecessor", action="append", required=True)
    parser.add_argument("--migration-fixture-class", action="append", required=True)
    for name in (
        "headless", "gui", "qualification", "installer", "package", "signatures",
        "release-soak", "recovery", "confidentiality", "extensions", "findings",
        "invalidation", "operations", "primary-profiles", "independent-profiles",
    ):
        parser.add_argument(f"--{name}", type=Path)
    parser.add_argument("--corpus-evidence", type=Path, action="append")
    parser.add_argument("--integration-journey", type=Path, action="append")
    parser.add_argument("--migration-result", type=Path, action="append")
    parser.add_argument("--windows-result", type=Path, action="append")
    parser.add_argument("--approval", type=Path, action="append")
    parser.add_argument("--verify-approval-signatures", action="store_true")
    args = parser.parse_args(argv)
    result = run(
        output=args.output, module_root=args.module_root,
        capability_matrix=args.capability_matrix, release_version=args.release_version,
        installer_sha256=args.installer_sha256, source_revision=args.source_revision,
        plan_revision=args.plan_revision, windows_policy=args.windows_policy,
        predecessors=args.predecessor, migration_fixture_classes=args.migration_fixture_class,
        headless=args.headless, gui=args.gui, qualification=args.qualification,
        installer=args.installer, package=args.package, signatures=args.signatures,
        release_soak=args.release_soak, recovery=args.recovery,
        confidentiality=args.confidentiality, extensions=args.extensions,
        findings=args.findings, invalidation=args.invalidation, operations=args.operations,
        primary_profiles=args.primary_profiles,
        independent_profiles=args.independent_profiles, corpus_evidence=args.corpus_evidence,
        integration_journeys=args.integration_journey,
        migration_results=args.migration_result, windows_results=args.windows_result,
        approval_paths=args.approval, verify_approval_signatures=args.verify_approval_signatures,
    )
    print(
        f"release lab: {result['status']} "
        f"({result['summary']['candidate_met']}/{result['summary']['candidate_requirements']})"
    )
    return 0 if result["status"] in {"open", "release-ready"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
