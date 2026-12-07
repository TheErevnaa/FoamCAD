# SPDX-License-Identifier: LGPL-2.1-or-later
"""Approved-root path validation for worker staging (Master Plan §21.1).

§21.1 states two filesystem rules for automation:

    Validate all filesystem paths.
    Restrict workers to project and approved temporary directories.

The second rule is only as strong as the first, and "validate" here cannot
mean ``os.path.abspath`` plus a ``startswith``. The attacks this module is
written against, in the order they are usually discovered:

  * ``..`` traversal, including after separator normalisation
    (``a/../../b``, ``a\\..\\..\\b`` -- Windows accepts both separators);
  * absolute paths and drive-relative paths (``C:out``, which is *not*
    ``C:\\out`` and resolves against the drive's current directory);
  * UNC and device namespace prefixes (``\\\\server\\share``, ``\\\\?\\C:``);
  * a symlink or NTFS junction planted *inside* an approved root that points
    out of it -- ``Path.resolve()`` follows it, so a naive containment check
    on the resolved path passes while the write lands outside;
  * a symlink planted at an *intermediate* directory, so the leaf looks
    ordinary;
  * NTFS alternate data streams (``file.txt:hidden``), which bypass a
    suffix allowlist and are invisible to a directory listing;
  * Windows reserved device names (``CON``, ``NUL``, ``COM1``, and the same
    names with any extension), which open a device instead of a file;
  * trailing dots and spaces, which Windows silently strips, so ``evil.exe. ``
    and ``evil.exe`` are the same file but not the same string.

The policy is fail-closed and *component-wise*: every segment of a relative
path is checked as a name before the filesystem is touched, then every
existing ancestor is checked for a link/reparse point, and only then is the
result compared against the root. A check that consults the filesystem once
and trusts the answer is a TOCTOU bug; :func:`ApprovedRoots.verify_existing`
exists so a caller can re-verify immediately before use.
"""

from __future__ import annotations

import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Iterable, Iterator, Sequence


class PathPolicyError(ValueError):
    """A path is outside policy and must not be opened, read, or written."""


#: Windows opens these as devices no matter which directory is named, and the
#: match is on the stem, so ``COM1.txt`` is still ``COM1``.
_RESERVED_NAMES = frozenset(
    {"con", "prn", "aux", "nul", "conin$", "conout$"}
    | {f"com{index}" for index in range(1, 10)}
    | {f"lpt{index}" for index in range(1, 10)}
)

#: Segment characters that are either illegal on NTFS or ambiguous enough that
#: accepting them would make the rest of this module's reasoning unsound.
_FORBIDDEN_CHARACTERS = re.compile(r'[\x00-\x1f\x7f<>:"|?*]')

_MAX_SEGMENT = 255
_MAX_SEGMENTS = 64
_MAX_TOTAL = 4096


def _is_reparse_point(path: Path) -> bool:
    """True for POSIX symlinks and for NTFS symlinks, junctions and mount points.

    ``os.path.islink`` reports NTFS symlinks but historically not junctions,
    and a junction redirects exactly as effectively. The file-attribute test
    is the one that covers both.
    """
    try:
        info = path.lstat()
    except (OSError, ValueError):
        return False
    if stat.S_ISLNK(info.st_mode):
        return True
    attributes = getattr(info, "st_file_attributes", 0)
    reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return bool(attributes & reparse)


def validate_segment(segment: str, *, field_name: str = "path segment") -> str:
    """Validate one path component in isolation, before any filesystem access."""
    if not segment:
        raise PathPolicyError(f"{field_name} is empty")
    if len(segment) > _MAX_SEGMENT:
        raise PathPolicyError(f"{field_name} exceeds {_MAX_SEGMENT} characters")
    if segment in {".", ".."}:
        raise PathPolicyError(f"{field_name} is a traversal segment: {segment!r}")
    match = _FORBIDDEN_CHARACTERS.search(segment)
    if match:
        raise PathPolicyError(
            f"{field_name} contains a forbidden character "
            f"{match.group(0)!r}: {segment!r}"
        )
    if segment[-1] in {".", " "} or segment[0] == " ":
        raise PathPolicyError(
            f"{field_name} has a leading/trailing dot or space, which Windows "
            f"strips: {segment!r}"
        )
    stem = segment.split(".", 1)[0].casefold()
    if stem in _RESERVED_NAMES or segment.casefold() in _RESERVED_NAMES:
        raise PathPolicyError(f"{field_name} is a reserved device name: {segment!r}")
    return segment


