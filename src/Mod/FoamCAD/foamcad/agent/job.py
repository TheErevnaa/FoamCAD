# SPDX-License-Identifier: LGPL-2.1-or-later
"""The Job Manager and the agent protocol (Master Plan §15.5, §15.7, FC10).

An unattended run of Facade commands, with the things §15.7 requires around it:
progress, safe cancellation, structured logs, and a decision about what happens
when step 41 of 60 fails.

**The agent protocol is propose-then-confirm, and the proposal is a dry run.**
§15.5 wants high-impact work to need explicit confirmation, and the only
honest way to confirm something is to be told what it will do. `propose()`
runs every step in DRY_RUN through the same Facade the real execution uses --
not a simulation of it, which would be a second implementation that drifts.

**§15.7's "atomic commit or discard" is opt-in and, when opted into, real.**
`run(atomic=True)` snapshots the semantic state, counts the committed steps,
and on any failure or cancellation undoes them: one document undo per
committed command (each command is exactly one FoamCAD transaction -- the
Facade's boundary, reused rather than reinvented), the region table and
parameter registry restored from the snapshot, and the revision head rewound
to where the job started (`RevisionGraph.rewind`, which also drops the
abandoned revisions to INVALID so §3.11's stale-state rule holds). What atomic
mode cannot retract is files a committed step wrote -- a published package is
immutable by design (§16.4) -- and the docstring says so rather than letting
`atomic` imply it. The default stays non-atomic: stopping at the first
failure and reporting exactly what landed is the right behaviour for a job a
human is watching; all-or-nothing is the right one for §3.12's unattended
workers, and the worker opts in.

`JobResult.atomic` reports what *happened*, never asserts what should have.

Pure. A job is a list of command envelopes; the document rollback goes
through duck-typed `undo()` exactly as the Facade's transactions go through
duck-typed `openTransaction`.
"""

from __future__ import annotations

import copy
import json
import os
import time
from .codec import encode, decode, resolve_step
from dataclasses import dataclass, field, asdict, is_dataclass
from enum import Enum

from ..facade.params import classify_failure
from ..facade.history import own_step
from ..facade.envelope import (
    Actor,
    CancellationToken,
    Command,
    Confirmation,
    ExecutionMode,
    LifecycleState,
    Source,
)


#: PLAN-022 R4: the status of a step after a failed one: reported, never run.
SKIPPED = "skipped"

#: BUG-2721: called as (step_id, index, step) before each step runs; set by a supervised MCP kernel child
#: (agent/recovery.py) so a native crash can be reported with the step it happened in.
STEP_OBSERVER = None


class JobError(RuntimeError):
    """A job could not be built or run."""


