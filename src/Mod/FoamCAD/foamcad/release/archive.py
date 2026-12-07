# SPDX-License-Identifier: LGPL-2.1-or-later
"""Deterministic release-archive manifest and offline verification."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable, Sequence

from .model import ReleaseDataError, atomic_json, digest_file, digest_value, relative_path, utc_ns


class ArchiveError(ReleaseDataError):
    """Release archive cannot be safely sealed or verified."""


@dataclass(frozen=True)
class ArchiveEntry:
    path: str
    sha256: str
    size: int
    media_type: str

    def to_dict(self) -> dict:
        return asdict(self)


def build_manifest(root: Path, *, candidate_id: str, exclude: Iterable[str] = ()) -> dict:
    root = root.resolve()
    excluded = set(exclude)
    entries = []
    folded = set()
    for path in sorted(item for item in root.rglob("*") if item.is_file()):
        relative = path.relative_to(root).as_posix()
        if relative in excluded or relative == "archive-manifest.json":
            continue
        if relative.casefold() in folded:
            raise ArchiveError(f"case-folded duplicate archive path: {relative}")
        folded.add(relative.casefold())
        suffix = path.suffix.lower()
        media = "application/json" if suffix == ".json" else (
            "text/markdown" if suffix == ".md" else "application/octet-stream"
        )
        entries.append(ArchiveEntry(relative_path(relative), digest_file(path), path.stat().st_size, media))
    body = {
        "format": "foamcad.release-archive", "version": 1,
        "candidate_id": candidate_id, "created_ns": utc_ns(),
        "entries": [item.to_dict() for item in entries],
    }
    return body | {
        "content_root_sha256": digest_value([(item.path, item.sha256) for item in entries]),
        "manifest_sha256": digest_value(body),
    }


def seal(root: Path, *, candidate_id: str) -> Path:
    path = root / "archive-manifest.json"
    if path.exists():
        raise ArchiveError("archive is already sealed")
    atomic_json(path, build_manifest(root, candidate_id=candidate_id))
    return path


def verify(root: Path, *, reject_untracked: bool = True) -> tuple[str, ...]:
    path = root / "archive-manifest.json"
    try:
        manifest = json.loads(path.read_text("utf-8"))
    except Exception as exc:  # noqa: BLE001
        return (f"manifest unreadable: {exc}",)
    errors = []
    body = {key: value for key, value in manifest.items() if key not in {"manifest_sha256", "content_root_sha256"}}
    if manifest.get("manifest_sha256") != digest_value(body):
        errors.append("manifest digest mismatch")
    declared = set()
    roots = []
    for entry in manifest.get("entries", []):
        try:
            relative = relative_path(entry["path"])
            declared.add(relative)
            target = root / relative
            if not target.is_file():
                errors.append(f"missing: {relative}")
            elif target.stat().st_size != entry["size"] or digest_file(target) != entry["sha256"]:
                errors.append(f"changed: {relative}")
            roots.append((relative, entry["sha256"]))
        except Exception as exc:  # noqa: BLE001
            errors.append(f"invalid entry: {exc}")
    if manifest.get("content_root_sha256") != digest_value(roots):
        errors.append("content root mismatch")
    if reject_untracked:
        actual = {
            item.relative_to(root).as_posix() for item in root.rglob("*")
            if item.is_file() and item.name != "archive-manifest.json"
        }
        for extra in sorted(actual - declared):
            errors.append(f"untracked: {extra}")
    return tuple(errors)
