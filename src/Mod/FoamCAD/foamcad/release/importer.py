# SPDX-License-Identifier: LGPL-2.1-or-later
"""Quarantine and validation boundary for externally produced evidence."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

from .model import ReleaseDataError, atomic_json, digest_file, digest_value, relative_path, sha256_text, utc_ns
from .schemas import SchemaRegistry


class ImportError(ReleaseDataError):
    """External evidence cannot cross the quarantine boundary."""


@dataclass(frozen=True)
class ImportExpectation:
    artifact_format: str
    artifact_sha256: str
    candidate_id: str
    producer_id: str
    environment_id: str
    allow_test_double: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "artifact_sha256", sha256_text(self.artifact_sha256))
        for name in ("artifact_format", "candidate_id", "producer_id", "environment_id"):
            if not getattr(self, name).strip():
                raise ImportError(f"{name} must not be empty")


@dataclass(frozen=True)
class ImportedArtifact:
    import_id: str
    source_name: str
    stored_path: str
    artifact_format: str
    artifact_sha256: str
    candidate_id: str
    producer_id: str
    environment_id: str
    imported_ns: int

    def to_dict(self) -> dict:
        return asdict(self)


def _load_object(path: Path, maximum_bytes: int) -> dict[str, Any]:
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise ImportError(f"external artifact is unreadable: {exc}") from exc
    if size <= 0 or size > maximum_bytes:
        raise ImportError(f"external artifact size {size} is outside 1..{maximum_bytes}")
    try:
        value = json.loads(path.read_text("utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ImportError(f"external artifact is not valid UTF-8 JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise ImportError("external artifact root must be an object")
    return value


def inspect(
    source: Path,
    expectation: ImportExpectation,
    schemas: SchemaRegistry,
    *,
    maximum_bytes: int = 64 * 1024 * 1024,
) -> tuple[dict[str, Any], tuple[str, ...]]:
    value = _load_object(source, maximum_bytes)
    failures = []
    actual_digest = digest_file(source)
    if actual_digest != expectation.artifact_sha256:
        failures.append("transport digest does not match expectation")
    try:
        descriptor = schemas.check_envelope(value)
        if descriptor.artifact_format != expectation.artifact_format:
            failures.append("artifact format does not match expectation")
        failures.extend(schemas.validate(value))
    except ReleaseDataError as exc:
        failures.append(str(exc))
    if value.get("candidate_id") != expectation.candidate_id:
        failures.append("candidate binding does not match expectation")
    producer = value.get("producer", {})
    if not isinstance(producer, Mapping):
        failures.append("producer must be an object")
        producer = {}
    if producer.get("producer_id") != expectation.producer_id:
        failures.append("producer identity does not match expectation")
    if producer.get("environment_id") != expectation.environment_id:
        failures.append("environment identity does not match expectation")
    if producer.get("test_double") is True and not expectation.allow_test_double:
        failures.append("test-double evidence is not permitted")
    if value.get("decision") == "pass" and value.get("external_results_supplied") is False:
        failures.append("template-only artifact cannot carry a pass decision")
    return value, tuple(sorted(set(failures)))


def import_artifact(
    source: Path,
    destination: Path,
    expectation: ImportExpectation,
    schemas: SchemaRegistry,
    *,
    maximum_bytes: int = 64 * 1024 * 1024,
) -> ImportedArtifact:
    source = source.resolve()
    destination = destination.resolve()
    value, failures = inspect(source, expectation, schemas, maximum_bytes=maximum_bytes)
    if failures:
        raise ImportError("external artifact rejected: " + "; ".join(failures))
    destination.mkdir(parents=True, exist_ok=True)
    artifact_digest = digest_file(source)
    import_id = digest_value({
        "artifact_sha256": artifact_digest,
        "candidate_id": expectation.candidate_id,
        "producer_id": expectation.producer_id,
        "environment_id": expectation.environment_id,
    })
    relative = relative_path(f"objects/{artifact_digest[:2]}/{artifact_digest}.json")
    target = destination / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        if digest_file(target) != artifact_digest:
            raise ImportError("content-addressed destination is corrupt")
    else:
        handle, temporary_name = tempfile.mkstemp(prefix=".import-", suffix=".tmp", dir=target.parent)
        os.close(handle)
        temporary = Path(temporary_name)
        try:
            shutil.copyfile(source, temporary)
            if digest_file(temporary) != artifact_digest:
                raise ImportError("artifact changed while crossing quarantine")
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
    record = ImportedArtifact(
        import_id,
        source.name,
        relative,
        expectation.artifact_format,
        artifact_digest,
        expectation.candidate_id,
        expectation.producer_id,
        expectation.environment_id,
        utc_ns(),
    )
    record_path = destination / "imports" / f"{import_id}.json"
    if record_path.exists():
        existing = _load_object(record_path, maximum_bytes)
        stable = record.to_dict()
        stable.pop("imported_ns")
        existing.pop("imported_ns", None)
        if existing != stable:
            raise ImportError("existing import record conflicts with artifact")
    else:
        atomic_json(record_path, record.to_dict())
    return record


def audit_imports(destination: Path) -> tuple[str, ...]:
    destination = destination.resolve()
    failures = []
    records = destination / "imports"
    if not records.is_dir():
        return ("import record directory is missing",)
    for record_path in sorted(records.glob("*.json")):
        try:
            value = _load_object(record_path, 1024 * 1024)
            relative = relative_path(value["stored_path"])
            artifact = destination / relative
            if not artifact.is_file():
                failures.append(f"{record_path.name}: stored artifact is missing")
            elif digest_file(artifact) != value["artifact_sha256"]:
                failures.append(f"{record_path.name}: stored artifact digest mismatch")
            expected_id = digest_value({
                "artifact_sha256": value["artifact_sha256"],
                "candidate_id": value["candidate_id"],
                "producer_id": value["producer_id"],
                "environment_id": value["environment_id"],
            })
            if value.get("import_id") != expected_id or record_path.stem != expected_id:
                failures.append(f"{record_path.name}: import identity mismatch")
        except (KeyError, ReleaseDataError) as exc:
            failures.append(f"{record_path.name}: invalid record: {exc}")
    return tuple(failures)
