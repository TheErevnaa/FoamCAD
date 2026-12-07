# SPDX-License-Identifier: LGPL-2.1-or-later
"""Strict JSON codecs for closure-control specifications and snapshots."""

from __future__ import annotations

from typing import Any, Mapping, Sequence

from .control import (
    AttemptRecord,
    CampaignEvent,
    CampaignSnapshot,
    CampaignSpec,
    ControlError,
    EventKind,
    EvidenceReceipt,
    RetryPolicy,
    TaskLease,
    TaskRecord,
    TaskSpec,
    TaskState,
)
from .model import Decision


def _mapping(value: object, field: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ControlError(f"{field} must be an object")
    return value


def _sequence(value: object, field: str) -> Sequence[Any]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, (list, tuple)):
        raise ControlError(f"{field} must be an array")
    return value


def _text(value: object, field: str) -> str:
    if not isinstance(value, str):
        raise ControlError(f"{field} must be a string")
    return value


def _integer(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ControlError(f"{field} must be an integer")
    return value


def _boolean(value: object, field: str) -> bool:
    if not isinstance(value, bool):
        raise ControlError(f"{field} must be a boolean")
    return value


def _enum(enum_type, value: object, field: str):
    try:
        return enum_type(_text(value, field))
    except ValueError as exc:
        raise ControlError(f"{field} has unknown value {value!r}") from exc


def _strings(value: object, field: str) -> tuple[str, ...]:
    return tuple(_text(item, f"{field}[{index}]") for index, item in enumerate(_sequence(value, field)))


def retry_from_dict(value: Mapping[str, Any], field: str = "retry") -> RetryPolicy:
    value = _mapping(value, field)
    allowed = {"maximum_attempts", "retry_on_failure", "retry_on_expiry"}
    unknown = set(value) - allowed
    if unknown:
        raise ControlError(f"{field} has unknown fields: {sorted(unknown)}")
    return RetryPolicy(
        _integer(value.get("maximum_attempts", 1), f"{field}.maximum_attempts"),
        _boolean(value.get("retry_on_failure", False), f"{field}.retry_on_failure"),
        _boolean(value.get("retry_on_expiry", True), f"{field}.retry_on_expiry"),
    )


def task_spec_from_dict(value: Mapping[str, Any], field: str = "task") -> TaskSpec:
    value = _mapping(value, field)
    allowed = {
        "task_id", "title", "stage", "gate", "dependencies", "required_formats",
        "authorities", "capabilities", "external", "manual", "timeout_seconds", "retry",
    }
    unknown = set(value) - allowed
    if unknown:
        raise ControlError(f"{field} has unknown fields: {sorted(unknown)}")
    return TaskSpec(
        _text(value.get("task_id"), f"{field}.task_id"),
        _text(value.get("title"), f"{field}.title"),
        _text(value.get("stage"), f"{field}.stage"),
        _text(value.get("gate"), f"{field}.gate"),
        _strings(value.get("dependencies", []), f"{field}.dependencies"),
        _strings(value.get("required_formats", []), f"{field}.required_formats"),
        _strings(value.get("authorities", []), f"{field}.authorities"),
        _strings(value.get("capabilities", []), f"{field}.capabilities"),
        _boolean(value.get("external", False), f"{field}.external"),
        _boolean(value.get("manual", False), f"{field}.manual"),
        _integer(value.get("timeout_seconds", 3600), f"{field}.timeout_seconds"),
        retry_from_dict(value.get("retry", {}), f"{field}.retry"),
    )


def spec_from_dict(value: Mapping[str, Any]) -> CampaignSpec:
    value = _mapping(value, "specification")
    allowed = {"campaign_id", "candidate_id", "source_revision", "policy_sha256", "tasks", "created_ns", "spec_sha256"}
    unknown = set(value) - allowed
    if unknown:
        raise ControlError(f"specification has unknown fields: {sorted(unknown)}")
    spec = CampaignSpec(
        _text(value.get("campaign_id"), "campaign_id"),
        _text(value.get("candidate_id"), "candidate_id"),
        _text(value.get("source_revision"), "source_revision"),
        _text(value.get("policy_sha256"), "policy_sha256"),
        tuple(task_spec_from_dict(_mapping(item, f"tasks[{index}]"), f"tasks[{index}]") for index, item in enumerate(_sequence(value.get("tasks"), "tasks"))),
        _integer(value.get("created_ns"), "created_ns"),
    )
    claimed = value.get("spec_sha256")
    if claimed is not None and claimed != spec.spec_sha256:
        raise ControlError("campaign specification digest mismatch")
    return spec


def receipt_from_dict(value: Mapping[str, Any], field: str = "receipt") -> EvidenceReceipt:
    value = _mapping(value, field)
    allowed = {
        "receipt_id", "artifact_format", "artifact_sha256", "candidate_id", "source_revision",
        "producer_id", "environment_id", "created_ns", "imported_ns", "decision", "verified",
        "external", "clean_source", "real_environment", "attachment_sha256",
        "evaluation_sha256", "contract_sha256", "catalog_sha256", "receipt_sha256",
    }
    unknown = set(value) - allowed
    if unknown:
        raise ControlError(f"{field} has unknown fields: {sorted(unknown)}")
    receipt = EvidenceReceipt(
        _text(value.get("receipt_id"), f"{field}.receipt_id"),
        _text(value.get("artifact_format"), f"{field}.artifact_format"),
        _text(value.get("artifact_sha256"), f"{field}.artifact_sha256"),
        _text(value.get("candidate_id"), f"{field}.candidate_id"),
        _text(value.get("source_revision"), f"{field}.source_revision"),
        _text(value.get("producer_id"), f"{field}.producer_id"),
        _text(value.get("environment_id"), f"{field}.environment_id"),
        _integer(value.get("created_ns"), f"{field}.created_ns"),
        _integer(value.get("imported_ns"), f"{field}.imported_ns"),
        _enum(Decision, value.get("decision"), f"{field}.decision"),
        _boolean(value.get("verified"), f"{field}.verified"),
        _boolean(value.get("external"), f"{field}.external"),
        _boolean(value.get("clean_source"), f"{field}.clean_source"),
        _boolean(value.get("real_environment"), f"{field}.real_environment"),
        _text(value.get("attachment_sha256", ""), f"{field}.attachment_sha256"),
        _text(value.get("evaluation_sha256", ""), f"{field}.evaluation_sha256"),
        _text(value.get("contract_sha256", ""), f"{field}.contract_sha256"),
        _text(value.get("catalog_sha256", ""), f"{field}.catalog_sha256"),
    )
    claimed = value.get("receipt_sha256")
    if claimed is not None and claimed != receipt.receipt_sha256:
        raise ControlError(f"{field} digest mismatch")
    return receipt


def lease_from_dict(value: Mapping[str, Any], field: str = "lease") -> TaskLease:
    value = _mapping(value, field)
    allowed = {"lease_id", "task_id", "worker_id", "worker_environment_sha256", "attempt", "issued_ns", "expires_ns", "nonce_sha256", "lease_sha256"}
    unknown = set(value) - allowed
    if unknown:
        raise ControlError(f"{field} has unknown fields: {sorted(unknown)}")
    lease = TaskLease(
        _text(value.get("lease_id"), f"{field}.lease_id"),
        _text(value.get("task_id"), f"{field}.task_id"),
        _text(value.get("worker_id"), f"{field}.worker_id"),
        _text(value.get("worker_environment_sha256"), f"{field}.worker_environment_sha256"),
        _integer(value.get("attempt"), f"{field}.attempt"),
        _integer(value.get("issued_ns"), f"{field}.issued_ns"),
        _integer(value.get("expires_ns"), f"{field}.expires_ns"),
        _text(value.get("nonce_sha256"), f"{field}.nonce_sha256"),
    )
    if value.get("lease_sha256") not in {None, lease.lease_sha256}:
        raise ControlError(f"{field} digest mismatch")
    return lease


def attempt_from_dict(value: Mapping[str, Any], field: str = "attempt") -> AttemptRecord:
    value = _mapping(value, field)
    allowed = {"attempt", "worker_id", "lease_sha256", "started_ns", "ended_ns", "decision", "detail", "receipt_ids"}
    unknown = set(value) - allowed
    if unknown:
        raise ControlError(f"{field} has unknown fields: {sorted(unknown)}")
    return AttemptRecord(
        _integer(value.get("attempt"), f"{field}.attempt"),
        _text(value.get("worker_id"), f"{field}.worker_id"),
        _text(value.get("lease_sha256"), f"{field}.lease_sha256"),
        _integer(value.get("started_ns"), f"{field}.started_ns"),
        _integer(value.get("ended_ns"), f"{field}.ended_ns"),
        _enum(Decision, value.get("decision"), f"{field}.decision"),
        _text(value.get("detail", ""), f"{field}.detail"),
        _strings(value.get("receipt_ids", []), f"{field}.receipt_ids"),
    )


def record_from_dict(value: Mapping[str, Any], field: str = "record") -> TaskRecord:
    value = _mapping(value, field)
    allowed = {"task_id", "state", "attempts", "lease", "receipt_ids", "detail", "updated_ns"}
    unknown = set(value) - allowed
    if unknown:
        raise ControlError(f"{field} has unknown fields: {sorted(unknown)}")
    raw_lease = value.get("lease")
    return TaskRecord(
        _text(value.get("task_id"), f"{field}.task_id"),
        _enum(TaskState, value.get("state"), f"{field}.state"),
        tuple(attempt_from_dict(_mapping(item, f"{field}.attempts[{index}]"), f"{field}.attempts[{index}]") for index, item in enumerate(_sequence(value.get("attempts", []), f"{field}.attempts"))),
        None if raw_lease is None else lease_from_dict(_mapping(raw_lease, f"{field}.lease"), f"{field}.lease"),
        _strings(value.get("receipt_ids", []), f"{field}.receipt_ids"),
        _text(value.get("detail", ""), f"{field}.detail"),
        _integer(value.get("updated_ns"), f"{field}.updated_ns"),
    )


def event_from_dict(value: Mapping[str, Any], field: str = "event") -> CampaignEvent:
    value = _mapping(value, field)
    allowed = {"sequence", "kind", "task_id", "actor", "created_ns", "detail", "previous_sha256", "payload_sha256", "event_sha256"}
    unknown = set(value) - allowed
    if unknown:
        raise ControlError(f"{field} has unknown fields: {sorted(unknown)}")
    event = CampaignEvent(
        _integer(value.get("sequence"), f"{field}.sequence"),
        _enum(EventKind, value.get("kind"), f"{field}.kind"),
        _text(value.get("task_id", ""), f"{field}.task_id"),
        _text(value.get("actor"), f"{field}.actor"),
        _integer(value.get("created_ns"), f"{field}.created_ns"),
        _text(value.get("detail", ""), f"{field}.detail"),
        _text(value.get("previous_sha256"), f"{field}.previous_sha256"),
        _text(value.get("payload_sha256"), f"{field}.payload_sha256"),
    )
    if value.get("event_sha256") not in {None, event.event_sha256}:
        raise ControlError(f"{field} digest mismatch")
    return event


def snapshot_from_dict(value: Mapping[str, Any]) -> CampaignSnapshot:
    value = _mapping(value, "snapshot")
    allowed = {"format", "version", "spec_sha256", "generation", "records", "receipts", "events", "created_ns", "updated_ns", "snapshot_sha256"}
    unknown = set(value) - allowed
    if unknown:
        raise ControlError(f"snapshot has unknown fields: {sorted(unknown)}")
    if value.get("format") != "foamcad.closure-campaign-snapshot" or value.get("version") != 1:
        raise ControlError("unsupported closure campaign snapshot envelope")
    snapshot = CampaignSnapshot(
        _text(value.get("spec_sha256"), "spec_sha256"),
        _integer(value.get("generation"), "generation"),
        tuple(record_from_dict(_mapping(item, f"records[{index}]"), f"records[{index}]") for index, item in enumerate(_sequence(value.get("records"), "records"))),
        tuple(receipt_from_dict(_mapping(item, f"receipts[{index}]"), f"receipts[{index}]") for index, item in enumerate(_sequence(value.get("receipts"), "receipts"))),
        tuple(event_from_dict(_mapping(item, f"events[{index}]"), f"events[{index}]") for index, item in enumerate(_sequence(value.get("events"), "events"))),
        _integer(value.get("created_ns"), "created_ns"),
        _integer(value.get("updated_ns"), "updated_ns"),
    )
    if value.get("snapshot_sha256") not in {None, snapshot.snapshot_sha256}:
        raise ControlError("snapshot digest mismatch")
    return snapshot
