# SPDX-License-Identifier: LGPL-2.1-or-later
"""Document persistence for FoamCAD metadata (Architecture Contract D.4).

Master Plan 16.3 sets the requirements:

    FoamCAD metadata should be stored inside or alongside the native document
    in a way that:
      - Survives save and reopen.
      - Can be migrated.
      - Can be inspected through the facade.
      - Can be exported to a machine-readable manifest.
      - Does not depend solely on current FoamCAD object labels.

That last clause is the load-bearing one. A FoamCAD `Label` is a user-editable
UI string; `Name` is the internal identifier. Identity keyed on Label would
break the moment someone renamed a body in the tree -- which is exactly the
failure 12.2 exists to prevent. So references here store `Name`, and the
semantic ID is what actually carries identity.

16.3 also says to avoid inventing a new modelling file format. This module
therefore serialises to JSON and lets the caller decide where it lands: a
FoamCAD document property for in-document storage, or a sidecar file. Both
round-trip through the same functions, so the format is testable without
FoamCAD.

FC2 exit criterion: "save/open preserves semantic entities".
"""

from __future__ import annotations

import bisect
import json
import itertools
import os
import re
import sys
import uuid
import weakref
from dataclasses import fields, is_dataclass
from enum import Enum
from operator import attrgetter
from typing import Any

from ..semantic.ids import SemanticId
from ..semantic.names import PROFILES, NameTriple
from ..semantic.region import (
    GeometricSignature,
    InterfacePair,
    PublishIntent,
    RegionStatus,
    RegionTable,
    ReviewState,
    RevisionMembership,
    SemanticRegion,
    SemanticRole,
    SurfaceType,
    TopologicalEntityRef,
)

#: Bump on any incompatible change. 16.3 requires migratability, and a payload
#: that cannot say what shape it is cannot be migrated.
SCHEMA_VERSION = 1

#: The FoamCAD document property FoamCAD metadata lives in. A single opaque
#: string property keeps the document loadable in stock FoamCAD: an unknown
#: property is ignored rather than fatal, so a FoamCAD document degrades to a
#: plain FoamCAD document instead of failing to open.
DOCUMENT_PROPERTY = "FoamCADMetadata"


class PersistenceError(RuntimeError):
    """Stored metadata could not be read."""


class SchemaVersionError(PersistenceError):
    """The payload is from an unsupported schema version (16.3)."""


# ---------------------------------------------------------------- encode


def _encode_signature(sig: GeometricSignature) -> dict:
    encoded = _encode_signature_core(sig)
    if sig.bbox is not None:
        encoded["bbox"] = list(sig.bbox)
    if sig.mapped_name:
        encoded["mapped_name"] = sig.mapped_name
    if sig.peers is not None:
        encoded["peers"] = [list(p) for p in sig.peers]
    if sig.origins:
        encoded["origins"] = list(sig.origins)
        encoded["alone"] = sig.alone
    return encoded


def _encode_signature_core(sig: GeometricSignature) -> dict:
    return {
        "surface_type": sig.surface_type.value,
        "area": sig.area,
        "centroid": list(sig.centroid),
        "normal": list(sig.normal) if sig.normal else None,
        "radius": sig.radius,
        "loop_count": sig.loop_count,
        "edge_count": sig.edge_count,
        "edge_lengths": list(sig.edge_lengths),
        "parent_body": sig.parent_body,
        "parent_volume": str(sig.parent_volume) if sig.parent_volume else None,
        "neighbor_hashes": list(sig.neighbor_hashes),
    }


def _encode_ref(ref: TopologicalEntityRef) -> dict:
    # `object_name` is FoamCAD's internal Name, never Label (16.3).
    return {
        "object_name": ref.object_name,
        "subelement": ref.subelement,
        "document_name": ref.document_name,
    }


def _encode_region(region: SemanticRegion) -> dict:
    payload = {
        "sem_id": str(region.sem_id),
        "display_name": region.names.display_name,
        "export_name": region.names.export_name,
        "profile_name": region.names.profile_name,
        "role": region.role.value,
        "intent": region.intent.value,
        "review_state": region.review_state.value,
        "owner": region.owner,
        "description": region.description,
        "tags": sorted(region.tags),
        "color": list(region.color) if region.color else None,
        "locked": region.locked,
        "remainder_of": list(region.remainder_of),
    }
    # BUG-2254: an interface's pairing and a baffle's declared treatment are region state too; written
    # only when set, so a table without them encodes byte for byte as before.
    if region.pair is not None:
        payload["pair"] = region.pair.to_dict()
    if region.downstream_interpretation:
        payload["downstream_interpretation"] = region.downstream_interpretation
    # FoamMesh hand-off (F2, F4, F15): written only when set, as above.
    if region.mesh_patch_type:
        payload["mesh_patch_type"] = region.mesh_patch_type
    if region.region_type:
        payload["region_type"] = region.region_type
    for key in ("inside_point", "origin", "axis"):
        value = getattr(region, key)
        if value is not None:
            payload[key] = list(value)
    if region.cad:
        payload["cad"] = region.cad
    return payload


def _encode_membership(m: RevisionMembership) -> dict:
    encoded = {
        "sem_id": str(m.sem_id),
        "revision": str(m.revision),
        "members": [_encode_ref(r) for r in m.members],
        "status": m.status.value,
        "signatures": {k: _encode_signature(v) for k, v in sorted(m.signatures.items())},
    }
    if m.lost:
        encoded["lost"] = [_encode_signature(s) for s in m.lost]
    if m.review_before is not None:
        encoded["review_before"] = m.review_before.value
    return encoded


def encode(table: RegionTable) -> dict:
    """Serialise the region table to a plain dict.

    Sorted throughout: 20.5 requires deterministic output for repeated
    processing of the same revision, and a document that produces a different
    byte string on every save makes its own diffs unreadable.

    Regions are the exception: they keep the table's order, the order they were created in (BUG-2382). A
    region id is a ULID whose tail is random within a millisecond, so id order reordered regions created
    in the same millisecond on every Undo and reopen. The same table still gives the same bytes.
    """
    payload = {
        "schema_version": SCHEMA_VERSION,
        "regions": [_encode_region(region) for region in table.regions.values()],
        "memberships": [
            _encode_membership(table.memberships[key])
            for key in sorted(table.memberships, key=lambda k: (str(k[0]), str(k[1])))
        ],
    }
    # Named selections and the parameter registry are parked on the table by
    # their handlers; they are document state and must survive a reopen too.
    library = getattr(table, "selections", None)
    if library is not None and getattr(library, "selections", None):
        payload["selections"] = library.to_dict()
    from ..param.registry import registry_of

    registry = registry_of(table)
    if registry is not None and (len(registry) or getattr(registry, "configurations", None)):
        payload["parameters"] = registry.to_dict()
    return payload


