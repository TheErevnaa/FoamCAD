# SPDX-License-Identifier: LGPL-2.1-or-later
"""`model_rebuild` (PLAN-022 R3): set parameters, rebuild, check and export in one call.

A fit loop changes a few parameters, rebuilds, checks validity and exports, many times per model. This runs that
cycle through the Facade in one call on the open document: PARAM.REGENERATE (one transaction; values that did not
change are not written, so only the features that depend on a changed parameter recompute), a per-object check of
the result bodies, and DOC.EXPORT.STL / DOC.EXPORT.STEP. No checkpoint is written unless asked.

What recomputed is measured, not assumed: a document observer records every object the recompute signals
(`slotRecomputedObject`), and the recompute time runs from the last property write before a recompute to the end of
that recompute (`slotRecomputedDocument`).

Batch form (`variants`): each variant is the start values overlaid with the call's `values` and then the variant's
own, so variants do not depend on their order. A variant that fails is rolled back by the Facade (its command is one
transaction) and the batch goes on. At the end the document is left at variant `leave_at`, or rebuilt at the start
values (through PARAM.REGENERATE, so this is a new revision with the start geometry).
"""
from __future__ import annotations

import os
import time
import uuid

from .errors import CadApiError, ErrorCode

#: Canonical unit per parameter dimension: a plain number in `values` is read in it.
UNITS = {"length": "mm", "angle": "deg", "area": "mm^2", "volume": "mm^3"}

#: export format -> ((operation, extension), ...)
FORMATS = {"stl": (("DOC.EXPORT.STL", ".stl"),), "step": (("DOC.EXPORT.STEP", ".step"),),
           "both": (("DOC.EXPORT.STL", ".stl"), ("DOC.EXPORT.STEP", ".step"))}


def _observer_api():
    """(add, remove) for document observers; None outside FoamCAD (plain CPython unit tests)."""
    from .workflow import document_observers  # noqa: PLC0415 - the kernel import stays in the adapter file

    return document_observers()


class RecomputeWatch:
    """Records, for one document, the objects its recomputes signal, the ones left in error, and the seconds those
    recomputes take. A rolled-back command's own restoring recompute is recorded too: it ran."""

    def __init__(self, document):
        self.document = getattr(document, "Name", None)
        self.names: list[str] = []
        self.failed: list[str] = []
        self.seconds = 0.0
        self._last_write = None
        self._started = None
        self._api = None

    def __enter__(self):
        self._api = _observer_api() if self.document is not None else None
        if self._api is not None:
            self._api[0](self)
        return self

    def __exit__(self, *exc):
        if self._api is not None:
            self._api[1](self)
        return False

    def _mine(self, obj):
        return getattr(getattr(obj, "Document", None), "Name", None) == self.document

    def slotChangedObject(self, obj, prop):  # noqa: N802 - FoamCAD observer slot name
        if self._started is None and self._mine(obj):
            self._last_write = time.perf_counter()

    def slotRecomputedObject(self, obj):  # noqa: N802
        if not self._mine(obj):
            return
        if self._started is None:
            self._started = self._last_write or time.perf_counter()
        name = getattr(obj, "Name", "")
        if name not in self.names:
            self.names.append(name)
        state = getattr(obj, "State", None) or ()
        if ("Invalid" in state or "Error" in state) and name not in self.failed:
            self.failed.append(name)

    def slotRecomputedDocument(self, document):  # noqa: N802
        if getattr(document, "Name", None) != self.document:
            return
        start = self._started if self._started is not None else self._last_write
        if start is not None:
            self.seconds += time.perf_counter() - start
        self._started = self._last_write = None
        # A feature whose execute fails is not signalled (the recompute skips it and its dependents), so what is in
        # error is read here, before a rollback can restore it.
        for obj in getattr(document, "Objects", ()):
            state = getattr(obj, "State", None) or ()
            if ("Invalid" in state or "Error" in state) and obj.Name not in self.failed:
                self.failed.append(obj.Name)


def _execute(facade, command_id, params):
    from ..facade import Actor, Command, Source  # noqa: PLC0415

    return facade.execute(Command(command_id=command_id, actor=Actor.AGENT, source=Source.API,
                                  expected_revision=facade.head, idempotency_key=f"rebuild-{uuid.uuid4()}",
                                  params=params))


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _check_values(values, rows, where):
    if values is None:
        return {}
    if not isinstance(values, dict):
        raise CadApiError(ErrorCode.INVALID_INPUT, f"{where} must be an object {{parameter: number}}")
    known = {}
    for row in rows.values():
        known[row["export_name"]] = row["export_name"]
        known.setdefault(row.get("display_name") or row["export_name"], row["export_name"])
    out = {}
    for name, value in values.items():
        if name not in known:
            raise CadApiError(ErrorCode.INVALID_INPUT, f"{where}: no parameter {name!r}; known: {sorted(rows)}",
                              details={"parameter": name, "known": sorted(rows)})
        if not (_number(value) or isinstance(value, str)):
            raise CadApiError(ErrorCode.INVALID_INPUT, f"{where}.{name} must be a number "
                              f"(in {UNITS.get(rows[known[name]].get('dimension'), 'the parameter unit')})")
        out[known[name]] = value
    return out


