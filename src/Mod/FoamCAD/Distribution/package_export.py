# SPDX-License-Identifier: LGPL-2.1-or-later
"""Validate package-export release journeys (Gate H: package export validated)."""

from __future__ import annotations

import argparse
import json
import re
import time
from pathlib import Path

try:
    from release_protocol import (
        ProtocolError, atomic_json, digest_file, digest_value, load_json,
        require_bool, require_identifier, require_mapping,
        require_sequence, require_sha256, require_text, safe_relative,
        summarize_failures,
    )
except ImportError:
    from .release_protocol import (
        ProtocolError, atomic_json, digest_file, digest_value, load_json,
        require_bool, require_identifier, require_mapping,
        require_sequence, require_sha256, require_text, safe_relative,
        summarize_failures,
    )


class IntegrationError(RuntimeError):
    pass


OUTCOMES = frozenset({"written", "refused"})
REQUIRED_JOURNEYS = (
    "package-export-complete", "package-export-refused", "package-export-confidential",
)
#: Attachment kinds each outcome must carry.  A refused export writes nothing,
#: so its only evidence is the log of the refusal.
REQUIRED_ATTACHMENT_KINDS = {
    "written": frozenset({"package-index", "manifest", "geometry", "export-log"}),
    "refused": frozenset({"export-log"}),
}
_TOPOLOGICAL_TOKEN = re.compile(r"\bFace\d+\b")


def _attachment(root: Path, raw: dict, index: int) -> tuple[dict, list[str]]:
    failures = []
    kind = require_identifier(raw.get("kind"), f"attachments[{index}].kind")
    relative = safe_relative(raw.get("path"), f"attachments[{index}].path").as_posix()
    expected = require_sha256(raw.get("sha256"), f"attachments[{index}].sha256")
    path = root.joinpath(*Path(relative).parts)
    if path.is_symlink() or not path.is_file():
        failures.append(f"attachment is missing or linked: {relative}")
        size, actual = 0, ""
    else:
        size, actual = path.stat().st_size, digest_file(path)
        if actual != expected:
            failures.append(f"attachment digest mismatch: {relative}")
        if raw.get("size") != size:
            failures.append(f"attachment size mismatch: {relative}")
    return {"kind": kind, "path": relative, "size": size, "sha256": actual or expected}, failures


def _check_written_package(root: Path, attachments: list[dict]) -> list[str]:
    """A written package: the index names only attached files, and the
    manifest carries no topological token."""
    failures = []
    by_kind = {item["kind"]: item for item in attachments}
    index = by_kind.get("package-index")
    manifest = by_kind.get("manifest")
    if index:
        try:
            value = json.loads(root.joinpath(*Path(index["path"]).parts).read_text(encoding="utf-8"))
            listed = {Path(name).name for name in (value.get("files") or {}).values()}
            attached = {Path(item["path"]).name for item in attachments}
            if not listed:
                failures.append("package index lists no files")
            if listed - attached:
                failures.append(f"package index names files that were not attached: {sorted(listed - attached)}")
        except (OSError, ValueError, AttributeError):
            failures.append("package index is not readable JSON")
    if manifest:
        try:
            text = root.joinpath(*Path(manifest["path"]).parts).read_text(encoding="utf-8")
            if _TOPOLOGICAL_TOKEN.search(text):
                failures.append("manifest leaks a topological token")
        except OSError:
            failures.append("manifest is not readable")
    return failures


