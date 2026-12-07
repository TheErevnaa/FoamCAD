# SPDX-License-Identifier: LGPL-2.1-or-later
"""Create and verify a tamper-evident index of release qualification evidence."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import time
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath


class EvidenceError(RuntimeError):
    pass


@dataclass(frozen=True)
class EvidenceRecord:
    identifier: str
    path: str
    size: int
    sha256: str
    format: str
    status: str
    created_ns: int | None


def _digest_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _canonical_json(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _safe_relative(root: Path, path: Path) -> PurePosixPath:
    root = root.resolve()
    path = path.resolve()
    try:
        relative = path.relative_to(root)
    except ValueError as exc:
        raise EvidenceError(f"evidence escapes root: {path}") from exc
    result = PurePosixPath(relative.as_posix())
    if not result.parts or any(part in ("", ".", "..") for part in result.parts):
        raise EvidenceError(f"invalid evidence path: {path}")
    return result


def _identifier(relative: PurePosixPath, value: dict) -> str:
    explicit = value.get("evidence_id")
    if explicit is not None:
        if not isinstance(explicit, str) or not explicit.strip():
            raise EvidenceError(f"invalid evidence_id in {relative}")
        return explicit.strip()
    format_name = value.get("format")
    if isinstance(format_name, str) and format_name:
        return f"{format_name}:{relative.as_posix()}"
    return f"json:{relative.as_posix()}"


def _record(root: Path, path: Path) -> EvidenceRecord:
    if path.is_symlink():
        raise EvidenceError(f"symbolic-link evidence refused: {path}")
    if not path.is_file():
        raise EvidenceError(f"evidence is not a regular file: {path}")
    relative = _safe_relative(root, path)
    data = path.read_bytes()
    try:
        value = json.loads(data.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise EvidenceError(f"invalid JSON evidence {relative}: {exc}") from exc
    if not isinstance(value, dict):
        raise EvidenceError(f"evidence root must be an object: {relative}")
    format_name = value.get("format", "")
    if format_name and not isinstance(format_name, str):
        raise EvidenceError(f"evidence format must be text: {relative}")
    status = value.get("status")
    if status is None:
        if value.get("overall_ok") is True:
            status = "pass"
        elif value.get("overall_ok") is False:
            status = "fail"
        else:
            status = "unknown"
    if not isinstance(status, str):
        raise EvidenceError(f"evidence status must be text: {relative}")
    created_ns = value.get("created_ns", value.get("started_ns"))
    if created_ns is not None and (not isinstance(created_ns, int) or created_ns < 0):
        raise EvidenceError(f"created_ns must be a non-negative integer: {relative}")
    return EvidenceRecord(
        identifier=_identifier(relative, value),
        path=relative.as_posix(),
        size=len(data),
        sha256=_digest_bytes(data),
        format=format_name,
        status=status,
        created_ns=created_ns,
    )


def _root_digest(records: list[EvidenceRecord]) -> str:
    leaves = [
        hashlib.sha256(
            b"leaf\0" + record.path.encode("utf-8") + b"\0" + bytes.fromhex(record.sha256)
        ).digest()
        for record in records
    ]
    if not leaves:
        return hashlib.sha256(b"foamcad-empty-evidence-chain-v1").hexdigest()
    while len(leaves) > 1:
        if len(leaves) % 2:
            leaves.append(leaves[-1])
        leaves = [
            hashlib.sha256(b"node\0" + leaves[index] + leaves[index + 1]).digest()
            for index in range(0, len(leaves), 2)
        ]
    return leaves[0].hex()


def create_index(root: str | Path, paths: list[str | Path], *, revision: str = "") -> dict:
    root = Path(root).resolve()
    if not root.is_dir():
        raise EvidenceError(f"evidence root does not exist: {root}")
    records = [_record(root, Path(path)) for path in paths]
    records.sort(key=lambda item: item.path.casefold())
    path_aliases = set()
    identifiers = set()
    for record in records:
        alias = record.path.casefold()
        if alias in path_aliases:
            raise EvidenceError(f"duplicate case-insensitive evidence path: {record.path}")
        if record.identifier in identifiers:
            raise EvidenceError(f"duplicate evidence identifier: {record.identifier}")
        path_aliases.add(alias)
        identifiers.add(record.identifier)
    indexed = [asdict(record) for record in records]
    content = {
        "format": "foamcad.release-evidence-chain",
        "version": 1,
        "algorithm": "sha256-binary-merkle-v1",
        "source_revision": revision,
        "records": indexed,
        "record_count": len(indexed),
        "root_sha256": _root_digest(records),
    }
    return {
        **content,
        "created_ns": time.time_ns(),
        "index_sha256": _digest_bytes(_canonical_json(content)),
        "status": "indexed",
    }


def write_index(path: str | Path, value: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + f".tmp-{os.getpid()}")
    with temporary.open("w", encoding="utf-8", newline="\n") as stream:
        json.dump(value, stream, indent=2, sort_keys=True)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def verify_index(root: str | Path, index: dict, *, reject_untracked_json: bool = False) -> dict:
    root = Path(root).resolve()
    failures = []
    if index.get("format") != "foamcad.release-evidence-chain" or index.get("version") != 1:
        failures.append("unsupported evidence-chain format or version")
    records_value = index.get("records")
    if not isinstance(records_value, list):
        raise EvidenceError("evidence-chain records must be a list")
    expected_content = {
        key: index.get(key)
        for key in (
            "format", "version", "algorithm", "source_revision", "records",
            "record_count", "root_sha256",
        )
    }
    if index.get("index_sha256") != _digest_bytes(_canonical_json(expected_content)):
        failures.append("index metadata digest mismatch")
    observed = []
    paths = set()
    identifiers = set()
    for position, raw in enumerate(records_value):
        if not isinstance(raw, dict):
            failures.append(f"record {position} is not an object")
            continue
        relative_text = raw.get("path")
        if not isinstance(relative_text, str):
            failures.append(f"record {position} has no path")
            continue
        relative = PurePosixPath(relative_text)
        if relative.is_absolute() or any(part in ("", ".", "..") for part in relative.parts):
            failures.append(f"unsafe indexed path: {relative_text!r}")
            continue
        alias = relative_text.casefold()
        identifier = raw.get("identifier")
        if alias in paths:
            failures.append(f"duplicate indexed path: {relative_text}")
            continue
        if identifier in identifiers:
            failures.append(f"duplicate indexed identifier: {identifier}")
            continue
        paths.add(alias)
        identifiers.add(identifier)
        path = root.joinpath(*relative.parts)
        try:
            record = _record(root, path)
        except EvidenceError as exc:
            failures.append(str(exc))
            continue
        observed.append(record)
        for field in ("identifier", "size", "sha256", "format", "status", "created_ns"):
            if raw.get(field) != getattr(record, field):
                failures.append(f"{relative_text}: {field} mismatch")
    observed.sort(key=lambda item: item.path.casefold())
    if index.get("record_count") != len(records_value):
        failures.append("record_count mismatch")
    if len(observed) == len(records_value) and index.get("root_sha256") != _root_digest(observed):
        failures.append("evidence Merkle root mismatch")
    untracked = []
    if reject_untracked_json:
        for path in root.rglob("*.json"):
            if path.is_file() and not path.is_symlink():
                relative = path.resolve().relative_to(root).as_posix()
                if relative.casefold() not in paths:
                    untracked.append(relative)
        if untracked:
            failures.append(f"untracked JSON evidence: {sorted(untracked)}")
    return {
        "format": "foamcad.release-evidence-chain-verification",
        "version": 1,
        "status": "pass" if not failures else "fail",
        "root": str(root),
        "expected_records": len(records_value),
        "verified_records": len(observed),
        "root_sha256": index.get("root_sha256", ""),
        "failures": failures,
        "untracked_json": sorted(untracked),
        "verified_ns": time.time_ns(),
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("create")
    create.add_argument("--root", type=Path, required=True)
    create.add_argument("--output", type=Path, required=True)
    create.add_argument("--revision", default="")
    create.add_argument("evidence", nargs="+", type=Path)
    verify = commands.add_parser("verify")
    verify.add_argument("--root", type=Path, required=True)
    verify.add_argument("--index", type=Path, required=True)
    verify.add_argument("--output", type=Path)
    verify.add_argument("--reject-untracked-json", action="store_true")
    args = parser.parse_args(argv)
    if args.command == "create":
        value = create_index(args.root, args.evidence, revision=args.revision)
        write_index(args.output, value)
        print(f"evidence chain: indexed ({value['record_count']} records, {value['root_sha256']})")
        return 0
    try:
        index = json.loads(args.index.read_text("utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise EvidenceError(f"cannot read evidence-chain index: {exc}") from exc
    result = verify_index(args.root, index, reject_untracked_json=args.reject_untracked_json)
    if args.output:
        write_index(args.output, result)
    print(f"evidence chain: {result['status']} ({result['verified_records']}/{result['expected_records']})")
    return 0 if result["status"] == "pass" else 2


if __name__ == "__main__":
    raise SystemExit(main())
