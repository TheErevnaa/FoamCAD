# SPDX-License-Identifier: LGPL-2.1-or-later
"""Create and verify a self-contained, content-addressed release evidence archive."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import stat
import time
from pathlib import Path

try:
    from release_protocol import atomic_json, digest_file, digest_value, summarize_failures
except ImportError:
    from .release_protocol import atomic_json, digest_file, digest_value, summarize_failures


class EvidenceArchiveError(RuntimeError):
    pass


MANIFEST_NAME = "manifest.json"
OBJECTS_DIR = "objects"
MAX_EVIDENCE_FILES = 10000
MAX_EVIDENCE_BYTES = 32 * 1024**3


def _regular_file(path: Path) -> bool:
    try:
        mode = path.lstat().st_mode
    except OSError:
        return False
    return stat.S_ISREG(mode) and not path.is_symlink()


def _logical_name(path: Path, used: set[str]) -> str:
    base = path.name
    if base.casefold() not in used:
        used.add(base.casefold())
        return base
    parent = path.parent.name or "evidence"
    candidate = f"{parent}--{base}"
    index = 2
    while candidate.casefold() in used:
        candidate = f"{parent}-{index}--{base}"
        index += 1
    used.add(candidate.casefold())
    return candidate


def _inspect_json(path: Path) -> dict:
    if path.suffix.casefold() != ".json":
        return {"json": False, "format": "", "version": None, "status": ""}
    try:
        value = json.loads(path.read_text("utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise EvidenceArchiveError(f"invalid JSON evidence {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise EvidenceArchiveError(f"JSON evidence must be an object: {path}")
    return {
        "json": True,
        "format": str(value.get("format", "")),
        "version": value.get("version"),
        "status": str(value.get("status", "")),
    }


def _copy_verified(source: Path, target: Path, expected: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.{os.getpid()}.tmp")
    try:
        with source.open("rb") as reader, temporary.open("xb") as writer:
            shutil.copyfileobj(reader, writer, length=1024 * 1024)
            writer.flush()
            os.fsync(writer.fileno())
        if digest_file(temporary) != expected:
            raise EvidenceArchiveError(f"copy digest mismatch: {source}")
        os.replace(temporary, target)
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def create(
    output: str | Path,
    evidence_paths: list[str | Path],
    *,
    candidate: str,
    revision: str,
    artifact_sha256: str,
) -> dict:
    output = Path(output).resolve()
    if output.exists() and any(output.iterdir()):
        raise EvidenceArchiveError(f"archive output must be new or empty: {output}")
    if not evidence_paths:
        raise EvidenceArchiveError("at least one evidence path is required")
    if len(evidence_paths) > MAX_EVIDENCE_FILES:
        raise EvidenceArchiveError("evidence file count exceeds safety limit")
    if not candidate or not revision or len(artifact_sha256) != 64:
        raise EvidenceArchiveError("candidate identity is incomplete")
    output.mkdir(parents=True, exist_ok=True)
    object_root = output / OBJECTS_DIR
    used_names: set[str] = set()
    entries = []
    total_bytes = 0
    seen_sources = set()
    for raw in evidence_paths:
        source = Path(raw).resolve()
        source_key = os.path.normcase(str(source))
        if source_key in seen_sources:
            raise EvidenceArchiveError(f"duplicate evidence source: {source}")
        seen_sources.add(source_key)
        if not _regular_file(source):
            raise EvidenceArchiveError(f"evidence is missing, non-regular, or symlinked: {source}")
        size = source.stat().st_size
        total_bytes += size
        if total_bytes > MAX_EVIDENCE_BYTES:
            raise EvidenceArchiveError("evidence byte count exceeds safety limit")
        sha256 = digest_file(source)
        logical_name = _logical_name(source, used_names)
        relative = f"{OBJECTS_DIR}/{sha256[:2]}/{sha256}"
        target = output / Path(relative)
        if target.exists():
            if not _regular_file(target) or digest_file(target) != sha256:
                raise EvidenceArchiveError(f"content object collision: {target}")
        else:
            _copy_verified(source, target, sha256)
        entries.append({
            "logical_name": logical_name,
            "source_name": source.name,
            "object": relative,
            "size": size,
            "sha256": sha256,
            **_inspect_json(source),
        })
    entries.sort(key=lambda item: item["logical_name"].casefold())
    content = {
        "format": "foamcad.evidence-archive",
        "version": 1,
        "candidate": candidate,
        "revision": revision,
        "artifact_sha256": artifact_sha256.lower(),
        "entry_count": len(entries),
        "total_bytes": total_bytes,
        "entries": entries,
    }
    manifest = {
        **content,
        "created_ns": time.time_ns(),
        "content_sha256": digest_value(content),
        "status": "sealed",
    }
    atomic_json(output / MANIFEST_NAME, manifest)
    verification = verify(output)
    if verification["status"] != "pass":
        raise EvidenceArchiveError(f"new archive failed self-verification: {verification['failures']}")
    return manifest


def verify(archive: str | Path) -> dict:
    archive = Path(archive).resolve()
    failures = []
    manifest_path = archive / MANIFEST_NAME
    try:
        manifest = json.loads(manifest_path.read_text("utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        return {
            "format": "foamcad.evidence-archive-verification", "version": 1,
            "archive": str(archive), "failures": [f"manifest unreadable: {exc}"], "status": "fail",
        }
    if not isinstance(manifest, dict) or manifest.get("format") != "foamcad.evidence-archive":
        failures.append("manifest format is invalid")
        manifest = manifest if isinstance(manifest, dict) else {}
    entries = manifest.get("entries")
    if not isinstance(entries, list):
        failures.append("manifest entries must be an array")
        entries = []
    if manifest.get("entry_count") != len(entries):
        failures.append("entry_count disagrees with entries")
    names = set()
    objects = set()
    total_bytes = 0
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            failures.append(f"entry {index} is not an object")
            continue
        name = str(entry.get("logical_name", ""))
        if not name or name.casefold() in names:
            failures.append(f"entry {index} has missing or duplicate logical name")
        names.add(name.casefold())
        sha256 = str(entry.get("sha256", ""))
        expected_relative = f"{OBJECTS_DIR}/{sha256[:2]}/{sha256}"
        relative = str(entry.get("object", ""))
        if relative != expected_relative:
            failures.append(f"entry {name!r} is not content-addressed")
            continue
        target = archive / Path(relative)
        try:
            target.relative_to(archive)
        except ValueError:
            failures.append(f"entry {name!r} escapes archive")
            continue
        if not _regular_file(target):
            failures.append(f"entry object missing or non-regular: {relative}")
            continue
        actual_size = target.stat().st_size
        if actual_size != entry.get("size"):
            failures.append(f"entry size mismatch: {name}")
        if digest_file(target) != sha256:
            failures.append(f"entry digest mismatch: {name}")
        total_bytes += actual_size
        objects.add(relative.casefold())
    if manifest.get("total_bytes") != total_bytes:
        failures.append("total_bytes disagrees with archived objects")
    content = {key: manifest.get(key) for key in (
        "format", "version", "candidate", "revision", "artifact_sha256",
        "entry_count", "total_bytes", "entries",
    )}
    if manifest.get("content_sha256") != digest_value(content):
        failures.append("manifest content digest mismatch")
    observed = set()
    object_root = archive / OBJECTS_DIR
    if object_root.exists():
        for path in object_root.rglob("*"):
            if path.is_symlink():
                failures.append(f"symlink in evidence object store: {path.relative_to(archive)}")
            elif path.is_file():
                observed.add(path.relative_to(archive).as_posix().casefold())
    unexpected = observed - objects
    if unexpected:
        failures.append(f"unreferenced objects in archive: {sorted(unexpected)}")
    result = {
        "format": "foamcad.evidence-archive-verification", "version": 1,
        "created_ns": time.time_ns(), "archive": str(archive),
        "manifest_sha256": digest_file(manifest_path),
        "entry_count": len(entries), "total_bytes": total_bytes,
        "failures": summarize_failures(failures), "status": "pass" if not failures else "fail",
    }
    result["verification_sha256"] = digest_value({key: value for key, value in result.items() if key != "created_ns"})
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    seal = sub.add_parser("create")
    seal.add_argument("--output", type=Path, required=True)
    seal.add_argument("--evidence", type=Path, action="append", required=True)
    seal.add_argument("--candidate", required=True)
    seal.add_argument("--revision", required=True)
    seal.add_argument("--artifact-sha256", required=True)
    check = sub.add_parser("verify")
    check.add_argument("--archive", type=Path, required=True)
    check.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    if args.command == "create":
        result = create(args.output, args.evidence, candidate=args.candidate,
                        revision=args.revision, artifact_sha256=args.artifact_sha256)
        print(f"evidence archive: sealed ({result['entry_count']} entries)")
        return 0
    result = verify(args.archive)
    if args.output:
        atomic_json(args.output, result)
    print(f"evidence archive verification: {result['status']}")
    return 0 if result["status"] == "pass" else 2


if __name__ == "__main__":
    raise SystemExit(main())
