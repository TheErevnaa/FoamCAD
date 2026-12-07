# SPDX-License-Identifier: LGPL-2.1-or-later
"""Atomic publication or discard for worker results (§3.12, §15.7, §16.4).

§3.12 is one sentence with no third option:

    A worker shall either publish a validated result atomically or discard the
    failed copy without changing the parent revision.

Three words in it do the work, and each is a design constraint:

  * **validated** -- a result is inspected *before* it becomes visible. Not
    after, and not by the worker that produced it. The staging tree is
    verified link-free, inventoried, digest-checked against the declared
    outputs, and passed to the caller's validator; only a tree that survives
    all four becomes a revision.
  * **atomically** -- there is no window in which half a revision is
    readable. The manifest is written *inside* the staging tree, the tree is
    then moved into the revision store with a single ``os.replace`` (a
    directory rename, which the filesystem performs or does not perform), and
    the head pointer moves with a compare-and-swap against the expected
    parent. A crash at any point leaves either the old head or the new one.
  * **without changing the parent revision** -- the discard path touches
    nothing outside the staging directory. A failed job cannot mutate,
    truncate, or re-point what it was branched from, which is why the head
    swap is conditional rather than unconditional: a manager that lost its
    lease and came back must not overwrite the revision that replaced it.

Published revisions are immutable (§16.4): the store refuses to write over an
existing revision id, and marks the published files read-only so an accident
needs an explicit permission change first.
"""

from __future__ import annotations

import os
import shutil
import stat
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from foamcad.release.model import atomic_json, digest_file, digest_value, load_json

from .paths import ApprovedRoots, PathPolicyError, assert_tree_is_link_free, validate_relative


class PublicationError(RuntimeError):
    """A result cannot be published, and the parent revision stays as it was."""


@dataclass(frozen=True)
class PublicationReceipt:
    """What happened, in a form the job store can keep."""

    job_id: str
    revision_id: str
    parent_revision_id: str
    published: bool
    findings: tuple[str, ...]
    files: tuple[Mapping[str, Any], ...]
    manifest_sha256: str
    revision_path: str
    head_advanced: bool
    created_ns: int

    def to_dict(self) -> dict:
        body = {
            "format": "foamcad.worker-publication-receipt",
            "version": 1,
            "job_id": self.job_id,
            "revision_id": self.revision_id,
            "parent_revision_id": self.parent_revision_id,
            "published": self.published,
            "findings": list(self.findings),
            "files": [dict(item) for item in self.files],
            "manifest_sha256": self.manifest_sha256,
            "revision_path": self.revision_path,
            "head_advanced": self.head_advanced,
            "created_ns": self.created_ns,
        }
        return body | {"receipt_sha256": digest_value(body)}


def _make_read_only(root: Path) -> None:
    for current, _directories, files in os.walk(root):
        for name in files:
            path = Path(current) / name
            try:
                mode = path.stat().st_mode
                path.chmod(mode & ~(stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH))
            except OSError:  # pragma: no cover - best effort on exotic filesystems
                continue


def _make_writable(root: Path) -> None:
    for current, _directories, files in os.walk(root):
        for name in files:
            path = Path(current) / name
            try:
                path.chmod(path.stat().st_mode | stat.S_IWUSR)
            except OSError:  # pragma: no cover
                continue