def validate_relative(value: object, *, field_name: str = "path") -> str:
    """Normalise and validate an untrusted relative path to POSIX form.

    Accepts either separator, rejects everything in this module's docstring,
    and never touches the filesystem: this is the check that must pass before
    a path is joined to an approved root.
    """
    text = str(value)
    if not text:
        raise PathPolicyError(f"{field_name} is empty")
    if len(text) > _MAX_TOTAL:
        raise PathPolicyError(f"{field_name} exceeds {_MAX_TOTAL} characters")
    if "\x00" in text:
        raise PathPolicyError(f"{field_name} contains NUL")
    if text.startswith(("\\\\", "//")):
        raise PathPolicyError(f"{field_name} is a UNC or device path: {text!r}")
    normalised = text.replace("\\", "/")
    if normalised.startswith("/"):
        raise PathPolicyError(f"{field_name} is absolute: {text!r}")
    segments = normalised.split("/")
    if len(segments) > _MAX_SEGMENTS:
        raise PathPolicyError(f"{field_name} has more than {_MAX_SEGMENTS} segments")
    for segment in segments:
        validate_segment(segment, field_name=field_name)
    # A drive-relative path such as ``C:out`` would already have been caught by
    # the forbidden-character test (``:``); assert it rather than assume it.
    candidate = PurePosixPath(normalised)
    if candidate.is_absolute():
        raise PathPolicyError(f"{field_name} is absolute after normalisation: {text!r}")
    return candidate.as_posix()


def _ancestors(root: Path, relative: str) -> Iterator[Path]:
    current = root
    for segment in PurePosixPath(relative).parts:
        current = current / segment
        yield current


@dataclass(frozen=True)
class ApprovedRoots:
    """The project and temporary directories a worker may touch (§21.1).

    Roots are resolved once at construction. A root that is itself reached
    through a symlink is accepted -- the *resolved* form becomes the root, so
    later containment comparisons are consistent -- but nothing beneath a root
    may redirect outside it.
    """

    roots: tuple[Path, ...]

    def __init__(self, roots: Iterable[Path]):
        resolved: list[Path] = []
        for item in roots:
            path = Path(item).resolve()
            if not path.is_dir():
                raise PathPolicyError(f"approved root is not a directory: {path}")
            if _is_reparse_point(Path(item)) and Path(item).resolve() != path:
                raise PathPolicyError(f"approved root is a link: {item}")
            resolved.append(path)
        if not resolved:
            raise PathPolicyError("at least one approved root is required")
        # A root nested inside another root would make containment ambiguous
        # for cleanup and quota accounting; reject rather than pick a winner.
        for outer in resolved:
            for inner in resolved:
                if outer is not inner and _within(inner, outer):
                    raise PathPolicyError(
                        f"approved root {inner} is nested inside approved root {outer}"
                    )
        object.__setattr__(self, "roots", tuple(sorted(set(resolved), key=str)))

    def root_for(self, path: Path) -> Path:
        """Return the approved root containing ``path``, or raise."""
        candidate = Path(path)
        resolved = candidate.resolve()
        for root in self.roots:
            if _within(resolved, root):
                return root
        raise PathPolicyError(f"path is outside every approved root: {path}")

    def contains(self, path: Path) -> bool:
        try:
            self.root_for(path)
            return True
        except PathPolicyError:
            return False

    def resolve_within(
        self,
        root: Path,
        relative: object,
        *,
        field_name: str = "path",
        must_exist: bool = False,
        allow_missing_parents: bool = True,
    ) -> Path:
        """Join ``relative`` under ``root`` with the full policy applied.

        Returns the *unresolved* joined path (so the caller writes to the name
        it asked for) after proving that the name is safe, that no existing
        ancestor redirects, and that the resolved result stays inside ``root``.
        """
        root = Path(root).resolve()
        if root not in self.roots and not any(_within(root, item) for item in self.roots):
            raise PathPolicyError(f"staging root is not approved: {root}")
        safe = validate_relative(relative, field_name=field_name)
        target = root / safe
        for ancestor in _ancestors(root, safe):
            if _is_reparse_point(ancestor):
                raise PathPolicyError(
                    f"{field_name} traverses a symlink or junction: {ancestor}"
                )
            if ancestor != target and ancestor.exists() and not ancestor.is_dir():
                raise PathPolicyError(
                    f"{field_name} traverses a non-directory: {ancestor}"
                )
            if not ancestor.exists() and not allow_missing_parents and ancestor != target:
                raise PathPolicyError(f"{field_name} parent does not exist: {ancestor}")
        # ``strict=False`` resolves what exists and appends the rest verbatim,
        # which is what we want: a missing leaf is legal for an output.
        if not _within(target.resolve(), root):
            raise PathPolicyError(f"{field_name} escapes the approved root: {relative!r}")
        if must_exist and not target.exists():
            raise PathPolicyError(f"{field_name} does not exist: {target}")
        return target

    def verify_existing(self, path: Path, *, field_name: str = "path") -> Path:
        """Re-verify an existing path immediately before use (TOCTOU guard)."""
        candidate = Path(path)
        if _is_reparse_point(candidate):
            raise PathPolicyError(f"{field_name} is a symlink or junction: {candidate}")
        root = self.root_for(candidate)
        parent = candidate.parent
        while parent != root and _within(parent, root):
            if _is_reparse_point(parent):
                raise PathPolicyError(f"{field_name} has a linked ancestor: {parent}")
            parent = parent.parent
        return candidate

    def to_dict(self) -> dict:
        return {"roots": [item.as_posix() for item in self.roots]}


