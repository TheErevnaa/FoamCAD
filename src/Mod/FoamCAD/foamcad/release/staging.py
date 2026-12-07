# SPDX-License-Identifier: LGPL-2.1-or-later
"""Deterministic relocatable-runtime staging and ZIP bundle construction."""

from __future__ import annotations

import json
import os
import shutil
import stat
import tempfile
import zipfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable, Mapping, Sequence

from .model import Decision, ReleaseDataError, atomic_json, digest_file, digest_value, relative_path, utc_ns


class StagingError(ReleaseDataError):
    """A distribution stage is unsafe, ambiguous, or non-reproducible."""


@dataclass(frozen=True)
class StageRule:
    source: str
    destination: str
    executable: bool = False
    optional: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "source", relative_path(self.source, field_name="stage source"))
        object.__setattr__(self, "destination", relative_path(self.destination, field_name="stage destination"))


@dataclass(frozen=True)
class StageEntry:
    path: str
    sha256: str
    size: int
    executable: bool
    source: str

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class StagePlan:
    candidate_id: str
    source_revision: str
    profile: str
    rules: tuple[StageRule, ...]
    required_roots: tuple[str, ...] = ("bin", "Mod", "data")

    def __post_init__(self) -> None:
        if not self.candidate_id.strip() or not self.source_revision.strip() or not self.profile.strip():
            raise StagingError("candidate, revision, and profile are required")
        destinations = [item.destination.casefold() for item in self.rules]
        duplicates = sorted({item for item in destinations if destinations.count(item) > 1})
        if duplicates:
            raise StagingError(f"case-folded duplicate stage destinations: {duplicates}")
        for root in self.required_roots:
            relative_path(root, field_name="required root")


def _contained(root: Path, relative: str) -> Path:
    target = (root / relative).resolve()
    try:
        target.relative_to(root.resolve())
    except ValueError as exc:
        raise StagingError(f"path escapes controlled root: {relative}") from exc
    return target


def _safe_source(root: Path, relative: str) -> Path:
    """Resolve a stage input while rejecting links at every path component."""
    root = root.resolve()
    lexical = root / relative
    cursor = root
    for component in Path(relative).parts:
        cursor = cursor / component
        if cursor.is_symlink():
            raise StagingError(f"symbolic links are forbidden in runtime stages: {relative}")
    resolved = lexical.resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise StagingError(f"stage source escapes controlled root: {relative}") from exc
    return resolved


def _copy_file(source: Path, destination: Path, executable: bool) -> None:
    if source.is_symlink():
        raise StagingError(f"symbolic links are forbidden in runtime stages: {source}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary_name = tempfile.mkstemp(
        prefix=f".{destination.name}.",
        suffix=".tmp",
        dir=str(destination.parent),
    )
    os.close(handle)
    temporary = Path(temporary_name)
    try:
        shutil.copyfile(source, temporary)
        mode = 0o755 if executable else 0o644
        os.chmod(temporary, mode)
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)


def build_stage(plan: StagePlan, source_root: Path, stage_root: Path) -> dict:
    source_root = source_root.resolve()
    stage_root = stage_root.resolve()
    if not source_root.is_dir():
        raise StagingError(f"source root does not exist: {source_root}")
    if source_root == stage_root or source_root in stage_root.parents:
        raise StagingError("stage root must not be inside source root")
    if stage_root.exists() and any(stage_root.iterdir()):
        raise StagingError("stage root must be absent or empty")
    stage_root.mkdir(parents=True, exist_ok=True)
    entries = []
    try:
        for rule in sorted(plan.rules, key=lambda item: item.destination.casefold()):
            source = _safe_source(source_root, rule.source)
            destination = _contained(stage_root, rule.destination)
            if not source.is_file():
                if rule.optional:
                    continue
                raise StagingError(f"required stage source is missing: {rule.source}")
            _copy_file(source, destination, rule.executable)
            if digest_file(destination) != digest_file(source):
                raise StagingError(f"copied bytes do not match source: {rule.source}")
            entries.append(StageEntry(
                rule.destination,
                digest_file(destination),
                destination.stat().st_size,
                rule.executable,
                rule.source,
            ))
        present_roots = {item.path.split("/", 1)[0] for item in entries}
        missing_roots = set(plan.required_roots) - present_roots
        if missing_roots:
            raise StagingError(f"stage lacks required roots: {sorted(missing_roots)}")
        body = {
            "format": "foamcad.runtime-stage",
            "version": 1,
            "candidate_id": plan.candidate_id,
            "source_revision": plan.source_revision,
            "profile": plan.profile,
            "entries": [item.to_dict() for item in entries],
            "content_root_sha256": digest_value([(item.path, item.sha256) for item in entries]),
            "created_ns": utc_ns(),
        }
        manifest = body | {"manifest_sha256": digest_value(body)}
        atomic_json(stage_root / "runtime-manifest.json", manifest)
        return manifest
    except Exception:
        # A failed stage is never reused. Remove only the exact controlled root.
        shutil.rmtree(stage_root, ignore_errors=True)
        raise


