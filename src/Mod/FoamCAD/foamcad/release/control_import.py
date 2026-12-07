# SPDX-License-Identifier: LGPL-2.1-or-later
"""Fail-closed import of existing release artifacts into closure receipts."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping

from .control import CampaignSpec, ControlError, EvidenceReceipt, TaskState
from .model import Decision, digest_file, identifier, load_json, utc_ns
from .schemas import SchemaDescriptor, SchemaRegistry


PASS_FIELDS = ("decision", "status", "result", "overall")
PASS_VALUES = {"pass", "passed", "ok", "ready", "complete", "met"}
FAIL_VALUES = {"fail", "failed", "error", "rejected", "invalid"}
BLOCKED_VALUES = {"blocked", "required-external"}
INCOMPLETE_VALUES = {"incomplete", "open", "partial", "planned", "template-only"}


@dataclass(frozen=True)
class ImportPolicy:
    producer_id: str
    environment_id: str
    external: bool
    clean_source: bool
    real_environment: bool
    maximum_age_seconds: int = 30 * 24 * 60 * 60
    require_embedded_revision: bool = True
    require_embedded_candidate: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "producer_id", identifier(self.producer_id))
        object.__setattr__(self, "environment_id", identifier(self.environment_id))
        if not 60 <= self.maximum_age_seconds <= 365 * 24 * 60 * 60:
            raise ControlError("import maximum age must be between one minute and one year")


def _decision(value: Mapping) -> Decision:
    raw = None
    for field in PASS_FIELDS:
        if field in value:
            raw = value[field]
            break
    if isinstance(raw, bool):
        return Decision.PASS if raw else Decision.FAIL
    if isinstance(raw, str):
        normalized = raw.strip().lower().replace("_", "-")
        if normalized in PASS_VALUES:
            return Decision.PASS
        if normalized in FAIL_VALUES:
            return Decision.FAIL
        if normalized in BLOCKED_VALUES:
            return Decision.BLOCKED
        if normalized in INCOMPLETE_VALUES:
            return Decision.INCOMPLETE
    failures = value.get("failures")
    if isinstance(failures, list):
        return Decision.FAIL if failures else Decision.PASS
    raise ControlError("artifact does not expose a recognized release decision")


def _embedded_revision(value: Mapping) -> str:
    candidates = (
        value.get("source_revision"),
        value.get("revision"),
        value.get("source", {}).get("revision") if isinstance(value.get("source"), Mapping) else None,
        value.get("provenance", {}).get("source_revision") if isinstance(value.get("provenance"), Mapping) else None,
    )
    values = {str(item).lower() for item in candidates if isinstance(item, str) and item}
    if len(values) > 1:
        raise ControlError(f"artifact contains contradictory source revisions: {sorted(values)}")
    return next(iter(values), "")


def _embedded_candidate(value: Mapping) -> str:
    candidates = (
        value.get("candidate_id"),
        value.get("candidate"),
        value.get("release_candidate"),
    )
    values = {str(item) for item in candidates if isinstance(item, str) and item}
    if len(values) > 1:
        raise ControlError(f"artifact contains contradictory candidate IDs: {sorted(values)}")
    return next(iter(values), "")


def _created_ns(value: Mapping, fallback: int) -> int:
    for field in ("created_ns", "finished_ns", "ended_ns", "completed_ns"):
        observed = value.get(field)
        if isinstance(observed, int) and not isinstance(observed, bool) and observed > 0:
            return observed
    return fallback


def inspect_artifact(
    path: str | Path,
    *,
    schemas: SchemaRegistry,
    expected_format: str = "",
) -> tuple[dict, SchemaDescriptor, str]:
    path = Path(path).resolve()
    if path.is_symlink() or not path.is_file():
        raise ControlError(f"release artifact must be a regular file: {path}")
    value = load_json(path)
    if not isinstance(value, Mapping):
        raise ControlError("release artifact must be a JSON object")
    descriptor = schemas.check_envelope(value)
    actual_format = "CycloneDX" if value.get("bomFormat") == "CycloneDX" else value.get("format")
    if expected_format and actual_format != expected_format:
        raise ControlError(f"artifact format is {actual_format!r}, expected {expected_format!r}")
    return dict(value), descriptor, digest_file(path)


def import_receipt(
    spec: CampaignSpec,
    task_id: str,
    artifact: str | Path,
    *,
    schemas: SchemaRegistry,
    policy: ImportPolicy,
    receipt_id: str,
    verified: bool,
    now_ns: int | None = None,
) -> EvidenceReceipt:
    now_ns = now_ns or utc_ns()
    task = spec.task(task_id)
    if not task.required_formats:
        raise ControlError(f"task {task_id} does not accept evidence artifacts")
    value, descriptor, artifact_sha256 = inspect_artifact(artifact, schemas=schemas)
    artifact_format = descriptor.artifact_format or (
        "CycloneDX" if value.get("bomFormat") == "CycloneDX" else str(value.get("format", ""))
    )
    if artifact_format not in task.required_formats:
        raise ControlError(f"artifact format {artifact_format} is not accepted by {task_id}")
    revision = _embedded_revision(value)
    if policy.require_embedded_revision and not revision:
        raise ControlError("artifact has no embedded source revision")
    if revision and revision != spec.source_revision:
        raise ControlError("artifact source revision differs from campaign")
    candidate = _embedded_candidate(value)
    if policy.require_embedded_candidate and not candidate:
        raise ControlError("artifact has no embedded candidate ID")
    if candidate and candidate != spec.candidate_id:
        raise ControlError("artifact candidate differs from campaign")
    created_ns = _created_ns(value, int(Path(artifact).stat().st_mtime_ns))
    age_ns = now_ns - created_ns
    if age_ns < 0:
        raise ControlError("artifact creation time is in the future")
    if age_ns > policy.maximum_age_seconds * 1_000_000_000:
        raise ControlError("artifact is stale under import policy")
    decision = _decision(value)
    if decision is not Decision.PASS:
        raise ControlError(f"only passing artifacts may become receipts, got {decision.value}")
    if task.external and not policy.external:
        raise ControlError("external task requires an externally produced artifact")
    if not policy.clean_source or not policy.real_environment:
        raise ControlError("release imports require clean source and a real environment")
    return EvidenceReceipt(
        receipt_id,
        artifact_format,
        artifact_sha256,
        spec.candidate_id,
        spec.source_revision,
        policy.producer_id,
        policy.environment_id,
        created_ns,
        now_ns,
        decision,
        verified,
        policy.external,
        policy.clean_source,
        policy.real_environment,
        artifact_sha256,
    )


def import_inventory(
    spec: CampaignSpec,
    paths: Mapping[str, str | Path],
    *,
    schemas: SchemaRegistry,
    policy_for_task: Callable[[str], ImportPolicy],
    verified: bool = True,
    now_ns: int | None = None,
) -> dict:
    now_ns = now_ns or utc_ns()
    receipts = []
    failures = []
    for task_id, path in sorted(paths.items()):
        try:
            item = import_receipt(
                spec,
                task_id,
                path,
                schemas=schemas,
                policy=policy_for_task(task_id),
                receipt_id=f"import-{task_id}",
                verified=verified,
                now_ns=now_ns,
            )
            receipts.append(item.to_dict())
        except (ControlError, OSError, ValueError, json.JSONDecodeError) as exc:
            failures.append({"task_id": task_id, "path": str(path), "error": str(exc)})
    return {
        "format": "foamcad.closure-import-inventory",
        "version": 1,
        "campaign_id": spec.campaign_id,
        "candidate_id": spec.candidate_id,
        "source_revision": spec.source_revision,
        "receipts": receipts,
        "failures": failures,
        "decision": (Decision.PASS if paths and not failures else Decision.FAIL).value,
        "created_ns": now_ns,
    }

