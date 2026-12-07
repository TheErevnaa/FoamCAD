# SPDX-License-Identifier: LGPL-2.1-or-later
"""Define and verify the external clean-Windows release qualification matrix.

The repository cannot manufacture VM results.  It can define exact jobs,
validate returned evidence, bind every result to installer bytes, detect reused
machines or mocks, and produce an honest coverage decision.
"""

from __future__ import annotations

import argparse
import json
import re
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

try:
    from release_protocol import (
        ProtocolError, atomic_json, digest_file, digest_value, load_json,
        require_bool, require_identifier, require_int, require_mapping,
        require_sequence, require_sha256, require_text, safe_relative,
        summarize_failures,
    )
except ImportError:
    from .release_protocol import (
        ProtocolError, atomic_json, digest_file, digest_value, load_json,
        require_bool, require_identifier, require_int, require_mapping,
        require_sequence, require_sha256, require_text, safe_relative,
        summarize_failures,
    )


class WindowsQualificationError(RuntimeError):
    pass


PRIVILEGES = ("standard-user", "administrator")
INSTALL_MODES = ("interactive", "silent")
REQUIRED_SCENARIOS = (
    "clean-install", "first-launch", "existing-profile-launch", "upgrade",
    "rollback", "repair-corruption", "uninstall-preserve-user-data",
    "uninstall-explicit-purge", "locked-file-reboot", "moved-path-launch",
    "signature-trust", "offline-install",
)
REQUIRED_ATTACHMENTS = (
    "system", "install-log", "launch-log", "uninstall-log", "signature-verification",
)


@dataclass(frozen=True)
class WindowsTarget:
    identifier: str
    display_name: str
    minimum_build: int
    maximum_build: int
    architectures: tuple[str, ...]
    editions: tuple[str, ...]


@dataclass(frozen=True)
class MatrixCell:
    identifier: str
    target: str
    architecture: str
    privilege: str
    install_mode: str
    predecessor: str
    scenarios: tuple[str, ...]


def load_policy(path: str | Path) -> dict:
    value = load_json(path)
    if value.get("format") != "foamcad.windows-qualification-policy" or value.get("version") != 1:
        raise WindowsQualificationError("unsupported Windows qualification policy")
    return value


def parse_targets(policy: dict) -> tuple[WindowsTarget, ...]:
    targets = []
    seen = set()
    for index, raw in enumerate(require_sequence(policy.get("targets"), "targets", minimum=1, maximum=100)):
        raw = require_mapping(raw, f"targets[{index}]")
        identifier = require_identifier(raw.get("identifier"), f"targets[{index}].identifier")
        if identifier in seen:
            raise WindowsQualificationError(f"duplicate target: {identifier}")
        seen.add(identifier)
        architectures = tuple(require_sequence(raw.get("architectures"), f"targets[{index}].architectures", minimum=1, maximum=8))
        if any(item not in {"x86_64", "arm64"} for item in architectures):
            raise WindowsQualificationError(f"invalid target architectures: {architectures}")
        editions = tuple(require_sequence(raw.get("editions"), f"targets[{index}].editions", minimum=1, maximum=32))
        target = WindowsTarget(
            identifier, require_text(raw.get("display_name"), f"targets[{index}].display_name", maximum=256),
            require_int(raw.get("minimum_build"), f"targets[{index}].minimum_build", 10000, 999999),
            require_int(raw.get("maximum_build"), f"targets[{index}].maximum_build", 10000, 999999),
            architectures, tuple(require_text(item, "edition", maximum=128) for item in editions),
        )
        if target.minimum_build > target.maximum_build:
            raise WindowsQualificationError(f"target build range is inverted: {identifier}")
        targets.append(target)
    return tuple(targets)


