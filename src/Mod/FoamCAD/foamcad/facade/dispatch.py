# SPDX-License-Identifier: LGPL-2.1-or-later
"""The FoamCAD Facade (Architecture Contract A, WP-F2).

Master Plan 3.5:

    All FoamCAD-owned GUI workflows, CLI commands, API operations, FoamStudy
    jobs, and FoamAgent actions must pass through the FoamCAD Facade. The GUI
    must not contain a second independent implementation of FoamCAD business
    logic.

This module is that Facade. FC2 exit criterion -- "GUI and API use the same
mutation path" -- is satisfied structurally: there is exactly one `execute`,
and the caller's identity is a field on the command rather than a different
code path.

The lifecycle (15.2) is driven here, in order, with no state skipped. Handlers
supply only the geometry work; the Facade owns validation, planning, preview,
transactions, reconciliation, validation, journaling, and commit-or-rollback.
That division is deliberate: a handler cannot forget to journal, because
journaling is not the handler's job.
"""

from __future__ import annotations

import re
from copy import deepcopy
from enum import Enum
from time import perf_counter
from types import SimpleNamespace
from dataclasses import dataclass, is_dataclass, replace
from typing import Any, Callable, Protocol

from ..capability.modes import ModePolicy, MutationClass, default_policy
from ..capability.registry import CapabilityRegistry
from ..revision.journal import JournalEntry, OperationJournal
from ..revision.model import (
    ArtifactStatus,
    Revision,
    RevisionConflict,
    RevisionGraph,
    refresh_body_inventory,
    remember_shapes,
)
from ..semantic.ids import IdKind, SemanticId, new_revision_id
from ..semantic.ids import SemanticId as _SemanticId
from ..semantic.region import RegionStatus, RegionTable, TopologicalEntityRef, signature_hash
from ..semantic.validate import Severity, ValidationReport, validate_publication
from . import params as params_contract
from .result_names import BODY_LABEL, name_results, replaced
from .envelope import (
    Actor,
    Command,
    CommandResult,
    EntityRef,
    ExecutionMode,
    LifecycleState,
    LifecycleViolation,
    OperationArtifact,
    RecoveryInfo,
    SemanticImpact,
    can_transition,
)


def _new_op_id() -> SemanticId:
    return SemanticId.new(IdKind.OPERATION)


class DocumentRestoring(RuntimeError):
    """Work refused because the document is still being read from its file."""


class DocumentClosed(DocumentRestoring):
    """Work refused because the document was closed (BUG-572)."""


def document_closed(document: Any) -> bool:
    """True once FoamCAD has deleted *document* (a command racing a document close).

    A closed document's proxy raises ReferenceError on every attribute read, which
    `getattr(..., default)` does not swallow.
    """
    if document is None:
        return False
    try:
        getattr(document, "Name", None)
    except ReferenceError:
        return True
    return False


#: The receipts of a geometry change (handlers._report_material_moved), which a refused command did not make.
_CHANGE_RECEIPT = re.compile(r" moved \S+ mm3 of material on | changed the topology: ")

_CLOSED_REASON = ("the document was closed; no mutation was attempted. "
                  "Reopen the document (or open another) and retry")


def document_restoring(document: Any) -> bool:
    """True while FoamCAD is still reading *document* from its file (BUG-086).

    The GUI's progress bar pumps events during a load, so queued work (an agent
    request, a timer) can run before half the shapes are read. Mutating or
    saving then journals and checkpoints that half model: shapes empty, element
    maps gone, every property Touched.
    """
    if document is None or document_closed(document):
        return False
    return bool(getattr(document, "Restoring", False))


def refuse_if_restoring(document: Any, action: str) -> None:
    """Raise DocumentRestoring rather than *action* on a document still being read."""
    if document_closed(document):
        raise DocumentClosed(f"{action} refused: {_CLOSED_REASON}")
    if document_restoring(document):
        raise DocumentRestoring(
            f"{action} refused: document {getattr(document, 'Name', '?')!r} is still opening "
            f"(restoring from file); retry when it has finished loading"
        )


def top_level_objects(document) -> list:
    """The objects that are still *themselves*, not something else's operands.

    A `Part::Cut` keeps its Base and Tool in the document as children, shapes
    and all. So a document holding one fluid domain actually holds three
    solids -- the enclosure, the obstacle, and the result -- and the enclosure's
    faces are *geometrically identical* to the result's far-field faces.

    Everything that reads geometry off the document has to know that, and until
    this existed nothing did. Reconciliation saw two exact candidates for every
    far-field face and refused to choose between them, correctly and uselessly:
    §12.15 wants a unique mapping, and it was offered a face and its own
    reflection. The whole enclosure -> subtract -> name workflow sent every
    region to review, and the reason looked like the reconciler being fussy.
    The partition checks had the same fault from the other side, counting an
    operand's faces as boundary that needed a name.

    `InList` is FoamCAD's own answer to "does anything depend on me": a Cut's
    Base has the Cut in its InList, and the Cut has nothing in its own. That is
    an App-level fact and needs no GUI, unlike visibility.
    """
    return list(iter_top_level_objects(document))


def iter_top_level_objects(document, objects=None):
    """`top_level_objects` one object at a time, so a caller that needs only the first match stops early.

    The ribbon asks "is there any hidden body?" on every selection change (BUG-1673); building the whole
    list first cost a pass over every object of a 10,000-occurrence assembly each time.
    *objects* limits the walk to a pre-filtered subset of the document's objects (same order), for a caller
    that can rule most of them out natively (M4P-B: 10,000 App::Link occurrences are never bodies).
    """
    from ..cad.camera_ops import STORE_OBJECT  # noqa: PLC0415
    from ..cad.material_names import STORE_OBJECT as MATERIAL_STORE  # noqa: PLC0415 - PLAN-034 R4b
    from ..revision.persistence import UNDO_RECORD_OBJECT  # noqa: PLC0415
    from ..scene.model import is_scene_object  # noqa: PLC0415

    for obj in (getattr(document, "Objects", []) if objects is None else objects):
        if any(_consumes(parent, obj) for parent in getattr(obj, "InList", None) or ()):
            continue  # consumed by a feature above it
        if getattr(obj, "Name", None) in (UNDO_RECORD_OBJECT, STORE_OBJECT, MATERIAL_STORE):
            continue  # region-name / camera / domain-fluid bookkeeping, not a body
        if is_scene_object(obj):
            continue  # PLAN-028: scene settings, lights, grid are display data, not bodies
        if getattr(obj, "isDerivedFrom", lambda *_: False)("App::Part") or _is_level(obj):
            continue  # a component's or a BIM level's Shape is its members' compound, not a body
        if hasattr(obj, "BoundInput"):
            continue  # F-21-1: the stand-in for an input held in another part
        if hasattr(obj, "HoleBase"):
            continue  # F-11-28: the drill of a hole that is suppressed
        if replaced(obj):
            continue  # BUG-3838: hidden, and the pieces it was split into are in the model
        if _is_shared_topology(obj):
            continue  # PREP.SHARE_TOPOLOGY's hidden copy of its bodies (BUG-017)
        yield obj


def _is_level(obj) -> bool:
    """Whether `obj` is a BIM level or building: a group with a Shape of its own, the compound of its members."""
    extended = getattr(obj, "hasExtension", None)
    return (bool(extended) and extended("App::GroupExtension") and hasattr(obj, "Shape")
            and not obj.isDerivedFrom("Part::Feature") and not obj.isDerivedFrom("App::DocumentObjectGroup"))


def is_hidden_original(obj, inside: bool = False) -> bool:
    """Whether `obj` is the hidden original of a linked copy: the source of an assembly's occurrences, put away.

    The copies are the model, the original is where they come from. It counts as hidden when it, or a container that
    does not hold the copy as well, is hidden; a container of `obj` may be the original (*inside*: look at `obj` alone).
    `top_level_objects` does not ask this: it does not depend on what is shown.
    """
    def holders(item) -> list:
        found = [item]
        while (above := getattr(found[-1], "getParentGeoFeatureGroup", lambda: None)()) is not None:
            found.append(above)
        return found

    chain = holders(obj)
    for index, item in enumerate(chain[:1] if inside else chain):
        put_away = [o for o in (chain[:1] if inside else chain[index:]) if not getattr(o, "Visibility", True)]
        if not put_away:
            continue
        for link in getattr(item, "InList", None) or ():
            if (getattr(link, "isDerivedFrom", lambda *_: False)("App::Link") and link.LinkedObject is item
                    and not any(_consumes(user, link) for user in link.InList)):
                around = holders(link)
                if any(o not in around for o in put_away):
                    return True
    return False


def boundary_objects(document, regions, revision) -> list:
    """The bodies whose faces need a name in a hand-over: `top_level_objects` without what is no body of the model.

    That is the hidden original of a linked copy (or of a lightweight part), a BIM space and a section plane, unless a
    published region names it."""
    import json  # noqa: PLC0415

    from ..cad.assembly_scale import PROXY_PROPERTY  # noqa: PLC0415 - cycle

    rows = [regions.memberships.get((region.sem_id, revision)) for region in regions.published_regions(revision)]
    named = {ref.object_name for row in rows if row is not None for ref in row.members}
    boxes = [json.loads(text) for obj in getattr(document, "Objects", ()) if (text := getattr(obj, PROXY_PROPERTY, ""))]
    sources = {box.get("source") for box in boxes}
    return [obj for obj in top_level_objects(document)
            if obj.Name in named or not (
                obj.Name in sources or is_hidden_original(obj) or _bim_type(obj) in ("Space", "SectionPlane"))]


def _bim_type(obj) -> str:
    return str(getattr(getattr(obj, "Proxy", None), "Type", "") or "")


def _is_shared_topology(obj) -> bool:
    """Whether `obj` is PREP.SHARE_TOPOLOGY's hidden compound (cfd's SharedTopologyFeature)."""
    return type(getattr(obj, "Proxy", None)).__name__ == "SharedTopologyFeature"


def _record_consumes(parent, obj):
    """Whether `parent`'s creating record (cad.replay_feature) says it replaces `obj`, or None without a say.

    A record lists the inputs its result replaces (BUG-2508): one the parameters only reference is not consumed.
    An older record without that list consumes nothing when it ran with copy=true (BUG-2504).
    """
    if "Params" not in (getattr(parent, "PropertiesList", None) or ()):
        return None
    import json  # noqa: PLC0415

    stored = json.loads(parent.Params or "{}")
    if "consumed" in stored:
        return getattr(obj, "Name", None) in stored["consumed"]
    from ..cad.replay_feature import ReplayFeature  # noqa: PLC0415

    return False if ReplayFeature.params_of(parent).get("copy") is True else None


def _only_reads(parent, obj) -> bool:
    """Whether `parent` refers to `obj` only in an expression, a cell, its attachment or a property the user added.

    PLAN-038: a box as long as another body's height left that body out of every exported file."""
    from ..publish.step_properties import is_user_property  # noqa: PLC0415

    def refers(value) -> bool:
        return value is obj or (isinstance(value, (list, tuple)) and any(refers(item) for item in value))

    if not hasattr(parent, "getTypeIdOfProperty"):  # a stand-in
        return False
    native = not hasattr(parent, "Proxy")    # a Python feature adds its own links the way a user adds a property
    return not any(refers(getattr(parent, name, None)) and not (native and is_user_property(parent, name))
                   for name in parent.PropertiesList
                   if name != "AttachmentSupport" and "Link" in parent.getTypeIdOfProperty(name))


def _consumes(parent, obj) -> bool:
    """Whether `parent`, which links `obj`, replaces it in the model.

    Every link does, except a Pull's (ISSUE-26): a Pull replaces only its
    TargetBody, and its Source when that is the target or has no solid (a
    sketch, a sheet; the Pull hides it). A solid Source joined into or cut
    from another body, or pulled to a new body, stays beside the result, and a
    DirectionLink is only read. Counting those as consumed moved their regions
    onto the result's coincident faces.

    A tree folder (App::DocumentObjectGroup, CAD.GROUP.ASSIGN) or a component
    (App::Part, CAD.COMPONENT.CREATE) only files its members; they are still
    the model. So are the bodies of PREP.SHARE_TOPOLOGY's SharedTopology
    compound, which only mirrors them (BUG-017).

    An App::Link (an assembly occurrence, an imported repeated part) is
    another instance of its source, not a feature built from it (BUG-3462):
    the source stays a body of the model. A link replaces its source only
    when the link itself is consumed, as the hidden tool links of a
    PartDesign Boolean (CAD.BODY.MERGE) are.
    """
    try:
        derived = getattr(parent, "isDerivedFrom", lambda *_: False)
        if derived("App::DocumentObjectGroup") or derived("App::Part"):
            return False
        if _is_shared_topology(parent):
            return False
        if derived("App::Link") or derived("App::LinkElement"):    # an element of a link array is an instance as well
            return any(_consumes(user, parent) for user in getattr(parent, "InList", None) or ())
        if hasattr(parent, "BoundInput"):  # F-21-1: a stand-in uses its input up when the feature on it does
            return obj is parent.BoundInput and any(_consumes(user, parent) for user in parent.InList)
        # PLAN-038 (F-9-1..3, F-9-16): BIM objects that only refer to a wall. A level, a building and a site hold their
        # members; a space is bounded by its walls, a section plane looks at them, a window or door sits in them.
        extended = getattr(parent, "hasExtension", None)
        if (extended and extended("App::GroupExtension") and not derived("Part::BodyBase")
                and not derived("App::LocalCoordinateSystem")):
            return any(obj is o for o in (getattr(parent, "Terrain", None), *getattr(parent, "Additions", ()),
                                          *getattr(parent, "Subtractions", ())))
        if _bim_type(parent) in ("Space", "SectionPlane"):
            return obj is getattr(parent, "Base", None)
        if obj in (getattr(parent, "Hosts", None) or ()):
            return False
        if hasattr(parent, "HoleBase"):  # F-11-28: the drill of a hole stands on the body; the hole uses the body up
            return False
        # BUG-3825/3810: a sketch only rests on its support or projects its edges; the body stays in the model
        if derived("Part::Part2DObject"):
            return False
        # An assembly joint only reads the occurrences it places (BUG-022):
        # counting them consumed hid all six parts of a pipeline on "isolate".
        if hasattr(parent, "JointType") or hasattr(parent, "ObjectToGround"):
            return False
        # CAD.MIRROR adds a mirrored copy; its source stays in the model (BUG-042).
        if getattr(parent, "TypeId", "") == "Part::Mirroring":
            return False
        # BUG-4241: a drawing view or dimension only reads the body it draws; the body stays in the model (Show all
        # left M7's Body hidden because its TechDraw views counted as features built on it); a page still holds
        # its own views and dimensions
        if (str(getattr(parent, "TypeId", "")).startswith("TechDraw::")
                and not str(getattr(obj, "TypeId", "")).startswith("TechDraw::")):
            return False
        # BUG-2504/2508: a feature's record says which inputs its result replaces; a copy or a reference is not one.
        recorded = _record_consumes(parent, obj)
        if recorded is not None:
            return recorded
        # BUG-2487: a revolve's hidden axis binder (an edge, no faces) only reads the edge it binds; its owner
        # stays a body of its own (top level, not an operand CAD.DELETE operands=true takes along).
        if (getattr(parent, "TypeId", "") == "PartDesign::SubShapeBinder"
                and not getattr(getattr(parent, "Shape", None), "Faces", None)):
            return False
        if not hasattr(parent, "ResultPolicy"):
            return not _only_reads(parent, obj)
        target = getattr(parent, "TargetBody", None)
        if any(obj is o for o in getattr(parent, "MoreBodies", None) or ()):  # BUG-5141: joined with the target
            return True
        if obj is target:  # BUG-3581: a New body / component Pull saved with a target only sits beside it
            return str(getattr(parent, "ResultPolicy", "")) in ("join", "cut")
        return (obj is getattr(parent, "Source", None)
                and not getattr(getattr(obj, "Shape", None), "Solids", None))
    except Exception:  # noqa: BLE001 - a half-deleted object: keep the old answer
        return True


def object_consumers(document) -> dict:
    """`{consumed object: [top-level objects built on it]}`.

    A volume region names a whole solid. When a Pull or a Boolean replaces
    that solid, the solid stays in the document as the new feature's operand,
    so "is it still there?" is the wrong question; "what is it part of now?"
    is the right one, and `InList` answers it.
    """
    def pieces(obj) -> list:
        """What `obj` was split into: no link says so, the body's own record does (`result_names.replaced`)."""
        return [p for n in getattr(obj, BODY_LABEL)[1:] if (p := document.getObject(n)) is not None] if replaced(obj) else []

    result = {}
    for obj in getattr(document, "Objects", []) or []:
        try:
            parents = [p for p in getattr(obj, "InList", None) or [] if _consumes(p, obj)] or pieces(obj)
        except Exception:  # noqa: BLE001 - a half-deleted object
            continue
        if not parents:
            continue
        seen, tops, stack = set(), set(), parents
        while stack:
            current = stack.pop()
            name = getattr(current, "Name", None)
            if name is None or name in seen:
                continue
            seen.add(name)
            above = list(getattr(current, "InList", None) or []) or pieces(current)
            if above:
                stack.extend(above)
            elif getattr(getattr(current, "Shape", None), "Solids", None):
                tops.add(name)
        if tops:
            result[obj.Name] = sorted(tops)
    return result


#: {document name: {object name: ((shape hash, face count), ((reference, signature), ...))}}
#: Memo for document_signatures, holding one entry per top-level object.
#:
#: Keyed on the identity of the shape the faces were read from, not on whether
#: anything called recompute. That distinction is the point: recomputes happen
#: at eight call sites across five modules, so a memo invalidated by
#: convention would go stale the first time a ninth was added, and a stale
#: signature silently maps a region onto the wrong face -- which 20.4 rates as
#: worse than declining to map it at all. A shape's hash code covers both its
#: topology and its placement, is stable across a no-op recompute, and changes
#: whenever the shape is rebuilt -- even when it is rebuilt to the same
#: dimensions. It therefore errs towards recomputing a signature that was
#: still good, and never towards reusing one that is not.
_SIGNATURE_CACHE: "dict[str, dict]" = {}

#: Documents tracked at once. Entries are bounded per document by pruning to
#: the live object set on every walk; this bounds the number of documents.
_SIGNATURE_CACHE_DOCUMENTS = 8


