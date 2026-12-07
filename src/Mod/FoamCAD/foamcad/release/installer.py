# SPDX-License-Identifier: LGPL-2.1-or-later
"""NSIS structural safety and moved-path distribution qualification."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable, Sequence

from .model import Decision, ReleaseDataError, digest_file, utc_ns


class InstallerError(ReleaseDataError):
    """Installer source violates release policy."""


FORBIDDEN_PATTERNS = (
    (re.compile(r"RMDir\s+/r\s+\$APPDATA\b", re.I), "recursive deletion of broad APPDATA"),
    (re.compile(r"Delete\s+\$PROFILE\b", re.I), "deletion of user profile"),
    (re.compile(r"Exec(?:Wait)?\s+['\"]\s*(?:cmd|powershell)(?:\.exe)?\b", re.I), "unbounded shell execution"),
    (re.compile(r"SetOutPath\s+['\"]?[A-Z]:\\", re.I), "hard-coded drive output path"),
)

# BUG-900: a fixed admin level or MultiUser.nsh, which picks user or admin
# from the install scope the user chooses.
EXECUTION_LEVEL_MARKERS = ("RequestExecutionLevel admin", "!include \"MultiUser.nsh\"")

# BUG-900: the shipped MultiUser installer is per-user (UX-8 / BUG-761): Standard level, so the exe asks for
# asInvoker (BUG-1203), and SHCTX resolves to HKCU. An elevating level, a machine hive or all-users shell
# folders contradict that and fail the audit of a MultiUser script.
PER_USER_VIOLATIONS = (
    (re.compile(r"(?im)^\s*!define\s+MULTIUSER_EXECUTIONLEVEL\s+(?!Standard\b)\w+"),
     "MultiUser level elevates; the per-user installer uses Standard"),
    (re.compile(r"(?im)^\s*(?:WriteReg\w+|DeleteReg\w+|ReadReg\w+)\s+HKLM\b"), "per-user installer uses HKLM"),
    (re.compile(r"(?im)^\s*SetShellVarContext\s+all\b"), "per-user installer uses all-users shell folders"),
)

REQUIRED_MARKERS = (
    "InstallDir",
    "SetRegView 64",
    "WriteUninstaller",
    "MUI_PAGE_LICENSE",
    "MUI_PAGE_DIRECTORY",
    "Section \"Uninstall\"",
)


@dataclass(frozen=True)
class InstallerFinding:
    code: str
    line: int
    detail: str
    blocking: bool = True

    def to_dict(self) -> dict:
        return asdict(self)


def audit_nsis(path: Path) -> dict:
    text = path.read_text("utf-8", errors="replace")
    findings = []
    for pattern, detail in FORBIDDEN_PATTERNS:
        for match in pattern.finditer(text):
            findings.append(InstallerFinding("NSIS-FORBIDDEN", text.count("\n", 0, match.start()) + 1, detail))
    for marker in REQUIRED_MARKERS:
        if marker.casefold() not in text.casefold():
            findings.append(InstallerFinding("NSIS-REQUIRED", 0, f"required marker missing: {marker}"))
    if not any(marker.casefold() in text.casefold() for marker in EXECUTION_LEVEL_MARKERS):
        findings.append(InstallerFinding(
            "NSIS-REQUIRED", 0, "no execution level: need RequestExecutionLevel admin or MultiUser.nsh"))
    if EXECUTION_LEVEL_MARKERS[1].casefold() in text.casefold():
        for pattern, detail in PER_USER_VIOLATIONS:
            for match in pattern.finditer(text):
                findings.append(InstallerFinding("NSIS-PER-USER", text.count("\n", 0, match.start()) + 1, detail))
    if "$INSTDIR" not in text:
        findings.append(InstallerFinding("NSIS-RELOCATABLE", 0, "installer never uses selected installation directory"))
    if "PURGE-FOAMCAD-USER-DATA" in text:
        findings.append(InstallerFinding("NSIS-PURGE", 0, "shipping uninstall script embeds destructive purge token"))
    return {
        "format": "foamcad.installer-audit", "version": 1,
        "source": str(path), "source_sha256": digest_file(path),
        "findings": [item.to_dict() for item in findings],
        "decision": (Decision.FAIL if findings else Decision.PASS).value,
        "created_ns": utc_ns(),
    }


@dataclass(frozen=True)
class RelocationObservation:
    original_root: str
    moved_root: str
    launch_exit_code: int
    checks_passed: int
    checks_total: int
    absolute_source_references: tuple[str, ...]
    artifact_sha256: str

    @property
    def passed(self) -> bool:
        return (
            self.original_root != self.moved_root and self.launch_exit_code == 0
            and self.checks_total > 0 and self.checks_passed == self.checks_total
            and not self.absolute_source_references and len(self.artifact_sha256) == 64
        )

    def to_dict(self) -> dict:
        return asdict(self) | {"passed": self.passed}


def evaluate_relocation(observations: Sequence[RelocationObservation]) -> dict:
    failures = []
    for index, item in enumerate(observations, 1):
        if not item.passed:
            failures.append(f"observation {index} failed moved-path policy")
    return {
        "format": "foamcad.relocation", "version": 1,
        "observations": [item.to_dict() for item in observations],
        "failures": failures,
        "decision": (Decision.PASS if observations and not failures else Decision.INCOMPLETE).value,
        "created_ns": utc_ns(),
    }
