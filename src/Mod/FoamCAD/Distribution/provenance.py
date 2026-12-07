# SPDX-License-Identifier: LGPL-2.1-or-later
"""Canonical FoamCAD build-provenance record.

Closure plan Phase 0 action 8 requires that build provenance carry "source
revision, dirty state, matrix hash, and corpus revision", and action 7 requires
that "release builds refuse a dirty worktree unless explicitly marked
developer-only". Both are answered here, in one record, because splitting them
is how provenance rots: a revision recorded without the dirty flag beside it
names a commit that never produced the artifact.

Design commitments, each of which exists because its absence has already cost
this programme evidence:

  * **A record identifies the source, not the wish.** ``source_revision`` is
    the full 40-character object id (an abbreviated id is ambiguous across a
    growing history), paired with the tree id, the branch, and the commit
    epoch. ``SOURCE_DATE_EPOCH`` is honoured when set, so a reproducible build
    stamps the commit time rather than the wall clock.

  * **Dirt is recorded, never hidden.** A developer build of a dirty tree is
    legitimate and produces ``dirty: true`` plus the actual porcelain entries.
    A *production* build of a dirty tree is not legitimate and is refused —
    at capture, and again at validation, so a hand-edited record cannot smuggle
    ``production: true`` past a reader.

  * **The inputs are hashed, not named.** The capability matrix contributes its
    digest and its row count; the certification corpus contributes a tree
    digest, a file count, a byte count, its own last-touching revision, and its
    own dirty flag. A record that merely said "corpus present" would let a
    silently edited corpus reproduce a stale result.

  * **The whole record is digested.** ``record_digest`` is a SHA-256 over the
    canonical serialization of every other field, so downstream evidence can
    cite provenance by identity and a mutation is detectable.

Serialization is the canonical JSON of ``foamcad.release.model`` — sorted keys,
no NaN, atomic replace — because provenance shares a trust boundary with the
release evidence that quotes it, and two JSON dialects in one boundary is one
too many.

Usage:
    python Distribution/provenance.py capture --profile standard
    python Distribution/provenance.py capture --profile worker --production
    python Distribution/provenance.py verify --input build/release/build-provenance.json
"""

from __future__ import annotations

import argparse
import os
import platform
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence


def _bootstrap() -> None:
    module = Path(__file__).resolve().parents[1]
    if str(module) not in sys.path:
        sys.path.insert(0, str(module))


_bootstrap()

from foamcad.release.model import (  # noqa: E402
    ReleaseDataError,
    canonical_bytes,
    digest_file,
    digest_value,
    load_json,
    atomic_json,
)

FORMAT = "foamcad.build-provenance"
VERSION = 1

#: The three shipped build profiles (Master Plan 19.5). "Advanced" and
#: "Developer" are *modes* within Standard or Full, not separate artifacts, so
#: they are deliberately not profiles here.
PROFILES = ("standard", "full", "worker")

#: Phase 0 exit criterion: "Plan/source/build matrices are identical: expected
#: current count 127 operations". Recorded as data, asserted by verify_build.
EXPECTED_MATRIX_ROWS = 127

_FULL_REVISION = re.compile(r"^[0-9a-f]{40}$")
_ANY_REVISION = re.compile(r"^[0-9a-f]{7,40}$|^unknown$")
_VERSION = re.compile(r"^[0-9]+(\.[0-9]+){1,3}([A-Za-z0-9.+-]*)$")

#: Directories that are build output or scratch and must not perturb the digest
#: of a *source* corpus. Kept small and explicit: a broad ignore list is how a
#: tree digest quietly stops covering the thing it claims to cover.
_CORPUS_SKIP_DIRS = frozenset({"__pycache__", ".git", ".pytest_cache", ".mypy_cache"})
_CORPUS_SKIP_SUFFIXES = frozenset({".pyc", ".pyo", ".tmp"})


