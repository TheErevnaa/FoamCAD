# SPDX-License-Identifier: LGPL-2.1-or-later
"""CAD.BATCH: several in-document operations as one command (SM-01b, plan §4.1).

The children run inside the batch's own facade transaction: one revision, one
receipt, one undo step, and a failure anywhere rolls the whole batch back.
Each child is validated by the facade's own `_validate` (capability, actor,
units, declared keys) right before it runs, with its earlier-step references
resolved; the shape of the whole request is checked before anything runs.

Sketch edits defer their rebuild (`HandlerContext.deferred`). A run of them
shares one recompute, taken at the next dependency barrier: before any other
child, before a face query is resolved against the model, and at the end. An
in-place re-loft (CAD.LOFT ``target``) defers the same way, so lofts that only
fit each other (an outer and inner skin) can be re-lofted together.
"""
from __future__ import annotations

from time import perf_counter

from . import params as params_contract
from .dispatch import HandlerContext, HandlerError, LifecycleTrace, given_tolerance
from .envelope import Command, OperationArtifact

#: Children whose handler only edits a sketch and then recomputes, so their
#: rebuild can wait for the next barrier.
DEFERRABLE = frozenset({
    "CAD.SKETCH.GEOMETRY.CREATE", "CAD.SKETCH.GEOMETRY.DELETE", "CAD.SKETCH.GEOMETRY.REPLACE",
    "CAD.SKETCH.CONSTRAINT.ADD", "CAD.SKETCH.CONSTRAINT.REMOVE", "CAD.SKETCH.CONSTRAINT.SET",
    "CAD.SKETCH.CORNER_TRIM", "CAD.SKETCH.CONVERT",
    # BUG-512: the sketch edits that only change a sketch and recompute it.
    "CAD.SKETCH.TRIM", "CAD.SKETCH.EXTEND", "CAD.SKETCH.MIRROR", "CAD.SKETCH.OFFSET", "CAD.SKETCH.CHAMFER",
    "CAD.SKETCH.MOVE", "CAD.SKETCH.ROTATE", "CAD.SKETCH.SCALE", "CAD.SKETCH.PATTERN.LINEAR",
    "CAD.SKETCH.PATTERN.CIRCULAR", "CAD.SKETCH.TEXT", "CAD.SKETCH.RECTANGLE",
})

STEP_KEYS = {"id", "operation", "params"}

#: Display-state operations a batch may carry beside modelling ones, so a view change that is two
#: of them (PLAN-016 Invert visibility: hide one group, show the other) is one undo step. Kept out of
#: `admitted()`, which also decides what "Insert Feature Here" may offer.
#: BUG-3537: colouring a model is in-document too (a CAD rollback restores it), so a recipe may colour what it builds.
#: BUG-4644: hidden faces are a property of the body too, so Show all shows objects and faces as one undo step.
BATCH_DISPLAY = frozenset({"CAD.VISIBILITY.SET", "CAD.APPEARANCE.SET", "CAD.VISIBILITY.FACES"})

#: Deletion a batch may carry so a re-edit (A2-07: delete the old result, run the operation again)
#: is one undo step; the batch rollback restores what it deleted. Also kept out of `admitted()`. BUG-4215: a
#: re-edit of a result something is built on also gives the new result the old label (CAD.OBJECT.RENAME).
BATCH_EDIT = frozenset({"CAD.DELETE", "CAD.OBJECT.RENAME"})

#: In-document edits of a committed element a form commits together with CAD.FEATURE.SET as one undo step
#: (PLAN-021 A5-35 BIM element edit: level, IFC class, base; BUG-3162 found the batch refusing it). Kept out of
#: `admitted()`: they have nothing to preview.
BATCH_ELEMENT = frozenset({"CAD.BIM.ELEMENT.SET"})

#: PLAN-035 A2: Insert part in a document without an assembly makes the assembly with the first part placed, so
#: Cancel leaves nothing and one Undo removes both. Kept out of `admitted()`: they have nothing to preview.
BATCH_ASSEMBLY = frozenset({"CAD.ASSEMBLY.CREATE", "CAD.ASSEMBLY.INSERT"})