def _within(path: Path, root: Path) -> bool:
    try:
        Path(path).relative_to(Path(root))
        return True
    except ValueError:
        return False


def assert_tree_is_link_free(root: Path) -> tuple[str, ...]:
    """Walk ``root`` and raise if any entry is a symlink, junction, or hardlink.

    Used before a staged tree is published: a link inside a published artifact
    would make the artifact's digest a statement about a file the publisher
    never inspected. Returns the relative paths of the regular files found.
    """
    root = Path(root).resolve()
    if not root.is_dir():
        raise PathPolicyError(f"tree root is not a directory: {root}")
    found: list[str] = []
    for current, directories, files in os.walk(root):
        here = Path(current)
        for name in list(directories):
            if _is_reparse_point(here / name):
                raise PathPolicyError(f"directory link inside tree: {here / name}")
        for name in files:
            path = here / name
            if _is_reparse_point(path):
                raise PathPolicyError(f"file link inside tree: {path}")
            try:
                links = path.stat().st_nlink
            except OSError:
                links = 1
            if links > 1:
                raise PathPolicyError(f"hard-linked file inside tree: {path}")
            found.append(path.relative_to(root).as_posix())
    return tuple(sorted(found))


def directory_usage(root: Path) -> tuple[int, int]:
    """Return ``(bytes, files)`` for a tree, counting only real regular files.

    Links are *not* followed and *not* counted: a symlink's target may live
    outside the tree, so following one would let a worker understate its own
    footprint by pointing at a file it did not write. ``lstat`` is the whole
    point -- ``Path.stat()`` on a link reports the target's size.
    """
    root = Path(root)
    if not root.is_dir():
        return 0, 0
    total = 0
    count = 0
    for current, directories, files in os.walk(root):
        here = Path(current)
        # Do not descend through a junction or symlink: the tree below it is
        # not this tree, and its bytes are not this job's bytes.
        directories[:] = [
            name for name in directories if not _is_reparse_point(here / name)
        ]
        for name in files:
            path = here / name
            if _is_reparse_point(path):
                continue
            try:
                total += path.lstat().st_size
            except OSError:
                continue
            count += 1
    return total, count


def enforce_quota(root: Path, maximum_bytes: int, *, field_name: str = "output") -> tuple[int, int]:
    """Refuse a tree larger than ``maximum_bytes`` (§15.7 limits, §21.1).

    A wall clock and a memory ceiling do not bound what a worker writes: a job
    that streams to disk until the volume is full is inside every other limit
    the whole time. This is the disk-shaped one, and it is checked *before* a
    tree is inventoried or published so an over-quota result never becomes a
    revision.
    """
    used, files = directory_usage(root)
    if used > int(maximum_bytes):
        raise PathPolicyError(
            f"{field_name} quota exceeded: {used} bytes in {files} files "
            f"exceeds the {int(maximum_bytes)} byte limit"
        )
    return used, files


def approved_from(project: Path, temporary: Path) -> ApprovedRoots:
    """The §21.1 default: the project directory and one approved temp directory."""
    return ApprovedRoots((project, temporary))


def relative_paths(root: Path, paths: Sequence[Path]) -> tuple[str, ...]:
    root = Path(root).resolve()
    return tuple(sorted(Path(item).resolve().relative_to(root).as_posix() for item in paths))
