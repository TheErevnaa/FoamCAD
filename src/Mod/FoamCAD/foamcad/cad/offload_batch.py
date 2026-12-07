# SPDX-License-Identifier: LGPL-2.1-or-later
"""Staged CAD.BATCH: which children of a batch can be computed by workers before the batch commits.

A batch stays atomic -- one revision, one receipt, one undo step, whole-batch rollback. Its expensive
Boolean children, when they read only objects that exist now and that no earlier step can change, are
computed concurrently by workers first; the batch then runs once on the owner thread and each such
child installs its worker's shape instead of computing (`Facade.execute_precomputed` with a map of
step id -> `StagedResult`). A child whose result is missing, unusable, or no longer valid for the
operands as the batch reaches that step simply runs in-process: staging is an optimisation, never a
different result.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass

from . import offload_tasks as tasks
from .offload_tasks import OffloadRefused


@dataclass
class StagedChild:
    step_id: str
    command: object  # the child as a standalone Command (for describe / the worker)
    task: object


def _strings(value, found):
    if isinstance(value, str):
        found.add(value)
    elif isinstance(value, dict):
        for item in value.values():
            _strings(item, found)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _strings(item, found)
    return found


def _dynamic(value) -> bool:
    """Does the value name something only a running step can resolve (an OutputRef or a FaceQuery)?"""
    kind = type(value).__name__
    if kind in ("OutputRef", "FaceQuery"):
        return True
    if isinstance(value, dict):
        return any(_dynamic(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return any(_dynamic(item) for item in value)
    return False


def plan_batch(document, command, facade=None) -> list:
    """The batch's children that can be computed ahead of it, in step order. Raises `OffloadRefused`
    when the batch is malformed (the stock handler then reports it properly) or has none."""
    if facade is not None:
        from ..facade import batch as batch_module  # noqa: PLC0415
        try:
            steps = batch_module.check_steps(facade, command)
        except ValueError as exc:
            raise OffloadRefused(f"batch not offloadable: {exc}") from exc
    else:
        steps = command.params.get("steps")
        if not isinstance(steps, (list, tuple)):
            raise OffloadRefused("a batch needs steps")
    touched: set = set()  # names an earlier step may create, change or delete
    barrier = False       # after a step that resolves names dynamically, nothing is independent
    staged: list = []
    for step in steps:
        operation, name = step.get("operation"), step.get("id")
        params = step.get("params") or {}
        dynamic = _dynamic(params)
        mentioned = _strings(params, set())
        if operation in tasks.OFFLOAD_COMMANDS and operation not in ("CAD.FILLET", "DIRECT.PULL.PLANAR") and not dynamic and not barrier:
            child = dataclasses.replace(command, command_id=operation, params=params,
                                        idempotency_key=f"{command.idempotency_key}#{name}")
            try:
                task = tasks.describe(document, child)
            except OffloadRefused:
                task = None
            if task is not None and not ({task.base, *task.tools} & touched):
                staged.append(StagedChild(str(name), child, task))
                touched.add(str(params.get("name") or ""))  # its output; its operands are only read
                continue
        barrier = barrier or dynamic
        touched |= mentioned
    if not staged:
        raise OffloadRefused("no step of this batch can be computed ahead of it")
    return staged


class StagedSet(dict):
    """step id -> `PrecomputedResult`, with the operand signature each was computed on."""

    def __init__(self):
        super().__init__()
        self.inputs: dict = {}

    def take(self, step_id, document):
        """The step's result if its operands are still exactly as the worker computed them, else None
        (an earlier step of the batch changed one, or the result is missing)."""
        pre = self.get(step_id)
        if pre is None:
            return None
        names = [pre.task.base, *pre.task.tools]
        try:
            return pre if tasks.operand_signature(document, names) == self.inputs.get(step_id) else None
        except ReferenceError:
            return None
