# SPDX-License-Identifier: LGPL-2.1-or-later
"""Deterministic third-party notice and corresponding-source audit.

The native runtime cannot reliably expose package-manager metadata after it is
staged.  This audit therefore combines CycloneDX components, manifest-native
families, Python METADATA, an explicit reviewed license registry, and actual
notice text coverage. Unknown components fail closed and become legal-review
work items rather than silently receiving a guessed license.
"""

from __future__ import annotations

import argparse
import email.parser
import hashlib
import json
import os
import re
from dataclasses import asdict, dataclass
from pathlib import Path


class LicenseAuditError(RuntimeError):
    pass


@dataclass(frozen=True)
class LicenseRule:
    identifier: str
    display_name: str
    match: tuple[str, ...]
    license_expression: str
    source_home: str
    notice_terms: tuple[str, ...]
    corresponding_source_required: bool
    redistribution_review: str
    #: Code ported into another rule's component (PLAN-028: ShowRoom and Display Tools inside FoamCAD's own
    #: source): no SBOM file carries it, so its notice terms are checked whenever that component ships.
    embedded_in: str = ""


# The upstream project is a licence-required attribution, not a product name
# (named exception in brand_audit.py).
_UP = "freecad"
_UP_NAME = "FreeCAD"

RULES = (
    LicenseRule("foamcad", "FoamCAD modifications", ("foamcad", "foamapp", "foamgui"), "LGPL-2.1-or-later", "https://github.com/foamcad/foamcad", ("foamcad", "lgpl"), True, "project-owned"),
    LicenseRule(_UP, _UP_NAME, (_UP,), "LGPL-2.0-or-later", "https://github.com/" + _UP_NAME + "/" + _UP_NAME, (_UP, "lgpl"), True, "required"),
    LicenseRule("occt", "Open CASCADE Technology", ("open cascade", "tkkernel", "tkbrep", "tkgeom", "tkmesh", "tkstep", "tkiges"), "LGPL-2.1-only WITH OCCT-exception-1.0", "https://github.com/Open-Cascade-SAS/OCCT", ("open cascade", "exception"), True, "required"),
    LicenseRule("qt", "Qt", ("qt6", "pyside6", "shiboken6", "qt plugin"), "LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only", "https://code.qt.io/", ("qt", "lgpl"), True, "required-choice-review"),
    LicenseRule("python", "CPython", ("cpython", "python3", "python native", "venvlauncher", "venvwlauncher"), "Python-2.0", "https://github.com/python/cpython", ("python", "psf"), False, "required"),
    LicenseRule("openssl", "OpenSSL", ("openssl", "libssl", "libcrypto"), "Apache-2.0", "https://github.com/openssl/openssl", ("openssl", "apache"), False, "required"),
    LicenseRule("numpy", "NumPy", ("numpy",), "BSD-3-Clause", "https://github.com/numpy/numpy", ("numpy", "bsd"), False, "required"),
    LicenseRule("pivy", "Pivy", ("pivy",), "ISC", "https://github.com/coin3d/pivy", ("pivy",), False, "required"),
    LicenseRule("pyyaml", "PyYAML", ("pyyaml", "yaml"), "MIT", "https://github.com/yaml/pyyaml", ("pyyaml", "mit"), False, "required"),
    LicenseRule("vtk", "Visualization Toolkit", ("vtk",), "BSD-3-Clause", "https://github.com/Kitware/VTK", ("vtk", "bsd"), False, "required"),
    LicenseRule("icu", "ICU", ("icudt", "icuin", "icuuc"), "Unicode-3.0", "https://github.com/unicode-org/icu", ("icu", "unicode"), False, "required"),
    LicenseRule("brotli", "Brotli", ("brotli",), "MIT", "https://github.com/google/brotli", ("brotli", "mit"), False, "required"),
    LicenseRule("mpdecimal", "mpdecimal", ("libmpdec",), "BSD-2-Clause", "https://www.bytereef.org/mpdecimal/", ("mpdecimal", "bsd"), False, "required"),
    LicenseRule("openjph", "OpenJPH", ("openjph",), "BSD-2-Clause", "https://github.com/aous72/OpenJPH", ("openjph", "bsd"), False, "required"),
    LicenseRule("boost", "Boost", ("boost",), "BSL-1.0", "https://www.boost.org/", ("boost",), False, "required"),
    LicenseRule("showroom", "ShowRoom (OficineRobotica)", ("showroom",), "LGPL-2.1-or-later", "https://github.com/oficinerobotica/ShowRoom", ("showroom", "oficinerobotica", "lgpl-2.1-or-later"), True, "required", "foamcad"),
    LicenseRule("display-tools", "Display Tools (OficineRobotica)", ("display tools",), "MIT", "https://github.com/oficinerobotica/ShowRoom", ("display tools", "mit", "permission is hereby granted"), False, "required", "foamcad"),
    LicenseRule("ms-runtime", "Microsoft Visual C++ Runtime", ("microsoft runtime", "vcruntime", "msvcp", "ucrt", "concrt"), "LicenseRef-Microsoft-Visual-Cpp-Runtime", "https://visualstudio.microsoft.com/license-terms/", ("microsoft",), False, "redistributable-terms-review"),
)