def to_json(table: RegionTable, *, indent: int | None = None) -> str:
    return json.dumps(encode(table), indent=indent, sort_keys=True)


# ---------------------------------------------------------------- decode


def _decode_signature(payload: dict) -> GeometricSignature:
    return GeometricSignature(
        surface_type=SurfaceType(payload["surface_type"]),
        area=payload["area"],
        centroid=tuple(payload["centroid"]),
        normal=tuple(payload["normal"]) if payload.get("normal") else None,
        radius=payload.get("radius"),
        loop_count=payload.get("loop_count", 1),
        edge_count=payload.get("edge_count", 0),
        edge_lengths=tuple(payload.get("edge_lengths", ())),
        parent_body=payload.get("parent_body", ""),
        parent_volume=(
            SemanticId.parse(payload["parent_volume"])
            if payload.get("parent_volume")
            else None
        ),
        neighbor_hashes=tuple(payload.get("neighbor_hashes", ())),
        bbox=tuple(payload["bbox"]) if payload.get("bbox") else None,
        mapped_name=payload.get("mapped_name", ""),
        peers=(tuple(tuple(p) for p in payload["peers"]) if payload.get("peers") is not None else None),
        origins=tuple(payload.get("origins", ())),
        alone=bool(payload.get("alone", False)),
    )


def _decode_ref(payload: dict) -> TopologicalEntityRef:
    return TopologicalEntityRef(
        object_name=payload["object_name"],
        subelement=payload["subelement"],
        document_name=payload.get("document_name", ""),
    )


def _decode_pair(payload: dict) -> InterfacePair:
    def sid(key):
        return SemanticId.parse(payload[key]) if payload.get(key) else None
    # The FoamMesh fields (F3) are absent from a file written before them; they read as not recorded.
    return InterfacePair(side_a=sid("side_a"), side_b=sid("side_b"), parent_a=sid("parent_a"),
                         parent_b=sid("parent_b"), kind=payload.get("kind", "interface"),
                         transform=payload.get("transform"), match_tolerance=payload.get("match_tolerance"),
                         check=payload.get("check"), zone=sid("zone"), sector_count=payload.get("sector_count"))


def _decode_region(payload: dict) -> SemanticRegion:
    profile_name = payload.get("profile_name", "openfoam")
    if profile_name not in PROFILES:
        raise PersistenceError(
            f"region {payload.get('sem_id')} references unknown exporter profile "
            f"{profile_name!r}; known profiles: {sorted(PROFILES)}"
        )
    region = SemanticRegion(
        sem_id=SemanticId.parse(payload["sem_id"]),
        names=NameTriple(
            display_name=payload["display_name"],
            export_name=payload["export_name"],
            profile_name=profile_name,
        ),
        role=SemanticRole(payload["role"]),
        # `intent` and `review_state` post-date schema v0, so a document saved
        # before them has neither. Both default rather than raise, because a
        # v0 document is a real thing a user can still open and must not lose
        # its names to a KeyError.
        #
        # The defaults are the conservative ones, which matters more than the
        # migration itself: AUTHORING_GEOMETRY means publication is opt-in
        # (16.4), so a legacy region cannot start publishing as a side effect
        # of being read by a newer build; UNREVIEWED means an old mapping has
        # to earn its review state under 12.15 rather than inherit one.
        intent=PublishIntent(payload.get("intent", PublishIntent.AUTHORING_GEOMETRY)),
        review_state=ReviewState(payload.get("review_state", ReviewState.UNREVIEWED)),
        owner=payload.get("owner", ""),
        description=payload.get("description", ""),
        tags=frozenset(payload.get("tags", ())),
        color=tuple(payload["color"]) if payload.get("color") else None,
        # BUG-2254: absent in a file written before it was persisted; that reads as unpaired.
        pair=_decode_pair(payload["pair"]) if payload.get("pair") else None,
        downstream_interpretation=payload.get("downstream_interpretation", ""),
        mesh_patch_type=payload.get("mesh_patch_type"),
        region_type=payload.get("region_type"),
        inside_point=tuple(payload["inside_point"]) if payload.get("inside_point") else None,
        origin=tuple(payload["origin"]) if payload.get("origin") else None,
        axis=tuple(payload["axis"]) if payload.get("axis") else None,
        cad=payload.get("cad"),
    )
    # Set last: a locked region rejects mutation, and the constructor would
    # otherwise have to be trusted to apply fields in the right order.
    region.remainder_of = tuple(payload.get("remainder_of", ()))
    region.locked = payload.get("locked", False)
    return region


def decode(payload: dict, dropped: dict | None = None) -> RegionTable:
    """Rebuild a region table from stored metadata.

    Raises rather than salvaging. Silently dropping an unreadable region would
    mean a boundary quietly losing its name between save and open -- the exact
    class of failure 12.16's gates exist to make impossible.

    F-11-22: a membership whose region is not stored holds no name, so it is left out and costs no other name;
    *dropped* receives {region id: [its members]}.
    """
    if not isinstance(payload, dict):
        raise PersistenceError(f"expected a metadata object, got {type(payload).__name__}")

    version = payload.get("schema_version")
    if version is None:
        raise PersistenceError("metadata has no schema_version")
    if not isinstance(version, (int, float)):
        raise PersistenceError(f"metadata schema_version {version!r} is not a number")
    if version > SCHEMA_VERSION:
        raise SchemaVersionError(
            f"metadata is schema version {version}; this build reads up to "
            f"{SCHEMA_VERSION}. Open with a newer FoamCAD, or the document's "
            f"semantic entities would be silently lost."
        )

    table = RegionTable()

    for entry in payload.get("regions", []):
        table.add_region(_decode_region(entry))

    for entry in payload.get("memberships", []):
        sem_id = SemanticId.parse(entry["sem_id"])
        revision = SemanticId.parse(entry["revision"])
        if sem_id not in table.regions:
            if dropped is not None:
                held = dropped.setdefault(str(sem_id), [])
                held.extend(m for m in (f"{r['object_name']}.{r['subelement']}".rstrip(".")
                                        for r in entry.get("members", [])) if m not in held)
            continue
        membership = table.membership(sem_id, revision)
        membership.status = RegionStatus(entry.get("status", "current"))
        for ref_payload in entry.get("members", []):
            membership.members.append(_decode_ref(ref_payload))
        membership.signatures = {
            k: _decode_signature(v) for k, v in entry.get("signatures", {}).items()
        }
        membership.lost = [_decode_signature(s) for s in entry.get("lost", ())]
        if entry.get("review_before"):
            membership.review_before = ReviewState(entry["review_before"])

    if payload.get("selections"):
        from ..semantic.rules import RuleLibrary

        table.selections = RuleLibrary.from_dict(payload["selections"])
    if payload.get("parameters"):
        from ..param.registry import REGISTRY_ATTRIBUTE, ParameterRegistry

        setattr(table, REGISTRY_ATTRIBUTE,
                ParameterRegistry.from_dict(payload["parameters"]))
    return table


