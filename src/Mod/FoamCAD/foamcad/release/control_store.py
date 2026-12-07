# SPDX-License-Identifier: LGPL-2.1-or-later
"""Crash-safe on-disk store for the production-closure control plane."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterator

from .control import CampaignSnapshot, CampaignSpec, ControlError, verify
from .control_codec import snapshot_from_dict, spec_from_dict
from .model import atomic_json, digest_file, digest_value, load_json, utc_ns


SPEC_NAME = "campaign-spec.json"
SNAPSHOT_NAME = "campaign-snapshot.json"
JOURNAL_NAME = "campaign-journal.jsonl"
LOCK_NAME = ".campaign.lock"
ATTACHMENTS = "attachments"
QUARANTINE = "quarantine"


@dataclass(frozen=True)
class StoredAttachment:
    sha256: str
    size: int
    relative_path: str
    original_name: str
    imported_ns: int

    def to_dict(self) -> dict:
        return {
            "sha256": self.sha256,
            "size": self.size,
            "relative_path": self.relative_path,
            "original_name": self.original_name,
            "imported_ns": self.imported_ns,
        }


class CampaignStore:
    """One campaign root with optimistic generation checks and an audit journal."""

    def __init__(self, root: str | Path):
        self.root = Path(root).resolve()
        self.spec_path = self.root / SPEC_NAME
        self.snapshot_path = self.root / SNAPSHOT_NAME
        self.journal_path = self.root / JOURNAL_NAME
        self.lock_path = self.root / LOCK_NAME
        self.attachments = self.root / ATTACHMENTS
        self.quarantine = self.root / QUARANTINE

    def initialize(self, spec: CampaignSpec, snapshot: CampaignSnapshot) -> None:
        if self.root.exists() and any(self.root.iterdir()):
            raise ControlError(f"campaign store must be new or empty: {self.root}")
        verify(spec, snapshot)
        self.root.mkdir(parents=True, exist_ok=True)
        self.attachments.mkdir()
        self.quarantine.mkdir()
        atomic_json(self.spec_path, spec.to_dict())
        atomic_json(self.snapshot_path, snapshot.to_dict())
        self._append_journal(None, snapshot)

    def load_spec(self) -> CampaignSpec:
        if self.spec_path.is_symlink() or not self.spec_path.is_file():
            raise ControlError(f"campaign specification is missing or unsafe: {self.spec_path}")
        return spec_from_dict(load_json(self.spec_path))

    def load_snapshot(self, *, verify_journal: bool = True) -> CampaignSnapshot:
        if self.snapshot_path.is_symlink() or not self.snapshot_path.is_file():
            raise ControlError(f"campaign snapshot is missing or unsafe: {self.snapshot_path}")
        snapshot = snapshot_from_dict(load_json(self.snapshot_path))
        verify(self.load_spec(), snapshot)
        if verify_journal:
            journal = self.read_journal()
            if not journal:
                raise ControlError("campaign journal is empty")
            tail = journal[-1]
            if tail.get("snapshot_sha256") != snapshot.snapshot_sha256:
                raise ControlError("campaign snapshot does not match journal tail")
            if tail.get("generation") != snapshot.generation:
                raise ControlError("campaign generation does not match journal tail")
        return snapshot

    @contextmanager
    def lock(self, *, actor: str, stale_after_seconds: int = 6 * 60 * 60) -> Iterator[None]:
        if stale_after_seconds < 60:
            raise ControlError("lock stale interval must be at least one minute")
        self.root.mkdir(parents=True, exist_ok=True)
        payload = {
            "actor": actor,
            "pid": os.getpid(),
            "created_ns": utc_ns(),
            "nonce": hashlib.sha256(os.urandom(32)).hexdigest(),
        }
        encoded = (json.dumps(payload, sort_keys=True) + "\n").encode("utf-8")
        try:
            descriptor = os.open(self.lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError as exc:
            try:
                current = load_json(self.lock_path)
                age_ns = utc_ns() - int(current.get("created_ns", 0))
            except (OSError, ValueError, TypeError, ControlError):
                age_ns = 0
            if age_ns > stale_after_seconds * 1_000_000_000:
                raise ControlError(f"campaign lock is stale and requires explicit recovery: {self.lock_path}") from exc
            raise ControlError(f"campaign is locked: {self.lock_path}") from exc
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(encoded)
                stream.flush()
                os.fsync(stream.fileno())
            yield
        finally:
            try:
                current = load_json(self.lock_path)
                if current.get("nonce") == payload["nonce"]:
                    self.lock_path.unlink(missing_ok=True)
            except (OSError, ValueError, TypeError):
                pass

    def update(
        self,
        transform: Callable[[CampaignSpec, CampaignSnapshot], CampaignSnapshot],
        *,
        actor: str,
        expected_generation: int | None = None,
    ) -> CampaignSnapshot:
        with self.lock(actor=actor):
            spec = self.load_spec()
            before = self.load_snapshot()
            if expected_generation is not None and before.generation != expected_generation:
                raise ControlError(
                    f"campaign generation changed: expected {expected_generation}, found {before.generation}"
                )
            after = transform(spec, before)
            verify(spec, after)
            if after.generation <= before.generation:
                raise ControlError("campaign update did not advance generation")
            if after.created_ns != before.created_ns:
                raise ControlError("campaign update changed creation time")
            temporary = self._write_snapshot_temporary(after)
            try:
                self._append_journal(before, after)
                os.replace(temporary, self.snapshot_path)
            finally:
                temporary.unlink(missing_ok=True)
            return after

    def _write_snapshot_temporary(self, snapshot: CampaignSnapshot) -> Path:
        handle, name = tempfile.mkstemp(prefix=".snapshot.", suffix=".tmp", dir=str(self.root))
        temporary = Path(name)
        try:
            payload = json.dumps(snapshot.to_dict(), indent=2, sort_keys=True, ensure_ascii=False) + "\n"
            with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
        except Exception:
            temporary.unlink(missing_ok=True)
            raise
        return temporary

    def _append_journal(self, before: CampaignSnapshot | None, after: CampaignSnapshot) -> None:
        previous_entry_sha256 = "0" * 64
        if self.journal_path.exists():
            entries = self.read_journal()
            if entries:
                previous_entry_sha256 = entries[-1]["entry_sha256"]
        body = {
            "generation": after.generation,
            "snapshot_sha256": after.snapshot_sha256,
            "previous_snapshot_sha256": before.snapshot_sha256 if before else "0" * 64,
            "previous_entry_sha256": previous_entry_sha256,
            "event_head_sha256": after.events[-1].event_sha256 if after.events else "0" * 64,
            "written_ns": utc_ns(),
        }
        entry = body | {"entry_sha256": digest_value(body)}
        self.root.mkdir(parents=True, exist_ok=True)
        with self.journal_path.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(entry, sort_keys=True, separators=(",", ":")) + "\n")
            stream.flush()
            os.fsync(stream.fileno())

    def read_journal(self) -> tuple[dict, ...]:
        if self.journal_path.is_symlink() or not self.journal_path.is_file():
            raise ControlError(f"campaign journal is missing or unsafe: {self.journal_path}")
        entries = []
        previous_entry = "0" * 64
        previous_snapshot = "0" * 64
        previous_generation = 0
        with self.journal_path.open("r", encoding="utf-8") as stream:
            for line_number, line in enumerate(stream, 1):
                try:
                    value = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise ControlError(f"invalid campaign journal line {line_number}: {exc}") from exc
                if not isinstance(value, dict):
                    raise ControlError(f"campaign journal line {line_number} is not an object")
                claimed = value.get("entry_sha256")
                body = {key: item for key, item in value.items() if key != "entry_sha256"}
                if claimed != digest_value(body):
                    raise ControlError(f"campaign journal digest mismatch at line {line_number}")
                if value.get("previous_entry_sha256") != previous_entry:
                    raise ControlError(f"campaign journal chain breaks at line {line_number}")
                if value.get("previous_snapshot_sha256") != previous_snapshot:
                    raise ControlError(f"campaign snapshot chain breaks at line {line_number}")
                generation = value.get("generation")
                if not isinstance(generation, int) or generation <= previous_generation:
                    raise ControlError(f"campaign journal generation is not increasing at line {line_number}")
                previous_entry = claimed
                previous_snapshot = value.get("snapshot_sha256")
                previous_generation = generation
                entries.append(value)
        return tuple(entries)

    def import_attachment(self, source: str | Path, *, expected_sha256: str = "") -> StoredAttachment:
        source_input = Path(source)
        if source_input.is_symlink():
            raise ControlError(f"attachment must not be a symlink: {source_input}")
        source = source_input.resolve()
        if not source.is_file():
            raise ControlError(f"attachment must be a regular file: {source}")
        digest = digest_file(source)
        if expected_sha256 and digest != expected_sha256:
            raise ControlError("attachment digest does not match expected value")
        destination = self.attachments / digest[:2] / digest[2:]
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists():
            if destination.is_symlink() or digest_file(destination) != digest:
                raise ControlError(f"content-addressed attachment collision: {destination}")
        else:
            handle, name = tempfile.mkstemp(prefix=".attachment.", dir=str(destination.parent))
            os.close(handle)
            temporary = Path(name)
            try:
                shutil.copyfile(source, temporary)
                if digest_file(temporary) != digest:
                    raise ControlError("attachment changed while being imported")
                os.replace(temporary, destination)
            finally:
                temporary.unlink(missing_ok=True)
        return StoredAttachment(
            digest,
            destination.stat().st_size,
            destination.relative_to(self.root).as_posix(),
            source.name,
            utc_ns(),
        )

    def verify_attachments(self) -> dict:
        failures = []
        files = []
        if not self.attachments.is_dir():
            failures.append("attachment store is missing")
        else:
            for path in sorted(self.attachments.rglob("*")):
                if path.is_symlink():
                    failures.append(f"attachment is a symlink: {path.relative_to(self.root)}")
                    continue
                if not path.is_file():
                    continue
                relative = path.relative_to(self.attachments).as_posix().replace("/", "")
                actual = digest_file(path)
                if relative != actual:
                    failures.append(f"attachment path digest mismatch: {path.relative_to(self.root)}")
                files.append({"path": path.relative_to(self.root).as_posix(), "sha256": actual, "size": path.stat().st_size})
        return {
            "format": "foamcad.closure-attachment-audit",
            "version": 1,
            "root": str(self.root),
            "files": files,
            "failures": failures,
            "decision": "pass" if not failures else "fail",
            "created_ns": utc_ns(),
        }

    def recover_lock(self, *, minimum_age_seconds: int = 6 * 60 * 60) -> dict:
        if not self.lock_path.exists():
            return {"recovered": False, "reason": "no lock exists"}
        value = load_json(self.lock_path)
        age_ns = utc_ns() - int(value.get("created_ns", 0))
        if age_ns < minimum_age_seconds * 1_000_000_000:
            raise ControlError("campaign lock is not old enough for recovery")
        quarantine = self.quarantine / f"lock-{utc_ns()}.json"
        quarantine.parent.mkdir(parents=True, exist_ok=True)
        os.replace(self.lock_path, quarantine)
        return {
            "recovered": True,
            "quarantine": quarantine.relative_to(self.root).as_posix(),
            "prior_lock_sha256": digest_file(quarantine),
        }

    def audit(self) -> dict:
        spec = self.load_spec()
        snapshot = self.load_snapshot()
        attachments = self.verify_attachments()
        journal = self.read_journal()
        failures = list(attachments["failures"])
        if digest_file(self.spec_path) == digest_file(self.snapshot_path):
            failures.append("specification and snapshot unexpectedly have identical bytes")
        body = {
            "format": "foamcad.closure-store-audit",
            "version": 1,
            "campaign_id": spec.campaign_id,
            "spec_sha256": spec.spec_sha256,
            "snapshot_sha256": snapshot.snapshot_sha256,
            "generation": snapshot.generation,
            "journal_entries": len(journal),
            "attachments": attachments,
            "failures": failures,
            "decision": "pass" if not failures else "fail",
            "created_ns": utc_ns(),
        }
        return body | {"audit_sha256": digest_value(body)}
