# SPDX-License-Identifier: LGPL-2.1-or-later
"""Before/after installation ownership and residual-state evaluation."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Mapping, Sequence

from .model import Decision, ReleaseDataError, digest_value, relative_path, sha256_text, utc_ns, unique


class InstallProbeError(ReleaseDataError):
    """Installation state inventory is malformed or unsafe."""


@dataclass(frozen=True)
class FileState:
    path: str
    sha256: str
    size: int
    owner: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "path", relative_path(self.path))
        object.__setattr__(self, "sha256", sha256_text(self.sha256))
        if self.size < 0 or not self.owner.strip():
            raise InstallProbeError("file size and owner are required")


@dataclass(frozen=True)
class RegistrationState:
    kind: str
    identity: str
    value_sha256: str
    owner: str

    def __post_init__(self) -> None:
        if self.kind not in {"registry", "service", "scheduled-task", "shortcut", "file-association", "environment"}:
            raise InstallProbeError("unknown registration kind")
        if not self.identity.strip() or not self.owner.strip():
            raise InstallProbeError("registration identity and owner are required")
        object.__setattr__(self, "value_sha256", sha256_text(self.value_sha256))


@dataclass(frozen=True)
class SystemSnapshot:
    snapshot_id: str
    files: tuple[FileState, ...]
    registrations: tuple[RegistrationState, ...]
    running_processes: tuple[str, ...]
    captured_ns: int

    def __post_init__(self) -> None:
        if not self.snapshot_id.strip() or self.captured_ns <= 0:
            raise InstallProbeError("snapshot identity and capture time are required")
        unique((item.path.casefold() for item in self.files), what="snapshot files")
        unique(((item.kind, item.identity.casefold()) for item in self.registrations), what="snapshot registrations")
        unique((item.casefold() for item in self.running_processes), what="running processes")

    @property
    def snapshot_sha256(self) -> str:
        return digest_value(asdict(self))


@dataclass(frozen=True)
class OwnershipManifest:
    product_owner: str
    files: tuple[str, ...]
    registrations: tuple[tuple[str, str], ...]
    user_data_roots: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.product_owner.strip():
            raise InstallProbeError("product owner is required")
        normalized = tuple(relative_path(item) for item in self.files)
        object.__setattr__(self, "files", unique(normalized, what="owned files"))
        unique(((kind, identity.casefold()) for kind, identity in self.registrations), what="owned registrations")
        for root in self.user_data_roots:
            if not root.strip():
                raise InstallProbeError("user data root must not be empty")


def _files(snapshot: SystemSnapshot) -> dict[str, FileState]:
    return {item.path.casefold(): item for item in snapshot.files}


def _registrations(snapshot: SystemSnapshot) -> dict[tuple[str, str], RegistrationState]:
    return {(item.kind, item.identity.casefold()): item for item in snapshot.registrations}


def evaluate_install(before: SystemSnapshot, after: SystemSnapshot, ownership: OwnershipManifest) -> dict:
    if after.captured_ns < before.captured_ns:
        raise InstallProbeError("after snapshot predates before snapshot")
    old_files, new_files = _files(before), _files(after)
    old_regs, new_regs = _registrations(before), _registrations(after)
    findings = []
    expected_files = {item.casefold() for item in ownership.files}
    created_files = set(new_files) - set(old_files)
    for missing in sorted(expected_files - set(new_files)):
        findings.append(f"owned file was not installed: {missing}")
    for unexpected in sorted(created_files - expected_files):
        if new_files[unexpected].owner == ownership.product_owner:
            findings.append(f"product created undeclared file: {new_files[unexpected].path}")
    expected_regs = {(kind, identity.casefold()) for kind, identity in ownership.registrations}
    created_regs = set(new_regs) - set(old_regs)
    for missing in sorted(expected_regs - set(new_regs)):
        findings.append(f"owned registration was not installed: {missing}")
    for unexpected in sorted(created_regs - expected_regs):
        if new_regs[unexpected].owner == ownership.product_owner:
            findings.append(f"product created undeclared registration: {unexpected}")
    body = {
        "format": "foamcad.install-probe",
        "version": 1,
        "operation": "install",
        "before_sha256": before.snapshot_sha256,
        "after_sha256": after.snapshot_sha256,
        "created_files": sorted(created_files),
        "created_registrations": [list(item) for item in sorted(created_regs)],
        "findings": findings,
        "decision": (Decision.PASS if not findings else Decision.FAIL).value,
        "created_ns": utc_ns(),
    }
    return body | {"probe_sha256": digest_value(body)}


def evaluate_uninstall(installed: SystemSnapshot, after: SystemSnapshot, ownership: OwnershipManifest) -> dict:
    if after.captured_ns < installed.captured_ns:
        raise InstallProbeError("uninstall snapshot predates installed snapshot")
    installed_files, final_files = _files(installed), _files(after)
    installed_regs, final_regs = _registrations(installed), _registrations(after)
    findings = []
    residual_files = []
    for relative in ownership.files:
        key = relative.casefold()
        if key in final_files:
            residual_files.append(final_files[key].path)
            findings.append(f"owned file remains after uninstall: {final_files[key].path}")
    residual_regs = []
    for kind, identity in ownership.registrations:
        key = (kind, identity.casefold())
        if key in final_regs:
            residual_regs.append(key)
            findings.append(f"owned registration remains after uninstall: {key}")
    removed_unowned = []
    for key, state in installed_files.items():
        if key not in final_files and key not in {item.casefold() for item in ownership.files}:
            removed_unowned.append(state.path)
            findings.append(f"uninstall removed unowned file: {state.path}")
    user_data_removed = []
    for root in ownership.user_data_roots:
        prefix = root.replace("\\", "/").casefold().rstrip("/") + "/"
        before_user = {key for key in installed_files if key.startswith(prefix)}
        after_user = {key for key in final_files if key.startswith(prefix)}
        for key in sorted(before_user - after_user):
            user_data_removed.append(installed_files[key].path)
            findings.append(f"uninstall removed user data: {installed_files[key].path}")
    running = [item for item in after.running_processes if item.casefold().startswith("foamcad")]
    if running:
        findings.append(f"product processes remain after uninstall: {running}")
    body = {
        "format": "foamcad.install-probe",
        "version": 1,
        "operation": "uninstall",
        "before_sha256": installed.snapshot_sha256,
        "after_sha256": after.snapshot_sha256,
        "residual_files": residual_files,
        "residual_registrations": [list(item) for item in residual_regs],
        "removed_unowned": removed_unowned,
        "user_data_removed": user_data_removed,
        "findings": findings,
        "decision": (Decision.PASS if not findings else Decision.FAIL).value,
        "created_ns": utc_ns(),
    }
    return body | {"probe_sha256": digest_value(body)}