def from_json(text: str, dropped: dict | None = None) -> RegionTable:
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise PersistenceError(f"stored metadata is not valid JSON: {exc}") from exc
    return decode(payload, dropped)


# ------------------------------------------------- FoamCAD document I/O

#: F-11-22: hashes of the stored texts that could not be read; a save never puts other names in their place
_UNREAD_TEXTS: set = set()


def _keeps_unread(stored: str, table: RegionTable) -> bool:
    """Whether *stored* holds names this build could not read, so that writing *table* would lose them."""
    if not stored:
        return False
    if hash(stored) not in _UNREAD_TEXTS and not table.regions and '"sem_id"' in stored:
        try:
            from_json(stored)
        except Exception:  # noqa: BLE001 - whatever is wrong with it, it could not be read
            _UNREAD_TEXTS.add(hash(stored))
    return hash(stored) in _UNREAD_TEXTS


def dropped_text(sem_id: str, members: list) -> str:
    """F-11-22: what the user is told about one entry left out at opening."""
    return (f"the file holds faces or bodies of a named region that is not in it any more ({sem_id}: "
            f"{shown_members(members)}); this entry was left out, all other names are kept")


def shown_members(members: list) -> str:
    return ", ".join(members[:6]) + (", ..." if len(members) > 6 else "") or "-"


def _warn(text: str) -> None:
    app = sys.modules.get("FoamApp")  # this module stays importable without FoamCAD
    if app is not None:
        app.Console.PrintWarning(f"[FoamCAD] {text}\n")


def save_to_document(doc: Any, table: RegionTable) -> None:
    """Store metadata in a FoamCAD document (16.3).

    Uses a hidden String property so the payload travels inside the .foamcad and
    survives save/reopen without a sidecar the user could lose.

    `doc` is untyped on purpose: this module must stay importable without
    FoamCAD so the format is testable on plain CPython, and the Worker build
    can read metadata without a GUI.
    """
    if not hasattr(doc, DOCUMENT_PROPERTY):
        doc.addProperty(
            "App::PropertyString",
            DOCUMENT_PROPERTY,
            "FoamCAD",
            "FoamCAD semantic metadata (do not edit by hand)",
        )
        # Hidden: it is machine state, and a user editing raw JSON in the
        # property editor could corrupt every name in the document.
        try:
            doc.setPropertyStatus(DOCUMENT_PROPERTY, "Hidden")
        except Exception:  # noqa: BLE001 -- cosmetic only; never fail a save
            pass

    if _keeps_unread(getattr(doc, DOCUMENT_PROPERTY), table):
        _warn("the named regions stored in this file could not be read; they are kept as they are and not replaced")
        return
    setattr(doc, DOCUMENT_PROPERTY, to_json(table))


def load_from_document(doc: Any, dropped: dict | None = None) -> RegionTable:
    """Read metadata from a FoamCAD document (16.3).

    A document with no FoamCAD metadata is a plain FoamCAD document, not an
    error: 19.2 and FC1 exit criterion 4 require stock documents to open.

    *dropped*: see `decode`; a caller that does not ask for it has the entries written to the report.
    """
    payload = getattr(doc, DOCUMENT_PROPERTY, None)
    if not payload:
        return RegionTable()
    from ..param.configs import adopt  # noqa: PLC0415
    from ..param.registry import registry_of  # noqa: PLC0415

    lost = {} if dropped is None else dropped
    try:
        table = from_json(payload, lost)
    except Exception:
        _UNREAD_TEXTS.add(hash(payload))
        raise
    if dropped is None:
        for sem_id, members in lost.items():
            _warn(dropped_text(sem_id, members))
    adopt(registry_of(table), doc)
    return table


def carry_to_head(table: RegionTable, head) -> int:
    """Give *head* the memberships of the newest revision stored in *table*; returns how many regions it carried.

    FC-5: a table saved without its workflow history (this module's `save_to_document` alone) reopens onto a fresh
    `RevisionGraph` whose head no stored membership names, so every name looked empty: CFD Data showed nothing and
    Publish blocked. Revision ids are ULIDs and sort by creation time, so the newest stored revision is the head the
    table was saved at; its rows are copied as `_carry_membership` copies a parent's. A table that already has rows
    at *head* is left alone.
    """
    if any(revision == head for _sem_id, revision in table.memberships):
        return 0
    stored = [revision for sem_id, revision in table.memberships if sem_id in table.regions]
    if not stored:
        return 0
    newest = max(stored, key=lambda revision: revision.ulid)
    carried = 0
    for (sem_id, revision), membership in list(table.memberships.items()):
        if revision != newest or sem_id not in table.regions:
            continue
        table.membership(sem_id, head).take(membership)
        carried += 1
    return carried


def has_metadata(doc: Any) -> bool:
    return bool(getattr(doc, DOCUMENT_PROPERTY, None))


# ------------------------------------------------- undoable head state
#
# The region table lives outside FoamCAD's transactions, so a native Undo
# reverted the geometry and left the names behind -- and a names-only command
# added no undo entry at all. The current head's names are therefore also
# written, inside the command's transaction, to a hidden document object: the
# document's own undo stack then carries them, and Undo of "Name Surface" is
# one step like any other.

