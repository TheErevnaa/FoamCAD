# SPDX-License-Identifier: LGPL-2.1-or-later
"""Assemble RC1/RC2/RC3 burn-down without collapsing partial evidence."""

from __future__ import annotations

import argparse
import time
from dataclasses import asdict, dataclass
from pathlib import Path

try:
    from release_protocol import atomic_json, digest_file, digest_value, load_json, summarize_failures
except ImportError:
    from .release_protocol import atomic_json, digest_file, digest_value, load_json, summarize_failures


@dataclass(frozen=True)
class InputSpec:
    key: str
    format: str
    stage: str
    title: str
    required_status: str = "pass"
    external: bool = False


@dataclass(frozen=True)
class InputAssessment:
    key: str
    stage: str
    title: str
    path: str
    sha256: str
    expected_format: str
    observed_format: str
    required_status: str
    observed_status: str
    external: bool
    status: str
    failures: tuple[str, ...]


SPECS = (
    InputSpec("headless", "", "RC1", "Complete installed-build regression"),
    InputSpec("gui", "foamcad.gui-evidence", "RC1", "Live GUI workflow evidence"),
    InputSpec("qualification", "foamcad.release-qualification", "RC1", "Requirement qualification", "release-ready", True),
    InputSpec("documentation", "foamcad.documentation-audit", "RC1", "Final documentation audit"),
    InputSpec("corpus", "foamcad.corpus-campaign", "RC2", "Certification corpus repeated three times"),
    InputSpec("integration", "foamcad.package-export-campaign", "RC2", "Package export validation", "pass", True),
    InputSpec("profiles", "foamcad.profile-attestation", "RC3", "Independent production profile reproduction"),
    InputSpec("package", "foamcad.package-qualification", "RC3", "Relocatable package and SBOM"),
    InputSpec("installer", "foamcad.installer-evidence", "RC3", "Compiled installer evidence"),
    InputSpec("windows", "foamcad.windows-qualification", "RC3", "Clean Windows and privilege matrix", "pass", True),
    InputSpec("migration", "foamcad.migration-qualification", "RC3", "Upgrade and migration matrix", "pass", True),
    InputSpec("recovery", "foamcad.recovery-drill-qualification", "RC3", "Destructive recovery drill matrix", "pass", True),
    InputSpec("signatures", "", "RC3", "Authenticode and timestamp verification", "pass", True),
    InputSpec("soak", "foamcad.release-soak", "RC3", "Release-duration soak"),
    InputSpec("confidentiality", "foamcad.confidentiality-audit", "RC3", "Runtime and authoring confidentiality audit"),
    InputSpec("extensions", "foamcad.extension-qualification", "RC3", "Extension registry and trust-boundary qualification"),
    InputSpec("findings", "foamcad.finding-registry", "RC3", "Finding closure and waiver governance"),
    InputSpec("invalidation", "foamcad.release-invalidation", "RC3", "Final candidate input invalidation check"),
    InputSpec("operations", "foamcad.operational-readiness", "RC3", "Support and operational readiness rehearsals", "pass", True),
    InputSpec("approvals", "foamcad.release-approvals", "RC3", "Named authority approvals", "pass", True),
)


def _observed_status(value: dict) -> str:
    if value.get("status") is not None:
        return str(value["status"])
    if value.get("overall_ok") is True:
        return "pass"
    if value.get("overall_ok") is False:
        return "fail"
    return "unknown"


