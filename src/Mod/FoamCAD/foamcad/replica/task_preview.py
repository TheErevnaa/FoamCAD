# SPDX-License-Identifier: LGPL-2.1-or-later
"""Replica side of the preview lane (PLAN-019 P5): the exact preview of a command, computed on a worker replica.

A `TaskRequest` with ``body["task"] == "preview"`` carries the encoded command and the state mirror, like any
scheduled command. The worker does not run `Facade.execute` on its replica. It runs
`foamcad.facade.preview.geometry_preview`, which copies the objects the edit touches into a hidden scratch
document (`isolated_facade`), executes the command there, and returns the `geometry-preview` artifacts. The replica
is only read, so it stays at ``base_seq``; there is no change set, no journal entry and no undo step. The answer is
a `TaskReport` whose ``report["outcome"]["scope"]`` is the object names the preview replaced (None: all).

`compute_scope` is the worker's own copy of `Gui/preview_jobs.preview_scope` (`foamcad/` never imports `Gui/`): the
named objects, the bodies near them, what depends on them, and their containers.
"""

from __future__ import annotations

import os
import sys
import time
import traceback
from dataclasses import replace

from ..facade.result_codec import decode_command, encode_result
from .messages import TaskReport, TaskRequest

TASK_KIND = "preview"

#: BUG-3762: a preview-lane task that only repairs the bodies it names (`tolerance_health.warm`) into the shared repair
#: cache, so the edit's commit does not pay a legacy body's cold repair. Never a facade operation.
WARM_COMMAND = "FOAMCAD.REPAIR.WARM"

#: Tools whose result depends on bodies their parameters do not name (same list as `Gui/preview_jobs`).
_WHOLE_DOCUMENT = ("CFD.", "PREP.", "CAD.ASSEMBLY.", "PARAM.")


def _foamapp():
    """The loaded FoamApp module. Not imported here: only the adapter packages may import it (layering rule 3.2);
    this runs only inside a worker process, where it is always loaded."""
    return sys.modules["FoamApp"]


def is_preview(msg) -> bool:
    return isinstance(msg, TaskRequest) and msg.body.get("task") == TASK_KIND


def _scope_names(document, command_id, params):
    """Named objects and the largest length in ``params``; None for the whole document."""
    if command_id.startswith(_WHOLE_DOCUMENT):
        return None
    names, lengths = set(), [1.0]

    def walk(value):
        if isinstance(value, dict):
            for key, item in value.items():
                if key == "through_all" and item:
                    raise LookupError(key)  # extends to the whole document's box
                walk(item)
        elif isinstance(value, (list, tuple, set)):
            for item in value:
                walk(item)
        elif isinstance(value, str):
            if document.getObject(value.split(".")[0]) is not None:
                names.add(value.split(".")[0])
            else:
                try:
                    lengths.append(abs(_foamapp().Units.Quantity(value).Value))
                except Exception:  # noqa: BLE001 - not a quantity
                    pass
        elif isinstance(value, (int, float)) and not isinstance(value, bool):
            lengths.append(abs(value))
        elif hasattr(value, "Value"):
            lengths.append(abs(float(value.Value)))

    try:
        walk(params)
    except LookupError:
        return None
    return (names, max(lengths)) if names else None


def _world_box(obj):
    shape = getattr(obj, "Shape", None)
    if shape is None or shape.isNull():
        return None
    box = shape.BoundBox
    local = getattr(obj, "Placement", None)
    placement = obj.getGlobalPlacement()
    if local is None or placement.isSame(local, 1e-9):
        return _foamapp().BoundBox(box)    # a copy: the caller enlarges the first box in place
    return box.transformed(placement.multiply(local.inverse()).toMatrix())