UNDO_RECORD_OBJECT = "FoamCADSemantics"
UNDO_RECORD_PROPERTY = "FoamCADState"
# BUG-2328 (round 5): a long record is kept in pieces -- FoamCADState, FoamCADState1, ... (UNDO_RECORD_COUNT of them;
# a document without that property has the whole text in FoamCADState) -- so a command that changes a few parameters
# sets a few short strings instead of the whole record (a string property costs about 1.4 us per KB to set). The
# pieces end after a parameter whose id ends in 0 or 1 (1 in 16 of them), so they depend on the content alone and an
# inserted parameter changes only the piece it lands in.
UNDO_RECORD_COUNT = "FoamCADStateChunks"
_CHUNK_MIN = 16384
_CHUNK_END = re.compile(r'"param_id": "[^"]*[01]"|"parameters": \[')
#: A piece also ends at the start of the parameter list, so the registry header before it (evaluation order, built
#: flags: both change with every new parameter) is a piece of its own and the list is matched apart from it.
_ANCHOR = '"parameters": ['
#: document Name -> [the pieces last written, the stamp written with them, the text]. The stamp (FoamCADStateStamp,
#: unique per write in this process) lets a command take the record's text without reading every piece back: Undo,
#: Redo, an aborted transaction or another writer leave a different stamp, and the record is then read in full.
_LAST_CHUNKS: dict = {}
UNDO_RECORD_STAMP = "FoamCADStateStamp"
_STAMP_BASE = uuid.uuid4().hex[:12]
_STAMP_COUNT = itertools.count(1)


def _split(text: str) -> list:
    ends = [m.end() for m in _CHUNK_END.finditer(text)]
    return [text[a:b] for a, b in zip([0] + ends, ends + [len(text)])]


def _chunks(text: str) -> list:
    return [text] if len(text) < _CHUNK_MIN else _split(text)


def _holds(chunks: list, text: str) -> bool:
    """`"".join(chunks) == text`, without building the join."""
    if sum(map(len, chunks)) != len(text):
        return False
    pos = 0
    for c in chunks:
        if not text.startswith(c, pos):
            return False
        pos += len(c)
    return True


def _resplit(old: list, text: str):
    """`_split(text)` from `old` (`_split` of an earlier text): the old pieces `text` still starts and ends with are
    kept and only the span between them is searched. None when that cannot give the full split's answer."""
    n = len(old)
    if n < 2:
        return _split(text)
    pos, i = 0, 0
    while i < n - 1 and text.startswith(old[i], pos):  # every piece but the last ends at a piece end
        pos += len(old[i])
        i += 1
    end, j = len(text), n
    while j - 1 > i and text.endswith(old[j - 1], pos, end):  # pieces after the first start at one
        end -= len(old[j - 1])
        j -= 1
    middle = text[pos:end]
    ends = [m.end() for m in _CHUNK_END.finditer(middle)]
    if j < n and middle and (not ends or ends[-1] != len(middle)):
        return None  # the piece end before the kept tail went away (a removal)
    if j == n:  # the tail is re-split too: as in `_split`, the last piece runs from the last end to the text's end
        cuts = [0] + ends + [len(middle)]
    else:  # the span ends where the kept tail starts, at a piece end
        cuts = [0] + ends if middle else [0]
    return old[:i] + [middle[a:b] for a, b in zip(cuts, cuts[1:])] + old[j:]


def _chunks_from(old: list, text: str) -> list:
    """`_chunks(text)`, re-splitting only what changed since `old` (the pieces of an earlier text): the header up to
    the parameter list is split anew (it is short), and the rest keeps the old pieces it still starts and ends with
    (a whole-text search costs about as much as the string property set it saves)."""
    if len(text) < _CHUNK_MIN or len(old) < 2:
        return _chunks(text)
    out = None
    at = text.find(_ANCHOR)
    k = next((i for i, c in enumerate(old) if c.endswith(_ANCHOR)), None)
    if at >= 0 and k is not None:
        at += len(_ANCHOR)
        rest = _resplit(old[k + 1:], text[at:])
        if rest is not None:
            out = _split(text[:at])[:-1] + rest  # the head's split ends with an empty piece at the anchor
    elif at < 0 and k is None:
        out = _resplit(old, text)
    if out is None:
        out = _split(text)
    if verify_head_state() and out != _chunks(text):
        raise HeadStateMismatch("incremental undo record pieces differ from a full split (BUG-2328)")
    return out


def _table_from_state(state: dict) -> RegionTable:
    table = RegionTable.__new__(RegionTable)
    vars(table).update(state)
    return table


class HeadStateMismatch(AssertionError):
    """BUG-2328 verification: the memoised undo record differs from the full encode. A bug, never a user error."""


def verify_head_state() -> bool:
    """FOAMCAD_VERIFY_INCREMENTAL=1 (run_checks, the BUG-2328 tests): encode the old way too and compare."""
    return os.environ.get("FOAMCAD_VERIFY_INCREMENTAL") == "1"


def head_state(table: RegionTable | dict, head: Any) -> str:
    """The names that apply at `head`, as compact JSON.

    BUG-2328: built from memoised pieces (see HEAD-STATE-DESIGN in plan-021 1EH); the text is the one
    `_head_state_full` gives, byte for byte, which FOAMCAD_VERIFY_INCREMENTAL=1 checks on every call.
    """
    if isinstance(table, dict):
        table = _table_from_state(table)
    try:
        text = state_text(table, head)
    except _Unkeyable:
        text = None
    if text is None or verify_head_state():
        full = _head_state_full(table, head)
        if text is not None and text != full:
            raise HeadStateMismatch(f"head_state pieces differ from the full encode at {head}")
        text = full
    return text


class _Unkeyable(Exception):
    pass


_PIECES: dict = {}  # content key -> JSON text of one parameter / region / membership
_TEXTS: dict = {}  # whole-state content key -> head_state text
_LIMIT = 20000


