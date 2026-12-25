# SPDX-License-Identifier: LGPL-2.1-or-later
"""Master side: install a worker's finished command (PLAN-019 P3, design 4.4).

`adopt(facade, command, result, outcome, merge=...)` is `Facade.adopt_remote`. The worker ran the whole facade
lifecycle on a replica. What remains for the owner thread is bookkeeping, done through the same tail `_run` uses
(`Facade._finalize_commit`), so an inline and an offloaded commit cannot drift apart:

  1. open the command's transaction (one undo step, the usual undo label)
  2. `merge()`: apply the worker's change set into it (record=True)
  3. child revision: the master branches its own (its own revision id), takes the worker's row fields, applies the
     worker's inventory *delta* to the master's current head inventory
  4. region names: the worker's `head_state` for the child, only when the worker changed them
  5. `_finalize_commit`; then the master-only side effects in `POST_APPLY`
"""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

from ..facade.envelope import LifecycleState
from ..semantic.validate import Severity
from . import state_mirror


class StaleState(Exception):
    """The master's Python-side state moved in a way the worker's result cannot be merged with."""


#: Callables run once on the owner thread after a worker's result is applied: `fn(facade, child, result)`. They hold
#: the effects `_run` has that live outside the document (P0-NF found a few). Keep each cheap.
POST_APPLY: list = []


#: Exact types `rename_document` passes through untouched without the generic checks (BUG-2577: the generic walk took
#: ~2 s on the GUI thread for a 3 M-value worker result).
_SCALARS = frozenset((int, float, bool, type(None)))


def rename_document(value, old: str, new: str):
    """BUG-2216: a worker's messages, details and artifacts name its replica document ("snap_w0_0#Block.Face1");
    return `value` with that name replaced by the master document's, through dataclasses, containers and strings."""
    kind = type(value)
    if kind in _SCALARS:
        return value
    if kind is str:
        return value.replace(old, new)
    if kind is list:
        return [v if type(v) in _SCALARS else rename_document(v, old, new) for v in value]
    if kind is dict:
        return {k: v if type(v) in _SCALARS else rename_document(v, old, new) for k, v in value.items()}
    return _rename_other(value, old, new)


def _rename_other(value, old, new):
    """`rename_document` for everything but exact scalars, strings, lists and dicts (enums, subclasses, dataclasses)."""
    import dataclasses  # noqa: PLC0415
    import enum  # noqa: PLC0415

    if isinstance(value, enum.Enum):   # str-based enums (result.status) keep their type
        return value
    if isinstance(value, str):
        return value.replace(old, new)
    if isinstance(value, dict):
        return {k: rename_document(v, old, new) for k, v in value.items()}
    if isinstance(value, list):
        return [rename_document(v, old, new) for v in value]
    if isinstance(value, tuple):
        return tuple(rename_document(v, old, new) for v in value)
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        changes = {f.name: rename_document(getattr(value, f.name), old, new) for f in dataclasses.fields(value)}
        try:
            return dataclasses.replace(value, **changes)
        except TypeError:
            return value
    return value


def _remember_shapes(facade, child, result):
    from ..revision.model import remember_shapes  # noqa: PLC0415

    try:
        from ..cad.datum_analysis import watch_snapshot_close  # noqa: PLC0415
        watch_snapshot_close()
    except Exception:  # noqa: BLE001 - headless test doubles: closed stores are pruned on next use
        pass
    remember_shapes(child.rev_id, facade._document, [
        r.identifier for r in (*result.created, *result.modified)
        if r.kind == "object" and r.identifier in child.body_inventory])


POST_APPLY.append(_remember_shapes)

_COMMITTED = (LifecycleState.COMMITTED, LifecycleState.REQUIRES_REVIEW)


def _context(facade, command, child, result):
    from ..facade.dispatch import HandlerContext  # noqa: PLC0415

    ctx = HandlerContext(command=command, revision=child, regions=facade._regions, policy=facade._policy,
                         document=facade._document)
    ctx.created, ctx.modified, ctx.deleted = list(result.created), list(result.modified), list(result.deleted)
    ctx.impacts = list(result.semantic_impacts)
    ctx.timings = dict(result.timings)
    return ctx


def record_journal_only(facade, command, result, outcome, child=None):
    """The journal entry for an outcome that changed nothing in the document."""
    journal = outcome.get("journal", {})
    ctx = _context(facade, command, child, result) if child is not None else _context(facade, command, None, result)
    return facade._record(command, child, LifecycleState(journal.get("status", result.status.value)), ctx,
                          note=journal.get("note", ""), journal_key=bool(journal.get("key", True)))


def validated_names(doc, result) -> list:
    """BUG-4288 (worker side): the created or modified objects whose shape this commit validated (`isValid` passed
    in this process: `direct.stack.known_valid`, filled by the commit guard `cad.handlers._checked_valid` and the
    direct edits' own checks)."""
    from ..direct import stack  # noqa: PLC0415

    names = []
    for ref in (*result.created, *result.modified):
        obj = doc.getObject(ref.identifier) if ref.kind == "object" else None
        try:
            if obj is not None and ref.identifier not in names and stack.known_valid(obj.Shape):
                names.append(ref.identifier)
        except Exception:  # noqa: BLE001 - an object without a shape
            continue
    return names