#: BUG-4727: Remove joint and Delete occurrence on several picks (commands_assembly.one_step, and Del on occurrences,
#: BUG-4729) are one batch, so one undo step; a refused one rolls back the others, as CAD.DELETE does in a re-edit.
#: CAD.ASSEMBLY.GROUND floats a part in such a batch. Kept out of `admitted()`: they have nothing to preview.
BATCH_ASSEMBLY_REMOVE = frozenset({"CAD.ASSEMBLY.JOINT.REMOVE", "CAD.ASSEMBLY.DELETE.OCCURRENCE",
                                   "CAD.ASSEMBLY.GROUND"})

#: PLAN-038 F-4-4: Mirror Sketch on several sketches is one undo step. Kept out of `admitted()`: nothing to preview.
BATCH_SKETCH = frozenset({"CAD.SKETCH.MIRROR_SKETCH"})


def admitted() -> frozenset:
    """In-document operations with no file, network or application effects.

    The same list preview runs on a disposable copy: a CAD rollback cannot
    retract an export or a closed window, so neither belongs in a batch.
    """
    from .preview import METRIC_COMMANDS  # noqa: PLC0415 - preview imports dispatch
    return METRIC_COMMANDS


def _references(value, found):
    """Collect the step names of every OutputRef in ``value``."""
    kind = type(value).__name__
    if kind == "OutputRef":
        found.append(value.step)
    elif kind == "FaceQuery":
        found.append("$face")
        _references(value.body, found)
    elif isinstance(value, dict):
        for item in value.values():
            _references(item, found)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _references(item, found)
    return found


#: BUG-3536: the keys of a workflow recipe step (agent.job.JobStep.to_dict).
JOB_STEP_KEYS = {"command_id", "schema_version", "params", "confirmed", "note", "step_id", "group",
                 "fixed_reference"}


def _from_job_step(number, step) -> dict:
    """A workflow JobStep dict as a batch step {id, operation, params} (BUG-3536)."""
    from ..agent.job import JobStep  # noqa: PLC0415 - agent imports facade

    where = f"CAD.BATCH steps[{number}]"
    unknown = sorted(set(step) - JOB_STEP_KEYS)
    if unknown:
        raise ValueError(f"{where}: unknown key(s) {unknown}; a workflow step has {sorted(JOB_STEP_KEYS)}")
    if step.get("confirmed"):
        raise ValueError(f"{where} ({step.get('step_id') or step.get('command_id')}): a confirmed workflow "
                         f"step needs its own review; run it as a separate command")
    try:
        job_step = JobStep.from_dict(step)
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"{where}: {exc}") from exc
    return {"id": job_step.step_id or f"step{number + 1}", "operation": job_step.command_id,
            "params": job_step.params}


def check_steps(facade, command) -> list[dict]:
    """Refuse a malformed batch before any child runs. Returns the steps.

    A step is {id, operation, params} or a workflow recipe step (JobStep dict: command_id,
    schema_version, encoded params, step_id), which is translated (BUG-3536)."""
    steps = command.params.get("steps")
    if not isinstance(steps, (list, tuple)) or not steps or not all(isinstance(s, dict) for s in steps):
        raise ValueError("CAD.BATCH: steps must be a non-empty list of {id, operation, params} objects")
    steps = [_from_job_step(number, step) if "command_id" in step else step
             for number, step in enumerate(steps)]
    allowed = (admitted() | BATCH_DISPLAY | BATCH_EDIT | BATCH_ELEMENT | BATCH_ASSEMBLY | BATCH_ASSEMBLY_REMOVE
               | BATCH_SKETCH)
    seen = []
    for number, step in enumerate(steps):
        where = f"CAD.BATCH steps[{number}]"
        unknown = sorted(set(step) - STEP_KEYS)
        if unknown:
            raise ValueError(f"{where}: unknown key(s) {unknown}; a step has {sorted(STEP_KEYS)}")
        name, operation = step.get("id"), step.get("operation")
        if not isinstance(name, str) or not name:
            raise ValueError(f"{where}: id must be a non-empty string")
        if name in seen:
            raise ValueError(f"{where}: id {name!r} is used twice")
        if not isinstance(operation, str) or not operation:
            raise ValueError(f"{where} ({name}): operation must be an operation id")
        if operation == "CAD.BATCH":
            raise ValueError(f"{where} ({name}): batches do not nest")
        if operation not in allowed:
            raise ValueError(
                f"{where} ({name}): {operation} cannot run inside a batch. A batch takes "
                f"in-document modelling operations only; exports, file and application "
                f"operations have effects a rollback cannot retract")
        if operation not in facade._handlers:
            raise ValueError(f"{where} ({name}): no handler registered for {operation!r}")
        capability = facade._capabilities.get(operation)
        if capability.requires_human_review:
            raise ValueError(f"{where} ({name}): {operation} needs human review of its own "
                             f"result; run it as a separate command")
        permitted, reason = facade._capabilities.is_permitted(operation, actor=command.actor.value)
        if not permitted:
            raise ValueError(f"{where} ({name}): {reason}")
        params = step.get("params", {})
        if not isinstance(params, dict):
            raise ValueError(f"{where} ({name}): params must be an object")
        for ref in _references(params, []):
            if ref != "$face" and ref not in seen:
                raise ValueError(f"{where} ({name}): refers to step {ref!r}, which is not an "
                                 f"earlier step of this batch")
        seen.append(name)
    return list(steps)