def forget_closed_pieces() -> None:
    """Drop the memoised pieces and texts when a document closes (open-190 A-D2).

    Parameter keys carry process-unique stamps, so a closed document's entries are never looked up again; kept
    until the cap, they pinned pymalloc arenas (+11 MiB per airliner open/close). Open documents re-memoise.
    The snapshot dirty lists too: a document opened and closed with no command left its 170 parameter keys there
    until the 4096 cap. Dropping them counts as a bulk change (LOST), so the next snapshot recopies everything.
    """
    from ..param import registry  # noqa: PLC0415
    from ..semantic import names  # noqa: PLC0415

    _PIECES.clear()
    _TEXTS.clear()
    if registry.DIRTY_KEYS or registry.DIRTY_PARAMETERS:
        registry.LOST[0] += 1
        registry.DIRTY_KEYS.clear()
        registry.DIRTY_PARAMETERS.clear()
    names.DIRTY.clear()  # an emptied DIRTY with WRITES moved on reads as "every parameter written"


def _key(value):
    """A hashable key equal only for values that encode to the same JSON (BUG-2328).

    Built from content, field by field, so an in-place mutation changes it: no counter, nothing to bump.
    """
    cls = value.__class__
    kind = _KINDS.get(cls) or _kind_of(cls)
    if kind is _DIRECT:
        return (cls, value)
    if kind is _FLOAT:
        return (cls, repr(value))  # keeps -0.0 / 0.0 apart
    if kind is _SEQ:
        return (cls, _items(tuple(value)))
    if kind is _SET:
        return (cls, frozenset(_key(v) for v in value))
    if kind is _DICT:
        return (cls, _items(tuple(value)), _items(tuple(value.values())))
    if kind is _DATA:
        return (cls, _items(_GETTERS[cls](value)))
    raise _Unkeyable(cls.__name__)


def _items(values: tuple):
    """Keys of a tuple of values: the classes (so 1, 1.0 and True differ) and the values, plain ones as they are."""
    classes = tuple(map(type, values))
    if _PLAIN.issuperset(classes):
        return classes, values
    return classes, tuple(v if c in _PLAIN else _key(v) for v, c in zip(values, classes))


_DIRECT, _FLOAT, _SEQ, _SET, _DICT, _DATA = "direct", "float", "seq", "set", "dict", "data"
#: Hashable as they are, and equal only when they encode the same: plain values, enum members, and frozen
#: records of strings and enums. Their own class is in the parent's class tuple. TopologicalEntityRef's
#: `document_name` is compare=False but encoded, so state_key adds the members' names (BUG-2436).
_PLAIN = {str, int, bool, type(None), SemanticId, TopologicalEntityRef}
_KINDS: dict = {float: _FLOAT, tuple: _SEQ, list: _SEQ, frozenset: _SET, set: _SET, dict: _DICT}
_GETTERS: dict = {}


def _kind_of(cls):
    if cls in _PLAIN:
        kind = _DIRECT
    elif issubclass(cls, Enum):
        _PLAIN.add(cls)
        kind = _DIRECT
    elif is_dataclass(cls):
        names = [f.name for f in fields(cls)]
        get = attrgetter(*names) if names else (lambda v: ())
        _GETTERS[cls] = get if len(names) != 1 else (lambda v, g=get: (g(v),))
        kind = _DATA
    else:
        return None
    _KINDS[cls] = kind
    return kind


def _piece(tag, obj, build, key=None) -> str:
    key = (tag, _key(obj) if key is None else key)
    text = _PIECES.get(key)
    if text is None:
        text = json.dumps(build(obj), sort_keys=True)
        if len(_PIECES) >= _LIMIT:
            _PIECES.clear()
        _PIECES[key] = text
    return text


_name_fields = attrgetter(*(f.name for f in fields(NameTriple)))
_BINDINGS: set = set()  # filled with param.registry.Binding on first use (no import of param here)


def _parameter_key(p):
    """A parameter's content key: its write stamp plus its nested, unstamped records read field by field.

    `Parameter.__setattr__` restamps on every field write, so the stamp stands for every top-level field.
    The nested NameTriple / Binding objects can be changed in place without the parameter knowing, so they
    are keyed by content. Without a stamp (another class), the full content key.
    """
    stamp = p.__dict__.get("_stamp")
    names, binding, extra = p.names, p.binding, p.extra_bindings
    if stamp is None or names.__class__ is not NameTriple or not _BINDINGS.issuperset(map(type, (binding, *extra))):
        return _key(p)
    get = _GETTERS.get(binding.__class__) or (_kind_of(binding.__class__) and _GETTERS[binding.__class__])
    # String and enum fields only, so the raw tuples are exact keys.
    return ("stamped", stamp, _name_fields(names), get(binding), tuple(map(get, extra)))


def known_text(key):
    """The head_state text memoised for content key `key`, or None (BUG-2328)."""
    try:
        return _TEXTS.get(key)
    except TypeError:
        return None


def _membership_piece(m) -> dict:
    out = _encode_membership(m)
    out.pop("revision", None)  # as _head_state_full does
    return out


def state_key(table: RegionTable, head: Any):
    """The content key of `head_state(table, head)`: equal keys give equal texts. Raises _Unkeyable."""
    from ..param.registry import Binding, registry_of

    _BINDINGS.add(Binding)
    regions = tuple(_key(region) for region in table.regions.values())  # BUG-2382: creation order
    members = tuple(
        (m.__class__, _key(m.sem_id), _key(m.members), tuple(r.document_name for r in m.members), _key(m.status),
         _key(m.signatures), _key(m.lost), m.review_before)
        for m in (table.memberships[k] for k in sorted((k for k in table.memberships if k[1] == head),
                                                       key=lambda k: (str(k[0]), str(k[1])))))
    registry = registry_of(table)
    extras = tuple((name, _key(value)) for name, value in vars(table).items()
                   if name not in ("regions", "memberships") and value is not registry)
    params = ()
    if registry is not None:
        # Each parameter keyed once; state_text reuses these as the pieces' keys. With the registry's stamp the
        # stamp alone is the key: the parameters are read only when the text is not memoised (BUG-2328).
        stamp = getattr(registry, "parameters_stamp", None)
        keys = _parameter_keys(registry) if stamp is None else None
        params = (registry.__class__, keys if stamp is None else ("parameters_stamp", stamp),
                  tuple(_registry_field_key(getattr(registry, f.name)) for f in fields(registry)
                        if f.name != "parameters"))
    return regions, members, extras, params