class ProvenanceError(ReleaseDataError):
    """Build provenance is missing, malformed, or dishonest."""


# --------------------------------------------------------------------------
# git


def git(root: Path, *args: str, timeout: int = 60) -> str:
    """Run one git command in *root*, returning stripped stdout ("" on failure).

    Provenance capture must never abort because git is absent or the tree is
    not a repository — an unknown revision is a *recordable* fact, and the
    production gate below is what refuses to ship it. Only genuinely broken
    invocations are swallowed; the caller sees "" and records "unknown".
    """
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    if proc.returncode != 0:
        return ""
    return (proc.stdout or "").strip()


def _porcelain(root: Path, *paths: str) -> tuple[str, ...]:
    raw = git(root, "status", "--porcelain", "--untracked-files=all", "--", *paths)
    if not raw:
        return ()
    return tuple(line.rstrip() for line in raw.splitlines() if line.strip())


@dataclass(frozen=True)
class GitState:
    """The committed identity of a working tree, plus its deviation from it."""

    revision: str
    tree: str
    branch: str
    url: str
    committed_epoch: int
    dirty: bool
    dirty_entries: tuple[str, ...]

    @classmethod
    def capture(cls, root: Path, *, max_entries: int = 400) -> "GitState":
        revision = git(root, "rev-parse", "HEAD").lower() or "unknown"
        if not _ANY_REVISION.fullmatch(revision):
            revision = "unknown"
        tree = git(root, "rev-parse", "HEAD^{tree}").lower()
        branch = git(root, "rev-parse", "--abbrev-ref", "HEAD")
        url = git(root, "config", "--get", "remote.origin.url")
        raw_epoch = git(root, "show", "-s", "--format=%ct", "HEAD")
        try:
            committed = int(raw_epoch)
        except ValueError:
            committed = 0
        entries = _porcelain(root)
        return cls(
            revision=revision,
            tree=tree if _FULL_REVISION.fullmatch(tree) else "",
            branch=branch or "",
            url=url or "",
            committed_epoch=committed,
            dirty=bool(entries),
            # Truncation is bounded and *announced* rather than silent: the
            # dirty flag above is the load-bearing fact, the list is diagnostic.
            dirty_entries=entries[:max_entries]
            + (
                (f"... {len(entries) - max_entries} further entries omitted",)
                if len(entries) > max_entries
                else ()
            ),
        )


def path_revision(root: Path, relative: str) -> str:
    """The last commit that touched *relative*, or "unknown".

    Distinct from HEAD on purpose. The corpus changes far less often than the
    source, so its own revision is the honest answer to "which corpus produced
    this evidence" — HEAD would over-report change every time an unrelated file
    moved.
    """
    revision = git(root, "log", "-1", "--format=%H", "--", relative).lower()
    return revision if _FULL_REVISION.fullmatch(revision) else "unknown"


def path_dirty(root: Path, relative: str) -> bool:
    return bool(_porcelain(root, relative))


# --------------------------------------------------------------------------
# digests


@dataclass(frozen=True)
class TreeDigest:
    """A content digest over a directory, with the counts that make it checkable."""

    digest: str
    files: int
    bytes: int

    def to_dict(self) -> dict:
        return {"digest": self.digest, "files": self.files, "bytes": self.bytes}


