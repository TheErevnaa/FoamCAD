# SPDX-License-Identifier: LGPL-2.1-or-later
"""Native/runtime SBOM inventory and corresponding-source qualification."""

from __future__ import annotations

import fnmatch
import json
import mimetypes
import os
import re
import stat
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable, Mapping, Sequence

from .model import Decision, ReleaseDataError, digest_file, digest_value, relative_path, utc_ns


class SupplyChainError(ReleaseDataError):
    """Supply-chain policy or staged artifact is invalid."""


NATIVE_SUFFIXES = {".dll", ".exe", ".pyd", ".so", ".dylib", ".a", ".lib"}
SCRIPT_SUFFIXES = {".py", ".pyw", ".bat", ".cmd", ".ps1", ".sh"}
ARCHIVE_SUFFIXES = {".zip", ".7z", ".gz", ".xz", ".bz2", ".whl"}
LICENSE_NAMES = {"license", "license.txt", "copying", "copying.lib", "notice", "notices.txt"}


@dataclass(frozen=True)
class FileInventory:
    path: str
    sha256: str
    size: int
    kind: str
    executable: bool
    component: str

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class Component:
    name: str
    version: str
    license: str
    supplier: str
    homepage: str
    source: str
    files: tuple[str, ...]
    notices: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class SupplyFinding:
    code: str
    severity: str
    subject: str
    detail: str

    @property
    def blocking(self) -> bool:
        return self.severity in {"high", "critical"}

    def to_dict(self) -> dict:
        return asdict(self) | {"blocking": self.blocking}


@dataclass(frozen=True)
class SbomReport:
    stage: str
    files: tuple[FileInventory, ...]
    components: tuple[Component, ...]
    findings: tuple[SupplyFinding, ...]
    created_ns: int

    @property
    def decision(self) -> Decision:
        return Decision.FAIL if any(item.blocking for item in self.findings) else Decision.PASS

    def to_dict(self) -> dict:
        body = {
            "format": "foamcad.sbom", "version": 1,
            "stage": self.stage, "created_ns": self.created_ns,
            "files": [item.to_dict() for item in self.files],
            "components": [item.to_dict() for item in self.components],
            "findings": [item.to_dict() for item in self.findings],
            "decision": self.decision.value,
        }
        return body | {"inventory_sha256": digest_value(body["files"])}