def _flush(ctx, pending, waiting, already, counters):
    """A dependency barrier: rebuild once and check every deferred edit.

    ``waiting`` names the steps whose rebuild this is; a failure here is
    reported against all of them, since one recompute cannot tell them apart.
    """
    if not pending:
        return
    from ..cad.handlers import flush_deferred  # noqa: PLC0415 - facade is kernel-free
    started = perf_counter()
    try:
        flush_deferred(ctx, list(pending), already)
    except Exception as exc:
        _blame(exc, list(waiting), "at the rebuild after step(s) " + ", ".join(map(repr, waiting)))
        raise
    finally:
        ctx.add_time("barrier_s", perf_counter() - started)
    counters["barriers"] += 1
    counters["deferred_edits"] += len(waiting)
    pending.clear()
    waiting.clear()


def _blame(exc, steps, where):
    """Name the failing step(s) in the message and in every rollback finding."""
    for finding in getattr(exc, "diagnostics", None) or ():
        if isinstance(finding, dict):
            finding.setdefault("batch_steps", steps)
    if exc.args and isinstance(exc.args[0], str) and not exc.args[0].startswith("CAD.BATCH failed"):
        exc.args = (f"CAD.BATCH failed {where}; the whole batch was rolled back: "
                    f"{exc.args[0]}",) + exc.args[1:]


def make_handler(facade):
    """The CAD.BATCH handler, bound to the facade whose policies it reuses."""

    def batch(ctx: HandlerContext) -> None:
        from ..agent.codec import resolve  # noqa: PLC0415 - agent imports facade
        from ..cad import linked_edit  # noqa: PLC0415 - Contract 7

        steps = check_steps(facade, ctx.command)
        outputs, pending, waiting, already = {}, [], [], None
        counters = {"barriers": 0, "deferred_edits": 0}
        outcomes = []
        folded = {}  # step -> the earlier step on another member of its linked set that made its edit (BUG-4747)
        for number, step in enumerate(steps):
            if facade._cancelled(ctx.command):
                ctx.warnings.append(f"CAD.BATCH cancelled before step {step['id']!r}; "
                                    f"nothing from this batch is kept")
                break
            name, operation = step["id"], step["operation"]
            params = step.get("params", {})
            if name in folded:
                outputs[name] = outputs[folded[name]]
                outcomes.append({"step": name, "operation": operation, "status": "done", "made_with": folded[name]})
                continue
            deferrable = ((operation in DEFERRABLE or (operation == "CAD.LOFT" and "target" in params))
                          and "$face" not in _references(params, []))
            if not deferrable:
                _flush_step(ctx, pending, waiting, already, counters, outcomes)
                already = None
            outcome = {"step": name, "operation": operation, "status": "running"}
            outcomes.append(outcome)
            started = perf_counter()
            try:
                resolved = resolve(params, outputs, facade)
                # BUG-277: a step's {document, object} references resolve as a single command's do.
                resolved = params_contract.resolve_qualified(operation, resolved, getattr(ctx.document, "Name", ""))
                later = [] if deferrable else _literal_edits(steps[number + 1:], folded)
                resolved, joined = linked_edit.join_members(ctx.document, operation, resolved, later)
                folded.update(dict.fromkeys(joined, name))
                child = Command(command_id=operation, actor=ctx.command.actor,
                                source=ctx.command.source,
                                expected_revision=ctx.command.expected_revision,
                                idempotency_key=f"{ctx.command.idempotency_key}#{name}",
                                params=resolved, mode=ctx.command.mode,
                                cancellation_token=ctx.command.cancellation_token)
                facade._validate(child, LifecycleTrace())
                sub = HandlerContext(command=child, revision=ctx.revision, regions=ctx.regions,
                                     policy=ctx.policy, document=ctx.document, dry_run=ctx.dry_run, in_batch=True)
                staged = getattr(ctx.precomputed, "take", None)  # worker-computed steps (offload)
                if staged is not None and not joined:  # a worker knows this step's own picks only
                    sub.precomputed = staged(name, ctx.document)
                if deferrable:
                    if already is None:
                        from ..cad.handlers import invalid_names  # noqa: PLC0415
                        already = invalid_names(ctx.document, ctx)
                    sub.deferred = pending
                    waiting.append(name)
                linked_edit.run(sub, facade._handlers[operation])  # BUG-4747: as a single command runs it
                ctx.made_by = {**(ctx.made_by or {}),
                               **{ref.identifier: sub.command for ref in sub.created if ref.kind == "object"}}
                refusal = params_contract.unchanged(operation, resolved, sub.created, ctx.document)
                if refusal:
                    raise HandlerError(refusal)
            except Exception as exc:
                _blame(exc, [name], f"at step {name!r} ({operation})")
                outcome.update(status="failed", error=str(exc), seconds=round(perf_counter() - started, 6))
                ctx.artifacts.append(OperationArtifact(kind="batch", payload=_summary(outcomes, counters)))
                raise
            outcome.update(status="done", deferred=deferrable,
                           created=[e.identifier for e in sub.created],
                           modified=[e.identifier for e in sub.modified],
                           deleted=[e.identifier for e in sub.deleted],
                           seconds=round(perf_counter() - started, 6))
            outputs[name] = list(sub.created)
            _merge(ctx, sub)
            for key, seconds in sub.timings.items():
                ctx.add_time(key, seconds)
        if not facade._cancelled(ctx.command):  # a cancelled batch is rolled back unbuilt
            _flush_step(ctx, pending, waiting, already, counters, outcomes)
        ctx.artifacts.append(OperationArtifact(kind="batch", payload=_summary(outcomes, counters)))

    return batch