def verify_stage(stage_root: Path, *, reject_untracked: bool = True) -> tuple[str, ...]:
    stage_root = stage_root.resolve()
    manifest_path = stage_root / "runtime-manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text("utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        return (f"runtime manifest unreadable: {exc}",)
    failures = []
    body = {key: value for key, value in manifest.items() if key != "manifest_sha256"}
    if manifest.get("manifest_sha256") != digest_value(body):
        failures.append("runtime manifest digest mismatch")
    declared = set()
    roots = []
    folded = set()
    for entry in manifest.get("entries", []):
        try:
            relative = relative_path(entry["path"])
            if relative.casefold() in folded:
                failures.append(f"case-folded duplicate: {relative}")
                continue
            folded.add(relative.casefold())
            declared.add(relative)
            path = _contained(stage_root, relative)
            if path.is_symlink():
                failures.append(f"symbolic link: {relative}")
            elif not path.is_file():
                failures.append(f"missing: {relative}")
            elif path.stat().st_size != entry["size"] or digest_file(path) != entry["sha256"]:
                failures.append(f"changed: {relative}")
            roots.append((relative, entry["sha256"]))
        except (KeyError, TypeError, ReleaseDataError) as exc:
            failures.append(f"invalid entry: {exc}")
    if manifest.get("content_root_sha256") != digest_value(roots):
        failures.append("runtime content root mismatch")
    if reject_untracked and stage_root.is_dir():
        actual = {
            item.relative_to(stage_root).as_posix()
            for item in stage_root.rglob("*")
            if item.is_file() and item.name != "runtime-manifest.json"
        }
        for relative in sorted(actual - declared):
            failures.append(f"untracked: {relative}")
    return tuple(failures)


def reproducibility(left: Mapping, right: Mapping) -> tuple[str, ...]:
    failures = []
    for field in ("candidate_id", "source_revision", "profile", "content_root_sha256"):
        if left.get(field) != right.get(field):
            failures.append(f"{field} differs")
    left_entries = {item["path"]: item["sha256"] for item in left.get("entries", [])}
    right_entries = {item["path"]: item["sha256"] for item in right.get("entries", [])}
    for relative in sorted(set(left_entries) | set(right_entries)):
        if left_entries.get(relative) != right_entries.get(relative):
            failures.append(f"artifact differs: {relative}")
    return tuple(failures)


ZIP_EPOCH = (1980, 1, 1, 0, 0, 0)


def build_zip(stage_root: Path, output: Path, *, compression: int = 9) -> dict:
    failures = verify_stage(stage_root)
    if failures:
        raise StagingError("cannot package invalid stage: " + "; ".join(failures))
    if output.exists():
        raise StagingError("ZIP output already exists")
    stage_root = stage_root.resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary_name = tempfile.mkstemp(prefix=f".{output.name}.", suffix=".tmp", dir=output.parent)
    os.close(handle)
    temporary = Path(temporary_name)
    try:
        members = sorted(
            (item for item in stage_root.rglob("*") if item.is_file()),
            key=lambda item: item.relative_to(stage_root).as_posix(),
        )
        with zipfile.ZipFile(
            temporary,
            "w",
            compression=zipfile.ZIP_DEFLATED,
            compresslevel=compression,
            strict_timestamps=True,
        ) as archive:
            for path in members:
                relative = path.relative_to(stage_root).as_posix()
                info = zipfile.ZipInfo(relative, ZIP_EPOCH)
                info.compress_type = zipfile.ZIP_DEFLATED
                info.create_system = 3
                executable = bool(path.stat().st_mode & stat.S_IXUSR)
                info.external_attr = ((0o755 if executable else 0o644) & 0xFFFF) << 16
                info.flag_bits |= 0x800
                archive.writestr(info, path.read_bytes(), compress_type=zipfile.ZIP_DEFLATED, compresslevel=compression)
        os.replace(temporary, output)
    finally:
        temporary.unlink(missing_ok=True)
    invalid_members = False
    with zipfile.ZipFile(output, "r") as archive:
        names = archive.namelist()
        invalid_members = names != sorted(names) or len(names) != len(set(name.casefold() for name in names))
    if invalid_members:
        output.unlink(missing_ok=True)
        raise StagingError("ZIP member order or case uniqueness is invalid")
    return {
        "format": "foamcad.zip-bundle",
        "version": 1,
        "path": output.name,
        "sha256": digest_file(output),
        "size": output.stat().st_size,
        "members": len(names),
        "source_manifest_sha256": digest_file(stage_root / "runtime-manifest.json"),
        "created_ns": utc_ns(),
    }


def verify_zip(path: Path, *, maximum_members: int = 100_000, maximum_expanded_bytes: int = 64 * 1024**3) -> tuple[str, ...]:
    failures = []
    try:
        with zipfile.ZipFile(path, "r") as archive:
            members = archive.infolist()
            if len(members) > maximum_members:
                failures.append("ZIP has too many members")
            total = 0
            folded = set()
            previous = ""
            for info in members:
                try:
                    relative = relative_path(info.filename)
                except ReleaseDataError as exc:
                    failures.append(f"unsafe ZIP member: {exc}")
                    continue
                if relative < previous:
                    failures.append("ZIP members are not sorted")
                previous = relative
                if relative.casefold() in folded:
                    failures.append(f"case-folded ZIP duplicate: {relative}")
                folded.add(relative.casefold())
                if info.is_dir():
                    failures.append(f"explicit directory member is forbidden: {relative}")
                total += info.file_size
                if info.file_size < 0 or total > maximum_expanded_bytes:
                    failures.append("ZIP expanded size exceeds policy")
                    break
                with archive.open(info, "r") as stream:
                    while stream.read(1024 * 1024):
                        pass
            bad = archive.testzip()
            if bad:
                failures.append(f"ZIP CRC failure: {bad}")
    except (OSError, zipfile.BadZipFile, RuntimeError) as exc:
        failures.append(f"ZIP unreadable: {exc}")
    return tuple(sorted(set(failures)))
