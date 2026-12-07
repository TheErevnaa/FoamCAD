# SPDX-License-Identifier: LGPL-2.1-or-later
"""Deterministic offline exchange bundles for closure workers."""

from __future__ import annotations

import json
import os
import tempfile
import zipfile
from dataclasses import asdict
from pathlib import Path, PurePosixPath
from typing import Mapping, Sequence

from .control import CampaignSpec, ControlError, TaskLease
from .control_recipe import ExecutionRecipe
from .model import canonical_bytes, digest_file, digest_value, relative_path, utc_ns


MAX_MEMBERS = 10_000
MAX_MEMBER_BYTES = 8 * 1024 * 1024 * 1024
MAX_TOTAL_BYTES = 32 * 1024 * 1024 * 1024


def _safe_member(name: str) -> str:
    normalized = name.replace("\\", "/")
    path = PurePosixPath(normalized)
    if path.is_absolute() or not path.parts or any(item in {"", ".", ".."} for item in path.parts):
        raise ControlError(f"unsafe exchange member: {name!r}")
    if ":" in path.parts[0]:
        raise ControlError(f"exchange member has drive prefix: {name!r}")
    return path.as_posix()


def _zip_info(name: str, mode: int = 0o644) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(_safe_member(name), (1980, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    info.external_attr = (mode & 0xFFFF) << 16
    info.create_system = 3
    return info


def create_request_bundle(
    output: str | Path,
    spec: CampaignSpec,
    lease: TaskLease,
    recipe: ExecutionRecipe,
    *,
    inputs: Mapping[str, str | Path] = {},
) -> dict:
    output = Path(output).resolve()
    if output.exists():
        raise ControlError(f"request bundle destination already exists: {output}")
    if lease.task_id != recipe.task_id or recipe.spec_sha256 != spec.spec_sha256:
        raise ControlError("lease, recipe, and campaign specification do not agree")
    members = []
    payloads: dict[str, bytes] = {}
    request = {
        "format": "foamcad.closure-worker-request",
        "version": 1,
        "campaign": spec.to_dict(),
        "task": spec.task(lease.task_id).to_dict(),
        "lease": asdict(lease) | {"lease_sha256": lease.lease_sha256},
        "recipe": asdict(recipe) | {"recipe_sha256": recipe.recipe_sha256},
        "created_ns": utc_ns(),
    }
    payloads["request.json"] = json.dumps(request, indent=2, sort_keys=True).encode("utf-8") + b"\n"
    for member_name, source_value in sorted(inputs.items()):
        member = _safe_member(f"input/{relative_path(member_name)}")
        source = Path(source_value).resolve()
        if source.is_symlink() or not source.is_file():
            raise ControlError(f"request input must be a regular file: {source}")
        if source.stat().st_size > MAX_MEMBER_BYTES:
            raise ControlError(f"request input exceeds member limit: {source}")
        payloads[member] = source.read_bytes()
    for name, payload in sorted(payloads.items()):
        members.append({"path": name, "sha256": digest_value({"bytes": payload.hex()}), "size": len(payload)})
    manifest_body = {
        "format": "foamcad.closure-exchange-manifest",
        "version": 1,
        "direction": "request",
        "lease_sha256": lease.lease_sha256,
        "members": members,
    }
    manifest = manifest_body | {"manifest_sha256": digest_value(manifest_body)}
    payloads["manifest.json"] = json.dumps(manifest, indent=2, sort_keys=True).encode("utf-8") + b"\n"
    output.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary_name = tempfile.mkstemp(prefix=f".{output.name}.", suffix=".tmp", dir=str(output.parent))
    os.close(handle)
    temporary = Path(temporary_name)
    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9, allowZip64=True) as archive:
            for name, payload in sorted(payloads.items()):
                archive.writestr(_zip_info(name), payload)
        os.replace(temporary, output)
    finally:
        temporary.unlink(missing_ok=True)
    return {
        "path": str(output),
        "sha256": digest_file(output),
        "size": output.stat().st_size,
        "manifest": manifest,
    }


def inspect_bundle(path: str | Path, *, expected_direction: str = "") -> dict:
    path = Path(path).resolve()
    if path.is_symlink() or not path.is_file():
        raise ControlError(f"exchange bundle must be a regular file: {path}")
    members = []
    total = 0
    names = set()
    with zipfile.ZipFile(path, "r") as archive:
        infos = archive.infolist()
        if len(infos) > MAX_MEMBERS:
            raise ControlError("exchange bundle has too many members")
        for info in infos:
            name = _safe_member(info.filename)
            if name in names:
                raise ControlError(f"duplicate exchange member: {name}")
            names.add(name)
            if info.is_dir():
                continue
            if info.file_size > MAX_MEMBER_BYTES:
                raise ControlError(f"exchange member exceeds size limit: {name}")
            total += info.file_size
            if total > MAX_TOTAL_BYTES:
                raise ControlError("exchange bundle exceeds total size limit")
            payload = archive.read(info)
            members.append({"path": name, "sha256": digest_value({"bytes": payload.hex()}), "size": len(payload)})
        if "manifest.json" not in names:
            raise ControlError("exchange bundle has no manifest")
        try:
            manifest = json.loads(archive.read("manifest.json"))
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise ControlError(f"exchange manifest is invalid: {exc}") from exc
    if manifest.get("format") != "foamcad.closure-exchange-manifest" or manifest.get("version") != 1:
        raise ControlError("unsupported exchange manifest")
    direction = manifest.get("direction")
    if direction not in {"request", "response"}:
        raise ControlError("exchange direction is invalid")
    if expected_direction and direction != expected_direction:
        raise ControlError(f"exchange direction is {direction}, expected {expected_direction}")
    body = {key: value for key, value in manifest.items() if key != "manifest_sha256"}
    if manifest.get("manifest_sha256") != digest_value(body):
        raise ControlError("exchange manifest digest mismatch")
    observed = {item["path"]: item for item in members if item["path"] != "manifest.json"}
    declared = {item["path"]: item for item in manifest.get("members", [])}
    if observed != declared:
        raise ControlError("exchange member inventory differs from manifest")
    return {
        "format": "foamcad.closure-exchange-audit",
        "version": 1,
        "path": str(path),
        "sha256": digest_file(path),
        "size": path.stat().st_size,
        "direction": direction,
        "lease_sha256": manifest.get("lease_sha256"),
        "members": members,
        "decision": "pass",
        "created_ns": utc_ns(),
    }


def extract_request(path: str | Path, destination: str | Path) -> dict:
    audit = inspect_bundle(path, expected_direction="request")
    destination = Path(destination).resolve()
    if destination.exists() and any(destination.iterdir()):
        raise ControlError("exchange extraction destination must be new or empty")
    destination.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(Path(path).resolve(), "r") as archive:
        for info in archive.infolist():
            name = _safe_member(info.filename)
            if info.is_dir():
                continue
            target = (destination / name).resolve()
            try:
                target.relative_to(destination)
            except ValueError as exc:
                raise ControlError(f"exchange extraction escaped destination: {name}") from exc
            target.parent.mkdir(parents=True, exist_ok=True)
            if target.exists():
                raise ControlError(f"exchange extraction would overwrite: {name}")
            payload = archive.read(info)
            target.write_bytes(payload)
    return audit | {"destination": str(destination)}