def build_matrix(policy: dict, *, release_version: str, installer_sha256: str) -> dict:
    require_sha256(installer_sha256, "installer_sha256")
    if not re.fullmatch(r"[0-9A-Za-z][0-9A-Za-z.+_-]{0,127}", release_version):
        raise WindowsQualificationError("release_version is invalid")
    targets = parse_targets(policy)
    predecessors = tuple(require_sequence(policy.get("predecessors"), "predecessors", minimum=1, maximum=100))
    privileges = tuple(policy.get("privileges", PRIVILEGES))
    modes = tuple(policy.get("install_modes", INSTALL_MODES))
    scenarios = tuple(policy.get("required_scenarios", REQUIRED_SCENARIOS))
    if set(privileges) != set(PRIVILEGES):
        raise WindowsQualificationError(f"policy must cover privileges {PRIVILEGES}")
    if set(modes) != set(INSTALL_MODES):
        raise WindowsQualificationError(f"policy must cover install modes {INSTALL_MODES}")
    missing_scenarios = set(REQUIRED_SCENARIOS) - set(scenarios)
    if missing_scenarios:
        raise WindowsQualificationError(f"policy omits required scenarios: {sorted(missing_scenarios)}")
    cells = []
    for target in targets:
        for architecture in target.architectures:
            for privilege in privileges:
                for mode in modes:
                    for predecessor in predecessors:
                        raw_id = f"{target.identifier}-{architecture}-{privilege}-{mode}-{predecessor}"
                        identifier = re.sub(r"[^A-Za-z0-9_.:-]+", "-", raw_id)
                        cells.append(MatrixCell(
                            identifier, target.identifier, architecture, privilege, mode,
                            str(predecessor), scenarios,
                        ))
    content = {
        "format": "foamcad.windows-qualification-matrix", "version": 1,
        "release_version": release_version, "installer_sha256": installer_sha256,
        "targets": [asdict(target) for target in targets],
        "predecessors": list(predecessors), "cells": [asdict(cell) for cell in cells],
        "required_attachments": list(policy.get("required_attachments", REQUIRED_ATTACHMENTS)),
        "policy_sha256": digest_value(policy),
    }
    return {
        **content, "created_ns": time.time_ns(), "matrix_sha256": digest_value(content),
        "cell_count": len(cells), "status": "planned",
    }


def _parse_time(value: object, field: str) -> datetime:
    text = require_text(value, field, maximum=64)
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ProtocolError(f"{field} is not an ISO-8601 timestamp") from exc
    if parsed.tzinfo is None:
        raise ProtocolError(f"{field} must include a timezone")
    return parsed.astimezone(timezone.utc)


def _attachment(root: Path, raw: dict, index: int) -> tuple[dict, list[str]]:
    failures = []
    try:
        kind = require_identifier(raw.get("kind"), f"attachments[{index}].kind")
        relative = safe_relative(raw.get("path"), f"attachments[{index}].path").as_posix()
        expected = require_sha256(raw.get("sha256"), f"attachments[{index}].sha256")
        path = root.joinpath(*Path(relative).parts)
        if path.is_symlink() or not path.is_file():
            failures.append(f"attachment missing or linked: {relative}")
            size = 0
            actual = ""
        else:
            size = path.stat().st_size
            actual = digest_file(path)
            if actual != expected:
                failures.append(f"attachment digest mismatch: {relative}")
            if raw.get("size") != size:
                failures.append(f"attachment size mismatch: {relative}")
        return {"kind": kind, "path": relative, "size": size, "sha256": actual or expected}, failures
    except ProtocolError as exc:
        return {}, [str(exc)]


