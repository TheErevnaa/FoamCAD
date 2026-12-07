# SPDX-License-Identifier: LGPL-2.1-or-later
"""Documentation completeness, link integrity, and truthful-scope audit."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Mapping, Sequence

from .model import Decision, digest_file, utc_ns


LINK = re.compile(r"\[[^\]]+\]\(([^)]+)\)")
UNQUALIFIED = (
    re.compile(r"\b100%\s+(?:complete|implemented|parity)\b", re.I),
    re.compile(r"\bfully\s+production[- ]ready\b", re.I),
    re.compile(r"\ball\s+gates?\s+(?:pass|closed)\b", re.I),
)


@dataclass(frozen=True)
class DocumentAudit:
    path: str
    sha256: str
    missing_terms: tuple[str, ...]
    broken_links: tuple[str, ...]
    unqualified_claims: tuple[str, ...]

    @property
    def passed(self) -> bool:
        return not (self.missing_terms or self.broken_links or self.unqualified_claims)

    def to_dict(self) -> dict:
        return asdict(self) | {"passed": self.passed}


def audit(root: Path, requirements: Mapping[str, Sequence[str]]) -> dict:
    root = root.resolve()
    documents = []
    missing_documents = []
    for relative, terms in sorted(requirements.items()):
        path = root / relative
        if not path.is_file():
            missing_documents.append(relative)
            continue
        text = path.read_text("utf-8", errors="replace")
        missing = tuple(term for term in terms if term.casefold() not in text.casefold())
        broken = []
        for target in LINK.findall(text):
            clean = target.split("#", 1)[0]
            if not clean or re.match(r"^[a-z]+://", clean, re.I):
                continue
            if not (path.parent / clean).resolve().exists():
                broken.append(target)
        claims = tuple(pattern.pattern for pattern in UNQUALIFIED if pattern.search(text))
        documents.append(DocumentAudit(
            relative, digest_file(path), missing, tuple(sorted(set(broken))), claims,
        ))
    failures = len(missing_documents) + sum(not item.passed for item in documents)
    return {
        "format": "foamcad.documentation-audit", "version": 1,
        "root": str(root), "documents": [item.to_dict() for item in documents],
        "missing_documents": missing_documents, "failure_count": failures,
        "decision": (Decision.PASS if failures == 0 else Decision.FAIL).value,
        "created_ns": utc_ns(),
    }


def hardened_requirements() -> dict[str, tuple[str, ...]]:
    return {
        "INSTALLATION.md": ("relocatable", "repair", "uninstall", "user data"),
        "MIGRATION_AND_ROLLBACK.md": ("backup", "schema", "rollback", "unsupported"),
        "RECOVERY.md": ("autosave", "quarantine", "restore", "forced termination"),
        "SECURITY_AND_CONFIDENTIALITY.md": ("worker", "plugin", "runtime package", "authoring package"),
        "SUPPORT_OPERATIONS.md": ("diagnostic", "rehearsal", "escalation", "provenance"),
        "CERTIFIED_SCOPE.md": ("V1", "research", "known limitation", "fallback"),
    }
