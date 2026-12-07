# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run the locally automatable FC11 qualification pipeline in one workspace.

The runner does not synthesize external approval.  It assembles local evidence,
indexes every artifact, and leaves certificate, VM, legal, security-authority,
external-product, and full-corpus rows open when those inputs are absent.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import time
from dataclasses import asdict
from pathlib import Path

try:
    import evidence_chain
    import installer_audit
    import lifecycle_fuzz
    import lifecycle_matrix
    import release_qualification
    import security_audit
    import signature_policy
except ImportError:
    from . import evidence_chain
    from . import installer_audit
    from . import lifecycle_fuzz
    from . import lifecycle_matrix
    from . import release_qualification
    from . import security_audit
    from . import signature_policy


class PipelineError(RuntimeError):
    pass


def _write(path: Path, value: dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + f".tmp-{os.getpid()}")
    temporary.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", "utf-8")
    os.replace(temporary, path)
    return path


def _existing(path: Path | None) -> Path | None:
    if path is None:
        return None
    resolved = path.resolve()
    if not resolved.is_file():
        raise PipelineError(f"declared evidence does not exist: {resolved}")
    return resolved


def _security_report(source: Path, policy_path: Path | None) -> dict:
    if policy_path:
        policy = security_audit.AuditPolicy.from_json(policy_path)
    else:
        policy = security_audit.AuditPolicy()
    findings = security_audit.audit_source(source, policy)
    blockers = [finding for finding in findings if finding.blocking]
    return {
        "format": "foamcad.security-audit",
        "version": 1,
        "created_ns": time.time_ns(),
        "scope": {"source": str(source.resolve()), "bundle": None},
        "threat_model": security_audit.threat_model(),
        "findings": [asdict(finding) for finding in findings],
        "summary": {
            "total": len(findings),
            "blocking": len(blockers),
            "critical": sum(finding.severity == "critical" for finding in findings),
            "high": sum(finding.severity == "high" for finding in findings),
        },
        "status": "pass" if not blockers else "fail",
        "formal_approval": "required-external",
    }


def _installer_report(script: Path, stage: Path | None, output: Path, makensis: str) -> dict:
    audit = installer_audit.audit_script(script)
    if stage is None:
        compilation = {
            "status": "blocked",
            "reason": "no staged bundle supplied",
            "compiler": shutil.which(makensis) if makensis else shutil.which("makensis"),
        }
    else:
        compiler = makensis or shutil.which("makensis") or ""
        compilation = installer_audit.compile_installer(script, stage, output, compiler)
    return {
        "format": "foamcad.installer-evidence",
        "version": 1,
        "created_ns": time.time_ns(),
        "script": str(script.resolve()),
        "audit": audit,
        "compilation": compilation,
        "clean_machine_matrix": {
            "status": "required-external",
            "cases": [
                "supported Windows versions",
                "standard user and administrator",
                "clean install, upgrade, rollback, repair, uninstall",
            ],
        },
    }