def _shape_token(shape, faces):
    """What this shape's faces were read from, or None if that is unknowable.

    `hashCode` is OCCT's, and only a real `Part.Shape` has it: the reconciler's
    own tests drive this function with a stand-in shape that carries faces and
    nothing else. Returning None for those keeps them on the uncached path
    rather than making a memo a precondition for reading a document -- reading
    geometry must not start depending on the object being a particular class.
    """
    try:
        from ..direct.handlers import part_hashes  # noqa: PLC0415

        return (part_hashes(shape), len(faces))
    except Exception:  # noqa: BLE001 - not a shape we can identify; don't cache
        return None


def _signature_cache_for(document) -> dict:
    """The per-object signature memo for `document`, evicting the oldest."""
    name = getattr(document, "Name", None) or ""
    cache = _SIGNATURE_CACHE.get(name)
    if cache is None:
        while len(_SIGNATURE_CACHE) >= _SIGNATURE_CACHE_DOCUMENTS:
            del _SIGNATURE_CACHE[next(iter(_SIGNATURE_CACHE))]
        cache = _SIGNATURE_CACHE[name] = {}
    return cache


def forget_document_signatures(document=None) -> None:
    """Drop memoised signatures for `document`, or for every document.

    Nothing in the normal path needs this -- the memo invalidates itself from
    the shapes. It exists for the case the shape hash cannot see: a document
    closed and a new one opened under the same name, where entries from the
    old one would otherwise be consulted for objects of the new.
    """
    if document is None:
        _SIGNATURE_CACHE.clear()
        return
    _SIGNATURE_CACHE.pop(getattr(document, "Name", None) or "", None)


_COPY_KINDS: dict = {}
_SHARED = {str, int, float, bool, complex, bytes, type(None)}  # grows with the Enum classes met
#: id(live Parameter) -> (live, write stamp, copy) from the last snapshot (BUG-2328); see `_freeze`.
_PARAMETER_COPIES: dict = {}
#: id(live parameters dict) -> (live, (own writes, nested writes), copy, {key: (live, write stamp, copy)}) (BUG-2328).
_PARAMETERS_DICT_COPIES: dict = {}
#: BUG-2328 round 5: id(live registry.built) -> (it, its stamp, the copy, the copy's stamp); reused while both stamps hold.
_BUILT_COPIES: dict = {}
_NESTED_MARK = [None, None]  # names.WRITES and registry.LOST when the last snapshot was taken


def _copy_kind(cls) -> str:
    kind = _COPY_KINDS.get(cls)
    if kind is None:
        if cls in _SHARED or issubclass(cls, Enum):
            kind = "share"
            _SHARED.add(cls)
        elif cls in (dict, list, set, tuple, frozenset):
            kind = cls.__name__
        elif (is_dataclass(cls) and "__slots__" not in cls.__dict__
              and not any(hasattr(cls, hook) for hook in ("__deepcopy__", "__setstate__"))):
            kind = "frozen" if cls.__dataclass_params__.frozen else "object"
        else:
            kind = "deep"
        _COPY_KINDS[cls] = kind
    return kind


def _freeze(state: dict) -> dict:
    """The region table's state as a command found it, for a rollback and the undo record (BUG-2328).

    What `deepcopy` gives, faster: immutable leaves, and tuples, frozensets and frozen dataclasses whose
    contents are all shared, are shared instead of copied; every mutable container and dataclass is a new
    object, aliasing is kept through the memo, and other types go to `deepcopy`. Instance dicts are copied
    without `__setattr__`, so a Parameter copy keeps its stamp, as with deepcopy.
    FOAMCAD_VERIFY_INCREMENTAL=1 compares the copy with `deepcopy` of the same state.

    A Parameter's copy from the previous snapshot is reused while the live object is the one copied, its write
    stamp is unchanged and none of its NameTriple and Bindings was written in place since (`names.DIRTY`); the
    registry's whole `parameters` copy is reused while no Parameter, NameTriple, Binding or the dict itself was
    written (`registry.WRITES_OWN`, `names.WRITES`). With no NameTriple or Binding written, only the keys changed
    and the Parameters written since (`registry.DIRTY_KEYS`, `DIRTY_PARAMETERS`) are copied into a copy of the
    previous dict, so a command that adds or sets one parameter costs one copy, not one lookup per parameter.
    A restored snapshot makes its copies live, so they no longer match `entry[0]` and are copied afresh.
    """
    from ..param import registry as param_registry  # noqa: PLC0415
    from ..revision import persistence  # noqa: PLC0415
    from ..semantic import names  # noqa: PLC0415

    persistence._BINDINGS.add(param_registry.Binding)
    _SHARED.add(SemanticId)  # frozen, an enum and a string: shared like the leaves it holds
    parameter_class, stamped_class = param_registry.Parameter, param_registry._StampedDict
    _COPY_KINDS[stamped_class] = "stamped"
    built_class = param_registry.StampedBuilt
    _COPY_KINDS[built_class] = "built"
    nested = names.WRITES[0]
    writes = (param_registry.WRITES_OWN[0], nested)
    if _NESTED_MARK[0] is not None and nested - _NESTED_MARK[0] == len(names.DIRTY):
        dirty = {id(obj) for obj in names.DIRTY}
    else:  # the first snapshot, or more writes than DIRTY kept: every parameter counts as written
        dirty = None
    names.DIRTY.clear()
    clean = dirty is not None and not dirty
    lost = param_registry.LOST[0]
    changed = (None if _NESTED_MARK[1] != lost else
               {*param_registry.DIRTY_KEYS, *(p.param_id for p in param_registry.DIRTY_PARAMETERS)})
    param_registry.DIRTY_KEYS.clear()
    param_registry.DIRTY_PARAMETERS.clear()
    _NESTED_MARK[:] = [nested, lost]
    previous, reused = _PARAMETER_COPIES, {}
    previous_dicts, reused_dicts = _PARAMETERS_DICT_COPIES, {}
    previous_built, reused_built = _BUILT_COPIES, {}
    memo: dict = {}
    shared = _SHARED

    def copy(value):
        cls = value.__class__
        if cls in shared:
            return value
        key = id(value)
        if key in memo:
            return memo[key]
        kind = _COPY_KINDS.get(cls) or _copy_kind(cls)
        if kind == "dict":
            result = memo[key] = {}
            for k, v in value.items():
                result[k if k.__class__ in shared else copy(k)] = v if v.__class__ in shared else copy(v)
        elif kind == "object":
            if cls is parameter_class:
                stamp = vars(value).get("_stamp")
                entry = previous.get(key)
                if (entry is not None and entry[0] is value and entry[1] == stamp and stamp is not None
                        and dirty is not None and (not dirty or (
                            id(value.names) not in dirty and id(value.binding) not in dirty
                            and not any(id(b) in dirty for b in value.extra_bindings)))):
                    reused[key] = entry
                    result = memo[key] = entry[2]
                    return result
            result = memo[key] = object.__new__(cls)
            vars(result).update({k: v if v.__class__ in shared else copy(v) for k, v in vars(value).items()})
            if cls is parameter_class:
                reused[key] = (value, stamp, result)
        elif kind in ("tuple", "frozenset", "frozen"):
            items = vars(value).values() if kind == "frozen" else value
            if all(v.__class__ in shared for v in items):
                result = value
            else:
                fields = vars(value) if kind == "frozen" else None
                copied = {k: copy(v) for k, v in fields.items()} if fields is not None else [copy(v) for v in value]
                if all(a is b for a, b in zip(copied.values() if fields is not None else copied, items)):
                    result = value
                elif fields is None:
                    result = cls(copied)
                else:
                    result = object.__new__(cls)
                    vars(result).update(copied)
            memo[key] = result
        elif kind == "stamped":
            entry = previous_dicts.get(key)
            if entry is not None and entry[0] is not value:
                entry = None  # a restored snapshot made its copy live: nothing of the old one applies
            if entry is not None and entry[1] == writes:
                result = memo[key] = entry[2]
            elif (entry is not None and clean and changed is not None
                  and all(k.__class__ in shared for k in changed)):
                result, pmap = stamped_class(entry[2]), dict(entry[3])
                for k in changed:
                    if k not in value:
                        dict.pop(result, k, None)
                        pmap.pop(k, None)
                        continue
                    v = value[k]
                    stamp = vars(v).get("_stamp") if v.__class__ is parameter_class else None
                    pentry = pmap.get(k)
                    if pentry is None or pentry[0] is not v or pentry[1] != stamp or stamp is None:
                        pentry = pmap[k] = (v, stamp, v if v.__class__ in shared else copy(v))
                    dict.__setitem__(result, k, pentry[2])
                if list(result) != list(value):  # keep the live dict's order
                    result = stamped_class((k, dict.__getitem__(result, k)) for k in value)
                memo[key] = result
                entry = (value, writes, result, pmap)
            else:
                pmap, previous_map = {}, entry[3] if entry is not None else {}
                items = {}
                for k, v in value.items():
                    if v.__class__ is parameter_class:
                        stamp = vars(v).get("_stamp")
                        pentry = previous_map.get(k)
                        if (pentry is None or pentry[0] is not v or pentry[1] != stamp or stamp is None
                                or dirty is None or (dirty and (
                                    id(v.names) in dirty or id(v.binding) in dirty
                                    or any(id(b) in dirty for b in v.extra_bindings)))):
                            pentry = (v, stamp, copy(v))
                        pmap[k] = pentry
                        items[k if k.__class__ in shared else copy(k)] = memo[id(v)] = pentry[2]
                    else:
                        items[k if k.__class__ in shared else copy(k)] = v if v.__class__ in shared else copy(v)
                result = memo[key] = stamped_class(items)  # dict(...) construction: not a write
                entry = (value, writes, result, pmap)
            reused_dicts[key] = entry
        elif kind == "built":  # BUG-2328 round 5: unchanged (both stamps) -> the previous snapshot's copy
            entry = previous_built.get(key)
            if entry is not None and entry[0] is value and entry[1] == value.stamp and entry[2].stamp == entry[3]:
                result = memo[key] = entry[2]
            else:
                result = memo[key] = built_class(
                    {k if k.__class__ in shared else copy(k): v if v.__class__ in shared else copy(v)
                     for k, v in value.items()})
                entry = (value, value.stamp, result, result.stamp)
            reused_built[key] = entry
        elif kind == "list":
            result = memo[key] = []
            result.extend(v if v.__class__ in shared else copy(v) for v in value)
        elif kind == "set":
            result = memo[key] = {v if v.__class__ in shared else copy(v) for v in value}
        elif kind == "share":
            return value
        else:
            return deepcopy(value, memo)
        return result

    frozen = copy(state)
    _PARAMETER_COPIES.clear()
    _PARAMETER_COPIES.update(reused)  # only the parameters of this snapshot: the memo never outgrows the table
    _PARAMETERS_DICT_COPIES.clear()
    _PARAMETERS_DICT_COPIES.update(reused_dicts)
    _BUILT_COPIES.clear()
    _BUILT_COPIES.update(reused_built)
    if persistence.verify_head_state() and frozen != deepcopy(state):
        raise persistence.HeadStateMismatch("the rollback snapshot differs from deepcopy of the same state")
    return frozen


def member_frames(document):
    """`cad.partdesign.member_frames`, for the packages that import no geometry module (test_layering)."""
    from ..cad.partdesign import member_frames as frames  # noqa: PLC0415 - cad imports this module

    return frames(document)


def document_signatures(document):
    """Every face's geometric signature, keyed as `doc#Object.FaceN`.

    Returns None outside a FoamCAD runtime, or when there is no geometry to
    read, so a caller can tell "nothing to reconcile against" from "an empty
    model". Imported lazily: Contract 7 keeps the adapter out of the Facade.

    Module-level, and shared, because two callers need exactly this and must
    not disagree about it. Reconciliation reads signatures to map a region
    forward; FC7's naming commands *write* them when a region is first given
    members. If naming built its own idea of a signature, a region would be
    stored under one description and looked up under another, and every region
    would be invalidated by the next command -- which is what happened before
    naming attached signatures at all.
    """
    if document is None:
        return None
    try:
        from ..direct.handlers import all_face_info  # noqa: PLC0415
        from ..cad.face_origins import face_origins  # noqa: PLC0415
        from ..semantic.identity import face_extras  # noqa: PLC0415
        from ..semantic.region import GeometricSignature, SurfaceType  # noqa: PLC0415
    except Exception as exc:  # noqa: BLE001 - classified below
        # ISSUE-26: only a missing FoamCAD runtime means "nothing to reconcile".
        # A FoamCAD module that fails to import (a half-copied install, a
        # syntax error) used to land here too, and every command then skipped
        # op lineage silently while regions went stale. That is refused loudly.
        missing = getattr(exc, "name", None) or ""
        if isinstance(exc, ImportError) and missing and not missing.startswith("foamcad"):
            return None
        raise HandlerError(
            "FoamCAD is incompletely installed: its face-signature modules "
            f"failed to import ({type(exc).__name__}: {exc}). Named regions "
            "cannot be reconciled, so the command was refused; rebuild or "
            "reinstall FoamCAD."
        ) from exc

    cache = _signature_cache_for(document)
    signatures = {}
    live = set()
    # Top-level only. A boolean's consumed operands are still in the document
    # with live shapes, and their faces are geometrically identical to the
    # result's -- see top_level_objects for what that did to reconciliation.
    for obj in top_level_objects(document):
        shape = getattr(obj, "Shape", None)
        if shape is None or shape.isNull():
            continue
        faces = shape.Faces
        if not faces:
            continue
        live.add(obj.Name)
        # The whole cost of this walk is all_face_info, and it reads nothing
        # but this one shape. RG6 measured a governed command at 2x its frozen
        # ceiling because two lifecycle stages each walk the entire document
        # and neither knows about the other (naming writes signatures, the
        # reconciler reads them). Rather than have one stage hand its result to
        # the other -- which would make the reconciler read pre-handler
        # geometry -- each object's faces are memoised against the identity of
        # the shape they were read from.
        token = _shape_token(shape, faces)
        entry = cache.get(obj.Name) if token is not None else None
        if entry is not None and entry[0] == token:
            for reference, signature in entry[1]:
                signatures[f"{document.Name}#{obj.Name}.{reference}"] = signature
            continue
        try:
            # BUG-2390: the list read above; a signature reads no smooth edges (RG6: BUG-3630's walk cost 25 %)
            infos = all_face_info(shape, faces=faces, smooth_edges=False)
            references = [info.reference for info in infos]
            built = [
                GeometricSignature(
                    surface_type=SurfaceType(info.surface_type.lower())
                    if info.surface_type.lower() in {s.value for s in SurfaceType}
                    else SurfaceType.OTHER,
                    area=info.area,
                    centroid=info.centroid,
                    normal=info.normal,
                    radius=info.radius,
                    parent_body=obj.Name,
                    # BUG-652: identity evidence rides along, or a reconcile re-sign
                    # overwrites the bbox/mapped name attached when the region was named.
                    bbox=extras[0], mapped_name=extras[1], origins=origins, alone=alone,
                )
                for info, extras, (origins, alone) in zip(
                    infos, (face_extras(shape, r) for r in references), face_origins(obj, shape, references))
            ]
            pairs = tuple(
                (info.reference, signature)
                for info, signature in zip(infos, Facade._with_neighbors(infos, built))
            )
        except Exception:  # noqa: BLE001 - a shape we cannot read is skipped
            # Not cached: a shape that failed to read must be retried, not
            # remembered as having no faces.
            cache.pop(obj.Name, None)
            continue
        if token is None:
            cache.pop(obj.Name, None)
        else:
            cache[obj.Name] = (token, pairs)
        for reference, signature in pairs:
            signatures[f"{document.Name}#{obj.Name}.{reference}"] = signature
    # Objects that are gone, or no longer top-level, must not keep their
    # entries alive: this dict is the only thing holding them.
    for stale in [name for name in cache if name not in live]:
        del cache[stale]
    return signatures or None


def _is_stale(obj) -> bool:
    state = getattr(obj, "State", None) or ()
    return "Touched" in state or "Invalid" in state


def _apply_undo_depth(document) -> None:
    """BUG-242: see ``foamcad.cad.undo_depth`` (the FoamCAD preference read lives in the adapter)."""
    if not hasattr(document, "MaxUndoStackSize"):
        return
    from ..cad.undo_depth import apply_undo_depth  # noqa: PLC0415

    apply_undo_depth(document)


def _stale_names(document) -> set:
    """Objects already awaiting a recompute, or broken, before a command."""
    objects = getattr(document, "Objects", ()) or ()
    try:
        # BUG-2328: with nothing touched (Document.isTouched, a C++ loop) only the broken ones are stale, and
        # isValid() answers that without building each object's State list
        if not document.isTouched():
            return {o.Name for o in objects if not o.isValid()}
    except AttributeError:  # a test double
        pass
    return {o.Name for o in objects if _is_stale(o)}


def bodies_in_error(document) -> frozenset:
    """The objects that are in error or made from one that is: their shape is an old one or a stand-in."""
    broken = [o for o in getattr(document, "Objects", ()) or ()
              if hasattr(o, "isValid") and not o.isValid() and not getattr(o, "Suppressed", False)]  # it hands its base on
    return frozenset(name for o in broken
                     for name in (o.Name, *(user.Name for user in getattr(o, "InListRecursive", ()) or ())))


class HandlerError(RuntimeError):
    """A handler failed. The Facade converts this into a rollback."""


#: BUG-2496: the length parameters through which a command is given a tolerance (a gap to close or merge).
GIVEN_TOLERANCE_KEYS = ("tolerance", "merge_gap", "close_gaps", "close_gap", "gap_close")


def given_tolerance(params) -> float:
    """The largest tolerance (mm) ``params`` give the command; 0 when none."""
    from ..cad.units import to_mm  # noqa: PLC0415

    given = 0.0
    for key in GIVEN_TOLERANCE_KEYS:
        try:
            given = max(given, to_mm(params[key]))
        except Exception:  # noqa: BLE001 - absent, or not a length (a camera's tolerance)
            pass
    return given


def tolerance_refusal(command_id, label, fault, given, carried=0.0) -> str:
    """The BUG-2474 refusal of *label*'s tolerance *fault*. BUG-3721: a Combine with a Merge gap (*given* mm) whose
    fused result carries a tolerance past the rule is said as a gap too large for the bodies, not as the tolerance
    numbers and a repair operation the user never ran."""
    command_id = str(command_id or "")
    if given > 0.0 and command_id.startswith(("DIRECT.COMBINE", "CAD.BOOLEAN")):
        return (f"{command_id}: a Merge gap of {given:g} mm is too large for these bodies: {label} would not be a "
                f"clean solid. A Merge gap only "
                f"closes small gaps between faces that nearly touch: move the bodies so they touch or overlap, or "
                f"use a smaller gap; nothing was committed.")
    if given > 0.0 and carried > given and command_id.startswith("PREP."):
        # D-B049-2: a repair whose result carries more than its Working tolerance: name the field and a value that
        # passes (the carried tolerance rounded up at its second figure: 0.0200001 -> 0.021)
        import math  # noqa: PLC0415

        step = 10.0 ** (math.floor(math.log10(carried)) - 1)
        enough = round(math.floor(carried / step + 1.0) * step, 12)
        return (f"{command_id}: {label} {fault}; nothing was committed. Raise Working tolerance to {enough:g} mm "
                f"(it is {given:g} mm) and run it again.")
    return f"{command_id}: {label} {fault}; nothing was committed."