def _quantities(point, rows):
    """Plain numbers -> Quantity in the parameter's canonical unit (mm, deg, mm^2, mm^3); others as given."""
    from ..facade import Quantity  # noqa: PLC0415

    out = {}
    for name, value in point.items():
        unit = UNITS.get(rows[name].get("dimension") or "")
        out[name] = Quantity(float(value), unit) if unit and _number(value) else value
    return out


def _built_value(row):
    """The value the model is built with (a PARAM.SET without rebuild leaves `value` ahead of it)."""
    return row["model_value"] if row.get("regenerate_pending") and "model_value" in row else row.get("value")


def _check_export(export):
    if export is None:
        return None
    if not isinstance(export, dict) or set(export) - {"format", "path", "objects"}:
        raise CadApiError(ErrorCode.INVALID_INPUT, "export must be {format: stl|step|both, path, objects?}")
    if export.get("format", "stl") not in FORMATS:
        raise CadApiError(ErrorCode.INVALID_INPUT, "export.format must be stl, step or both")
    path = export.get("path")
    if not isinstance(path, str) or not os.path.isabs(path):
        raise CadApiError(ErrorCode.INVALID_INPUT, "export.path must be an absolute file path")
    objects = export.get("objects")
    if objects is not None and (not isinstance(objects, list) or not all(isinstance(o, str) for o in objects)):
        raise CadApiError(ErrorCode.INVALID_INPUT, "export.objects must be a list of object names")
    return {"format": export.get("format", "stl"), "path": path, "objects": objects or None}


def _result_objects(document, names):
    """The bodies a build is judged by: `names`, else every top-level shape (what DOC.EXPORT.* writes by default)."""
    if names:
        return [document.getObject(name) or name for name in names]
    from ..publish.handlers import _is_datum, _shared_topology  # noqa: PLC0415 - the export's own rule

    def has_faces(obj):
        shape = getattr(obj, "Shape", None)
        try:
            return (shape is not None and not shape.isNull() and bool(shape.Faces)
                    and _shared_topology(obj) is None and not _is_datum(obj))
        except Exception:  # noqa: BLE001 - an object that cannot be read is not a result body
            return False

    return [obj for obj in document.Objects
            if has_faces(obj) and not any(has_faces(parent) for parent in getattr(obj, "InList", ()))]


def _object_entry(obj, loft_faults=None):
    if isinstance(obj, str):
        return {"name": obj, "valid": False, "closed": False, "volume": 0.0, "bbox": None, "error": "no such object"}
    from . import inspection  # noqa: PLC0415
    from ..cad.tolerance_health import valid_in_own_frame  # noqa: PLC0415

    entry = {"name": obj.Name, "label": getattr(obj, "Label", obj.Name)}
    shape = getattr(obj, "Shape", None)
    state = [s for s in (getattr(obj, "State", None) or ()) if s in ("Invalid", "Error")]
    if shape is None or shape.isNull():
        return {**entry, "valid": False, "closed": False, "volume": 0.0, "bbox": None, "error": "no shape"}
    volume, approximate = inspection._volume_of(shape)  # noqa: SLF001 - the inspect tool's own volume read
    entry.update(valid=bool(valid_in_own_frame(shape)) and not state, closed=bool(shape.isClosed()),
                 solids=len(shape.Solids), volume=volume, bbox=inspection._bbox(shape))  # noqa: SLF001
    if approximate:
        entry["volume_approximate"] = True
    if state:
        entry["state"] = state
    # BUG-2722: a body that is, or is built on, a loft OCC built wrong from its sections is not a valid result
    inspection.mark_loft_fault(entry, obj, loft_faults or {})
    if "loft_fault" in entry:
        entry["error"] = f"loft {entry['loft_fault']['loft']}: {entry['loft_fault']['message']}"
    return entry


