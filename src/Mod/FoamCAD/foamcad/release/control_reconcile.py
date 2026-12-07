# SPDX-License-Identifier: LGPL-2.1-or-later
"""Three-way reconciliation of independently updated campaign snapshots."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Sequence

from .control import CampaignSnapshot, CampaignSpec, ControlError, EvidenceReceipt, TaskRecord, TaskState, verify
from .model import Decision, digest_value, utc_ns, unique


@dataclass(frozen=True)
class SnapshotDelta:
    base_sha256: str
    target_sha256: str
    changed_tasks: tuple[str, ...]
    added_receipts: tuple[str, ...]
    added_events: int

    def to_dict(self) -> dict:
        return {
            "base_sha256": self.base_sha256,
            "target_sha256": self.target_sha256,
            "changed_tasks": list(self.changed_tasks),
            "added_receipts": list(self.added_receipts),
            "added_events": self.added_events,
        }


def delta(spec: CampaignSpec, base: CampaignSnapshot, target: CampaignSnapshot) -> SnapshotDelta:
    verify(spec, base)
    verify(spec, target)
    if target.created_ns != base.created_ns:
        raise ControlError("snapshots do not share campaign creation identity")
    if target.generation < base.generation:
        raise ControlError("target snapshot predates base generation")
    base_records = {item.task_id: item.to_dict() for item in base.records}
    changed = tuple(item.task_id for item in target.records if item.to_dict() != base_records[item.task_id])
    base_receipts = {item.receipt_id for item in base.receipts}
    added_receipts = tuple(item.receipt_id for item in target.receipts if item.receipt_id not in base_receipts)
    if tuple(target.events[:len(base.events)]) != base.events:
        raise ControlError("target event history does not extend base")
    return SnapshotDelta(base.snapshot_sha256, target.snapshot_sha256, changed, added_receipts, len(target.events) - len(base.events))


def _record_equal(left: TaskRecord, right: TaskRecord) -> bool:
    return left.to_dict() == right.to_dict()


def _receipt_equal(left: EvidenceReceipt, right: EvidenceReceipt) -> bool:
    return left.to_dict() == right.to_dict()


def reconcile(
    spec: CampaignSpec,
    base: CampaignSnapshot,
    left: CampaignSnapshot,
    right: CampaignSnapshot,
    *,
    actor: str,
    now_ns: int | None = None,
) -> dict:
    now_ns = now_ns or utc_ns()
    left_delta = delta(spec, base, left)
    right_delta = delta(spec, base, right)
    conflicts = []
    merged_records = []
    base_by_id = {item.task_id: item for item in base.records}
    left_by_id = {item.task_id: item for item in left.records}
    right_by_id = {item.task_id: item for item in right.records}
    for task_id in spec.topological_order():
        original = base_by_id[task_id]
        left_record = left_by_id[task_id]
        right_record = right_by_id[task_id]
        left_changed = not _record_equal(original, left_record)
        right_changed = not _record_equal(original, right_record)
        if left_changed and right_changed and not _record_equal(left_record, right_record):
            conflicts.append({
                "kind": "task",
                "task_id": task_id,
                "left_state": left_record.state.value,
                "right_state": right_record.state.value,
                "detail": "both branches changed the task differently",
            })
            merged_records.append(original)
        elif left_changed:
            merged_records.append(left_record)
        elif right_changed:
            merged_records.append(right_record)
        else:
            merged_records.append(original)
    receipts: dict[str, EvidenceReceipt] = {item.receipt_id: item for item in base.receipts}
    for branch, items in (("left", left.receipts), ("right", right.receipts)):
        for item in items:
            prior = receipts.get(item.receipt_id)
            if prior is not None and not _receipt_equal(prior, item):
                conflicts.append({"kind": "receipt", "receipt_id": item.receipt_id, "branch": branch, "detail": "receipt ID has different content"})
            else:
                receipts[item.receipt_id] = item
    receipt_ids = set(receipts)
    for record in merged_records:
        missing = set(record.receipt_ids) - receipt_ids
        if missing:
            conflicts.append({"kind": "receipt-reference", "task_id": record.task_id, "missing": sorted(missing)})
    active = [item.task_id for item in merged_records if item.state in {TaskState.LEASED, TaskState.RUNNING}]
    if active:
        conflicts.append({"kind": "active-lease", "tasks": active, "detail": "offline reconciliation refuses active leases"})
    decision = Decision.FAIL if conflicts else Decision.PASS
    body = {
        "format": "foamcad.closure-reconciliation",
        "version": 1,
        "campaign_id": spec.campaign_id,
        "spec_sha256": spec.spec_sha256,
        "base_sha256": base.snapshot_sha256,
        "left": left_delta.to_dict(),
        "right": right_delta.to_dict(),
        "merged_records": [item.to_dict() for item in merged_records] if not conflicts else [],
        "merged_receipts": [item.to_dict() for item in sorted(receipts.values(), key=lambda item: item.receipt_id)] if not conflicts else [],
        "conflicts": conflicts,
        "actor": actor,
        "decision": decision.value,
        "created_ns": now_ns,
    }
    return body | {"reconciliation_sha256": digest_value(body)}


def changed_task_overlap(left_delta: SnapshotDelta, right_delta: SnapshotDelta) -> tuple[str, ...]:
    return tuple(sorted(set(left_delta.changed_tasks).intersection(right_delta.changed_tasks)))


def receipt_overlap(left_delta: SnapshotDelta, right_delta: SnapshotDelta) -> tuple[str, ...]:
    return tuple(sorted(set(left_delta.added_receipts).intersection(right_delta.added_receipts)))

