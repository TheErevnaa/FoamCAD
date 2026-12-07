# SPDX-License-Identifier: LGPL-2.1-or-later
"""Transactional installation lifecycle state machine.

The NSIS executable is a delivery shell.  These invariants are shared by ZIP,
installer, repair, rollback, and recovery qualification: immutable version
slots, an atomic active pointer, disjoint application/user roots, verified
bundle bytes before mutation, and an fsync'd journal for every transition.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from enum import Enum
from pathlib import Path
from typing import Callable, Iterable, Mapping

from .model import ReleaseDataError, atomic_json, digest_file, digest_value, identifier, load_json


class LifecycleError(ReleaseDataError):
    """An installation transition would violate lifecycle invariants."""


class InstallState(str, Enum):
    ABSENT = "absent"
    INSTALLED = "installed"
    DEGRADED = "degraded"


class Operation(str, Enum):
    INSTALL = "install"
    UPGRADE = "upgrade"
    REPAIR = "repair"
    ROLLBACK = "rollback"
    UNINSTALL = "uninstall"


@dataclass(frozen=True)
class BundleEntry:
    path: str
    sha256: str
    size: int


@dataclass(frozen=True)
class BundleManifest:
    version: str
    entries: tuple[BundleEntry, ...]
    source_revision: str

    @property
    def identity(self) -> str:
        return digest_value(asdict(self))


@dataclass(frozen=True)
class LifecycleSnapshot:
    state: InstallState
    active: str
    rollback: str
    versions: tuple[str, ...]
    operation: str
    sequence: int

    def to_dict(self) -> dict:
        return asdict(self) | {"state": self.state.value}


def _inside(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def _safe_member(value: str) -> Path:
    normalized = value.replace("\\", "/")
    path = Path(normalized)
    if path.is_absolute() or not path.parts or any(part in {"", ".", ".."} for part in path.parts):
        raise LifecycleError(f"unsafe bundle member {value!r}")
    if ":" in path.parts[0]:
        raise LifecycleError(f"bundle member contains a drive prefix: {value!r}")
    return path


def read_manifest(path: Path) -> BundleManifest:
    value = load_json(path)
    try:
        entries = tuple(
            BundleEntry(str(item["path"]), str(item["sha256"]), int(item["size"]))
            for item in value["entries"]
        )
        manifest = BundleManifest(
            version=identifier(value["version"], field_name="version"),
            entries=entries,
            source_revision=str(value["source_revision"]),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise LifecycleError(f"invalid bundle manifest: {exc}") from exc
    paths = [item.path.casefold().replace("\\", "/") for item in entries]
    if len(paths) != len(set(paths)):
        raise LifecycleError("bundle manifest contains duplicate case-folded paths")
    for entry in entries:
        _safe_member(entry.path)
        if entry.size < 0 or len(entry.sha256) != 64:
            raise LifecycleError(f"invalid entry metadata for {entry.path}")
    return manifest


def verify_bundle(root: Path, manifest: BundleManifest) -> tuple[str, ...]:
    failures = []
    declared = set()
    for entry in manifest.entries:
        relative = _safe_member(entry.path)
        declared.add(relative.as_posix().casefold())
        path = (root / relative).resolve()
        if not _inside(path, root):
            failures.append(f"{entry.path}: escapes bundle root")
        elif not path.is_file():
            failures.append(f"{entry.path}: missing")
        elif path.stat().st_size != entry.size:
            failures.append(f"{entry.path}: size mismatch")
        elif digest_file(path) != entry.sha256:
            failures.append(f"{entry.path}: digest mismatch")
    actual = {
        path.relative_to(root).as_posix().casefold()
        for path in root.rglob("*") if path.is_file() and path.name != "manifest.json"
    }
    for extra in sorted(actual - declared):
        failures.append(f"{extra}: undeclared file")
    return tuple(failures)


class LifecycleManager:
    """Immutable-slot installer state machine with recoverable transitions."""

    STATE_FORMAT = "foamcad.install-state"
    STATE_VERSION = 1
    PURGE_TOKEN = "PURGE-FOAMCAD-USER-DATA"

    def __init__(
        self,
        app_root: Path,
        user_root: Path,
        *,
        clock_ns: Callable[[], int] = time.time_ns,
        fault: Callable[[str], None] | None = None,
    ):
        self.app_root = app_root.resolve()
        self.user_root = user_root.resolve()
        if _inside(self.app_root, self.user_root) or _inside(self.user_root, self.app_root):
            raise LifecycleError("application and user roots must be disjoint")
        self.versions = self.app_root / "versions"
        self.state_path = self.app_root / "state.json"
        self.journal_path = self.app_root / "lifecycle-journal.json"
        self.lock_path = self.app_root / ".lifecycle.lock"
        self.clock_ns = clock_ns
        self.fault = fault or (lambda _: None)

    @contextmanager
    def _lock(self):
        self.app_root.mkdir(parents=True, exist_ok=True)
        try:
            handle = os.open(self.lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError as exc:
            raise LifecycleError("another lifecycle writer holds the installation lock") from exc
        try:
            os.write(handle, json.dumps({"pid": os.getpid(), "created_ns": self.clock_ns()}).encode())
            os.fsync(handle)
            yield
        finally:
            os.close(handle)
            self.lock_path.unlink(missing_ok=True)

    def _load_state(self) -> dict:
        if not self.state_path.exists():
            return {
                "format": self.STATE_FORMAT, "version": self.STATE_VERSION,
                "active": "", "rollback": "", "sequence": 0,
            }
        value = load_json(self.state_path)
        if value.get("format") != self.STATE_FORMAT or value.get("version") != self.STATE_VERSION:
            raise LifecycleError("unsupported installation state format")
        return value

    def snapshot(self) -> LifecycleSnapshot:
        state = self._load_state()
        slots = tuple(sorted(path.name for path in self.versions.iterdir() if path.is_dir())) if self.versions.exists() else ()
        active = str(state.get("active", ""))
        lifecycle_state = InstallState.ABSENT if not active else InstallState.INSTALLED
        if active and (not (self.versions / active).is_dir() or self._slot_failures(active)):
            lifecycle_state = InstallState.DEGRADED
        return LifecycleSnapshot(
            state=lifecycle_state, active=active, rollback=str(state.get("rollback", "")),
            versions=slots, operation=str(state.get("operation", "")),
            sequence=int(state.get("sequence", 0)),
        )

    def _slot_failures(self, version: str) -> tuple[str, ...]:
        slot = self.versions / version
        manifest_path = slot / "manifest.json"
        if not manifest_path.is_file():
            return ("manifest missing",)
        try:
            return verify_bundle(slot, read_manifest(manifest_path))
        except LifecycleError as exc:
            return (str(exc),)

    def _journal(self, operation: Operation, phase: str, **data) -> None:
        current = load_json(self.journal_path) if self.journal_path.exists() else {
            "format": "foamcad.lifecycle-journal", "version": 1, "events": []
        }
        current["events"].append({
            "sequence": len(current["events"]) + 1, "operation": operation.value,
            "phase": phase, "created_ns": self.clock_ns(), **data,
        })
        atomic_json(self.journal_path, current)
        self.fault(f"{operation.value}:{phase}")

    def _stage(self, bundle_root: Path, manifest: BundleManifest) -> Path:
        failures = verify_bundle(bundle_root, manifest)
        if failures:
            raise LifecycleError("bundle verification failed: " + "; ".join(failures))
        self.versions.mkdir(parents=True, exist_ok=True)
        temporary = self.versions / f".{manifest.version}.{uuid.uuid4().hex}.staging"
        if (self.versions / manifest.version).exists():
            raise LifecycleError(f"version slot already exists: {manifest.version}")
        shutil.copytree(bundle_root, temporary)
        if verify_bundle(temporary, manifest):
            shutil.rmtree(temporary, ignore_errors=True)
            raise LifecycleError("staged bundle differs from verified source")
        return temporary

    def _activate(self, operation: Operation, version: str, rollback: str) -> None:
        state = self._load_state()
        state.update({
            "active": version, "rollback": rollback,
            "operation": operation.value, "sequence": int(state.get("sequence", 0)) + 1,
            "updated_ns": self.clock_ns(),
        })
        atomic_json(self.state_path, state)
        self._journal(operation, "activated", active=version, rollback=rollback)

    def install(self, bundle_root: Path) -> LifecycleSnapshot:
        manifest = read_manifest(bundle_root / "manifest.json")
        with self._lock():
            if self.snapshot().state is not InstallState.ABSENT:
                raise LifecycleError("clean install requires an absent installation")
            self._journal(Operation.INSTALL, "begin", version=manifest.version)
            temporary = self._stage(bundle_root, manifest)
            self._journal(Operation.INSTALL, "staged", version=manifest.version)
            os.replace(temporary, self.versions / manifest.version)
            self._activate(Operation.INSTALL, manifest.version, "")
            self._journal(Operation.INSTALL, "complete", version=manifest.version)
            return self.snapshot()

    def upgrade(self, bundle_root: Path) -> LifecycleSnapshot:
        manifest = read_manifest(bundle_root / "manifest.json")
        with self._lock():
            before = self.snapshot()
            if before.state is InstallState.ABSENT:
                raise LifecycleError("upgrade requires an installed version")
            if before.state is InstallState.DEGRADED:
                raise LifecycleError("repair the active version before upgrading")
            self._journal(Operation.UPGRADE, "begin", from_version=before.active, to=manifest.version)
            temporary = self._stage(bundle_root, manifest)
            self._journal(Operation.UPGRADE, "staged", version=manifest.version)
            os.replace(temporary, self.versions / manifest.version)
            self._activate(Operation.UPGRADE, manifest.version, before.active)
            self._journal(Operation.UPGRADE, "complete", version=manifest.version)
            return self.snapshot()

    def rollback_active(self) -> LifecycleSnapshot:
        with self._lock():
            before = self.snapshot()
            if not before.rollback:
                raise LifecycleError("no rollback version is available")
            if self._slot_failures(before.rollback):
                raise LifecycleError("rollback slot is not intact")
            self._journal(Operation.ROLLBACK, "begin", active=before.active, target=before.rollback)
            self._activate(Operation.ROLLBACK, before.rollback, before.active)
            self._journal(Operation.ROLLBACK, "complete", version=before.rollback)
            return self.snapshot()

    def repair(self, bundle_root: Path) -> LifecycleSnapshot:
        manifest = read_manifest(bundle_root / "manifest.json")
        with self._lock():
            before = self.snapshot()
            if before.state is InstallState.ABSENT:
                raise LifecycleError("repair requires an installation")
            if manifest.version != before.active:
                raise LifecycleError("repair bundle must match the active version")
            if before.state is not InstallState.DEGRADED:
                raise LifecycleError("the active installation is intact")
            failures = verify_bundle(bundle_root, manifest)
            if failures:
                raise LifecycleError("repair bundle is invalid")
            self._journal(Operation.REPAIR, "begin", version=before.active)
            temporary = self._stage_replacement(bundle_root, manifest)
            corrupt = self.versions / f".{before.active}.corrupt.{uuid.uuid4().hex}"
            os.replace(self.versions / before.active, corrupt)
            os.replace(temporary, self.versions / before.active)
            shutil.rmtree(corrupt, ignore_errors=True)
            self._journal(Operation.REPAIR, "complete", version=before.active)
            return self.snapshot()

    def _stage_replacement(self, root: Path, manifest: BundleManifest) -> Path:
        self.versions.mkdir(parents=True, exist_ok=True)
        temporary = self.versions / f".{manifest.version}.{uuid.uuid4().hex}.repair"
        shutil.copytree(root, temporary)
        if verify_bundle(temporary, manifest):
            shutil.rmtree(temporary, ignore_errors=True)
            raise LifecycleError("repair staging verification failed")
        return temporary

    def uninstall(self, *, purge_token: str = "") -> LifecycleSnapshot:
        with self._lock():
            before = self.snapshot()
            if before.state is InstallState.ABSENT:
                raise LifecycleError("installation is already absent")
            self._journal(Operation.UNINSTALL, "begin", active=before.active)
            shutil.rmtree(self.versions, ignore_errors=True)
            self.state_path.unlink(missing_ok=True)
            if purge_token:
                if purge_token != self.PURGE_TOKEN:
                    raise LifecycleError("user-data purge token is incorrect")
                shutil.rmtree(self.user_root, ignore_errors=True)
            self._journal(Operation.UNINSTALL, "complete", user_data_purged=bool(purge_token))
            return self.snapshot()

    def recover(self) -> LifecycleSnapshot:
        """Remove abandoned staging slots and retain/restore a verified active slot."""
        with self._lock():
            if self.versions.exists():
                for path in self.versions.iterdir():
                    if path.name.startswith(".") and path.is_dir():
                        shutil.rmtree(path, ignore_errors=True)
            before = self.snapshot()
            if before.state is InstallState.DEGRADED and before.rollback:
                if not self._slot_failures(before.rollback):
                    self._activate(Operation.ROLLBACK, before.rollback, before.active)
            return self.snapshot()