def tree_digest(
    root: Path,
    *,
    skip_dirs: Iterable[str] = _CORPUS_SKIP_DIRS,
    skip_suffixes: Iterable[str] = _CORPUS_SKIP_SUFFIXES,
) -> TreeDigest:
    """Digest every file under *root* by relative path and content.

    The digest is taken over ``[[relative_posix_path, file_sha256], ...]``
    sorted by path, not over concatenated bytes: concatenation cannot tell
    ``ab`` + ``c`` from ``a`` + ``bc``, and cannot notice a rename at all. Path
    separators are normalized to POSIX so the same tree digests identically on
    Windows and Linux.

    A missing *root* is not an error — it digests to the empty tree, which is a
    distinguishable and honest value (``files: 0``).
    """
    skip_dir_set = {item.casefold() for item in skip_dirs}
    skip_suffix_set = {item.casefold() for item in skip_suffixes}
    entries: list[list[str]] = []
    total_bytes = 0
    if root.is_dir():
        for path in sorted(root.rglob("*")):
            if not path.is_file():
                continue
            relative = path.relative_to(root)
            if any(part.casefold() in skip_dir_set for part in relative.parts[:-1]):
                continue
            if path.suffix.casefold() in skip_suffix_set:
                continue
            entries.append([relative.as_posix(), digest_file(path)])
            total_bytes += path.stat().st_size
    return TreeDigest(digest=digest_value(entries), files=len(entries), bytes=total_bytes)


def file_digest(path: Path) -> str:
    """SHA-256 of a file, or "" when it is absent (absence is recordable)."""
    return digest_file(path) if path.is_file() else ""


def matrix_digest(path: Path) -> tuple[str, int]:
    """(digest, data-row-count) for the capability-assurance matrix CSV.

    Newlines are normalized before hashing so a checkout with ``core.autocrlf``
    enabled does not report a different matrix from the same committed content.
    The row count excludes the header and any trailing blank line.
    """
    if not path.is_file():
        return "", 0
    raw = path.read_bytes().replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    import hashlib

    digest = hashlib.sha256(raw).hexdigest()
    lines = [line for line in raw.split(b"\n") if line.strip()]
    return digest, max(len(lines) - 1, 0)


def branding_version(path: Path) -> str:
    """The product version declared by ``Distribution/branding.xml``.

    branding.xml is the single authority for the product version: the runtime
    reports it because ``App/Application.cpp`` reads this file at startup. Any
    check that hard-codes a version string is asserting its own memory of the
    branding rather than the branding, and drifts silently the moment the
    version moves.
    """
    if not path.is_file():
        return ""
    import xml.etree.ElementTree as ElementTree

    try:
        root = ElementTree.parse(path).getroot()
    except (OSError, ElementTree.ParseError) as exc:
        raise ProvenanceError(f"cannot parse branding {path}: {exc}") from exc
    node = root.find("ExeVersion")
    if node is not None and (node.text or "").strip():
        return (node.text or "").strip()
    parts = [
        (root.findtext(name) or "").strip()
        for name in ("BuildVersionMajor", "BuildVersionMinor", "BuildVersionPoint")
    ]
    return ".".join(part for part in parts if part)


# --------------------------------------------------------------------------
# the record


def _iso_utc(epoch: int) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(max(epoch, 0)))


def _generator() -> dict:
    return {
        "name": "FoamCAD Distribution/provenance.py",
        "python": platform.python_version(),
        "platform": platform.platform(),
    }