def assess_input(spec: InputSpec, path: Path | None) -> InputAssessment:
    failures = []
    if path is None:
        return InputAssessment(
            spec.key, spec.stage, spec.title, "", "", spec.format, "",
            spec.required_status, "missing", spec.external, "open", ("evidence not supplied",),
        )
    path = path.resolve()
    try:
        value = load_json(path)
        observed_format = str(value.get("format", ""))
        observed_status = _observed_status(value)
        if spec.format and observed_format != spec.format:
            failures.append(f"format is {observed_format!r}, expected {spec.format!r}")
        if spec.key == "headless":
            if value.get("overall_ok") is not True:
                failures.append("headless overall_ok is not true")
            observed_status = "pass" if not failures else "fail"
        elif spec.key == "installer":
            compiled = value.get("compilation", {}).get("status") == "pass"
            audited = value.get("audit", {}).get("status") == "pass"
            observed_status = "pass" if compiled and audited else "partial" if audited else "fail"
        elif spec.key == "invalidation" and value.get("requires_requalification") is True:
            failures.append("candidate inputs changed and require requalification")
        elif spec.key == "soak":
            policy = value.get("policy") if isinstance(value.get("policy"), dict) else {}
            if policy.get("qualification_class") != "release":
                failures.append("soak evidence is not release-class")
            if int(policy.get("duration_s", 0)) < 8 * 3600 or int(policy.get("minimum_cycles", 0)) < 50:
                failures.append("soak evidence is below the 8-hour/50-cycle release minimum")
        if observed_status != spec.required_status:
            failures.append(f"status is {observed_status!r}, required {spec.required_status!r}")
        digest = digest_file(path)
    except Exception as exc:
        observed_format, observed_status, digest = "", "invalid", ""
        failures.append(str(exc))
    return InputAssessment(
        spec.key, spec.stage, spec.title, str(path), digest, spec.format,
        observed_format, spec.required_status, observed_status, spec.external,
        "met" if not failures else "open", tuple(summarize_failures(failures)),
    )


def assemble(inputs: dict[str, Path | None], *, source_revision: str = "", plan_revision: str = "") -> dict:
    assessments = [assess_input(spec, inputs.get(spec.key)) for spec in SPECS]
    failures = []
    stages = {}
    for stage in ("RC1", "RC2", "RC3"):
        members = [item for item in assessments if item.stage == stage]
        stage_failures = [f"{item.key}: {failure}" for item in members for failure in item.failures]
        stage_met = not stage_failures
        stages[stage] = {
            "title": {"RC1": "Functional", "RC2": "Certification", "RC3": "Release"}[stage],
            "requirements": [item.key for item in members],
            "met": sum(item.status == "met" for item in members),
            "total": len(members), "failures": stage_failures,
            "status": "pass" if stage_met else "open",
        }
        failures.extend(f"{stage}/{item}" for item in stage_failures)
    if not source_revision:
        failures.append("source revision is not supplied")
    if not plan_revision:
        failures.append("Plan revision is not supplied")
    if source_revision and plan_revision and source_revision != plan_revision:
        failures.append("source revision and Plan revision do not match")
    external_open = [item.key for item in assessments if item.external and item.status != "met"]
    result = {
        "format": "foamcad.release-candidate", "version": 1,
        "created_ns": time.time_ns(), "source_revision": source_revision,
        "plan_revision": plan_revision, "requirements": [asdict(item) for item in assessments],
        "stages": stages, "external_open": external_open,
        "summary": {
            "requirements": len(assessments), "met": sum(item.status == "met" for item in assessments),
            "open": sum(item.status != "met" for item in assessments),
            "passed_stages": sum(item["status"] == "pass" for item in stages.values()),
            "release_blockers": len(failures),
        },
        "failures": summarize_failures(failures),
        "status": "release-ready" if not failures else "open",
        "release_ready": not failures,
        "decision": "Promotion requires every RC stage and external authority row to pass against matching source and Plan revisions.",
    }
    result["candidate_sha256"] = digest_value({key: value for key, value in result.items() if key != "created_ns"})
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for spec in SPECS:
        parser.add_argument(f"--{spec.key}", type=Path)
    parser.add_argument("--source-revision", default="")
    parser.add_argument("--plan-revision", default="")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--require-release-ready", action="store_true")
    args = parser.parse_args(argv)
    result = assemble(
        {spec.key: getattr(args, spec.key) for spec in SPECS},
        source_revision=args.source_revision, plan_revision=args.plan_revision,
    )
    atomic_json(args.output, result)
    print(
        f"release candidate: {result['status']} "
        f"({result['summary']['met']}/{result['summary']['requirements']})"
    )
    return 2 if args.require_release_ready and not result["release_ready"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
