# SPDX-License-Identifier: LGPL-2.1-or-later
"""FoamCAD deterministic release packaging command line.

The tool consumes explicit JSON plans. It does not discover arbitrary files,
guess native ownership, sign binaries, or claim that a locally built package is
release-qualified.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def _bootstrap():
    module = Path(__file__).resolve().parents[1]
    if str(module) not in sys.path:
        sys.path.insert(0, str(module))


_bootstrap()

from foamcad.release.model import atomic_json, load_json  # noqa: E402
from foamcad.release.artifact_diff import DifferencePolicy, compare as compare_artifacts  # noqa: E402
from foamcad.release.native import evaluate_closure, inventory_native  # noqa: E402
from foamcad.release.notices import NoticeComponent, audit as audit_notices, render_notices  # noqa: E402
from foamcad.release.nsis import InstallerMetadata, render_installer, source_attestation  # noqa: E402
from foamcad.release.staging import StagePlan, StageRule, build_stage, build_zip, verify_stage, verify_zip  # noqa: E402
from foamcad.release.support_bundle import DiagnosticInput, assemble as assemble_support, verify as verify_support  # noqa: E402
from foamcad.release.source_material import SourceComponent, audit as audit_source_material  # noqa: E402
from foamcad.release.schemas import SchemaRegistry, audit_schema_directory  # noqa: E402
from foamcad.release.templates import TemplateRegistry, audit_template_directory  # noqa: E402


def _write(path: Path | None, value):
    if path:
        atomic_json(path, value)
    else:
        json.dump(value, sys.stdout, indent=2, sort_keys=True)
        sys.stdout.write("\n")


def _stage_plan(path: Path) -> StagePlan:
    value = load_json(path)
    rules = tuple(StageRule(**item) for item in value["rules"])
    return StagePlan(
        value["candidate_id"],
        value["source_revision"],
        value["profile"],
        rules,
        tuple(value.get("required_roots", ("bin", "Mod", "data"))),
    )


def command_stage(args):
    value = build_stage(_stage_plan(args.plan), args.source, args.stage)
    _write(args.output, value)
    return 0


def command_stage_verify(args):
    failures = verify_stage(args.stage, reject_untracked=not args.allow_untracked)
    _write(args.output, {"ok": not failures, "failures": list(failures)})
    return 0 if not failures else 2


def command_zip(args):
    value = build_zip(args.stage, args.zip, compression=args.compression)
    _write(args.output, value)
    return 0


def command_zip_verify(args):
    failures = verify_zip(args.zip, maximum_members=args.maximum_members, maximum_expanded_bytes=args.maximum_expanded_bytes)
    _write(args.output, {"ok": not failures, "failures": list(failures)})
    return 0 if not failures else 2


def command_nsis(args):
    metadata = InstallerMetadata(**load_json(args.metadata))
    manifest = load_json(args.manifest)
    source = render_installer(metadata, manifest)
    if args.source.exists():
        raise ValueError("NSIS output already exists")
    args.source.parent.mkdir(parents=True, exist_ok=True)
    # Text source is written by the CLI boundary; runtime generation remains pure.
    args.source.write_text(source, "utf-8", newline="\n")
    _write(args.output, source_attestation(metadata, manifest, source))
    return 0


def command_native(args):
    captured = load_json(args.inspections)
    binaries = inventory_native(args.stage, captured)
    value = evaluate_closure(binaries, allowed_external=args.allow_external)
    _write(args.output, value)
    return 0 if value["decision"] == "pass" else 2


def command_notices(args):
    components = tuple(NoticeComponent(**item) for item in load_json(args.catalog)["components"])
    value = audit_notices(args.root, components)
    if args.notices:
        if args.notices.exists():
            raise ValueError("notices output already exists")
        args.notices.parent.mkdir(parents=True, exist_ok=True)
        args.notices.write_text(render_notices(components), "utf-8", newline="\n")
    _write(args.output, value)
    return 0 if value["decision"] == "pass" else 2


def command_support(args):
    plan = load_json(args.plan)
    inputs = tuple(DiagnosticInput(**item) for item in plan["inputs"])
    value = assemble_support(
        args.root,
        args.bundle,
        inputs,
        candidate_id=plan["candidate_id"],
        support_case_id=plan["support_case_id"],
    )
    _write(args.output, value)
    return 0


def command_support_verify(args):
    failures = verify_support(args.bundle)
    _write(args.output, {"ok": not failures, "failures": list(failures)})
    return 0 if not failures else 2


def command_source_material(args):
    catalog = load_json(args.catalog)
    components = tuple(SourceComponent(**item) for item in catalog["components"])
    value = audit_source_material(
        args.root, components,
        maximum_files=args.maximum_files,
        maximum_expanded_bytes=args.maximum_expanded_bytes,
    )
    _write(args.output, value)
    return 0 if value["decision"] == "pass" else 2


def command_artifact_diff(args):
    policy_value = load_json(args.policy) if args.policy else {}
    policy = DifferencePolicy(
        tuple(policy_value.get("ignored_paths", ())),
        tuple(policy_value.get("allowed_changed_paths", ())),
        policy_value.get("require_same_profile", True),
        policy_value.get("require_same_revision", True),
    )
    value = compare_artifacts(load_json(args.left), load_json(args.right), policy)
    _write(args.output, value)
    return 0 if value["decision"] == "pass" else 2


def command_resources(args):
    schema_root = args.resources / "schemas"
    failures = list(audit_schema_directory(schema_root))
    failures.extend(audit_template_directory(args.resources))
    value = {
        "ok": not failures,
        "failures": failures,
        "schemas": list(SchemaRegistry(schema_root).inventory()) if not failures else [],
        "templates": list(TemplateRegistry(args.resources).inventory()) if not failures else [],
    }
    _write(args.output, value)
    return 0 if not failures else 2


def parser():
    root = argparse.ArgumentParser(description=__doc__)
    sub = root.add_subparsers(dest="command", required=True)

    stage = sub.add_parser("stage", help="build a runtime stage from an explicit plan")
    stage.add_argument("source", type=Path)
    stage.add_argument("stage", type=Path)
    stage.add_argument("plan", type=Path)
    stage.add_argument("--output", type=Path)
    stage.set_defaults(function=command_stage)

    stage_verify = sub.add_parser("stage-verify", help="verify a runtime stage")
    stage_verify.add_argument("stage", type=Path)
    stage_verify.add_argument("--allow-untracked", action="store_true")
    stage_verify.add_argument("--output", type=Path)
    stage_verify.set_defaults(function=command_stage_verify)

    zip_command = sub.add_parser("zip", help="build a deterministic relocatable ZIP")
    zip_command.add_argument("stage", type=Path)
    zip_command.add_argument("zip", type=Path)
    zip_command.add_argument("--compression", type=int, default=9, choices=range(0, 10))
    zip_command.add_argument("--output", type=Path)
    zip_command.set_defaults(function=command_zip)

    zip_verify = sub.add_parser("zip-verify", help="verify ZIP safety and integrity")
    zip_verify.add_argument("zip", type=Path)
    zip_verify.add_argument("--maximum-members", type=int, default=100000)
    zip_verify.add_argument("--maximum-expanded-bytes", type=int, default=64 * 1024**3)
    zip_verify.add_argument("--output", type=Path)
    zip_verify.set_defaults(function=command_zip_verify)

    nsis = sub.add_parser("nsis", help="render deterministic NSIS source")
    nsis.add_argument("manifest", type=Path)
    nsis.add_argument("metadata", type=Path)
    nsis.add_argument("source", type=Path)
    nsis.add_argument("--output", type=Path)
    nsis.set_defaults(function=command_nsis)

    native = sub.add_parser("native", help="evaluate captured native dependency inspection")
    native.add_argument("stage", type=Path)
    native.add_argument("inspections", type=Path)
    native.add_argument("--allow-external", action="append", default=[])
    native.add_argument("--output", type=Path)
    native.set_defaults(function=command_native)

    notices = sub.add_parser("notices", help="audit licenses/source and render notices")
    notices.add_argument("root", type=Path)
    notices.add_argument("catalog", type=Path)
    notices.add_argument("--notices", type=Path)
    notices.add_argument("--output", type=Path)
    notices.set_defaults(function=command_notices)

    support = sub.add_parser("support", help="assemble a redacted support bundle")
    support.add_argument("root", type=Path)
    support.add_argument("bundle", type=Path)
    support.add_argument("plan", type=Path)
    support.add_argument("--output", type=Path)
    support.set_defaults(function=command_support)

    support_verify = sub.add_parser("support-verify", help="verify a redacted support bundle")
    support_verify.add_argument("bundle", type=Path)
    support_verify.add_argument("--output", type=Path)
    support_verify.set_defaults(function=command_support_verify)

    source_material = sub.add_parser("source-material", help="audit corresponding-source archives")
    source_material.add_argument("root", type=Path)
    source_material.add_argument("catalog", type=Path)
    source_material.add_argument("--maximum-files", type=int, default=500000)
    source_material.add_argument("--maximum-expanded-bytes", type=int, default=64 * 1024**3)
    source_material.add_argument("--output", type=Path)
    source_material.set_defaults(function=command_source_material)

    artifact_diff = sub.add_parser("artifact-diff", help="compare independent runtime manifests")
    artifact_diff.add_argument("left", type=Path)
    artifact_diff.add_argument("right", type=Path)
    artifact_diff.add_argument("--policy", type=Path)
    artifact_diff.add_argument("--output", type=Path)
    artifact_diff.set_defaults(function=command_artifact_diff)

    resources = sub.add_parser("resources", help="audit packaged schemas and execution templates")
    resources.add_argument("resources", type=Path)
    resources.add_argument("--output", type=Path)
    resources.set_defaults(function=command_resources)
    return root


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        return args.function(args)
    except Exception as exc:  # noqa: BLE001 - controlled CLI boundary
        print(f"release packaging error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