def run_pipeline(
    *,
    module_root: str | Path,
    output_root: str | Path,
    build_bin: str | Path,
    headless: Path | None = None,
    gui: Path | None = None,
    profiles: Path | None = None,
    license_evidence: Path | None = None,
    integration: Path | None = None,
    soak_paths: tuple[Path, ...] = (),
    stage: Path | None = None,
    policy: Path | None = None,
    timestamp_url: str = "https://timestamp.digicert.com",
    certificate_thumbprint: str = "",
    makensis: str = "",
    campaign_seed: int = 117011,
    campaign_scenarios: int = 8,
    campaign_steps: int = 30,
) -> dict:
    module_root = Path(module_root).resolve()
    output_root = Path(output_root).resolve()
    build_bin = Path(build_bin).resolve()
    if output_root.exists() and any(output_root.iterdir()):
        raise PipelineError(f"qualification output must be new or empty: {output_root}")
    output_root.mkdir(parents=True, exist_ok=True)
    required = (
        module_root / "foamcad",
        module_root / "Distribution" / "FoamCAD-installer.nsi",
        build_bin,
    )
    missing = [str(path) for path in required if not path.exists()]
    if missing:
        raise PipelineError(f"qualification inputs missing: {missing}")

    started_ns = time.time_ns()
    lifecycle_path = output_root / "lifecycle" / "lifecycle-matrix.json"
    lifecycle_result = lifecycle_matrix.run_matrix(output_root / "lifecycle")
    campaign_result = lifecycle_fuzz.run_campaign(
        output_root / "lifecycle-state-campaign",
        seed=campaign_seed, scenarios=campaign_scenarios, steps=campaign_steps,
    )
    campaign_path = output_root / "lifecycle-state-campaign" / "lifecycle-state-campaign.json"

    security_path = _write(
        output_root / "security-audit.json",
        _security_report(module_root / "foamcad", policy.resolve() if policy else None),
    )
    installer_path = _write(
        output_root / "installer-evidence.json",
        _installer_report(
            module_root / "Distribution" / "FoamCAD-installer.nsi",
            stage.resolve() if stage else None,
            output_root / "installer" / "FoamCAD-setup.exe",
            makensis,
        ),
    )
    signature_path = _write(
        output_root / "signature-plan.json",
        signature_policy.build_plan(
            build_bin,
            timestamp_url=timestamp_url,
            certificate_thumbprint=certificate_thumbprint,
        ),
    )

    qualification_path = output_root / "release-qualification.json"
    qualification_result = release_qualification.assemble(
        headless_path=_existing(headless),
        gui_path=_existing(gui),
        lifecycle_path=lifecycle_path,
        installer_path=installer_path,
        security_path=security_path,
        license_path=_existing(license_evidence),
        signature_path=signature_path,
        profile_path=_existing(profiles),
        soak_paths=tuple(_existing(path) for path in soak_paths),
        integration_path=_existing(integration),
    )
    _write(qualification_path, qualification_result)

    evidence_paths = [
        lifecycle_path, campaign_path, security_path, installer_path,
        signature_path, qualification_path,
    ]
    evidence_paths.extend(
        path for path in (headless, gui, profiles, license_evidence, integration, *soak_paths)
        if path is not None and Path(path).resolve().is_relative_to(output_root)
    )
    chain = evidence_chain.create_index(output_root, evidence_paths)
    chain_path = output_root / "evidence-chain.json"
    evidence_chain.write_index(chain_path, chain)
    chain_verification = evidence_chain.verify_index(output_root, chain)
    chain_verification_path = _write(
        output_root / "evidence-chain-verification.json", chain_verification
    )

    result = {
        "format": "foamcad.local-qualification-run",
        "version": 1,
        "started_ns": started_ns,
        "finished_ns": time.time_ns(),
        "inputs": {
            "module_root": str(module_root),
            "build_bin": str(build_bin),
            "stage": str(stage.resolve()) if stage else None,
            "campaign_seed": campaign_seed,
            "campaign_scenarios": campaign_scenarios,
            "campaign_steps": campaign_steps,
        },
        "artifacts": {
            "lifecycle": str(lifecycle_path),
            "lifecycle_campaign": str(campaign_path),
            "security": str(security_path),
            "installer": str(installer_path),
            "signatures": str(signature_path),
            "qualification": str(qualification_path),
            "evidence_chain": str(chain_path),
            "chain_verification": str(chain_verification_path),
        },
        "checks": {
            "lifecycle_matrix": lifecycle_result["status"],
            "lifecycle_campaign": campaign_result["status"],
            "evidence_chain": chain_verification["status"],
            "qualification": qualification_result["status"],
        },
        "locally_qualified": qualification_result["locally_qualified"],
        "release_ready": qualification_result["release_ready"],
        "status": "complete" if chain_verification["status"] == "pass" else "failed",
        "decision": qualification_result["decision"],
    }
    _write(output_root / "local-qualification-run.json", result)
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--module-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--build-bin", type=Path, required=True)
    parser.add_argument("--headless", type=Path)
    parser.add_argument("--gui", type=Path)
    parser.add_argument("--profiles", type=Path)
    parser.add_argument("--license", type=Path)
    parser.add_argument("--integration", type=Path)
    parser.add_argument("--soak", type=Path, action="append", default=[])
    parser.add_argument("--stage", type=Path)
    parser.add_argument("--policy", type=Path)
    parser.add_argument("--timestamp-url", default="https://timestamp.digicert.com")
    parser.add_argument("--certificate-thumbprint", default="")
    parser.add_argument("--makensis", default="")
    parser.add_argument("--campaign-seed", type=int, default=117011)
    parser.add_argument("--campaign-scenarios", type=int, default=8)
    parser.add_argument("--campaign-steps", type=int, default=30)
    args = parser.parse_args(argv)
    result = run_pipeline(
        module_root=args.module_root, output_root=args.output, build_bin=args.build_bin,
        headless=args.headless, gui=args.gui, profiles=args.profiles,
        license_evidence=args.license, integration=args.integration,
        soak_paths=tuple(args.soak), stage=args.stage, policy=args.policy,
        timestamp_url=args.timestamp_url,
        certificate_thumbprint=args.certificate_thumbprint, makensis=args.makensis,
        campaign_seed=args.campaign_seed, campaign_scenarios=args.campaign_scenarios,
        campaign_steps=args.campaign_steps,
    )
    print(
        f"local qualification pipeline: {result['status']} "
        f"(locally_qualified={result['locally_qualified']}, release_ready={result['release_ready']})"
    )
    return 0 if result["status"] == "complete" else 2


if __name__ == "__main__":
    raise SystemExit(main())