class PublicationStore:
    """An append-only store of immutable published revisions."""

    def __init__(self, root: Path, *, approved: ApprovedRoots | None = None):
        self.root = Path(root).resolve()
        self.revisions_root = self.root / "revisions"
        self.revisions_root.mkdir(parents=True, exist_ok=True)
        self.head_path = self.root / "head.json"
        self.approved = approved

    # -- head -----------------------------------------------------------

    def head(self) -> str:
        if not self.head_path.is_file():
            return ""
        body = load_json(self.head_path)
        claimed = body.pop("head_sha256", None)
        if claimed is not None and claimed != digest_value(body):
            raise PublicationError("head pointer digest mismatch; the store is corrupt")
        return str(body.get("revision_id", ""))

    def _set_head(self, revision_id: str, *, expected_parent: str) -> bool:
        """Compare-and-swap the head. False means somebody else moved it."""
        current = self.head()
        if current != expected_parent:
            return False
        body = {
            "format": "foamcad.publication-head", "version": 1,
            "revision_id": revision_id, "parent_revision_id": expected_parent,
            "updated_ns": time.time_ns(),
        }
        body["head_sha256"] = digest_value(
            {key: value for key, value in body.items() if key != "head_sha256"}
        )
        atomic_json(self.head_path, body)
        return True

    def initialise_head(self, revision_id: str) -> None:
        """Seed an empty store with a root revision id."""
        if self.head():
            raise PublicationError("head is already initialised")
        self._set_head(revision_id, expected_parent="")

    # -- revisions ------------------------------------------------------

    def revision_path(self, revision_id: str) -> Path:
        safe = validate_relative(revision_id, field_name="revision id")
        if "/" in safe:
            raise PublicationError("a revision id is a single path segment")
        return self.revisions_root / safe

    def exists(self, revision_id: str) -> bool:
        return (self.revision_path(revision_id) / "manifest.json").is_file()

    def revision_ids(self) -> tuple[str, ...]:
        return tuple(sorted(
            item.name for item in self.revisions_root.iterdir()
            if item.is_dir() and (item / "manifest.json").is_file()
        ))

    def manifest(self, revision_id: str) -> dict:
        path = self.revision_path(revision_id) / "manifest.json"
        if not path.is_file():
            raise PublicationError(f"revision {revision_id} is not published")
        body = load_json(path)
        claimed = body.get("manifest_sha256", "")
        sealed = {key: value for key, value in body.items() if key != "manifest_sha256"}
        if claimed != digest_value(sealed):
            raise PublicationError(f"revision {revision_id} manifest digest mismatch")
        return body

    def verify(self, revision_id: str) -> tuple[str, ...]:
        """Reopen a published revision and re-hash every file it claims."""
        body = self.manifest(revision_id)
        folder = self.revision_path(revision_id)
        findings = []
        declared = {item["path"]: item for item in body.get("files", ())}
        for relative, item in sorted(declared.items()):
            path = folder / relative
            if not path.is_file():
                findings.append(f"published file is missing: {relative}")
                continue
            if digest_file(path) != item["sha256"]:
                findings.append(f"published file digest changed: {relative}")
            elif path.stat().st_size != int(item["size"]):
                findings.append(f"published file size changed: {relative}")
        actual = {
            item.relative_to(folder).as_posix()
            for item in folder.rglob("*") if item.is_file()
        } - {"manifest.json"}
        for extra in sorted(actual - set(declared)):
            findings.append(f"undeclared file inside published revision: {extra}")
        return tuple(findings)

    # -- publication ----------------------------------------------------

    def inventory(self, staging: Path) -> tuple[dict, ...]:
        staging = Path(staging).resolve()
        relatives = assert_tree_is_link_free(staging)
        # Two files whose names differ only in case are one file on NTFS and
        # two on ext4. A manifest listing both is therefore a statement that
        # cannot be true on every filesystem the revision may be read from,
        # and re-verification would fail somewhere it was never tested. Refuse
        # to mint the manifest rather than publish an ambiguous one (§16.4).
        seen: dict[str, str] = {}
        for relative in relatives:
            folded = relative.casefold()
            if folded in seen:
                raise PathPolicyError(
                    f"staged tree has case-colliding paths that are one file on a "
                    f"case-insensitive filesystem: {seen[folded]!r} and {relative!r}"
                )
            seen[folded] = relative
        return tuple(
            {
                "path": relative,
                "sha256": digest_file(staging / relative),
                "size": (staging / relative).stat().st_size,
            }
            for relative in relatives
            if relative != "manifest.json"
        )

    def publish(
        self,
        staging: Path,
        *,
        job_id: str,
        revision_id: str,
        parent_revision_id: str,
        expected_outputs: Sequence[str] = (),
        declared_digests: Mapping[str, str] | None = None,
        provenance: Mapping[str, Any] | None = None,
        validator: Callable[[Sequence[Mapping[str, Any]]], Sequence[str]] | None = None,
        advance_head: bool = True,
        discard_on_failure: bool = True,
    ) -> PublicationReceipt:
        """Publish ``staging`` as ``revision_id``, or discard it. Never both."""
        staging = Path(staging).resolve()
        findings: list[str] = []
        files: tuple[dict, ...] = ()
        if self.approved is not None and not self.approved.contains(staging):
            raise PublicationError(f"staging directory is outside the approved roots: {staging}")
        if not staging.is_dir():
            raise PublicationError(f"staging directory does not exist: {staging}")
        if self.exists(revision_id):
            raise PublicationError(
                f"revision {revision_id} is already published; publications are immutable (§16.4)"
            )
        try:
            files = self.inventory(staging)
        except PathPolicyError as exc:
            findings.append(f"staging tree rejected: {exc}")
        if not findings:
            present = {item["path"] for item in files}
            for relative in expected_outputs:
                if validate_relative(relative, field_name="expected output") not in present:
                    findings.append(f"expected output is missing: {relative}")
            for relative, digest in (declared_digests or {}).items():
                actual = next((item for item in files if item["path"] == relative), None)
                if actual is None:
                    findings.append(f"declared output is missing: {relative}")
                elif actual["sha256"] != digest:
                    findings.append(f"declared output digest mismatch: {relative}")
            if validator is not None:
                findings.extend(str(item) for item in validator(files))
        if findings:
            if discard_on_failure:
                shutil.rmtree(staging, ignore_errors=True)
            return PublicationReceipt(
                job_id=job_id, revision_id=revision_id,
                parent_revision_id=parent_revision_id, published=False,
                findings=tuple(findings), files=files, manifest_sha256="",
                revision_path="", head_advanced=False, created_ns=time.time_ns(),
            )

        manifest = {
            "format": "foamcad.worker-publication", "version": 1,
            "revision_id": revision_id, "parent_revision_id": parent_revision_id,
            "job_id": job_id, "files": [dict(item) for item in files],
            "provenance": dict(provenance or {}),
            "published_ns": time.time_ns(),
        }
        manifest["manifest_sha256"] = digest_value(
            {key: value for key, value in manifest.items() if key != "manifest_sha256"}
        )
        atomic_json(staging / "manifest.json", manifest)

        destination = self.revision_path(revision_id)
        # Rename through a sibling of the destination so the final step is a
        # same-directory move: a cross-volume ``os.replace`` is not atomic.
        transit = self.revisions_root / f".incoming-{revision_id}-{uuid.uuid4().hex}"
        try:
            shutil.move(str(staging), str(transit))
        except OSError as exc:
            raise PublicationError(f"could not stage revision {revision_id}: {exc}") from exc
        try:
            os.replace(transit, destination)
        except OSError as exc:
            shutil.rmtree(transit, ignore_errors=True)
            raise PublicationError(f"could not commit revision {revision_id}: {exc}") from exc
        _make_read_only(destination)

        head_advanced = False
        if advance_head:
            head_advanced = self._set_head(revision_id, expected_parent=parent_revision_id)
            if not head_advanced:
                findings.append(
                    f"head was {self.head()!r}, not the expected parent "
                    f"{parent_revision_id!r}; the revision is published but not current"
                )
        return PublicationReceipt(
            job_id=job_id, revision_id=revision_id,
            parent_revision_id=parent_revision_id, published=True,
            findings=tuple(findings), files=files,
            manifest_sha256=manifest["manifest_sha256"],
            revision_path=destination.as_posix(), head_advanced=head_advanced,
            created_ns=time.time_ns(),
        )

    def discard(self, staging: Path, *, job_id: str, revision_id: str,
                parent_revision_id: str, reason: str) -> PublicationReceipt:
        """Throw a failed working copy away, leaving the parent untouched."""
        staging = Path(staging)
        if self.approved is not None and staging.exists() and not self.approved.contains(staging):
            raise PublicationError(f"refusing to delete outside the approved roots: {staging}")
        before = self.head()
        if staging.exists():
            _make_writable(staging)
            shutil.rmtree(staging, ignore_errors=True)
        if self.head() != before:  # pragma: no cover - defensive
            raise PublicationError("discard changed the head; this is a bug")
        return PublicationReceipt(
            job_id=job_id, revision_id=revision_id,
            parent_revision_id=parent_revision_id, published=False,
            findings=(reason,), files=(), manifest_sha256="", revision_path="",
            head_advanced=False, created_ns=time.time_ns(),
        )
