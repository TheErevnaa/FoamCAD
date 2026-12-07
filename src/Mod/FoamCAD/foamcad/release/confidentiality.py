# SPDX-License-Identifier: LGPL-2.1-or-later
"""Runtime-package confidentiality and secret/path disclosure audit."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable, Sequence

from .model import Decision, ReleaseDataError, digest_file, utc_ns


class ConfidentialityError(ReleaseDataError):
    """Confidentiality policy is invalid."""


AUTHORING_SUFFIXES = {".foamcad", ".fcstd", ".step", ".stp", ".iges", ".igs", ".brep"}
SENSITIVE_NAME_PATTERNS = (
    re.compile(r"(?:password|passwd|secret|token|apikey|api_key|private[_-]?key)", re.I),
    re.compile(r"(?:customer|client|confidential|nda)", re.I),
)
CONTENT_PATTERNS = (
    ("PRIVATE-KEY", re.compile(rb"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    ("CREDENTIAL-ASSIGNMENT", re.compile(rb"(?i)(?:password|api[_-]?key|secret|token)\s*[:=]\s*['\"]?[^\s'\"]{8,}")),
    ("WINDOWS-SOURCE-PATH", re.compile(rb"[A-Za-z]:\\(?:Users|home|src|source|workspaces?)\\[^\x00\r\n]{3,}")),
    ("UNC-PATH", re.compile(rb"\\\\[A-Za-z0-9_.-]+\\[^\x00\r\n]{3,}")),
)


@dataclass(frozen=True)
class ConfidentialityFinding:
    code: str
    severity: str
    path: str
    detail: str
    evidence_sha256: str

    @property
    def blocking(self) -> bool:
        return self.severity in {"high", "critical"}

    def to_dict(self) -> dict:
        return asdict(self) | {"blocking": self.blocking}


def audit(
    root: Path,
    *,
    package_kind: str,
    allowed_authoring: Iterable[str] = (),
    maximum_scan_bytes: int = 8 * 1024**2,
) -> dict:
    root = root.resolve()
    if package_kind not in {"runtime", "authoring"}:
        raise ConfidentialityError("package_kind must be runtime or authoring")
    allowed = {item.replace("\\", "/").casefold() for item in allowed_authoring}
    findings = []
    scanned = 0
    for path in sorted(item for item in root.rglob("*") if item.is_file()):
        relative = path.relative_to(root).as_posix()
        digest = digest_file(path)
        if package_kind == "runtime" and path.suffix.casefold() in AUTHORING_SUFFIXES and relative.casefold() not in allowed:
            findings.append(ConfidentialityFinding(
                "CONF-AUTHORING-IN-RUNTIME", "critical", relative,
                "authoring geometry/history is not permitted in a runtime package", digest,
            ))
        for pattern in SENSITIVE_NAME_PATTERNS:
            if pattern.search(path.name):
                findings.append(ConfidentialityFinding(
                    "CONF-SENSITIVE-NAME", "high", relative,
                    "filename suggests secret or customer-confidential material", digest,
                ))
                break
        size = min(path.stat().st_size, maximum_scan_bytes)
        if size <= 0:
            continue
        try:
            with path.open("rb") as stream:
                content = stream.read(size)
            scanned += len(content)
        except OSError:
            findings.append(ConfidentialityFinding(
                "CONF-UNREADABLE", "high", relative, "file could not be inspected", digest,
            ))
            continue
        for code, pattern in CONTENT_PATTERNS:
            if pattern.search(content):
                findings.append(ConfidentialityFinding(
                    code, "critical" if code == "PRIVATE-KEY" else "high", relative,
                    "sensitive content signature detected; matched bytes are deliberately not echoed",
                    digest,
                ))
    decision = Decision.FAIL if any(item.blocking for item in findings) else Decision.PASS
    return {
        "format": "foamcad.confidentiality-audit", "version": 1,
        "root": str(root), "package_kind": package_kind, "files_scanned": sum(1 for item in root.rglob("*") if item.is_file()),
        "bytes_scanned": scanned, "findings": [item.to_dict() for item in findings],
        "decision": decision.value, "formal_approval": "required-external",
        "created_ns": utc_ns(),
    }
