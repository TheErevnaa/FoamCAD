# SPDX-License-Identifier: LGPL-2.1-or-later
"""Command-line entry point for FoamCAD production qualification controls.

This CLI generates specifications and evaluates supplied evidence; it never
manufactures external results.  Commands that need product owners, clean VMs,
certificates, or independent approvals emit OPEN/BLOCKED templates whose
empty result sections remain visibly incomplete.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def _bootstrap() -> None:
    module = Path(__file__).resolve().parents[1]
    if str(module) not in sys.path:
        sys.path.insert(0, str(module))


_bootstrap()

from foamcad.release.archive import seal as seal_archive, verify as verify_archive  # noqa: E402
from foamcad.release.candidate import hardened_v1_requirements  # noqa: E402
from foamcad.release.confidentiality import audit as audit_confidentiality  # noqa: E402
from foamcad.release.documentation import audit as audit_documentation, hardened_requirements as documentation_requirements  # noqa: E402
from foamcad.release.evidence import EvidenceStore, verify_seal  # noqa: E402
from foamcad.release.installer import audit_nsis  # noqa: E402
from foamcad.release.integration import reference_journeys  # noqa: E402
from foamcad.release.matrix import recovery_spec, windows_lifecycle_spec  # noqa: E402
from foamcad.release.model import atomic_json, load_json, utc_ns  # noqa: E402
from foamcad.release.operations import default_rehearsals  # noqa: E402
from foamcad.release.policy import ReleasePolicy, weakening  # noqa: E402
from foamcad.release.recovery import discover  # noqa: E402
from foamcad.release.schemas import SchemaRegistry, audit_schema_directory  # noqa: E402
from foamcad.release.security import AuditPolicy, report as security_report  # noqa: E402
from foamcad.release.supply_chain import audit, cyclonedx, load_components  # noqa: E402


def _write(path: Path | None, value) -> None:
    if path:
        atomic_json(path, value)
    else:
        json.dump(value, sys.stdout, indent=2, sort_keys=True)
        sys.stdout.write("\n")


def command_specs(args) -> int:
    value = {
        "format": "foamcad.qualification-specifications", "version": 1,
        "created_ns": utc_ns(),
        "windows_lifecycle": windows_lifecycle_spec().to_dict(),
        "recovery": recovery_spec().to_dict(),
        "journeys": [item.to_dict() for item in reference_journeys()],
        "operations": [item.to_dict() for item in default_rehearsals()],
        "requirements": [item.to_dict() for item in hardened_v1_requirements()],
        "external_results_supplied": False,
        "status": "template-only",
    }
    _write(args.output, value)
    return 0


def command_evidence_verify(args) -> int:
    report = EvidenceStore(args.root).verify(
        require_clean=args.require_clean, reject_untracked=not args.allow_untracked
    )
    _write(args.output, report.to_dict())
    return 0 if report.ok else 2


def command_seal_verify(args) -> int:
    ok, errors = verify_seal(args.root, args.seal)
    _write(args.output, {"ok": ok, "errors": list(errors)})
    return 0 if ok else 2


def command_recovery_discover(args) -> int:
    candidates = discover(args.root)
    value = {
        "format": "foamcad.recovery-catalog", "version": 1,
        "root": str(args.root.resolve()), "created_ns": utc_ns(),
        "candidates": [item.to_dict() for item in candidates],
        "recoverable": sum(item.state.value == "recoverable" for item in candidates),
    }
    _write(args.output, value)
    return 0


def command_sbom(args) -> int:
    components = load_components(args.components)
    report = audit(args.stage, components, forbidden_licenses=args.forbid_license)
    value = report.to_dict()
    if args.cyclonedx:
        atomic_json(args.cyclonedx, cyclonedx(report))
    _write(args.output, value)
    return 0 if report.decision.value == "pass" else 2


def command_archive_seal(args) -> int:
    path = seal_archive(args.root, candidate_id=args.candidate_id)
    print(path)
    return 0


def command_archive_verify(args) -> int:
    errors = verify_archive(args.root, reject_untracked=not args.allow_untracked)
    _write(args.output, {"ok": not errors, "errors": list(errors)})
    return 0 if not errors else 2


def command_schema_audit(args) -> int:
    errors = audit_schema_directory(args.root)
    value = {
        "format": "foamcad.schema-audit",
        "version": 1,
        "schemas": list(SchemaRegistry(args.root).inventory()) if not errors else [],
        "errors": list(errors),
        "decision": "pass" if not errors else "fail",
        "created_ns": utc_ns(),
    }
    _write(args.output, value)
    return 0 if not errors else 2


def command_policy_audit(args) -> int:
    baseline = ReleasePolicy.from_json(args.baseline)
    candidate = ReleasePolicy.from_json(args.candidate) if args.candidate else baseline
    errors = weakening(baseline, candidate) if args.candidate else ()
    value = {
        "format": "foamcad.policy-audit",
        "version": 1,
        "baseline_sha256": baseline.policy_sha256,
        "candidate_sha256": candidate.policy_sha256,
        "weakening": list(errors),
        "decision": "pass" if not errors else "fail",
        "created_ns": utc_ns(),
    }
    _write(args.output, value)
    return 0 if not errors else 2


def command_documentation_audit(args) -> int:
    value = audit_documentation(args.root, documentation_requirements())
    _write(args.output, value)
    return 0 if value["decision"] == "pass" else 2


def command_installer_audit(args) -> int:
    value = audit_nsis(args.source)
    _write(args.output, value)
    return 0 if value["decision"] == "pass" else 2


def command_confidentiality_audit(args) -> int:
    value = audit_confidentiality(
        args.root,
        package_kind=args.package_kind,
        allowed_authoring=args.allow_authoring,
    )
    _write(args.output, value)
    return 0 if value["decision"] == "pass" else 2


def command_security_audit(args) -> int:
    policy = AuditPolicy.from_json(args.policy) if args.policy else AuditPolicy()
    value = security_report(args.source, policy, stage=args.stage)
    _write(args.output, value)
    return 0 if value["decision"] == "pass" else 2


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(description=__doc__)
    sub = root.add_subparsers(dest="command", required=True)

    specs = sub.add_parser("specs", help="emit exact external campaign specifications")
    specs.add_argument("--output", type=Path)
    specs.set_defaults(function=command_specs)

    evidence = sub.add_parser("evidence-verify", help="verify an append-only evidence store")
    evidence.add_argument("root", type=Path)
    evidence.add_argument("--require-clean", action="store_true")
    evidence.add_argument("--allow-untracked", action="store_true")
    evidence.add_argument("--output", type=Path)
    evidence.set_defaults(function=command_evidence_verify)

    seal_check = sub.add_parser("seal-verify", help="verify an evidence seal")
    seal_check.add_argument("root", type=Path)
    seal_check.add_argument("seal", type=Path)
    seal_check.add_argument("--output", type=Path)
    seal_check.set_defaults(function=command_seal_verify)

    recovery = sub.add_parser("recovery-discover", help="build a recovery candidate catalog")
    recovery.add_argument("root", type=Path)
    recovery.add_argument("--output", type=Path)
    recovery.set_defaults(function=command_recovery_discover)

    sbom = sub.add_parser("sbom", help="audit a staged runtime and emit SBOM")
    sbom.add_argument("stage", type=Path)
    sbom.add_argument("components", type=Path)
    sbom.add_argument("--forbid-license", action="append", default=[])
    sbom.add_argument("--cyclonedx", type=Path)
    sbom.add_argument("--output", type=Path)
    sbom.set_defaults(function=command_sbom)

    archive = sub.add_parser("archive-seal", help="seal a final evidence archive")
    archive.add_argument("root", type=Path)
    archive.add_argument("candidate_id")
    archive.set_defaults(function=command_archive_seal)

    archive_check = sub.add_parser("archive-verify", help="offline-verify a release archive")
    archive_check.add_argument("root", type=Path)
    archive_check.add_argument("--allow-untracked", action="store_true")
    archive_check.add_argument("--output", type=Path)
    archive_check.set_defaults(function=command_archive_verify)

    schemas = sub.add_parser("schema-audit", help="audit the installed JSON Schema registry")
    schemas.add_argument("root", type=Path)
    schemas.add_argument("--output", type=Path)
    schemas.set_defaults(function=command_schema_audit)

    policy_check = sub.add_parser("policy-audit", help="load policy and reject baseline weakening")
    policy_check.add_argument("baseline", type=Path)
    policy_check.add_argument("--candidate", type=Path)
    policy_check.add_argument("--output", type=Path)
    policy_check.set_defaults(function=command_policy_audit)

    docs = sub.add_parser("documentation-audit", help="audit required release documentation")
    docs.add_argument("root", type=Path)
    docs.add_argument("--output", type=Path)
    docs.set_defaults(function=command_documentation_audit)

    installer = sub.add_parser("installer-audit", help="audit an NSIS installer source")
    installer.add_argument("source", type=Path)
    installer.add_argument("--output", type=Path)
    installer.set_defaults(function=command_installer_audit)

    confidentiality = sub.add_parser("confidentiality-audit", help="scan staged package for disclosure")
    confidentiality.add_argument("root", type=Path)
    confidentiality.add_argument("package_kind", choices=("runtime", "authoring"))
    confidentiality.add_argument("--allow-authoring", action="append", default=[])
    confidentiality.add_argument("--output", type=Path)
    confidentiality.set_defaults(function=command_confidentiality_audit)

    security = sub.add_parser("security-audit", help="scan source and optionally a staged bundle")
    security.add_argument("source", type=Path)
    security.add_argument("--stage", type=Path)
    security.add_argument("--policy", type=Path)
    security.add_argument("--output", type=Path)
    security.set_defaults(function=command_security_audit)
    return root


def main(argv=None) -> int:
    args = parser().parse_args(argv)
    try:
        return args.function(args)
    except Exception as exc:  # noqa: BLE001 - CLI emits one controlled error
        print(f"release qualification error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