def _registry_field_key(value):
    """A registry field's key. BUG-2328: `built` holds one entry per parameter, and `_key` read it item by item
    on every command; a dict of JSON values is keyed by its JSON text, which is what the header encodes."""
    stamp = getattr(value, "stamp", None) if value.__class__ is not dict and isinstance(value, dict) else None
    if stamp is not None:  # registry.StampedBuilt: a fresh process-unique stamp on every change (BUG-2328 round 5)
        return ("stamped-dict", stamp)
    if value.__class__ is dict:
        values = value.values()
        # str keys and str/int/bool/float/None values: equal reprs are equal JSON (repr keeps 1, 1.0, True and
        # -0.0 apart), at C speed
        if _JSON_SCALARS.issuperset(map(type, values)) and all(k.__class__ is str for k in value):
            return ("scalars", tuple(value), tuple(map(repr, values)))
    return _key(value)


_JSON_SCALARS = {str, int, bool, float, type(None)}


#: BUG-2328: id(Parameter) -> (Parameter, its `_stamp`, its encoded piece), so a moved `parameters_stamp` re-reads
#: only the parameters written: a field write moves `_stamp`; an in-place NameTriple / Binding write is found in
#: `names.DIRTY` (the writes since the mark (`names.WRITES`, len(DIRTY)) are its last entries unless the facade's
#: snapshot cleared it in between or the cap dropped some: then every piece is dropped).
_ONE_PIECES: dict = {}
_ONE_PIECES_MARK = [None]


def _piece_ref(parameter):
    """A weak reference to `parameter` that drops its `_ONE_PIECES` entry with it (BUG-2533: the cache kept a closed
    document's parameters alive)."""
    def drop(ref, number=id(parameter)):
        entry = _ONE_PIECES.get(number)
        if entry is not None and entry[0] is ref:
            del _ONE_PIECES[number]
    return weakref.ref(parameter, drop)


def _parameter_pieces(registry, encode) -> list:
    """The encoded parameters of `registry`, in its order (BUG-2328). A parameter whose stamp is the one its
    piece was taken at, with no NameTriple or Binding written in place since, reuses the piece unread."""
    from ..semantic import names  # noqa: PLC0415

    cache = _ONE_PIECES
    new = names.WRITES[0] - _ONE_PIECES_MARK[0] if _ONE_PIECES_MARK[0] is not None else -1
    dirty = names.DIRTY
    written = ()
    if new and not 0 < new <= len(dirty) < names.DIRTY_LIMIT or len(cache) > 4 * len(registry.parameters) + 4096:
        cache.clear()  # in-place writes not all in DIRTY any more, or old copies piled up
    elif new:
        written = {id(obj) for obj in dirty[-new:]}
    _ONE_PIECES_MARK[0] = names.WRITES[0]
    out = []
    for p in registry:
        own = p.__dict__.get("_stamp")
        entry = cache.get(id(p))
        if entry is None or entry[0]() is not p or entry[1] != own or written and (
                id(p.names) in written or id(p.binding) in written or any(id(b) in written for b in p.extra_bindings)):
            key = _parameter_key(p)
            entry = (_piece_ref(p), own, _piece("parameter", p, encode, key))
            if own is not None and key[0] == "stamped":  # only a stamped key stands for the fields it skips
                cache[id(p)] = entry
        out.append(entry[2])
    return out


#: BUG-2328 (round 5): id(registry) -> [weakref to it, LOG position, names.WRITES, str(id) of each parameter in
#: iteration order (`ParameterRegistry.__iter__` sorts the ids by str), the pieces in that order].
#: A command re-encodes only the parameters the registry write log names since the last call, so head_state no
#: longer reads every parameter per command. Anything the log cannot name (a bulk dict change, an in-place NameTriple
#: or Binding write, a trimmed log, a removal) rebuilds from `_parameter_pieces`.
_REGISTRY_PIECES: dict = {}


def _registry_pieces(registry, encode) -> list:
    """`_parameter_pieces(registry, encode)`, kept per registry and updated from `param.registry.LOG`."""
    from ..param import registry as reg  # noqa: PLC0415
    from ..semantic import names  # noqa: PLC0415

    number = id(registry)
    entry = _REGISTRY_PIECES.get(number)
    log, base = reg.LOG, reg.LOG_BASE[0]
    end = base + len(log)
    if entry is not None and entry[0]() is registry and entry[1] >= base and entry[2] == names.WRITES[0]:
        written = log[entry[1] - base:]
        keys, pieces = entry[3], entry[4]
        if not written:
            return list(pieces)
        if not any(item is reg.LOG_UNKNOWN for item in written):
            parameters = registry.parameters
            ok = True
            for pid in set(written):
                p = parameters.get(pid)
                k = str(pid)
                at = bisect.bisect_left(keys, k)
                held = at < len(keys) and keys[at] == k
                if p is None:
                    if held:
                        ok = False  # a removal: rebuild (rare)
                        break
                    continue
                piece = _piece("parameter", p, encode, _parameter_key(p))
                if held:
                    pieces[at] = piece
                else:
                    keys.insert(at, k)
                    pieces.insert(at, piece)
            if ok:
                entry[1] = end
                reg.trim_log(min(e[1] for e in _REGISTRY_PIECES.values()))
                return list(pieces)
    out = _parameter_pieces(registry, encode)
    keys = [str(p.param_id) for p in registry]

    def drop(ref, number=number):
        held = _REGISTRY_PIECES.get(number)
        if held is not None and held[0] is ref:
            del _REGISTRY_PIECES[number]
            if not _REGISTRY_PIECES:
                reg.log_off()
    _REGISTRY_PIECES.pop(number, None)
    while len(_REGISTRY_PIECES) >= 16:
        del _REGISTRY_PIECES[next(iter(_REGISTRY_PIECES))]
    _REGISTRY_PIECES[number] = [weakref.ref(registry, drop), end, names.WRITES[0], keys, list(out)]
    # Nothing was logged while no registry was kept: this entry starts at `end` (log_off keeps LOG_BASE + len(LOG)).
    # On only once the entry is in: a collection during the encode above can run the `drop` of the last dead
    # registry's entry, which turns the log off; turned on before that, this registry's writes went unlogged and
    # its next head_state reused stale pieces (HeadStateMismatch, PLAN-028 integration: order-dependent).
    reg.log_on()
    reg.trim_log(min(e[1] for e in _REGISTRY_PIECES.values()))
    return out


