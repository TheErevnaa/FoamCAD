# SPDX-License-Identifier: LGPL-2.1-or-later
"""Plan and assess application, document, preference, and metadata migration."""

from __future__ import annotations

import argparse
import json
import re
import time
from dataclasses import asdict, dataclass
from pathlib import Path

try:
    from release_protocol import (
        ProtocolError, atomic_json, digest_file, digest_value, load_json,
        require_bool, require_identifier, require_int, require_mapping,
        require_sequence, require_sha256, require_text, summarize_failures,
    )
except ImportError:
    from .release_protocol import (
        ProtocolError, atomic_json, digest_file, digest_value, load_json,
        require_bool, require_identifier, require_int, require_mapping,
        require_sequence, require_sha256, require_text, summarize_failures,
    )


class MigrationError(RuntimeError):
    pass


MIGRATION_KINDS = ("application", "document", "preferences", "metadata", "recovery")
REQUIRED_ASSERTIONS = (
    "source-opens", "migration-idempotent", "semantic-ids-preserved",
    "export-names-preserved", "parameters-preserved", "geometry-valid",
    "save-reopen-current", "rollback-opens-original", "user-data-preserved",
    "no-silent-critical-remap",
)


@dataclass(frozen=True)
class MigrationCell:
    identifier: str
    predecessor: str
    target: str
    kind: str
    fixture_class: str
    context: str
    assertions: tuple[str, ...]


def build_matrix(
    *, predecessors: list[str], target: str, fixture_classes: list[str],
    contexts: tuple[str, ...] = ("gui", "headless"),
) -> dict:
    if not predecessors or not fixture_classes:
        raise MigrationError("predecessors and fixture_classes must be non-empty")
    if not re.fullmatch(r"[0-9A-Za-z][0-9A-Za-z.+_-]{0,127}", target):
        raise MigrationError("target version is invalid")
    if set(contexts) != {"gui", "headless"}:
        raise MigrationError("migration matrix requires gui and headless contexts")
    cells = []
    for predecessor in predecessors:
        if predecessor == target:
            raise MigrationError("predecessor must differ from target")
        for kind in MIGRATION_KINDS:
            for fixture in fixture_classes:
                for context in contexts:
                    identifier = re.sub(
                        r"[^A-Za-z0-9_.:-]+", "-",
                        f"migration-{predecessor}-{target}-{kind}-{fixture}-{context}",
                    )
                    cells.append(MigrationCell(
                        identifier, predecessor, target, kind, fixture, context,
                        REQUIRED_ASSERTIONS,
                    ))
    content = {
        "format": "foamcad.migration-matrix", "version": 1,
        "predecessors": predecessors, "target": target,
        "fixture_classes": fixture_classes, "contexts": list(contexts),
        "cells": [asdict(item) for item in cells],
    }
    return {
        **content, "created_ns": time.time_ns(), "cell_count": len(cells),
        "matrix_sha256": digest_value(content), "status": "planned",
    }