def compute_scope(document, command_id, params):
    """Object names the preview must copy, or None for the whole document."""
    found = _scope_names(document, command_id, params)
    if found is None:
        return None
    names, margin = found
    boxes: dict = {}

    def world_box(obj):
        if obj.Name not in boxes:
            boxes[obj.Name] = _world_box(obj)
        return boxes[obj.Name]

    reach = None
    for name in names:
        box = world_box(document.getObject(name))
        if box is not None:
            reach = box if reach is None else reach.united(box)
    if reach is not None:
        reach.enlarge(margin + 1e-3)
        for obj in document.Objects:
            box = world_box(obj) if obj.Name not in names else None
            if box is not None and box.isValid() and reach.intersect(box):
                names.add(obj.Name)
    scope = set()
    for name in names:
        obj = document.getObject(name)
        scope.add(obj.Name)
        scope.update(user.Name for user in obj.InListRecursive)
    for name in tuple(scope):
        parent = document.getObject(name).getParentGeoFeatureGroup()
        while parent is not None and parent.Name not in scope:
            scope.add(parent.Name)
            parent = parent.getParentGeoFeatureGroup()
    return scope


def _warm(doc, req: TaskRequest, command, timings, started) -> TaskReport:
    """BUG-3762: repair the named Part::Feature bodies of the replica into the shared cache; the replica is only read.
    Q-A8: ``limit`` (the document-open warm-up names every legacy body) stops after that many repairs, so the warm-up
    does not push repairs out of the cache (`tolerance_health.CACHE_KEEP`)."""
    from ..cad.tolerance_health import warm  # noqa: PLC0415
    from ..facade.envelope import CommandResult, LifecycleState  # noqa: PLC0415

    repaired = []
    limit = command.params.get("limit")
    for name in command.params.get("bodies", ()):
        if limit is not None and len(repaired) >= int(limit):
            break
        obj = doc.getObject(str(name))
        shape = getattr(obj, "Shape", None)
        if getattr(obj, "TypeId", "") != "Part::Feature" or shape is None or shape.isNull():
            continue
        t = time.perf_counter()
        if warm(shape):
            repaired.append(obj.Name)
        timings["warm_%s_s" % obj.Name] = time.perf_counter() - t
    timings["worker_s"] = time.perf_counter() - started
    result = CommandResult(status=LifecycleState.PLANNED, command_id=command.command_id,
                           message="repaired ahead: %s" % (", ".join(repaired) or "nothing"))
    return TaskReport.make(req.task_id, "done", base_seq=req.base_seq, committed=False,
                           report={"result": encode_result(result), "outcome": {"scope": None, "repaired": repaired},
                                   "timings": timings, "pid": os.getpid(), "to_seq": req.base_seq})


def handle_task(api, doc, req: TaskRequest, *, register=None) -> TaskReport:
    """Run one preview on `doc`, a replica that stands at `req.base_seq` (the caller checked). Read-only."""
    from ..facade.preview import geometry_preview  # noqa: PLC0415
    from ..sched import state_mirror  # noqa: PLC0415
    from ..sched.worker_facade import rebind_document  # noqa: PLC0415

    started = time.perf_counter()
    timings: dict = {}
    try:
        facade = state_mirror.build_facade(req.body["state"], doc, register=register)
        command = decode_command(req.body["command"], req.blobs)
        master_name = req.body.get("doc_name", "")
        if master_name and master_name != getattr(doc, "Name", master_name):
            command = replace(command, params=rebind_document(command.params, master_name, doc.Name))
        if command.command_id == WARM_COMMAND:
            return _warm(doc, req, command, timings, started)
        t = time.perf_counter()
        try:
            scope = compute_scope(doc, command.command_id, command.params)
        except Exception:  # noqa: BLE001 - a scope that cannot be computed is a full copy
            scope = None
        timings["scope_s"] = time.perf_counter() - t
        t = time.perf_counter()
        result = geometry_preview(facade, command, **({} if scope is None else {"scope": scope}))
        timings["preview_s"] = time.perf_counter() - t
        if api.seq(doc) != req.base_seq:          # the preview must leave the replica as it found it
            api.adopt_seq(doc, req.base_seq)
        timings["worker_s"] = time.perf_counter() - started
        return TaskReport.make(
            req.task_id, "done", base_seq=req.base_seq, committed=False,
            report={"result": encode_result(result), "outcome": {"scope": sorted(scope) if scope else None},
                    "timings": timings, "pid": os.getpid(), "to_seq": req.base_seq})
    except Exception as exc:  # noqa: BLE001 - reported as a failed preview; the replica was only read
        return TaskReport.make(req.task_id, "error", base_seq=req.base_seq,
                               report={"error": f"{type(exc).__name__}: {exc}",
                                       "trace": traceback.format_exc()[-4000:]})
