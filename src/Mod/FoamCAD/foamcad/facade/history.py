# SPDX-License-Identifier: LGPL-2.1-or-later
"""Document lifecycle and history operations (MCP plan P3, ADR-MCP-002).

DOC.HISTORY.UNDO / .REDO, DOC.SAVE, DOC.SAVE_AS and DOC.REVERT act on the
document and the revision graph themselves, so they cannot run the way an
edit does (a child revision inside a FoamCAD transaction): an undo inside a
transaction is not an undo. `Facade.execute` validates them like any op
(permission, parameters, expected revision) and then hands them to `run`.

ADR-MCP-002: undo and redo act on facade-journaled steps only. The Facade
records the undo label of every revision it committed with a FoamCAD undo
step (`Facade._undo_steps`). DOC.HISTORY.UNDO undoes the head only when the
head is such a revision *and* the document's newest undo step is its label;
it then moves the head back to the parent. Anything else on top -- a native
edit, a native Undo/Redo (both journaled as checkpoint-only revisions by the
history observer), a revert -- is refused, never guessed at. The one exception
(BUG-3256, `undo_target`): checkpoints that only changed objects the step under
them created are lost with that step anyway, so they do not hide it. A redo moves the
head forward again; a new commit drops the redo list.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import zipfile
from typing import Any
from xml.sax.saxutils import quoteattr

from ..support import file_stamps, open_files
from . import params as params_contract
from .envelope import CommandResult, EntityRef, ExecutionMode, LifecycleState, OperationArtifact

UNDO, REDO = "DOC.HISTORY.UNDO", "DOC.HISTORY.REDO"
SAVE, SAVE_AS, REVERT = "DOC.SAVE", "DOC.SAVE_AS", "DOC.REVERT"

#: Run by `run`, outside the transaction/child-revision path.
FACADE_LEVEL = frozenset({UNDO, REDO, SAVE, SAVE_AS, REVERT})

#: Not recorded as live-session recipe steps: replaying a save, revert or an
#: undo in a rebuilt document would repeat a side effect, not a modelling step
#: (an undone step simply starts a new recipe part, see SessionRecorder).
UNRECORDED = FACADE_LEVEL | {"DOC.RECOMPUTE"}


def _not_here(ctx: Any) -> None:
    raise RuntimeError(f"{ctx.command.command_id} runs at the facade level (foamcad.facade.history.run)")


#: Registered so validation and discovery see the ops; `run` executes them.
HANDLERS = dict.fromkeys(sorted(FACADE_LEVEL), _not_here)


class _Refused(Exception):
    def __init__(self, text: str, code: str = params_contract.UNSUPPORTED_OPERATION) -> None:
        super().__init__(text)
        self.code = code


def _names(document: Any, key: str) -> list[str]:
    try:
        return [str(n) for n in (getattr(document, key, None) or ())]
    except Exception:  # noqa: BLE001 - a console document without undo
        return []


def park_active_document(document: Any) -> "str | None":
    """Keep a transaction on `document` from leaving a step on the active document (BUG-1441, BUG-378).

    FoamCAD's `Document::_openTransaction` parks an empty "-> label" step, with the same transaction id, on the
    application's active document whenever *another* document opens a transaction, and it clears that
    document's redo list on the way. A facade edit on a document the user is not looking at (an MCP client, an
    offloaded result landing, a second window) therefore left a dead Undo and no Redo in the document the user
    was in -- and Edit > Undo there undid the other document's edit as a "grouped transaction".

    The placeholder is only made when the active document differs from the transaction's document and holds no
    transaction of its own. So for the duration of the command the application has no active document
    (`setActiveDocument("")` clears it without a signal: no GUI window switch, `FoamApp.ActiveDocument` and the
    GUI's active document keep their value). A command that really changes the active document too (a link)
    still gets its step there: that document opens its own transaction with the shared id on its first change.

    Returns the name to hand to `restore_active_document`, or None when nothing was parked.
    """
    import sys  # noqa: PLC0415

    app = sys.modules.get("FoamApp")
    getter, setter = getattr(app, "activeDocument", None), getattr(app, "setActiveDocument", None)
    if getter is None or setter is None:
        return None
    try:
        active = getter()
        name = getattr(active, "Name", None)
        if name is None or name == getattr(document, "Name", None):
            return None
        setter("")
        return str(name)
    except Exception:  # noqa: BLE001 - bookkeeping must never fail the command
        return None


def restore_active_document(name: "str | None") -> None:
    """Undo `park_active_document`. The document may have been closed meanwhile; then there is nothing to restore."""
    if not name:
        return
    import sys  # noqa: PLC0415

    setter = getattr(sys.modules.get("FoamApp"), "setActiveDocument", None)
    if setter is None:
        return
    try:
        setter(name)
    except Exception:  # noqa: BLE001
        pass


#: BUG-5057: tests of a transaction's name; one that answers True says its owner closes it by its id, which
#: `resume_transaction` cannot give back, so it is left open and joined. The GUI adds the property editor's.
HELD_BY_ID: list = []


def _held(app) -> bool:
    active = app.getActiveTransaction()
    return bool(active) and any(test(str(active[0])) for test in HELD_BY_ID)


def suspend_idle_transaction() -> "str | None":
    """Close the application's active transaction while no open document holds a change in it; return its name.

    BUG-4397/4398: a read must leave the undo state as it found it. An armed GUI tool (the sketcher's Dimension)
    keeps its transaction name active before its first change; a read opening its own name replaced it, and a solve
    writing under any active name opened a document transaction, which clears the redo list
    (`Document::_openTransaction`). With nothing recorded yet, closing the name loses nothing, and
    `resume_transaction` opens it again afterwards. Returns None (nothing done) when a document already holds a
    change: that transaction is someone's edit in progress and is left alone.
    """
    import sys  # noqa: PLC0415

    app = sys.modules.get("FoamApp")
    getter = getattr(app, "getActiveTransaction", None)
    if getter is None or not callable(getattr(app, "closeActiveTransaction", None)):
        return None
    try:
        active = getter()
        if not active or _held(app):
            return None
        documents = getattr(app, "listDocuments", lambda: {})() or {}
        if any(getattr(d, "HasPendingTransaction", True) for d in documents.values()):
            return None
        # Abort, not commit: nothing is recorded, so both close the same nothing, but a commit is ignored while a
        # GUI command's AutoTransaction guard is up (`Application::closeActiveTransaction`) and an abort is not.
        app.closeActiveTransaction(True)
        if getter():
            return None
        return str(active[0])
    except Exception:  # noqa: BLE001 - bookkeeping must never fail the command
        return None


def edit_in_progress() -> bool:
    """True while an open document holds a change in a transaction nobody has committed yet (a GUI tool's edit), or
    the active one is `HELD_BY_ID`.

    Any new transaction name commits it (`Application::setActiveTransaction`), so a read must not open one then."""
    import sys  # noqa: PLC0415

    app = sys.modules.get("FoamApp")
    try:
        documents = getattr(app, "listDocuments", lambda: {})() or {}
        return any(getattr(d, "HasPendingTransaction", False) for d in documents.values()) or _held(app)
    except Exception:  # noqa: BLE001 - bookkeeping must never fail the command
        return False


def resume_transaction(name: "str | None") -> None:
    """Undo `suspend_idle_transaction`: make *name* the active transaction again (a new id, the same name)."""
    if not name:
        return
    import sys  # noqa: PLC0415

    setter = getattr(sys.modules.get("FoamApp"), "setActiveTransaction", None)
    if setter is None:
        return
    try:
        setter(name)
    except Exception:  # noqa: BLE001
        pass


@contextlib.contextmanager
def outside_undo():
    """Run the body with no transaction active, so what it writes is not recorded (see `suspend_idle_transaction`)."""
    name = suspend_idle_transaction()
    try:
        yield
    finally:
        resume_transaction(name)


#: PLAN-019 P4 / BUG-2186: states an object was last seen consistent in, per document name then object name:
#: ``{name: [(shape, params, inputs), ...]}``, newest last. `shape` is the object's shape handle (None: no shape),
#: `params` a digest of its input properties, `inputs` the ``(name, shape)`` of every object it is built from. An
#: undo or redo restores properties and leaves the object Touched (TI-B-019); if what it now holds is exactly one of
#: these states, its shape is the one computed from them and recomputing would only rebuild it (51-64 s on the
#: pavilion). The entries pin shapes, so they are bounded per object (`_states_kept`) and dropped with the document.
_STATES: dict = {}
_STATES_PER_OBJECT = 4  # of a document that does not say how deep its undo goes
_STATES_NAMES = 4000
_STATES_DOCUMENTS = 8

#: Output properties and per-object state that do not feed the shape.
_SKIP_TYPES = frozenset({"Part::PropertyPartShape", "Part::PropertyShapeHistory", "Materials::PropertyMaterial"})
_SKIP_NAMES = frozenset({"Shape", "Proxy", "ShapeMaterial", "Label", "Label2", "Visibility",
                         # BUG-5189: caches the core writes when a shape or a group is read
                         "_ElementMapVersion", "_Part_ShapeCache"})
_ADDRESS = re.compile(r"0x[0-9a-fA-F]{6,}")


def _shape_of(obj: Any) -> Any:
    shape = getattr(obj, "Shape", None)
    try:
        # BUG-5189: a link or link array has no Shape of its own; each read builds a new one, which never compares
        # equal. What it shows follows from its properties and the shapes it links, which are compared too.
        if shape is not None and "Shape" not in getattr(obj, "PropertiesList", ("Shape",)):
            return None
        return None if shape is None or shape.isNull() else shape
    except Exception:  # noqa: BLE001
        return None


def _same_shape(a: Any, b: Any) -> bool:
    if a is None or b is None:
        return a is None and b is None
    try:
        return bool(a.isEqual(b))  # same TShape, location and orientation
    except Exception:  # noqa: BLE001
        return False


def _digest(value: Any) -> Any:
    """A comparable stand-in for a property value, or raise ValueError when none can be trusted."""
    if value is None or isinstance(value, (bool, int, float, str, bytes)):
        return value
    if isinstance(value, (list, tuple)):
        return tuple(_digest(item) for item in value)
    if isinstance(value, dict):
        return tuple(sorted((str(k), _digest(v)) for k, v in value.items()))
    name = getattr(value, "Name", None)
    if isinstance(name, str) and hasattr(value, "Document"):
        return ("object", name)  # a link: the target's own state is checked through `inputs`
    text = repr(value)
    if _ADDRESS.search(text):
        raise ValueError("no stable text")
    return (type(value).__name__, text)


def _state_in_properties(obj: Any) -> bool:
    """Whether `obj`'s shape follows from its properties and input shapes alone.

    True for a native feature, and for a Python feature whose proxy class says so (``STATE_IN_PROPERTIES``):
    BUG-3632, a redo on a 409-face import recomputed every Pull and Direct Edit node it restored (25-45 s each),
    because no Python feature could be purged. BUG-5189: FoamCAD's own features and Draft's all do; a sketch area,
    a pattern or an offset surface that was computed again gave every later feature of the redo a new input, and a
    Shell, Fillet or Merge made from the old one came back in error, empty or as another body.
    """
    proxy = getattr(obj, "Proxy", None)
    return (proxy is None or type(proxy).__module__.split(".")[0] in ("foamcad", "draftobjects")
            or bool(getattr(type(proxy), "STATE_IN_PROPERTIES", False)))


def _params(obj: Any) -> Any:
    """Digest of the properties that feed `obj`'s shape; None when they cannot be read reliably."""
    try:
        if not _state_in_properties(obj):
            return None  # a Python feature's state is not in its properties
        # BUG-5090: a feature in error keeps its last good shape; without its error it is not the same state
        rows = [("Invalid", "Invalid" in obj.State)]
        for name in obj.PropertiesList:
            if name in _SKIP_NAMES or name.startswith("FoamCAD"):
                continue
            try:
                if obj.getTypeIdOfProperty(name) in _SKIP_TYPES:
                    continue
            except Exception:  # noqa: BLE001 - a stand-in object has no property types
                pass
            rows.append((name, _digest(getattr(obj, name))))
        return tuple(rows)
    except Exception:  # noqa: BLE001 - not readable: the object is never purged
        return None


def _reads(obj: Any) -> list:
    """The objects `obj` is built from: its OutList, and what its proxy class says it reads through a hidden link
    (``HIDDEN_INPUTS``, property names; the core leaves those links out of OutList, BUG-5090)."""
    hidden = getattr(type(getattr(obj, "Proxy", None)), "HIDDEN_INPUTS", ())
    return [*getattr(obj, "OutList", ()), *(o for o in (getattr(obj, name, None) for name in hidden) if o is not None)]


def _inputs(obj: Any) -> tuple:
    return tuple((str(o.Name), _shape_of(o)) for o in _reads(obj))


def _touched(obj: Any) -> bool:
    return "Touched" in obj.State


def _states_kept(document: Any) -> int:
    """States kept per object: one more than the undo steps, so every step still finds the state it goes back to
    (BUG-5090: from the fifth undo in a row on, everything was computed again). The undo stack holds those shapes."""
    depth = getattr(document, "MaxUndoStackSize", None)
    return int(depth) + 1 if depth else _STATES_PER_OBJECT


def _name(document: Any) -> str:
    return str(getattr(document, "Name", "") or id(document))


def forget_states(document: Any) -> None:
    """Drop what `record_consistent_state` kept for a closed document."""
    _STATES.pop(_name(document), None)


def record_consistent_state(document: Any, names: Any = None) -> int:
    """Remember every up-to-date object's state at a commit boundary; the number of new entries.

    `names`: only these objects (BUG-4555: one idle slice of a bulk commit); missing ones are skipped.

    Cheap when nothing changed: an object whose newest entry has the same shape and the same input shapes is
    skipped without reading its properties (a shape that is the same TShape was computed from the same properties).
    """
    held = _STATES.pop(_name(document), None)
    held = {} if held is None else held
    kept = _states_kept(document)
    added = 0
    try:
        objects = list(document.Objects) if names is None else [
            o for o in (document.getObject(n) for n in names) if o is not None]
        for obj in objects:
            if _touched(obj) or any(_touched(o) for o in _reads(obj)):
                continue
            shape, inputs = _shape_of(obj), _inputs(obj)
            rows = held.get(obj.Name)
            if rows and _same_shape(rows[-1][0], shape) and _same_inputs(rows[-1][2], inputs):
                continue
            params = _params(obj)
            if params is None:
                continue
            if rows is None:
                rows = held[obj.Name] = []
            if any(_same_shape(r[0], shape) and r[1] == params and _same_inputs(r[2], inputs) for r in rows):
                continue
            rows.append((shape, params, inputs))
            del rows[:-kept]
            added += 1
        while len(held) > _STATES_NAMES:  # insertion-ordered: the oldest names go first
            held.pop(next(iter(held)))
    finally:
        _STATES[_name(document)] = held
        while len(_STATES) > _STATES_DOCUMENTS:
            _STATES.pop(next(iter(_STATES)))
    return added


def _same_inputs(recorded: tuple, current: tuple) -> bool:
    if len(recorded) != len(current):
        return False
    return all(a[0] == b[0] and _same_shape(a[1], b[1]) for a, b in zip(recorded, current))


def _holds_recorded_state(obj: Any, held: dict) -> bool:
    """True if what `obj` holds now (shape, input shapes, properties) is a state it was recorded up to date in."""
    # BUG-5190: a plain group computes nothing. Left Touched, it had a feature made from the group built again, with
    # the members the group has got since: another body than the one the redo had just brought back.
    if getattr(obj, "TypeId", "") == "App::DocumentObjectGroup":
        return True
    rows = held.get(obj.Name)
    if not rows:
        return False
    shape, inputs = _shape_of(obj), _inputs(obj)
    candidates = [r for r in rows if _same_shape(r[0], shape) and _same_inputs(r[2], inputs)]
    if not candidates:
        return False
    params = _params(obj)
    return params is not None and any(r[1] == params for r in candidates)


def purge_consistent_touched(document: Any) -> dict:
    """Mark touched objects up to date when they hold a recorded consistent state (BUG-2186).

    An object is purged only if all of these hold:

    * it is Touched, and its shape (same TShape), its properties and the shapes of its inputs are one of the states
      it was recorded up to date in;
    * every object it is built from is up to date or purged by this rule;
    * every object built from it that is NOT touched is itself known to be consistent with what it now reads.
      A recompute would have rebuilt those (an input being touched is what triggers it); skipping the recompute must
      not leave one holding a shape made from an input that undo has since replaced (the TI-B-019 case).

    Everything else is left Touched for `recompute`. Returns ``{"purged": [names], "left": [names]}``.
    """
    held = _STATES.get(_name(document)) or {}
    touched = {obj.Name: obj for obj in document.Objects if _touched(obj)}
    eligible = {name: obj for name, obj in touched.items() if _holds_recorded_state(obj, held)}
    changed = True
    while changed:
        changed = False
        for name, obj in list(eligible.items()):
            blocked = any(_touched(i) and i.Name not in eligible for i in _reads(obj)) or any(
                d.Name not in touched and not _holds_recorded_state(d, held) for d in getattr(obj, "InList", ()))
            if blocked:
                del eligible[name]
                changed = True
    for obj in eligible.values():
        obj.purgeTouched()
    return {"purged": list(eligible), "left": [name for name in touched if name not in eligible]}


def explain_left(document: Any, names) -> dict:
    """Why each of ``names`` (objects `purge_consistent_touched` left Touched) will recompute, by object name.

    BUG-2186: a redo that rebuilds 51-64 s of Cut/Fillet is a purge that did not apply; the GUI logs these reasons
    so a run says which rule held it back instead of leaving it to be rediscovered with a profiler.
    """
    held = _STATES.get(_name(document)) or {}
    reasons = {}
    for name in names:
        obj = document.getObject(name)
        if obj is None:
            continue
        rows = held.get(name)
        if not _state_in_properties(obj):
            reasons[name] = "python feature: its state is not in its properties"
        elif not rows:
            reasons[name] = "no recorded up-to-date state"
        else:
            shape, inputs = _shape_of(obj), _inputs(obj)
            if not any(_same_shape(r[0], shape) for r in rows):
                reasons[name] = "shape differs from every recorded state"
            elif not any(_same_shape(r[0], shape) and _same_inputs(r[2], inputs) for r in rows):
                reasons[name] = "input shapes differ from the recorded state"
            elif _params(obj) is None:
                reasons[name] = "properties cannot be digested"
            elif not _holds_recorded_state(obj, held):
                reasons[name] = "properties differ from the recorded state"
            else:
                reasons[name] = "held back by a touched input or an inconsistent dependent"
    return reasons


def _recompute_touched(document: Any) -> None:
    """Undo/Redo restore properties and leave features touched (TI-B-019).

    Objects that come back exactly as they were last computed are marked up to date (BUG-2186); the rest recompute.
    """
    try:
        from ..cad.history import sync_held  # noqa: PLC0415 - held features must never recompute (PM-1/2/3)

        sync_held(document)
        if any(_touched(obj) for obj in document.Objects):
            if purge_consistent_touched(document)["left"]:
                document.recompute()
        # BUG-2230: only documents a GUI history observer records at commits (it opts them in); a headless
        # undo/redo would otherwise pin up to 4 shapes per object that nothing outside the GUI frees.
        if _name(document) in _STATES:
            record_consistent_state(document)
    except Exception:  # noqa: BLE001 - the step itself is done; a broken feature shows as such
        pass


def undo_target(facade: Any, head: Any = None) -> Any:
    """The facade step under *head* when every revision above it is a native checkpoint that changed only objects
    that step created, else *head* (BUG-3256).

    An empty new sketch opened for drawing shows it (its Visibility, journaled as a checkpoint with no undo step of
    its own); undoing the sketch's create removes the sketch, so such a checkpoint loses nothing and does not hide
    the step from DOC.HISTORY.UNDO. A checkpoint that created or deleted anything, touched another object, or has
    no journal entry still blocks it (ADR-MCP-002)."""
    graph, steps = facade._graph, facade._undo_steps
    head = graph.head if head is None else head
    entries: dict[Any, list] = {}
    for entry in facade.journal:
        entries.setdefault(entry.revision, []).append(entry)
    above, current = [], head
    while current is not None and current not in steps:
        rows = entries.get(current, [])
        if not rows or any(e.created or e.deleted or e.mutation_class.value != "observed_native" for e in rows):
            return head
        above.append(rows)
        current = graph.get(current).parent
    if current is None or not above:
        return head
    made = {ref.split(":", 1)[1] for e in entries.get(current, []) for ref in e.created if ref.startswith("object:")}
    if all(set(e.modified) <= made for rows in above for e in rows):
        return current
    return head


#: PLAN-038 F-35-1: True while FoamCAD's own code takes back a step of its own (`own_step`).
OWN_STEP = [False]


@contextlib.contextmanager
def own_step():
    """F-35-1: ``document.undo()`` and ``redo()`` are refused while a command of the document computes in a worker,
    since they would take back the step before it. Code that has just made the newest step itself takes it back in
    this block."""
    before, OWN_STEP[0] = OWN_STEP[0], True
    try:
        yield
    finally:
        OWN_STEP[0] = before


def _refuse_beside_running(facade: Any, command: Any) -> None:
    """F-35-1: the queue runs an undo or redo when nothing else runs; one sent past it is refused instead."""
    running = [t for t in getattr(getattr(facade, "scheduler", None), "_running", ()) if t.kind != "preview"
               and t.command.idempotency_key != command.idempotency_key]
    if running:
        raise _Refused(f"{command.command_id} refused: {running[0].command.command_id} is still running in this "
                       "document; retry when it has finished")


def _undo(facade: Any, command: Any) -> tuple[Any, str, list]:
    document, graph = facade.document, facade._graph
    head = undo_target(facade)
    label = facade._undo_steps.get(head)
    if label is None:
        raise _Refused(
            f"DOC.HISTORY.UNDO refused: the head revision {head} is not a FoamCAD operation with an undo step "
            "(a native edit, a native Undo/Redo, a revert or an operation that changed nothing sits on top). "
            "The agent undoes only what the facade journaled (ADR-MCP-002); use Edit > Undo in FoamCAD")
    if getattr(document, "HasPendingTransaction", False):
        raise _Refused("DOC.HISTORY.UNDO refused: a native edit is still open in the document")
    names = _names(document, "UndoNames")
    if not names or names[0] != label:
        top = repr(names[0]) if names else "empty"
        raise _Refused(
            f"DOC.HISTORY.UNDO refused: the document's newest undo step is {top}, not {label!r} of the head "
            f"revision {head}; a native edit sits on top (ADR-MCP-002)")
    parent = graph.get(head).parent
    if command.mode is ExecutionMode.DRY_RUN:
        return parent, f"dry run: would undo {label!r} and move the head to {parent}", []
    _refuse_beside_running(facade, command)
    with own_step():
        document.undo()
    _recompute_touched(document)
    while graph.head != parent:  # down through the checkpoints `undo_target` saw through, then the step
        graph.move_head(graph.get(graph.head).parent)
    facade.sync_semantics_from_document()
    facade._redo_steps.append((head, label))
    return parent, f"undid {label!r}: head moved from {head} to {parent}", [EntityRef("revision", str(head))]


def _redo(facade: Any, command: Any) -> tuple[Any, str, list]:
    document, graph = facade.document, facade._graph
    if not facade._redo_steps:
        raise _Refused("DOC.HISTORY.REDO refused: nothing was undone through the facade since the last commit")
    revision, label = facade._redo_steps[-1]
    head = graph.head
    if graph.get(revision).parent != head:
        raise _Refused(f"DOC.HISTORY.REDO refused: the head moved to {head} since {label!r} was undone; "
                       "an edit sits on top (ADR-MCP-002)")
    names = _names(document, "RedoNames")
    if not names or names[0] != label:
        top = repr(names[0]) if names else "empty"
        raise _Refused(f"DOC.HISTORY.REDO refused: the document's next redo step is {top}, not {label!r}; "
                       "a native undo or redo changed the stack (ADR-MCP-002)")
    if command.mode is ExecutionMode.DRY_RUN:
        return revision, f"dry run: would redo {label!r} and move the head to {revision}", []
    _refuse_beside_running(facade, command)
    with own_step():
        document.redo()
    _recompute_touched(document)
    graph.move_head(revision)
    facade.sync_semantics_from_document()
    facade._redo_steps.pop()
    return revision, f"redid {label!r}: head moved from {head} to {revision}", [EntityRef("revision", str(revision))]


def _persist(facade: Any) -> None:
    """Write the revision graph, journal and recipes into the document before a save.

    The GUI's history observer does this on every native save as well; a
    console document has no observer.
    """
    from ..agent.workflow import persist  # noqa: PLC0415 - agent imports the facade

    persist(facade)


@contextlib.contextmanager
def _without_live_execution(document: Any):
    """Save a document without its in-flight recipe execution (BUG-293).

    A step that saves (DOC.SAVE / DOC.SAVE_AS) runs while the durable
    execution is "ready" with that step still next, and the file kept that
    state: reopened, it refused every new execution until cancelled, and
    resuming would have run the save again. The saved model is not the
    execution's checkpoint (those are the execution folder's saveCopy files),
    so the file carries no active run; the live document gets its state back.
    """
    from ..agent.persistence import PROPERTY  # noqa: PLC0415 - agent imports the facade

    raw = getattr(document, PROPERTY, "") or ""
    try:
        payload = json.loads(raw) if raw else {}
    except ValueError:
        payload = {}
    if (payload.get("execution") or {}).get("status") not in ("ready", "paused"):
        yield
        return
    payload["execution"] = {}
    setattr(document, PROPERTY, json.dumps(payload, sort_keys=True, allow_nan=False))
    try:
        yield
    finally:
        setattr(document, PROPERTY, raw)


def write_view_state(document: Any, path: str) -> bool:
    """BUG-2740: give a file saved without a GUI the view state a GUI save writes (``GuiDocument.xml``).

    A headless save writes no ``GuiDocument.xml``. Opened in the GUI, such a file got its view state from the view
    providers' defaults, not from the saved ``Visibility``: an MCP-built hole opened with its body hidden and its tool
    shown. This adds, for every object, the view provider ``Visibility`` the GUI would have saved (the object's own),
    and for a Python feature the empty view-provider ``Proxy`` the GUI saves for it, so the file opens as a GUI-saved
    one does. Nothing is written when a GUI is up or the file already has its view state. Returns True if written."""
    import sys  # noqa: PLC0415
    app = sys.modules.get("FoamApp")  # loaded by the host; the facade itself never imports it (3.2)
    if app is None or getattr(app, "GuiUp", False):
        return False
    from ..publish.foammesh_container import FoamCadFileError, append_to_document, open_document_zip  # noqa: PLC0415
    try:
        with open_document_zip(path) as archive:  # an encrypted .foamcad or a plain zip (F10)
            if "GuiDocument.xml" in archive.namelist():
                return False
    except (OSError, zipfile.BadZipFile, FoamCadFileError):
        return False
    rows = []
    for obj in getattr(document, "Objects", ()):
        props = []
        if str(getattr(obj, "TypeId", "")).endswith("Python"):
            props.append('<Property name="Proxy" type="App::PropertyPythonObject" status="1">'
                         '<Python value="MA==" encoded="yes" json="yes"/></Property>')
        visible = "true" if getattr(obj, "Visibility", True) else "false"
        props.append(f'<Property name="Visibility" type="App::PropertyBool" status="1"><Bool value="{visible}"/>'
                     '</Property>')
        rows.append(f'<ViewProvider name={quoteattr(obj.Name)} expanded="0">'
                    f'<Properties Count="{len(props)}" TransientCount="0">{"".join(props)}</Properties></ViewProvider>')
    xml = ("<?xml version='1.0' encoding='utf-8'?>\n<Document SchemaVersion=\"1\">"
           f'<ViewProviderData Count="{len(rows)}">{"".join(rows)}</ViewProviderData><Camera settings=""/></Document>\n')
    append_to_document(path, {"GuiDocument.xml": xml.encode("utf-8")})
    if open_files.same_file(path, getattr(document, "FileName", "")):
        file_stamps.written(document)  # F-1-4: our own change of the file, not somebody else's
    return True


def _own_name(document: Any) -> str:
    """F-1-4: a model that was never saved and whose name somebody else took meanwhile gets the next free one; an
    opened file that somebody else wrote since is not saved over: why, or ""."""
    if file_stamps.changed(document) and file_stamps.never_had_file(document):
        file_stamps.take_free_name(document)
    return file_stamps.refusal(document)


def _save(facade: Any, command: Any) -> tuple[Any, str, list]:
    document = facade.document
    path = str(getattr(document, "FileName", "") or "")
    if not path:
        raise _Refused("DOC.SAVE refused: the document has never been saved; use DOC.SAVE_AS with a path",
                       params_contract.INVALID_INPUT)
    if command.mode is ExecutionMode.DRY_RUN:
        return facade.head, f"dry run: would save {path}", []
    refused = _own_name(document)
    if refused:
        raise _Refused(f"DOC.SAVE: {refused}", params_contract.INVALID_INPUT)
    _persist(facade)
    with _without_live_execution(document):
        document.save()
    write_view_state(document, str(document.FileName))
    return facade.head, f"saved {document.FileName}", []


def _save_as(facade: Any, command: Any) -> tuple[Any, str, list]:
    document = facade.document
    path = str(command.params["path"])
    if not os.path.isabs(path) or not path.lower().endswith((".foamcad", ".fcstd")):
        raise _Refused("DOC.SAVE_AS needs an absolute .foamcad path", params_contract.INVALID_INPUT)
    if not os.path.isdir(os.path.dirname(path)):
        raise _Refused(f"DOC.SAVE_AS: folder {os.path.dirname(path)!r} does not exist",
                       params_contract.INVALID_INPUT)
    refused = open_files.refusal(path, document)
    if refused:
        raise _Refused(f"DOC.SAVE_AS: {refused}", params_contract.INVALID_INPUT)
    if os.path.exists(path) and command.params.get("overwrite") is not True:
        raise _Refused(f"DOC.SAVE_AS: {path!r} exists; pass overwrite=true to replace it",
                       params_contract.INVALID_INPUT)
    if command.mode is ExecutionMode.DRY_RUN:
        return facade.head, f"dry run: would save as {path}", []
    _persist(facade)
    previous = (document.FileName, document.Label)
    try:
        with _without_live_execution(document):
            document.saveAs(path)
    except Exception:
        # BUG-149: saveAs names the document before it writes; a failed Save
        # As must not leave the next Save aimed at the new path.
        document.FileName, document.Label = previous
        raise
    write_view_state(document, str(document.FileName))
    return facade.head, f"saved as {document.FileName}", []


def _revert(facade: Any, command: Any) -> tuple[Any, str, list]:
    """Std_Revert: reload the saved file, as a new revision on top of the head."""
    from ..agent import persistence as agent_persistence  # noqa: PLC0415
    from ..revision import persistence as region_persistence  # noqa: PLC0415
    from ..revision.model import ArtifactStatus  # noqa: PLC0415
    from .dispatch import HandlerContext, forget_document_signatures  # noqa: PLC0415

    document, graph = facade.document, facade._graph
    path = str(getattr(document, "FileName", "") or "")
    if not path or not os.path.isfile(path):
        raise _Refused("DOC.REVERT refused: the document has no saved file to revert to",
                       params_contract.INVALID_INPUT)
    if command.params.get("discard_unsaved") is not True:
        raise _Refused("DOC.REVERT discards every change since the last save; pass discard_unsaved=true",
                       params_contract.INVALID_INPUT)
    if command.mode is ExecutionMode.DRY_RUN:
        return facade.head, f"dry run: would reload {path} and discard unsaved changes", []
    # NEW-13: Document.restore() signals delete-then-new for the same document.
    # The flag tells the GUI's delete hook this is a reload, so the facade and
    # the live agent session that is running this op survive it.
    facade._reverting = True
    try:
        document.restore()
    finally:
        facade._reverting = False
    forget_document_signatures(document)
    saved_graph, _journal = agent_persistence.load_from_document(document)
    table = region_persistence.load_from_document(document)
    state = vars(facade._regions)  # in place: panels and the query facade hold this table
    state.clear()
    state.update(vars(table))
    facade._regions.bind_document(getattr(document, "Name", "") or "")
    child = graph.branch(actor=command.actor.value)
    saved_head = saved_graph.head if saved_graph is not None else None
    if saved_head is not None:
        facade._carry_membership(saved_head, child.rev_id)
    child.validation_status = (saved_graph.get(saved_head).validation_status
                               if saved_head is not None else ArtifactStatus.REQUIRES_REVIEW)
    from ..prep.handlers import revision_create  # noqa: PLC0415 - squares the body inventory

    revision_create(HandlerContext(command=command, revision=child, regions=facade._regions,
                                   policy=facade._policy, document=document))
    graph.commit(child.rev_id, advance_head=True)
    return child.rev_id, f"reverted to {path}: unsaved changes discarded, new revision {child.rev_id}", []


_RUN = {UNDO: _undo, REDO: _redo, SAVE: _save, SAVE_AS: _save_as, REVERT: _revert}


def run(facade: Any, command: Any, trace: Any) -> CommandResult:
    """Execute a FACADE_LEVEL op after `Facade._validate`; never inside a transaction."""
    from ..revision.model import RevisionError  # noqa: PLC0415

    document = facade.document
    if document is None:
        return facade._fail(command, trace, f"{command.command_id} needs a document",
                            error_code=params_contract.UNSUPPORTED_OPERATION)
    trace.to(LifecycleState.RUNNING)
    try:
        revision, message, modified = _RUN[command.command_id](facade, command)
    except _Refused as exc:
        return facade._fail(command, trace, str(exc), error_code=exc.code)
    except (OSError, RevisionError, RuntimeError, ValueError) as exc:
        return facade._fail(command, trace, f"{command.command_id} failed: {exc}",
                            error_code=params_contract.INVALID_INPUT if isinstance(exc, OSError) else "")
    for state in (LifecycleState.RECOMPUTING, LifecycleState.SEMANTIC_RECONCILIATION, LifecycleState.VALIDATING):
        trace.to(state)
    artifacts = [OperationArtifact(kind="document", payload={
        "name": document.Name, "file": str(getattr(document, "FileName", "") or ""),
        "undo": _names(document, "UndoNames")[:5], "redo": _names(document, "RedoNames")[:5]})]
    if command.mode is ExecutionMode.DRY_RUN:
        entry = facade._record(command, None, LifecycleState.PLANNED, None, note=message, journal_key=False)
        return CommandResult(status=LifecycleState.PLANNED, command_id=command.command_id, artifacts=artifacts,
                             journal_entry=entry.entry_id, history=trace.history, message=message)
    if command.command_id == REVERT:
        facade._redo_steps.clear()
    moved = revision != command.expected_revision
    trace.to(LifecycleState.COMMITTED)
    entry = facade._record(command, facade._graph.get(revision) if moved else None, LifecycleState.COMMITTED,
                           None, note=message)
    return CommandResult(status=LifecycleState.COMMITTED, command_id=command.command_id,
                         new_revision=revision if moved else None, modified=modified, artifacts=artifacts,
                         journal_entry=entry.entry_id, history=trace.history, message=message)


__all__ = ["FACADE_LEVEL", "HANDLERS", "UNRECORDED", "run"]