def _fill(skeleton: str, fills: dict) -> str:
    """`skeleton` with each mark (a key of `fills`, present once) replaced by its text, in one pass."""
    out, at = [], 0
    for pos, mark in sorted((skeleton.index(mark), mark) for mark in fills):
        out += (skeleton[at:pos], fills[mark])
        at = pos + len(mark)
    out.append(skeleton[at:])
    return "".join(out)


#: BUG-2328 (round 5): id(StampedBuilt) -> [weakref, stamp, generation, writes position, sorted keys, {key: '"key": value'},
#: text]. The JSON of `registry.built` (sort_keys) is re-joined from per-key texts; only the keys written are encoded.
_BUILT_TEXTS: dict = {}


def _built_entry(key, value) -> str:
    return json.dumps({key: value})[1:-1]


def _built_text(built) -> str:
    stamp = getattr(built, "stamp", None)
    if stamp is None:
        return json.dumps(dict(built), sort_keys=True)
    number = id(built)
    entry = _BUILT_TEXTS.get(number)
    if entry is not None and entry[0]() is built and entry[2] == built.generation:
        if entry[1] == stamp:
            return entry[6]
        written = built.writes[entry[3]:]
        if None not in written:
            keys, texts = entry[4], entry[5]
            ok = True
            for key in set(written):
                if key.__class__ is not str:
                    ok = False
                    break
                if key in built:
                    if key not in texts:
                        bisect.insort(keys, key)
                    texts[key] = _built_entry(key, built[key])
                elif key in texts:
                    keys.remove(key)
                    del texts[key]
            if ok:
                entry[1], entry[3] = stamp, len(built.writes)
                entry[6] = "{" + ", ".join([texts[k] for k in keys]) + "}"
                return entry[6]
    if not all(k.__class__ is str for k in built):
        return json.dumps(dict(built), sort_keys=True)
    keys = sorted(built)
    texts = {k: _built_entry(k, built[k]) for k in keys}
    text = "{" + ", ".join([texts[k] for k in keys]) + "}"

    def drop(ref, number=number):
        held = _BUILT_TEXTS.get(number)
        if held is not None and held[0] is ref:
            del _BUILT_TEXTS[number]
    _BUILT_TEXTS.pop(number, None)
    while len(_BUILT_TEXTS) >= 16:
        del _BUILT_TEXTS[next(iter(_BUILT_TEXTS))]
    _BUILT_TEXTS[number] = [weakref.ref(built, drop), stamp, built.generation, len(built.writes), keys, texts, text]
    return text


def _parameter_keys(registry) -> tuple:
    """((param_id, content key), ...) for a registry without `parameters_stamp` (BUG-2328)."""
    return tuple((pid, _parameter_key(p)) for pid, p in registry.parameters.items())


def state_text(table: RegionTable, head: Any, key=None) -> str:
    """`head_state`'s text from memoised pieces; the whole text is memoised by `state_key`."""
    from ..param.registry import Parameter, registry_of

    key = state_key(table, head) if key is None else key
    text = _TEXTS.get(key)
    if text is not None:
        return text
    marks = {name: "\x00foamcad-2328-%s\x00" % name
             for name in ("regions", "memberships", "parameters", "evaluation_order", "built")}
    payload = {"schema_version": SCHEMA_VERSION, "regions": marks["regions"], "memberships": marks["memberships"]}
    library = getattr(table, "selections", None)
    if library is not None and getattr(library, "selections", None):
        payload["selections"] = library.to_dict()
    lists = {
        "regions": [_piece("region", region, _encode_region) for region in table.regions.values()],  # BUG-2382
        "memberships": [_piece("membership", m, _membership_piece, key[1][i])
                        for i, m in enumerate(table.memberships[k] for k in sorted(
                            (k for k in table.memberships if k[1] == head), key=lambda k: (str(k[0]), str(k[1]))))],
    }
    registry = registry_of(table)
    fills = {}
    # BUG-3153: the same test as `encode` (BUG-2984): a registry of configurations only is document state too
    if registry is not None and (len(registry) or getattr(registry, "configurations", None)):
        header = registry.to_dict_header(order=False, built=False)
        header["parameters"] = marks["parameters"]
        # BUG-2328 round 5: the two per-parameter header fields go in as text (built memoised by its stamp)
        header["evaluation_order"], header["built"] = marks["evaluation_order"], marks["built"]
        fills[json.dumps(marks["evaluation_order"])] = json.dumps(registry.evaluation_names())
        fills[json.dumps(marks["built"])] = _built_text(registry.built)
        payload["parameters"] = header
        held = key[3][1]  # the keys themselves, or ("parameters_stamp", n)
        if held[:1] == ("parameters_stamp",):
            lists["parameters"] = _registry_pieces(registry, Parameter.to_dict)
        else:
            pkeys = dict(held)
            lists["parameters"] = [_piece("parameter", p, Parameter.to_dict, pkeys[p.param_id]) for p in registry]
    for name, items in lists.items():
        fills[json.dumps(marks[name])] = "[" + ", ".join(items) + "]"
    text = _fill(json.dumps({"table": payload}, sort_keys=True), fills)
    if len(_TEXTS) >= 64:
        _TEXTS.clear()
    _TEXTS[key] = text
    return text


def _head_state_full(table: RegionTable, head: Any) -> str:
    """The pre-BUG-2328 encode of the whole state: the reference the pieces must equal."""
    sub = RegionTable(
        regions=dict(table.regions),
        memberships={k: v for k, v in table.memberships.items() if k[1] == head},
    )
    for name, value in vars(table).items():
        if name not in ("regions", "memberships"):
            setattr(sub, name, value)
    encoded = encode(sub)
    # Revision ids change on every commit; keeping them out means an unchanged
    # set of names leaves the record, and so the document, untouched.
    for entry in encoded.get("memberships", []):
        entry.pop("revision", None)
    return json.dumps({"table": encoded}, sort_keys=True)


def is_empty_state(text: str) -> bool:
    if not text:
        return True
    table = json.loads(text)["table"]
    return not (table.get("regions") or table.get("selections") or table.get("parameters"))


