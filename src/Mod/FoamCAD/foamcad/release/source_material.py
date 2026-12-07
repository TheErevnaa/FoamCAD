# SPDX-License-Identifier: LGPL-2.1-or-later
"""Corresponding-source inventory and deterministic archive qualification."""

from __future__ import annotations

import zipfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Sequence

from .model import Decision, ReleaseDataError, digest_file, digest_value, relative_path, sha256_text, utc_ns, unique


class SourceMaterialError(ReleaseDataError):
    """Corresponding-source material is missing, unsafe, or mismatched."""


@dataclass(frozen=True)
class SourceComponent:
    component_id: str
    version: str
    license_expression: str
    source_archive: str
    source_sha256: str
    build_instructions: str
    patch_series: str = ""
    written_offer: str = ""

    def __post_init__(self) -> None:
        if not self.component_id.strip() or not self.version.strip() or not self.license_expression.strip():
            raise SourceMaterialError("source component identity, version, and license are required")
        object.__setattr__(self, "source_archive", relative_path(self.source_archive, field_name="source archive"))
        object.__setattr__(self, "source_sha256", sha256_text(self.source_sha256, field_name="source archive sha256"))
        object.__setattr__(self, "build_instructions", relative_path(self.build_instructions, field_name="build instructions"))
        for field in ("patch_series", "written_offer"):
            value = getattr(self, field)
            if value:
                object.__setattr__(self, field, relative_path(value, field_name=field))


def _zip_findings(path: Path, *, maximum_files: int, maximum_expanded_bytes: int) -> list[str]:
    findings = []
    try:
        with zipfile.ZipFile(path, "r") as archive:
            members = archive.infolist()
            if len(members) > maximum_files:
                findings.append(f"source archive exceeds {maximum_files} members")
            expanded = 0
            folded = set()
            for member in members:
                try:
                    relative = relative_path(member.filename.rstrip("/"), field_name="source member")
                except ReleaseDataError:
                    findings.append(f"unsafe source archive member: {member.filename}")
                    continue
                if relative.casefold() in folded:
                    findings.append(f"case-folded source member collision: {relative}")
                folded.add(relative.casefold())
                expanded += member.file_size
                if member.compress_size and member.file_size / member.compress_size > 10_000:
                    findings.append(f"extreme compression ratio: {relative}")
            if expanded > maximum_expanded_bytes:
                findings.append(f"source archive expands beyond {maximum_expanded_bytes} bytes")
            bad_crc = archive.testzip()
            if bad_crc:
                findings.append(f"source archive CRC failure: {bad_crc}")
    except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
        findings.append(f"source archive unreadable: {exc}")
    return findings


def audit(
    root: Path,
    components: Sequence[SourceComponent],
    *,
    maximum_files: int = 500_000,
    maximum_expanded_bytes: int = 64 * 1024**3,
) -> dict:
    root = root.resolve()
    unique((item.component_id for item in components), what="source components")
    results = []
    all_findings = []
    for component in sorted(components, key=lambda item: item.component_id):
        findings = []
        source = root / component.source_archive
        instructions = root / component.build_instructions
        if not source.is_file():
            findings.append("source archive is missing")
        else:
            if digest_file(source) != component.source_sha256:
                findings.append("source archive digest mismatch")
            if source.suffix.casefold() == ".zip":
                findings.extend(_zip_findings(source, maximum_files=maximum_files, maximum_expanded_bytes=maximum_expanded_bytes))
        if not instructions.is_file() or instructions.stat().st_size == 0:
            findings.append("build instructions are missing or empty")
        for label, relative in (("patch series", component.patch_series), ("written offer", component.written_offer)):
            if relative and not (root / relative).is_file():
                findings.append(f"{label} is missing")
        all_findings.extend(f"{component.component_id}: {item}" for item in findings)
        results.append({
            "component": asdict(component),
            "archive_size": source.stat().st_size if source.is_file() else 0,
            "findings": findings,
            "decision": (Decision.PASS if not findings else Decision.FAIL).value,
        })
    body = {
        "format": "foamcad.source-material-audit",
        "version": 1,
        "components": results,
        "findings": all_findings,
        "decision": (Decision.PASS if components and not all_findings else Decision.FAIL).value,
        "created_ns": utc_ns(),
    }
    return body | {"audit_sha256": digest_value(body)}


def compare_to_sbom(components: Sequence[SourceComponent], sbom_component_ids: Sequence[str]) -> tuple[str, ...]:
    source_ids = {item.component_id for item in components}
    sbom_ids = set(sbom_component_ids)
    findings = [f"SBOM component lacks source disposition: {item}" for item in sorted(sbom_ids - source_ids)]
    findings.extend(f"source component absent from SBOM: {item}" for item in sorted(source_ids - sbom_ids))
    return tuple(findings)
