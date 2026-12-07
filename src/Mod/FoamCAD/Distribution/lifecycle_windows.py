# SPDX-License-Identifier: LGPL-2.1-or-later
"""Transactional install, upgrade, rollback, repair, and uninstall lifecycle.

The NSIS executable is a delivery shell.  This module owns the state machine
and invariants that must be identical in portable, installer, CI, and recovery
contexts:

* bundle bytes are verified before any installed byte changes;
* application files and user data have disjoint roots;
* every mutation has an fsync'd journal and can be recovered after a crash;
* activation is an atomic pointer update, not an in-place partial overwrite;
* rollback retains the failed version for diagnosis;
* uninstall preserves user data unless an explicit purge token is supplied.

It is deliberately pure Python so the complete failure matrix runs on every
commit.  Windows installer VMs still remain an FC11 release-authority gate.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import time
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import Callable, Iterable


class LifecycleError(RuntimeError):
    """A lifecycle request was unsafe, inconsistent, or incomplete."""


class InjectedFailure(LifecycleError):
    """Deterministic test-only interruption at a declared mutation point."""


FORMAT = "foamcad.install-state"
FORMAT_VERSION = 1
JOURNAL_FORMAT = "foamcad.lifecycle-journal"
PURGE_CONFIRMATION = "PURGE-FOAMCAD-USER-DATA"


def _now_ns() -> int:
    return time.time_ns()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _json_digest(value: object) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _atomic_json(path: Path, value: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    encoded = (json.dumps(value, indent=2, sort_keys=True) + "\n").encode("utf-8")
    try:
        with temporary.open("xb") as stream:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _safe_relative(value: object) -> PurePosixPath:
    if not isinstance(value, str) or not value or "\x00" in value or "\\" in value:
        raise LifecycleError(f"manifest path is not canonical: {value!r}")
    path = PurePosixPath(value)
    if path.is_absolute() or any(part in ("", ".", "..") for part in path.parts):
        raise LifecycleError(f"manifest path escapes the bundle: {value!r}")
    if path.as_posix() != value:
        raise LifecycleError(f"manifest path is not normalized: {value!r}")
    return path


@dataclass(frozen=True)
class VerifiedBundle:
    root: str
    product: str
    version: str
    manifest_sha256: str
    content_digest: str
    file_count: int
    byte_count: int
    provenance_digest: str


def verify_bundle(root: str | Path, *, reject_untracked: bool = True) -> VerifiedBundle:
    root = Path(root).resolve()
    manifest_path = root / "bundle-manifest.json"
    if manifest_path.is_symlink() or not manifest_path.is_file():
        raise LifecycleError(f"bundle manifest is missing: {manifest_path}")
    try:
        manifest = json.loads(manifest_path.read_text("utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise LifecycleError(f"bundle manifest is unreadable: {exc}") from exc
    if not isinstance(manifest, dict):
        raise LifecycleError("bundle manifest must be an object")
    product = manifest.get("product")
    version = manifest.get("version")
    files = manifest.get("files")
    if product != "FoamCAD" or not isinstance(version, str) or not version.strip():
        raise LifecycleError("bundle identity is invalid")
    if not isinstance(files, list) or not files:
        raise LifecycleError("bundle manifest contains no files")
    seen = set()
    canonical = []
    byte_count = 0
    for index, entry in enumerate(files):
        if not isinstance(entry, dict):
            raise LifecycleError(f"manifest files[{index}] is not an object")
        relative = _safe_relative(entry.get("path"))
        key = relative.as_posix().casefold()
        if key in seen:
            raise LifecycleError(f"duplicate case-insensitive manifest path: {relative}")
        seen.add(key)
        expected_size = entry.get("size")
        expected_hash = entry.get("sha256")
        if not isinstance(expected_size, int) or expected_size < 0:
            raise LifecycleError(f"invalid size for {relative}")
        if not isinstance(expected_hash, str) or len(expected_hash) != 64:
            raise LifecycleError(f"invalid SHA-256 for {relative}")
        path = root.joinpath(*relative.parts)
        if path.is_symlink() or not path.is_file():
            raise LifecycleError(f"bundle file is missing or linked: {relative}")
        actual_size = path.stat().st_size
        actual_hash = _sha256(path)
        if actual_size != expected_size or actual_hash != expected_hash.lower():
            raise LifecycleError(f"bundle file failed integrity verification: {relative}")
        byte_count += actual_size
        canonical.append({"path": relative.as_posix(), "size": actual_size, "sha256": actual_hash})
    if reject_untracked:
        tracked = set(seen) | {"bundle-manifest.json"}
        actual = {
            path.relative_to(root).as_posix().casefold()
            for path in root.rglob("*")
            if path.is_file() and not path.is_symlink()
            # Running the build writes bytecode caches into its own tree (the embedded Python
            # ignores PYTHONDONTWRITEBYTECODE); Python never imports a __pycache__ .pyc without
            # its source, so they are derived data, not payload (Q22 / UX-8).
            and not (path.parent.name == "__pycache__" and path.suffix == ".pyc")
        }
        extras = sorted(actual - tracked)
        if extras:
            raise LifecycleError(f"bundle contains untracked files: {extras[:20]}")
    provenance = manifest.get("build_provenance") or {}
    return VerifiedBundle(
        root=str(root),
        product=product,
        version=version,
        manifest_sha256=_sha256(manifest_path),
        content_digest=_json_digest(sorted(canonical, key=lambda item: item["path"].casefold())),
        file_count=len(canonical),
        byte_count=byte_count,
        provenance_digest=str(provenance.get("record_digest", "")),
    )


@dataclass(frozen=True)
class InstallState:
    format: str
    version: int
    product: str
    active_slot: str | None
    active_version: str | None
    active_digest: str | None
    previous_slots: tuple[str, ...]
    installed_at_ns: int
    updated_at_ns: int
    generation: int

    @classmethod
    def empty(cls) -> "InstallState":
        now = _now_ns()
        return cls(FORMAT, FORMAT_VERSION, "FoamCAD", None, None, None, (), now, now, 0)

    @classmethod
    def from_dict(cls, value: dict) -> "InstallState":
        if value.get("format") != FORMAT or value.get("version") != FORMAT_VERSION:
            raise LifecycleError("unsupported install-state format")
        try:
            return cls(
                format=value["format"],
                version=int(value["version"]),
                product=str(value["product"]),
                active_slot=value.get("active_slot"),
                active_version=value.get("active_version"),
                active_digest=value.get("active_digest"),
                previous_slots=tuple(value.get("previous_slots", ())),
                installed_at_ns=int(value["installed_at_ns"]),
                updated_at_ns=int(value["updated_at_ns"]),
                generation=int(value["generation"]),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise LifecycleError(f"invalid install state: {exc}") from exc


@dataclass(frozen=True)
class LifecycleResult:
    action: str
    transaction_id: str
    before: InstallState
    after: InstallState
    recovered: bool
    evidence_path: str


class LifecycleLayout:
    def __init__(self, application_root: str | Path, user_data_root: str | Path):
        self.application_root = Path(application_root).resolve()
        self.user_data_root = Path(user_data_root).resolve()
        if self.application_root == self.user_data_root:
            raise LifecycleError("application and user-data roots must be different")
        try:
            self.user_data_root.relative_to(self.application_root)
        except ValueError:
            pass
        else:
            raise LifecycleError("user data must not be nested inside the application root")
        try:
            self.application_root.relative_to(self.user_data_root)
        except ValueError:
            pass
        else:
            raise LifecycleError("application files must not be nested inside user data")
        self.slots = self.application_root / "versions"
        self.transactions = self.application_root / ".transactions"
        self.state_path = self.application_root / "install-state.json"
        self.lock_path = self.application_root / ".lifecycle.lock"
        self.evidence = self.application_root / "lifecycle-evidence.jsonl"

    def slot(self, slot_id: str) -> Path:
        if not slot_id or any(character not in "abcdefghijklmnopqrstuvwxyz0123456789-." for character in slot_id):
            raise LifecycleError(f"invalid slot id: {slot_id!r}")
        return self.slots / slot_id


class LifecycleManager:
    """Single-writer lifecycle engine with deterministic fault injection."""

    CHECKPOINTS = (
        "validated",
        "journaled",
        "copied",
        "copy_verified",
        "state_committed",
        "cleanup_complete",
    )

    def __init__(
        self,
        application_root: str | Path,
        user_data_root: str | Path,
        *,
        clock_ns: Callable[[], int] = _now_ns,
        fault_at: str | None = None,
    ):
        self.layout = LifecycleLayout(application_root, user_data_root)
        self.clock_ns = clock_ns
        self.fault_at = fault_at
        if fault_at is not None and fault_at not in self.CHECKPOINTS:
            raise ValueError(f"unknown lifecycle fault checkpoint: {fault_at}")

    def _checkpoint(self, name: str) -> None:
        if self.fault_at == name:
            raise InjectedFailure(f"injected lifecycle failure at {name}")

    @contextmanager
    def _lock(self):
        self.layout.application_root.mkdir(parents=True, exist_ok=True)
        payload = json.dumps({"pid": os.getpid(), "host": platform.node(), "created_ns": self.clock_ns()})
        try:
            descriptor = os.open(self.layout.lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError as exc:
            raise LifecycleError(f"another lifecycle operation owns {self.layout.lock_path}") from exc
        try:
            os.write(descriptor, payload.encode("utf-8"))
            os.fsync(descriptor)
            os.close(descriptor)
            descriptor = -1
            yield
        finally:
            if descriptor >= 0:
                os.close(descriptor)
            self.layout.lock_path.unlink(missing_ok=True)

    def state(self) -> InstallState:
        if not self.layout.state_path.is_file():
            return InstallState.empty()
        try:
            raw = json.loads(self.layout.state_path.read_text("utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise LifecycleError(f"install state is unreadable: {exc}") from exc
        return InstallState.from_dict(raw)

    def active_path(self) -> Path | None:
        state = self.state()
        return self.layout.slot(state.active_slot) if state.active_slot else None

    def _slot_id(self, bundle: VerifiedBundle) -> str:
        safe_version = "".join(c.lower() if c.isalnum() or c in ".-" else "-" for c in bundle.version)
        return f"{safe_version}-{bundle.content_digest[:16]}"

    def _journal_path(self, transaction_id: str) -> Path:
        return self.layout.transactions / f"{transaction_id}.json"

    def _journal(self, transaction_id: str, payload: dict) -> None:
        _atomic_json(self._journal_path(transaction_id), {"format": JOURNAL_FORMAT, **payload})

    def _record_evidence(self, payload: dict) -> Path:
        self.layout.evidence.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(payload, sort_keys=True, separators=(",", ":")) + "\n"
        with self.layout.evidence.open("a", encoding="utf-8", newline="\n") as stream:
            stream.write(line)
            stream.flush()
            os.fsync(stream.fileno())
        return self.layout.evidence

    def _copy_bundle(self, source: Path, destination: Path) -> None:
        if destination.exists():
            raise LifecycleError(f"destination slot already exists: {destination}")
        destination.parent.mkdir(parents=True, exist_ok=True)

        def reject_links(path: str, names: Iterable[str]):
            rejected = []
            parent = Path(path)
            for name in names:
                if (parent / name).is_symlink():
                    rejected.append(name)
            if rejected:
                raise LifecycleError(f"bundle contains symbolic links: {rejected}")
            return set()

        shutil.copytree(source, destination, ignore=reject_links)

    def _commit_state(self, before: InstallState, slot: str, bundle: VerifiedBundle) -> InstallState:
        previous = tuple(
            item for item in (before.active_slot, *before.previous_slots)
            if item and item != slot
        )
        after = InstallState(
            format=FORMAT,
            version=FORMAT_VERSION,
            product="FoamCAD",
            active_slot=slot,
            active_version=bundle.version,
            active_digest=bundle.content_digest,
            previous_slots=previous[:10],
            installed_at_ns=before.installed_at_ns if before.active_slot else self.clock_ns(),
            updated_at_ns=self.clock_ns(),
            generation=before.generation + 1,
        )
        _atomic_json(self.layout.state_path, asdict(after))
        return after

    def install(self, candidate: str | Path, *, action: str = "install") -> LifecycleResult:
        candidate = Path(candidate).resolve()
        bundle = verify_bundle(candidate)
        self._checkpoint("validated")
        transaction_id = uuid.uuid4().hex
        recovered = False
        with self._lock():
            recovered = bool(self._recover_unlocked())
            before = self.state()
            if action == "install" and before.active_slot is not None:
                raise LifecycleError("clean install refused because FoamCAD is already installed")
            if action == "upgrade" and before.active_slot is None:
                raise LifecycleError("upgrade refused because FoamCAD is not installed")
            slot_id = self._slot_id(bundle)
            slot = self.layout.slot(slot_id)
            journal = {
                "transaction_id": transaction_id,
                "action": action,
                "phase": "prepared",
                "candidate": str(candidate),
                "slot": slot_id,
                "before": asdict(before),
                "bundle": asdict(bundle),
                "created_ns": self.clock_ns(),
            }
            self._journal(transaction_id, journal)
            self._checkpoint("journaled")
            if slot.exists():
                installed = verify_bundle(slot)
                if installed.content_digest != bundle.content_digest:
                    raise LifecycleError(f"existing slot digest mismatch: {slot}")
            else:
                self._copy_bundle(candidate, slot)
            journal["phase"] = "copied"
            self._journal(transaction_id, journal)
            self._checkpoint("copied")
            installed = verify_bundle(slot)
            if installed.content_digest != bundle.content_digest:
                raise LifecycleError("copied slot differs from candidate")
            journal["phase"] = "verified"
            self._journal(transaction_id, journal)
            self._checkpoint("copy_verified")
            after = self._commit_state(before, slot_id, installed)
            journal["phase"] = "committed"
            journal["after"] = asdict(after)
            self._journal(transaction_id, journal)
            self._checkpoint("state_committed")
            self._journal_path(transaction_id).unlink(missing_ok=True)
            self._checkpoint("cleanup_complete")
            evidence_path = self._record_evidence({
                "transaction_id": transaction_id,
                "action": action,
                "before": asdict(before),
                "after": asdict(after),
                "bundle": asdict(bundle),
                "recovered_before_action": recovered,
                "completed_ns": self.clock_ns(),
                "ok": True,
            })
            return LifecycleResult(action, transaction_id, before, after, recovered, str(evidence_path))

    def upgrade(self, candidate: str | Path) -> LifecycleResult:
        return self.install(candidate, action="upgrade")

    def rollback(self) -> LifecycleResult:
        transaction_id = uuid.uuid4().hex
        with self._lock():
            recovered = bool(self._recover_unlocked())
            before = self.state()
            if not before.active_slot or not before.previous_slots:
                raise LifecycleError("no previous installed version is available")
            target_slot = before.previous_slots[0]
            target = verify_bundle(self.layout.slot(target_slot))
            self._checkpoint("validated")
            journal = {
                "transaction_id": transaction_id,
                "action": "rollback",
                "phase": "verified",
                "slot": target_slot,
                "before": asdict(before),
                "created_ns": self.clock_ns(),
            }
            self._journal(transaction_id, journal)
            self._checkpoint("journaled")
            previous = (before.active_slot, *before.previous_slots[1:])
            after = InstallState(
                FORMAT, FORMAT_VERSION, "FoamCAD", target_slot, target.version,
                target.content_digest, tuple(item for item in previous if item),
                before.installed_at_ns, self.clock_ns(), before.generation + 1,
            )
            _atomic_json(self.layout.state_path, asdict(after))
            journal.update({"phase": "committed", "after": asdict(after)})
            self._journal(transaction_id, journal)
            self._checkpoint("state_committed")
            self._journal_path(transaction_id).unlink(missing_ok=True)
            self._checkpoint("cleanup_complete")
            evidence = self._record_evidence({
                "transaction_id": transaction_id, "action": "rollback",
                "before": asdict(before), "after": asdict(after),
                "recovered_before_action": recovered, "completed_ns": self.clock_ns(), "ok": True,
            })
            return LifecycleResult("rollback", transaction_id, before, after, recovered, str(evidence))

    def repair(self, candidate: str | Path) -> LifecycleResult:
        bundle = verify_bundle(candidate)
        transaction_id = uuid.uuid4().hex
        with self._lock():
            recovered = bool(self._recover_unlocked())
            before = self.state()
            if not before.active_slot or before.active_digest != bundle.content_digest:
                raise LifecycleError("repair media does not match the active version")
            active = self.layout.slot(before.active_slot)
            try:
                installed = verify_bundle(active)
            except LifecycleError:
                installed = None
            if installed is not None and installed.content_digest == before.active_digest:
                raise LifecycleError("repair refused because the installation is already intact")

            staging = self.layout.slots / f".repair-{transaction_id}"
            diagnostic = self.layout.slots / f".corrupt-{transaction_id}"
            journal = {
                "transaction_id": transaction_id,
                "action": "repair",
                "phase": "prepared",
                "candidate": str(candidate),
                "slot": before.active_slot,
                "staging": staging.name,
                "diagnostic": diagnostic.name,
                "before": asdict(before),
                "created_ns": self.clock_ns(),
            }
            # The journal exists before the active slot is touched.  Recovery
            # can therefore restore either side of every following rename.
            self._journal(transaction_id, journal)
            self._checkpoint("journaled")
            self._copy_bundle(Path(candidate), staging)
            journal["phase"] = "copied"
            self._journal(transaction_id, journal)
            self._checkpoint("copied")
            staged = verify_bundle(staging)
            if staged.content_digest != bundle.content_digest:
                raise LifecycleError("repair staging copy differs from candidate")
            journal["phase"] = "verified"
            self._journal(transaction_id, journal)
            self._checkpoint("copy_verified")
            if active.exists():
                os.replace(active, diagnostic)
            os.replace(staging, active)
            after = InstallState(
                before.format, before.version, before.product,
                before.active_slot, bundle.version, bundle.content_digest,
                before.previous_slots, before.installed_at_ns,
                self.clock_ns(), before.generation + 1,
            )
            _atomic_json(self.layout.state_path, asdict(after))
            journal.update({"phase": "committed", "after": asdict(after)})
            self._journal(transaction_id, journal)
            self._checkpoint("state_committed")
            if diagnostic.exists():
                shutil.rmtree(diagnostic)
            self._journal_path(transaction_id).unlink(missing_ok=True)
            self._checkpoint("cleanup_complete")
            evidence = self._record_evidence({
                "transaction_id": transaction_id, "action": "repair",
                "before": asdict(before), "after": asdict(after),
                "bundle": asdict(bundle), "recovered_before_action": recovered,
                "completed_ns": self.clock_ns(), "ok": True,
            })
            return LifecycleResult("repair", transaction_id, before, after, recovered, str(evidence))

    def uninstall(self, *, purge_user_data: bool = False, confirmation: str = "") -> LifecycleResult:
        if purge_user_data and confirmation != PURGE_CONFIRMATION:
            raise LifecycleError("user-data purge requires the exact confirmation token")
        transaction_id = uuid.uuid4().hex
        with self._lock():
            recovered = bool(self._recover_unlocked())
            before = self.state()
            if before.active_slot is None and not self.layout.slots.exists():
                raise LifecycleError("FoamCAD is not installed")
            journal = {
                "transaction_id": transaction_id, "action": "uninstall",
                "phase": "prepared", "before": asdict(before), "created_ns": self.clock_ns(),
                "purge_user_data": purge_user_data,
            }
            self._journal(transaction_id, journal)
            self._checkpoint("journaled")
            if self.layout.slots.exists():
                shutil.rmtree(self.layout.slots)
            self._checkpoint("copied")
            after = InstallState.empty()
            after = InstallState(
                after.format, after.version, after.product, None, None, None, (),
                before.installed_at_ns, self.clock_ns(), before.generation + 1,
            )
            _atomic_json(self.layout.state_path, asdict(after))
            self._checkpoint("state_committed")
            if purge_user_data and self.layout.user_data_root.exists():
                shutil.rmtree(self.layout.user_data_root)
            self._journal_path(transaction_id).unlink(missing_ok=True)
            self._checkpoint("cleanup_complete")
            evidence = self._record_evidence({
                "transaction_id": transaction_id, "action": "uninstall",
                "before": asdict(before), "after": asdict(after),
                "user_data_preserved": not purge_user_data,
                "recovered_before_action": recovered, "completed_ns": self.clock_ns(), "ok": True,
            })
            return LifecycleResult("uninstall", transaction_id, before, after, recovered, str(evidence))

    def verify_installation(self) -> dict:
        state = self.state()
        errors = []
        bundle = None
        if state.active_slot:
            try:
                bundle = verify_bundle(self.layout.slot(state.active_slot))
                if bundle.content_digest != state.active_digest:
                    errors.append("active slot digest differs from install state")
                if bundle.version != state.active_version:
                    errors.append("active slot version differs from install state")
            except LifecycleError as exc:
                errors.append(str(exc))
        elif self.layout.slots.exists() and any(self.layout.slots.iterdir()):
            errors.append("version slots exist without an active install")
        return {
            "ok": not errors,
            "state": asdict(state),
            "active_bundle": asdict(bundle) if bundle else None,
            "errors": errors,
            "user_data_exists": self.layout.user_data_root.exists(),
        }

    def _recover_unlocked(self) -> tuple[str, ...]:
        if not self.layout.transactions.exists():
            return ()
        recovered = []
        for path in sorted(self.layout.transactions.glob("*.json")):
            try:
                journal = json.loads(path.read_text("utf-8"))
                if journal.get("format") != JOURNAL_FORMAT:
                    raise LifecycleError(f"unknown journal format: {path}")
                action = journal.get("action")
                phase = journal.get("phase")
                before = InstallState.from_dict(journal["before"])
                if phase == "committed" and journal.get("after"):
                    after = InstallState.from_dict(journal["after"])
                    _atomic_json(self.layout.state_path, asdict(after))
                    if action == "repair":
                        diagnostic = self.layout.slots / str(journal.get("diagnostic", ""))
                        staging = self.layout.slots / str(journal.get("staging", ""))
                        if diagnostic != self.layout.slots and diagnostic.exists():
                            shutil.rmtree(diagnostic)
                        if staging != self.layout.slots and staging.exists():
                            shutil.rmtree(staging)
                else:
                    _atomic_json(self.layout.state_path, asdict(before))
                    if action in ("install", "upgrade"):
                        slot_id = journal.get("slot")
                        # A candidate may already be a valid rollback slot.  It
                        # predates this transaction and must survive recovery.
                        protected = {before.active_slot, *before.previous_slots}
                        if slot_id and slot_id not in protected:
                            slot = self.layout.slot(slot_id)
                            if slot.exists():
                                shutil.rmtree(slot)
                    elif action == "repair":
                        active = self.layout.slot(before.active_slot)
                        diagnostic = self.layout.slots / str(journal.get("diagnostic", ""))
                        staging = self.layout.slots / str(journal.get("staging", ""))
                        if diagnostic != self.layout.slots and diagnostic.exists():
                            if active.exists():
                                shutil.rmtree(active)
                            os.replace(diagnostic, active)
                        if staging != self.layout.slots and staging.exists():
                            shutil.rmtree(staging)
                path.unlink()
                recovered.append(journal.get("transaction_id", path.stem))
            except Exception as exc:
                raise LifecycleError(f"cannot recover lifecycle journal {path}: {exc}") from exc
        return tuple(recovered)

    def recover(self) -> tuple[str, ...]:
        with self._lock():
            return self._recover_unlocked()


def _manager(args) -> LifecycleManager:
    return LifecycleManager(args.application_root, args.user_data_root)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--application-root", type=Path, required=True)
    parser.add_argument("--user-data-root", type=Path, required=True)
    sub = parser.add_subparsers(dest="action", required=True)
    for name in ("install", "upgrade", "repair"):
        command = sub.add_parser(name)
        command.add_argument("candidate", type=Path)
    sub.add_parser("rollback")
    uninstall = sub.add_parser("uninstall")
    uninstall.add_argument("--purge-user-data", action="store_true")
    uninstall.add_argument("--confirmation", default="")
    sub.add_parser("verify")
    sub.add_parser("recover")
    args = parser.parse_args(argv)
    manager = _manager(args)
    if args.action == "install":
        result = manager.install(args.candidate)
        payload = asdict(result)
    elif args.action == "upgrade":
        payload = asdict(manager.upgrade(args.candidate))
    elif args.action == "repair":
        payload = asdict(manager.repair(args.candidate))
    elif args.action == "rollback":
        payload = asdict(manager.rollback())
    elif args.action == "uninstall":
        payload = asdict(manager.uninstall(
            purge_user_data=args.purge_user_data, confirmation=args.confirmation
        ))
    elif args.action == "recover":
        payload = {"recovered": manager.recover()}
    else:
        payload = manager.verify_installation()
    print(json.dumps(payload, indent=2, sort_keys=True))
    return 0 if payload.get("ok", True) else 2


if __name__ == "__main__":
    raise SystemExit(main())