def restore_head_state(table: RegionTable, text: str, head: Any) -> None:
    """Replace `table`'s names, in place, with a head_state() record, keyed to `head`."""
    from ..param.registry import REGISTRY_ATTRIBUTE

    if text:
        payload = json.loads(text)
        for entry in payload["table"].get("memberships", []):
            entry.setdefault("revision", str(head))
        restored = decode(payload["table"])
        source = SemanticId.parse(payload["head"]) if payload.get("head") else None
    else:
        restored, source = RegionTable(), None
    # F-11-22: the rows of other revisions go with a region that is no longer there, as SEM.REGION.DELETE drops them
    for key in [k for k in table.memberships if k[1] == head or k[0] not in restored.regions]:
        del table.memberships[key]
    table.regions = restored.regions
    for (sem_id, revision), membership in restored.memberships.items():
        if source is not None and revision != source:
            continue
        table.membership(sem_id, head).take(membership)
    for name in ("selections", REGISTRY_ATTRIBUTE):
        if hasattr(restored, name):
            setattr(table, name, getattr(restored, name))
        elif name in vars(table):
            delattr(table, name)


def read_undo_record(doc: Any, cached: bool = False) -> str | None:
    """The record's text, or None when the document has no record object. `cached` (BUG-2328): when the record still
    carries the stamp of this process's last write, the text written then, without reading the pieces back."""
    getter = getattr(doc, "getObject", None)
    record = getter(UNDO_RECORD_OBJECT) if getter is not None else None
    if record is None:
        return None
    if cached:
        entry = _LAST_CHUNKS.get(getattr(doc, "Name", None))
        if entry is not None and getattr(record, UNDO_RECORD_STAMP, None) == entry[1]:
            if verify_head_state() and read_undo_record(doc) != entry[2]:
                raise HeadStateMismatch("the undo record differs from the text its stamp was written with (BUG-2328)")
            return entry[2]
    first = str(getattr(record, UNDO_RECORD_PROPERTY, "") or "")
    count = getattr(record, UNDO_RECORD_COUNT, 1) or 1
    if count == 1:
        return first
    return first + "".join(str(getattr(record, UNDO_RECORD_PROPERTY + str(i), "") or "") for i in range(1, count))


_UNREAD = object()


def _write_chunks(doc: Any, record: Any, text: str, current: str | None) -> None:
    """Set the record to `text`, writing only the pieces that differ from the ones it holds (`current`)."""
    count = getattr(record, UNDO_RECORD_COUNT, 1) or 1
    key = getattr(doc, "Name", None)
    old = _LAST_CHUNKS.get(key)
    old = old[0] if old is not None else None
    if current is None:
        old = []
    elif old is None or len(old) != count or not _holds(old, current):
        old = _chunks(current) if count > 1 else [current]
        if len(old) != count:  # not split by this rule: compare nothing, set every piece
            old = []
    new = _chunks_from(old, text) if old else _chunks(text)
    listed = getattr(record, "PropertiesList", None)
    names = set(listed) if listed is not None else {n for n in vars(record) if n.startswith("FoamCADState")}
    if UNDO_RECORD_STAMP not in names:
        record.addProperty("App::PropertyString", UNDO_RECORD_STAMP, "FoamCAD",
                           "Which write of the FoamCAD region names record this is (do not edit)")
        try:
            record.setPropertyStatus(UNDO_RECORD_STAMP, "Hidden")
        except Exception:  # noqa: BLE001 -- cosmetic only
            pass
    if len(new) > 1 or count != 1:
        if UNDO_RECORD_COUNT not in names:
            record.addProperty("App::PropertyInteger", UNDO_RECORD_COUNT, "FoamCAD",
                               "Pieces of the FoamCAD region names record (do not edit)")
        for i in range(1, len(new)):
            name = UNDO_RECORD_PROPERTY + str(i)
            if name not in names:
                record.addProperty("App::PropertyString", name, "FoamCAD", "FoamCAD region names, continued")
                try:
                    record.setPropertyStatus(name, "Hidden")
                except Exception:  # noqa: BLE001 -- cosmetic only
                    pass
    for i, piece in enumerate(new):
        if i >= len(old) or old[i] != piece:
            setattr(record, UNDO_RECORD_PROPERTY + str(i) if i else UNDO_RECORD_PROPERTY, piece)
    for i in range(len(new), count):  # pieces past the new count are not read; empty them so the file stays small
        setattr(record, UNDO_RECORD_PROPERTY + str(i), "")
    if count != len(new):
        setattr(record, UNDO_RECORD_COUNT, len(new))
    stamp = "%s-%d" % (_STAMP_BASE, next(_STAMP_COUNT))
    setattr(record, UNDO_RECORD_STAMP, stamp)
    if key is not None:
        if len(_LAST_CHUNKS) >= 16 and key not in _LAST_CHUNKS:
            _LAST_CHUNKS.clear()
        _LAST_CHUNKS[key] = [new, stamp, text]


def write_undo_record(doc: Any, text: str, current: Any = _UNREAD) -> bool:
    """Write the record inside the caller's open transaction. True if changed. `current`: what
    `read_undo_record(doc)` just returned, when the caller has it (BUG-2328: the record is read once)."""
    if current is _UNREAD:
        current = read_undo_record(doc)
    if current == text:
        return False
    record = doc.getObject(UNDO_RECORD_OBJECT)
    if record is None:
        record = doc.addObject("App::FeaturePython", UNDO_RECORD_OBJECT)
        record.addProperty("App::PropertyString", UNDO_RECORD_PROPERTY, "FoamCAD",
                           "FoamCAD region names at this undo step (do not edit)")
        record.Label = "FoamCAD names"
        try:
            record.setPropertyStatus(UNDO_RECORD_PROPERTY, "Hidden")
        except Exception:  # noqa: BLE001 -- cosmetic only
            pass
        try:
            # BUG-3156: off the GUI thread (scheduled route) there is no ViewObject yet; the object's own
            # Visibility is what its view provider takes when it is made
            record.Visibility = False
        except Exception:  # noqa: BLE001 -- cosmetic only
            pass
        view = getattr(record, "ViewObject", None)
        if view is not None:
            try:
                view.ShowInTree = False
                view.Visibility = False
            except Exception:  # noqa: BLE001 -- cosmetic only
                pass
    _write_chunks(doc, record, text, current)
    if verify_head_state() and read_undo_record(doc) != text:
        raise HeadStateMismatch("the undo record reads back differently from the text written (BUG-2328 pieces)")
    try:
        # Nothing recomputes from the record; leaving it touched would make
        # every document read as needing a recompute.
        record.purgeTouched()
    except Exception:  # noqa: BLE001 -- older builds; the record still works
        pass
    return True