def _receipt_value(value):
    if isinstance(value, Enum):
        return value.value
    if hasattr(value, "to_dict"):
        return _receipt_value(value.to_dict())
    if is_dataclass(value):
        return _receipt_value(asdict(value))
    if isinstance(value, dict):
        return {str(k): _receipt_value(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [_receipt_value(v) for v in value]
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    return {"type": type(value).__name__, "description": str(value)}


@dataclass
class JobStep:
    """One command in a job, before it is a Command.

    Separate from `Command` because a job is authored once and executed twice
    -- once as a proposal, once for real -- and the two differ only in mode and
    idempotency key. Reusing one Command object for both would replay the
    proposal's key and hit the Facade's idempotency cache.
    """

    command_id: str
    params: dict = field(default_factory=dict)
    confirmation: Confirmation | None = None
    note: str = ""
    step_id: str = ""
    #: Optional display group (agent recipes); omitted from the dict when None.
    group: str | None = None
    #: The step names a face or edge directly; it may pick another after an edit.
    fixed_reference: bool = False

    def to_dict(self) -> dict:
        payload = {
            "command_id": self.command_id,
            "schema_version": 1,
            "params": encode(self.params),
            "confirmed": self.confirmation is not None,
            "note": self.note,
            "step_id": self.step_id,
        }
        if self.group is not None:
            payload["group"] = self.group
        if self.fixed_reference:
            payload["fixed_reference"] = True
        return payload

    @classmethod
    def from_dict(cls, payload):
        if payload.get("schema_version") != 1:
            raise ValueError("Unsupported job step schema; legacy string parameters cannot be replayed safely")
        params = decode(payload["params"])
        if not isinstance(params, dict) or not isinstance(payload.get("command_id"), str):
            raise ValueError("A workflow step needs a command identifier and parameter object")
        return cls(payload["command_id"], params,
                   note=payload.get("note", ""), step_id=payload.get("step_id", ""),
                   group=payload.get("group"),
                   fixed_reference=bool(payload.get("fixed_reference", False)))


@dataclass
class StepOutcome:
    """What one step did.

    `impacts` and `artifacts` are the step's own evidence, carried rather than
    discarded. A batch caller -- a parametric study, above all -- has to decide
    whether a *critical* named region survived this step's reconciliation and
    where the package it wrote landed, and reconstructing either from the
    document afterwards would be reading the answer off the world instead of
    off the result envelope Contract A.4 already defines.
    """

    index: int
    command_id: str
    status: str
    committed: bool
    revision: str = ""
    message: str = ""
    warnings: list = field(default_factory=list)
    #: SemanticImpact.to_dict() per affected region (Contract A.4).
    impacts: list = field(default_factory=list)
    #: {"kind", "path", "payload"} per OperationArtifact (Contract A.4).
    artifacts: list = field(default_factory=list)
    created: list = field(default_factory=list)
    modified: list = field(default_factory=list)
    deleted: list = field(default_factory=list)
    findings: list = field(default_factory=list)
    recovery: dict | None = None
    journal_entry: str = ""
    history: list = field(default_factory=list)
    #: BUG-291: the Facade's ErrorCode for a refused step ("" when it committed).
    error_code: str = ""
    #: PLAN-022 R3: wall seconds of the step ("seconds") and the Facade's per-phase timings (handler_s, commit_s ...);
    #: workflow_run adds the checkpoint written before the step ("checkpoint_s").
    timing: dict = field(default_factory=dict)
    #: PLAN-022 R4: the recipe step's id (its step_id, else its 1-based position), the object it built or changed,
    #: and the structured ``error`` block of a step that did not commit (agent/step_errors.py).
    step_id: str = ""
    object: str | None = None
    error: dict | None = None

    def artifact(self, kind: str):
        """The payload of the first artifact of `kind`, or None."""
        return next(
            (a.get("payload") for a in self.artifacts if a.get("kind") == kind),
            None,
        )

    def to_dict(self) -> dict:
        return {
            "index": self.index,
            "command_id": self.command_id,
            "status": self.status,
            "committed": self.committed,
            "revision": self.revision,
            "message": self.message,
            "error_code": self.error_code,
            "timing": dict(self.timing),
            "step_id": self.step_id,
            "kind": self.command_id,
            "object": self.object,
            **({"error": copy.deepcopy(self.error)} if self.error is not None else {}),
            "warnings": list(self.warnings),
            "created": encode(self.created),
            "modified": encode(self.modified),
            "deleted": encode(self.deleted),
            "findings": copy.deepcopy(self.findings),
            "recovery": copy.deepcopy(self.recovery),
            "journal_entry": self.journal_entry,
            "history": list(self.history),
            "impacts": [dict(i) for i in self.impacts],
            "artifacts": [
                copy.deepcopy(a)
                for a in self.artifacts
            ],
        }


@dataclass
class JobResult:
    """§15.7's structured log, as data."""

    steps: list = field(default_factory=list)
    cancelled: bool = False
    started_head: str = ""
    final_head: str = ""
    #: True when a failed atomic job's committed steps were undone: document
    #: undone, semantic state restored, head rewound.
    rolled_back: bool = False
    #: Path of the diagnostic bundle written for a failed job, if any (§15.7).
    bundle: str = ""
    #: PLAN-022 R3: {"total_s", "steps_s"} of the run (workflow_run adds its checkpoint seconds).
    timing: dict = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return bool(self.steps) and all(s.committed for s in self.steps)

    @property
    def committed(self) -> list:
        return [s for s in self.steps if s.committed]

    @property
    def failed(self) -> list:
        return [s for s in self.steps if not s.committed and s.status != SKIPPED]

    @property
    def skipped(self) -> list:
        """PLAN-022 R4: the steps after a failed one, reported but not run."""
        return [s for s in self.steps if s.status == SKIPPED]

    @property
    def error(self) -> dict | None:
        """The ``error`` block of the first step that failed, or None."""
        return next((s.error for s in self.steps if s.error is not None), None)

    @property
    def atomic(self) -> bool:
        """Did this job commit all-or-nothing?

        True when everything succeeded, when no revision landed at all, or
        when the landed steps were rolled back (atomic mode's discard). §15.7
        asks for "atomic commit or discard" and this reports whether it
        *happened*, never asserts that it must -- a partial non-atomic job
        still reports False, because a property that lied about it would be
        worse than the gap it used to describe. "Landed" rather than
        "committed": a REQUIRES_REVIEW step committed a revision too, and a
        job that left one behind was not all-or-nothing.
        """
        return (
            self.ok
            or self.rolled_back
            or not any(s.revision for s in self.steps)
        )

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "atomic": self.atomic,
            "rolled_back": self.rolled_back,
            "cancelled": self.cancelled,
            "started_head": self.started_head,
            "final_head": self.final_head,
            "committed": len(self.committed),
            "failed": len(self.failed),
            "skipped": len(self.skipped),
            **({"error": copy.deepcopy(self.error)} if self.error is not None else {}),
            "bundle": self.bundle,
            "timing": dict(self.timing),
            "steps": [s.to_dict() for s in self.steps],
        }


#: BUG-2399: the run results a recipe keeps in the workflow property, newest last. Older ones are dropped.
MAX_STORED_RUNS = 20
#: BUG-2399: the step fields a stored run keeps. The evidence fields (impacts, artifacts, findings, recovery,
#: history) stay in the result the caller gets back and in the facade journal, not in every later save.
STORED_STEP_FIELDS = ("index", "command_id", "status", "committed", "revision", "message", "error_code",
                      "warnings", "created", "modified", "deleted", "journal_entry", "step_id", "error")


def stored_run(result: dict) -> dict:
    """`JobResult.to_dict()` as a recipe stores it under ``runs``: its summary and each step's outcome, without
    the per-step evidence that made every recipe save re-serialise all past runs in full (BUG-2399)."""
    run = {key: value for key, value in result.items() if key != "steps"}
    run["steps"] = [{key: step[key] for key in STORED_STEP_FIELDS if key in step}
                    for step in result.get("steps", ())]
    return run


def append_run(recipe: dict, result: dict) -> dict:
    """`recipe` with `result` stored as its newest run, keeping the last MAX_STORED_RUNS (BUG-2399)."""
    recipe["runs"] = (list(recipe.get("runs") or ()) + [stored_run(result)])[-MAX_STORED_RUNS:]
    return recipe


def _object_of(created, modified, params):
    """The document object a step built (its first created object), else changed, else names in its parameters."""
    for refs in (created, modified):
        for ref in refs or ():
            if getattr(ref, "kind", "") == "object":
                return str(ref.identifier)
    name = (params or {}).get("name") if isinstance(params, dict) else None
    return name if isinstance(name, str) else None


def finished(steps):
    """Run a stepwise generator to its end without stopping; its return value."""
    while True:
        try:
            next(steps)
        except StopIteration as done:
            return done.value


def landed_names(result: dict) -> list:
    """The names of what the steps of a run's result dict made or changed."""
    return [str(ref["identifier"] if isinstance(ref, dict) else ref) for step in result.get("steps", ())
            if step.get("revision") for key in ("created", "modified") for ref in step.get(key) or ()]


def scheduled_step_runner(facade, owner_call, timeout=None):
    """A ``JobManager`` step runner for a job that runs on its own thread, off the GUI thread (PLAN-019 P3).

    Each step is submitted through ``facade.submit`` on the owner thread (``owner_call(fn)`` runs ``fn`` there
    and returns its value) and this thread waits for the receipt, so the GUI stays live while a worker computes.
    With no scheduler attached, or ``FOAMCAD_EXECUTION=inline``, the step runs through ``facade.execute`` on the
    calling thread as before. Never use it on the GUI thread itself: ``Receipt.wait`` would block it.
    """
    import os  # noqa: PLC0415

    def run(command):
        if getattr(facade, "scheduler", None) is None or os.environ.get("FOAMCAD_EXECUTION", "") == "inline":
            return facade.execute(command)
        receipt = owner_call(lambda: facade.submit(command))
        if not receipt.wait(timeout):
            owner_call(receipt.cancel)
            raise JobError(f"step {command.command_id} did not finish within {timeout} s; cancelled")
        if receipt.result is None:
            raise JobError(f"step {command.command_id} produced no result ({receipt.outcome}: {receipt.detail})")
        return receipt.result

    return run


class JobManager:
    """§15.7: run a batch of Facade commands, unattended.

    Deliberately thin. Every guarantee a job needs -- one writer per revision
    (§3.12), rollback on failure (§16.5), reconciliation (Contract A.2) -- is
    the Facade's and the revision graph's already. A job manager that
    re-implemented any of them would be a second copy of the rules, and the
    copy is the one that drifts.
    """

    def __init__(self, facade, *, actor: Actor = Actor.AGENT, source: Source = Source.FOAMAGENT,
                 step_runner=None):
        self._facade = facade
        #: ``step_runner(command) -> CommandResult``; ``scheduled_step_runner`` for a job off the GUI thread.
        self._step_runner = step_runner
        self._actor = actor
        self._source = source

    # -- §15.5: propose, then confirm ----------------------------------

    def propose(self, steps, *, job_id: str = "proposal") -> JobResult:
        """Dry-run every step and report what it would do.

        The agent protocol's first half. It runs through the *real* Facade in
        DRY_RUN, so a proposal is bound by the same capability policy,
        confirmation rules and validation as the execution -- a proposal that
        could pass where the execution would fail is not a proposal, it is a
        guess with a nicer name.

        A dry run does not commit, so `JobResult.ok` is False by construction
        here. Read `steps`.
        """
        return self._run(steps, job_id=job_id, mode=ExecutionMode.DRY_RUN)

    def run(
        self,
        steps,
        *,
        job_id: str = "job",
        on_progress=None,
        token: CancellationToken | None = None,
        atomic: bool = False,
        bundle_dir: str | None = None,
        expected_revision=None,
        undo_group: bool = False,
    ) -> JobResult:
        """Execute the job. Stops at the first step that does not commit.

        Stopping is the point. §20.4's rule -- an incorrect automatic result is
        more dangerous than asking -- means a job whose step 12 needed review
        must not run step 13 against a model it did not expect.

        ``atomic=True`` adds §15.7's discard half: if any step fails or the
        job is cancelled after something committed, every committed step is
        undone -- document, semantic state, and revision head. Refused up
        front when the bound document cannot undo, because a promise this
        mode cannot keep must not be accepted. Files written by committed
        steps are NOT retracted (a publication is immutable, §16.4); a job
        that publishes should publish last.

        ``undo_group=True`` (BUG-2298) folds the whole job into ONE undo step
        and implies ``atomic``: any failure aborts the single transaction.

        ``bundle_dir`` names a directory to receive a diagnostic bundle when
        the job does not succeed (§15.7): the job spec, per-step outcomes,
        the journal tail, and the semantic state summary, as files a human
        or a bug report can carry.
        """
        document = self._facade.document
        if atomic and document is not None and not hasattr(document, "undo"):
            raise JobError(
                "atomic=True needs a document that supports undo; this one "
                "does not, and accepting the job would promise a rollback "
                "that cannot happen"
            )

        grouped = False
        if undo_group:
            atomic = True
            begin = getattr(self._facade, "begin_undo_group", None)
            grouped = bool(begin and begin("WORKFLOW.RUN"))
        try:
            result = self._run(
                steps,
                job_id=job_id,
                mode=ExecutionMode.EXECUTE,
                on_progress=on_progress,
                token=token,
                atomic=atomic,
                expected_revision=expected_revision,
                grouped=grouped,
            )
        except BaseException:
            if grouped:
                self._facade.end_undo_group(False)
            raise
        if grouped:
            self._facade.end_undo_group(result.ok and not result.rolled_back)
        if bundle_dir and not result.ok:
            try:
                result.bundle = self._write_bundle(bundle_dir, job_id, steps, result)
            except Exception:  # noqa: BLE001 - diagnostics must not mask the failure
                result.bundle = ""
        return result

    # -- the loop ------------------------------------------------------

    def _name_failure(self, outcome: "StepOutcome", params) -> None:
        """PLAN-022 R4: the structured ``error`` block of a step that did not commit."""
        from .step_errors import error_block  # noqa: PLC0415

        try:
            outcome.error = error_block(step_id=outcome.step_id, step_index=outcome.index,
                                        command_id=outcome.command_id, message=outcome.message,
                                        error_code=outcome.error_code, artifacts=outcome.artifacts,
                                        params=params, facade=self._facade)
        except Exception as exc:  # noqa: BLE001 - naming a failure never hides it
            outcome.error = {"code": outcome.error_code or "INTERNAL_FAILURE", "step_id": outcome.step_id,
                             "step_index": outcome.index, "kind": outcome.command_id, "object": None,
                             "inputs": [], "parameters": [], "message": outcome.message, "kernel": None,
                             "hint": f"the failure could not be classified ({type(exc).__name__}: {exc})"}
        outcome.object = outcome.error.get("object") or outcome.object

    def _snapshot_semantics(self):
        """Deep-copy the state the Facade's undo cannot see.

        The document transaction restores geometry; the region table, its
        memberships, and the parameter registry are Python state beside the
        document, and a job-level discard must restore them too or a rolled
        back job would leave names pointing at geometry that was undone.
        """
        regions = self._facade._regions  # noqa: SLF001 - the job's snapshot boundary
        return (
            copy.deepcopy(regions.regions),
            copy.deepcopy(regions.memberships),
            copy.deepcopy(getattr(regions, "__foamcad_parameters__", None)),
        )

    def _restore_semantics(self, snapshot) -> None:
        regions = self._facade._regions  # noqa: SLF001
        saved_regions, saved_memberships, saved_parameters = snapshot
        regions.regions.clear()
        regions.regions.update(saved_regions)
        regions.memberships.clear()
        regions.memberships.update(saved_memberships)
        if saved_parameters is not None:
            regions.__foamcad_parameters__ = saved_parameters

    def _discard_committed(self, result: JobResult, snapshot, started_head, grouped=False) -> None:
        """§15.7's discard: undo the document, restore semantics, rewind.

        Counts *landed revisions*, not COMMITTED statuses. A step that ends in
        REQUIRES_REVIEW has still committed a revision and its geometry (the
        work is real; a reviewer was meant to look at it) -- the job stops on
        it, and an atomic job must undo it like any other landing. Counting
        only clean commits left the review-status step's geometry behind,
        which fc10's own check caught on first run.
        """
        landed = [s for s in result.steps if s.revision]
        document = self._facade.document
        if grouped:
            # BUG-2298: one transaction holds every step; abort it whole.
            self._facade.end_undo_group(False)
        elif document is not None:
            # One undo per landed command: each command is exactly one
            # FoamCAD transaction (the Facade's own boundary).
            for _ in landed:
                try:
                    with own_step():
                        document.undo()
                except Exception as exc:  # noqa: BLE001 - preserve evidence of partial undo
                    result.rolled_back = False
                    result.steps[-1].warnings.append(
                        f"Rollback incomplete: {exc}. Recover the document before continuing."
                    )
                    return
        self._restore_semantics(snapshot)
        graph = self._facade._graph  # noqa: SLF001
        if str(graph.head) != str(started_head):
            graph.rewind(started_head)
        result.rolled_back = True

    def _write_bundle(self, bundle_dir, job_id, steps, result: JobResult) -> str:
        """§15.7: a failed job leaves evidence a human can carry."""
        target = os.path.join(str(bundle_dir), f"bundle-{job_id}")
        os.makedirs(target, exist_ok=True)

        def _dump(name, payload):
            with open(
                os.path.join(target, name), "w", encoding="utf-8", newline="\n"
            ) as handle:
                json.dump(payload, handle, indent=2, sort_keys=True, default=str)
                handle.write("\n")

        _dump("job.json", {"job_id": job_id, "steps": [s.to_dict() for s in steps]})
        _dump("result.json", result.to_dict())
        journal = self._facade.journal
        _dump(
            "journal-tail.json",
            [entry.to_dict() for entry in list(journal)[-20:]],
        )
        regions = self._facade._regions  # noqa: SLF001
        _dump(
            "semantic-state.json",
            {
                "regions": len(regions.regions),
                "review_states": {
                    str(r.sem_id): r.review_state.value
                    for r in regions.regions.values()
                },
                "head": str(self._facade.head),
            },
        )
        return target

    def _run(self, steps, **options) -> JobResult:
        return finished(self.stepwise(steps, **options))

    def stepwise(
        self, steps, *, job_id, mode=ExecutionMode.EXECUTE, on_progress=None, token=None, atomic=False,
        expected_revision=None, grouped=False
    ):
        """The loop as a generator that returns the JobResult (BUG-5244). It stops before each step with
        ``("before", index, total, command id, parameters)`` and after it with ``("after", StepOutcome)``, so a
        caller off the GUI thread can run each step in its own turn there and leave the window free between them."""
        steps = list(steps)
        if not steps:
            raise JobError("a job needs at least one step")

        graph = self._facade._graph  # noqa: SLF001 - the head is the job's anchor
        started_head = graph.head
        if expected_revision is not None and str(expected_revision) != str(started_head):
            raise JobError("Workflow revision conflict: the model changed since this recipe was read")
        expected_head = started_head
        outputs = {}
        aliases = [step.step_id or str(i) for i, step in enumerate(steps, 1)]
        if len(set(aliases)) != len(aliases):
            raise JobError("Workflow step identifiers must be unique")
        result = JobResult(started_head=str(graph.head))
        run_started = time.perf_counter()
        snapshot = self._snapshot_semantics() if atomic else None

        for index, step in enumerate(steps, start=1):
            if token is not None and token.is_cancelled:
                # §15.7's safe cancellation: between steps, never inside one.
                # A job stopped mid-command would leave the Facade's own
                # transaction to unwind it, which it does -- but the *job* would
                # not know whether it had.
                result.cancelled = True
                break

            if on_progress is not None:
                on_progress(index, len(steps), step.command_id)
            if STEP_OBSERVER is not None:
                STEP_OBSERVER(aliases[index - 1], index, step)

            try:
                params = resolve_step(step.command_id, step.params, outputs, self._facade)
            except ValueError as exc:
                result.steps.append(StepOutcome(index, step.command_id, "error", False, message=str(exc),
                                                error_code="INVALID_INPUT", step_id=aliases[index - 1]))
                self._name_failure(result.steps[-1], step.params)
                break
            yield "before", index, len(steps), step.command_id, params
            command = Command(
                command_id=step.command_id,
                actor=self._actor,
                source=self._source,
                expected_revision=expected_head,
                idempotency_key=f"{job_id}-{mode.value}-{index}",
                params=params,
                mode=mode,
                confirmation=step.confirmation,
                cancellation_token=token,
            )

            try:
                step_started, phases = time.perf_counter(), {}
                outcome = (self._step_runner or self._facade.execute)(command)
                phases = dict(getattr(outcome, "timings", None) or {})
                status = outcome.status.value
                committed = outcome.status is LifecycleState.COMMITTED
                message = outcome.message
                error_code = str(getattr(outcome, "error_code", "") or "")
                warnings = list(outcome.warnings)
                revision = str(outcome.new_revision or "")
                created = list(outcome.created)
                modified, deleted = list(outcome.modified), list(outcome.deleted)
                findings = [_receipt_value(f) for f in outcome.findings]
                recovery = ({"rolled_back_to": str(outcome.recovery.rolled_back_to or ""), "guidance": outcome.recovery.guidance} if outcome.recovery else None)
                journal_entry = str(outcome.journal_entry or "")
                history = [state.value for state in outcome.history]
                if outcome.new_revision is not None:
                    expected_head = outcome.new_revision
                outputs[aliases[index - 1]] = created
                impacts = [impact.to_dict() for impact in outcome.semantic_impacts]
                artifacts = [
                    {"kind": item.kind, "path": item.path, "payload": copy.deepcopy(item.payload)}
                    for item in outcome.artifacts
                ]
            except Exception as exc:  # noqa: BLE001 - a job survives a bad step
                # A handler that raises is a step that failed, not a job that
                # crashed. The Facade has already rolled its revision back; the
                # job's part is to record it and stop.
                status, committed, message = "error", False, str(exc)
                error_code = classify_failure(step.command_id, params, exc)[0]
                warnings, revision = [], ""
                impacts, artifacts = [], []
                created = []
                modified, deleted, findings, recovery, journal_entry, history = [], [], [], None, "", []

            result.steps.append(
                StepOutcome(
                    index=index,
                    command_id=step.command_id,
                    status=status,
                    committed=committed,
                    revision=revision,
                    message=message,
                    warnings=warnings,
                    impacts=impacts,
                    artifacts=artifacts,
                    created=created,
                    modified=modified, deleted=deleted, findings=findings,
                    recovery=recovery, journal_entry=journal_entry, history=history,
                    error_code=error_code,
                    step_id=aliases[index - 1],
                )
            )
            outcome_row = result.steps[-1]
            outcome_row.object = _object_of(created, modified, params)
            if not committed and status != LifecycleState.PLANNED.value:
                self._name_failure(outcome_row, params)

            result.steps[-1].timing = {"seconds": round(time.perf_counter() - step_started, 4),
                                       **{k: round(v, 4) for k, v in phases.items()}}
            yield "after", outcome_row

            if not committed and mode is ExecutionMode.EXECUTE:
                break

        if (
            atomic
            and mode is ExecutionMode.EXECUTE
            and not result.ok
            and any(s.revision for s in result.steps)
        ):
            self._discard_committed(result, snapshot, started_head, grouped=grouped)

        if mode is ExecutionMode.EXECUTE and result.failed and not result.cancelled:
            # PLAN-022 R4: the steps after the failed one are reported as skipped, not left out.
            for later in range(len(result.steps) + 1, len(steps) + 1):
                result.steps.append(StepOutcome(later, steps[later - 1].command_id, SKIPPED, False,
                                                step_id=aliases[later - 1],
                                                message=f"not run: step {result.failed[0].step_id} failed"))

        result.timing = {"total_s": round(time.perf_counter() - run_started, 4),
                         "steps_s": round(sum(s.timing.get("seconds", 0.0) for s in result.steps), 4)}
        result.final_head = str(graph.head)
        return result