def validate_journey(path: str | Path) -> dict:
    path = Path(path).resolve()
    root = path.parent
    value = load_json(path, expected_format="foamcad.package-export-journey")
    failures = []
    if value.get("version") != 1:
        failures.append("unsupported package-export-journey version")
    journey_id = str(value.get("journey_id", ""))
    try:
        require_identifier(journey_id, "journey_id")
    except ProtocolError as exc:
        failures.append(str(exc))
    context = value.get("context")
    try:
        context = require_text(context, "context", maximum=32)
        if context not in {"gui", "worker"}:
            failures.append("journey context must be gui or worker")
    except ProtocolError as exc:
        context = ""
        failures.append(str(exc))
    outcome = str(value.get("outcome", ""))
    if outcome not in OUTCOMES:
        failures.append(f"journey outcome must be one of {sorted(OUTCOMES)}")
    package = value.get("runtime_package")
    try:
        package = require_mapping(package, "runtime_package")
        package_id = require_identifier(package.get("publication_id"), "runtime_package.publication_id")
        package_sha = require_sha256(package.get("sha256"), "runtime_package.sha256")
        schema_version = require_text(package.get("schema_version"), "runtime_package.schema_version", maximum=64)
        authoring_included = require_bool(package.get("authoring_history_included"), "runtime_package.authoring_history_included")
        confidentiality_reviewed = require_bool(package.get("confidentiality_reviewed"), "runtime_package.confidentiality_reviewed")
        if authoring_included:
            failures.append("normal runtime package includes authoring history")
        if not confidentiality_reviewed:
            failures.append("runtime package confidentiality was not reviewed")
    except ProtocolError as exc:
        package_id, package_sha, schema_version = "", "", ""
        failures.append(str(exc))
    attachments, attachment_kinds = [], set()
    try:
        for index, raw in enumerate(require_sequence(value.get("attachments"), "attachments", minimum=1, maximum=1000)):
            record, record_failures = _attachment(root, require_mapping(raw, f"attachments[{index}]"), index)
            attachments.append(record)
            failures.extend(record_failures)
            attachment_kinds.add(record["kind"])
    except ProtocolError as exc:
        failures.append(str(exc))
    required = REQUIRED_ATTACHMENT_KINDS.get(outcome, frozenset())
    if required - attachment_kinds:
        failures.append(f"journey attachments miss: {sorted(required - attachment_kinds)}")
    elif outcome == "written":
        failures.extend(_check_written_package(root, attachments))
    if value.get("test_double") is not False:
        failures.append("journey must explicitly attest test_double=false")
    if value.get("overall_ok") is not True:
        failures.append("journey overall_ok is not true")
    return {
        "journey": str(path), "journey_sha256": digest_file(path),
        "journey_id": journey_id, "context": context, "outcome": outcome,
        "runtime_package": {
            "publication_id": package_id, "sha256": package_sha, "schema_version": schema_version,
        },
        "attachments": attachments,
        "failure_count": len(failures), "failures": summarize_failures(failures),
        "status": "pass" if not failures else "fail",
    }


def assess_campaign(paths: list[str | Path]) -> dict:
    journeys = [validate_journey(path) for path in paths]
    failures = []
    by_id = {}
    contexts, outcomes = set(), set()
    for journey in journeys:
        identifier = journey["journey_id"]
        if identifier in by_id:
            failures.append(f"duplicate journey ID: {identifier}")
        by_id[identifier] = journey
        contexts.add(journey["context"])
        outcomes.add(journey["outcome"])
        failures.extend(f"{identifier}: {item}" for item in journey["failures"])
    missing_journeys = set(REQUIRED_JOURNEYS) - set(by_id)
    if missing_journeys:
        failures.append(f"required journeys missing: {sorted(missing_journeys)}")
    if contexts != {"gui", "worker"}:
        failures.append("package-export campaign must contain GUI and worker contexts")
    missing_outcomes = OUTCOMES - outcomes
    if missing_outcomes:
        failures.append(f"outcome coverage missing: {sorted(missing_outcomes)}")
    result = {
        "format": "foamcad.package-export-campaign", "version": 1,
        "created_ns": time.time_ns(),
        "required_journeys": list(REQUIRED_JOURNEYS), "journeys": journeys,
        "coverage": {
            "required": len(REQUIRED_JOURNEYS), "submitted": len(journeys),
            "passed": sum(item["status"] == "pass" for item in journeys),
            "missing": sorted(missing_journeys), "contexts": sorted(contexts),
            "outcomes": sorted(outcomes),
        },
        "failures": summarize_failures(failures),
        "overall_ok": not failures, "exports_validated": not failures,
        "corpus_repetitions": 0,
        "status": "pass" if not failures else "fail",
    }
    result["campaign_sha256"] = digest_value({key: value for key, value in result.items() if key != "created_ns"})
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--journey", type=Path, action="append", default=[])
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    result = assess_campaign(args.journey)
    atomic_json(args.output, result)
    print(
        f"package export: {result['status']} "
        f"({result['coverage']['passed']}/{result['coverage']['required']})"
    )
    return 0 if result["status"] == "pass" else 2


if __name__ == "__main__":
    raise SystemExit(main())