def classify(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in NATIVE_SUFFIXES:
        return "native"
    if suffix in SCRIPT_SUFFIXES:
        return "script"
    if suffix in ARCHIVE_SUFFIXES:
        return "archive"
    if path.name.casefold() in LICENSE_NAMES:
        return "license"
    mime = mimetypes.guess_type(path.name)[0] or ""
    if mime.startswith("text/") or suffix in {".json", ".xml", ".csv", ".md", ".txt"}:
        return "data"
    return "asset"


def inventory(stage: Path, ownership: Sequence[tuple[str, str]]) -> tuple[FileInventory, ...]:
    stage = stage.resolve()
    if not stage.is_dir():
        raise SupplyChainError(f"stage is not a directory: {stage}")
    result = []
    seen_casefolded = set()
    for path in sorted(item for item in stage.rglob("*") if item.is_file()):
        relative = path.relative_to(stage).as_posix()
        folded = relative.casefold()
        if folded in seen_casefolded:
            raise SupplyChainError(f"case-folded duplicate path: {relative}")
        seen_casefolded.add(folded)
        owners = [name for pattern, name in ownership if fnmatch.fnmatch(relative, pattern)]
        component = owners[-1] if owners else "unowned"
        mode = path.stat().st_mode
        result.append(FileInventory(
            path=relative_path(relative), sha256=digest_file(path), size=path.stat().st_size,
            kind=classify(path), executable=bool(mode & stat.S_IXUSR) or path.suffix.lower() in {".exe", ".bat", ".cmd"},
            component=component,
        ))
    return tuple(result)


def load_components(path: Path) -> tuple[Component, ...]:
    try:
        value = json.loads(path.read_text("utf-8"))
        raw = value["components"]
        components = tuple(Component(
            name=str(item["name"]), version=str(item["version"]),
            license=str(item["license"]), supplier=str(item["supplier"]),
            homepage=str(item.get("homepage", "")), source=str(item.get("source", "")),
            files=tuple(str(value) for value in item.get("files", ())),
            notices=tuple(str(value) for value in item.get("notices", ())),
        ) for item in raw)
    except (OSError, UnicodeError, json.JSONDecodeError, KeyError, TypeError) as exc:
        raise SupplyChainError(f"invalid component catalog: {exc}") from exc
    names = [item.name.casefold() for item in components]
    if len(names) != len(set(names)):
        raise SupplyChainError("component catalog contains duplicate names")
    return components


def audit(
    stage: Path,
    components: Sequence[Component],
    *,
    forbidden_licenses: Iterable[str] = (),
) -> SbomReport:
    ownership = [(pattern, item.name) for item in components for pattern in item.files]
    files = inventory(stage, ownership)
    findings = []
    forbidden = {item.casefold() for item in forbidden_licenses}
    known = {item.name for item in components}
    for item in files:
        if item.component == "unowned":
            severity = "high" if item.kind in {"native", "script", "archive"} else "medium"
            findings.append(SupplyFinding(
                "SBOM-UNOWNED", severity, item.path,
                "staged file is not assigned to a reviewed component",
            ))
    for component in components:
        matched = [item for item in files if item.component == component.name]
        if not matched:
            findings.append(SupplyFinding(
                "SBOM-COMPONENT-EMPTY", "medium", component.name,
                "catalog component matches no staged files",
            ))
        if not component.version.strip() or component.version.casefold() in {"unknown", "latest"}:
            findings.append(SupplyFinding(
                "SBOM-VERSION", "high", component.name, "component version is not pinned",
            ))
        if component.license.casefold() in forbidden:
            findings.append(SupplyFinding(
                "SBOM-LICENSE-FORBIDDEN", "critical", component.name,
                f"license {component.license} is forbidden by release policy",
            ))
        if not component.license.strip() or component.license.casefold() in {"unknown", "proprietary?"}:
            findings.append(SupplyFinding(
                "SBOM-LICENSE-UNKNOWN", "high", component.name,
                "component license has not been identified",
            ))
        for notice in component.notices:
            if not (stage / notice).is_file():
                findings.append(SupplyFinding(
                    "SBOM-NOTICE-MISSING", "high", component.name,
                    f"declared notice is absent: {notice}",
                ))
        if component.license.upper().startswith(("GPL", "LGPL", "MPL")) and not component.source:
            findings.append(SupplyFinding(
                "SBOM-SOURCE-MISSING", "high", component.name,
                "copyleft component lacks corresponding-source instructions",
            ))
    return SbomReport(
        stage=str(stage.resolve()), files=files, components=tuple(components),
        findings=tuple(sorted(findings, key=lambda item: (item.severity, item.code, item.subject))),
        created_ns=utc_ns(),
    )


def cyclonedx(report: SbomReport) -> dict:
    return {
        "bomFormat": "CycloneDX", "specVersion": "1.5", "version": 1,
        "serialNumber": f"urn:uuid:{digest_value(report.to_dict())[:32]}",
        "metadata": {"timestamp_ns": report.created_ns, "component": {"name": "FoamCAD", "type": "application"}},
        "components": [
            {
                "type": "library", "name": item.name, "version": item.version,
                "supplier": {"name": item.supplier},
                "licenses": [{"license": {"id": item.license}}],
                "externalReferences": ([{"type": "website", "url": item.homepage}] if item.homepage else []),
                "properties": [
                    {"name": "foamcad:source", "value": item.source},
                    {"name": "foamcad:files", "value": str(len([f for f in report.files if f.component == item.name]))},
                ],
            }
            for item in report.components
        ],
    }
