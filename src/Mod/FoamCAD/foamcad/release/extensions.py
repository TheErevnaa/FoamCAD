# SPDX-License-Identifier: LGPL-2.1-or-later
"""Extension inventory, trust policy, and locked-manifest evaluation."""

from __future__ import annotations

import fnmatch
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterable, Mapping, Sequence

from ..capability.modes import WORKER_INTERACTIVE_REFUSAL
from .model import Decision, ReleaseDataError, digest_file, digest_value, identifier, relative_path, sha256_text, utc_ns, unique


class ExtensionError(ReleaseDataError):
    """Extension metadata or staged extension state violates policy."""


@dataclass(frozen=True)
class ExtensionPermission:
    permission: str
    rationale: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "permission", identifier(self.permission))
        if not self.rationale.strip():
            raise ExtensionError("extension permission requires rationale")


@dataclass(frozen=True)
class ExtensionDefinition:
    extension_id: str
    version: str
    publisher: str
    root: str
    entry_points: tuple[str, ...]
    permissions: tuple[ExtensionPermission, ...]
    files: tuple[tuple[str, str], ...]
    signature_sha256: str = ""
    production_approved: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "extension_id", identifier(self.extension_id))
        if not self.version.strip() or not self.publisher.strip():
            raise ExtensionError("extension version and publisher are required")
        object.__setattr__(self, "root", relative_path(self.root))
        object.__setattr__(self, "entry_points", unique(self.entry_points, what="extension entry points"))
        for entry in self.entry_points:
            relative_path(entry, field_name="extension entry point")
        permissions = [item.permission for item in self.permissions]
        unique(permissions, what="extension permissions")
        file_paths = []
        for path, digest in self.files:
            file_paths.append(relative_path(path, field_name="extension file"))
            sha256_text(digest, field_name="extension file digest")
        unique((item.casefold() for item in file_paths), what="extension files")
        if self.signature_sha256:
            object.__setattr__(self, "signature_sha256", sha256_text(self.signature_sha256))

    @property
    def manifest_sha256(self) -> str:
        return digest_value(asdict(self))


@dataclass(frozen=True)
class ExtensionPolicy:
    allowed_publishers: tuple[str, ...]
    allowed_permissions: tuple[str, ...]
    forbidden_permissions: tuple[str, ...]
    require_signature: bool = True
    require_production_approval: bool = True
    reject_untracked_files: bool = True

    def __post_init__(self) -> None:
        if not self.allowed_publishers:
            raise ExtensionError("extension policy needs allowed publishers")
        overlap = set(self.allowed_permissions) & set(self.forbidden_permissions)
        if overlap:
            raise ExtensionError(f"extension permissions are both allowed and forbidden: {sorted(overlap)}")


def inventory(root: Path) -> tuple[tuple[str, str], ...]:
    root = root.resolve()
    if not root.is_dir():
        raise ExtensionError(f"extension root does not exist: {root}")
    result = []
    for path in sorted(item for item in root.rglob("*") if item.is_file()):
        if path.is_symlink():
            raise ExtensionError(f"extension symlink is forbidden: {path}")
        result.append((path.relative_to(root).as_posix(), digest_file(path)))
    return tuple(result)


def evaluate_extension(definition: ExtensionDefinition, policy: ExtensionPolicy, staged_root: Path) -> dict:
    findings = []
    if definition.publisher not in policy.allowed_publishers:
        findings.append("publisher is not approved")
    if policy.require_signature and not definition.signature_sha256:
        findings.append("extension signature is missing")
    if policy.require_production_approval and not definition.production_approved:
        findings.append("production approval is missing")
    for permission in definition.permissions:
        if permission.permission in policy.forbidden_permissions:
            findings.append(f"permission is forbidden: {permission.permission}")
        elif permission.permission not in policy.allowed_permissions:
            findings.append(f"permission is not allowlisted: {permission.permission}")
    actual = dict(inventory(staged_root))
    declared = dict(definition.files)
    for path in sorted(set(declared) - set(actual)):
        findings.append(f"declared extension file is missing: {path}")
    for path in sorted(set(actual) - set(declared)):
        if policy.reject_untracked_files:
            findings.append(f"untracked extension file: {path}")
    for path in sorted(set(actual) & set(declared)):
        if actual[path] != declared[path]:
            findings.append(f"extension file digest mismatch: {path}")
    for entry in definition.entry_points:
        if entry not in actual:
            findings.append(f"extension entry point is missing: {entry}")
    return {
        "extension_id": definition.extension_id,
        "version": definition.version,
        "manifest_sha256": definition.manifest_sha256,
        "findings": findings,
        "decision": (Decision.PASS if not findings else Decision.FAIL).value,
    }


def evaluate_registry(
    definitions: Sequence[ExtensionDefinition],
    policy: ExtensionPolicy,
    root: Path,
    *,
    profile: str,
) -> dict:
    unique((item.extension_id for item in definitions), what="extension definitions")
    if profile not in {"standard", "full", "worker"}:
        raise ExtensionError("unknown product profile")
    results = []
    findings = []
    if profile == "worker" and definitions:
        findings.append(WORKER_INTERACTIVE_REFUSAL)
    for definition in definitions:
        staged = root / definition.root
        result = evaluate_extension(definition, policy, staged)
        results.append(result)
        findings.extend(f"{definition.extension_id}: {item}" for item in result["findings"])
    body = {
        "format": "foamcad.extension-registry-audit",
        "version": 1,
        "profile": profile,
        "definitions": [asdict(item) | {"manifest_sha256": item.manifest_sha256} for item in definitions],
        "results": results,
        "findings": findings,
        "decision": (Decision.PASS if not findings else Decision.FAIL).value,
        "formal_approval": "required-external",
        "created_ns": utc_ns(),
    }
    return body | {"registry_sha256": digest_value(body)}
