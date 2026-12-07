# SPDX-License-Identifier: LGPL-2.1-or-later
"""Plan and assess real crash, storage, upgrade, and worker recovery drills."""

from __future__ import annotations

import argparse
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


class RecoveryDrillError(RuntimeError):
    pass


SCENARIOS = {
    "application-crash": (
        "failure-injected", "unclean-exit-observed", "recovery-offered",
        "last-durable-state-opened", "journal-consistent", "new-save-valid",
    ),
    "power-loss-during-save": (
        "failure-injected", "partial-write-contained", "original-opened",
        "autosave-discovered", "recovered-copy-opened", "new-save-valid",
    ),
    "disk-full-during-save": (
        "failure-injected", "disk-limit-observed", "save-failed-loudly",
        "original-preserved", "temporary-files-bounded", "retry-succeeded",
    ),
    "upgrade-interruption": (
        "failure-injected", "transaction-interrupted", "predecessor-restored",
        "user-data-preserved", "rollback-slot-valid", "retry-succeeded",
    ),
    "worker-termination": (
        "failure-injected", "worker-loss-observed", "job-not-falsely-complete",
        "partial-artifacts-quarantined", "retry-idempotent", "retry-succeeded",
    ),
    "evidence-store-corruption": (
        "failure-injected", "digest-failure-observed", "corruption-not-consumed",
        "affected-scope-identified", "clean-copy-restored", "verification-succeeded",
    ),
}


@dataclass(frozen=True)
class DrillCell:
    identifier: str
    scenario: str
    context: str
    fixture_class: str
    required_assertions: tuple[str, ...]


def plan(*, fixture_classes: list[str], contexts: tuple[str, ...] = ("gui", "headless")) -> dict:
    if not fixture_classes or len(fixture_classes) > 100:
        raise RecoveryDrillError("fixture_classes must contain between 1 and 100 entries")
    if len(set(fixture_classes)) != len(fixture_classes):
        raise RecoveryDrillError("fixture classes must be unique")
    if set(contexts) != {"gui", "headless"}:
        raise RecoveryDrillError("recovery drills require gui and headless contexts")
    cells = []
    for scenario, assertions in SCENARIOS.items():
        for context in contexts:
            if scenario in {"upgrade-interruption", "worker-termination", "evidence-store-corruption"} and context == "gui":
                continue
            for fixture in fixture_classes:
                if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", fixture):
                    raise RecoveryDrillError(f"invalid fixture class: {fixture!r}")
                identifier = f"recovery-{scenario}-{context}-{fixture}"
                cells.append(DrillCell(identifier, scenario, context, fixture, assertions))
    content = {
        "format": "foamcad.recovery-drill-plan", "version": 1,
        "fixture_classes": fixture_classes, "contexts": list(contexts),
        "cells": [asdict(cell) for cell in cells],
    }
    return {
        **content, "created_ns": time.time_ns(), "cell_count": len(cells),
        "plan_sha256": digest_value(content), "status": "planned",
    }


def _attachment(root: Path, raw: object, field: str, failures: list[str]) -> dict | None:
    try:
        value = require_mapping(raw, field)
        relative = require_text(value.get("path"), f"{field}.path", maximum=32768)
        expected = require_sha256(value.get("sha256"), f"{field}.sha256")
    except ProtocolError as exc:
        failures.append(str(exc))
        return None
    candidate = Path(relative)
    if candidate.is_absolute() or ".." in candidate.parts:
        failures.append(f"unsafe recovery attachment path: {relative}")
        return None
    path = root / candidate
    if path.is_symlink() or not path.is_file():
        failures.append(f"recovery attachment missing: {relative}")
    elif digest_file(path) != expected:
        failures.append(f"recovery attachment digest mismatch: {relative}")
    return {"path": relative, "sha256": expected}


