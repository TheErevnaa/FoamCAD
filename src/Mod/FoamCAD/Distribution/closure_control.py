# SPDX-License-Identifier: LGPL-2.1-or-later
"""Operate the durable Hardened-V1 production-closure campaign.

This CLI changes campaign state only; it never claims to execute an external
lab, sign a binary, approve a release, or drive a downstream tool.  Workers
run those operations and submit verified receipts through ``attach``.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODULE = HERE.parent
if str(MODULE) not in sys.path:
    sys.path.insert(0, str(MODULE))

from foamcad.release.control import (  # noqa: E402
    ControlError,
    TaskState,
    attach_receipt,
    block_task,
    create_snapshot,
    expire_leases,
    fail_task,
    invalidate,
    lease,
    pass_task,
    start,
    summary,
)
from foamcad.release.control_codec import receipt_from_dict  # noqa: E402
from foamcad.release.control_policy import (  # noqa: E402
    ClosurePolicy,
    campaign_spec,
    compiled_policy,
    policy_inventory,
)
from foamcad.release.control_metrics import campaign_metrics  # noqa: E402
from foamcad.release.control_report import progress  # noqa: E402
from foamcad.release.control_store import CampaignStore  # noqa: E402
from foamcad.release.model import atomic_json, load_json  # noqa: E402


def _write(value: dict, output: Path | None) -> None:
    if output:
        atomic_json(output, value)
    print(json.dumps(value, indent=2, sort_keys=True))


def _policy(args) -> ClosurePolicy:
    hosts = tuple(args.build_host) if getattr(args, "build_host", None) else ("windows-host-a", "windows-host-b")
    predecessors = tuple(args.predecessor) if getattr(args, "predecessor", None) else ("1.0.0",)
    fixtures = tuple(args.migration_fixture) if getattr(args, "migration_fixture", None) else ("minimal", "representative", "adversarial")
    return ClosurePolicy(
        build_hosts=hosts,
        linux_worker_required=bool(getattr(args, "linux_worker_required", False)),
        predecessor_versions=predecessors,
        migration_fixtures=fixtures,
        include_completed_soak=not bool(getattr(args, "omit_soak", False)),
        include_product_integration=not bool(getattr(args, "omit_integration", False)),
    )


def command_policy(args) -> int:
    policy = _policy(args)
    _write(compiled_policy(policy) if args.expanded else policy_inventory(policy), args.output)
    return 0


def command_init(args) -> int:
    policy = _policy(args)
    spec = campaign_spec(
        args.candidate,
        args.revision,
        campaign_id=args.campaign,
        policy=policy,
    )
    snapshot = create_snapshot(spec, actor=args.actor)
    store = CampaignStore(args.store)
    store.initialize(spec, snapshot)
    _write({
        "format": "foamcad.closure-control-init",
        "version": 1,
        "store": str(store.root),
        "spec": spec.to_dict(),
        "summary": summary(spec, snapshot),
    }, args.output)
    return 0


def command_status(args) -> int:
    store = CampaignStore(args.store)
    spec = store.load_spec()
    snapshot = store.load_snapshot()
    _write(summary(spec, snapshot), args.output)
    return 0


def command_progress(args) -> int:
    store = CampaignStore(args.store)
    result = progress(store.load_spec(), store.load_snapshot())
    _write(result, args.output)
    return 0 if result["decision"] == "pass" else 1


def command_metrics(args) -> int:
    store = CampaignStore(args.store)
    _write(campaign_metrics(store.load_spec(), store.load_snapshot()), args.output)
    return 0


def command_list(args) -> int:
    store = CampaignStore(args.store)
    spec = store.load_spec()
    snapshot = store.load_snapshot()
    states = set(args.state or ())
    stages = set(args.stage or ())
    tasks = []
    for task_id in spec.topological_order():
        task = spec.task(task_id)
        record = snapshot.record(task_id)
        if states and record.state.value not in states:
            continue
        if stages and task.stage not in stages:
            continue
        tasks.append({
            "task_id": task_id,
            "title": task.title,
            "stage": task.stage,
            "gate": task.gate,
            "state": record.state.value,
            "dependencies": list(task.dependencies),
            "required_formats": list(task.required_formats),
            "capabilities": list(task.capabilities),
            "external": task.external,
            "manual": task.manual,
            "attempts": len(record.attempts),
            "detail": record.detail,
        })
    _write({"format": "foamcad.closure-task-list", "version": 1, "tasks": tasks}, args.output)
    return 0


def command_lease(args) -> int:
    store = CampaignStore(args.store)
    after = store.update(
        lambda spec, snapshot: lease(
            spec,
            snapshot,
            args.task,
            worker_id=args.worker,
            worker_environment_sha256=args.environment_sha256,
            nonce_sha256=args.nonce_sha256,
            worker_capabilities=tuple(args.capability),
            actor=args.actor,
        ),
        actor=args.actor,
        expected_generation=args.generation,
    )
    record = after.record(args.task)
    _write({"task": record.to_dict(), "snapshot_sha256": after.snapshot_sha256, "generation": after.generation}, args.output)
    return 0


def command_start(args) -> int:
    store = CampaignStore(args.store)
    after = store.update(
        lambda spec, snapshot: start(spec, snapshot, args.task, args.lease_sha256, actor=args.actor),
        actor=args.actor,
        expected_generation=args.generation,
    )
    _write({"task": after.record(args.task).to_dict(), "generation": after.generation}, args.output)
    return 0


def command_attach(args) -> int:
    store = CampaignStore(args.store)
    receipt = receipt_from_dict(load_json(args.receipt))
    attachment = None
    if args.attachment:
        attachment = store.import_attachment(args.attachment, expected_sha256=receipt.attachment_sha256)
        if receipt.attachment_sha256 and receipt.attachment_sha256 != attachment.sha256:
            raise ControlError("receipt attachment digest does not match imported attachment")
    after = store.update(
        lambda spec, snapshot: attach_receipt(spec, snapshot, args.task, receipt, actor=args.actor),
        actor=args.actor,
        expected_generation=args.generation,
    )
    _write({
        "task": after.record(args.task).to_dict(),
        "receipt": receipt.to_dict(),
        "attachment": attachment.to_dict() if attachment else None,
        "generation": after.generation,
    }, args.output)
    return 0


def command_finish(args) -> int:
    store = CampaignStore(args.store)
    if args.action == "pass":
        transform = lambda spec, snapshot: pass_task(spec, snapshot, args.task, args.lease_sha256, detail=args.detail, actor=args.actor)
    elif args.action == "fail":
        transform = lambda spec, snapshot: fail_task(spec, snapshot, args.task, args.lease_sha256, detail=args.detail, actor=args.actor, retry=args.retry)
    else:
        transform = lambda spec, snapshot: block_task(spec, snapshot, args.task, args.lease_sha256, detail=args.detail, actor=args.actor)
    after = store.update(transform, actor=args.actor, expected_generation=args.generation)
    _write({"task": after.record(args.task).to_dict(), "generation": after.generation}, args.output)
    return 0


def command_expire(args) -> int:
    store = CampaignStore(args.store)
    after = store.update(
        lambda spec, snapshot: expire_leases(spec, snapshot, actor=args.actor, now_ns=args.now_ns),
        actor=args.actor,
        expected_generation=args.generation,
    )
    _write(summary(store.load_spec(), after), args.output)
    return 0


def command_invalidate(args) -> int:
    store = CampaignStore(args.store)
    after = store.update(
        lambda spec, snapshot: invalidate(spec, snapshot, tuple(args.task), reason=args.reason, actor=args.actor),
        actor=args.actor,
        expected_generation=args.generation,
    )
    _write(summary(store.load_spec(), after), args.output)
    return 0


def command_audit(args) -> int:
    result = CampaignStore(args.store).audit()
    _write(result, args.output)
    return 0 if result["decision"] == "pass" else 2


def command_recover_lock(args) -> int:
    result = CampaignStore(args.store).recover_lock(minimum_age_seconds=args.minimum_age)
    _write(result, args.output)
    return 0


def _policy_arguments(parser) -> None:
    parser.add_argument("--build-host", action="append")
    parser.add_argument("--predecessor", action="append")
    parser.add_argument("--migration-fixture", action="append")
    parser.add_argument("--linux-worker-required", action="store_true")
    parser.add_argument("--omit-soak", action="store_true")
    parser.add_argument("--omit-integration", action="store_true")


def _store_command(subparsers, name: str, handler, help_text: str):
    parser = subparsers.add_parser(name, help=help_text)
    parser.add_argument("--store", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    parser.set_defaults(handler=handler)
    return parser


def _mutation_arguments(parser) -> None:
    parser.add_argument("--actor", default="release-operator")
    parser.add_argument("--generation", type=int)


def parser() -> argparse.ArgumentParser:
    root = argparse.ArgumentParser(description=__doc__)
    sub = root.add_subparsers(dest="command", required=True)

    policy = sub.add_parser("policy", help="print expanded policy inventory")
    _policy_arguments(policy)
    policy.add_argument("--output", type=Path)
    policy.add_argument("--expanded", action="store_true", help="emit every portable task definition")
    policy.set_defaults(handler=command_policy)

    init = _store_command(sub, "init", command_init, "initialize a new closure campaign")
    init.add_argument("--candidate", required=True)
    init.add_argument("--revision", required=True)
    init.add_argument("--campaign", default="hardened-v1-closure")
    init.add_argument("--actor", default="release-operator")
    _policy_arguments(init)

    _store_command(sub, "status", command_status, "show campaign summary")
    _store_command(sub, "progress", command_progress, "show weighted progress and remaining critical path")
    _store_command(sub, "metrics", command_metrics, "show event, attempt, and throughput metrics")
    listing = _store_command(sub, "list", command_list, "list filtered campaign tasks")
    listing.add_argument("--state", action="append", choices=[item.value for item in TaskState])
    listing.add_argument("--stage", action="append")

    lease_parser = _store_command(sub, "lease", command_lease, "lease one ready task")
    lease_parser.add_argument("--task", required=True)
    lease_parser.add_argument("--worker", required=True)
    lease_parser.add_argument("--environment-sha256", required=True)
    lease_parser.add_argument("--nonce-sha256", required=True)
    lease_parser.add_argument("--capability", action="append", default=[])
    _mutation_arguments(lease_parser)

    start_parser = _store_command(sub, "start", command_start, "start a leased task")
    start_parser.add_argument("--task", required=True)
    start_parser.add_argument("--lease-sha256", required=True)
    _mutation_arguments(start_parser)

    attach = _store_command(sub, "attach", command_attach, "attach a verified evidence receipt")
    attach.add_argument("--task", required=True)
    attach.add_argument("--receipt", type=Path, required=True)
    attach.add_argument("--attachment", type=Path)
    _mutation_arguments(attach)

    for action in ("pass", "fail", "block"):
        finish = _store_command(sub, action, command_finish, f"finish an active task as {action}")
        finish.add_argument("--task", required=True)
        finish.add_argument("--lease-sha256", required=True)
        finish.add_argument("--detail", required=True)
        if action == "fail":
            finish.add_argument("--retry", action="store_true")
        else:
            finish.set_defaults(retry=False)
        finish.set_defaults(action=action)
        _mutation_arguments(finish)

    expire = _store_command(sub, "expire", command_expire, "expire overdue leases")
    expire.add_argument("--now-ns", type=int, required=True)
    _mutation_arguments(expire)

    invalidation = _store_command(sub, "invalidate", command_invalidate, "invalidate tasks and all descendants")
    invalidation.add_argument("--task", action="append", required=True)
    invalidation.add_argument("--reason", required=True)
    _mutation_arguments(invalidation)

    _store_command(sub, "audit", command_audit, "verify store, journal, and attachments")
    recover = _store_command(sub, "recover-lock", command_recover_lock, "quarantine a stale lock")
    recover.add_argument("--minimum-age", type=int, default=6 * 60 * 60)
    return root


def main(argv=None) -> int:
    args = parser().parse_args(argv)
    try:
        return args.handler(args)
    except (ControlError, OSError, ValueError) as exc:
        print(f"closure control error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
