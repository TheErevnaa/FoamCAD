# SPDX-License-Identifier: LGPL-2.1-or-later
"""Static source and staged-bundle security audit with explicit policy waivers."""

from __future__ import annotations

import ast
import fnmatch
import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable, Mapping, Sequence

from .model import Decision, ReleaseDataError, digest_file, utc_ns


class SecurityAuditError(ReleaseDataError):
    """Security policy is malformed."""


SEVERITY = {"info": 0, "low": 1, "medium": 2, "high": 3, "critical": 4}
SENSITIVE_IMPORTS = {
    "subprocess": ("high", "process execution"),
    "socket": ("high", "network access"),
    "requests": ("high", "network access"),
    "urllib": ("high", "network access"),
    "pickle": ("critical", "unsafe deserialization"),
    "marshal": ("high", "code/data deserialization"),
    "ctypes": ("high", "native memory/process access"),
}
SENSITIVE_CALLS = {
    "eval": ("critical", "arbitrary expression evaluation"),
    "exec": ("critical", "arbitrary code execution"),
    "compile": ("high", "dynamic code compilation"),
    "__import__": ("high", "dynamic imports"),
}
SECRET_PATTERNS = (
    ("SECRET-PRIVATE-KEY", re.compile(rb"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    ("SECRET-TOKEN", re.compile(rb"(?i)(?:api[_-]?key|token|password|secret)\s*[:=]\s*['\"]?[^\s'\"]{12,}")),
)


@dataclass(frozen=True)
class Waiver:
    rule: str
    subject: str
    authority: str
    justification: str
    expires_ns: int


@dataclass(frozen=True)
class SecurityFinding:
    rule: str
    severity: str
    subject: str
    line: int
    detail: str
    waiver: str = ""

    @property
    def blocking(self) -> bool:
        return SEVERITY[self.severity] >= SEVERITY["high"] and not self.waiver

    def to_dict(self) -> dict:
        return asdict(self) | {"blocking": self.blocking}


@dataclass(frozen=True)
class AuditPolicy:
    fail_severity: str = "high"
    source_exclusions: tuple[str, ...] = ()
    allowed_imports: tuple[tuple[str, str], ...] = ()
    allowed_calls: tuple[tuple[str, str], ...] = ()
    waivers: tuple[Waiver, ...] = ()

    def __post_init__(self) -> None:
        if self.fail_severity not in SEVERITY:
            raise SecurityAuditError("invalid fail severity")
        for waiver in self.waivers:
            if not waiver.authority or not waiver.justification or waiver.expires_ns <= 0:
                raise SecurityAuditError("waiver needs authority, justification, and expiry")

    @classmethod
    def from_json(cls, path: Path) -> "AuditPolicy":
        value = json.loads(path.read_text("utf-8"))
        return cls(
            fail_severity=value.get("fail_severity", "high"),
            source_exclusions=tuple(value.get("source_exclusions", ())),
            allowed_imports=tuple((item["subject"], item["module"]) for item in value.get("allowed_imports", ())),
            allowed_calls=tuple((item["subject"], item["call"]) for item in value.get("allowed_calls", ())),
            waivers=tuple(Waiver(**item) for item in value.get("waivers", ())),
        )


def _waiver(policy: AuditPolicy, rule: str, subject: str, now_ns: int) -> str:
    matches = [
        item for item in policy.waivers
        if item.rule == rule and fnmatch.fnmatch(subject, item.subject) and item.expires_ns >= now_ns
    ]
    return matches[0].authority if len(matches) == 1 else ""


def audit_source(root: Path, policy: AuditPolicy, *, now_ns: int | None = None) -> tuple[SecurityFinding, ...]:
    now_ns = now_ns or utc_ns()
    findings = []
    allowed_imports = set(policy.allowed_imports)
    allowed_calls = set(policy.allowed_calls)
    for path in sorted(root.rglob("*.py")):
        relative = path.relative_to(root).as_posix()
        if any(fnmatch.fnmatch(relative, pattern) for pattern in policy.source_exclusions):
            continue
        try:
            tree = ast.parse(path.read_text("utf-8"), filename=relative)
        except (OSError, UnicodeError, SyntaxError) as exc:
            findings.append(SecurityFinding("SOURCE-PARSE", "high", relative, 0, str(exc)))
            continue
        for node in ast.walk(tree):
            modules = []
            if isinstance(node, ast.Import):
                modules = [item.name.split(".")[0] for item in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                modules = [node.module.split(".")[0]]
            for module in modules:
                if module in SENSITIVE_IMPORTS and (relative, module) not in allowed_imports:
                    severity, detail = SENSITIVE_IMPORTS[module]
                    rule = f"SOURCE-IMPORT-{module.upper()}"
                    findings.append(SecurityFinding(
                        rule, severity, relative, getattr(node, "lineno", 0), detail,
                        _waiver(policy, rule, relative, now_ns),
                    ))
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                name = node.func.id
                if name in SENSITIVE_CALLS and (relative, name) not in allowed_calls:
                    severity, detail = SENSITIVE_CALLS[name]
                    rule = f"SOURCE-CALL-{name.upper()}"
                    findings.append(SecurityFinding(
                        rule, severity, relative, node.lineno, detail,
                        _waiver(policy, rule, relative, now_ns),
                    ))
    return tuple(findings)


def audit_bundle(root: Path, policy: AuditPolicy, *, maximum_bytes: int = 8 * 1024**2) -> tuple[SecurityFinding, ...]:
    findings = []
    for path in sorted(item for item in root.rglob("*") if item.is_file()):
        relative = path.relative_to(root).as_posix()
        try:
            content = path.read_bytes()[:maximum_bytes]
        except OSError as exc:
            findings.append(SecurityFinding("BUNDLE-UNREADABLE", "high", relative, 0, str(exc)))
            continue
        for rule, pattern in SECRET_PATTERNS:
            if pattern.search(content):
                findings.append(SecurityFinding(
                    rule, "critical", relative, 0,
                    "secret signature detected; matched bytes are not included",
                    _waiver(policy, rule, relative, utc_ns()),
                ))
    return tuple(findings)


def report(source: Path, policy: AuditPolicy, *, stage: Path | None = None) -> dict:
    findings = [*audit_source(source, policy)]
    if stage is not None:
        findings.extend(audit_bundle(stage, policy))
    threshold = SEVERITY[policy.fail_severity]
    blockers = [item for item in findings if not item.waiver and SEVERITY[item.severity] >= threshold]
    return {
        "format": "foamcad.security-audit", "version": 1,
        "source": str(source.resolve()), "stage": str(stage.resolve()) if stage else None,
        "findings": [item.to_dict() for item in findings],
        "blocking_findings": len(blockers),
        "decision": (Decision.PASS if not blockers else Decision.FAIL).value,
        "formal_approval": "required-external", "created_ns": utc_ns(),
    }