#: BUG-3737/3971: direct edits whose commit must change something; a Move or Pull that left every body it touched
#: where and as it was is undone and reported as "no change" (D20: a note, no undo step) instead of committing an
#: empty step.
_NOOP_REFUSED = ("DIRECT.MOVE", "DIRECT.PULL")


def _same_place(before, after) -> bool:
    try:
        return bool(before.Placement.isSame(after.Placement, 1e-9))
    except Exception:  # noqa: BLE001 - a placement without isSame (a stand-in): compare as values
        return before.Placement == after.Placement


def _same_vertices(before, after) -> bool:
    """BUG-4000: whether every vertex of *after* lies on a vertex of *before* and the counts match. Volume, area,
    face count and bounding box do not change when a hole or boss moves inside a plate, so those alone read a moved
    feature as "no change". A shape without Vertexes (a stand-in) is not judged here."""
    try:
        points_before = [v.Point for v in before.Vertexes]
        points_after = [v.Point for v in after.Vertexes]
        diagonal = float(before.BoundBox.DiagonalLength)
    except Exception:  # noqa: BLE001 - a stand-in without vertices: the other tests decide
        return True
    if len(points_before) != len(points_after):
        return False
    tol = 1e-6 * max(1.0, diagonal)
    cells: dict = {}
    for p in points_before:
        cells.setdefault((round(p.x / tol), round(p.y / tol), round(p.z / tol)), []).append(p)
    for p in points_after:
        kx, ky, kz = round(p.x / tol), round(p.y / tol), round(p.z / tol)
        if not any((q - p).Length <= tol
                   for dx in (-1, 0, 1) for dy in (-1, 0, 1) for dz in (-1, 0, 1)
                   for q in cells.get((kx + dx, ky + dy, kz + dz), ())):
            return False
    return True


def noop_refusal(command_id, pairs) -> str:
    """BUG-3737/3971: the refusal of a Move or Pull whose every touched body, ``(label, shape before, shape after)``
    in *pairs*, came out geometrically identical and in the same place; "" when anything changed or a pair cannot
    be judged (no shape before or after)."""
    command_id = str(command_id or "")
    if not command_id.startswith(_NOOP_REFUSED) or not pairs:
        return ""
    for _label, before, after in pairs:
        if before is None or after is None or before.isNull() or after.isNull():
            return ""
        if not (params_contract._same_geometry(before, after) and _same_place(before, after)
                and _same_vertices(before, after)):
            return ""
    labels = ", ".join(label for label, _before, _after in pairs)
    return (f"{command_id}: No change: {labels} would be exactly as before (same shape and place), so nothing was "
            f"committed. Give a non-zero distance or angle, or pick a face the tool can move.")


def region_sync_no_change(source, created, pairs) -> str:
    """BUG-3737/3971 (R739): the D20 note of a CAD.SKETCH.REGION.SYNC that leaves the regions of sketch *source* as
    they were: it created nothing and each region it updated, ``(label, shape before, shape after)`` in *pairs*,
    is geometrically the same and in the same place (no pairs: no closed profile, nothing to update). Leaving a
    sketch with no edit runs this sync, and it must add no undo step. "" when anything changed."""
    if created:
        return ""
    for _label, before, after in pairs:
        if before is None or after is None or before.isNull() or after.isNull():
            return ""
        if not (params_contract._same_geometry(before, after) and _same_place(before, after)
                and _same_vertices(before, after)):
            return ""
    return f"CAD.SKETCH.REGION.SYNC: No change: the regions of {source} are as they were, so nothing was committed."


@dataclass
class HandlerContext:
    """What a handler is given.

    Handlers receive the draft revision, the region table, and the document to
    mutate -- and nothing else. They cannot reach the journal, the graph, or
    the head, so a handler cannot commit, cannot advance the head, and cannot
    skip reconciliation. Those are the Facade's job, and a handler that cannot
    reach them cannot forget them.

    `document` is typed as Any because it is a FoamCAD document, and this
    module must stay importable without FoamCAD (Contract 7). It is None in
    tests that exercise the lifecycle rather than geometry.
    """

    command: Command
    revision: Revision
    regions: RegionTable
    policy: ModePolicy
    document: Any = None
    dry_run: bool = False

    #: What the handler knows about which old subelement became which new ones,
    #: as {old_ref: [new_refs]}. This is rungs 1-2 of the 12.13 ladder, and it
    #: is the only evidence strong enough to auto-accept a critical region -- a
    #: statement about what the operation did, rather than an inference from
    #: what the result looks like. A handler that can fill this in should.
    lineage: dict = None  # type: ignore[assignment]

    created: list[EntityRef] = None  # type: ignore[assignment]
    modified: list[EntityRef] = None  # type: ignore[assignment]
    deleted: list[EntityRef] = None  # type: ignore[assignment]
    impacts: list[SemanticImpact] = None  # type: ignore[assignment]
    artifacts: list[OperationArtifact] = None  # type: ignore[assignment]
    warnings: list[str] = None  # type: ignore[assignment]
    #: Seconds per phase (SM-03), e.g. recompute_s / validity_s from `_recompute`.
    timings: dict = None  # type: ignore[assignment]
    #: Set by CAD.BATCH (SM-01b) for a sketch edit whose rebuild waits for the
    #: batch's next dependency barrier: `_recompute` appends the object here
    #: instead of recomputing. None outside a batch.
    deferred: list | None = None
    #: CAD.BATCH: {object: the command of the step that made it}, for `result_names.command_of`.
    made_by: dict | None = None
    #: A step of CAD.BATCH: a later step may still move or change what this one makes.
    in_batch: bool = False
    #: The tolerance (mm) the operation ran with when that is not the request's own (round 15: SHARE_TOPOLOGY's
    #: auto_tolerance estimate); the tolerance commit rule allows it like a requested one (`given_tolerance`).
    given_tolerance_mm: float = 0.0
    #: A worker's validated result for this command (`foamcad.offload.PrecomputedResult`), set only
    #: by `Facade.execute_precomputed`. A handler that understands it installs the shape instead of
    #: computing it; one that does not simply ignores it.
    precomputed: Any = None
    #: BUG-4232: a handler that found the request already met (a Move or Place to where the part is) sets its D20
    #: note here; the command is then undone and reported as "no change", with no undo step.
    no_change: str = ""
    #: BUG-5054: features that built before this command and may fail in its rebuild through no fault of the edit
    #: (`cad.feature_repair.excuse_lost`): they do not refuse it, and each that fails is named in a warning.
    at_risk: set = None  # type: ignore[assignment]
    #: BUG-5115: the links that were gone before this command, when a body of the document has wrong element names.
    gone_before: set = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        self.created = []
        self.modified = []
        self.deleted = []
        self.impacts = []
        self.artifacts = []
        self.warnings = []
        self.timings = {}
        self.at_risk = set()
        if self.lineage is None:
            self.lineage = {}

    def add_time(self, key: str, seconds: float) -> None:
        self.timings[key] = self.timings.get(key, 0.0) + seconds


class Handler(Protocol):
    """A geometry operation. Called only between RUNNING and RECOMPUTING."""

    def __call__(self, ctx: HandlerContext) -> None: ...


class LifecycleTrace:
    """Records the states a command passed through, enforcing 15.2.

    Contract A.2 rule 1 says no state may be skipped. Rather than trusting the
    dispatcher's control flow to be right forever, every transition is checked
    against the transition table.
    """

    def __init__(self) -> None:
        self._states: list[LifecycleState] = [LifecycleState.REQUESTED]

    @property
    def current(self) -> LifecycleState:
        return self._states[-1]

    @property
    def history(self) -> tuple[LifecycleState, ...]:
        return tuple(self._states)

    def to(self, state: LifecycleState) -> LifecycleState:
        if not can_transition(self.current, state):
            raise LifecycleViolation(
                f"illegal lifecycle transition {self.current.value} -> {state.value}. "
                f"Master Plan 15.2 fixes the command lifecycle; no state may be skipped."
            )
        self._states.append(state)
        return state


#: Operations that change only how the model is shown. An open review blocks
#: publication, but it does not make these fail (BUG-020).
DISPLAY_ONLY_OPERATIONS = frozenset({"CAD.VISIBILITY.SET", "CAD.VISIBILITY.FACES", "CAD.APPEARANCE.SET",
                                     "CAD.DISPLAY.SET", "CAD.CAMERA.SET", "CAD.CAMERA.DELETE",
                                     "CAD.CAMERA.SOLVE",
                                     # PLAN-028: the display scene (settings, lights, grid) is display state
                                     "CAD.SCENE.ENSURE", "CAD.SCENE.SET", "CAD.SCENE.RESET", "CAD.SCENE.LIGHT.ADD",
                                     "CAD.SCENE.LIGHT.SET", "CAD.SCENE.LIGHT.DELETE", "CAD.SCENE.RIG",
                                     "CAD.SCENE.GRID.SET"})


def _undone_or_redone(entry) -> tuple[str, set[str] | None]:
    """("Undo" or "Redo", the objects whose Visibility alone it changed) for Edit > Undo / Redo, (.., None) for
    DOC.HISTORY.UNDO / REDO, and ("", None) for every other journal entry."""
    if entry.command_id in ("DOC.HISTORY.UNDO", "DOC.HISTORY.REDO"):
        return ("Undo" if entry.command_id.endswith("UNDO") else "Redo") if entry.status == "COMMITTED" else "", None
    if entry.command_id == "OBSERVER.DETECTED_CHANGE":
        kind = str(entry.source).rpartition(": ")[2]
        changes = (entry.params or {}).get("changes") or ()
        if kind in ("Undo", "Redo") and all(
                str(c).startswith("property_changed(") and str(c).endswith("): Visibility") for c in changes):
            return kind, set(entry.modified)
    return "", None


def _newest_isolate(entries) -> tuple[Any, list[str]]:
    """The newest isolate in the journal `entries` that was not undone, and what it hid and nobody showed since
    (BUG-5066): the journal only grows, so an undone step stays in it with an entry for the undo behind it."""
    steps, undone = [], []
    for entry in entries:
        if entry.command_id == "CAD.VISIBILITY.SET":
            names = [ref.split(":", 1)[1] for ref in entry.modified if ref.startswith("object:")]
            if entry.status == "COMMITTED" and names:
                steps.append((entry, names))
                undone.clear()
            continue
        kind, changed = _undone_or_redone(entry)
        source, target = (steps, undone) if kind == "Undo" else (undone, steps)
        if kind and source:
            step, names = source[-1]
            if changed.intersection(names) if changed is not None else step.revision == (
                    entry.expected_revision if kind == "Undo" else entry.revision):
                target.append(source.pop())
    shown = set()
    for entry, names in reversed(steps):
        params = entry.params or {}
        if params.get("isolate"):
            shown.update(str(name) for name in params.get("objects") or ())
            return entry, [name for name in dict.fromkeys(names) if name not in shown]
        if params.get("visible", True):
            shown.update(names)
    return None, []


def isolate_hidden(entries) -> list[str]:
    """The objects the newest isolate in the journal `entries` hid and nobody showed since (BUG-2782, BUG-5066).

    The isolation state is the document's facade journal, the one record every route writes to: the Isolate
    button, MCP ``CAD.VISIBILITY.SET isolate=true`` and a script all leave the same entry, and it is saved with
    the document. The isolate's ``modified`` objects minus the ones it showed (its ``objects``) are what it hid.
    """
    return _newest_isolate(entries)[1]


def still_isolated(doc, names, entries=()) -> list[str]:
    """Of `names` (what the newest isolate in the journal `entries` hid), the ones still hidden that Exit Isolation
    shows again.

    BUG-5040: a boolean's operand the isolate hid was on the screen before (BUG-4586: the user showed it), so it
    comes back like every other object; an operand that was hidden is not in `names`. What a feature made since the
    isolate consumed stays hidden (BUG-3073).
    """
    still, made_since = [], None
    for name in names:
        obj = doc.getObject(name)
        if obj is None or getattr(obj, "Visibility", True):
            continue
        consumers = [p.Name for p in getattr(obj, "InList", None) or () if _consumes(p, obj)]
        if consumers and made_since is None:
            made_since, isolate = set(), _newest_isolate(entries)[0]
            for entry in reversed(list(entries)):
                if entry is isolate:
                    break
                made_since.update(entry.created)
        if any("object:" + consumer in made_since for consumer in consumers):
            continue
        still.append(name)
    return still

#: Geometry analyses: on success they report, and create no revision or Undo
#: entry (BUG-121). One that does report a model change commits as usual.
READ_ONLY_OPERATIONS = frozenset({
    "CAD.MEASURE", "CAD.CURVATURE", "CAD.CURVE.ANALYZE",
    "CAD.SURFACE.CONTINUITY", "CAD.SURFACE.DEVIATION",
    "CAD.COMPARE.BODIES", "CAD.ANALYZE.DRAFT",  # FT-17/18: reports, changes nothing
    # BUG-543: the stored report is a hidden, non-transacted document property, so a run
    # adds no Undo entry and has no business adding a revision.
    "CAD.ANALYZE.CONTINUITY",
    "CAD.ASSEMBLY.CONFIG.LIST",
    "CAD.RELATION.LIST",  # BUG-2498: reports the relations and whether each holds
    # BUG-2628: the Check References preview runs (in a worker) as a read, not as a dry run on the GUI thread
    "SEMANTIC.REFERENCES.CHECK",
    "CAD.CAMERA.GET", "CAD.CAMERA.RENDER",  # read a camera / write a PNG outside the model
    "CAD.SKETCH.STATUS",  # BUG-513: a sketch's degrees of freedom, read only
    # MCP plan P3: Recompute with nothing touched changes nothing.
    "DOC.RECOMPUTE",
    # BUG-1862: Auto-Prep on a body with nothing to repair creates, modifies and deletes nothing, so
    # it must not advance the head (the gate below only fires when the handler changed nothing).
    "PREP.AUTO",
    # BUG-1804: a study restores the model after every point and reports no modification, so a finished
    # run is a read: no revision, and the transaction (which only holds the restore writes) is aborted.
    "PARAM.STUDY.RUN",
    # BUG-2823 (D6): reports and suggestions that change nothing; one that does change the model still commits.
    "SEM.VALIDATE", "SEM.REVIEW.LIST", "SEM.SUGGEST_NAMES", "PREP.ANALYZE", "CFD.DETECT_OPENINGS",
    "PARAM.COMPARE", "PARAM.EDIT.BEGIN", "PARAM.EDIT.COMMIT", "PARAM.EDIT.CANCEL", "CAD.ASSEMBLY.DOF", "CAD.ASSEMBLY.JOINT.QUERY", "CAD.ASSEMBLY.MATEREF.LIST",
    "CAD.CONTEXT.WHERE_USED", "CAD.LAYOUT.WHERE_USED",
    # BUG-1570: writing an exchange copy changes no model state. Do not hide
    # the next modeling undo behind an empty export transaction/revision.
    "DOC.EXPORT.STEP", "DOC.EXPORT.IGES", "DOC.EXPORT.BREP", "DOC.EXPORT.STL",
    "DOC.EXPORT.OBJ", "DOC.EXPORT.3MF", "DOC.EXPORT.PLY", "DOC.EXPORT.GLTF",
    # BUG-2872: a drawing sheet written to a file is the same: no Undo step, no revision.
    "DRAWING.EXPORT.PDF", "DRAWING.EXPORT.SVG", "DRAWING.EXPORT.DXF", "DRAWING.EXPORT.DWG",
    # BUG-4279: an IFC export that stores no new id or class on the objects (persist off, or a re-export) is a
    # file write too; one that does store them still commits its one Undo step.
    "PUB.IFC_EXPORT",
    # BUG-2854: a Remap that maps every region onto itself changes nothing (one that does still commits).
    "SEM.REMAP",
    # PLAN-034 R4b: a search of the material library
    "CAD.MATERIAL.LIST",
    # BUG-4719: writes a material file in the user's own folder, outside the model
    "CAD.MATERIAL.USER.SET",
    # M7 D-B045-4/D-B046-1/D-B044-3: reports that change nothing (one that makes a body still commits)
    "CAD.INTERFERENCE", "CAD.CLEARANCE", "CAD.WALL_THICKNESS", "CAD.SURFACE.TOLERANCE",
    # D-B027-4: a comparison of revisions is a read; it added a revision of its own, so every Compare lengthened
    # the revision lists it compares
    "DOC.REVISION.COMPARE",
    # D-B036-1: the publish gate's report; every run moved the head to a new revision and marked the model changed
    "PUB.VALIDATE_PACKAGE",
    # D-B037-3: hands the saved file to FoamMesh; it committed a revision right after the save, so the document
    # just saved was marked changed again
    "PUB.FOAMMESH_HANDOVER",
    # BUG-4764: reports, pick previews and files written outside the model; each moved the head and so cleared Redo.
    # The PUB.* writers that record their revision in the file stay out, as does DIRECT.SELECT.RULE (BUG-2641).
    "CAD.ASSEMBLY.MASS", "CAD.ASSEMBLY.BOM", "CAD.ASSEMBLY.INTERFERENCE", "CAD.ASSEMBLY.MATE.INFER",
    "SEM.FIND_UNASSIGNED", "SEM.DETECT_OVERLAP", "SEM.RULE.EVALUATE", "SEM.REGIONS.EXPORT_CSV",
    "SEM.SELECT_ADJACENT",  # one that saves the selection (save_as) still commits
    "DIRECT.SELECT", "CFD.INTERFACE_REPORT", "PARAM.STUDY_CONTRACT", "PUB.FOAMMESH_MEASURE", "DOC.REFERENCES.QUERY",
    "DOC.PACK_AND_GO", "CAD.ASSEMBLY.EXPORT", "CAD.SPREADSHEET.EXPORT", "SKETCH.EXPORT.DXF", "DRAWING.PRINT",
})

#: Read-only operations that write an external file: journaled with their idempotency key (BUG-1570, BUG-2872).
EXTERNAL_EXPORT_PREFIXES = ("DOC.EXPORT.", "DRAWING.EXPORT.", "PUB.IFC_EXPORT")


