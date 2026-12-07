# SPDX-License-Identifier: LGPL-2.1-or-later
"""Third-party notices and corresponding-source completeness."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Mapping, Sequence

from .model import Decision, ReleaseDataError, digest_file, digest_value, relative_path, utc_ns, unique


class NoticeError(ReleaseDataError):
    """Notice or corresponding-source material is invalid."""


COPYLEFT = {"GPL-2.0-only", "GPL-2.0-or-later", "GPL-3.0-only", "GPL-3.0-or-later", "LGPL-2.1-only", "LGPL-2.1-or-later", "LGPL-3.0-only", "LGPL-3.0-or-later", "AGPL-3.0-only", "AGPL-3.0-or-later"}
SPDX = re.compile(r"^[A-Za-z0-9-.+]+(?: WITH [A-Za-z0-9-.+]+)?$")


@dataclass(frozen=True)
class NoticeComponent:
    component_id: str
    name: str
    version: str
    license_expression: str
    copyright_text: str
    license_path: str
    notice_path: str = ""
    source_path: str = ""
    source_offer_path: str = ""

    def __post_init__(self) -> None:
        if not self.component_id.strip() or not self.name.strip() or not self.version.strip():
            raise NoticeError("component identity, name, and version are required")
        if not SPDX.fullmatch(self.license_expression):
            raise NoticeError(f"invalid SPDX license expression: {self.license_expression}")
        if not self.copyright_text.strip():
            raise NoticeError("component copyright text is required")
        object.__setattr__(self, "license_path", relative_path(self.license_path))
        for field in ("notice_path", "source_path", "source_offer_path"):
            value = getattr(self, field)
            if value:
                object.__setattr__(self, field, relative_path(value))

    @property
    def copyleft(self) -> bool:
        tokens = set(re.findall(r"[A-Za-z0-9-.+]+", self.license_expression))
        return bool(tokens & COPYLEFT)


def audit(root: Path, components: Sequence[NoticeComponent]) -> dict:
    root = root.resolve()
    unique((item.component_id for item in components), what="notice components")
    findings = []
    files = []
    for component in sorted(components, key=lambda item: item.component_id):
        for kind, relative, required in (
            ("license", component.license_path, True),
            ("notice", component.notice_path, bool(component.notice_path)),
            ("source", component.source_path, False),
            ("source-offer", component.source_offer_path, False),
        ):
            if not relative:
                continue
            path = root / relative
            if not path.is_file():
                findings.append({
                    "code": "NOTICE-MISSING-FILE",
                    "severity": "high",
                    "component_id": component.component_id,
                    "detail": f"missing {kind}: {relative}",
                })
            else:
                files.append({
                    "component_id": component.component_id,
                    "kind": kind,
                    "path": relative,
                    "sha256": digest_file(path),
                    "size": path.stat().st_size,
                })
        if component.copyleft and not (component.source_path or component.source_offer_path):
            findings.append({
                "code": "NOTICE-MISSING-SOURCE",
                "severity": "critical",
                "component_id": component.component_id,
                "detail": "copyleft component has neither corresponding source nor written offer",
            })
    body = {
        "format": "foamcad.notices-audit",
        "version": 1,
        "components": [asdict(item) | {"copyleft": item.copyleft} for item in components],
        "files": files,
        "findings": findings,
        "decision": (Decision.PASS if components and not findings else Decision.FAIL).value,
        "created_ns": utc_ns(),
    }
    return body | {"audit_sha256": digest_value(body)}


def render_notices(components: Sequence[NoticeComponent]) -> str:
    unique((item.component_id for item in components), what="notice components")
    lines = [
        "FoamCAD Third-Party Notices",
        "===========================",
        "",
        "This file is generated from the reviewed component catalog.",
        "See the referenced license files for complete terms.",
        "",
    ]
    for component in sorted(components, key=lambda item: (item.name.casefold(), item.version)):
        lines.extend([
            f"{component.name} {component.version}",
            "-" * len(f"{component.name} {component.version}"),
            f"Component ID: {component.component_id}",
            f"License: {component.license_expression}",
            f"License file: {component.license_path}",
            f"Copyright: {component.copyright_text.strip()}",
        ])
        if component.notice_path:
            lines.append(f"Upstream notice: {component.notice_path}")
        if component.source_path:
            lines.append(f"Corresponding source: {component.source_path}")
        if component.source_offer_path:
            lines.append(f"Written source offer: {component.source_offer_path}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"