def carry_validity(doc, names) -> None:
    """BUG-4288 (master side): the worker validated these objects' shapes before it committed; the change set gives
    the master exact copies (new TShapes), so they are recorded valid here too. Otherwise a result past
    `read_models.VALIDITY_ON_REQUEST_FACES` faces stayed unchecked (`is_valid_shape` None, `on_request`) in the
    inventory after a GUI commit, while the same commit run inline read valid."""
    from ..direct import stack  # noqa: PLC0415

    for name in names or ():
        obj = doc.getObject(name)
        try:
            if obj is not None:
                stack.mark_valid(obj.Shape)
        except Exception:  # noqa: BLE001 - an object without a shape
            continue


def hide_stand_ins(doc) -> None:
    """F-21-1: a stand-in made by a worker has no view there, so it is kept out of the model tree here."""
    from ..cad.bound_inputs import all_stand_ins  # noqa: PLC0415

    for obj in all_stand_ins(doc) if hasattr(doc, "findObjects") else ():
        view = getattr(obj, "ViewObject", None)
        if view is not None and view.ShowInTree:
            view.ShowInTree = False


class Cancelled(Exception):
    """BUG-2540: the command was cancelled while its worker result was being adopted; nothing was kept."""


def adopt(facade, command, result, outcome, *, merge=None, state_check=True):
    from ..revision.persistence import head_state, restore_head_state  # noqa: PLC0415

    child_info = outcome.get("child")
    if result.status not in _COMMITTED or child_info is None:
        if merge is not None and outcome.get("refresh"):
            # A no-revision refresh (DOC.RECOMPUTE): the rebuilt objects arrive with no transaction and no child.
            merge()
        if result.status in _COMMITTED and outcome.get("doc_props"):
            # BUG-2254 / 2D.4: a read-only success (CAD.ANALYZE.CONTINUITY stores its report as a hidden,
            # untransacted document property) has no change set and no child, but its property write is the result.
            from ..replica import header  # noqa: PLC0415

            header.adopt_changed(facade._document, outcome["doc_props"])
        entry = record_journal_only(facade, command, result, outcome)
        if facade._semantic_origin is None and outcome.get("semantic_origin") is not None:
            facade._semantic_origin = outcome["semantic_origin"]
        return replace(result, journal_entry=entry.entry_id, new_revision=None)

    regions_changed = child_info["regions"] != child_info["regions_before"]
    if state_check and regions_changed and head_state(facade._regions, facade.head) != child_info["regions_before"]:
        raise StaleState("the region names changed while the command ran")

    token = getattr(command, "cancellation_token", None)
    if token is not None and token.is_cancelled:   # BUG-2540: cancelled before its result was adopted
        raise Cancelled("cancelled before its result was adopted")
    facade._open_transaction(command)
    child = facade._graph.branch(actor=command.actor.value)
    writer = f"{command.actor.value}:{command.idempotency_key}"
    try:
        facade._graph.acquire(child.rev_id, writer)
        facade._carry_membership(child.parent, child.rev_id)
        if merge is not None:
            merge()
        if outcome.get("doc_props"):   # BUG-2254: document-level properties a change set does not carry
            from ..replica import header  # noqa: PLC0415

            header.adopt_changed(facade._document, outcome["doc_props"])
        if token is not None and token.is_cancelled:   # BUG-2540: the merge is undone by the except below
            raise Cancelled("cancelled while its result was adopted")
    except BaseException:
        facade._abort_transaction()
        try:
            facade._graph.release(child.rev_id, writer)
            facade._graph.discard(child.rev_id)
        except Exception:  # noqa: BLE001 - never mask the original failure
            pass
        raise
    carry_validity(facade._document, outcome.get("valid_shapes"))  # BUG-4288
    hide_stand_ins(facade._document)

    row = child_info["row"]
    child.parameter_values = dict(row.get("parameter_values", {}))
    child.measurements = dict(row.get("measurements", {}))
    child.operations = list(state_mirror.revision_from_row({**row, "body_inventory": {}}).operations)
    child.source_assets = list(state_mirror.revision_from_row({**row, "body_inventory": {}}).source_assets)
    child.validation_status = state_mirror.revision_from_row({**row, "body_inventory": {}}).validation_status
    child.externally_modified = bool(row.get("externally_modified"))
    child.developer_modified = bool(row.get("developer_modified"))
    child.body_inventory = state_mirror.apply_inventory_delta(child.body_inventory, child_info["inventory"])
    if regions_changed:
        restore_head_state(facade._regions, child_info["regions"], child.rev_id)
        # The worker's refs carry its replica's document name; rebind them onto the master (as Facade.__init__ does).
        facade._regions.bind_document(getattr(facade._document, "Name", "") or "")
    if facade._semantic_origin is None and outcome.get("semantic_origin") is not None:
        facade._semantic_origin = outcome["semantic_origin"]

    ctx = _context(facade, command, child, result)
    blocking = [f for f in result.findings if getattr(f, "severity", None) is Severity.BLOCKING]
    entry = facade._finalize_commit(command, child, writer, ctx, blocking, result.status)
    for hook in POST_APPLY:
        try:
            hook(facade, child, result)
        except Exception:  # noqa: BLE001 - a side effect outside the document never undoes a commit
            pass
    timings = dict(result.timings)
    timings.update({k: v for k, v in ctx.timings.items() if k not in timings})
    return replace(result, new_revision=child.rev_id, journal_entry=entry.entry_id, timings=timings)
