# SPDX-License-Identifier: LGPL-2.1-or-later
"""Aggregate release findings and enforce resolution/waiver governance."""

from __future__ import annotations

import argparse
import re
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

try:
    from release_protocol import atomic_json, digest_file, digest_value, load_json, summarize_failures
except ImportError:
    from .release_protocol import atomic_json, digest_file, digest_value, load_json, summarize_failures


SEVERITIES = {"critical": 4, "high": 3, "medium": 2, "low": 1, "informational": 0}
DISPOSITIONS = frozenset({"open", "resolved", "accepted-risk", "not-applicable"})


@dataclass(frozen=True)
class Finding:
    identifier: str
    source: str
    source_sha256: str
    severity: str
    category: str
    subject: str
    message: str
    disposition: str
    owner: str
    rationale: str
    expires_at: str
    evidence: tuple[str, ...]
    blocking: bool


def _source_findings(value: dict) -> list[dict]:
    raw = value.get("findings")
    if isinstance(raw, list):
        return [item for item in raw if isinstance(item, dict)]
    raw = value.get("failures")
    if isinstance(raw, list):
        return [
            {"rule": f"failure-{index}", "severity": "high", "category": "qualification", "subject": "", "message": str(message)}
            for index, message in enumerate(raw, 1)
        ]
    return []


def aggregate(evidence_paths: list[str | Path], dispositions_path: str | Path | None = None) -> dict:
    dispositions = {}
    if dispositions_path:
        disposition_value = load_json(dispositions_path, expected_format="foamcad.finding-dispositions")
        dispositions = {
            str(item.get("identifier", "")): item for item in disposition_value.get("dispositions", [])
            if isinstance(item, dict)
        }
    failures = []
    findings = []
    identifiers = set()
    for evidence_path in evidence_paths:
        path = Path(evidence_path).resolve()
        value = load_json(path)
        source_sha = digest_file(path)
        source = str(path)
        for index, raw in enumerate(_source_findings(value), 1):
            base = str(raw.get("identifier") or raw.get("rule") or f"finding-{index}")
            base = re.sub(r"[^A-Za-z0-9_.:-]+", "-", base).strip("-") or f"finding-{index}"
            identifier = f"{Path(path).stem}:{base}"
            if identifier in identifiers:
                failures.append(f"duplicate finding identifier: {identifier}")
                continue
            identifiers.add(identifier)
            severity = str(raw.get("severity", "high")).lower()
            if severity not in SEVERITIES:
                severity = "high"
                failures.append(f"finding has invalid severity: {identifier}")
            disposition = dispositions.get(identifier, {})
            state = str(disposition.get("disposition", "open"))
            if state not in DISPOSITIONS:
                failures.append(f"finding has invalid disposition: {identifier}")
                state = "open"
            owner = str(disposition.get("owner", "")).strip()
            rationale = str(disposition.get("rationale", "")).strip()
            expires_at = str(disposition.get("expires_at", "")).strip()
            evidence = tuple(str(item) for item in disposition.get("evidence", ()))
            blocking = severity in {"critical", "high"} and state not in {"resolved", "not-applicable"}
            if state == "accepted-risk":
                if not owner or len(rationale) < 20 or not expires_at:
                    failures.append(f"accepted-risk finding lacks owner/rationale/expiry: {identifier}")
                else:
                    try:
                        expiry = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
                        if expiry.tzinfo is None or expiry.astimezone(timezone.utc) <= datetime.now(timezone.utc):
                            failures.append(f"accepted-risk finding is expired: {identifier}")
                            blocking = True
                    except ValueError:
                        failures.append(f"accepted-risk finding has invalid expiry: {identifier}")
                        blocking = True
            if state == "resolved" and not evidence:
                failures.append(f"resolved finding has no closure evidence: {identifier}")
                blocking = True
            findings.append(Finding(
                identifier, source, source_sha, severity,
                str(raw.get("category", "general")), str(raw.get("subject", "")),
                str(raw.get("message", "")), state, owner, rationale, expires_at,
                evidence, blocking,
            ))
    findings.sort(key=lambda item: (-SEVERITIES[item.severity], item.identifier.casefold()))
    blocking = [item for item in findings if item.blocking]
    result = {
        "format": "foamcad.finding-registry", "version": 1,
        "created_ns": time.time_ns(), "sources": [str(Path(path).resolve()) for path in evidence_paths],
        "dispositions": str(Path(dispositions_path).resolve()) if dispositions_path else "",
        "findings": [asdict(item) for item in findings],
        "summary": {
            "total": len(findings), "blocking": len(blocking),
            "critical": sum(item.severity == "critical" for item in findings),
            "high": sum(item.severity == "high" for item in findings),
            "open": sum(item.disposition == "open" for item in findings),
            "resolved": sum(item.disposition == "resolved" for item in findings),
            "accepted_risk": sum(item.disposition == "accepted-risk" for item in findings),
        },
        "governance_failures": summarize_failures(failures),
        "status": "pass" if not blocking and not failures else "fail",
    }
    result["registry_sha256"] = digest_value({key: value for key, value in result.items() if key != "created_ns"})
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, action="append", default=[])
    parser.add_argument("--dispositions", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    result = aggregate(args.evidence, args.dispositions)
    atomic_json(args.output, result)
    print(f"finding registry: {result['status']} ({result['summary']['blocking']} blocking)")
    return 0 if result["status"] == "pass" else 2


if __name__ == "__main__":
    raise SystemExit(main())