def _failed_features(document, watch, warnings, rolled_back):
    """Features left in error, measured: what is in error now, what the regenerate named BLOCKING (a downstream
    feature it could not rebuild) and, for a build the Facade rolled back, what its recompute left in error before
    the rollback restored it. A build that landed is judged by its final state only (a dress-up whose edges were
    re-attached passes through an error on the way)."""
    names = list(watch.failed) if rolled_back else []
    from_history = {}
    recomputed = set(watch.names)
    for obj in getattr(document, "Objects", ()):
        state = [s for s in (getattr(obj, "State", None) or ()) if s in ("Invalid", "Error")]
        kind = ""
        if obj.Name in recomputed:  # the history read is per feature; only what this rebuild ran can have changed
            try:
                from ..cad import history  # noqa: PLC0415

                kind = history.state_of(obj).get("kind", "ok")
            except Exception:  # noqa: BLE001 - a feature the history cannot classify is judged by its State alone
                pass
        if state or kind == "error":
            from_history[obj.Name] = state or [kind]
            if obj.Name not in names:
                names.append(obj.Name)
    for text in warnings:
        if text.startswith("BLOCKING: "):
            name = text.removeprefix("BLOCKING: ").split(" ")[0]
            if document.getObject(name) is not None and name not in names:
                names.append(name)
    out = []
    for name in names:
        obj = document.getObject(name)
        row = {"name": name, "label": getattr(obj, "Label", name) if obj is not None else name}
        if name in from_history:
            row["state"] = from_history[name]
        try:
            status = obj.getStatusString() if obj is not None else ""
        except Exception:  # noqa: BLE001
            status = ""
        if status and status != "Valid":
            row["message"] = status
        out.append(row)
    return out


def _paths(export, index):
    stem, ext = os.path.splitext(export["path"])
    if ext.lower() not in (".stl", ".step", ".stp"):
        stem = export["path"]
    suffix = "" if index is None else f"_v{index}"
    return [(op, stem + suffix + extension) for op, extension in FORMATS[export["format"]]]


def _named(facade, error, outcome, params):
    """PLAN-022 R4: the build's ``error`` with the structured block's fields added (agent/step_errors.py). The keys
    model_rebuild already had keep their values; ``domain_code`` is the block's ``code`` (PARAM_OUT_OF_RANGE ...)."""
    from .step_errors import error_block  # noqa: PLC0415

    try:
        artifacts = [{"kind": a.kind, "path": a.path, "payload": a.payload} for a in (outcome.artifacts or ())]
        block = error_block(step_id=error["operation"], step_index=None, command_id=error["operation"],
                            message=error["message"], error_code=str(getattr(outcome, "error_code", "") or ""),
                            artifacts=artifacts, params=params, facade=facade)
    except Exception:  # noqa: BLE001 - naming a failure never hides it
        return error
    return {**block, "domain_code": block["code"], "object": block["object"], **error}


def build(facade, point, rows, export=None, inspect=True, index=None):
    """One design point: regenerate, check, export. Returns the result block (never raises on a failed build)."""
    from ..facade import LifecycleState  # noqa: PLC0415

    document = facade.document
    timing = {"set_s": 0.0, "recompute_s": 0.0, "inspect_s": 0.0, "export_s": 0.0}
    block = {"values": dict(point)} if index is None else {"index": index, "values": dict(point)}
    watch = RecomputeWatch(document)
    started = time.perf_counter()
    unchanged = not point  # BUG-2902: no value to set is a check of the model as it is, not a new revision
    with watch:
        outcome = None if unchanged else _execute(facade, "PARAM.REGENERATE", {"values": _quantities(point, rows)})
    regenerate_s = time.perf_counter() - started
    timing["recompute_s"] = watch.seconds
    timing["set_s"] = max(0.0, regenerate_s - watch.seconds)
    committed = unchanged or outcome.status is LifecycleState.COMMITTED
    landed = not unchanged and outcome.new_revision is not None
    readable = landed or unchanged
    warnings = [] if unchanged else list(outcome.warnings)
    block.update(committed=landed, recomputed=list(watch.names))
    if unchanged:
        block["unchanged"] = True
    started = time.perf_counter()
    failed = _failed_features(document, watch, warnings, rolled_back=not readable)
    from . import inspection  # noqa: PLC0415

    loft_faults = inspection._loft_faults(document) if inspect and readable else {}  # noqa: SLF001 - BUG-2722
    per_object = [_object_entry(obj, loft_faults)
                  for obj in _result_objects(document, (export or {}).get("objects"))] \
        if inspect and readable else []
    timing["inspect_s"] = time.perf_counter() - started
    error = None
    if not committed:
        code = str(getattr(outcome, "error_code", "") or "") or (
            ErrorCode.INVALID_GEOMETRY.value if failed else ErrorCode.INTERNAL_FAILURE.value)
        error = {"code": code, "message": outcome.message or outcome.status.value, "retryable": False,
                 "operation": "PARAM.REGENERATE"}
        if failed:
            error["object"] = failed[0]["name"]
        error = _named(facade, error, outcome, {"values": dict(point)})
    export_paths = {}
    if export is not None and readable:
        started = time.perf_counter()
        for op, path in _paths(export, index):
            params = {"path": path, "overwrite": True}
            if export.get("objects"):
                params["objects"] = list(export["objects"])
            result = _execute(facade, op, params)
            if result.status is LifecycleState.COMMITTED:
                export_paths[op.rsplit(".", 1)[1].lower()] = path
            elif error is None:
                error = {"code": str(getattr(result, "error_code", "") or "") or ErrorCode.EXPORT_FAILURE.value,
                         "message": result.message or result.status.value, "retryable": False, "operation": op}
                error = _named(facade, error, result, params)
        timing["export_s"] = time.perf_counter() - started
    valid = committed and not failed and all(o.get("valid") for o in per_object) and error is None
    block.update(revision=str(facade.head), valid=valid, per_object=per_object, failed_features=failed,
                 export_paths=export_paths, timing={k: round(v, 4) for k, v in timing.items()})
    block["timing"]["total_s"] = round(sum(timing.values()), 4)
    if warnings:
        block["warnings"] = warnings
    if error is not None:
        block["error"] = error
    return block