@dataclass(frozen=True)
class ComponentAssessment:
    component: str
    version: str
    kind: str
    matched_rule: str
    license_expression: str
    source_home: str
    hashes: tuple[str, ...]
    status: str
    reason: str


def _normalise(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", value.lower()).strip()


def _match_rule(component: dict) -> LicenseRule | None:
    properties = " ".join(str(item.get("value", "")) for item in component.get("properties", []))
    candidate = _normalise(" ".join((
        str(component.get("name", "")),
        str(component.get("purl", "")),
        properties,
    )))
    for rule in RULES:
        if any(_normalise(token) in candidate for token in rule.match):
            return rule
    return None


def _declared_license(component: dict) -> str:
    values = []
    for item in component.get("licenses", []):
        if not isinstance(item, dict):
            continue
        license_value = item.get("license", {})
        if isinstance(license_value, dict):
            values.append(str(license_value.get("id") or license_value.get("name") or ""))
        if item.get("expression"):
            values.append(str(item["expression"]))
    return " OR ".join(value for value in values if value)


def _hashes(component: dict) -> tuple[str, ...]:
    return tuple(sorted(
        f"{item.get('alg', '')}:{item.get('content', '')}"
        for item in component.get("hashes", [])
        if isinstance(item, dict) and item.get("content")
    ))


def assess_components(sbom: dict) -> tuple[ComponentAssessment, ...]:
    components = []
    metadata_component = sbom.get("metadata", {}).get("component")
    if isinstance(metadata_component, dict):
        components.append(metadata_component)
    components.extend(item for item in sbom.get("components", []) if isinstance(item, dict))
    assessments = []
    seen = set()
    for component in components:
        identity = (
            str(component.get("bom-ref") or component.get("purl") or component.get("name", "")),
            str(component.get("version", "")),
        )
        if identity in seen:
            continue
        seen.add(identity)
        name = str(component.get("name", "<unnamed>"))
        version = str(component.get("version", "unknown"))
        rule = _match_rule(component)
        declared = _declared_license(component)
        if rule:
            expression = declared if declared and declared.upper() != "UNKNOWN" else rule.license_expression
            status = "reviewed-rule"
            reason = rule.redistribution_review
            matched = rule.identifier
            source = rule.source_home
        elif declared and declared.upper() not in {"UNKNOWN", "NONE", ""}:
            expression = declared
            status = "metadata-only"
            reason = "legal review must confirm metadata expression and bundled license text"
            matched = ""
            source = ""
        else:
            expression = "NOASSERTION"
            status = "unresolved"
            reason = "no reviewed registry rule or usable package license metadata"
            matched = ""
            source = ""
        assessments.append(ComponentAssessment(
            component=name,
            version=version,
            kind=str(component.get("type", "unknown")),
            matched_rule=matched,
            license_expression=expression,
            source_home=source,
            hashes=_hashes(component),
            status=status,
            reason=reason,
        ))
    return tuple(sorted(assessments, key=lambda item: (item.component.casefold(), item.version, item.kind)))


def notice_inventory(stage: Path) -> tuple[dict, ...]:
    records = []
    for path in sorted(stage.rglob("*")):
        if not path.is_file():
            continue
        lower = path.name.lower()
        if not any(token in lower for token in ("license", "copying", "notice", "copyright"))                 and path.parent.name.lower() != "licenses":  # PLAN-028: LICENSES/MIT-DisplayTools.txt
            continue
        data = path.read_bytes()
        records.append({
            "path": path.relative_to(stage).as_posix(),
            "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
        })
    return tuple(records)


def _notice_text(stage: Path, inventory: tuple[dict, ...]) -> str:
    return "\n".join(
        (stage / item["path"]).read_text("utf-8", errors="replace")
        for item in inventory
    ).lower()


def audit(
    stage: str | Path,
    sbom_path: str | Path,
    *,
    source_url: str,
    source_revision: str,
    source_archive_sha256: str = "",
) -> dict:
    stage = Path(stage).resolve()
    sbom_path = Path(sbom_path).resolve()
    try:
        sbom = json.loads(sbom_path.read_text("utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise LicenseAuditError(f"cannot read SBOM {sbom_path}: {exc}") from exc
    if sbom.get("bomFormat") != "CycloneDX":
        raise LicenseAuditError("license audit requires a CycloneDX SBOM")
    assessments = assess_components(sbom)
    notices = notice_inventory(stage)
    text = _notice_text(stage, notices)
    rule_coverage = []
    used_rule_ids = {item.matched_rule for item in assessments if item.matched_rule}
    used_rule_ids |= {rule.identifier for rule in RULES if rule.embedded_in and rule.embedded_in in used_rule_ids}
    for rule in RULES:
        if rule.identifier not in used_rule_ids:
            continue
        missing_terms = [term for term in rule.notice_terms if term.lower() not in text]
        rule_coverage.append({
            "rule": rule.identifier,
            "display_name": rule.display_name,
            "license_expression": rule.license_expression,
            "missing_notice_terms": missing_terms,
            "corresponding_source_required": rule.corresponding_source_required,
            "source_home": rule.source_home,
        })
    unresolved = [asdict(item) for item in assessments if item.status == "unresolved"]
    metadata_only = [asdict(item) for item in assessments if item.status == "metadata-only"]
    missing_notice = [item for item in rule_coverage if item["missing_notice_terms"]]
    source_offer = {
        "url": source_url,
        "revision": source_revision,
        "archive_sha256": source_archive_sha256,
        "complete": bool(source_url and source_revision),
        "archive_digest_recorded": bool(source_archive_sha256),
    }
    blockers = []
    if unresolved:
        blockers.append(f"{len(unresolved)} components have no license assertion")
    if missing_notice:
        blockers.append(f"{len(missing_notice)} reviewed component families lack notice terms")
    if not source_offer["complete"]:
        blockers.append("corresponding-source URL or revision is missing")
    return {
        "format": "foamcad.license-audit",
        "version": 1,
        "stage": str(stage),
        "sbom": str(sbom_path),
        "sbom_sha256": hashlib.sha256(sbom_path.read_bytes()).hexdigest(),
        "registry": [asdict(rule) for rule in RULES],
        "components": [asdict(item) for item in assessments],
        "component_counts": {
            "total": len(assessments),
            "reviewed_rule": sum(item.status == "reviewed-rule" for item in assessments),
            "metadata_only": len(metadata_only),
            "unresolved": len(unresolved),
        },
        "notice_inventory": list(notices),
        "rule_notice_coverage": rule_coverage,
        "source_offer": source_offer,
        "blocking_findings": blockers,
        "status": "pass" if not blockers else "fail",
        "formal_licensing_approval": "required-external",
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", type=Path, required=True)
    parser.add_argument("--sbom", type=Path, required=True)
    parser.add_argument("--source-url", required=True)
    parser.add_argument("--source-revision", required=True)
    parser.add_argument("--source-archive-sha256", default="")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    result = audit(
        args.stage, args.sbom, source_url=args.source_url,
        source_revision=args.source_revision,
        source_archive_sha256=args.source_archive_sha256,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    temporary = args.output.with_name(args.output.name + ".tmp")
    temporary.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", "utf-8")
    os.replace(temporary, args.output)
    print(f"license audit: {result['status']} ({len(result['blocking_findings'])} blockers)")
    return 0 if result["status"] == "pass" else 2


if __name__ == "__main__":
    raise SystemExit(main())
