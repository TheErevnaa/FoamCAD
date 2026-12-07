# SPDX-License-Identifier: LGPL-2.1-or-later
"""Clean-source baseline capture without invoking version-control tools.

Command execution belongs to the Distribution layer.  This module consumes
captured, reviewable VCS output and turns it into a fail-closed attestation.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable, Mapping, Sequence

from .model import ReleaseDataError, digest_file, digest_value, relative_path, sha256_text, utc_ns


class BaselineError(ReleaseDataError):
    """Source state cannot be bound to a clean release baseline."""


@dataclass(frozen=True)
class SourceEntry:
    path: str
    sha256: str
    size: int

    def __post_init__(self) -> None:
        object.__setattr__(self, "path", relative_path(self.path))
        object.__setattr__(self, "sha256", sha256_text(self.sha256))
        if self.size < 0:
            raise BaselineError("source size cannot be negative")


@dataclass(frozen=True)
class VcsState:
    revision: str
    branch: str
    porcelain_v2: tuple[str, ...]
    captured_ns: int

    @property
    def dirty_records(self) -> tuple[str, ...]:
        return tuple(line for line in self.porcelain_v2 if line and not line.startswith("# "))

    @property
    def clean(self) -> bool:
        return not self.dirty_records

    def to_dict(self) -> dict:
        return asdict(self) | {"clean": self.clean, "dirty_count": len(self.dirty_records)}


def parse_porcelain_v2(text: str, *, revision: str, captured_ns: int | None = None) -> VcsState:
    if not revision or any(char not in "0123456789abcdef" for char in revision) or len(revision) < 7:
        raise BaselineError("revision must be a lowercase hexadecimal object id")
    lines = tuple(line.rstrip("\r") for line in text.splitlines() if line.strip())
    branch = "detached"
    for line in lines:
        if line.startswith("# branch.head "):
            branch = line.removeprefix("# branch.head ").strip()
    return VcsState(revision, branch, lines, captured_ns or utc_ns())


def inventory_source(root: Path, paths: Iterable[str]) -> tuple[SourceEntry, ...]:
    root = root.resolve()
    entries = []
    folded = set()
    for raw in sorted(set(paths)):
        relative = relative_path(raw)
        if relative.casefold() in folded:
            raise BaselineError(f"case-folded source collision: {relative}")
        folded.add(relative.casefold())
        target = (root / relative).resolve()
        try:
            target.relative_to(root)
        except ValueError as exc:
            raise BaselineError(f"source escaped root: {relative}") from exc
        if not target.is_file():
            raise BaselineError(f"tracked source is missing: {relative}")
        entries.append(SourceEntry(relative, digest_file(target), target.stat().st_size))
    return tuple(entries)


def attest(
    vcs: VcsState,
    entries: Sequence[SourceEntry],
    *,
    submodules: Mapping[str, str] | None = None,
) -> dict:
    if not vcs.clean:
        raise BaselineError(f"source is dirty ({len(vcs.dirty_records)} records)")
    if not entries:
        raise BaselineError("source inventory cannot be empty")
    if len({item.path for item in entries}) != len(entries):
        raise BaselineError("source inventory contains duplicate paths")
    modules = dict(sorted((submodules or {}).items()))
    for path, revision in modules.items():
        relative_path(path)
        if not revision or any(char not in "0123456789abcdef" for char in revision):
            raise BaselineError(f"invalid submodule revision for {path}")
    inventory = [asdict(item) for item in sorted(entries, key=lambda item: item.path)]
    body = {
        "format": "foamcad.source-baseline",
        "version": 1,
        "revision": vcs.revision,
        "branch": vcs.branch,
        "vcs": vcs.to_dict(),
        "entries": inventory,
        "submodules": modules,
        "source_root_sha256": digest_value([(item.path, item.sha256) for item in entries]),
        "captured_ns": utc_ns(),
    }
    return body | {"attestation_sha256": digest_value(body)}


def compare(left: Mapping, right: Mapping) -> tuple[str, ...]:
    failures = []
    for field in ("revision", "source_root_sha256", "submodules"):
        if left.get(field) != right.get(field):
            failures.append(f"{field} differs")
    left_entries = {item["path"]: (item["sha256"], item["size"]) for item in left.get("entries", [])}
    right_entries = {item["path"]: (item["sha256"], item["size"]) for item in right.get("entries", [])}
    for path in sorted(set(left_entries) | set(right_entries)):
        if path not in left_entries:
            failures.append(f"added: {path}")
        elif path not in right_entries:
            failures.append(f"removed: {path}")
        elif left_entries[path] != right_entries[path]:
            failures.append(f"changed: {path}")
    return tuple(failures)
