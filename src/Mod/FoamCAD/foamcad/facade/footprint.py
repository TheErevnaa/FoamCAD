# SPDX-License-Identifier: LGPL-2.1-or-later
"""The footprint of a facade command: what it reads and what it writes (PLAN-019 4.1, 4.3).

The multi-core scheduler runs two commands in parallel only when neither one's
writes meet the other's reads or writes, and queues the second when they do.
So every operation must say, from its parameters alone and before it runs,
which document objects it reads and which it creates or changes.

`footprint(command_id, params, document)` answers that. Nothing is written per
operation; the answer is derived from three tables that already exist:

- `param_spec.SPEC` types every parameter. A parameter whose type is an object
  reference (OBJECT, DOTTED, FACE_DOTTED, WHOLE_OBJECT, a support reference,
  or a mapping/list/any-of containing one) names an object. The value is read
  by walking the type, so "Body.Face3", {"object": "Body"} and a list of
  either all resolve to the object name.
- `capability-assurance-matrix.csv` says what an operation does to the model:
  `semantic_impact` (creates / modifies / deletes / exports) and
  `undo_rollback` (n/a means the operation commits nothing).
- The key-role sets below say which reference keys an operation changes
  (`target`, `base`, `objects`, ...) and which it only reads (`tool`,
  `profile`, `reference`, `up_to_*`, ...). A reference key that is in neither
  set is a read, the safe side for the scheduler.

Three things are not derivable and live in tables of their own:
`WHOLE_DOCUMENT` (operations whose state is the document, not an object:
save, undo, recompute, the region table, the parameter table),
`CREATE_ONLY` (operations that only add objects and read none, such as the
imports), and `CAD.BATCH`, which is the union of its children.

Downstream dependents (4.3): the writes of an operation that changes object X
include X's recompute closure (`InListRecursive`), because the worker
recomputes them.

The result over-approximates, never under-approximates: a name that turns out
not to be an object only adds a harmless read, and an operation whose targets
cannot be resolved falls back to the whole document.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Iterable

from . import value_types as vt
from .param_spec import SPEC

# -- the result ---------------------------------------------------------------


@dataclass(frozen=True)
class Footprint:
    """What one command reads and writes, by object name.

    ``whole_document``: the command reads every object (and the document's own
    state). ``whole_write`` additionally means it may change any of them; it
    implies ``whole_document``. ``creates``: the command adds objects whose
    names are not known yet (a requested ``name`` is listed in ``writes``).
    """

    reads: frozenset = frozenset()
    writes: frozenset = frozenset()
    creates: bool = False
    whole_document: bool = False
    whole_write: bool = False
    #: Which rule produced it: "derived", "table" or "whole" (for the census and the report).
    source: str = "derived"

    @property
    def mutates(self) -> bool:
        return bool(self.writes) or self.creates or self.whole_write

    def conflicts_with(self, other: "Footprint") -> bool:
        """True when the two cannot run at the same time (either order)."""
        if self.whole_write or other.whole_write:
            return True
        if self.whole_document and other.mutates:
            return True
        if other.whole_document and self.mutates:
            return True
        return bool(self.writes & (other.reads | other.writes)
                    or other.writes & (self.reads | self.writes))

    @staticmethod
    def union(parts: Iterable["Footprint"], source: str = "table") -> "Footprint":
        parts = list(parts)
        return Footprint(
            reads=frozenset().union(*(p.reads for p in parts)) if parts else frozenset(),
            writes=frozenset().union(*(p.writes for p in parts)) if parts else frozenset(),
            creates=any(p.creates for p in parts),
            whole_document=any(p.whole_document for p in parts),
            whole_write=any(p.whole_write for p in parts),
            source=source,
        )


# -- the tables ---------------------------------------------------------------

#: Reference keys an operation that modifies or deletes changes.
TARGET_KEYS = frozenset({
    "target", "targets", "base", "object", "objects", "sketch", "feature", "joint", "joints",
    "dimension", "hatch", "fluid", "solid", "bodies", "walls", "enclosure", "after", "to",
    "element", "replace",
})
#: Reference keys of a container that gains or loses members: written by any mutating operation,
#: including one that only creates.
CONTAINER_KEYS = frozenset({
    "assembly", "parent", "sheet", "view", "views", "layer", "body", "destination",
})

#: Reference keys that change the object only for one operation (the same key elsewhere only reads it,
#: e.g. DRAWING.BALLOON's `part`).
OP_TARGET_KEYS: dict = {
    "CAD.ASSEMBLY.MATEREF.SET": frozenset({"part"}),
    "CAD.ASSEMBLY.MATEREF.DELETE": frozenset({"part"}),
    "CAD.BODY.FEATURE_FOLDER": frozenset({"features"}),
    "CAD.BIM.IFC_ELEMENTS": frozenset({"elements"}),  # PLAN-024 4-D: each row's object is changed
    "CAD.PATTERN.LINK_EDIT": frozenset({"array"}),  # PLAN-029 D3: the link array is changed
    "CAD.PATTERN.LINK_SUPPRESS": frozenset({"array"}),
    "CAD.ASSEMBLY.INSERT": frozenset({"source", "sources"}),  # BUG-4708: a loose source is hidden
    "DRAWING.ANNOTATE": frozenset({"edit"}),  # BUG-4702 follow-up: a placed weld symbol is changed
}

#: Operations whose state is the document, not one object. Value: (access, reason).
#: Exact ids first, then the longest matching prefix ending in ".".
WHOLE_DOCUMENT: dict = {
    "DOC.SAVE": ("read", "writes the file from every object"),
    "DOC.SAVE_AS": ("read", "writes the file from every object"),
    "DOC.PACK_AND_GO": ("read", "collects every object and its external files"),
    "DOC.REVISION.": ("read", "snapshots the whole document into the revision graph"),
    "DOC.REFERENCES.QUERY": ("read", "walks every external reference"),
    "DOC.REVERT": ("write", "replaces the document with the saved file"),
    "DOC.HISTORY.": ("write", "undo and redo restore an arbitrary set of objects"),
    "DOC.RECOMPUTE": ("write", "recomputes every object"),
    "DOC.CREATE": ("write", "records the bound document as a project"),
    "PARAM.COMPARE": ("read", "compares the parameter table with the model"),
    "PARAM.STUDY_CONTRACT": ("read", "reads the parameter table"),
    "PARAM.": ("write", "the parameter table binds arbitrary properties; a value change recomputes"
                        " whatever it drives"),
    "SEM.": ("write", "the region table is document-level state, not owned by one object"),
    "SEMANTIC.": ("write", "the semantic graph is document-level state"),
    "PUB.IFC_CLASSIFY": ("write", "writes IFC classes onto bodies chosen from the region table"),
    "PUB.": ("read", "publishing walks every region and body"),
    "CAD.LAYOUT.": ("write", "layout state is document-level"),
    "CAD.CONTEXT.": ("write", "associative context links reach other assemblies"),
    "CAD.CAMERA.": ("write", "cameras are document-level view state in a hidden store object, owned by no model object"),
    "CAD.MATERIAL.FLUID.SET": ("write", "the domain fluid is document-level state in a hidden store object, owned "
                                        "by no model object"),
    "CAD.SCENE.": ("write", "the display scene (settings, lights, grid) is document-level view state, owned by no model"
                            " object"),  # PLAN-028
    "CAD.RELATION.": ("write", "a relation sets or clears expressions on inputs its params do not all name"
                               " (equal's sizes, the record's members)"),  # BUG-2498
}
#: Within WHOLE_DOCUMENT prefixes, ops the matrix shows as read-only take "read" regardless of the
#: access above (a SEM.* query must not exclude other readers).

#: Operations that only add objects and read none from the document.
CREATE_ONLY = frozenset({
    "DOC.IMPORT.BREP", "DOC.IMPORT.GLTF", "DOC.IMPORT.IGES", "DOC.IMPORT.MESH", "DOC.IMPORT.OBJ", "DOC.IMPORT.STEP",
    "DOC.IMPORT.STL", "PUB.IFC_IMPORT", "DRAWING.NEW_SHEET", "PREP.MESH_TO_SOLID",
    "CAD.CURVE.FROM_FILE", "CAD.PRIMITIVE.CREATE", "CAD.SKETCH.CREATE", "CAD.DATUM.CREATE",
    "CAD.ASSEMBLY.CREATE", "SKETCH.IMPORT.DXF", "CAD.SKETCH3D.CREATE",
})

#: Operations the matrix calls "none"/"undo required" that create an object from objects they only
#: read (a datum from its references); they are creators, not modifiers.
CREATES_FROM_READS = frozenset({"CAD.DATUM.BBOX", "CAD.DATUM.MEAN_PLANE"})
#: Creating operations that also change the objects they are given (a component takes them in; an insert hides a
#: loose source, BUG-4708; an annotation's ``edit`` names a placed weld symbol).
CREATE_AND_MODIFY = frozenset({"CAD.COMPONENT.CREATE", "CAD.ASSEMBLY.INSERT", "DRAWING.ANNOTATE"})

#: Operations the matrix files under "undo required" but that change nothing.
READ_ONLY = frozenset({
    "CAD.ASSEMBLY.DOF", "CAD.ASSEMBLY.JOINT.QUERY", "CAD.ASSEMBLY.MATEREF.LIST", "CAD.CONTEXT.WHERE_USED",
    "CAD.LAYOUT.WHERE_USED",
})

_MUTATING_IMPACT = frozenset({"creates", "modifies", "deletes", "observed_invalidation", "unknown"})
_SUBELEMENT = re.compile(r"^(.*)\.(?:Face|Edge|Vertex)[0-9]+$")


# -- parameter references -----------------------------------------------------

_REF_STRINGS = (vt.WHOLE_OBJECT, vt.DOTTED, vt.FACE_DOTTED)


@lru_cache(maxsize=None)
def _has_ref(t) -> bool:
    if isinstance(t, vt.ObjectRef) or any(t is s for s in _REF_STRINGS) or t is vt.SUPPORT_REFERENCE:
        return True
    if isinstance(t, vt.AnyOf):
        return any(_has_ref(m) for m in t.types)
    if isinstance(t, vt.ListOf):
        return _has_ref(t.item)
    if isinstance(t, vt.Mapping):
        return any(_has_ref(m) for m in t.properties.values())
    return False


def _object_name(text) -> str | None:
    if not isinstance(text, str):
        return None
    text = text.strip()
    match = _SUBELEMENT.match(text)
    if match:
        text = match.group(1)
    return text or None


def _accepts(t, value) -> bool:
    try:
        return bool(t.accepts(value))
    except Exception:  # noqa: BLE001 - an enum whose source cannot import here: not a match
        return False


def _walk(t, value, out: set, document_name: str) -> None:
    """Add the object names `value` (typed `t`) refers to into `out`."""
    if value is None or not _has_ref(t):
        return
    if isinstance(t, vt.AnyOf):
        if isinstance(value, str) and any(isinstance(m, vt.Enum) and _accepts(m, value) for m in t.types):
            return  # "Z", "normal": a choice from a list, not an object
        for member in t.types:
            if _has_ref(member):
                _walk(member, value, out, document_name)
        return
    if isinstance(t, vt.ListOf):
        if isinstance(value, (list, tuple)):
            for item in value:
                _walk(t.item, item, out, document_name)
        elif t.single_ok:
            _walk(t.item, value, out, document_name)
        return
    if isinstance(t, vt.Mapping):
        if isinstance(value, dict):
            for key, member in t.properties.items():
                _walk(member, value.get(key), out, document_name)
        return
    if isinstance(t, vt.ObjectRef) and isinstance(value, dict):
        if value.get("document") not in (None, "", document_name):
            return  # an object of another document
        value = value.get("object", value.get("source"))
    elif t is vt.SUPPORT_REFERENCE:
        value = value.get("object") if isinstance(value, dict) else getattr(value, "object", None)
        if isinstance(value, dict) or value is None:
            return
    name = _object_name(value)
    if name:
        out.add(name)


def _face_query_bodies(value, out: set) -> None:
    """A batch step may carry a FaceQuery whose `body` names an object."""
    if type(value).__name__ == "FaceQuery":
        name = _object_name(getattr(value, "body", None))
        if name:
            out.add(name)
    elif isinstance(value, dict):
        for item in value.values():
            _face_query_bodies(item, out)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _face_query_bodies(item, out)


def references(command_id: str, params: dict, document_name: str = "") -> dict:
    """{param key: set of object names} for every object-reference parameter given."""
    found: dict = {}
    for key, param in SPEC.get(command_id, {}).items():
        if key in params and _has_ref(param.type):
            names: set = set()
            _walk(param.type, params[key], names, document_name)
            if names:
                found[key] = names
    return found


def renamed(command_id: str, params: dict, swap, document_name: str = "") -> dict:
    """`params` with every object name in them replaced by ``swap(parameter, name)``, called in the order given."""
    out = dict(params)
    for key, param in SPEC.get(command_id, {}).items():
        if key in params and _has_ref(param.type):
            out[key] = _renamed(param.type, params[key], lambda name, key=key: swap(key, name), document_name)
    return out


def _renamed(t, value, swap, document_name: str):
    """`value` (typed `t`) with the object names `_walk` finds in it replaced."""
    if value is None or not _has_ref(t):
        return value
    if isinstance(t, vt.AnyOf):
        if isinstance(value, str) and any(isinstance(m, vt.Enum) and _accepts(m, value) for m in t.types):
            return value
        for member in t.types:
            if _has_ref(member):
                new = _renamed(member, value, swap, document_name)
                if new != value:
                    return new
        return value
    if isinstance(t, vt.ListOf):
        if isinstance(value, (list, tuple)):
            return type(value)(_renamed(t.item, item, swap, document_name) for item in value)
        return _renamed(t.item, value, swap, document_name) if t.single_ok else value
    if isinstance(t, vt.Mapping):
        if isinstance(value, dict):
            return {key: _renamed(t.properties[key], item, swap, document_name) if key in t.properties else item
                    for key, item in value.items()}
        return value
    if isinstance(value, dict):
        if value.get("document") not in (None, "", document_name):
            return value
        key = "object" if "object" in value else "source"
        return {**value, key: _renamed(t, value[key], swap, document_name)} if isinstance(value.get(key), str) else value
    name = _object_name(value)
    return swap(name) + value.strip()[len(name):] if name else value


# -- classification -----------------------------------------------------------


@lru_cache(maxsize=1)
def _capabilities():
    from ..capability import CapabilityRegistry  # noqa: PLC0415 - load the matrix once, on first use
    return CapabilityRegistry.from_csv()


def _whole_rule(command_id: str):
    if command_id in WHOLE_DOCUMENT:
        return WHOLE_DOCUMENT[command_id]
    best = None
    for key, rule in WHOLE_DOCUMENT.items():
        if key.endswith(".") and command_id.startswith(key) and (best is None or len(key) > len(best[0])):
            best = (key, rule)
    return best[1] if best else None


def classify(command_id: str) -> dict:
    """How the footprint of `command_id` is produced, from the tables (no parameters needed).

    Keys: kind ("query" | "batch" | "whole" | "create_only" | "derived"), mutating, creator,
    modifier, access (for "whole"), reason (for "whole").
    """
    if command_id.startswith("QUERY."):
        return {"kind": "query", "mutating": False, "creator": False, "modifier": False}
    if command_id == "CAD.BATCH":
        return {"kind": "batch", "mutating": True, "creator": True, "modifier": True}
    cap = _capabilities().get(command_id) if command_id in _capabilities() else None
    impact = set(cap.semantic_impact) if cap else {"unknown"}
    undo = cap.undo_rollback if cap else "required"
    if command_id in READ_ONLY:
        mutating = False
    elif impact & _MUTATING_IMPACT:
        mutating = True
    elif "exports" in impact or undo == "n/a":
        mutating = False
    else:
        mutating = True  # impact "none" but the matrix gives it an undo step: it changes something
    creator = (command_id in CREATE_ONLY or command_id in CREATES_FROM_READS or "creates" in impact
               or command_id.endswith(".CREATE"))
    modifier = mutating and (bool(impact & {"modifies", "deletes", "observed_invalidation", "unknown"})
                             or not creator or command_id in CREATE_AND_MODIFY)
    info = {"kind": "derived", "mutating": mutating, "creator": mutating and creator,
            "modifier": modifier}
    rule = None if command_id in CREATE_ONLY else _whole_rule(command_id)
    if rule is not None:
        access, reason = rule
        info.update(kind="whole", access="write" if (access == "write" and mutating) else "read",
                    reason=reason)
    elif command_id in CREATE_ONLY:
        info["kind"] = "create_only"
    return info


# -- the footprint ------------------------------------------------------------


def _closure(document, names: Iterable[str]) -> set:
    """`names` plus every object that recomputes when one of them changes (4.3)."""
    extra: set = set()
    get = getattr(document, "getObject", None)
    if get is None:
        return extra
    for name in names:
        obj = get(name)
        if obj is None:
            continue
        for dependent in getattr(obj, "InListRecursive", ()) or ():
            extra.add(getattr(dependent, "Name", str(dependent)))
    return extra


def footprint(command_id: str, params: dict | None, document: Any = None) -> Footprint:
    """The footprint of one command on `document` (any object with `getObject`, or None)."""
    params = params or {}
    info = classify(command_id)
    kind = info["kind"]
    doc_name = getattr(document, "Name", "") or ""

    if kind == "batch":
        steps = params.get("steps") or []
        parts = [footprint(s.get("operation", ""), s.get("params") or {}, document)
                 for s in steps if isinstance(s, dict)]
        if not parts:
            return Footprint(whole_document=True, whole_write=True, source="whole")
        merged = Footprint.union(parts)
        extra: set = set()
        for s in steps:
            if isinstance(s, dict):
                _face_query_bodies(s.get("params"), extra)
        return Footprint(merged.reads | extra, merged.writes, merged.creates, merged.whole_document,
                         merged.whole_write, "table")

    if kind == "whole":
        write = info["access"] == "write"
        return Footprint(whole_document=True, whole_write=write, source="whole")

    refs = references(command_id, params, doc_name)

    if kind == "query":
        reads = set().union(*refs.values()) if refs else set()
        return Footprint(frozenset(reads), whole_document=not reads, source="table")

    if not info["mutating"]:
        reads = set().union(*refs.values()) if refs else set()
        if not reads:
            # An analysis or export with no object named reads whatever the handler picks: all.
            return Footprint(whole_document=True, source="whole")
        return Footprint(frozenset(reads), source="derived")

    writes: set = set()
    reads: set = set()
    for key, names in refs.items():
        if key in CONTAINER_KEYS or (info["modifier"] and (key in TARGET_KEYS or key in OP_TARGET_KEYS.get(command_id, ()))):
            writes |= names
        else:
            reads |= names
    if info["creator"]:
        requested = _object_name(params.get("name"))
        if requested:
            writes.add(requested)
    if not writes and not info["creator"]:
        # A modification whose params name nothing we can resolve: it acts on the whole model.
        return Footprint(whole_document=True, whole_write=True, source="whole")
    writes |= _closure(document, writes)
    return Footprint(frozenset(reads - writes), frozenset(writes), info["creator"], False, False,
                     "table" if info["kind"] == "create_only" else "derived")
