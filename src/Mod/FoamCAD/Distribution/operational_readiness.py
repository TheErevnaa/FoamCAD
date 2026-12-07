# SPDX-License-Identifier: LGPL-2.1-or-later
"""Assess support, incident, rollback, retention, and publication readiness."""

from __future__ import annotations

import argparse
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

try:
    from release_protocol import (
        ProtocolError, atomic_json, digest_file, digest_value, load_json,
        require_bool, require_identifier, require_mapping, require_sequence,
        require_sha256, require_text, summarize_failures,
    )
except ImportError:
    from .release_protocol import (
        ProtocolError, atomic_json, digest_file, digest_value, load_json,
        require_bool, require_identifier, require_mapping, require_sequence,
        require_sha256, require_text, summarize_failures,
    )


REQUIREMENTS = {
    "support-intake": "Support intake and severity routing were exercised",
    "incident-escalation": "Security and reliability incident escalation was exercised",
    "release-rollback": "Release rollback artifact and instructions were rehearsed",
    "signature-revocation": "Certificate/signature revocation response was rehearsed",
    "evidence-retention": "Evidence archive retention and retrieval were rehearsed",
    "publication-verification": "Published download and signature verification were rehearsed",
    "dependency-response": "Dependency vulnerability response ownership is active",
    "known-limitations": "Certified scope and known limitations match the candidate",
    "backup-restore": "Required operational metadata backup and restore were rehearsed",
    "on-call-handoff": "Named release owner and on-call handoff are recorded",
}


@dataclass(frozen=True)
class ReadinessItem:
    identifier: str
    description: str
    owner: str
    tested_at: str
    expires_at: str
    runbook_path: str
    runbook_sha256: str
    attachment_path: str
    attachment_sha256: str
    observed: str
    passed: bool
    status: str
    failures: tuple[str, ...]


def _time(value: object, field: str, failures: list[str]) -> datetime | None:
    try:
        text = require_text(value, field, maximum=128)
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError("timezone is required")
        return parsed.astimezone(timezone.utc)
    except (ProtocolError, ValueError) as exc:
        failures.append(f"{field} is invalid: {exc}")
        return None


def _bound_file(root: Path, raw: object, field: str, failures: list[str]) -> tuple[str, str]:
    try:
        value = require_mapping(raw, field)
        relative = require_text(value.get("path"), f"{field}.path", maximum=32768)
        expected = require_sha256(value.get("sha256"), f"{field}.sha256")
    except ProtocolError as exc:
        failures.append(str(exc))
        return "", ""
    candidate = Path(relative)
    if candidate.is_absolute() or ".." in candidate.parts:
        failures.append(f"unsafe {field} path: {relative}")
        return relative, expected
    path = root / candidate
    if path.is_symlink() or not path.is_file():
        failures.append(f"{field} is missing: {relative}")
    elif digest_file(path) != expected:
        failures.append(f"{field} digest mismatch: {relative}")
    return relative, expected


def assess(path: str | Path, *, artifact_sha256: str, evidence_archive_sha256: str) -> dict:
    path = Path(path).resolve()
    value = load_json(path, expected_format="foamcad.operational-readiness-input")
    failures = []
    if value.get("artifact_sha256") != artifact_sha256:
        failures.append("operational readiness artifact digest mismatch")
    if value.get("evidence_archive_sha256") != evidence_archive_sha256:
        failures.append("operational readiness evidence archive digest mismatch")
    if value.get("test_double") is not False:
        failures.append("operational readiness must attest test_double=false")
    raw_items = value.get("requirements")
    try:
        raw_items = require_sequence(raw_items, "requirements", minimum=1, maximum=100)
    except ProtocolError as exc:
        failures.append(str(exc))
        raw_items = []
    items = []
    seen = set()
    now = datetime.now(timezone.utc)
    for index, raw in enumerate(raw_items):
        item_failures = []
        try:
            item = require_mapping(raw, f"requirements[{index}]")
            identifier = require_identifier(item.get("identifier"), f"requirements[{index}].identifier")
        except ProtocolError as exc:
            failures.append(str(exc))
            continue
        if identifier in seen:
            failures.append(f"duplicate operational requirement: {identifier}")
            continue
        seen.add(identifier)
        if identifier not in REQUIREMENTS:
            item_failures.append(f"unknown operational requirement: {identifier}")
        try:
            owner = require_text(item.get("owner"), f"{identifier}.owner", maximum=255)
            observed = require_text(item.get("observed"), f"{identifier}.observed", maximum=4096)
            passed = require_bool(item.get("passed"), f"{identifier}.passed")
        except ProtocolError as exc:
            item_failures.append(str(exc))
            owner, observed, passed = "", "", False
        tested = _time(item.get("tested_at"), f"{identifier}.tested_at", item_failures)
        expiry = _time(item.get("expires_at"), f"{identifier}.expires_at", item_failures)
        if tested and tested > now:
            item_failures.append(f"{identifier} tested_at is in the future")
        if expiry and expiry <= now:
            item_failures.append(f"{identifier} readiness evidence is expired")
        if tested and expiry and expiry <= tested:
            item_failures.append(f"{identifier} expiry does not follow its test")
        runbook_path, runbook_sha = _bound_file(path.parent, item.get("runbook"), f"{identifier}.runbook", item_failures)
        attachment_path, attachment_sha = _bound_file(path.parent, item.get("attachment"), f"{identifier}.attachment", item_failures)
        if not passed:
            item_failures.append(f"operational rehearsal failed: {identifier}")
        items.append(ReadinessItem(
            identifier, REQUIREMENTS.get(identifier, ""), owner,
            str(item.get("tested_at", "")), str(item.get("expires_at", "")),
            runbook_path, runbook_sha, attachment_path, attachment_sha,
            observed, passed, "pass" if not item_failures else "fail",
            tuple(summarize_failures(item_failures)),
        ))
        failures.extend(f"{identifier}: {message}" for message in item_failures)
    missing = sorted(set(REQUIREMENTS) - seen)
    if missing:
        failures.append(f"operational readiness requirements missing: {missing}")
    result = {
        "format": "foamcad.operational-readiness", "version": 1,
        "created_ns": time.time_ns(), "input": str(path), "input_sha256": digest_file(path),
        "artifact_sha256": artifact_sha256, "evidence_archive_sha256": evidence_archive_sha256,
        "requirements": [asdict(item) for item in items],
        "coverage": {
            "required": len(REQUIREMENTS), "submitted": len(items),
            "passed": sum(item.status == "pass" for item in items), "missing": missing,
        },
        "failures": summarize_failures(failures), "status": "pass" if not failures else "fail",
    }
    result["readiness_sha256"] = digest_value({key: value for key, value in result.items() if key != "created_ns"})
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--artifact-sha256", required=True)
    parser.add_argument("--evidence-archive-sha256", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    result = assess(args.input, artifact_sha256=args.artifact_sha256,
                    evidence_archive_sha256=args.evidence_archive_sha256)
    atomic_json(args.output, result)
    print(f"operational readiness: {result['status']}")
    return 0 if result["status"] == "pass" else 2


if __name__ == "__main__":
    raise SystemExit(main())