@dataclass(frozen=True)
class BuildProvenance:
    """One build's complete, self-describing, self-verifying provenance."""

    product: str
    product_version: str
    profile: str
    production: bool

    source_revision: str
    source_tree: str
    source_branch: str
    source_url: str
    source_date_epoch: int
    source_timestamp: str
    dirty: bool
    dirty_entries: tuple[str, ...]

    matrix_sha256: str
    matrix_rows: int

    corpus_digest: str
    corpus_files: int
    corpus_bytes: int
    corpus_revision: str
    corpus_dirty: bool

    dependency_lock_sha256: str
    generator: Mapping[str, str] = field(default_factory=_generator)

    # ------------------------------------------------------------ validation
    def __post_init__(self) -> None:
        if not str(self.product).strip():
            raise ProvenanceError("product must not be empty")
        if not _VERSION.fullmatch(str(self.product_version)):
            raise ProvenanceError(
                f"product_version {self.product_version!r} is not a version string"
            )
        if self.profile not in PROFILES:
            raise ProvenanceError(
                f"profile must be one of {list(PROFILES)}, got {self.profile!r}"
            )
        revision = str(self.source_revision).lower()
        if not _ANY_REVISION.fullmatch(revision):
            raise ProvenanceError(f"invalid source_revision {self.source_revision!r}")
        object.__setattr__(self, "source_revision", revision)
        if self.source_tree and not _FULL_REVISION.fullmatch(self.source_tree.lower()):
            raise ProvenanceError(f"invalid source_tree {self.source_tree!r}")
        object.__setattr__(self, "source_tree", str(self.source_tree).lower())
        if self.source_date_epoch < 0:
            raise ProvenanceError("source_date_epoch must not be negative")
        if self.matrix_rows < 0 or self.corpus_files < 0 or self.corpus_bytes < 0:
            raise ProvenanceError("provenance counts must not be negative")
        object.__setattr__(self, "dirty_entries", tuple(self.dirty_entries))
        if bool(self.dirty) != bool(self.dirty_entries) and self.dirty_entries:
            raise ProvenanceError("dirty_entries present but dirty flag is false")

        # Phase 0 action 7, enforced on the *record* and not only at capture:
        # a production record that names a dirty tree, an unknown revision, or
        # a dirty corpus is refused wherever it is read, so editing the JSON
        # by hand does not buy a promotion.
        if self.production:
            problems = self.production_blockers()
            if problems:
                raise ProvenanceError(
                    "production provenance refused: " + "; ".join(problems)
                )

    def production_blockers(self) -> tuple[str, ...]:
        """Why this record may not be marked production (empty tuple = it may).

        Kept separate from ``__post_init__`` so a developer build can *ask*
        what stands between it and a release without having to trigger an
        exception to find out.
        """
        problems: list[str] = []
        if self.dirty:
            problems.append(
                f"the source worktree is dirty ({len(self.dirty_entries)} entries); "
                "mark the build developer-only or commit the tree"
            )
        if self.corpus_dirty:
            problems.append("the certification corpus is dirty")
        if self.source_revision == "unknown":
            problems.append("the source revision is unknown (not a git worktree?)")
        elif not _FULL_REVISION.fullmatch(self.source_revision):
            problems.append("the source revision is abbreviated, not a full object id")
        if not self.matrix_sha256:
            problems.append("the capability matrix was not found or not hashed")
        if not self.corpus_digest or self.corpus_files == 0:
            problems.append("the certification corpus was not found or is empty")
        if not self.dependency_lock_sha256:
            problems.append("the dependency lockfile was not found or not hashed")
        return tuple(problems)

    # -------------------------------------------------------------- identity
    def _payload(self) -> dict:
        """Every recorded field, canonically, *excluding* the digest itself."""
        return {
            "format": FORMAT,
            "version": VERSION,
            "product": self.product,
            "product_version": self.product_version,
            "profile": self.profile,
            "production": bool(self.production),
            "source_revision": self.source_revision,
            "source_tree": self.source_tree,
            "source_branch": self.source_branch,
            "source_url": self.source_url,
            "source_date_epoch": int(self.source_date_epoch),
            "source_timestamp": self.source_timestamp,
            "dirty": bool(self.dirty),
            "dirty_entries": list(self.dirty_entries),
            "matrix_sha256": self.matrix_sha256,
            "matrix_rows": int(self.matrix_rows),
            "corpus_digest": self.corpus_digest,
            "corpus_files": int(self.corpus_files),
            "corpus_bytes": int(self.corpus_bytes),
            "corpus_revision": self.corpus_revision,
            "corpus_dirty": bool(self.corpus_dirty),
            "dependency_lock_sha256": self.dependency_lock_sha256,
            "generator": dict(self.generator),
        }

    @property
    def record_digest(self) -> str:
        return digest_value(self._payload())

    @property
    def canonical_bytes(self) -> bytes:
        return canonical_bytes(self._payload())

    # ------------------------------------------------------------- lifecycle
    @classmethod
    def capture(
        cls,
        root: Path,
        *,
        profile: str = "standard",
        production: bool = False,
        product: str = "FoamCAD",
        module: "Path | None" = None,
        corpus: "Path | None" = None,
        lockfile: "Path | None" = None,
        product_version: "str | None" = None,
    ) -> "BuildProvenance":
        """Measure the current tree and produce a record.

        Raises ``ProvenanceError`` when *production* is requested and anything
        listed by :meth:`production_blockers` holds. Developer captures
        (``production=False``) never raise for dirtiness: they record it.
        """
        root = Path(root).resolve()
        module = Path(module) if module else (root / "src" / "Mod" / "FoamCAD")
        corpus = Path(corpus) if corpus else (root / "corpus")
        lockfile = Path(lockfile) if lockfile else (root / "pixi.lock")

        state = GitState.capture(root)
        digest, rows = matrix_digest(module / "Resources" / "capability-assurance-matrix.csv")
        corpus_tree = tree_digest(corpus)

        try:
            corpus_relative = corpus.resolve().relative_to(root).as_posix()
        except ValueError:
            corpus_relative = "corpus"

        # SOURCE_DATE_EPOCH wins when set (that is its entire purpose); the
        # commit time is the fallback; the wall clock is the last resort and
        # only reachable outside a git worktree.
        override = os.environ.get("SOURCE_DATE_EPOCH", "").strip()
        if override.isdigit():
            epoch = int(override)
        elif state.committed_epoch > 0:
            epoch = state.committed_epoch
        else:
            epoch = int(time.time())

        version = product_version if product_version is not None else branding_version(
            module / "Distribution" / "branding.xml"
        )
        if not version:
            raise ProvenanceError(
                "product version could not be read from branding.xml; refusing to "
                "invent one (pass --product-version to override deliberately)"
            )

        record = cls(
            product=product,
            product_version=version,
            profile=profile,
            production=False,  # provisional: validated below before promotion
            source_revision=state.revision,
            source_tree=state.tree,
            source_branch=state.branch,
            source_url=state.url,
            source_date_epoch=epoch,
            source_timestamp=_iso_utc(epoch),
            dirty=state.dirty,
            dirty_entries=state.dirty_entries,
            matrix_sha256=digest,
            matrix_rows=rows,
            corpus_digest=corpus_tree.digest,
            corpus_files=corpus_tree.files,
            corpus_bytes=corpus_tree.bytes,
            corpus_revision=path_revision(root, corpus_relative),
            corpus_dirty=path_dirty(root, corpus_relative),
            dependency_lock_sha256=file_digest(lockfile),
        )
        if not production:
            return record
        blockers = record.production_blockers()
        if blockers:
            raise ProvenanceError(
                "refusing to capture production provenance: " + "; ".join(blockers)
            )
        return replace(record, production=True)

    def to_dict(self) -> dict:
        return self._payload() | {"record_digest": self.record_digest}

    @classmethod
    def from_dict(cls, value: Mapping[str, Any], *, verify_digest: bool = True) -> "BuildProvenance":
        if not isinstance(value, Mapping):
            raise ProvenanceError("provenance record must be a JSON object")
        if value.get("format") != FORMAT:
            raise ProvenanceError(
                f"expected format {FORMAT!r}, got {value.get('format')!r}"
            )
        if int(value.get("version", 0)) != VERSION:
            raise ProvenanceError(
                f"unsupported provenance version {value.get('version')!r}"
            )
        names = {item for item in cls.__dataclass_fields__}
        missing = sorted(names - set(value))
        if missing:
            raise ProvenanceError(f"provenance record is missing fields: {missing}")
        unknown = set(value) - names - {"format", "version", "record_digest"}
        if unknown:
            raise ProvenanceError(f"unknown provenance fields: {sorted(unknown)}")
        payload = {name: value[name] for name in names}
        payload["dirty_entries"] = tuple(payload["dirty_entries"])
        payload["generator"] = dict(payload["generator"])
        record = cls(**payload)
        recorded = value.get("record_digest")
        if verify_digest and recorded is not None and recorded != record.record_digest:
            raise ProvenanceError(
                "provenance record_digest does not match its contents "
                f"(recorded {recorded}, computed {record.record_digest})"
            )
        return record

    def write(self, path: Path) -> Path:
        atomic_json(Path(path), self.to_dict())
        return Path(path)

    @classmethod
    def read(cls, path: Path, *, verify_digest: bool = True) -> "BuildProvenance":
        path = Path(path)
        if not path.is_file():
            raise ProvenanceError(f"no provenance record at {path}")
        return cls.from_dict(load_json(path), verify_digest=verify_digest)

    # ---------------------------------------------------------- verification
    def verify_source(self, root: Path, **capture_kwargs: Any) -> tuple[str, ...]:
        """Discrepancies between this record and the tree at *root* (empty = match).

        Deliberately returns findings rather than a bool: "the corpus moved" and
        "you are on a different commit entirely" are different operational
        situations and collapsing them into False loses the only useful part.
        """
        try:
            current = BuildProvenance.capture(
                root, profile=self.profile, production=False, **capture_kwargs
            )
        except ProvenanceError as exc:
            return (f"cannot measure {root}: {exc}",)

        findings: list[str] = []
        for name, mine, theirs in (
            ("source_revision", self.source_revision, current.source_revision),
            ("source_tree", self.source_tree, current.source_tree),
            ("matrix_sha256", self.matrix_sha256, current.matrix_sha256),
            ("corpus_digest", self.corpus_digest, current.corpus_digest),
            ("corpus_revision", self.corpus_revision, current.corpus_revision),
            ("product_version", self.product_version, current.product_version),
        ):
            if mine != theirs:
                findings.append(f"{name}: recorded {mine or '<empty>'}, tree has {theirs or '<empty>'}")
        if self.matrix_rows != current.matrix_rows:
            findings.append(
                f"matrix_rows: recorded {self.matrix_rows}, tree has {current.matrix_rows}"
            )
        if self.dirty != current.dirty:
            findings.append(
                f"dirty: recorded {self.dirty}, tree is {'dirty' if current.dirty else 'clean'}"
            )
        return tuple(findings)