def model_rebuild(service, expected_revision, values=None, export=None, inspect=True, checkpoint=False,
                  variants=None, leave_at=None):
    """The `model_rebuild` MCP tool on `service`'s document (see the module docstring)."""
    facade = service.facade
    if facade.document is None:
        raise CadApiError(ErrorCode.UNSUPPORTED_OPERATION, "model_rebuild needs a CAD document (this server has none)")
    if str(expected_revision) != str(facade.head):
        raise CadApiError(ErrorCode.STALE_REVISION,
                          f"expected_revision {expected_revision} is not the document head {facade.head}; "
                          "read the current revision (workflow_state) and retry",
                          details={"expected_revision": str(expected_revision), "revision": str(facade.head)})
    rows = {row["export_name"]: row for row in facade.parameters()}
    base = _check_values(values, rows, "values")
    export = _check_export(export)
    if variants is not None:
        if not isinstance(variants, list) or not variants or not all(
                isinstance(v, dict) and set(v) <= {"values"} for v in variants):
            raise CadApiError(ErrorCode.INVALID_INPUT, "variants must be a non-empty list of {values: {...}}")
        overlays = [_check_values(v.get("values", {}), rows, f"variants[{i}].values") for i, v in enumerate(variants)]
    if leave_at is not None and (variants is None or not isinstance(leave_at, int) or isinstance(leave_at, bool)
                                 or not 0 <= leave_at < len(variants)):
        raise CadApiError(ErrorCode.INVALID_INPUT, "leave_at must index variants (0-based)")
    started = time.perf_counter()
    if variants is None:
        result = build(facade, base, rows, export, inspect)
        result["timing"]["total_s"] = round(time.perf_counter() - started, 4)
    else:
        start_revision = str(facade.head)
        keys = set(base).union(*overlays)
        start = {name: _built_value(rows[name]) for name in keys}
        points = [{**start, **base, **overlay} for overlay in overlays]
        blocks, current = [], dict(start)
        for index, point in enumerate(points):
            block = build(facade, point, rows, export, inspect, index)
            if block["committed"]:
                current = dict(point)
            blocks.append(block)
        restore_s = time.perf_counter()
        left_at = leave_at if leave_at is not None and blocks[leave_at]["committed"] else "start"
        target = points[leave_at] if left_at != "start" else start
        result = {"start_revision": start_revision, "variants": blocks, "left_at": left_at}
        if leave_at is not None and left_at == "start":
            result["warnings"] = [f"variant {leave_at} did not build, so the document was restored to the start"]
        if target != current:
            restore = build(facade, target, rows, None, inspect)
            result["restore"] = {k: restore[k] for k in ("committed", "recomputed", "valid", "failed_features",
                                                         "timing", "error") if k in restore}
        state = blocks[left_at] if left_at != "start" else None
        result.update(revision=str(facade.head),
                      valid=all(b["valid"] for b in blocks),
                      timing={"total_s": round(time.perf_counter() - started, 4),
                              "restore_s": round(time.perf_counter() - restore_s, 4)})
        if state is not None:
            result["left_at_valid"] = state["valid"]
    if checkpoint:
        try:
            result["checkpoint"] = service.located(service.checkpoint(f"model_rebuild {facade.head}"))
        except (ValueError, OSError) as exc:
            result["checkpoint_error"] = str(exc)
    return result