def _literal_edits(steps, folded):
    """(id, operation, params) of the edits that directly follow, up to a step of another kind or one that reads an
    earlier step's result."""
    from ..cad.linked_edit import is_edit  # noqa: PLC0415 - Contract 7

    found = []
    for step in steps:
        params = step.get("params", {})
        if not is_edit(step["operation"]) or _references(params, []):
            break
        if step["id"] not in folded:
            found.append((step["id"], step["operation"], params))
    return found


def _merge(ctx, sub):
    """Fold a child's effects into the batch's, as one command would report them.

    An object an earlier step created stays "created" when a later step edits
    it, and disappears from the receipt when a later step deletes it.
    """
    for ref in sub.created:
        if ref not in ctx.created:
            ctx.created.append(ref)
    for ref in sub.modified:
        if ref not in ctx.created and ref not in ctx.modified:
            ctx.modified.append(ref)
    for ref in sub.deleted:
        if ref in ctx.created:
            ctx.created.remove(ref)
            continue
        if ref in ctx.modified:
            ctx.modified.remove(ref)
        if ref not in ctx.deleted:
            ctx.deleted.append(ref)
    ctx.impacts.extend(item for item in sub.impacts if item not in ctx.impacts)
    ctx.artifacts.extend(sub.artifacts)
    ctx.warnings.extend(item for item in sub.warnings if item not in ctx.warnings)
    ctx.lineage.update(sub.lineage)
    # BUG-4822: a gap given to a step is tolerance the result may carry, as it is for the step alone
    ctx.given_tolerance_mm = max(float(getattr(ctx, "given_tolerance_mm", 0.0) or 0.0),
                                 float(getattr(sub, "given_tolerance_mm", 0.0) or 0.0),
                                 given_tolerance(sub.command.params))


def _flush_step(ctx, pending, waiting, already, counters, outcomes):
    """`_flush`, marking the deferred steps failed if their rebuild fails."""
    blamed = set(waiting)
    try:
        _flush(ctx, pending, waiting, already, counters)
    except Exception as exc:
        for outcome in outcomes:
            if outcome["step"] in blamed:
                outcome.update(status="failed", error=str(exc))
        ctx.artifacts.append(OperationArtifact(kind="batch", payload=_summary(outcomes, counters)))
        raise


def _summary(outcomes, counters) -> dict:
    return {"steps": outcomes, "barriers": counters["barriers"],
            "deferred_edits": counters["deferred_edits"]}
