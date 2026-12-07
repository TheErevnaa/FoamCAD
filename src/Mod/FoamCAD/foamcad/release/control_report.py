# SPDX-License-Identifier: LGPL-2.1-or-later
"""Critical path, blocker, ownership, and progress reports for closure control."""

from __future__ import annotations

from collections import defaultdict
from typing import Mapping, Sequence

from .control import CampaignSnapshot, CampaignSpec, TaskState, verify
from .model import Decision, digest_value, utc_ns


COMPLETE_STATES = {TaskState.PASSED}
ACTIVE_STATES = {TaskState.LEASED, TaskState.RUNNING}
STOP_STATES = {TaskState.FAILED, TaskState.BLOCKED, TaskState.CANCELLED}


def execution_waves(spec: CampaignSpec) -> tuple[tuple[str, ...], ...]:
    remaining = {item.task_id: set(item.dependencies) for item in spec.tasks}
    waves = []
    completed = set()
    while remaining:
        wave = tuple(sorted(task_id for task_id, needs in remaining.items() if needs <= completed))
        if not wave:
            raise ValueError("campaign graph cannot be scheduled")
        waves.append(wave)
        completed.update(wave)
        for task_id in wave:
            remaining.pop(task_id)
    return tuple(waves)


def longest_path(spec: CampaignSpec, durations: Mapping[str, float] | None = None) -> tuple[tuple[str, ...], float]:
    durations = durations or {}
    best: dict[str, tuple[float, tuple[str, ...]]] = {}
    for task_id in spec.topological_order():
        task = spec.task(task_id)
        duration = float(durations.get(task_id, task.timeout_seconds))
        if duration < 0:
            raise ValueError(f"negative duration for {task_id}")
        candidates = [best[item] for item in task.dependencies]
        prior_duration, prior_path = max(candidates, default=(0.0, ()), key=lambda item: (item[0], item[1]))
        best[task_id] = (prior_duration + duration, prior_path + (task_id,))
    total, path = max(best.values(), default=(0.0, ()), key=lambda item: (item[0], item[1]))
    return path, total


def remaining_critical_path(spec: CampaignSpec, snapshot: CampaignSnapshot, durations: Mapping[str, float] | None = None) -> tuple[tuple[str, ...], float]:
    verify(spec, snapshot)
    durations = dict(durations or {})
    for record in snapshot.records:
        if record.state in COMPLETE_STATES:
            durations[record.task_id] = 0.0
        elif record.attempts:
            observed = [max(0, item.ended_ns - item.started_ns) / 1_000_000_000 for item in record.attempts]
            if observed:
                durations.setdefault(record.task_id, sum(observed) / len(observed))
    return longest_path(spec, durations)


def blockers(spec: CampaignSpec, snapshot: CampaignSnapshot) -> tuple[dict, ...]:
    verify(spec, snapshot)
    records = {item.task_id: item for item in snapshot.records}
    descendants = defaultdict(int)
    for task in spec.tasks:
        for dependency in task.dependencies:
            descendants[dependency] += 1
    results = []
    for task_id in spec.topological_order():
        task = spec.task(task_id)
        record = records[task_id]
        waiting = [item for item in task.dependencies if records[item].state not in COMPLETE_STATES]
        if record.state in COMPLETE_STATES:
            continue
        results.append({
            "task_id": task_id,
            "title": task.title,
            "stage": task.stage,
            "state": record.state.value,
            "waiting_on": waiting,
            "external": task.external,
            "manual": task.manual,
            "authorities": list(task.authorities),
            "capabilities": list(task.capabilities),
            "direct_dependents": descendants[task_id],
            "detail": record.detail,
        })
    return tuple(results)


def ownership(spec: CampaignSpec, snapshot: CampaignSnapshot) -> dict:
    verify(spec, snapshot)
    by_authority: dict[str, list[str]] = defaultdict(list)
    unowned = []
    for task in spec.tasks:
        record = snapshot.record(task.task_id)
        if record.state is TaskState.PASSED:
            continue
        if task.authorities:
            for authority in task.authorities:
                by_authority[authority].append(task.task_id)
        elif task.manual:
            unowned.append(task.task_id)
    return {
        "authorities": {key: sorted(value) for key, value in sorted(by_authority.items())},
        "unowned_manual_tasks": sorted(unowned),
    }


def progress(spec: CampaignSpec, snapshot: CampaignSnapshot, *, now_ns: int | None = None) -> dict:
    now_ns = now_ns or utc_ns()
    verify(spec, snapshot)
    total_weight = sum(item.timeout_seconds for item in spec.tasks)
    completed_weight = sum(spec.task(item.task_id).timeout_seconds for item in snapshot.records if item.state is TaskState.PASSED)
    active_weight = sum(spec.task(item.task_id).timeout_seconds for item in snapshot.records if item.state in ACTIVE_STATES)
    external_total = sum(item.external for item in spec.tasks)
    external_passed = sum(spec.task(item.task_id).external for item in snapshot.records if item.state is TaskState.PASSED)
    manual_total = sum(item.manual for item in spec.tasks)
    manual_passed = sum(spec.task(item.task_id).manual for item in snapshot.records if item.state is TaskState.PASSED)
    path, path_seconds = remaining_critical_path(spec, snapshot)
    blocked = blockers(spec, snapshot)
    failed = [item.task_id for item in snapshot.records if item.state is TaskState.FAILED]
    stopped = [item.task_id for item in snapshot.records if item.state in STOP_STATES]
    ready = [item.task_id for item in snapshot.records if item.state is TaskState.READY]
    complete = bool(snapshot.records) and all(item.state is TaskState.PASSED for item in snapshot.records)
    decision = Decision.PASS if complete else Decision.FAIL if failed else Decision.BLOCKED if stopped else Decision.INCOMPLETE
    body = {
        "format": "foamcad.closure-progress",
        "version": 1,
        "campaign_id": spec.campaign_id,
        "candidate_id": spec.candidate_id,
        "source_revision": spec.source_revision,
        "spec_sha256": spec.spec_sha256,
        "snapshot_sha256": snapshot.snapshot_sha256,
        "task_count": len(spec.tasks),
        "passed_tasks": sum(item.state is TaskState.PASSED for item in snapshot.records),
        "active_tasks": sum(item.state in ACTIVE_STATES for item in snapshot.records),
        "ready_tasks": ready,
        "stopped_tasks": stopped,
        "weighted_completion_percent": round(100.0 * completed_weight / total_weight, 3) if total_weight else 0.0,
        "weighted_active_percent": round(100.0 * active_weight / total_weight, 3) if total_weight else 0.0,
        "external": {"passed": external_passed, "total": external_total},
        "manual": {"passed": manual_passed, "total": manual_total},
        "remaining_critical_path": list(path),
        "remaining_critical_path_seconds": path_seconds,
        "blockers": list(blocked),
        "ownership": ownership(spec, snapshot),
        "decision": decision.value,
        "created_ns": now_ns,
    }
    return body | {"progress_sha256": digest_value(body)}