# --------------------------------------------------------------------------
# convenience


def repo_root(start: "Path | None" = None) -> "Path | None":
    """Walk upward for the source root (the directory holding corpus/ and src/)."""
    origin = Path(start).resolve() if start else Path(__file__).resolve()
    for candidate in (origin, *origin.parents):
        if (candidate / "corpus").is_dir() and (candidate / "src").is_dir():
            return candidate
    return None


def stamp_build(
    root: Path,
    build_dir: Path,
    *,
    profile: str = "standard",
    production: bool = False,
) -> tuple[BuildProvenance, Path]:
    """Capture and write ``<build_dir>/build-provenance.json``."""
    record = BuildProvenance.capture(root, profile=profile, production=production)
    path = Path(build_dir) / "build-provenance.json"
    record.write(path)
    return record, path


# --------------------------------------------------------------------------
# CLI


def _resolve_root(value: "str | None") -> Path:
    if value:
        root = Path(value).resolve()
        if not root.is_dir():
            raise ProvenanceError(f"--root {root} is not a directory")
        return root
    root = repo_root()
    if root is None:
        raise ProvenanceError("could not locate the source root (needs corpus/ and src/)")
    return root


def _describe(record: BuildProvenance, stream) -> None:
    print(f"  product      : {record.product} {record.product_version}", file=stream)
    print(f"  profile      : {record.profile}"
          f"{' (production)' if record.production else ' (developer-only)'}", file=stream)
    print(f"  revision     : {record.source_revision}"
          f" [{record.source_branch or '?'}]{' DIRTY' if record.dirty else ''}", file=stream)
    print(f"  committed    : {record.source_timestamp} ({record.source_date_epoch})", file=stream)
    print(f"  matrix       : {record.matrix_sha256[:16] or '<none>'}... "
          f"({record.matrix_rows} rows)", file=stream)
    print(f"  corpus       : {record.corpus_digest[:16] or '<none>'}... "
          f"({record.corpus_files} files / {record.corpus_bytes} bytes)"
          f"{' DIRTY' if record.corpus_dirty else ''}", file=stream)
    print(f"  corpus rev   : {record.corpus_revision}", file=stream)
    print(f"  lockfile     : {record.dependency_lock_sha256[:16] or '<none>'}...", file=stream)
    print(f"  record digest: {record.record_digest}", file=stream)