#: Operations that refresh derived state and are never an Undo step or a revision of their own, even when they
#: rebuild objects (BUG-2260): the deferred recompute after a native command (Part_Cut ...) belongs to that
#: command's single Undo step, which the stock command already committed. Nothing is written to a transaction,
#: so Undo undoes the command, and the rebuilt shapes follow from its restored inputs.
NO_UNDO_OPERATIONS = frozenset({"DOC.RECOMPUTE",
                                # PLAN-028 B2: they open and close the edit's undo group, and are no step themselves
                                "PARAM.EDIT.BEGIN", "PARAM.EDIT.COMMIT", "PARAM.EDIT.CANCEL"})


#: Undo-menu names where the operation id reads badly (TI-F-013, TI-A-28).
_UNDO_LABELS = {
    "PARAM.REGENERATE": "Generate Variant",
    "CAD.SKETCH.CREATE": "New Sketch",
    "CAD.SKETCH.REGION.SYNC": "Sketch Regions",
    "CAD.SKETCH.DISCARD_EMPTY": "Discard Empty Sketch",
    "WORKFLOW.RUN": "Workflow",
    "PREP.SEW": "Stitch",  # D-B050-2: the Repair tool is Stitch; Sew is the Surface tool (CAD.SURFACE.SEW)
    "DOC.REVISION.CREATE": "Mark Revision",  # M7 D-B027-2: the tool's name in the Compare Revisions lists
    # M7 D-B029-5: one result, one name: the panel runs EXTRACT_PREPARED, an agent EXTRACT_INTERNAL
    "CFD.EXTRACT_PREPARED": "Volume Extract",
    "CFD.EXTRACT_INTERNAL": "Volume Extract",
    # M7 D-B030-3: the ribbon's names, as the panels read
    "CFD.BAFFLE_DEFINE": "Baffle/Membrane",
    "CFD.OVERSET_REGION": "Overset Volume",
    "CFD.CHT_SPLIT": "CHT Contact",
}


class _NamesBefore:
    """BUG-4528: the object names a watched document had before a command, as a membership test: every live object
    but those the command created (`ShapesBefore.new`), so the headless hide and result-naming passes after each
    command do not list the whole document (their cost grew with it: BUG-2328 bar). Asked only about live objects."""

    __slots__ = ("created",)

    def __init__(self, created) -> None:
        self.created = created

    def __contains__(self, name) -> bool:
        return name not in self.created

    def __sub__(self, names) -> "_NamesBefore":
        return _NamesBefore(set(self.created) | set(names))

    def objects(self, document) -> list:
        """The live objects the command created, in document order (as a scan of Document.Objects lists them)."""
        found = [document.getObject(name) for name in self.created]
        return sorted((o for o in found if o is not None), key=lambda o: o.ID)


#: Batch steps that only tidy around the step a batch is for (a re-edit deletes the old result and renames the new).
_BATCH_HELPERS = frozenset({"CAD.DELETE", "CAD.OBJECT.RENAME"})


def batch_named_after(operations) -> str:
    """M7 D-B051-2: the operation a CAD.BATCH is named after in Undo and the status line: its last step other than a
    delete/rename helper (Insert part's first placement, CREATE + INSERT, reads "Assembly Insert", not "Batch")."""
    operations = [str(o) for o in operations or () if o]
    main = [o for o in operations if o not in _BATCH_HELPERS]
    return (main or operations or ["CAD.BATCH"])[-1]


#: M7 D-B054-10: a toggle operation whose "off" call is named apart in Undo: id -> (flag, its name when False).
_UNDO_OFF_LABELS = {
    "CAD.ASSEMBLY.SUPPRESS.COMPONENT": ("suppressed", "Assembly Restore Component"),
}


def undo_label_for(command_id: str, params=None) -> str:
    """`undo_label`, with a toggle's "off" call named apart: Suppress component with ``suppressed: false`` reads
    "FoamCAD: Assembly Restore Component", not the same "Assembly Suppress Component" as hiding (pure)."""
    off = _UNDO_OFF_LABELS.get(command_id)
    if off is not None and (params or {}).get(off[0], True) is False:
        return f"FoamCAD: {off[1]}"
    return undo_label(command_id)


def undo_label(command_id: str) -> str:
    """The name Edit > Undo shows for a command: words, not an operation id.

    ``CAD.PATTERN.LINEAR`` reads "FoamCAD: Pattern Linear"; the family prefix
    is dropped because the menu already says what kind of thing it undoes.
    """
    label = _UNDO_LABELS.get(command_id)
    if label is None:
        parts = command_id.split(".")
        words = parts[1:] if len(parts) > 1 else parts
        label = " ".join(w.replace("_", " ").title() for w in words)
    return f"FoamCAD: {label}"


