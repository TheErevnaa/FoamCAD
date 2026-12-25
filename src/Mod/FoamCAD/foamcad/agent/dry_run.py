# SPDX-License-Identifier: LGPL-2.1-or-later
"""``workflow_run {dry_run: true, values?}`` (PLAN-022 R1): a recipe evaluated on a disposable copy.

The recipe runs through the same JobManager and Facade handlers as a real run, on the hidden clone
`facade.preview.isolated_facade` makes (the workflow_preview path): the document, its revision, its undo stack, its
recipes and checkpoints are untouched. The CAD.LOFT pre-checks (cad/loft_precheck.py) run in both, so a degenerate
loft is a failed step here exactly when it is a failed step in the real build.

``values`` ({parameter: value}) is applied after the recipe's steps, as one PARAM.REGENERATE on the copy (step id
``values``): the verdict is the recipe's model at those values, the same thing model_rebuild would build.

A step whose command could write outside the document (export, publish, checkpoints...) is not run on the copy: it
and every later step are ``skipped`` with ``not_evaluated: true``, and ``would_build`` is null (unknown).
"""

from __future__ import annotations

import time
import uuid

from .job import SKIPPED, JobManager, JobStep

#: PARAM.* commands that only change the document's own parameter table and model.
PARAM_COMMANDS = frozenset({
    "PARAM.REGISTER", "PARAM.REGISTER.BATCH", "PARAM.UNREGISTER", "PARAM.SET", "PARAM.REGENERATE", "PARAM.RENAME",
    "PARAM.REPLACE", "PARAM.BIND.PROPERTY", "PARAM.BIND.SKETCH", "PARAM.BIND.SPREADSHEET", "PARAM.BIND.DIRECT_EDIT",
    "PARAM.UNBIND",
    "PARAM.CONFIG.ADD", "PARAM.CONFIG.UPDATE", "PARAM.CONFIG.DELETE", "PARAM.CONFIG.ACTIVATE",
})

#: The id of the step that applies ``values``.
VALUES_STEP = "values"


def admitted() -> frozenset:
    from ..facade.preview import METRIC_COMMANDS  # noqa: PLC0415

    return METRIC_COMMANDS | PARAM_COMMANDS | {"CAD.BATCH"}


def _check_values(values) -> dict:
    from .codec import decode  # noqa: PLC0415

    if not isinstance(values, dict) or not values:
        raise ValueError("values must be a non-empty object {parameter: value}")
    for key, value in values.items():
        if not isinstance(key, str) or not key or value is None or isinstance(value, (bool, list)):
            raise ValueError(f"values: {key!r} must name a parameter and give it a value (a quantity for a "
                             f"dimensional parameter)")
    return {key: decode(value) for key, value in values.items()}


def _row(outcome) -> dict:
    row = {"step_id": outcome.step_id, "kind": outcome.command_id, "object": outcome.object,
           "status": "ok" if outcome.committed else (SKIPPED if outcome.status == SKIPPED else "failed"),
           "seconds": round(float(outcome.timing.get("seconds", 0.0)), 4)}
    if outcome.error is not None:
        row["error"] = outcome.error
    if outcome.status == SKIPPED:
        row["message"] = outcome.message
    return row


def _loft_sections(document, name):
    obj = document.getObject(name) if name else None
    if obj is None or obj.TypeId != "Part::Loft":
        return None, None
    return obj, list(obj.Sections)


def _deviation(document, row, params) -> dict | None:
    """The ``deviation`` block of a loft step: measured when it built, the section report when it did not."""
    from ..cad import loft_precheck  # noqa: PLC0415

    try:
        if row["status"] == "ok":
            obj, sections = _loft_sections(document, row["object"])
            if obj is not None and len(sections) >= 2:
                return loft_precheck.deviation(obj, sections)
            return None
        names = (row.get("error") or {}).get("inputs") or params.get("sections")  # the resolved section names
        if isinstance(names, (list, tuple)):
            objects = [document.getObject(str(n)) for n in names]
            if objects and None not in objects:
                return loft_precheck.section_report(objects, bool(params.get("closed", False)))
    except Exception as exc:  # noqa: BLE001 - a report that cannot be measured says so, it does not fail the run
        return {"max_mm": None, "max_rel": None, "per_span": [], "sections": [], "compatible": None,
                "unmeasured": f"{type(exc).__name__}: {exc}"}
    return None


def dry_run(service, name, recipe, expected_revision, values=None) -> dict:
    """The dry-run result of recipe `name` (see the module docstring)."""
    from ..facade.preview import isolated_facade  # noqa: PLC0415

    called = time.perf_counter()
    given = values
    values = _check_values(values) if values is not None else None
    steps = [JobStep.from_dict(row) for row in recipe["steps"]]
    allowed = admitted()
    blocked = next((i for i, s in enumerate(steps) if s.command_id not in allowed), None)
    run_steps = steps if blocked is None else steps[:blocked]
    revision = str(service.facade.head)
    rows, failed = [], None
    with isolated_facade(service.facade) as staged:
        result = None
        if run_steps:
            result = JobManager(staged).run(run_steps, job_id=f"dry-run-{uuid.uuid4()}",
                                            expected_revision=expected_revision)
            rows = [_row(o) for o in result.steps]
            failed = result.error
        if values is not None and failed is None and blocked is None:
            applied = JobManager(staged).run([JobStep("PARAM.REGENERATE", {"values": values}, step_id=VALUES_STEP)],
                                             job_id=f"dry-run-values-{uuid.uuid4()}")
            rows.append(_row(applied.steps[0]))
            failed = applied.error
        # Lofts are measured on the final copy, so with ``values`` they are measured at those values.
        for row, step in zip(rows, steps):
            if step.command_id == "CAD.LOFT":
                params = step.params if isinstance(step.params, dict) else {}
                block = _deviation(staged.document, row, params)
                if block is not None:
                    row["deviation"] = block
    if blocked is not None:
        for index in range(blocked, len(steps)):
            step = steps[index]
            rows.append({"step_id": step.step_id or str(index + 1), "kind": step.command_id, "object": None,
                         "status": SKIPPED, "seconds": 0.0, "not_evaluated": True,
                         "message": (f"not evaluated: {steps[blocked].command_id} writes outside the document or "
                                     f"changes its history, so a disposable copy cannot run it"
                                     if failed is None else f"not run: step {failed['step_id']} failed")})
    would_build = False if failed is not None else (None if blocked is not None else True)
    answer = {"dry_run": True, "name": name, "revision": revision, "parent_unchanged": True,
              "would_build": would_build, "steps": rows,
              "seconds": round(time.perf_counter() - called, 4)}
    if values is not None:
        answer["values"] = given
    if failed is not None:
        answer["error"] = failed
    if blocked is not None:
        answer["not_evaluated"] = list(dict.fromkeys(s.command_id for s in steps[blocked:]
                                                     if s.command_id not in allowed))
    return answer
