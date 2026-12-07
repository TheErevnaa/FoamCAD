# SPDX-License-Identifier: LGPL-2.1-or-later
"""Deterministic state-machine stress testing for the FC11 lifecycle engine.

This is deliberately not a security fuzzer.  It is a reproducible model runner
that explores install, upgrade, rollback, repair, uninstall, media tampering,
and simulated power loss while checking the filesystem after every transition.
The seed and complete operation trace are retained as release evidence.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import shutil
import time
from dataclasses import asdict, dataclass
from pathlib import Path

try:
    from lifecycle_matrix import create_fixture_bundle
    from lifecycle_windows import InjectedFailure, LifecycleError, LifecycleManager
except ImportError:
    from .lifecycle_matrix import create_fixture_bundle
    from .lifecycle_windows import InjectedFailure, LifecycleError, LifecycleManager


@dataclass(frozen=True)
class Step:
    number: int
    operation: str
    argument: str
    outcome: str
    before: str
    after: str
    invariants: tuple[str, ...]
    error: str = ""


@dataclass(frozen=True)
class Scenario:
    index: int
    seed: int
    status: str
    steps: tuple[Step, ...]
    final_version: str
    trace_sha256: str
    failures: tuple[str, ...]


def _state_digest(manager: LifecycleManager) -> str:
    state = asdict(manager.state())
    # Wall-clock fields are diagnostic metadata, not state-machine identity.
    # Excluding them makes a seed replay byte-stable across directories/runs.
    state.pop("installed_at_ns", None)
    state.pop("updated_at_ns", None)
    return hashlib.sha256(
        json.dumps(state, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _assert_invariants(manager: LifecycleManager) -> tuple[str, ...]:
    """Return named invariants or raise with a precise violated condition."""
    state = manager.state()
    layout = manager.layout
    passed = []

    app = layout.application_root.resolve()
    user = layout.user_data_root.resolve()
    if app == user or app in user.parents or user in app.parents:
        raise AssertionError("application and user-data roots overlap")
    passed.append("roots-disjoint")

    versions = set()
    if layout.slots.exists():
        versions = {entry.name for entry in layout.slots.iterdir() if entry.is_dir()}
    if state.active_version:
        if state.active_slot not in versions:
            raise AssertionError("active version has no slot")
        verification = manager.verify_installation()
        if not verification.get("ok"):
            raise AssertionError(f"active slot failed verification: {verification.get('failures')}")
        passed.append("active-slot-verified")
    else:
        if state.previous_slots:
            raise AssertionError("uninstalled state retains rollback versions")
        passed.append("empty-state-consistent")

    if len(state.previous_slots) != len(set(state.previous_slots)):
        raise AssertionError("rollback list contains duplicates")
    if state.active_slot in state.previous_slots:
        raise AssertionError("active version appears in rollback list")
    if any(version not in versions for version in state.previous_slots):
        raise AssertionError("rollback list references a missing slot")
    passed.append("rollback-chain-consistent")

    journals = list(layout.transactions.glob("*.json")) if layout.transactions.exists() else []
    if journals:
        recovered = manager.recover()
        if recovered:
            passed.append("journal-recovered")
        if list(layout.transactions.glob("*.json")):
            raise AssertionError("recover left transaction journals behind")
    else:
        passed.append("journal-clean")

    if layout.lock_path.exists():
        raise AssertionError("writer lock leaked after operation")
    passed.append("lock-released")
    return tuple(passed)


def _fixture_media(root: Path, count: int = 6) -> dict[str, Path]:
    media = {}
    for index in range(count):
        version = f"2.{index}.0"
        marker = f"fixture-{version}".encode("ascii")
        media[version] = create_fixture_bundle(root / version, version, marker)
    return media


def _choose_operation(rng: random.Random, installed: bool) -> str:
    if not installed:
        return rng.choices(
            ("install", "recover", "invalid-rollback", "invalid-repair"),
            weights=(70, 10, 10, 10),
        )[0]
    return rng.choices(
        (
            "upgrade", "upgrade-fault", "rollback", "repair", "repair-fault",
            "uninstall", "recover", "tamper-repair", "duplicate-install",
        ),
        weights=(24, 18, 13, 12, 8, 8, 5, 5, 7),
    )[0]


def run_scenario(root: Path, index: int, seed: int, step_count: int = 40) -> Scenario:
    scenario_root = root / f"scenario-{index:04d}"
    clock_value = [seed * 1_000_000]

    def deterministic_clock() -> int:
        clock_value[0] += 1
        return clock_value[0]

    manager = LifecycleManager(
        scenario_root / "application", scenario_root / "user-data",
        clock_ns=deterministic_clock,
    )
    media = _fixture_media(scenario_root / "media")
    rng = random.Random(seed)
    steps = []
    failures = []

    for number in range(1, step_count + 1):
        before = _state_digest(manager)
        state = manager.state()
        operation = _choose_operation(rng, bool(state.active_version))
        argument = ""
        outcome = "accepted"
        error = ""
        try:
            if operation == "install":
                candidates = [v for v in media if v != state.active_version]
                argument = rng.choice(candidates)
                manager.install(media[argument])
            elif operation == "upgrade":
                candidates = [v for v in media if v != state.active_version]
                argument = rng.choice(candidates)
                manager.upgrade(media[argument])
            elif operation == "upgrade-fault":
                candidates = [v for v in media if v != state.active_version]
                version = rng.choice(candidates)
                checkpoint = rng.choice(LifecycleManager.CHECKPOINTS)
                argument = f"{version}@{checkpoint}"
                try:
                    LifecycleManager(
                        manager.layout.application_root, manager.layout.user_data_root,
                        fault_at=checkpoint, clock_ns=deterministic_clock,
                    ).upgrade(media[version])
                except InjectedFailure:
                    outcome = "injected-failure"
                    manager.recover()
                    if not manager.verify_installation().get("ok"):
                        manager.repair(media[state.active_version])
            elif operation == "rollback":
                argument = state.previous_slots[0] if state.previous_slots else "none"
                try:
                    manager.rollback()
                except LifecycleError:
                    outcome = "refused"
            elif operation == "repair":
                argument = state.active_version or "none"
                try:
                    manager.repair(media[state.active_version])
                except LifecycleError as exc:
                    if "already intact" not in str(exc):
                        raise
                    outcome = "refused"
            elif operation == "repair-fault":
                checkpoint = rng.choice(LifecycleManager.CHECKPOINTS)
                argument = checkpoint
                slot_file = manager.layout.slot(state.active_slot) / "Mod" / "FoamCAD" / "version.txt"
                slot_file.write_bytes(b"tampered-before-fault")
                try:
                    LifecycleManager(
                        manager.layout.application_root, manager.layout.user_data_root,
                        fault_at=checkpoint, clock_ns=deterministic_clock,
                    ).repair(media[state.active_version])
                except InjectedFailure:
                    outcome = "injected-failure"
                    manager.recover()
                    if not manager.verify_installation().get("ok"):
                        manager.repair(media[state.active_version])
            elif operation == "uninstall":
                manager.uninstall()
            elif operation == "recover":
                outcome = "recovered" if manager.recover() else "no-journal"
            elif operation == "tamper-repair":
                slot_file = manager.layout.slot(state.active_slot) / "Mod" / "FoamCAD" / "version.txt"
                slot_file.write_bytes(b"tampered")
                argument = state.active_version
                manager.repair(media[state.active_version])
            elif operation == "duplicate-install":
                argument = rng.choice(tuple(media))
                try:
                    manager.install(media[argument])
                except LifecycleError:
                    outcome = "refused"
            elif operation == "invalid-rollback":
                try:
                    manager.rollback()
                except LifecycleError:
                    outcome = "refused"
            elif operation == "invalid-repair":
                argument = rng.choice(tuple(media))
                try:
                    manager.repair(media[argument])
                except LifecycleError:
                    outcome = "refused"
            invariants = _assert_invariants(manager)
        except Exception as exc:
            invariants = ()
            error = f"{type(exc).__name__}: {exc}"
            failures.append(f"step {number} {operation}: {error}")
        after = _state_digest(manager)
        steps.append(Step(number, operation, argument, outcome, before, after, invariants, error))
        if failures:
            break

    trace_value = [asdict(step) for step in steps]
    trace_sha256 = hashlib.sha256(
        json.dumps(trace_value, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return Scenario(
        index=index,
        seed=seed,
        status="pass" if not failures else "fail",
        steps=tuple(steps),
        final_version=manager.state().active_version,
        trace_sha256=trace_sha256,
        failures=tuple(failures),
    )


def run_campaign(root: Path, *, seed: int = 117011, scenarios: int = 24, steps: int = 40) -> dict:
    if scenarios < 1 or scenarios > 10_000:
        raise ValueError("scenarios must be between 1 and 10000")
    if steps < 1 or steps > 10_000:
        raise ValueError("steps must be between 1 and 10000")
    root = root.resolve()
    root.mkdir(parents=True, exist_ok=False)
    started_ns = time.time_ns()
    master = random.Random(seed)
    results = [run_scenario(root, index, master.getrandbits(63), steps) for index in range(1, scenarios + 1)]
    result = {
        "format": "foamcad.lifecycle-state-campaign",
        "version": 1,
        "seed": seed,
        "scenario_count": scenarios,
        "steps_per_scenario": steps,
        "started_ns": started_ns,
        "finished_ns": time.time_ns(),
        "scenarios": [asdict(item) for item in results],
        "summary": {
            "passed": sum(item.status == "pass" for item in results),
            "failed": sum(item.status != "pass" for item in results),
            "executed_steps": sum(len(item.steps) for item in results),
            "injected_failures": sum(
                step.outcome == "injected-failure" for item in results for step in item.steps
            ),
            "refused_invalid_operations": sum(
                step.outcome == "refused" for item in results for step in item.steps
            ),
        },
        "status": "pass" if all(item.status == "pass" for item in results) else "fail",
    }
    (root / "lifecycle-state-campaign.json").write_text(
        json.dumps(result, indent=2, sort_keys=True) + "\n", "utf-8"
    )
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=117011)
    parser.add_argument("--scenarios", type=int, default=24)
    parser.add_argument("--steps", type=int, default=40)
    args = parser.parse_args(argv)
    result = run_campaign(args.output, seed=args.seed, scenarios=args.scenarios, steps=args.steps)
    summary = result["summary"]
    print(
        f"lifecycle state campaign: {result['status']} "
        f"({summary['passed']}/{args.scenarios}, {summary['executed_steps']} steps)"
    )
    return 0 if result["status"] == "pass" else 2


if __name__ == "__main__":
    raise SystemExit(main())