def validate_result(root: Path, result_path: Path, matrix: dict) -> dict:
    value = load_json(result_path, expected_format="foamcad.windows-cell-result")
    failures = []
    if value.get("version") != 1:
        failures.append("unsupported result version")
    cell_id = str(value.get("cell_id", ""))
    cells = {item["identifier"]: item for item in matrix.get("cells", [])}
    cell = cells.get(cell_id)
    if not cell:
        failures.append(f"result references unknown cell: {cell_id}")
        cell = {}
    if value.get("matrix_sha256") != matrix.get("matrix_sha256"):
        failures.append("result matrix digest mismatch")
    if value.get("installer_sha256") != matrix.get("installer_sha256"):
        failures.append("result installer digest mismatch")
    machine = value.get("machine")
    try:
        machine = require_mapping(machine, "machine")
        machine_id = require_identifier(machine.get("machine_id"), "machine.machine_id")
        clean_image = require_bool(machine.get("clean_image"), "machine.clean_image")
        real_windows = require_bool(machine.get("real_windows"), "machine.real_windows")
        os_family = require_text(machine.get("os_family"), "machine.os_family", maximum=128)
        os_build = require_int(machine.get("os_build"), "machine.os_build", 10000, 999999)
        architecture = require_text(machine.get("architecture"), "machine.architecture", maximum=32)
        edition = require_text(machine.get("edition"), "machine.edition", maximum=128)
        hypervisor = require_text(machine.get("hypervisor"), "machine.hypervisor", maximum=128)
        snapshot_id = require_identifier(machine.get("snapshot_id"), "machine.snapshot_id")
        if not clean_image:
            failures.append("machine is not attested as a clean image")
        if not real_windows or "windows" not in os_family.casefold():
            failures.append("result did not execute on real Windows")
        if cell and architecture != cell.get("architecture"):
            failures.append("machine architecture differs from matrix cell")
        target = next((item for item in matrix.get("targets", []) if item["identifier"] == cell.get("target")), None)
        if target:
            if not target["minimum_build"] <= os_build <= target["maximum_build"]:
                failures.append("machine OS build is outside target range")
            if edition not in target["editions"]:
                failures.append("machine edition is outside target policy")
    except ProtocolError as exc:
        failures.append(str(exc))
        machine_id, snapshot_id, os_build, architecture = "", "", 0, ""
        hypervisor, edition = "", ""
    try:
        started = _parse_time(value.get("started_at"), "started_at")
        finished = _parse_time(value.get("finished_at"), "finished_at")
        if finished <= started:
            failures.append("result finished_at is not after started_at")
    except ProtocolError as exc:
        failures.append(str(exc))
        started = finished = datetime.now(timezone.utc)
    scenarios_value = value.get("scenarios")
    scenarios = {}
    try:
        for index, raw in enumerate(require_sequence(scenarios_value, "scenarios", minimum=1, maximum=1000)):
            raw = require_mapping(raw, f"scenarios[{index}]")
            identifier = require_identifier(raw.get("identifier"), f"scenarios[{index}].identifier")
            if identifier in scenarios:
                failures.append(f"duplicate scenario: {identifier}")
                continue
            status = raw.get("status")
            if status not in {"pass", "fail", "blocked"}:
                failures.append(f"invalid scenario status: {identifier}={status!r}")
            assertions = require_sequence(raw.get("assertions"), f"scenarios[{index}].assertions", minimum=1, maximum=10000)
            failed_assertions = [item for item in assertions if not isinstance(item, dict) or item.get("passed") is not True]
            if status == "pass" and failed_assertions:
                failures.append(f"passing scenario has failed assertions: {identifier}")
            scenarios[identifier] = {
                "identifier": identifier, "status": status,
                "assertions": assertions, "notes": str(raw.get("notes", ""))[:4096],
            }
    except ProtocolError as exc:
        failures.append(str(exc))
    required_scenarios = set(cell.get("scenarios", ()))
    missing_scenarios = required_scenarios - set(scenarios)
    if missing_scenarios:
        failures.append(f"required scenarios missing: {sorted(missing_scenarios)}")
    failed_scenarios = [name for name, item in scenarios.items() if item["status"] != "pass"]
    if failed_scenarios:
        failures.append(f"scenarios did not pass: {sorted(failed_scenarios)}")
    attachments, attachment_failures = [], []
    attachment_kinds = set()
    try:
        for index, raw in enumerate(require_sequence(value.get("attachments"), "attachments", minimum=1, maximum=1000)):
            raw = require_mapping(raw, f"attachments[{index}]")
            record, record_failures = _attachment(root, raw, index)
            attachments.append(record)
            attachment_failures.extend(record_failures)
            if record:
                if record["kind"] in attachment_kinds:
                    attachment_failures.append(f"duplicate attachment kind: {record['kind']}")
                attachment_kinds.add(record["kind"])
    except ProtocolError as exc:
        attachment_failures.append(str(exc))
    required_attachments = set(matrix.get("required_attachments", REQUIRED_ATTACHMENTS))
    missing_attachments = required_attachments - attachment_kinds
    if missing_attachments:
        attachment_failures.append(f"required attachments missing: {sorted(missing_attachments)}")
    failures.extend(attachment_failures)
    if value.get("test_double") is not False:
        failures.append("result must explicitly attest test_double=false")
    if value.get("operator", {}).get("identity") in (None, "", "unknown"):
        failures.append("named operator identity is required")
    return {
        "result": str(result_path), "result_sha256": digest_file(result_path),
        "cell_id": cell_id, "machine_id": machine_id, "snapshot_id": snapshot_id,
        "os_build": os_build, "architecture": architecture, "edition": edition,
        "hypervisor": hypervisor, "started_at": started.isoformat(), "finished_at": finished.isoformat(),
        "scenarios": list(scenarios.values()), "attachments": attachments,
        "failure_count": len(failures), "failures": summarize_failures(failures),
        "status": "pass" if not failures else "fail",
    }


