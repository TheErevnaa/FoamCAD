# SPDX-License-Identifier: LGPL-2.1-or-later
"""Live parameter edits: a slider drag as ONE undo step (PLAN-028 B2).

    PARAM.EDIT.BEGIN     open an edit over some parameters; returns a token
    PARAM.REGENERATE     with ``coalesce=<token>``: one tick of that edit
    PARAM.EDIT.COMMIT    keep what the edit did, as one undo step
    PARAM.EDIT.CANCEL    put the values at BEGIN back, and the model with them

Every tick is an ordinary PARAM.REGENERATE (validated, applied, recomputed, reconciled, journalled), but the
document transaction is the Facade's undo group (`Facade.begin_undo_group`), opened at BEGIN and closed at COMMIT
(kept) or CANCEL (aborted), so a drag of fifty ticks is one Ctrl+Z. A tick rebuilds only what the moved parameter
drives: its bindings and those of the formulas that read it (`ParameterRegistry.dependents_of`), through
`_regenerate_point`'s `only` scope.

A refused tick (a value out of range, a rebuild that fails) must not end the drag. The range and type checks run
before anything is written, so those refusals cost nothing. A rebuild that fails is rolled back by the Facade,
which aborts the whole group -- the document goes back to BEGIN, the parameter table to the last good tick -- so
the group is opened again and the last good values are rebuilt in it: the model is at the last good value, the
reply says why the asked one was refused, and the drag goes on.

The session lives on the Facade (one per document; two at once are refused). Handlers never see it: the three
operations are registered so validation, the catalogue and MCP know them, and run here at the facade level, like
Undo and Save (`facade.history`).
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field, replace

from ..facade.envelope import Actor, Command, ExecutionMode, OperationArtifact, Source

BEGIN, COMMIT, CANCEL = "PARAM.EDIT.BEGIN", "PARAM.EDIT.COMMIT", "PARAM.EDIT.CANCEL"
EDIT_OPS = frozenset({BEGIN, COMMIT, CANCEL})

#: Canonical unit per dimension, as the registry stores values (a rebuilt value is sent as a Quantity of it).
_UNITS = {"length": "mm", "angle": "deg", "area": "mm^2", "volume": "mm^3"}

_SESSION = "_foamcad_param_edit"


@dataclass
class EditSession:
    token: str
    parameters: tuple  # export names the edit may move
    label: str
    begin_values: dict  # every parameter's value at BEGIN
    begin_built: dict   # what the model was built with at BEGIN (BUG-2478)
    last_good: dict     # every parameter's value after the last tick that rebuilt
    grouped: bool       # False: the document cannot transact, so each tick is its own step
    ticks: int = 0
    refused: int = 0
    started: float = field(default_factory=time.monotonic)

    def summary(self) -> dict:
        return {"token": self.token, "parameters": list(self.parameters), "ticks": self.ticks,
                "refused": self.refused, "seconds": round(time.monotonic() - self.started, 3),
                "begin": {k: self.begin_values[k] for k in self.parameters},
                "last_good": {k: self.last_good[k] for k in self.parameters}}


def session(facade) -> EditSession | None:
    """The open edit of `facade`, or None."""
    return getattr(facade, _SESSION, None)


def handles(command) -> bool:
    """Whether `Facade.execute` hands `command` to `run`: the three edit ops, and a coalesced regenerate."""
    if command.mode is not ExecutionMode.EXECUTE:
        return False
    return command.command_id in EDIT_OPS or (command.command_id == "PARAM.REGENERATE"
                                               and bool((command.params or {}).get("coalesce")))


def _registry(facade):
    from .registry import registry_of  # noqa: PLC0415

    return registry_of(facade._regions)  # noqa: SLF001 - the facade-level boundary, as facade.history


def _add(result, kind: str, payload: dict, message: str = ""):
    return replace(result, artifacts=[*result.artifacts, OperationArtifact(kind=kind, payload=payload)],
                   message=message or result.message)


def run(facade, command, trace, plan):
    """Execute an edit op, or a coalesced PARAM.REGENERATE, after `Facade._validate` (see the module docstring)."""
    from ..facade import params as params_contract  # noqa: PLC0415

    open_edit = session(facade)
    refuse = lambda text: facade._fail(command, trace, f"{command.command_id}: {text}",  # noqa: E731, SLF001
                                       error_code=params_contract.INVALID_INPUT)
    if command.command_id == BEGIN:
        if open_edit is not None:
            return refuse(f"an edit of {', '.join(open_edit.parameters)} is open (token {open_edit.token!r}); "
                          f"PARAM.EDIT.COMMIT or PARAM.EDIT.CANCEL it first")
        if getattr(facade, "_group_open", False):
            return refuse("an undo group (a workflow run) is open; an edit cannot open inside it")
        result = facade._run(command, trace, plan)  # noqa: SLF001 - the handler checks the parameters
        if not result.succeeded:
            return result
        names = next(a.payload["parameters"] for a in result.artifacts if a.kind == "parameter_edit_request")
        registry = _registry(facade)
        label = str(command.params.get("label") or "Drag " + ", ".join(
            registry.find_by_export_name(n).display_name for n in names)).replace(".", " ")
        values = registry.values()
        grouped = bool(facade.begin_undo_group(label))
        edit = EditSession(token=uuid.uuid4().hex[:16], parameters=tuple(names), label=label,
                           begin_values=dict(values), begin_built=dict(registry.built), last_good=dict(values),
                           grouped=grouped)
        setattr(facade, _SESSION, edit)
        return _add(result, "parameter_edit", {**edit.summary(), "grouped": grouped},
                    f"edit open over {', '.join(names)} (token {edit.token})"
                    + ("" if grouped else "; this document does not do undo, so each tick is its own step"))

    token = str((command.params or {}).get("token" if command.command_id in (COMMIT, CANCEL) else "coalesce", ""))
    if open_edit is None or token != open_edit.token:
        return refuse(f"no open edit has the token {token!r}"
                      + (f" (the open one is {open_edit.token!r})" if open_edit is not None else
                         "; PARAM.EDIT.BEGIN opens one"))

    if command.command_id == COMMIT:
        result = facade._run(command, trace, plan)  # noqa: SLF001
        if open_edit.grouped:
            facade.end_undo_group(True)
        setattr(facade, _SESSION, None)
        return _add(result, "parameter_edit", {**open_edit.summary(), "committed": True},
                    f"edit committed: {open_edit.ticks} tick(s), {open_edit.refused} refused, one undo step")

    if command.command_id == CANCEL:
        result = facade._run(command, trace, plan)  # noqa: SLF001
        if open_edit.grouped:
            facade.end_undo_group(False)  # the document goes back to BEGIN, and leaves no undo step
        setattr(facade, _SESSION, None)
        registry = _registry(facade)
        for name, value in open_edit.begin_values.items():
            found = registry.find_by_export_name(name)
            if found is not None and found.value != value:
                found.value = value
        registry.built.clear()
        registry.built.update(open_edit.begin_built)
        from . import configs  # noqa: PLC0415

        configs.sync_active(registry)
        if not open_edit.grouped:
            restored = _rebuild(facade, command, open_edit, open_edit.begin_values, open_edit.last_good)
            if restored is not None and not restored.succeeded:
                return _add(result, "parameter_edit", {**open_edit.summary(), "cancelled": False},
                            f"edit cancelled but the model could not be rebuilt at the start values: "
                            f"{restored.message}")
        return _add(result, "parameter_edit", {**open_edit.summary(), "cancelled": True},
                    f"edit cancelled: back to {_text(open_edit, open_edit.begin_values)}")

    # -- a tick: PARAM.REGENERATE coalesce=token ------------------------------------------------------------
    point = (command.params or {}).get("values") or {}
    registry = _registry(facade)
    outside = []
    for name in point if isinstance(point, dict) else ():
        found = registry.find_by_export_name(str(name)) or next(
            (p for p in registry.parameters.values() if str(p.param_id) == str(name)
             or p.display_name == str(name)), None)
        if found is None or found.export_name not in open_edit.parameters:
            outside.append(str(name))
    if outside:
        return refuse(f"{', '.join(outside)} is not part of the edit (it moves {', '.join(open_edit.parameters)}); "
                      f"PARAM.EDIT.BEGIN names the parameters a drag moves")
    precheck = _precheck(registry, point)
    if precheck:
        open_edit.refused += 1
        result = refuse(precheck + f"; the model stays at {_text(open_edit, open_edit.last_good)}")
        return _add(result, "parameter_edit_refused", {"token": open_edit.token, "reason": precheck,
                                                        "last_good": _moved(open_edit, open_edit.last_good)})
    if open_edit.grouped and not getattr(facade, "_group_open", False):
        facade.begin_undo_group(open_edit.label)  # closed by something else: the rest of the drag is still one step
    started = time.perf_counter()
    result = facade._run(command, trace, plan)  # noqa: SLF001
    seconds = time.perf_counter() - started
    if result.succeeded or result.needs_review:
        open_edit.ticks += 1
        open_edit.last_good = registry.values()
        return _add(result, "parameter_edit_tick", {"token": open_edit.token, "tick": open_edit.ticks,
                                                     "seconds": round(seconds, 4),
                                                     "values": _moved(open_edit, open_edit.last_good)})
    # The Facade rolled the tick back, and with it the whole group: the document is at BEGIN, the parameter
    # table at the last good tick (its snapshot). Open the group again and rebuild the last good values in it.
    open_edit.refused += 1
    reason = result.message
    note = f" The model is back at the last good value: {_text(open_edit, open_edit.last_good)}."
    if open_edit.grouped:
        facade.begin_undo_group(open_edit.label)
        restored = _rebuild(facade, command, open_edit, open_edit.last_good, open_edit.begin_values)
        if restored is not None and not restored.succeeded and not restored.needs_review:
            note = (f" The last good value could not be rebuilt ({restored.message}); the model is at the values"
                    f" at the start of the edit: {_text(open_edit, open_edit.begin_values)}.")
            open_edit.last_good = dict(open_edit.begin_values)
    return _add(result, "parameter_edit_refused", {"token": open_edit.token, "reason": reason,
                                                    "last_good": _moved(open_edit, open_edit.last_good)},
                reason + note)


def _precheck(registry, point) -> str:
    """The refusals a tick can be given before anything is written: type, range, formula. "" when none."""
    from ..cad.units import Quantity, UnitError  # noqa: PLC0415
    from .handlers import _CONVERTERS  # noqa: PLC0415
    from .registry import ParameterError  # noqa: PLC0415

    if not isinstance(point, dict) or not point:
        return "values={export_name: value} with at least one value expected"
    for name, raw in point.items():
        parameter = registry.find_by_export_name(str(name)) or next(
            p for p in registry.parameters.values() if str(p.param_id) == str(name) or p.display_name == str(name))
        if parameter.is_driven:
            return f"{parameter.display_name!r} is driven by the formula {parameter.formula!r}"
        try:
            value = raw
            if isinstance(raw, Quantity):
                convert = _CONVERTERS.get(parameter.dimension or "")
                value = convert(raw) if convert is not None else raw
            parameter.check_range(parameter.coerce(value))
        except (ParameterError, UnitError) as exc:
            return str(exc)
    return ""


def _moved(edit: EditSession, values: dict) -> dict:
    return {k: values.get(k) for k in edit.parameters}


def _text(edit: EditSession, values: dict) -> str:
    return ", ".join(f"{k} = {values.get(k):g}" if isinstance(values.get(k), (int, float))
                     and not isinstance(values.get(k), bool) else f"{k} = {values.get(k)!r}"
                     for k in edit.parameters)


def _rebuild(facade, command, edit: EditSession, values: dict, model: dict):
    """Rebuild the edit's parameters at `values` (the document holds `model`), as an ordinary PARAM.REGENERATE in
    the current transaction. None when nothing differs."""
    from ..facade import Quantity  # noqa: PLC0415

    registry = _registry(facade)
    point = {}
    for name in edit.parameters:
        parameter = registry.find_by_export_name(name)
        if parameter is None or parameter.is_driven or values.get(name) == model.get(name):
            continue
        value = values[name]
        unit = _UNITS.get(parameter.dimension or "")
        point[name] = Quantity(float(value), unit) if unit and isinstance(value, (int, float)) else value
    if not point:
        return None
    return facade.execute(Command(command_id="PARAM.REGENERATE", actor=getattr(command, "actor", Actor.USER),
                                  source=getattr(command, "source", Source.API), expected_revision=facade.head,
                                  idempotency_key=f"param-edit-{edit.token}-{uuid.uuid4().hex}",
                                  params={"values": point}))


# --------------------------------------------------------------------------------------- the handlers


def edit_begin(ctx) -> None:
    """PARAM.EDIT.BEGIN's checks: every named parameter exists and is not driven by a formula."""
    from .handlers import ParameterBindingError, _parameter  # noqa: PLC0415

    raw = ctx.command.params.get("parameters")
    names = [raw] if isinstance(raw, str) else list(raw or ())
    if not names:
        raise ParameterBindingError("PARAM.EDIT.BEGIN: parameters=[...] names the parameters the edit moves")
    found = []
    for name in names:
        parameter = _parameter(ctx, name)
        if parameter.is_driven:
            raise ParameterBindingError(
                f"PARAM.EDIT.BEGIN: {parameter.display_name!r} is driven by the formula {parameter.formula!r}; "
                f"move the parameters it reads instead")
        if parameter.export_name not in found:
            found.append(parameter.export_name)
    ctx.artifacts.append(OperationArtifact(kind="parameter_edit_request", payload={"parameters": found}))


def edit_close(ctx) -> None:
    """PARAM.EDIT.COMMIT / CANCEL: the token was checked at the facade level; nothing else to check."""


HANDLERS = {BEGIN: edit_begin, COMMIT: edit_close, CANCEL: edit_close}
