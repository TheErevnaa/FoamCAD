# SPDX-License-Identifier: LGPL-2.1-or-later
"""Operational metrics derived from immutable closure campaign history."""

from __future__ import annotations

from collections import defaultdict
from statistics import mean, median
from typing import Sequence

from .control import CampaignSnapshot, CampaignSpec, EventKind, TaskState, verify
from .model import digest_value, utc_ns


def _percentile(values: Sequence[float], percentile: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * percentile
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    fraction = position - lower
    return ordered[lower] * (1 - fraction) + ordered[upper] * fraction


def attempt_metrics(spec: CampaignSpec, snapshot: CampaignSnapshot) -> dict:
    verify(spec, snapshot)
    durations = []
    by_stage: dict[str, list[float]] = defaultdict(list)
    failures = retries = expiries = 0
    for record in snapshot.records:
        task = spec.task(record.task_id)
        retries += max(0, len(record.attempts) - 1)
        for attempt in record.attempts:
            duration = max(0.0, (attempt.ended_ns - attempt.started_ns) / 1_000_000_000)
            durations.append(duration)
            by_stage[task.stage].append(duration)
            failures += int(attempt.decision.value == "fail")
            expiries += int(attempt.detail == "lease expired")
    return {
        "attempts": len(durations),
        "failures": failures,
        "retries": retries,
        "expiries": expiries,
        "duration_seconds": {
            "mean": mean(durations) if durations else 0.0,
            "median": median(durations) if durations else 0.0,
            "p90": _percentile(durations, 0.90),
            "p95": _percentile(durations, 0.95),
            "maximum": max(durations, default=0.0),
        },
        "stage_duration_seconds": {
            stage: {"attempts": len(values), "total": sum(values), "mean": mean(values)}
            for stage, values in sorted(by_stage.items())
        },
    }


def event_metrics(snapshot: CampaignSnapshot) -> dict:
    counts = {kind.value: 0 for kind in EventKind}
    actors: dict[str, int] = defaultdict(int)
    task_events: dict[str, int] = defaultdict(int)
    intervals = []
    prior_ns = None
    for event in snapshot.events:
        counts[event.kind.value] += 1
        actors[event.actor] += 1
        if event.task_id:
            task_events[event.task_id] += 1
        if prior_ns is not None:
            intervals.append(max(0.0, (event.created_ns - prior_ns) / 1_000_000_000))
        prior_ns = event.created_ns
    return {
        "events": len(snapshot.events),
        "counts": counts,
        "actors": dict(sorted(actors.items())),
        "task_events": dict(sorted(task_events.items())),
        "inter_event_seconds": {
            "mean": mean(intervals) if intervals else 0.0,
            "median": median(intervals) if intervals else 0.0,
            "p95": _percentile(intervals, 0.95),
            "maximum": max(intervals, default=0.0),
        },
    }


def campaign_metrics(spec: CampaignSpec, snapshot: CampaignSnapshot, *, now_ns: int | None = None) -> dict:
    now_ns = now_ns or utc_ns()
    verify(spec, snapshot)
    states = {state.value: 0 for state in TaskState}
    stage_states: dict[str, dict[str, int]] = defaultdict(lambda: {state.value: 0 for state in TaskState})
    for record in snapshot.records:
        states[record.state.value] += 1
        stage_states[spec.task(record.task_id).stage][record.state.value] += 1
    body = {
        "format": "foamcad.closure-campaign-metrics",
        "version": 1,
        "campaign_id": spec.campaign_id,
        "candidate_id": spec.candidate_id,
        "source_revision": spec.source_revision,
        "spec_sha256": spec.spec_sha256,
        "snapshot_sha256": snapshot.snapshot_sha256,
        "age_seconds": max(0.0, (now_ns - snapshot.created_ns) / 1_000_000_000),
        "since_update_seconds": max(0.0, (now_ns - snapshot.updated_ns) / 1_000_000_000),
        "states": states,
        "stages": {stage: values for stage, values in sorted(stage_states.items())},
        "attempts": attempt_metrics(spec, snapshot),
        "events": event_metrics(snapshot),
        "created_ns": now_ns,
    }
    return body | {"metrics_sha256": digest_value(body)}