def validate_result(root: Path, path: Path, matrix: dict) -> dict:
    value = load_json(path, expected_format="foamcad.migration-cell-result")
    failures = []
    cell_id = str(value.get("cell_id", ""))
    cells = {item["identifier"]: item for item in matrix.get("cells", [])}
    cell = cells.get(cell_id)
    if not cell:
        failures.append(f"unknown migration cell: {cell_id}")
        cell = {}
    if value.get("matrix_sha256") != matrix.get("matrix_sha256"):
        failures.append("migration matrix digest mismatch")
    if value.get("source_artifact_sha256") == value.get("migrated_artifact_sha256"):
        if cell.get("kind") in {"document", "metadata"}:
            failures.append("migration did not produce a distinct target artifact")
    for field in ("source_artifact_sha256", "migrated_artifact_sha256", "reopened_artifact_sha256"):
        try:
            require_sha256(value.get(field), field)
        except ProtocolError as exc:
            failures.append(str(exc))
    assertions = {}
    try:
        for index, raw in enumerate(require_sequence(value.get("assertions"), "assertions", minimum=1, maximum=1000)):
            raw = require_mapping(raw, f"assertions[{index}]")
            identifier = require_identifier(raw.get("identifier"), f"assertions[{index}].identifier")
            if identifier in assertions:
                failures.append(f"duplicate migration assertion: {identifier}")
            passed = require_bool(raw.get("passed"), f"assertions[{index}].passed")
            observed = require_text(raw.get("observed"), f"assertions[{index}].observed", maximum=4096)
            assertions[identifier] = {"passed": passed, "observed": observed}
            if not passed:
                failures.append(f"migration assertion failed: {identifier}")
    except ProtocolError as exc:
        failures.append(str(exc))
    missing = set(cell.get("assertions", REQUIRED_ASSERTIONS)) - set(assertions)
    if missing:
        failures.append(f"migration assertions missing: {sorted(missing)}")
    if value.get("automatic_critical_remaps", 0) != 0:
        failures.append("migration performed an automatic critical remap")
    if value.get("test_double") is not False:
        failures.append("migration result must attest test_double=false")
    if value.get("source_preserved") is not True:
        failures.append("migration did not preserve the source artifact")
    if value.get("user_data_preserved") is not True:
        failures.append("migration did not preserve user data")
    attachments = []
    try:
        for index, raw in enumerate(require_sequence(value.get("attachments"), "attachments", minimum=2, maximum=1000)):
            raw = require_mapping(raw, f"attachments[{index}]")
            relative = require_text(raw.get("path"), f"attachments[{index}].path", maximum=32768)
            if Path(relative).is_absolute() or ".." in Path(relative).parts:
                failures.append(f"unsafe migration attachment path: {relative}")
                continue
            attachment = root / relative
            expected = require_sha256(raw.get("sha256"), f"attachments[{index}].sha256")
            if attachment.is_symlink() or not attachment.is_file():
                failures.append(f"migration attachment missing: {relative}")
            elif digest_file(attachment) != expected:
                failures.append(f"migration attachment digest mismatch: {relative}")
            attachments.append({"path": relative, "sha256": expected})
    except ProtocolError as exc:
        failures.append(str(exc))
    return {
        "result": str(path), "result_sha256": digest_file(path), "cell_id": cell_id,
        "assertions": assertions, "attachments": attachments,
        "automatic_critical_remaps": value.get("automatic_critical_remaps", 0),
        "failures": summarize_failures(failures), "status": "pass" if not failures else "fail",
    }


def assess(matrix_path: str | Path, result_paths: list[str | Path]) -> dict:
    matrix_path = Path(matrix_path).resolve()
    matrix = load_json(matrix_path, expected_format="foamcad.migration-matrix")
    results = [validate_result(matrix_path.parent, Path(path).resolve(), matrix) for path in result_paths]
    failures = []
    by_cell = {}
    for result in results:
        if result["cell_id"] in by_cell:
            failures.append(f"duplicate result for migration cell: {result['cell_id']}")
        by_cell[result["cell_id"]] = result
        failures.extend(f"{result['cell_id']}: {item}" for item in result["failures"])
    required = {item["identifier"] for item in matrix.get("cells", [])}
    missing = required - set(by_cell)
    if missing:
        failures.append(f"migration cells missing: {sorted(missing)}")
    result = {
        "format": "foamcad.migration-qualification", "version": 1,
        "created_ns": time.time_ns(), "matrix": str(matrix_path),
        "matrix_sha256": digest_file(matrix_path), "results": results,
        "coverage": {
            "required": len(required), "submitted": len(results),
            "passed": sum(item["status"] == "pass" for item in results),
            "missing": sorted(missing),
        },
        "zero_incorrect_automatic_critical_remaps": all(
            item["automatic_critical_remaps"] == 0 for item in results
        ),
        "failures": summarize_failures(failures), "status": "pass" if not failures else "fail",
    }
    result["qualification_sha256"] = digest_value({key: value for key, value in result.items() if key != "created_ns"})
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    plan = sub.add_parser("plan")
    plan.add_argument("--predecessor", action="append", required=True)
    plan.add_argument("--target", required=True)
    plan.add_argument("--fixture-class", action="append", required=True)
    plan.add_argument("--output", type=Path, required=True)
    audit = sub.add_parser("assess")
    audit.add_argument("--matrix", type=Path, required=True)
    audit.add_argument("--result", type=Path, action="append", default=[])
    audit.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == "plan":
        result = build_matrix(
            predecessors=args.predecessor, target=args.target,
            fixture_classes=args.fixture_class,
        )
    else:
        result = assess(args.matrix, args.result)
    atomic_json(args.output, result)
    print(f"migration qualification {args.command}: {result['status']}")
    return 0 if result["status"] in {"planned", "pass"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