def assess_matrix(matrix_path: str | Path, result_paths: list[str | Path]) -> dict:
    matrix_path = Path(matrix_path).resolve()
    matrix = load_json(matrix_path, expected_format="foamcad.windows-qualification-matrix")
    root = matrix_path.parent
    results = [validate_result(root, Path(path).resolve(), matrix) for path in result_paths]
    failures = []
    by_cell = {}
    machine_snapshots = set()
    for result in results:
        cell_id = result["cell_id"]
        if cell_id in by_cell:
            failures.append(f"duplicate result for cell: {cell_id}")
        by_cell[cell_id] = result
        machine_key = (result["machine_id"], result["snapshot_id"])
        if machine_key in machine_snapshots and all(machine_key):
            failures.append(f"clean snapshot reused between cells: {machine_key}")
        machine_snapshots.add(machine_key)
        failures.extend(f"{cell_id}: {item}" for item in result["failures"])
    required_cells = {item["identifier"] for item in matrix.get("cells", [])}
    missing = required_cells - set(by_cell)
    extra = set(by_cell) - required_cells
    if missing:
        failures.append(f"matrix cells missing results: {sorted(missing)}")
    if extra:
        failures.append(f"results reference extra cells: {sorted(extra)}")
    output = {
        "format": "foamcad.windows-qualification", "version": 1,
        "created_ns": time.time_ns(), "matrix": str(matrix_path),
        "matrix_sha256": digest_file(matrix_path), "installer_sha256": matrix.get("installer_sha256"),
        "results": results,
        "coverage": {
            "required_cells": len(required_cells), "submitted_cells": len(results),
            "passed_cells": sum(item["status"] == "pass" for item in results),
            "missing_cells": sorted(missing), "extra_cells": sorted(extra),
            "unique_machine_snapshots": len(machine_snapshots),
        },
        "failures": summarize_failures(failures),
        "status": "pass" if not failures else "fail",
        "external_execution": True,
    }
    output["qualification_sha256"] = digest_value({key: value for key, value in output.items() if key != "created_ns"})
    return output


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    plan = sub.add_parser("plan")
    plan.add_argument("--policy", type=Path, required=True)
    plan.add_argument("--release-version", required=True)
    plan.add_argument("--installer-sha256", required=True)
    plan.add_argument("--output", type=Path, required=True)
    assess = sub.add_parser("assess")
    assess.add_argument("--matrix", type=Path, required=True)
    assess.add_argument("--result", type=Path, action="append", default=[])
    assess.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == "plan":
        result = build_matrix(load_policy(args.policy), release_version=args.release_version, installer_sha256=args.installer_sha256)
    else:
        result = assess_matrix(args.matrix, args.result)
    atomic_json(args.output, result)
    print(f"Windows qualification {args.command}: {result['status']}")
    return 0 if result["status"] in {"planned", "pass"} else 2


if __name__ == "__main__":
    raise SystemExit(main())
