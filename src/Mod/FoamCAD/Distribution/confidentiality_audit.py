# SPDX-License-Identifier: LGPL-2.1-or-later
"""Audit runtime-package minimization and confidential authoring-data policy."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import time
from dataclasses import asdict, dataclass
from pathlib import Path

try:
    from release_protocol import atomic_json, digest_file, digest_value, load_json, summarize_failures
except ImportError:
    from .release_protocol import atomic_json, digest_file, digest_value, load_json, summarize_failures


SENSITIVE_SUFFIXES = frozenset({".fcstd", ".step", ".stp", ".iges", ".igs", ".brep", ".pem", ".key", ".pfx", ".p12"})
SENSITIVE_NAMES = re.compile(r"(?i)(?:customer|client|secret|confidential|credential|token|password|private[-_ ]?key)")
AUTHORING_MARKERS = re.compile(r"(?i)(?:sketch constraints|direct edit stack|feature history|authoring package|source document)")


@dataclass(frozen=True)
class Finding:
    rule: str
    severity: str
    path: str
    message: str
    evidence_sha256: str


def _sample_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        digest.update(stream.read(1024 * 1024))
    return digest.hexdigest()


def audit(root: str | Path, *, package_kind: str, allowlist: tuple[str, ...] = ()) -> dict:
    root = Path(root).resolve()
    if package_kind not in {"runtime", "authoring"}:
        raise ValueError("package_kind must be runtime or authoring")
    allow = {item.casefold() for item in allowlist}
    findings = []
    inventory = []
    aliases = set()
    for path in sorted(root.rglob("*"), key=lambda item: item.as_posix().casefold()):
        if path.is_symlink():
            relative = path.relative_to(root).as_posix()
            findings.append(Finding("CONF-LINK", "high", relative, "package contains symbolic link", ""))
            continue
        if not path.is_file():
            continue
        relative = path.relative_to(root).as_posix()
        alias = relative.casefold()
        if alias in aliases:
            findings.append(Finding("CONF-CASE", "high", relative, "case-colliding package path", ""))
            continue
        aliases.add(alias)
        size = path.stat().st_size
        digest = digest_file(path)
        inventory.append({"path": relative, "size": size, "sha256": digest})
        if alias in allow:
            continue
        if path.suffix.casefold() in SENSITIVE_SUFFIXES:
            severity = "critical" if path.suffix.casefold() in {".pem", ".key", ".pfx", ".p12"} else "high"
            findings.append(Finding("CONF-SUFFIX", severity, relative, "sensitive authoring/key suffix is not allowlisted", digest))
        if SENSITIVE_NAMES.search(relative):
            findings.append(Finding("CONF-NAME", "high", relative, "sensitive filename token is not allowlisted", digest))
        if size <= 8 * 1024 * 1024 and path.suffix.casefold() in {".json", ".yaml", ".yml", ".txt", ".xml", ".md"}:
            text = path.read_text("utf-8", errors="replace")
            if AUTHORING_MARKERS.search(text) and package_kind == "runtime":
                findings.append(Finding("CONF-AUTHORING", "high", relative, "runtime package exposes authoring-history marker", _sample_digest(path)))
            if re.search(
                r'''(?i)["']?(?:api[-_ ]?key|password|bearer token|client secret)["']?'''
                r'''\s*[:=]\s*["']?[^\s<>"']{8,}''',
                text,
            ):
                findings.append(Finding("CONF-SECRET", "critical", relative, "possible credential material; content suppressed", _sample_digest(path)))
    blocking = [item for item in findings if item.severity in {"critical", "high"}]
    result = {
        "format": "foamcad.confidentiality-audit", "version": 1,
        "created_ns": time.time_ns(), "root": str(root), "package_kind": package_kind,
        "inventory": inventory, "inventory_sha256": digest_value(inventory),
        "allowlist": sorted(allow), "findings": [asdict(item) for item in findings],
        "summary": {
            "files": len(inventory), "bytes": sum(item["size"] for item in inventory),
            "findings": len(findings), "blocking": len(blocking),
        },
        "status": "pass" if not blocking else "fail",
        "formal_confidentiality_approval": "required-external",
    }
    result["audit_sha256"] = digest_value({key: value for key, value in result.items() if key != "created_ns"})
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--package-kind", choices=("runtime", "authoring"), required=True)
    parser.add_argument("--allow", action="append", default=[])
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    result = audit(args.root, package_kind=args.package_kind, allowlist=tuple(args.allow))
    atomic_json(args.output, result)
    print(f"confidentiality audit: {result['status']} ({result['summary']['blocking']} blocking)")
    return 0 if result["status"] == "pass" else 2


if __name__ == "__main__":
    raise SystemExit(main())
