# SPDX-License-Identifier: LGPL-2.1-or-later
"""Operator console for the FoamCAD Job Manager (§15.7, §21.1).

§15.7 requires a job manager to provide progress, safe cancellation and crash
recovery. Those are properties of the store, and the store is files on disk --
which means the operator surface for them does not need a service, a socket,
or a running manager. It needs a program that can open the store directory and
tell the truth about what is in it, including when the manager that wrote it is
gone. That is exactly the case an operator is in when something has broken.

Every command here is either read-only or writes a single durable intent:

    list / status / events / summary / verify / bundle    read-only
    cancel                                                writes cancel.json
    recover                                               reclaims dead leases

**Nothing in this module starts a process.** §21.1 forbids an arbitrary shell
endpoint, and the strongest form of that guarantee is a console with no code
path to ``subprocess`` at all: there is no ``run`` command, no executable
argument, and no configuration field naming a program. Launching work is the
job manager's own responsibility, under the approved-executable allowlist in
:class:`Host.supervisor.WorkerSupervisor`.

Output is JSON on stdout so the console composes with other tooling; a
non-zero exit means the command found a problem, not that it failed to run.

Run:  python -m Host.operator --store <job-store> list
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .diagnostics import bundle_root, read_bundle
from .jobstore import JobState, JobStore, JobStoreError, runnable_queue
from .publication import PublicationError, PublicationStore

EXIT_OK = 0
EXIT_PROBLEM = 1
EXIT_USAGE = 2


def _emit(value: object, *, compact: bool = False) -> None:
    print(json.dumps(value, indent=None if compact else 2, sort_keys=True, default=str))


def _store(args: argparse.Namespace) -> JobStore:
    root = Path(args.store).resolve()
    if not root.is_dir():
        raise JobStoreError(f"job store directory does not exist: {root}")
    return JobStore(root)


def _publications(args: argparse.Namespace) -> PublicationStore:
    if not args.publications:
        raise PublicationError("this command needs --publications")
    return PublicationStore(Path(args.publications).resolve())


def command_list(args: argparse.Namespace) -> int:
    store = _store(args)
    state = JobState(args.state) if args.state else None
    records = store.list_jobs(state=state, limit=args.limit)
    _emit([item.to_dict() for item in records], compact=args.compact)
    return EXIT_OK


def command_queue(args: argparse.Namespace) -> int:
    """Why a job is not running: the runnable queue, in the order it will run."""
    store = _store(args)
    runnable = runnable_queue(store)
    runnable_ids = {item.job_id for item in runnable}
    queued = store.list_jobs(state=JobState.QUEUED)
    blocked = [
        {"job_id": item.job_id, "revision_id": item.spec.revision_id,
         "priority": item.spec.priority,
         "reason": (
             "attempt budget exhausted"
             if item.attempt >= item.spec.maximum_attempts
             else "another live job is writing this revision (§3.12)"
         )}
        for item in queued if item.job_id not in runnable_ids
    ]
    _emit(
        {
            "runnable": [
                {"position": index, "job_id": item.job_id,
                 "priority": item.spec.priority,
                 "revision_id": item.spec.revision_id,
                 "created_ns": item.spec.created_ns}
                for index, item in enumerate(runnable, start=1)
            ],
            "blocked": blocked,
            "queued": len(queued),
        },
        compact=args.compact,
    )
    return EXIT_OK


def command_integrity(args: argparse.Namespace) -> int:
    """Sweep every durable record rather than stopping at the first bad one."""
    store = _store(args)
    ok, findings = store.integrity_check()
    _emit({"ok": ok, "jobs": len(store.job_ids()), "findings": list(findings)},
          compact=args.compact)
    return EXIT_OK if ok else EXIT_PROBLEM


def command_status(args: argparse.Namespace) -> int:
    store = _store(args)
    record = store.read(args.job_id)
    payload = record.to_dict()
    payload["spec"] = record.spec.to_dict()
    payload["cancellation_requested"] = store.cancellation_requested(args.job_id)
    payload["events_verified"] = store.verify_events(args.job_id)
    if args.events:
        payload["events"] = list(store.events(args.job_id))
    _emit(payload, compact=args.compact)
    # An unverifiable event chain is a problem an operator must see in the
    # exit status, not only in a field they might not read.
    return EXIT_OK if payload["events_verified"] else EXIT_PROBLEM


def command_events(args: argparse.Namespace) -> int:
    store = _store(args)
    # An empty event sequence is a valid chain for a newly-created job, but it
    # is not evidence that an unknown job verified.  Resolve the durable record
    # first so ``verify_events`` cannot turn absence into a successful audit.
    store.read(args.job_id)
    verified = store.verify_events(args.job_id)
    _emit(
        {"job_id": args.job_id, "verified": verified,
         "events": list(store.events(args.job_id))},
        compact=args.compact,
    )
    return EXIT_OK if verified else EXIT_PROBLEM


def command_cancel(args: argparse.Namespace) -> int:
    store = _store(args)
    payload = store.request_cancellation(args.job_id, actor=args.actor, reason=args.reason)
    _emit({"cancellation": payload, "record": store.read(args.job_id).to_dict()},
          compact=args.compact)
    return EXIT_OK


def command_recover(args: argparse.Namespace) -> int:
    store = _store(args)
    actions = store.recover()
    _emit({"recovered": list(actions), "count": len(actions)}, compact=args.compact)
    return EXIT_OK


def command_summary(args: argparse.Namespace) -> int:
    store = _store(args)
    payload = {"store": store.summary()}
    if args.publications:
        publications = _publications(args)
        payload["head"] = publications.head()
        payload["revisions"] = list(publications.revision_ids())
    _emit(payload, compact=args.compact)
    return EXIT_OK


def command_verify(args: argparse.Namespace) -> int:
    """Re-hash every published revision and re-walk every durable event chain."""
    store = _store(args)
    findings: list[dict] = []
    for job_id in store.job_ids():
        if not store.verify_events(job_id):
            findings.append({"job_id": job_id, "finding": "event chain does not verify"})
    revisions = []
    if args.publications:
        publications = _publications(args)
        for revision_id in publications.revision_ids():
            try:
                problems = publications.verify(revision_id)
            except PublicationError as exc:
                findings.append({"revision_id": revision_id, "finding": str(exc)})
                continue
            revisions.append({"revision_id": revision_id, "findings": list(problems)})
            findings.extend(
                {"revision_id": revision_id, "finding": item} for item in problems
            )
    _emit(
        {"jobs": len(store.job_ids()), "revisions": revisions,
         "findings": findings, "ok": not findings},
        compact=args.compact,
    )
    return EXIT_OK if not findings else EXIT_PROBLEM


def command_bundle(args: argparse.Namespace) -> int:
    store = _store(args)
    try:
        _emit(read_bundle(store.root, args.job_id), compact=args.compact)
    except (FileNotFoundError, ValueError) as exc:
        _emit({"job_id": args.job_id, "error": str(exc),
               "bundles": bundle_root(store.root).as_posix()}, compact=args.compact)
        return EXIT_PROBLEM
    return EXIT_OK


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="Host.operator", description=__doc__)
    parser.add_argument("--store", required=True, help="job store root directory")
    parser.add_argument("--publications", help="publication store root directory")
    parser.add_argument("--compact", action="store_true", help="emit one-line JSON")
    subparsers = parser.add_subparsers(dest="command", required=True)

    listing = subparsers.add_parser("list", help="list durable job records")
    listing.add_argument("--state", choices=sorted(item.value for item in JobState))
    listing.add_argument("--limit", type=int, default=None, help="bound the result")
    listing.set_defaults(function=command_list)

    queue = subparsers.add_parser("queue", help="the runnable queue, and what blocks the rest")
    queue.set_defaults(function=command_queue)

    integrity = subparsers.add_parser(
        "integrity", help="sweep every record's seals and hash chains"
    )
    integrity.set_defaults(function=command_integrity)

    status = subparsers.add_parser("status", help="show one job and verify its log")
    status.add_argument("job_id")
    status.add_argument("--events", action="store_true")
    status.set_defaults(function=command_status)

    events = subparsers.add_parser("events", help="dump and verify a job's event chain")
    events.add_argument("job_id")
    events.set_defaults(function=command_events)

    cancel = subparsers.add_parser("cancel", help="record a durable cancellation")
    cancel.add_argument("job_id")
    cancel.add_argument("--actor", default="operator")
    cancel.add_argument("--reason", default="")
    cancel.set_defaults(function=command_cancel)

    recover = subparsers.add_parser("recover", help="reclaim jobs whose owner died")
    recover.set_defaults(function=command_recover)

    summary = subparsers.add_parser("summary", help="counts by state, plus the head")
    summary.set_defaults(function=command_summary)

    verify = subparsers.add_parser("verify", help="re-verify event chains and publications")
    verify.set_defaults(function=command_verify)

    bundle = subparsers.add_parser("bundle", help="read a job's diagnostic bundle index")
    bundle.add_argument("job_id")
    bundle.set_defaults(function=command_bundle)
    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.function(args))
    except (JobStoreError, PublicationError, OSError, ValueError) as exc:
        print(
            json.dumps({"error": type(exc).__name__, "message": str(exc)}),
            file=sys.stderr,
        )
        return EXIT_USAGE


if __name__ == "__main__":
    raise SystemExit(main())
