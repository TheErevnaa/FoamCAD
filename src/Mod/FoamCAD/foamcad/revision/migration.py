# SPDX-License-Identifier: LGPL-2.1-or-later
"""Explicit, deterministic migrations for persisted FoamCAD metadata."""

from __future__ import annotations

from copy import deepcopy


class MigrationError(RuntimeError):
    """Stored metadata has no safe migration path."""


CURRENT_SCHEMA_VERSION = 1


def _v0_to_v1(payload: dict) -> dict:
    migrated = deepcopy(payload)
    for region in migrated.get("regions", []):
        region.setdefault("profile_name", "openfoam")
        sem_id = str(region.get("sem_id", ""))
        intent = (
            "publish_as_surface" if sem_id.startswith("surfreg_")
            else "fluid_volume" if sem_id.startswith("volreg_")
            else "authoring_geometry"
        )
        region.setdefault("intent", intent)
        # Migration preserves data; it never invents evidence that a human or
        # the reconciliation ladder accepted a critical boundary.
        region.setdefault("review_state", "unreviewed")
        region.setdefault("owner", "")
        region.setdefault("description", "")
        region.setdefault("tags", [])
        region.setdefault("color", None)
        region.setdefault("locked", False)
    for membership in migrated.get("memberships", []):
        membership.setdefault("status", "current")
        membership.setdefault("signatures", {})
    migrated["schema_version"] = 1
    return migrated


_MIGRATIONS = {0: _v0_to_v1}


def migrate_payload(payload: dict, *, target: int = CURRENT_SCHEMA_VERSION) -> dict:
    """Return a migrated copy; never modify the caller's source payload."""
    if not isinstance(payload, dict):
        raise MigrationError(f"expected metadata object, got {type(payload).__name__}")
    version = payload.get("schema_version")
    if not isinstance(version, int) or isinstance(version, bool):
        raise MigrationError("metadata schema_version must be an integer")
    if version > target:
        raise MigrationError(
            f"metadata schema {version} is newer than supported target {target}"
        )
    migrated = deepcopy(payload)
    while version < target:
        migration = _MIGRATIONS.get(version)
        if migration is None:
            raise MigrationError(f"no migration path from metadata schema {version}")
        migrated = migration(migrated)
        next_version = migrated.get("schema_version")
        if next_version != version + 1:
            raise MigrationError(f"migration from schema {version} did not advance once")
        version = next_version
    return migrated
