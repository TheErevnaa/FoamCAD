# SPDX-License-Identifier: LGPL-2.1-or-later
"""Audit final user/release documentation against certified-scope disclosures."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import time
from pathlib import Path

try:
    from release_protocol import atomic_json, digest_file, digest_value, summarize_failures
except ImportError:
    from .release_protocol import atomic_json, digest_file, digest_value, summarize_failures


REQUIRED_DOCUMENTS = (
    "CERTIFIED_SCOPE.md", "TUTORIAL_QUICK_START.md", "MIGRATION.md",
    "RELEASE_CHECKLIST.md", "INSTALL_LIFECYCLE.md", "SECURITY_MODEL.md",
    "RELEASE_QUALIFICATION.md", "RELEASE_OPERATIONS_RUNBOOK.md",
    "LIFECYCLE_RECOVERY.md", "EVIDENCE_CHAIN.md",
    "QUERY_FACADE.md",
)
REQUIRED_DISCLOSURES = {
    "CERTIFIED_SCOPE.md": ("inherited", "post-V1", "research", "headless", "GUI"),
    "TUTORIAL_QUICK_START.md": ("install", "workspace", "validate", "publish"),
    "MIGRATION.md": ("backup", "rollback", "metadata", "user data"),
    "RELEASE_CHECKLIST.md": ("Standard", "Full", "Worker", "SBOM", "signature"),
    "INSTALL_LIFECYCLE.md": ("upgrade", "rollback", "repair", "uninstall", "preserve"),
    "SECURITY_MODEL.md": ("threat", "confidential", "plugin", "residual"),
    "RELEASE_QUALIFICATION.md": ("external", "approval", "clean", "soak"),
    "RELEASE_OPERATIONS_RUNBOOK.md": ("VM", "certificate", "licensing", "promotion"),
    "LIFECYCLE_RECOVERY.md": ("journal", "lock", "active slot", "user data"),
    "EVIDENCE_CHAIN.md": ("SHA-256", "Merkle", "verify", "signature"),
    "QUERY_FACADE.md": ("read-only", "revision", "Worker", "provider"),
}


def _links(path: Path, text: str) -> list[str]:
    return [target for target in re.findall(r"\[[^\]]+\]\(([^)]+)\)", text) if not re.match(r"^[a-z]+://", target, re.I) and not target.startswith("#")]


def audit(documentation_root: str | Path, capability_matrix: str | Path) -> dict:
    root = Path(documentation_root).resolve()
    matrix_path = Path(capability_matrix).resolve()
    failures = []
    records = []
    for name in REQUIRED_DOCUMENTS:
        path = root / name
        if not path.is_file():
            failures.append(f"required document missing: {name}")
            continue
        text = path.read_text("utf-8", errors="replace")
        missing = [term for term in REQUIRED_DISCLOSURES[name] if term.casefold() not in text.casefold()]
        if missing:
            failures.append(f"{name} misses disclosures: {missing}")
        broken = []
        for target in _links(path, text):
            clean = target.split("#", 1)[0]
            if clean and not (path.parent / clean).resolve().exists():
                broken.append(target)
        if broken:
            failures.append(f"{name} has broken local links: {broken}")
        inaccurate = []
        for pattern in (r"\b100%\s+(?:complete|implemented|parity)\b", r"\bfully\s+production[- ]ready\b", r"\ball gates?\s+(?:pass|closed)\b"):
            if re.search(pattern, text, re.I):
                inaccurate.append(pattern)
        if inaccurate:
            failures.append(f"{name} contains unqualified completion language")
        records.append({
            "path": name, "size": path.stat().st_size, "sha256": digest_file(path),
            "missing_disclosures": missing, "broken_links": broken,
            "unqualified_claim_patterns": inaccurate,
        })
    if not matrix_path.is_file():
        failures.append(f"capability matrix missing: {matrix_path}")
        matrix = {"rows": 0, "v1": 0, "target_assurance": [], "invalid_release": []}
    else:
        with matrix_path.open("r", encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.DictReader(stream))
        target_assurance = []
        invalid_release = []
        for index, row in enumerate(rows, 2):
            release = (row.get("release") or row.get("Release") or "").strip().lower()
            assurance = (row.get("assurance") or row.get("Assurance") or "").strip().lower()
            identifier = row.get("operation_id") or row.get("Operation ID") or f"row-{index}"
            if release == "v1" and assurance == "target":
                target_assurance.append(identifier)
            if release not in {"v1", "post_v1", "research", "inherited", ""}:
                invalid_release.append({"row": index, "identifier": identifier, "release": release})
        if target_assurance:
            failures.append(f"V1 capability rows retain target assurance: {target_assurance}")
        if invalid_release:
            failures.append(f"capability matrix has invalid release values: {invalid_release}")
        matrix = {
            "path": str(matrix_path), "sha256": digest_file(matrix_path),
            "rows": len(rows), "v1": sum((row.get("release") or row.get("Release") or "").strip().lower() == "v1" for row in rows),
            "target_assurance": target_assurance, "invalid_release": invalid_release,
        }
    result = {
        "format": "foamcad.documentation-audit", "version": 1,
        "created_ns": time.time_ns(), "documentation_root": str(root),
        "documents": records, "capability_matrix": matrix,
        "summary": {
            "required_documents": len(REQUIRED_DOCUMENTS), "audited_documents": len(records),
            "failure_count": len(failures),
        },
        "failures": summarize_failures(failures), "status": "pass" if not failures else "fail",
    }
    result["audit_sha256"] = digest_value({key: value for key, value in result.items() if key != "created_ns"})
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--documentation-root", type=Path, required=True)
    parser.add_argument("--capability-matrix", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    result = audit(args.documentation_root, args.capability_matrix)
    atomic_json(args.output, result)
    print(f"documentation audit: {result['status']} ({len(result['failures'])} failures)")
    return 0 if result["status"] == "pass" else 2


if __name__ == "__main__":
    raise SystemExit(main())