def command_capture(args: argparse.Namespace) -> int:
    root = _resolve_root(args.root)
    try:
        record = BuildProvenance.capture(
            root,
            profile=args.profile,
            production=args.production,
            product_version=args.product_version,
        )
    except ProvenanceError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    output = Path(args.output) if args.output else (root / "build" / args.build_type / "build-provenance.json")
    record.write(output)
    print(f"FoamCAD build provenance ({FORMAT} v{VERSION})")
    _describe(record, sys.stdout)
    print(f"  written      : {output}")
    blockers = record.production_blockers()
    if blockers and not record.production:
        print("\n  not release-eligible:")
        for item in blockers:
            print(f"    - {item}")
    return 0


def command_verify(args: argparse.Namespace) -> int:
    path = Path(args.input)
    try:
        record = BuildProvenance.read(path, verify_digest=not args.skip_digest)
    except ProvenanceError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    print(f"provenance: {path}")
    _describe(record, sys.stdout)

    findings: list[str] = []
    if args.require_production and not record.production:
        findings.append("record is not marked production")
    if args.expect_revision and record.source_revision != args.expect_revision.lower():
        findings.append(
            f"revision mismatch: expected {args.expect_revision}, record has {record.source_revision}"
        )
    if args.expect_matrix_rows is not None and record.matrix_rows != args.expect_matrix_rows:
        findings.append(
            f"matrix rows: expected {args.expect_matrix_rows}, record has {record.matrix_rows}"
        )
    if args.against:
        findings.extend(record.verify_source(_resolve_root(args.against)))

    if findings:
        print("\nVERIFY: FAILED")
        for item in findings:
            print(f"  - {item}")
        return 1
    print("\nVERIFY: OK")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="provenance.py",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command", required=True)

    capture = sub.add_parser("capture", help="measure the tree and write a provenance record")
    capture.add_argument("--root", help="source root (default: discovered upward)")
    capture.add_argument("--profile", choices=PROFILES, default="standard")
    capture.add_argument("--build-type", default="release", help="build/<type>/ to stamp")
    capture.add_argument("--output", help="explicit output path")
    capture.add_argument("--product-version", help="override the branding.xml version (deliberate)")
    capture.add_argument(
        "--production",
        action="store_true",
        help="mark this a release build; REFUSES a dirty worktree (closure Phase 0 action 7)",
    )
    capture.set_defaults(handler=command_capture)

    verify = sub.add_parser("verify", help="validate a provenance record, optionally against a tree")
    verify.add_argument("--input", required=True, help="provenance JSON to validate")
    verify.add_argument("--against", help="source root to re-measure and compare")
    verify.add_argument("--expect-revision", help="require this source revision")
    verify.add_argument("--expect-matrix-rows", type=int, default=None)
    verify.add_argument("--require-production", action="store_true")
    verify.add_argument("--skip-digest", action="store_true", help="do not check record_digest")
    verify.set_defaults(handler=command_verify)
    return parser


def main(argv: "Sequence[str] | None" = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return int(args.handler(args))
    except ProvenanceError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