class Facade:
    """The single mutation authority for FoamCAD-owned automation (3.5, 15.1)."""

    def __init__(
        self,
        *,
        graph: RevisionGraph,
        regions: RegionTable,
        capabilities: CapabilityRegistry,
        journal: OperationJournal | None = None,
        policy: ModePolicy | None = None,
        document: Any = None,
    ):
        self._graph = graph
        self._document = document
        self._regions = regions
        # A table read from a file carries the document name it was saved
        # under; this document may have opened under another (TD-L3-001).
        regions.bind_document(getattr(document, "Name", "") or "")
        self._capabilities = capabilities
        # `journal or OperationJournal()` would be wrong: OperationJournal
        # defines __len__, so a caller's *empty* journal is falsy and would be
        # silently replaced by a throwaway -- leaving the document's audit trail
        # permanently empty. Test explicitly against None.
        self._journal = OperationJournal() if journal is None else journal
        # BUG-020: each committed revision's blocking findings, by revision, so
        # a later command can tell an open review from one it caused. Kept
        # rather than re-validated: `published_regions` is not per revision, so
        # validating the parent after the command would see the child's regions.
        self._blocking_by_revision: dict = {}
        self._policy = default_policy() if policy is None else policy
        self._handlers: dict[str, Handler] = {}
        # The names the document had before this Facade first recorded any;
        # what an Undo past the first record must return to.
        self._semantic_origin: str | None = None
        # ADR-MCP-002: the undo label of each revision this Facade committed
        # with a FoamCAD undo step, and the steps DOC.HISTORY.UNDO took back
        # (newest last). See foamcad.facade.history.
        self._undo_steps: dict = {}
        self._redo_steps: list = []
        #: Set for the duration of `execute_precomputed` only (owner thread).
        self._precomputed: Any = None
        #: PLAN-019 P3: the `foamcad.sched.Scheduler` that runs `submit`ted commands off this thread, or None
        #: (then `submit` runs the command inline, exactly like `execute`).
        self.scheduler: Any = None

    # -- registry -------------------------------------------------------

    def register(self, command_id: str, handler: Handler) -> None:
        """Bind a handler to an artifact-1 operation ID.

        The operation must exist in the capability matrix. A handler for an
        unlisted operation would be a command with no declared geometry class,
        automation safety, or corpus -- which 6.8 forbids shipping.
        """
        if command_id not in self._capabilities:
            raise ValueError(
                f"cannot register handler for {command_id!r}: it is not in the "
                f"capability matrix. Add a row to capability-assurance-matrix.csv "
                f"first (6.8)."
            )
        self._handlers[command_id] = handler

    def footprint(self, command: Command):
        """What `command` reads and writes on this document (PLAN-019 4.1); `execute` ignores it."""
        from .footprint import footprint  # noqa: PLC0415 - only the scheduler asks
        return footprint(command.command_id, command.params, self._document)

    @property
    def journal(self) -> OperationJournal:
        return self._journal

    @property
    def head(self) -> SemanticId:
        return self._graph.head

    @property
    def document(self) -> Any:
        return self._document

    # -- queries (Contract A.6) -----------------------------------------

    def capabilities(self) -> CapabilityRegistry:
        """15.9 / 15.6: clients discover availability rather than hardcoding it."""
        return self._capabilities

    def validation(self, revision: SemanticId) -> ValidationReport:
        # Publication stage on purpose. This answers "is this revision
        # publishable?", so it must apply 12.16 in full -- the authoring
        # relaxation belongs only to the per-command gate inside execute(),
        # where unfinished work must not be mistaken for wrong work. A read
        # model that quietly relaxed the gates would report green over a
        # package the publisher will refuse.
        return validate_publication(self._regions, revision, require_fluid_volume=False,
                                    frames=member_frames(self._document))

    def feature_tree(self):
        """The parametric feature browser read model (15.9, 7.7).

        Read-only, so it is a query rather than a command. The GUI renders what
        this returns instead of walking doc.Objects itself, which would be a
        second implementation of the same logic living in the GUI (3.5).
        """
        if self._document is None:
            raise ValueError("no document is bound to this Facade")
        from ..cad.browser import build  # noqa: PLC0415

        return build(self._document)

    def named_regions(self) -> list[dict]:
        """The Named Regions panel read model (15.9, 12.10).

        One row per region, with the columns 12.10 asks the panel to show,
        against the head revision. A query, like feature_tree: the panel
        renders this instead of reaching into the region table, so the GUI
        never holds a second opinion about what a region is (3.5).
        """
        from ..semantic import foammesh_defaults  # noqa: PLC0415

        head = self._graph.head
        rows = []
        for region in self._regions.regions.values():
            membership = self._regions.memberships.get((region.sem_id, head))
            members = sorted(str(member) for member in membership.members) if membership else []
            sides = {}
            if region.sem_id.kind.value == "surfreg":
                # the person's patch type (None: the role's default) and the one FoamMesh gets (None: from its pair)
                sides = {"patch_type": region.mesh_patch_type,
                         "effective_patch_type": foammesh_defaults.patch_type_for(region, self._regions)}
            if region.pair is not None:
                # An interface holds no faces of its own: its members are its
                # two sides' faces. Reporting none left Interface X-Ray and
                # the panel with nothing to show (TD-L6-004).
                sides = {"side_a": str(region.pair.side_a), "side_b": str(region.pair.side_b)}
                faces = set(members)
                for side in region.pair.sides:
                    side_membership = self._regions.memberships.get((side, head))
                    if side_membership is not None:
                        faces.update(str(member) for member in side_membership.members)
                members = sorted(faces)
            rows.append(
                {
                    "sem_id": str(region.sem_id),
                    "kind": region.sem_id.kind.value,
                    "display_name": region.display_name,
                    "export_name": region.export_name,
                    "role": region.role.value,
                    "critical": region.is_critical,
                    "published": region.is_published,
                    "intent": region.intent.value,
                    "review_state": region.review_state.value,
                    "locked": region.locked,
                    "color": list(region.color) if region.color else None,
                    "member_count": len(members),
                    "members": members,
                    "membership_status": (
                        membership.status.value if membership else "absent"
                    ),
                    **sides,
                }
            )
        rows.sort(key=lambda r: (r["kind"], r["display_name"]))
        return rows

    def selection_sets(self) -> list[dict]:
        """Saved-selection rows for the Named Regions manager (12.7, 15.9).

        The rules library is optional document state.  Reading the panel must
        never create it, so a document with no saved selections simply returns
        an empty list.
        """
        from ..semantic.rules import RuleLibrary  # noqa: PLC0415

        library = getattr(self._regions, "selections", None)
        if not isinstance(library, RuleLibrary):
            return []
        rows = []
        for name, selection in sorted(library.selections.items()):
            rows.append(
                {
                    "sem_id": str(selection.selection_id or ""),
                    "display_name": name,
                    "export_name": name,
                    "role": f"selection/{selection.mode.value}",
                    "member_count": len(selection.members),
                    "members": list(selection.members),  # F-11-23: what a click on the row selects
                    "review_state": "current",
                    "locked": False,
                    "color": None,
                    "parent_volume": None,
                    "mapping_confidence": None,
                }
            )
        return rows

    def unassigned_faces(self) -> list[str]:
        """External faces absent from the published surface partition.

        This is the read-side equivalent of ``SEM.FIND_UNASSIGNED``.  It uses
        the same publication validator but does not execute a command, advance
        the revision, open a transaction, or journal a panel refresh.
        """
        if self._document is None:
            return []

        excluded_intents = {
            "excluded",
            "construction_only",
            "intermediate_tool",
            "suppressed",
        }
        excluded = set()
        for region in self._regions.regions.values():
            if region.intent.value not in excluded_intents:
                continue
            membership = self._regions.memberships.get((region.sem_id, self.head))
            if membership is not None:
                excluded.update(
                    ref.object_name for ref in membership.members if not ref.subelement
                )

        faces = set()
        for obj in boundary_objects(self._document, self._regions, self.head):
            if obj.Name in excluded:
                continue
            shape = getattr(obj, "Shape", None)
            if shape is None or getattr(shape, "isNull", lambda: True)():
                continue
            for index in range(1, len(getattr(shape, "Faces", ())) + 1):
                faces.add(
                    TopologicalEntityRef(
                        obj.Name, f"Face{index}", self._document.Name
                    )
                )
        if not faces:
            return []
        report = validate_publication(
            self._regions,
            self.head,
            required_external_faces=faces,
            require_fluid_volume=False,
            frames=member_frames(self._document),
        )
        return sorted(
            finding.entity
            for finding in report.findings
            if finding.finding_id == "PARTITION.UNASSIGNED_FACE"
        )

    def parameters(self) -> list[dict]:
        """The Parameters panel read model (15.9, 14.2).

        One row per registered parameter, carrying 14.2's metadata in full --
        type, unit, range, formula, binding, impact, and the stable param_id
        identity travels by (12.18). The same rows PARAM.STUDY_CONTRACT puts
        under its `parameters` key, sorted the same way, because they are the
        same registry read.

        It exists because reading them through that command was wrong in a way
        worth naming: STUDY_CONTRACT is a *command*. Refreshing the Parameters
        dock branched a revision, opened a document transaction, wrote a
        journal entry, and advanced the head -- so a user who opened the panel
        three times had a revision graph claiming they had done three things.
        15.9 gives the Facade a read side precisely so that asking a question
        is not an act, and `named_regions()` above is the same shape for the
        same reason.

        Read-only down to the attribute. A document in which no parameter was
        ever registered has no registry, and this returns [] rather than
        attaching one: creating state to answer a question is the side effect
        this method exists to remove, not a smaller version of it.
        """
        # Local import: `param.handlers` imports this module, so the package
        # cannot be imported at the top of it. Same reason `feature_tree`
        # reaches for `cad.browser` here rather than above.
        from ..param.registry import registry_of  # noqa: PLC0415

        registry = registry_of(self._regions)
        if registry is None:
            return []
        rows = [parameter.to_dict() for parameter in registry.parameters.values()]
        pending = registry.pending()
        for row in rows:
            if row.get("export_name") in pending:
                # BUG-2478: set but not regenerated (PARAM.SET without rebuild, or a refused PARAM.REGENERATE)
                row["regenerate_pending"] = True
                row["model_value"] = pending[row["export_name"]]
        if hasattr(self._document, "getObject"):  # PLAN-038: a binding that drives nothing, or has two drivers
            from ..param.targets import problem  # noqa: PLC0415

            for row, parameter in zip(rows, registry.parameters.values()):
                text = problem(registry, self._document, parameter)
                if text:
                    row["binding_problem"] = text
        rows.sort(key=lambda row: row.get("export_name", ""))
        return rows

    # -- the one mutation path (Contract A.2) ---------------------------

    def execute(self, command: Command) -> CommandResult:
        """Run a command through the full 15.2 lifecycle.

        GUI, CLI, API, FoamStudy, and FoamAgent all land here. There is no
        second path, which is what makes 3.5 structural rather than a policy
        people remember.
        """
        from . import legacy_ops  # noqa: PLC0415
        if command.command_id in legacy_ops.RENAMED:  # D2: a retired id runs its successor
            result = self.execute(replace(command, command_id=legacy_ops.RENAMED[command.command_id]))
            note = legacy_ops.deprecation_note(command.command_id)
            return replace(result, message=f"{result.message} [{note}]" if result.message else note)
        if command.command_id in legacy_ops.REMOVED:
            trace = LifecycleTrace()
            return self._fail(command, trace, legacy_ops.removed_message(command.command_id),
                              error_code=params_contract.INVALID_INPUT)
        trace = LifecycleTrace()

        if document_closed(self._document):
            # BUG-572. Nothing to journal against: the document is gone.
            return CommandResult(
                status=LifecycleState.FAILED,
                command_id=command.command_id,
                recovery=RecoveryInfo(rolled_back_to=None, guidance=_CLOSED_REASON),
                message=f"{command.command_id}: {_CLOSED_REASON}",
                error_code=params_contract.INVALID_INPUT,
            )

        # -- idempotency (Contract A.5) ---------------------------------
        # Checked before validation: a replay of an already-executed command
        # must return the original result even if the world has since moved on.
        replay = self._journal.find_by_idempotency(
            command.idempotency_key, command.expected_revision
        )
        if replay is not None:
            return CommandResult(
                status=LifecycleState(replay.status),
                command_id=command.command_id,
                new_revision=command.expected_revision,
                journal_entry=replay.entry_id,
                message=(
                    f"idempotent replay of {command.idempotency_key!r}; "
                    f"original result returned without re-execution"
                ),
            )

        if document_restoring(self._document):
            # BUG-086. Not journaled under the idempotency key: the same request
            # must run for real once the document has finished opening.
            reason = (f"{command.command_id}: document {self._document.Name!r} is still "
                      f"opening (restoring from file); no mutation was attempted")
            entry = self._record(command, None, LifecycleState.FAILED, None,
                                 note=reason, journal_key=False)
            return CommandResult(
                status=LifecycleState.FAILED,
                command_id=command.command_id,
                recovery=RecoveryInfo(rolled_back_to=self._graph.head,
                                      guidance="retry when the document has finished loading"),
                journal_entry=entry.entry_id,
                message=reason,
            )

        try:
            self._graph.check_expected(command.expected_revision)  # a stale request before a name that is gone
            # BUG-277: {document, object} references become names in one place, before validation.
            resolved = params_contract.resolve_qualified(
                command.command_id, command.params, getattr(self._document, "Name", ""))
            if resolved is not command.params:
                command = replace(command, params=resolved)
            command = self.exit_isolation(command)
            self._validate(command, trace)
            plan = self._plan(command, trace)
            self._preview(command, trace)
        except RevisionConflict as exc:
            return self._fail(command, trace, str(exc), conflict=True)
        except PermissionError as exc:
            return self._fail(command, trace, str(exc),
                              error_code=params_contract.UNSUPPORTED_OPERATION)
        except ValueError as exc:
            # BUG-230: a request refused before any handler ran is the
            # caller's to fix -- INVALID_INPUT unless the op itself is unsupported.
            return self._fail(command, trace, str(exc), error_code=getattr(
                exc, "error_code", params_contract.INVALID_INPUT))
        except LifecycleViolation as exc:
            return self._fail(command, trace, str(exc))

        if command.mode is ExecutionMode.PREVIEW_ONLY:
            # Terminal without mutating: 15.2 requires a preview mode, and a
            # preview that mutates is not a preview. SM-50: an admitted
            # in-document operation is measured on a disposable clone.
            if self._document is not None:
                from .preview import METRIC_COMMANDS, preview_metrics
                # A batch is measured whole; its children are admitted ops.
                if command.command_id in METRIC_COMMANDS or command.command_id == "CAD.BATCH":
                    return replace(preview_metrics(self, command), history=trace.history)
            return CommandResult(
                status=LifecycleState.CANCELLED,
                command_id=command.command_id,
                history=trace.history,
                message="preview_only: no mutation performed",
            )

        from ..param import edit as param_edit  # noqa: PLC0415
        if param_edit.handles(command):
            # PLAN-028 B2: PARAM.EDIT.* and a coalesced PARAM.REGENERATE run inside one undo group
            return param_edit.run(self, command, trace, plan)
        from . import history  # noqa: PLC0415
        if command.command_id in history.FACADE_LEVEL:
            # MCP plan P3: undo/redo/save/revert act on the document and the
            # head themselves, never inside a transaction (ADR-MCP-002).
            return history.run(self, command, trace)
        # BUG-4397: a read leaves a transaction it finds open as it was. Opening its own name replaced an armed GUI
        # tool's (nothing recorded yet), so the tool's Esc had nothing to abort, and committed one that already held
        # a change (a dimension in its in-place box) as a step of its own. An idle one is closed for the read and
        # opened again after it; a busy one is joined: the read opens, commits and aborts nothing.
        suspended, joined = None, getattr(self, "_joined", False)
        if (command.command_id in READ_ONLY_OPERATIONS and command.command_id not in NO_UNDO_OPERATIONS
                and not joined and not getattr(self, "_group_open", False) and not getattr(self, "_following", False)):
            suspended = history.suspend_idle_transaction()
            self._joined = suspended is None and history.edit_in_progress()
        try:
            return self._run(command, trace, plan)
        finally:
            self._joined = joined
            history.resume_transaction(suspended)

    def follow(self, command: Command) -> CommandResult:
        """BUG-4246 (lead ruling Q3): run a rebuild that follows a change made elsewhere outside the undo history.

        D17's automatic refresh of an assembly after a part was edited in its own file (``open_part.refresh`` ->
        CAD.ASSEMBLY.SOLVE) was an undo step the user never made, so the first Ctrl+Z in the assembly undid that
        solve. Run here it is what DOC.RECOMPUTE is: no transaction, no revision, so Undo undoes the user's own
        steps and the solved poses follow the parts as a rebuild does in SolidWorks or SpaceClaim."""
        self._following = True
        try:
            return self.execute(command)
        finally:
            self._following = False

    def exit_isolation(self, command: Command) -> Command:
        """BUG-3409: ``CAD.VISIBILITY.SET isolate=false`` with no ``objects`` is Exit Isolation, as the button.

        The objects become what the newest isolate in this document's journal hid and are still hidden, the
        list Exit Isolation shows, so MCP and the GUI leave the same bodies visible. Raises ValueError when
        nothing is isolated. Any other command is returned unchanged.
        """
        params = command.params
        if (command.command_id != "CAD.VISIBILITY.SET" or params.get("objects") is not None
                or params.get("isolate") is not False or params.get("visible", True) is not True):
            return command
        names = still_isolated(self._document, isolate_hidden(self._journal),
                               self._journal) if self._document is not None else []
        if not names:
            raise ValueError("CAD.VISIBILITY.SET: nothing is isolated, so there is nothing to show again "
                             "(isolate=false without objects is Exit Isolation); pass objects to show or hide")
        return replace(command, params=dict(params, objects=names))

    def submit(self, command: Command, *, then: "Callable[[CommandResult], None] | None" = None, **options):
        """The asynchronous entry (PLAN-019 P3): returns a `Receipt` at once; `then(result)` runs on the owner
        thread with the final `CommandResult`.

        With no scheduler attached, or `FOAMCAD_EXECUTION=inline`, the command runs inline through `execute` and
        the receipt is already done, so callers have one code path and the debug flag costs nothing. `execute`
        itself stays synchronous (498 test call sites and the adopt step depend on it).
        """
        import os  # noqa: PLC0415

        try:  # BUG-3409: a worker's replica has no journal to read the isolate from; fill it here
            command = self.exit_isolation(command)
        except ValueError:
            pass  # execute refuses it with the reason
        scheduler = self.scheduler
        if scheduler is None or os.environ.get("FOAMCAD_EXECUTION", "") == "inline":
            from ..sched.tasks import Receipt  # noqa: PLC0415

            result = self.execute(command)
            receipt = Receipt.completed(command, result)
            if then is not None:
                then(result)
            return receipt
        return scheduler.submit(command, then=then, **options)

    def adopt_remote(self, command: Command, result: CommandResult, outcome: dict, *,
                     merge: "Callable[[], Any] | None" = None, state_check: bool = True) -> CommandResult:
        """Adopt a worker's finished command on this (the owner) thread; the document half arrives as a change set.

        A committed result opens the command's transaction, calls `merge()` (which applies the worker's change set
        into it, one undo step), installs the child revision and the new region names, and closes through
        `_finalize_commit`, the tail `_run` uses. Any other outcome (failure, rollback, dry run, read-only
        analysis) changed nothing in the document, so only the journal entry is made. Raises
        `foamcad.sched.adopt.StaleState` / `ChangeSetConflict` (nothing changed) when the master moved on in a way
        the result cannot be merged with: the scheduler then re-runs the command.
        """
        from ..sched import adopt as adopt_module  # noqa: PLC0415

        return adopt_module.adopt(self, command, result, outcome, merge=merge, state_check=state_check)

    def execute_precomputed(self, command: Command, precomputed: Any) -> CommandResult:
        """`execute` for a command whose expensive geometry a worker already computed.

        The command still runs the whole 15.2 lifecycle -- validation, one transaction, handler,
        recompute, semantic reconciliation, validation, one undo step. The only difference is that
        the handler installs `precomputed` where it would have run the Boolean. Offload job state
        lives in `foamcad.offload`, never in the command lifecycle.
        """
        self._precomputed = precomputed
        try:
            return self.execute(command)
        finally:
            self._precomputed = None

    # -- lifecycle stages ------------------------------------------------

    def _validate(self, command: Command, trace: LifecycleTrace) -> None:
        """REQUESTED -> VALIDATED."""
        # Revision conflict: FC2 exit criterion.
        self._graph.check_expected(command.expected_revision)

        # Enforce CAD-only product boundary (§1):
        if command.command_id.startswith(("MESH.", "SOLVER.", "CFD.MESH.", "PHYSICS.")):
            raise params_contract.UnsupportedOperation(
                f"unsupported operation {command.command_id!r}: FoamCAD is a CAD modeling "
                f"and assembly application. Simulation meshing, physics configuration, and solvers are excluded (§1)."
            )

        # Before the capability lookup, which raises RegistryError (not a
        # failure envelope) for an operation the matrix does not know (IF-12).
        if command.command_id not in self._handlers:
            if command.command_id.startswith("QUERY."):  # W7-R-H-001: a read model is asked, not executed
                raise params_contract.UnsupportedOperation(
                    f"{command.command_id!r} is a read-only query, not an operation: ask it with the query tool "
                    f"(query_id={command.command_id!r}, params={{...}}) or session_execute while attached"
                )
            raise params_contract.UnsupportedOperation(
                f"no handler registered for {command.command_id!r} -- no such operation; check the spelling "
                f"(ids look like CAD.FILLET or DIRECT.PULL.PLANAR) against the capability list"
            )

        capability = self._capabilities.get(command.command_id)

        # 15.5 / 15.6: automation is held to a stricter standard than a human.
        permitted, reason = self._capabilities.is_permitted(
            command.command_id, actor=command.actor.value
        )
        if not permitted:
            # MCP plan P7 (D4): an agent may dry-run a human_review_required op
            # to propose it (foamcad.agent.proposals); only a FoamCAD user's
            # confirmation executes it.
            if not (capability.may_propose and command.mode is ExecutionMode.DRY_RUN):
                if capability.may_propose:
                    reason += "; propose it with proposal_submit for a FoamCAD user to confirm"
                raise PermissionError(reason)

        # 15.5's confirmation requirement is deliberately NOT keyed off
        # automation_safety. `human_review_required` means "must not complete
        # unattended" (12.11: automatic naming is advisory), not "a human must
        # pre-confirm". `is_permitted` already blocks automation for those, and
        # a user at a GUI is attended by definition -- their result simply
        # enters review, handled in _run.
        #
        # Gap: 15.5 also wants confirmation for high-impact commands
        # (destructive defeaturing, large-tolerance healing, overwriting
        # reviewed names, replacing published geometry). That is an impact
        # property, not an automation-safety one, and needs a `high_impact`
        # column in the capability matrix. Tracked for FC7.

        # Contract A.3: dimensional parameters carry units. A unit bug that
        # reaches geometry is a wrong answer that looks plausible all the way
        # to a report, so it is worth catching at the boundary.
        #
        # Only floats are rejected. A bare float is a measurement someone
        # forgot to qualify; a bare int is usually a face index, a count, or a
        # flag -- `seed=1` means Face1, not one millimetre, and demanding
        # Quantity(1, "count") there would be noise that teaches people to
        # ignore the rule.
        #
        # This is a first line of defence, not the only one: units.to_mm and
        # to_deg reject *any* non-Quantity, so `length=10` is still caught at
        # the geometry boundary. This check just makes the common mistake fail
        # earlier and more legibly.
        #
        # Declared-dimensionless parameters (ratio/factor/scale, BUG-068) are
        # exempt: params.DIMENSIONLESS names them per op.
        for name, value in command.params.items():
            if isinstance(value, float) and not params_contract.bare_number_allowed(
                    command.command_id, name):
                raise ValueError(
                    f"parameter {name!r} is a bare number ({value}); dimensional "
                    f"parameters must be a Quantity with an explicit unit "
                    f"(Contract A.3), e.g. Quantity({value}, 'mm') or "
                    f"Quantity({value}, 'deg'); a dimensionless value can be "
                    f"Quantity({value}, 'ratio'). Indices, counts, and flags may "
                    f"be int, str, or bool."
                )

        # IF-01 / IF-10: non-finite numbers anywhere in the params, unknown
        # keys, malformed indices and non-positive sizes are refused here.
        params_contract.check(command.command_id, command.params)

        trace.to(LifecycleState.VALIDATED)

    def _plan(self, command: Command, trace: LifecycleTrace) -> dict:
        """VALIDATED -> PLANNED."""
        capability = self._capabilities.get(command.command_id)
        plan = {
            "operation": command.command_id,
            "semantic_impact": sorted(capability.semantic_impact),
            "reconciliation_required": not capability.is_semantically_inert,
            "preview_supported": capability.preview == "required",
        }
        trace.to(LifecycleState.PLANNED)
        return plan

    def _preview(self, command: Command, trace: LifecycleTrace) -> None:
        """PLANNED -> PREVIEWED | PREVIEW_SKIPPED_BY_POLICY.

        3.8 requires a preview "when practical". When it is skipped, the state
        records that it was a policy decision, not an omission.
        """
        capability = self._capabilities.get(command.command_id)
        if capability.preview == "required" and command.mode is not ExecutionMode.DRY_RUN:
            trace.to(LifecycleState.PREVIEWED)
        else:
            trace.to(LifecycleState.PREVIEW_SKIPPED_BY_POLICY)

    def _run(
        self, command: Command, trace: LifecycleTrace, plan: dict
    ) -> CommandResult:
        """PREVIEWED -> ... -> COMMITTED | REQUIRES_REVIEW | ROLLED_BACK.

        The transaction boundary, and it has two halves.

        The revision graph is one: the handler runs against a *child* revision
        and the head only advances on success, so §16.5's "failed work leaves
        the parent untouched" holds for FoamCAD's own model.

        **The document is the other, and it was missing.** A handler that
        created three objects and then failed left all three behind: the
        revision was discarded and the geometry was not, so §16.5 was true of
        the revision graph and false of the thing the user is looking at. Worse,
        a DRY_RUN did the same -- the handler ran in full and only the revision
        was thrown away, so FC10's "propose before you act" *acted*. An agent's
        proposal created geometry.

        FoamCAD transactions are exactly this, and one boundary is the right
        number: making each handler honour `ctx.dry_run` would put the rule in
        forty places, and the one that forgot would be the one that mutated.

        **The semantic table is the third, and it was missing too.** The
        revision graph and the document are both transactional; the region
        table -- and the parameter registry parked on it -- are ordinary
        objects in memory, outside both. So a DRY_RUN of `SEM.BULK_RENAME`
        genuinely renamed the regions, and a caller that previewed a plan and
        then applied it built the second set of names on top of the first:
        `interface_rotor_to_stator` previewed, `interface_rotor_to_stator_01`
        applied, because the export name the preview promised was already
        taken by the preview. A result that says "no mutation committed" while
        a rename survives it is not a preview, it is a lie with a plan
        attached. Snapshot and restore, and only for a dry run -- a committed
        command's changes to this table are the point of the command.
        """
        trace.to(LifecycleState.RUNNING)

        dry_run = command.mode is ExecutionMode.DRY_RUN
        # Deep, because a rename mutates the region object in place; a shallow
        # copy of the dicts would restore the same objects under the same keys
        # and change nothing. This table is names and face references, not
        # geometry.
        #
        # Taken for EVERY command, not only dry runs. §16.5 says a rolled-back
        # command leaves the parent untouched, and the document half of that was
        # fixed already -- but the region table sits outside both the FoamCAD
        # transaction and the revision graph, so a committed command that
        # renamed three regions and then failed on the fourth had its document
        # restored, its revision discarded, and its renames kept. The result
        # said ROLLED_BACK while the semantics had moved, which is the exact
        # shape of silent state corruption §3.8 forbids.
        #
        # The cost is one deep copy of names and references per command. That is
        # the same trade the document rollback already makes, and it buys the
        # difference between "rolled back" being true and being a claim.
        semantic_snapshot = _freeze(vars(self._regions))
        child = self._graph.branch(actor=command.actor.value)
        before_key = self._state_key(child.parent)
        writer = f"{command.actor.value}:{command.idempotency_key}"
        follow = getattr(self, "_following", False)  # BUG-4246: `follow`, a rebuild outside the undo history
        if command.command_id not in NO_UNDO_OPERATIONS and not follow:
            self._open_transaction(command)

        ctx = HandlerContext(
            command=command,
            revision=child,
            regions=self._regions,
            policy=self._policy,
            document=self._document,
            dry_run=dry_run,
            precomputed=self._precomputed,
        )

        try:
            self._graph.acquire(child.rev_id, writer)

            if self._cancelled(command):
                return self._rollback(
                    command,
                    trace,
                    child,
                    LifecycleState.CANCELLED,
                    ctx=ctx,
                    semantic_snapshot=semantic_snapshot,
                )

            # Membership is per-revision (§12.18), so a child revision starts
            # with none and must inherit before a handler can read it. Before
            # the handler, not after: an FC7 command like SEM.SURFACE.SPLIT
            # *reads* the current members to decide what to move, and copying
            # afterwards would re-add the faces it had just moved out.
            #
            # Where geometry changed, reconciliation overwrites this with what
            # the ladder decides -- see Reconciler._reconcile_region, which
            # clears the target first. This inheritance is what a revision that
            # changed no geometry keeps.
            self._carry_membership(child.parent, child.rev_id)

            # BUG-018: rung 6 needs to know which faces were already there, so
            # it does not propose an unchanged face for a member that went.
            # Memoised per shape, so this is the last command's read, again.
            before = (
                self._signatures(ctx)
                if plan["reconciliation_required"] and (self._regions.regions or self._saved_members())
                else None
            )

            started = perf_counter()
            self._heal_inherited(ctx)
            ctx.add_time("heal_s", perf_counter() - started)
            shapes_before = self._shapes_before()
            # BUG-4528: in a watched document the names before are "all but what the command created".
            created = shapes_before.new if getattr(shapes_before, "watched", False) else None
            before_names = (_NamesBefore(created) if created is not None
                            else {o.Name for o in getattr(self._document, "Objects", None) or ()})
            known = self._headless_names(before_names)
            try:
                started = perf_counter()
                from ..cad import linked_edit  # noqa: PLC0415 - PLAN-027 C: edits on linked copies / components
                from ..cad.face_values import notes_to  # noqa: PLC0415 - F-10-3: a face colour whose face is gone
                from . import succession  # noqa: PLC0415 - PLAN-038 F-10-4: it reads this module's _consumes

                was_shown = succession.shown(self._document, command.command_id)
                with notes_to(ctx.warnings):
                    linked_edit.run(ctx, self._handlers[command.command_id])
                ctx.add_time("handler_s", perf_counter() - started)
                self._follow_remade(getattr(shapes_before, "gone", None))
                self._hide_consumed(known)
                name_results(ctx, before_names)  # D4: the body keeps its name, not the tool's
                succession.follow(ctx, before_names, was_shown)  # F-8-1: what points at the body goes along
                # IF-04: a must-change op that returned its input is refused.
                refusal = params_contract.unchanged(
                    command.command_id, ctx.command.params, ctx.created, self._document
                )
                if refusal:
                    raise HandlerError(refusal)
                no_change = self._noop_rule(ctx, shapes_before)  # BUG-3737/3971
                if not no_change:
                    started = perf_counter()
                    self._tolerance_rule(ctx, shapes_before)
                    ctx.add_time("tolerance_rule_s", perf_counter() - started)
            finally:
                shapes_before.close()
            if no_change:  # D20: a quiet "no change" result, not a refusal; no revision, no undo step
                return self._no_change(command, trace, child, ctx, semantic_snapshot, no_change)
            self._refresh_extractions(ctx)

            trace.to(LifecycleState.RECOMPUTING)
            if self._cancelled(command):
                return self._rollback(
                    command,
                    trace,
                    child,
                    LifecycleState.CANCELLED,
                    ctx=ctx,
                    semantic_snapshot=semantic_snapshot,
                )

            # Contract A.2 rule 2: reconciliation is not optional and not
            # deferrable to publish time (30).
            trace.to(LifecycleState.SEMANTIC_RECONCILIATION)
            if plan["reconciliation_required"]:
                started = perf_counter()
                self._reconcile(ctx, child, before)
                ctx.add_time("reconcile_s", perf_counter() - started)
            if self._regions.regions:
                self._mark_stale(child.rev_id)

            trace.to(LifecycleState.VALIDATING)
            started = perf_counter()
            # "authoring": a command must not be rejected because the naming
            # work is unfinished. 12.16's completeness gates are re-run for
            # real, blocking, by the publication path.
            report = validate_publication(
                self._regions,
                child.rev_id,
                require_fluid_volume=False,
                stage="authoring",
                frames=member_frames(self._document),
            )
            ctx.add_time("publication_check_s", perf_counter() - started)

        except Exception as exc:  # noqa: BLE001 -- converted to a rollback
            if getattr(exc, "diagnostics", None):  # SM-04: what broke, and through which chain
                ctx.artifacts.append(OperationArtifact(kind="rollback_diagnostics",
                                                       payload={"findings": list(exc.diagnostics)}))
            detail = params_contract.failure_detail(exc)
            if detail:  # PLAN-022 R4: the domain code, hint and kernel text a structured error reports
                ctx.artifacts.append(OperationArtifact(kind="failure_detail", payload=detail))
            # BUG-229/230: an input refusal is coded INVALID_INPUT, and a raw
            # TypeError/KeyError from an unchecked value is named, not echoed.
            error_code, reason = params_contract.classify_failure(
                command.command_id, command.params, exc)
            return self._rollback(
                command,
                trace,
                child,
                LifecycleState.ROLLED_BACK,
                reason=reason,
                ctx=ctx,
                semantic_snapshot=semantic_snapshot,
                error_code=error_code,
            )

        if dry_run:
            # The whole point of a proposal: it is undone, geometry and names
            # included.
            self._abort_transaction()
            self._restore_semantics(semantic_snapshot)
            self._graph.release(child.rev_id, writer)
            self._graph.discard(child.rev_id)
            entry = self._record(command, child, LifecycleState.PLANNED, ctx, journal_key=False)
            return CommandResult(
                status=LifecycleState.PLANNED,
                command_id=command.command_id,
                created=ctx.created,
                modified=ctx.modified,
                deleted=ctx.deleted,
                semantic_impacts=ctx.impacts,
                findings=report.findings,
                warnings=ctx.warnings,
                artifacts=ctx.artifacts,
                journal_entry=entry.entry_id,
                history=trace.history,
                timings=dict(ctx.timings),
                message="dry run: plan produced, no mutation committed",
            )

        if follow or command.command_id in READ_ONLY_OPERATIONS and (
            command.command_id in NO_UNDO_OPERATIONS
            or not (ctx.created or ctx.modified or ctx.deleted or ctx.impacts)
        ):
            # BUG-121: an analysis reads the model; it is not a revision
            # (surface plan §3 rule 1). The head stays where it was.
            if command.command_id in NO_UNDO_OPERATIONS or follow:
                self._unpark_active()  # BUG-2260: no transaction was opened, none to abort
            else:
                self._abort_transaction()
            self._graph.release(child.rev_id, writer)
            self._graph.discard(child.rev_id)
            trace.to(LifecycleState.COMMITTED)
            external_export = command.command_id.startswith(EXTERNAL_EXPORT_PREFIXES)
            # Export still writes external files: retain its idempotency key
            # and journal the authoring revision, although no model child lives.
            entry = self._record(command, None if external_export else child,
                                 LifecycleState.COMMITTED, ctx, journal_key=external_export)
            return CommandResult(
                status=LifecycleState.COMMITTED,
                command_id=command.command_id,
                findings=report.findings,
                warnings=ctx.warnings,
                artifacts=ctx.artifacts,
                journal_entry=entry.entry_id,
                history=trace.history,
                timings=dict(ctx.timings),
                message=("exported; model revision unchanged" if external_export else
                         "followed: rebuilt outside the undo history, no revision created" if follow else
                         "read-only: analysed, no revision created"),
            )

        # A blocking finding must not commit as publishable. It commits as a
        # revision (the work happened) but enters review -- 12.16's gates block
        # publication, not authoring.
        blocking = [f for f in report.findings if f.severity is Severity.BLOCKING]
        capability = self._capabilities.get(command.command_id)
        needs_review = (
            bool(blocking)
            or any(i.effect == "review_required" for i in ctx.impacts)
            # 12.15: a region the reconciler could not map is a stronger signal
            # than one it wants reviewed, and it was previously only warned
            # about -- so a command that invalidated a region's identity
            # reported COMMITTED. "unmapped" is what _reconcile records for
            # Outcome.INVALIDATED, and 12.14 requires a region whose geometry
            # disappeared to be marked unmapped and block, not to commit
            # quietly with a warning nobody reads.
            or any(i.effect == "unmapped" for i in ctx.impacts)
            # 12.11 / 15.5: an advisory operation may run, but its result is a
            # suggestion. It must never commit as publishable unreviewed.
            or capability.requires_human_review
        )
        # BUG-020: a blocking finding the parent already had is an open review,
        # not something this command did. Say so, and do not fail a command
        # that only changes how the model is shown.
        inherited = self._inherited_findings(child, blocking) if blocking else []
        display_only = (
            needs_review
            and command.command_id in DISPLAY_ONLY_OPERATIONS
            and len(inherited) == len(blocking)
            and not ctx.impacts
            and not capability.requires_human_review
        )
        if display_only:
            ctx.warnings.append(
                f"{len(blocking)} blocking finding(s) from an open review are still "
                f"unresolved ({', '.join(sorted({f.finding_id for f in blocking}))}); "
                f"{command.command_id} changes only the display and did not cause them"
            )

        child.validation_status = (
            ArtifactStatus.REQUIRES_REVIEW if needs_review else ArtifactStatus.PUBLISHABLE
        )
        final = (
            LifecycleState.REQUIRES_REVIEW
            if needs_review and not display_only
            else LifecycleState.COMMITTED
        )
        # BUG-020: a handler and the extraction refresh can both report an
        # object; the reply listed it twice.
        ctx.modified[:] = list(dict.fromkeys(ctx.modified))
        trace.to(final)

        # The geometry keeps what the revision keeps. REQUIRES_REVIEW commits
        # too: the work is real and a reviewer needs to look at it -- the
        # revision is marked, not thrown away.
        self._record_semantics(child.rev_id, child.parent, semantic_snapshot, before_key)
        # The body inventory is inherited from the parent, so what this
        # command deleted must leave it too.
        for ref in ctx.deleted:
            if ref.kind == "object":
                child.body_inventory.pop(ref.identifier, None)
        # Direct ops can move a body after signing it (Move up-to) or put it
        # back (Move with copy), so re-sign every entry from the committed
        # geometry, or Compare Revisions reports the wrong pose (TD-L4-003).
        if command.command_id.startswith("DIRECT."):
            refresh_body_inventory(child, self._document, list(child.body_inventory))
        # BUG-963: the shapes this revision made, for Compare Revisions' per-face colours.
        # BUG-1190: they are dropped when the document closes.
        try:
            from ..cad.datum_analysis import watch_snapshot_close  # noqa: PLC0415 - facade is kernel-free
            watch_snapshot_close()
        except Exception:  # noqa: BLE001 - headless test doubles: closed stores are pruned on next use
            pass
        remember_shapes(child.rev_id, self._document, [
            r.identifier for r in (*ctx.created, *ctx.modified)
            if r.kind == "object" and r.identifier in child.body_inventory])
        entry = self._finalize_commit(command, child, writer, ctx, blocking, final)

        return CommandResult(
            status=final,
            command_id=command.command_id,
            new_revision=child.rev_id,
            created=ctx.created,
            modified=ctx.modified,
            deleted=ctx.deleted,
            semantic_impacts=ctx.impacts,
            findings=report.findings,
            warnings=ctx.warnings,
            artifacts=ctx.artifacts,
            journal_entry=entry.entry_id,
            history=trace.history,
            timings=dict(ctx.timings),
            message=(
                f"{len(blocking)} blocking finding(s); revision requires review"
                + self._review_reasons(ctx, capability)
                + self._inherited_note(inherited, len(blocking))
                if final is LifecycleState.REQUIRES_REVIEW
                else "committed"
            ),
        )

    def _finalize_commit(self, command: Command, child: Revision, writer: str, ctx: HandlerContext,
                         blocking: list, final: LifecycleState) -> JournalEntry:
        """The bookkeeping that makes a revision real: close the transaction, advance the head, journal.

        Shared by `_run` and by `adopt_remote` (PLAN-019 P3: a worker's result is adopted through the same
        tail, so the inline and the offloaded commit cannot drift apart).
        """
        started = perf_counter()
        stepped = bool(getattr(self._document, "HasPendingTransaction", False))
        self._commit_transaction()
        self._graph.release(child.rev_id, writer)
        self._graph.commit(child.rev_id, advance_head=True)
        # ADR-MCP-002: what DOC.HISTORY.UNDO may take back; a new commit ends redo.
        if stepped:
            self._undo_steps[child.rev_id] = getattr(self, "_open_label", None)
        self._redo_steps.clear()
        ctx.add_time("commit_s", perf_counter() - started)
        self._blocking_by_revision[child.rev_id] = frozenset(
            (f.finding_id, f.entity) for f in blocking
        )
        return self._record(command, child, final, ctx)

    def _inherited_findings(self, child, blocking) -> list:
        """The blocking findings the parent revision already had (BUG-020)."""
        old = self._blocking_by_revision.get(child.parent, frozenset())
        return [f for f in blocking if (f.finding_id, f.entity) in old]

    @staticmethod
    def _inherited_note(inherited, total: int) -> str:
        """Which blocking findings pre-date the command, for the message."""
        if not inherited:
            return ""
        which = "all of them" if len(inherited) == total else f"{len(inherited)} of them"
        return (
            f"; {which} pre-date this command (an open review: "
            f"{', '.join(sorted({f.finding_id for f in inherited}))})"
        )

    def _review_reasons(self, ctx: HandlerContext, capability) -> str:
        """Why a revision needs review, beyond its blocking findings.

        "0 blocking finding(s); revision requires review" named no reason at
        all when the cause was a region the reconciler could not map.
        """
        def names(effect):
            return sorted({
                getattr(self._regions.regions.get(i.sem_id), "display_name", str(i.sem_id))
                for i in ctx.impacts if i.effect == effect
            })
        reasons = []
        if unmapped := names("unmapped"):
            reasons.append(f"region(s) {', '.join(unmapped)} could not be mapped")
        if review := names("review_required"):
            reasons.append(f"region(s) {', '.join(review)} need review")
        if capability.requires_human_review:
            reasons.append(f"{capability.operation_id} is advisory")
        return f" ({'; '.join(reasons)})" if reasons else ""

    #: Operations that compute on the bodies their parameters name, and so heal inherited tolerance damage first.
    #: CAD.FILLET is an offload task kind (offload_tasks.OFFLOAD_COMMANDS): its worker heals the base too.
    HEAL_PREFIXES = ("DIRECT.", "CAD.BOOLEAN.", "CAD.FILLET", "PREP.")
    #: Under a heal prefix but not computing on the body: FIX_INEXACT_EDGES is the repair itself; PROTECT only
    #: writes the protected-set property (BUG-2644: it ran the 0.3 s pavilion scan on the GUI thread, and a protect
    #: must not rewrite the body it protects).
    #: D-B049-4: PREP.ANALYZE is a check (it must not rewrite the body it checks) and PREP.HEAL makes a new body
    #: linked to its source (the source stays as it was; the heal repairs tolerances in the new body).
    HEAL_EXEMPT = frozenset({"PREP.FIX_INEXACT_EDGES", "PREP.PROTECT", "PREP.ANALYZE", "PREP.HEAL"})

    def _heal_inherited(self, ctx: HandlerContext) -> None:
        """BUG-2473: a body named by an edit that carries inherited tolerance damage (`tolerance_health.damaged`:
        every pavilion saved before build 3, refine left it 1.5e6-4.1e7 mm) is healed inside the edit -- its
        tolerances recomputed from its geometry (`tolerance_health.healed`), committed with the edit in the same
        undo step, with a warning -- so the edit computes on a sound body instead of refusing or computing on
        garbage. Once: the committed body is clean, so the next edit finds nothing to heal. Other bodies of the
        document are untouched until an edit names them; opening a file never rewrites it. A routed Boolean / pull /
        fillet (OffloadService) was healed by its worker (`offload_compute`): the healed BREP is installed here.
        BUG-2488: the same step rebuilds a body whose sub-shapes carry long location chains, so edits on it run
        faster (`closure_health.reclosed`, via `tolerance_health.repair`): one shape installed, one undo step, a
        warning."""
        command_id = ctx.command.command_id
        if (not command_id.startswith(self.HEAL_PREFIXES) or command_id in self.HEAL_EXEMPT
                or ctx.dry_run or self._document is None or not hasattr(self._document, "getObject")):
            return
        from ..cad.tolerance_health import damaged, max_tolerance, repair, repair_warnings  # noqa: PLC0415

        names = []

        def collect(value):
            if isinstance(value, str):
                obj = self._document.getObject(value) if value else None
                if obj is not None and value not in names:
                    names.append(value)
            elif isinstance(value, dict):
                for item in value.values():
                    collect(item)
            elif isinstance(value, (list, tuple, set)):
                for item in value:
                    collect(item)

        collect(ctx.command.params)
        pre = getattr(ctx, "precomputed", None)
        sent = (getattr(pre, "payload", None) or {}).get("healed") if pre is not None else None
        for name in names:
            obj = self._document.getObject(name)
            shape = getattr(obj, "Shape", None)
            if shape is None or not hasattr(shape, "getTolerance"):
                continue
            if getattr(obj, "TypeId", "") != "Part::Feature":
                if damaged(shape):
                    ctx.warnings.append(
                        f"{command_id}: {obj.Label} already had a {max_tolerance(shape):.4g} mm edge tolerance "
                        f"(looser than its shape needs) from an earlier step; this step kept it as it was")
                continue
            if sent is not None:  # routed: the worker repaired what needed it; install its shape, measure nothing
                got = pre.healed_operand(name) if sent.get(name) else None
                if got is None:
                    continue
                fixed, entry = got
                heal, again = entry.get("healed"), entry.get("reclosed")
            else:
                fixed, heal, again = repair(shape)  # BUG-2473 heal, BUG-2488 normalisation (memoised per body)
                if heal is None and again is None:
                    continue  # nothing to do, or edges that do not meet: the commit rule judges the result
            obj.Shape = fixed
            # the repaired shape is final: a recompute of the touched Part::Feature put the damaged shape back
            # (PavilionShell, build 2); vents50 kept it either way
            obj.purgeTouched()
            if sent is not None and entry.get("sha256"):
                # P24-W6C3 (offload_cost commit turn 1.1 s): the worker's healed BREP has a digest already. Tell the
                # history tracker, as the installed result does, or it exports the new and the old shape on the GUI
                # thread to compare them (0.6 s on the pavilion).
                from ..cad import offload_result  # noqa: PLC0415

                if offload_result.identity_hook is not None:
                    try:
                        offload_result.identity_hook(self._document, name, obj.Shape,
                                                     "offload-healed:" + entry["sha256"])
                    except Exception:  # noqa: BLE001 - the tracker then reads the shape itself
                        pass
            if not any(getattr(ref, "identifier", None) == name for ref in ctx.modified):
                ctx.modified.append(EntityRef("object", name))
            ctx.warnings.extend(repair_warnings(command_id, obj.Label, heal, again))

    def _headless_names(self, before=None):
        """BUG-2740: the names before a handler, when no GUI is up (None in the GUI, where view providers hide).
        `before` (BUG-4528): those names, already known to the caller."""
        import sys  # noqa: PLC0415
        app = sys.modules.get("FoamApp")  # loaded by the host; the facade itself never imports it (3.2)
        if app is None or getattr(app, "GuiUp", False):
            return None
        if isinstance(before, _NamesBefore):
            return before
        objects = getattr(self._document, "Objects", None)
        return None if objects is None else before if before is not None else {o.Name for o in objects}

    def _hide_consumed(self, known) -> None:
        """BUG-2740: without a GUI nothing hides a new feature's consumed inputs (the GUI's boolean and coordinate
        view providers do), so an MCP-built model kept them shown and opened unlike the same model built in the GUI.
        Apply the rule the worker replica applies (BUG-2247, BUG-2543), inside the command's undo step."""
        if known is None:
            return
        from ..sched.worker_facade import (  # noqa: PLC0415
            _OPERAND_PROPS, _SHOWN_OPERANDS, hide_boolean_operands, hide_new_origins)

        new = known.objects(self._document) if isinstance(known, _NamesBefore) else None  # BUG-4528
        hide_boolean_operands(self._document, known, new)
        hide_new_origins(self._document, known, new)
        # An inserted feature (CAD.HISTORY.INSERT, a feature built at the rollback bar) becomes an operand of an
        # existing downstream feature, whose view provider hides it in the GUI: hide it the same way.
        for obj in (list(getattr(self._document, "Objects", ())) if new is None else new):
            if obj.Name in known or not getattr(obj, "Visibility", False):
                continue
            for user in getattr(obj, "InList", ()):
                if user.Name not in known or not str(getattr(user, "TypeId", "")).startswith("Part::"):
                    continue
                if getattr(user, "TypeId", "") in _SHOWN_OPERANDS:  # W7-X32 (BUG-123): a section keeps them shown
                    continue
                values = [getattr(user, p, None) for p in _OPERAND_PROPS if p in getattr(user, "PropertiesList", ())]
                if any(v is obj or (isinstance(v, (list, tuple)) and obj in v) for v in values):
                    obj.Visibility = False
                    break

    def _follow_remade(self, gone) -> None:
        """F-12-4: a parameter keeps the object that a command deleted and made again under the same name."""
        from ..param.registry import registry_of  # noqa: PLC0415

        registry = registry_of(self._regions) if gone else None
        if registry is not None:
            from ..param.targets import follow_remade  # noqa: PLC0415

            follow_remade(registry, self._document, gone)

    def _shapes_before(self):
        """Each object's shape before a handler runs, for `_tolerance_rule` (a shape handle, not a copy).

        BUG-2188: in a FoamCAD document only the objects the command changes or deletes are read, as it changes
        them (a document observer, until `close`); any other object's shape now is its shape before. Reading
        every object's Shape up front cost 0.43 s per assembly insert at 2000 links."""
        from ..cad.shapes_before import ShapesBefore  # noqa: PLC0415 - facade is kernel-free

        return ShapesBefore(self._document)

    def _noop_rule(self, ctx: HandlerContext, shapes_before) -> str:
        """BUG-3737/3971: `noop_refusal` over the objects a Move modified (when it created none), or the stack nodes
        a Pull created against the body they edit."""
        note = getattr(ctx, "no_change", "")  # BUG-4232: a handler's own D20 note (a stand-in context has none)
        if note and not ctx.created and not ctx.deleted:
            return note
        command_id = str(ctx.command.command_id)
        if (command_id == "CAD.SKETCH.REGION.SYNC" and not ctx.deleted and self._document is not None
                and hasattr(self._document, "getObject")):
            pairs = []
            for ref in dict.fromkeys(ctx.modified):
                obj = self._document.getObject(getattr(ref, "identifier", ""))
                if getattr(ref, "kind", None) != "object" or obj is None:
                    return ""
                pairs.append((getattr(obj, "Label", ref.identifier), shapes_before.get(ref.identifier),
                              getattr(obj, "Shape", None)))
            return region_sync_no_change(ctx.command.params.get("source", ""), ctx.created, pairs)
        if (not command_id.startswith(_NOOP_REFUSED) or self._document is None
                or not hasattr(self._document, "getObject")):
            return ""
        if ctx.deleted:  # BUG-3990: a Pull folded back to zero (D21) deleted its node; that is a change
            return ""
        if command_id.startswith("DIRECT.PULL") and not ctx.created and not ctx.modified:
            # D20 (PLAN-027 RP1): a Pull by 0 pushes nothing; its body is as it was
            base = self._document.getObject(str(ctx.command.params.get("base", "")))
            shape = getattr(base, "Shape", None)
            if base is None or shape is None:
                return ""
            return noop_refusal(command_id, [(getattr(base, "Label", base.Name), shape, shape)])
        pairs = []
        if ctx.created:
            base = self._document.getObject(str(ctx.command.params.get("base", "")))
            if not command_id.startswith(("DIRECT.PULL", "DIRECT.MOVE.FACE")) or base is None:
                return ""
            for ref in dict.fromkeys(ctx.created):
                obj = self._document.getObject(getattr(ref, "identifier", ""))
                if getattr(ref, "kind", None) != "object" or obj is None:
                    return ""
                group = obj.getParentGeoFeatureGroup() if hasattr(obj, "getParentGeoFeatureGroup") else None
                if group is not None and group is base:
                    # BUG-4278: a PartDesign feature added on the picked Body (Pull on an edge: a Fillet); the Body
                    # now shows that feature, so the Body against the feature always read "no change". The Body
                    # before the command is what it must differ from.
                    pairs.append((getattr(base, "Label", base.Name), shapes_before.get(base.Name),
                                  getattr(base, "Shape", None)))
                    continue
                pairs.append((getattr(base, "Label", base.Name), getattr(base, "Shape", None),
                              getattr(obj, "Shape", None)))
            return noop_refusal(command_id, pairs)
        for ref in dict.fromkeys(ctx.modified):
            if getattr(ref, "kind", None) != "object":
                continue
            obj = self._document.getObject(ref.identifier)
            if obj is None:
                return ""
            pairs.append((getattr(obj, "Label", ref.identifier), shapes_before.get(ref.identifier),
                          getattr(obj, "Shape", None)))
        return noop_refusal(command_id, pairs)

    def _no_change(self, command: Command, trace: LifecycleTrace, child: Revision, ctx: HandlerContext,
                   semantic_snapshot: dict, text: str) -> CommandResult:
        """D20 (BUG-3737/3971): a Move or Pull that left every body as it was is undone and reported as done with no
        change: COMMITTED (PLANNED for a dry run) with no new revision, nothing created or modified, a ``no_change``
        artifact and *text* as its message. The transaction is aborted, so no undo step is left, empty or not;
        callers say it as a note, not an error (the read-only analysis path, BUG-121, is the same shape)."""
        self._abort_transaction()
        self._restore_semantics(semantic_snapshot)
        self._graph.release(child.rev_id, f"{command.actor.value}:{command.idempotency_key}")
        self._graph.discard(child.rev_id)
        dry_run = command.mode is ExecutionMode.DRY_RUN
        state = LifecycleState.PLANNED if dry_run else LifecycleState.COMMITTED
        # Nothing to recompute, reconcile or validate: the document is as it was.
        for step in (LifecycleState.RECOMPUTING, LifecycleState.SEMANTIC_RECONCILIATION, LifecycleState.VALIDATING):
            trace.to(step)
        if not dry_run:
            trace.to(LifecycleState.COMMITTED)
        entry = self._record(command, None, state, None, note=text, journal_key=False)
        return CommandResult(
            status=state,
            command_id=command.command_id,
            warnings=ctx.warnings,
            artifacts=[*ctx.artifacts, OperationArtifact(kind="no_change", payload={"reason": text})],
            journal_entry=entry.entry_id,
            history=trace.history,
            timings=dict(ctx.timings),
            message=text,
        )

    def _tolerance_rule(self, ctx: HandlerContext, shapes_before) -> None:
        """BUG-2474: no command may commit a result whose edge/vertex tolerance is more than
        `tolerance_health.GROWTH` (100) times what its geometry needs, once past `DIAGONAL` (1e-4) of its size
        and GROWTH times what it inherited: its own shape before the command, the shapes it links to and every
        object the command's parameters name -- so only tolerance the command introduced or worsened is judged.
        Refused for any command that computes geometry; an import only warns (the file is what it is, and
        PREP.FIX_INEXACT_EDGES repairs it). The cheap test is `max_tolerance` per changed object, or the worker's
        attested ``max_tolerance_mm`` of a routed result."""
        if self._document is None or not hasattr(self._document, "getObject"):
            return
        from ..cad.tolerance_health import bound, max_tolerance, tolerance_fault  # noqa: PLC0415 - Contract 7
        from .footprint import CREATE_ONLY  # noqa: PLC0415

        operands = []

        def collect(value):
            if isinstance(value, str):
                if shapes_before.get(value) is not None:
                    operands.append(value)
            elif isinstance(value, dict):
                for item in value.values():
                    collect(item)
            elif isinstance(value, (list, tuple, set)):
                for item in value:
                    collect(item)

        collect(ctx.command.params)
        # BUG-2496: a gap the user gave the command (Sew's or a heal's tolerance, a fuzzy Boolean's merge_gap) is
        # tolerance the result may carry where its geometry needs it
        # round 15: and the one the operation chose and reported (an estimate it ran with)
        given = max(given_tolerance(ctx.command.params), float(getattr(ctx, "given_tolerance_mm", 0.0) or 0.0))
        for ref in dict.fromkeys((*ctx.created, *ctx.modified)):
            if getattr(ref, "kind", None) != "object":
                continue
            obj = self._document.getObject(ref.identifier)
            shape = getattr(obj, "Shape", None)
            if shape is None or not hasattr(shape, "getTolerance") or shape.isNull():
                continue
            pre = getattr(ctx, "precomputed", None)
            attested = (pre.payload.get("max_tolerance_mm")
                        if pre is not None and hasattr(pre, "attests") and pre.attests(obj) else None)
            try:  # a routed result: the worker measured this very shape (offload_compute attest), no rescan here
                if (float(attested) if attested is not None else max_tolerance(shape)) <= bound(shape):
                    continue
                if attested is not None and "tolerance_fault" in pre.payload and pre.payload["tolerance_fault"] is None:
                    # the worker found no fault against the repaired operands it computed from; what this commit
                    # inherited is at least that, so the rule here could only be looser
                    continue
            except Exception:  # noqa: BLE001 - a shape without extent (an empty compound) carries no tolerance
                continue
            # the operands' state before the edit: an edit is judged on what it introduced or worsened, never on
            # damage the body already carried (the pavilion's door-jamb Pull on the un-repaired vents50)
            sources = ([shapes_before.get(obj.Name)] + [shapes_before.get(name) for name in operands]
                       + [getattr(o, "Shape", None) for o in getattr(obj, "OutList", ())])
            inherited = max([max_tolerance(s) for s in sources
                             if s is not None and hasattr(s, "getTolerance") and not s.isNull()] + [0.0])
            fault = tolerance_fault(shape, inherited, given)
            if fault is None:
                continue
            message = f"{ctx.command.command_id}: {obj.Label} {fault}"
            if ctx.command.command_id in CREATE_ONLY:
                ctx.warnings.append(message)
            else:
                raise HandlerError(tolerance_refusal(ctx.command.command_id, obj.Label, fault, given,
                                                     max_tolerance(shape)))

    def _refresh_extractions(self, ctx: HandlerContext) -> None:
        """Extract again every fluid whose walls this command changed (BUG-009).

        An extracted fluid is a copy, not a link, so a recompute cannot reach
        it. Any command that edits a wall -- a design point, a native dimension,
        a direct edit -- would otherwise leave it overlapping the new wall.
        """
        changed = {ref.identifier for ref in ctx.modified if ref.kind == "object"}
        if ctx.document is None or not changed:
            return
        from ..cfd.handlers import refresh_extractions, refresh_zone_splits  # noqa: PLC0415

        for name in list(changed):
            obj = ctx.document.getObject(name)
            changed.update(o.Name for o in getattr(obj, "InListRecursive", ()) or ())
        refreshed, stale = refresh_extractions(ctx, changed)
        if refreshed:
            ctx.warnings.append(
                f"re-extracted {', '.join(refreshed)} from walls this command changed")
        if stale:
            ctx.warnings.append(
                "out-of-date fluid volume(s), run CFD.EXTRACT_INTERNAL again: " + "; ".join(stale))
        # A zone split's halves are copies of the fluid too (BUG-030).
        changed.update(refreshed)
        refreshed, stale = refresh_zone_splits(ctx, changed)
        if refreshed:
            ctx.warnings.append(
                f"re-split {', '.join(refreshed)} from the fluid this command changed")
        if stale:
            ctx.warnings.append(
                "out-of-date zone volume(s), define the zone again: " + "; ".join(stale))

    def _reconcile(self, ctx: HandlerContext, child: Revision, before=None) -> None:
        """Run the 12.13 ladder and 12.15 gates (WP-E4, RG2).

        Called from SEMANTIC_RECONCILIATION for every command whose matrix row
        declares a semantic impact. Contract A.2 rule 2 makes this
        non-optional, which is why it lives in the lifecycle rather than in the
        handlers that happen to remember.

        A region that cannot be mapped confidently sends the whole command to
        REQUIRES_REVIEW rather than committing. 20.4: an incorrect automatic
        mapping is more dangerous than asking.
        """
        from ..semantic.reconcile import Outcome, Reconciler  # noqa: PLC0415

        saved = self._saved_members()
        if not self._regions.regions and not saved:
            return

        parent = child.parent
        if parent is None:
            return

        after = self._signatures(ctx)
        if after is None:
            # Nothing to reconcile against. The child already inherited the
            # parent's membership before the handler ran, which is the right
            # answer when no geometry was read: nothing says the references
            # changed.
            return

        if saved and before:
            self._follow_saved_members(ctx, saved, before, after)
        if not self._regions.regions:
            return

        held = bodies_in_error(ctx.document)
        after = self._without(after, held)
        # F-11-27: a command that makes a body whole again tells what became of the faces it had in error, not of
        # the named ones
        lineage = dict(ctx.lineage)
        for membership in self._memberships_at(child.rev_id):
            if membership.status is RegionStatus.STALE:
                for key, signature in membership.signatures.items():
                    if before is None or before.get(key) != signature:
                        lineage.pop(key, None)
        report = Reconciler(
            lineage=lineage, consumers=object_consumers(ctx.document),
            before=before, held=held,
        ).reconcile(
            self._regions,
            from_revision=parent,
            to_revision=child.rev_id,
            after=after,
        )

        ctx.artifacts.append(
            OperationArtifact(kind="reconciliation", payload=report.to_dict())
        )

        for outcome in report.outcomes:
            if outcome.outcome is Outcome.ACCEPTED and self._membership_unchanged(outcome.sem_id, parent, child.rev_id):
                continue  # BUG-2854: a region mapped onto exactly what it held is not an impact
            if outcome.outcome is Outcome.ACCEPTED:
                effect = "modified"
            elif outcome.outcome is Outcome.REVIEW:
                effect = "review_required"
            else:
                effect = "unmapped"

            ctx.impacts.append(
                SemanticImpact(
                    sem_id=outcome.sem_id,
                    effect=effect,
                    confidence=(
                        outcome.evidence[0].confidence if outcome.evidence else None
                    ),
                    note="; ".join(outcome.notes) or outcome.outcome.value,
                )
            )

        if report.review or report.invalidated:
            ctx.warnings.append(
                "semantic reconciliation: %d region(s) need review, %d could not "
                "be mapped (12.15). Publication is blocked until resolved."
                % (len(report.review), len(report.invalidated))
            )

    def _saved_members(self) -> dict:
        """`{name: saved selection}` of those that hold faces (SEM.SELECTION.SAVE)."""
        library = getattr(self._regions, "selections", None)
        return {name: selection for name, selection in sorted(getattr(library, "selections", {}).items())
                if selection.members}

    def _follow_saved_members(self, ctx: HandlerContext, saved: dict, before: dict, after: dict) -> None:
        """F-11-23: a saved selection holds the same faces after an edit that numbers them anew.

        The ladder maps each selection as it maps a named region, in a table of its own. Members it cannot
        read (an edge, a body, a name) stay as they are.
        """
        from dataclasses import replace  # noqa: PLC0415

        from ..semantic.ids import new_revision_id, new_surface_region_id  # noqa: PLC0415
        from ..semantic.reconcile import Outcome, Reconciler  # noqa: PLC0415
        from ..semantic.region import (  # noqa: PLC0415
            NameTriple, PublishIntent, SemanticRegion, SemanticRole, TopologicalEntityRef)
        from ..semantic.rules import SelectionMode  # noqa: PLC0415

        document = ctx.document.Name
        consumers = None
        for name, selection in saved.items():
            members = ["%s#%s" % (document, member.split("#", 1)[-1]) for member in selection.members]
            if all(before.get(member) == after.get(member) for member in members):
                continue
            consumers = object_consumers(ctx.document) if consumers is None else consumers
            table, old, new = RegionTable(), new_revision_id(), new_revision_id()
            region = SemanticRegion(sem_id=new_surface_region_id(), names=NameTriple.from_display("Saved"),
                                    role=SemanticRole.WALL, intent=PublishIntent.PUBLISH_AS_SURFACE)
            table.add_region(region)
            kept = []
            for member in members:
                body, _dot, face = member.split("#", 1)[1].rpartition(".")
                if member in before:
                    table.membership(region.sem_id, old).add(TopologicalEntityRef(body, face, document), before[member])
                else:
                    kept.append(member.split("#", 1)[1])
            report = Reconciler(lineage=ctx.lineage, consumers=consumers, before=before).reconcile(
                table, from_revision=old, to_revision=new, after=after)
            found = [f"{ref.object_name}.{ref.subelement}" for ref in table.membership(region.sem_id, new).members]
            held = tuple(dict.fromkeys(kept + found))
            mode = selection.mode if held or selection.rule is None else SelectionMode.RULE
            self._regions.selections.replace_selection(replace(selection, members=held, mode=mode))
            if any(outcome.outcome is not Outcome.ACCEPTED for outcome in report.outcomes):
                ctx.warnings.append(
                    f"saved selection {name!r}: some of its faces were lost or changed too much to be sure of "
                    f"them; {len(held)} are selected now. Look at them (Named Regions > Selection Sets) and save "
                    "the selection again if they are wrong")

    def _memberships_at(self, revision) -> list:
        return [m for (_sem_id, at), m in self._regions.memberships.items() if at == revision and (m.members or m.lost)]

    @staticmethod
    def _without(after, objects) -> dict:
        if not objects:
            return after
        return {r: s for r, s in after.items() if r.rsplit("#", 1)[-1].split(".", 1)[0] not in objects}

    def _mark_stale(self, revision, held=None) -> None:
        """F-11-27: names on a body in error are out of date, whatever set them."""
        held = bodies_in_error(self._document) if held is None else held
        for membership in self._memberships_at(revision) if held else ():
            if any(member.object_name in held for member in membership.members):
                membership.status = RegionStatus.STALE

    def follow_names(self) -> None:
        """F-11-27: after an edit no command made (a size typed in the property editor, Undo, Redo) the names of the
        head go to the faces that are the named ones now. On a body in error they stay, out of date."""
        from ..semantic.follow import in_place, moved_as_one  # noqa: PLC0415
        from ..semantic.reconcile import Outcome, Reconciler  # noqa: PLC0415

        head, rows = self.head, self._memberships_at(self.head)
        after = document_signatures(self._document) if rows else None
        if after is None:
            return
        held = bodies_in_error(self._document)
        after = self._without(after, held)
        if not held and not any(m.lost or m.status is RegionStatus.STALE for m in rows) and in_place(rows, after):
            return
        origin = new_revision_id()  # the names as they were; the head gets them mapped
        for row in rows:
            self._regions.memberships[(row.sem_id, origin)] = replace(
                row, revision=origin, members=list(row.members), signatures=dict(row.signatures), lost=list(row.lost))
        try:
            report = Reconciler(
                lineage=moved_as_one(rows, after), consumers=object_consumers(self._document),
                held=held,
                before={key: signature for row in rows for key, signature in row.signatures.items()},
            ).reconcile(self._regions, from_revision=origin, to_revision=head, after=after)
        finally:
            for row in rows:
                self._regions.memberships.pop((row.sem_id, origin), None)
        for outcome in report.outcomes:
            membership = self._regions.memberships.get((outcome.sem_id, head))
            if membership is not None and membership.members:
                if outcome.outcome is not Outcome.ACCEPTED:
                    membership.status = RegionStatus.STALE
        self._mark_stale(head, held)

    def give_back_names(self, kept, renamed) -> list:
        """F-11-22: a Paste gives the regions a Cut took along, `kept` [(region, its row)], to the pasted bodies;
        `renamed` is {cut object: pasted one}. The region is the same one, with its ID, so an interface pair has its
        side again. It joins the Paste's undo step while that is open. Returns the regions left out: their name is
        another region's now."""
        table, head, left = self._regions, self.head, []
        before, before_key = _freeze(vars(table)), self._state_key(head)
        now = document_signatures(self._document) or {}
        self._open_transaction(SimpleNamespace(command_id="Paste"))
        try:
            for region, row in kept:
                here = table.regions.get(region.sem_id)
                if here is None and any(r.export_name == region.export_name for r in table.regions.values()):
                    left.append(region)
                    continue
                if here is None:
                    here = replace(region)
                    table.add_region(here)
                    table.membership(here.sem_id, head).take(replace(row, members=[]))
                membership = table.membership(here.sem_id, head)
                if any(member in membership.members for member in row.members):
                    continue  # the Cut was undone
                here.remainder_of = tuple(dict.fromkeys(
                    renamed.get(name, name) for name in (*here.remainder_of, *region.remainder_of)))
                for member in list(membership.members):  # on what the Cut showed again below the body
                    if member.object_name in renamed:
                        membership.remove(member)
                for member in row.members:
                    pasted = replace(member, object_name=renamed[member.object_name])
                    membership.add(pasted, now.get(str(pasted)))
            self._record_semantics(head, head, before, before_key)
        finally:
            self._commit_transaction()
        return left

    def _membership_unchanged(self, sem_id, parent, child) -> bool:
        """Whether *sem_id* holds the same faces, with the same signatures, in *child* as in *parent*."""
        memberships = self._regions.memberships
        before, after = memberships.get((sem_id, parent)), memberships.get((sem_id, child))
        if before is None or after is None:
            return False
        return (list(map(str, before.members)) == list(map(str, after.members))
                and before.signatures == after.signatures and before.status == after.status)

    # -- document transactions -------------------------------------------
    #
    # Duck-typed and guarded. A document that does not do transactions -- a
    # stub in a unit test, an older FoamCAD -- must not make every command
    # fail; the revision-level guarantee still holds, and the geometry-level
    # one is simply absent, as it was everywhere before this.

    def begin_undo_group(self, label: str) -> bool:
        """BUG-2298: fold every command until `end_undo_group` into ONE undo step.

        Opens a single document transaction; the per-command open/commit
        become no-ops while it is open, so a many-step workflow is undone
        with one Ctrl+Z. An abort (a failing command or `end_undo_group(False)`)
        undoes the whole group. Returns False when the document cannot
        transact (the group is then simply not applied).
        """
        document = self._document
        if getattr(self, "_group_open", False) or getattr(document, "openTransaction", None) is None:
            return False
        self._group_open = False
        self._open_transaction(SimpleNamespace(command_id=label))
        self._group_open = True
        return True

    def end_undo_group(self, commit: bool = True) -> None:
        if not getattr(self, "_group_open", False):
            return
        self._group_open = False
        if commit:
            self._commit_transaction()
        else:
            self._abort_transaction()

    def _open_transaction(self, command: Command) -> None:
        if getattr(self, "_group_open", False) or getattr(self, "_joined", False):  # BUG-4397: see execute
            return
        document = self._document
        opener = getattr(document, "openTransaction", None)
        if opener is None:
            return
        try:
            # A console document ships with undo OFF (`UndoMode == 0`), and a
            # transaction on one is *inert*: openTransaction and
            # abortTransaction both succeed and do nothing at all. The rollback
            # looked like it worked and the geometry stayed.
            #
            # So the Facade turns undo on rather than hoping its caller did.
            # §16.5's rollback and FC10's dry-run are guarantees this class
            # makes; resting them on a document property nobody set is resting
            # them on luck. A GUI document already has it on, so this changes
            # nothing there.
            if getattr(document, "UndoMode", 1) == 0:
                document.UndoMode = 1
                _apply_undo_depth(document)
            self._stale_before = _stale_names(document)
            named = command.command_id
            params = getattr(command, "params", None)  # an undo group opens with a label only (begin_undo_group)
            if named == "CAD.BATCH":  # M7 D-B051-2
                steps = (params or {}).get("steps") or ()
                named = batch_named_after(s.get("operation") for s in steps if isinstance(s, dict))
            self._open_label = undo_label_for(named, params if named == command.command_id else None)
            opener(self._open_label)
            # BUG-1441/378: FoamCAD would park an empty "-> label" step on the active document.
            from .history import park_active_document  # noqa: PLC0415

            self._parked_active = park_active_document(document)
        except Exception:  # noqa: BLE001 - never fail a command over bookkeeping
            pass

    def _unpark_active(self) -> None:
        """Give the application its active document back (see `history.park_active_document`)."""
        name, self._parked_active = getattr(self, "_parked_active", None), None
        if name:
            from .history import restore_active_document  # noqa: PLC0415

            restore_active_document(name)

    def _abort_transaction(self) -> None:
        """Undo everything the handler did to the document."""
        if getattr(self, "_joined", False):  # BUG-4397: the open transaction is another edit's, not ours to abort
            return
        self._group_open = False
        aborter = getattr(self._document, "abortTransaction", None)
        if aborter is None:
            self._unpark_active()
            return
        try:
            aborter()
        except Exception:  # noqa: BLE001
            pass
        self._close_idle_transaction(abort=True)
        self._unpark_active()
        self._settle_after_abort()

    def _settle_after_abort(self) -> None:
        """Rebuild what the aborted command left marked stale (BUG-119).

        Undo restores every property, shapes included, but not the recompute
        status: a loft the failed edit broke came back with its old shape and
        still marked Touched/Invalid. Only those objects are rebuilt, from
        their restored inputs; anything stale before the command (a held
        rebuild, a pending user edit) is left as it was.

        BUG-3872: rebuilding one of them touches its dependents (a Chamfer on the
        rebuilt Fillet stayed Touched after the rollback), so what that rebuild
        marked stale is rebuilt too, each object at most once.
        """
        document = self._document
        before = getattr(self, "_stale_before", None)
        self._stale_before = None
        if before is None or not callable(getattr(document, "recompute", None)):
            return
        done = set(before)
        while True:
            stale = [o for o in getattr(document, "Objects", ()) or ()
                     if o.Name not in done and _is_stale(o)]
            if not stale:
                return
            done.update(o.Name for o in stale)
            try:
                document.recompute(stale, True)
            except Exception:  # noqa: BLE001 - never mask the original failure
                return

    def _restore_semantics(self, snapshot: dict | None) -> None:
        """Put the region table back as `snapshot` found it.

        Called on two paths: a dry run, which must leave nothing behind at all,
        and a rollback, where a committed command failed partway. Never on a
        successful commit -- there the handler's changes to this table ARE the
        command.

        In place, not by rebinding `self._regions`: the query facade, the GUI
        panels and every already-built HandlerContext hold the same object, and
        swapping the Facade's reference would leave all of them looking at the
        table the preview dirtied.

        `vars()` rather than the two named fields, because the table carries
        more than its own dataclass declares -- `param.handlers` parks the
        parameter registry on it, so a dry run of PARAM.SET moved values there
        too, and a restore that knew only about regions and memberships would
        put half of the preview back.
        """
        if snapshot is None:
            return
        state = vars(self._regions)
        state.clear()
        state.update(snapshot)

    # -- undo alignment ---------------------------------------------------

    def _state_key(self, head):
        """BUG-2328: the content key of the names at `head`, taken with the rollback snapshot; None if unkeyable."""
        document = self._document
        if document is None or not hasattr(document, "addObject"):
            return None
        from ..revision.persistence import state_key  # noqa: PLC0415
        try:
            return state_key(self._regions, head)
        except Exception:  # noqa: BLE001 - the origin is then encoded from the snapshot
            return None

    def _record_semantics(self, head, parent, before_snapshot, before_key=None) -> None:
        """Write the head's names into the open transaction (see persistence)."""
        from ..revision.persistence import (  # noqa: PLC0415
            HeadStateMismatch, head_state, is_empty_state, known_text, read_undo_record, verify_head_state,
            write_undo_record)

        document = self._document
        if document is None or not hasattr(document, "addObject"):
            return
        try:
            text = head_state(self._regions, head)
            existing = read_undo_record(document, cached=True)
            # BUG-2328: already recorded, so write_undo_record would change nothing; the origin (a second
            # encoding of every name and parameter) is only needed when the record would change.
            if existing == text:
                return
            # BUG-2328: the origin's text is reused only for the same content key, taken from the live
            # table when the snapshot was; FOAMCAD_VERIFY_INCREMENTAL=1 encodes the snapshot as well.
            origin = known_text(before_key) if before_key is not None else None
            if origin is None or verify_head_state():
                thawed = head_state(before_snapshot, parent)
                if origin is not None and origin != thawed:
                    raise HeadStateMismatch(f"reused origin text differs from the snapshot's at {parent}")
                origin = thawed
            # A command that left the names as it found them writes nothing.
            # Otherwise a read -- PARAM.COMPARE before Apply Variant -- became
            # an undo step of its own whenever the record was absent or stale
            # (a reopened or renamed document), and one Undo of the variant
            # took two presses (L7-002). A stale record is harmless: Undo
            # restores it and sync_semantics_from_document rebinds the name.
            if text == origin:
                return
            if existing is None:
                # Nothing named before or after: no record needed. A command
                # that removed the last name must still write one (ISSUE-26),
                # or it is no undo step and Undo cannot restore the name.
                if is_empty_state(text) and is_empty_state(origin):
                    return
                if self._semantic_origin is None:
                    self._semantic_origin = origin
            write_undo_record(document, text, existing)
        except HeadStateMismatch:
            raise  # BUG-2328 verification: a wrong undo record is a bug, not bookkeeping
        except Exception:  # noqa: BLE001 - never fail a command over bookkeeping
            pass

    def sync_semantics_from_document(self) -> bool:
        """After a native Undo/Redo: take the names the document now records.

        The history observer calls this once it has recorded the undo as a
        checkpoint revision, so the names are keyed to that new head.
        """
        from ..revision.persistence import (  # noqa: PLC0415
            read_undo_record, restore_head_state)

        document = self._document
        if document is None or not hasattr(document, "getObject"):
            return False
        text = read_undo_record(document)
        if text is None:
            if self._semantic_origin is None:
                return False
            text = self._semantic_origin
        restore_head_state(self._regions, text, self.head)
        from ..param.configs import adopt  # noqa: PLC0415
        from ..param.registry import registry_of  # noqa: PLC0415

        adopt(registry_of(self._regions), document)  # a record an older version wrote
        self._regions.bind_document(getattr(document, "Name", "") or "")
        if not getattr(document, "isTouched", bool)():  # else what comes after the undo rebuilds it first
            self.follow_names()
        return True

    def carry_membership_to_head(self, parent) -> None:
        """Public for the native-edit observer: a checkpoint revision keeps
        its parent's names instead of starting empty."""
        if parent is not None and parent != self.head:
            self._carry_membership(parent, self.head)
            self.follow_names()

    def _commit_transaction(self) -> None:
        if getattr(self, "_group_open", False) or getattr(self, "_joined", False):  # BUG-4397: see execute
            return
        committer = getattr(self._document, "commitTransaction", None)
        if committer is None:
            self._unpark_active()
            return
        try:
            committer()
        except Exception:  # noqa: BLE001
            pass
        self._close_idle_transaction(abort=False)
        self._unpark_active()

    def _close_idle_transaction(self, *, abort: bool) -> None:
        """Close the transaction `_open_transaction` named if nothing used it.

        `openTransaction` only names an application-level transaction; the
        document opens it on its first change. A command that changed nothing
        (PREP.ANALYZE, any dry run) left it pending, so the next unrelated
        change -- Surface Quality's face colours -- became an undo step named
        after that command (ISSUE-25).
        """
        import sys  # noqa: PLC0415

        app = sys.modules.get("FoamApp")
        getter = getattr(app, "getActiveTransaction", None)
        if getter is None:
            return
        try:
            if getattr(self._document, "HasPendingTransaction", True):
                return
            active = getter()
            label = getattr(self, "_open_label", None)
            if active and label and active[0] == label:
                app.closeActiveTransaction(abort)
        except Exception:  # noqa: BLE001 - never fail a command over bookkeeping
            pass

    def _carry_membership(self, parent, child: _SemanticId) -> None:
        """A child revision inherits its parent's membership.

        Membership is per-revision (§12.18), so a new revision starts empty.
        Reconciliation is what normally fills it, and reconciliation needs
        geometry to read; without it, the child inherited *nothing*. Every
        region emptied, and §12.16's "no empty published region" gate blocked
        publication on a model nobody had touched.

        Not hypothetical. Every FC7 naming command changes no geometry, and
        `SEM.RENAME.DISPLAY` is *semantically inert*, so it skips
        reconciliation entirely by design (Contract A.2). Renaming a patch
        would have deleted its faces.

        Runs before the handler, so a handler can read the members it is about
        to change. Where geometry changed, the ladder overwrites this.
        """
        if parent is None:
            return
        from ..semantic.region import RegionStatus  # noqa: PLC0415

        kept = (RegionStatus.UNMAPPED, RegionStatus.STALE)   # F-11-24: true until the geometry is assigned again
        for (sem_id, revision), membership in list(self._regions.memberships.items()):
            if revision == parent and (membership.members or membership.lost or membership.status in kept):
                self._regions.membership(sem_id, child).take(membership)

    @staticmethod
    def _with_neighbors(infos, built):
        """Fill in each signature's neighbour hashes — rung 8's raw material.

        Two faces are neighbours when they share an edge. OCCT's edge hash
        codes identify an edge within one in-memory shape, which is exactly
        what this needs and all it may assume: the neighbours are resolved
        here, while the shape is open, and stored as content hashes that
        outlive the session. Storing the edge codes themselves would persist a
        number that means nothing tomorrow.

        Indexed by edge rather than compared pairwise. A pairwise scan is
        quadratic in the face count, and FC5 imports arrive with thousands.
        """
        by_edge: dict[int, list[int]] = {}
        for index, info in enumerate(infos):
            for edge in info.edge_hashes:
                by_edge.setdefault(edge, []).append(index)

        out = []
        for index, signature in enumerate(built):
            neighbors: set[int] = set()
            for edge in infos[index].edge_hashes:
                neighbors.update(by_edge.get(edge, ()))
            neighbors.discard(index)
            out.append(
                replace(
                    signature,
                    # Sorted: the tuple is persisted and compared, so it must
                    # not carry set iteration order into a stored artefact.
                    neighbor_hashes=tuple(
                        sorted(signature_hash(built[n]) for n in neighbors)
                    ),
                )
            )
        return out

    def _signatures(self, ctx: HandlerContext):
        """The new revision's face signatures, or None."""
        return document_signatures(ctx.document)

    # -- failure paths ---------------------------------------------------

    def _cancelled(self, command: Command) -> bool:
        return bool(
            command.cancellation_token and command.cancellation_token.is_cancelled
        )

    def _rollback(
        self,
        command: Command,
        trace: LifecycleTrace,
        child: Revision,
        state: LifecycleState,
        reason: str = "",
        ctx: HandlerContext | None = None,
        semantic_snapshot: dict | None = None,
        error_code: str = "",
    ) -> CommandResult:
        """Discard the child; the parent is untouched (16.5, Gate D).

        The handler's artifacts and warnings travel back even though the edit
        was rolled back. 3.8 requires an operation record, deviation
        information, and warnings for healing and defeaturing -- and a user
        whose repair was *refused for exceeding its tolerance* needs that
        evidence more than one whose repair succeeded. Dropping it on the
        rollback path would mean the refusal arrived with no numbers attached.
        """
        # §16.5, the half that was missing: the *document* goes back too. A
        # handler that created three objects and then failed used to leave all
        # three behind, so the parent was untouched in the revision graph and
        # visibly wrong in the tree.
        started = perf_counter()
        self._abort_transaction()
        if ctx is not None:
            ctx.add_time("rollback_s", perf_counter() - started)

        # Only ever non-None for a dry run (`_run` passes it nowhere else). A
        # dry run that *failed* must undo the region table for the same reason
        # a dry run that succeeded must: the handler may have renamed three
        # regions before the fourth raised, and a preview does not get to keep
        # the half it managed.
        #
        # A *committed* command that fails is now undone here too. It used to
        # keep its partial renames while reporting ROLLED_BACK, because the
        # snapshot was taken only for dry runs -- so the document went back, the
        # revision was discarded, and the semantics silently did not.
        self._restore_semantics(semantic_snapshot)

        writer = f"{command.actor.value}:{command.idempotency_key}"
        try:
            self._graph.release(child.rev_id, writer)
            self._graph.discard(child.rev_id)
        except Exception:  # noqa: BLE001 -- never mask the original failure
            pass

        if can_transition(trace.current, state):
            trace.to(state)

        entry = self._record(command, child, state, None, note=reason)

        return CommandResult(
            status=state,
            command_id=command.command_id,
            new_revision=None,
            artifacts=list(ctx.artifacts) if ctx else [],
            # BUG-5223: "Draft moved 56 mm3" beside "nothing was committed": receipts of a change that did not happen
            warnings=[w for w in ctx.warnings if not _CHANGE_RECEIPT.search(w)] if ctx else [],
            recovery=RecoveryInfo(
                rolled_back_to=self._graph.head,
                guidance=(
                    "the previous revision is intact; no document state changed"
                ),
            ),
            journal_entry=entry.entry_id,
            history=trace.history,
            timings=dict(ctx.timings) if ctx else {},
            message=reason or state.value,
            error_code=error_code,
        )

    def _fail(
        self,
        command: Command,
        trace: LifecycleTrace,
        reason: str,
        *,
        conflict: bool = False,
        error_code: str = "",
    ) -> CommandResult:
        if can_transition(trace.current, LifecycleState.FAILED):
            trace.to(LifecycleState.FAILED)
        entry = self._record(
            command, None, LifecycleState.FAILED, None, note=reason
        )
        return CommandResult(
            status=LifecycleState.FAILED,
            command_id=command.command_id,
            recovery=RecoveryInfo(
                rolled_back_to=self._graph.head,
                guidance=(
                    "re-read the current revision and retry"
                    if conflict
                    else "no mutation was attempted"
                ),
            ),
            journal_entry=entry.entry_id,
            history=trace.history,
            message=reason,
            error_code=error_code,
        )

    # -- journaling ------------------------------------------------------

    def _record(
        self,
        command: Command,
        revision: Revision | None,
        status: LifecycleState,
        ctx: HandlerContext | None,
        *,
        note: str = "",
        journal_key: bool = True,
    ) -> JournalEntry:
        """21.1: record actor, command, parameters, and results.

        Failures are journaled too. A log that only records successes is not an
        audit trail.
        """
        return self._journal.append(
            JournalEntry(
                entry_id=_new_op_id(),
                revision=revision.rev_id if revision else command.expected_revision,
                mutation_class=self._policy.mutation_class(via_facade=True),
                command_id=command.command_id,
                actor=command.actor.value,
                source=command.source.value,
                params=command.to_dict()["params"],
                status=status.value,
                created=[str(e) for e in (ctx.created if ctx else [])],
                modified=[str(e) for e in (ctx.modified if ctx else [])],
                deleted=[str(e) for e in (ctx.deleted if ctx else [])],
                semantic_impacts=[str(i.sem_id) for i in (ctx.impacts if ctx else [])],
                idempotency_key=command.idempotency_key if journal_key else "",
                expected_revision=command.expected_revision,
                note=note,
            )
        )