def validate_result(plan_value: dict, path: str | Path) -> dict:
    path = Path(path).resolve()
    value = load_json(path, expected_format="foamcad.recovery-drill-result")
    failures = []
    cells = {item["identifier"]: item for item in plan_value.get("cells", [])}
    cell_id = str(value.get("cell_id", ""))
    cell = cells.get(cell_id)
    if not cell:
        failures.append(f"unknown recovery drill cell: {cell_id}")
        cell = {"required_assertions": ()}
    if value.get("plan_sha256") != plan_value.get("plan_sha256"):
        failures.append("recovery drill plan digest mismatch")
    if value.get("test_double") is not False:
        failures.append("recovery drill must attest test_double=false")
    if value.get("failure_actually_injected") is not True:
        failures.append("failure was not actually injected")
    if value.get("operator_intervention_before_detection") is not False:
        failures.append("operator intervened before the product detected the failure")
    if value.get("data_loss_bytes") != 0:
        failures.append("recovery drill reports data loss")
    if value.get("silent_state_divergence") is not False:
        failures.append("recovery drill reports silent state divergence")
    assertions = {}
    try:
        raw_assertions = require_sequence(value.get("assertions"), "assertions", minimum=1, maximum=100)
        for index, raw in enumerate(raw_assertions):
            item = require_mapping(raw, f"assertions[{index}]")
            identifier = require_identifier(item.get("identifier"), f"assertions[{index}].identifier")
            if identifier in assertions:
                failures.append(f"duplicate recovery assertion: {identifier}")
                continue
            passed = require_bool(item.get("passed"), f"assertions[{index}].passed")
            observed = require_text(item.get("observed"), f"assertions[{index}].observed", maximum=4096)
            assertions[identifier] = {"passed": passed, "observed": observed}
            if not passed:
                failures.append(f"recovery assertion failed: {identifier}")
    except ProtocolError as exc:
        failures.append(str(exc))
    missing = set(cell.get("required_assertions", ())) - set(assertions)
    if missing:
        failures.append(f"recovery assertions missing: {sorted(missing)}")
    attachments = []
    try:
        raw_attachments = require_sequence(value.get("attachments"), "attachments", minimum=3, maximum=1000)
        for index, raw in enumerate(raw_attachments):
            attachment = _attachment(path.parent, raw, f"attachments[{index}]", failures)
            if attachment:
                attachments.append(attachment)
    except ProtocolError as exc:
        failures.append(str(exc))
    duration_ms = value.get("recovery_duration_ms")
    try:
        duration_ms = require_int(duration_ms, "recovery_duration_ms", minimum=0, maximum=24 * 3600 * 1000)
    except ProtocolError as exc:
        failures.append(str(exc))
        duration_ms = -1
    return {
        "cell_id": cell_id, "result": str(path), "result_sha256": digest_file(path),
        "assertions": assertions, "attachments": attachments,
        "recovery_duration_ms": duration_ms,
        "data_loss_bytes": value.get("data_loss_bytes"),
        "failures": summarize_failures(failures), "status": "pass" if not failures else "fail",
    }


def assess(plan_path: str | Path, result_paths: list[str | Path]) -> dict:
    plan_path = Path(plan_path).resolve()
    plan_value = load_json(plan_path, expected_format="foamcad.recovery-drill-plan")
    results = [validate_result(plan_value, path) for path in result_paths]
    failures = []
    by_cell = {}
    for result in results:
        cell_id = result["cell_id"]
        if cell_id in by_cell:
            failures.append(f"duplicate recovery drill result: {cell_id}")
        by_cell[cell_id] = result
        failures.extend(f"{cell_id}: {item}" for item in result["failures"])
    required = {item["identifier"] for item in plan_value.get("cells", [])}
    missing = sorted(required - set(by_cell))
    if missing:
        failures.append(f"recovery drill cells missing: {missing}")
    result = {
        "format": "foamcad.recovery-drill-qualification", "version": 1,
        "created_ns": time.time_ns(), "plan": str(plan_path),
        "plan_sha256": digest_file(plan_path), "results": results,
        "coverage": {
            "required": len(required), "submitted": len(results),
            "passed": sum(item["status"] == "pass" for item in results),
            "missing": missing,
        },
        "zero_data_loss": all(item["data_loss_bytes"] == 0 for item in results),
        "failures": summarize_failures(failures), "status": "pass" if not failures else "fail",
    }
    result["qualification_sha256"] = digest_value({key: value for key, value in result.items() if key != "created_ns"})
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("plan")
    create.add_argument("--fixture-class", action="append", required=True)
    create.add_argument("--output", type=Path, required=True)
    audit = sub.add_parser("assess")
    audit.add_argument("--plan", type=Path, required=True)
    audit.add_argument("--result", type=Path, action="append", default=[])
    audit.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == "plan":
        result = plan(fixture_classes=args.fixture_class)
    else:
        result = assess(args.plan, args.result)
    atomic_json(args.output, result)
    print(f"recovery drill {args.command}: {result['status']}")
    return 0 if result["status"] in {"planned", "pass"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
