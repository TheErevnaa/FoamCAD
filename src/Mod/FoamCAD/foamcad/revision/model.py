# SPDX-License-Identifier: LGPL-2.1-or-later
"""Project and revision model (Architecture Contract D, WP-F1).

Master Plan 16 defines the entities; 3.12 and 16.5 define the rules that make
parallel work safe:

    FoamCAD/Open CASCADE document mutation shall follow a single-writer rule.
    Failed or cancelled work must not modify the parent.

Revisions form a tree, not a line. A FoamStudy design point, an agent
operation, and a user's what-if all branch from a parent and either commit
atomically or vanish without trace. That is what lets 15.7 run many workers
against one document without corrupting it.

The invariant worth stating plainly: **a committed revision is immutable**.
Everything else here exists to protect that.
"""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from ..semantic.ids import IdKind, SemanticId, new_revision_id


def geometry_signature(obj, attested: dict | None = None) -> dict:
    """Placement, bounding box and volume, so Compare Revisions sees a body that
    moved or changed shape, not only one that was added or renamed (TD-L4-003).

    Rounded so a recompute of identical geometry compares equal. `attested` ("bbox", "volume")
    carries values a background worker already measured on this exact shape, so a very large result
    is not re-measured on the GUI thread.

    The volume is the body's volume in its own frame (`shape_memo.in_own_frame`), so a placement-only move,
    remembered or measured afresh, signs the same volume (BUG-2374).
    """
    signature = {}
    placement = getattr(obj, "Placement", None)
    try:
        base, q = placement.Base, placement.Rotation.Q
        signature["placement"] = [
            round(float(v), 9) + 0.0 for v in (base.x, base.y, base.z, *q)
        ]
    except (AttributeError, TypeError):  # no Placement (or a test double)
        pass
    shape = getattr(obj, "Shape", None)
    from ..cad import shape_memo  # noqa: PLC0415 - BUG-672: a moved shape is not measured again

    # BUG-2374: a worker measured the volume where the shape is placed; that is its own-frame volume only at the
    # identity placement
    if (attested and "bbox" in attested and "volume" in attested
            and (attested.get("frame_volume") or shape_memo.at_identity(shape))):
        signature["bbox"] = [round(float(v), 6) + 0.0 for v in attested["bbox"]]
        signature["volume"] = round(float(attested["volume"]), 6) + 0.0
        return signature
    document = getattr(obj, "Document", None)
    try:
        if shape is not None and not shape.isNull():
            recalled = shape_memo.recall(document, shape)
            if recalled is not None and (recalled[1] is not None or not shape.Solids):
                signature["bbox"] = [round(float(v), 6) + 0.0 for v in recalled[0]]
                if recalled[1] is not None:
                    signature["volume"] = round(float(recalled[1]), 6) + 0.0
                return signature
            started = time.perf_counter()
            bb = shape.BoundBox
            box = [float(v) for v in (bb.XMin, bb.YMin, bb.ZMin, bb.XMax, bb.YMax, bb.ZMax)]
            signature["bbox"] = [round(v, 6) + 0.0 for v in box]
            volume = None
            if shape.Solids:
                framed = shape_memo.in_own_frame(shape)  # BUG-2374: the same number at every placement
                volume = shape_memo.recall_volume(framed)  # the same shape's Volume, measured by the edit
                if volume is None:
                    volume = float(framed.Volume)
                signature["volume"] = round(volume, 6) + 0.0
            if time.perf_counter() - started >= shape_memo.MIN_COST_S:
                shape_memo.remember(document, shape, box, volume, frame_volume=True)
    except Exception:  # noqa: BLE001 - an empty shape has no BoundBox; no signature
        signature.pop("bbox", None)
    return signature


#: BUG-963: the committed shapes of the bodies each revision created or changed, so Compare
#: Revisions can colour faces, not whole bodies. Session memory only and bounded: snapshots are
#: kept per open document and dropped when it closes (BUG-1190), the oldest revisions drop out
#: first, bodies too big to diff are not kept, and a body with no snapshot falls back to the
#: per-body diff.
SHAPE_SNAPSHOT_REVISIONS = 64
#: Same bound as `query.read_models.FACE_DIFF_MAX_FACES`: a bigger body is never face-diffed.
SHAPE_SNAPSHOT_MAX_FACES = 400
_SHAPES: dict = {}  # document name -> (document, {rev_id: {body name: shape}})


def forget_document(name) -> None:
    """Drop document *name*'s snapshots (the cad layer calls this when FoamCAD closes it)."""
    _SHAPES.pop(name, None)


def _alive(document) -> bool:
    try:
        return bool(document.Name)
    except Exception:  # noqa: BLE001 - a closed FoamCAD document raises on access
        return False


def _store(document):
    """*document*'s snapshot store; stores of closed documents are dropped first (BUG-1190)."""
    for key in [k for k, (doc, _) in _SHAPES.items() if not _alive(doc)]:
        _SHAPES.pop(key, None)
    name = getattr(document, "Name", "")
    held = _SHAPES.get(name)
    if held is not None and held[0] is not document:  # a reopened document reuses the name
        _SHAPES.pop(name, None)
        held = None
    return held[1] if held is not None else None


def remember_shapes(rev_id, document, names) -> None:
    """Keep the current shapes of *names* as revision *rev_id*'s snapshot (a shape handle: no copy)."""
    if document is None:
        return
    shapes = {}
    for name in names:
        obj = document.getObject(name)
        shape = getattr(obj, "Shape", None)
        try:
            if (shape is not None and not shape.isNull()
                    and shape.ShapeType not in ("Vertex", "Edge", "Wire")
                    and shape.countSubElements("Face") <= SHAPE_SNAPSHOT_MAX_FACES):
                shapes[name] = shape
        except Exception:  # noqa: BLE001 - a test double or a broken shape: no snapshot
            continue
    if shapes:
        store = _store(document)
        if store is None:
            store = {}
            _SHAPES[getattr(document, "Name", "")] = (document, store)
        store.pop(str(rev_id), None)
        store[str(rev_id)] = shapes
        while len(store) > SHAPE_SNAPSHOT_REVISIONS:
            store.pop(next(iter(store)))


def recall_shape(ancestry, name, entry=None, document=None):
    """The snapshot of body *name* as of the first revision of *ancestry* (newest first).

    *entry* is that revision's inventory row: the snapshot must match its bounding box, so a
    change no snapshot recorded is never mistaken for the older shape. None when unknown.
    """
    store = (_store(document) if document is not None else None) or {}
    for rev in ancestry:
        shape = store.get(str(rev), {}).get(name)
        if shape is None:
            continue
        box = (entry or {}).get("bbox") if isinstance(entry, dict) else None
        if box is not None:
            bb = shape.BoundBox
            got = [round(float(v), 6) + 0.0 for v in (bb.XMin, bb.YMin, bb.ZMin, bb.XMax, bb.YMax, bb.ZMax)]
            if any(abs(a - b) > 1e-5 for a, b in zip(got, box)):
                return None
        return shape
    return None


def refresh_body_inventory(revision, document, names) -> None:
    """Re-sign the inventory entries of `names` that still exist in `document`.

    For a commit path whose handler moved or reshaped a body without going
    through `cad.handlers._record` (duck-typed; no FoamCAD import here).
    """
    for name in names:
        entry = revision.body_inventory.get(name)
        obj = document.getObject(name) if document is not None else None
        if isinstance(entry, dict) and obj is not None:
            signature = geometry_signature(obj)
            # An unchanged entry stays shared with the parent (BUG-243).
            if any(entry.get(key) != value for key, value in signature.items()):
                update_inventory_entry(revision.body_inventory, name, signature)


def update_inventory_entry(inventory, name, fields) -> None:
    """Set `fields` on the inventory entry `name`, copy-on-write (BUG-243).

    A branch shares its parent's entries rather than deep-copying them, so an
    entry is replaced by an updated copy, never edited in place: editing it
    would rewrite the committed parent revision too.
    """
    inventory[name] = {**inventory[name], **fields}


class RevisionStatus(str, Enum):
    """Lifecycle of one revision.

    Distinct from the artifact status of 3.11 (CURRENT/STALE/...): that
    describes whether a *derived artifact* is fresh, while this describes
    whether the revision itself is still being written.
    """

    DRAFT = "draft"  # open for mutation by its single writer
    COMMITTED = "committed"  # immutable
    DISCARDED = "discarded"  # failed or cancelled; parent untouched
    PUBLISHED = "published"  # committed and bound to a publication


class ArtifactStatus(str, Enum):
    """Stale-state vocabulary (3.11). Normative."""

    CURRENT = "CURRENT"
    STALE = "STALE"
    INVALID = "INVALID"
    REQUIRES_REVIEW = "REQUIRES_REVIEW"
    PUBLISHABLE = "PUBLISHABLE"
    PUBLISHED = "PUBLISHED"


#: Only PUBLISHABLE may become PUBLISHED (Contract B.3). A STALE or INVALID
#: artifact must never be silently treated as CURRENT.
_PUBLISHABLE_FROM = frozenset({ArtifactStatus.PUBLISHABLE})


class RevisionError(RuntimeError):
    """A revision rule was violated."""


class RevisionConflict(RevisionError):
    """Optimistic concurrency failure (Contract A.3).

    Raised when a command expects revision X but the document is at Y. FC2
    exit criterion: "geometry revision conflicts are detected".
    """

    def __init__(self, expected: SemanticId, actual: SemanticId):
        self.expected = expected
        self.actual = actual
        super().__init__(
            f"revision conflict: command expected {expected}, document is at {actual}. "
            f"The document changed since the command was planned; re-read state and retry."
        )


@dataclass(frozen=True)
class SoftwareStamp:
    """16.2: FoamCAD, core (the embedded CAD core), and OCCT versions for one revision."""

    foamcad: str
    core: str
    occt: str

    def to_dict(self) -> dict[str, str]:
        return {"foamcad": self.foamcad, "core": self.core, "occt": self.occt}

    @classmethod
    def from_dict(cls, data: dict[str, str]) -> "SoftwareStamp":
        """Rebuild from ``to_dict`` output; the pre-rebrand ``"freecad"`` key is read as ``"core"``."""
        return cls(foamcad=data["foamcad"], core=data["core"] if "core" in data else data["freecad"],
                   occt=data["occt"])


@dataclass(frozen=True)
class SourceAsset:
    """16.2: an input file and its hash."""

    path: str
    sha256: str
    size_bytes: int

    @classmethod
    def from_file(cls, path: Path | str) -> "SourceAsset":
        path = Path(path)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        return cls(path=path.name, sha256=digest, size_bytes=path.stat().st_size)

    def to_dict(self) -> dict:
        return {"path": self.path, "sha256": self.sha256, "size_bytes": self.size_bytes}


@dataclass
class Revision:
    """One geometry revision (16.2).

    Mutable while DRAFT; frozen on commit. `_assert_draft` is the guard: every
    mutator goes through it, so immutability is enforced at the type rather
    than by convention.
    """

    rev_id: SemanticId
    parent: SemanticId | None = None
    status: RevisionStatus = RevisionStatus.DRAFT
    software: SoftwareStamp | None = None
    source_assets: list[SourceAsset] = field(default_factory=list)
    parameter_values: dict[str, object] = field(default_factory=dict)
    operations: list[SemanticId] = field(default_factory=list)
    body_inventory: dict[str, object] = field(default_factory=dict)
    measurements: dict[str, float] = field(default_factory=dict)
    validation_status: ArtifactStatus = ArtifactStatus.STALE
    publication: SemanticId | None = None
    actor: str = ""
    created_ms: int = 0
    externally_modified: bool = False
    developer_modified: bool = False

    def __post_init__(self) -> None:
        if self.rev_id.kind is not IdKind.REVISION:
            raise ValueError(
                f"Revision requires an ID of kind 'rev', got {self.rev_id.kind.value!r}"
            )
        if not self.created_ms:
            self.created_ms = self.rev_id.timestamp_ms

    # -- guards ---------------------------------------------------------

    def _assert_draft(self, action: str) -> None:
        if self.status is not RevisionStatus.DRAFT:
            raise RevisionError(
                f"cannot {action}: revision {self.rev_id} is {self.status.value}, "
                f"not draft. Committed revisions are immutable (16.5); branch a "
                f"child revision instead."
            )

    @property
    def is_mutable(self) -> bool:
        return self.status is RevisionStatus.DRAFT

    @property
    def is_immutable(self) -> bool:
        return self.status in (RevisionStatus.COMMITTED, RevisionStatus.PUBLISHED)

    # -- mutation (draft only) ------------------------------------------

    def record_operation(self, op_id: SemanticId) -> None:
        self._assert_draft("record an operation")
        self.operations.append(op_id)

    def set_parameter(self, name: str, value: object) -> None:
        self._assert_draft("set a parameter")
        self.parameter_values[name] = value

    def mark_externally_modified(self, reason: str = "") -> None:
        """3.5 class 3 / 21.4.

        Deliberately allowed on a committed revision: an unknown plugin may
        touch a document after commit, and refusing to record that would be
        exactly the silent-staleness failure 3.11 forbids. It is a one-way
        latch -- nothing here can clear it.
        """
        self.externally_modified = True
        if self.validation_status is not ArtifactStatus.INVALID:
            self.validation_status = ArtifactStatus.REQUIRES_REVIEW

    # -- lifecycle ------------------------------------------------------

    def commit(self) -> None:
        """Freeze the revision (16.5)."""
        self._assert_draft("commit")
        self.status = RevisionStatus.COMMITTED

    def discard(self) -> None:
        """Abandon the revision. 16.5: must not modify the parent."""
        if self.status is RevisionStatus.PUBLISHED:
            raise RevisionError(
                f"cannot discard {self.rev_id}: it is published. A publication is "
                f"an immutable downstream commitment (3.7)."
            )
        self.status = RevisionStatus.DISCARDED

    def bind_publication(self, pub_id: SemanticId) -> None:
        """16.5: publication atomically binds an immutable revision to a package."""
        if self.status is not RevisionStatus.COMMITTED:
            raise RevisionError(
                f"cannot publish revision {self.rev_id}: it is {self.status.value}. "
                f"Only a committed revision may be published (16.5)."
            )
        if self.validation_status not in _PUBLISHABLE_FROM:
            raise RevisionError(
                f"cannot publish revision {self.rev_id}: validation status is "
                f"{self.validation_status.value}, not PUBLISHABLE. Contract E.4 "
                f"forbids publishing an unvalidated revision."
            )
        if self.externally_modified:
            raise RevisionError(
                f"cannot publish revision {self.rev_id}: it is marked externally "
                f"modified. 3.5 requires full certification before an externally "
                f"modified revision may be published."
            )
        if pub_id.kind is not IdKind.PUBLICATION:
            raise ValueError(f"expected a publication ID, got {pub_id.kind.value!r}")

        self.publication = pub_id
        self.status = RevisionStatus.PUBLISHED
        self.validation_status = ArtifactStatus.PUBLISHED

    def to_dict(self) -> dict:
        """16.2 record. Also the persistence payload (Contract D.4)."""
        return {
            "rev_id": str(self.rev_id),
            "parent": str(self.parent) if self.parent else None,
            "status": self.status.value,
            "software": self.software.to_dict() if self.software else None,
            "source_assets": [a.to_dict() for a in self.source_assets],
            "parameter_values": dict(sorted(self.parameter_values.items())),
            "operations": [str(o) for o in self.operations],
            "body_inventory": self.body_inventory,
            "measurements": dict(sorted(self.measurements.items())),
            "validation_status": self.validation_status.value,
            "publication": str(self.publication) if self.publication else None,
            "actor": self.actor,
            "created_ms": self.created_ms,
            "externally_modified": self.externally_modified,
            "developer_modified": self.developer_modified,
        }


class RevisionGraph:
    """The revision tree for one document (16.5).

    Owns branching, the single-writer lock, and conflict detection. The head is
    the revision a command is expected to build on; a command carrying a stale
    `expected_revision` is rejected rather than silently rebased -- 3.12's
    single-writer rule is meaningless if a late write can win.
    """

    def __init__(self, root_actor: str = "", software: SoftwareStamp | None = None):
        self._revisions: dict[SemanticId, Revision] = {}
        self._children: dict[SemanticId, list[SemanticId]] = {}
        self._locks: dict[SemanticId, str] = {}

        root = Revision(
            rev_id=new_revision_id(), actor=root_actor, software=software
        )
        root.commit()
        self._revisions[root.rev_id] = root
        self._children[root.rev_id] = []
        self._head = root.rev_id
        self._root = root.rev_id

    # -- accessors ------------------------------------------------------

    @property
    def head(self) -> SemanticId:
        return self._head

    @property
    def root(self) -> SemanticId:
        return self._root

    def __len__(self) -> int:
        return len(self._revisions)

    def __contains__(self, rev_id: object) -> bool:
        return rev_id in self._revisions

    def get(self, rev_id: SemanticId) -> Revision:
        try:
            return self._revisions[rev_id]
        except KeyError:
            raise RevisionError(f"no revision {rev_id} in this document") from None

    def children(self, rev_id: SemanticId) -> list[Revision]:
        return [self._revisions[c] for c in self._children.get(rev_id, [])]

    def ancestry(self, rev_id: SemanticId) -> list[SemanticId]:
        """Path from `rev_id` back to the root, inclusive."""
        chain: list[SemanticId] = []
        current: SemanticId | None = rev_id
        while current is not None:
            chain.append(current)
            current = self._revisions[current].parent
        return chain

    def is_ancestor(self, candidate: SemanticId, of: SemanticId) -> bool:
        return candidate in self.ancestry(of)

    # -- conflict detection ---------------------------------------------

    def check_expected(self, expected: SemanticId) -> None:
        """Contract A.3: reject a command built on a stale revision.

        FC2 exit criterion: geometry revision conflicts are detected.
        """
        if expected != self._head:
            raise RevisionConflict(expected=expected, actual=self._head)

    # -- single-writer --------------------------------------------------

    def acquire(self, rev_id: SemanticId, writer: str) -> None:
        """3.12 / 15.7: no two writers may hold the same revision."""
        revision = self.get(rev_id)
        if not revision.is_mutable:
            raise RevisionError(
                f"cannot write to {rev_id}: it is {revision.status.value}"
            )
        holder = self._locks.get(rev_id)
        if holder is not None and holder != writer:
            raise RevisionError(
                f"revision {rev_id} is locked by {holder!r}; {writer!r} cannot write "
                f"concurrently. 3.12 requires a single writer per revision."
            )
        self._locks[rev_id] = writer

    def release(self, rev_id: SemanticId, writer: str) -> None:
        holder = self._locks.get(rev_id)
        if holder is not None and holder != writer:
            raise RevisionError(
                f"{writer!r} cannot release {rev_id}: it is locked by {holder!r}"
            )
        self._locks.pop(rev_id, None)

    def holder(self, rev_id: SemanticId) -> str | None:
        return self._locks.get(rev_id)

    # -- branching ------------------------------------------------------

    def branch(
        self,
        *,
        parent: SemanticId | None = None,
        actor: str = "",
        software: SoftwareStamp | None = None,
    ) -> Revision:
        """Create a draft child (16.5).

        Design points, agent operations, and what-ifs all branch. A branch never
        touches its parent, which is what makes 3.12's isolated-worker model
        work without copying the whole document.
        """
        parent = parent or self._head
        parent_rev = self.get(parent)

        if parent_rev.status is RevisionStatus.DISCARDED:
            raise RevisionError(f"cannot branch from discarded revision {parent}")

        child = Revision(
            rev_id=new_revision_id(),
            parent=parent,
            actor=actor,
            software=software or parent_rev.software,
            # 16.2: a revision's body inventory is the model's, not the one
            # command's delta -- otherwise comparing two checkpoints compares
            # only what their last two commands happened to touch.
            # BUG-243: a shallow copy; the entries are shared copy-on-write
            # (`update_inventory_entry`). A deep copy per commit was ~4.9 MB of
            # the 6.6 MB Python growth over 600 commits.
            body_inventory=dict(parent_rev.body_inventory),
        )
        self._revisions[child.rev_id] = child
        self._children[child.rev_id] = []
        self._children.setdefault(parent, []).append(child.rev_id)
        return child

    def commit(self, rev_id: SemanticId, *, advance_head: bool = True) -> Revision:
        """Commit a draft and optionally advance the head.

        A worker exploring a design point commits without advancing the head
        (`advance_head=False`): its result is real and immutable, but it is not
        what the user's next edit builds on.
        """
        revision = self.get(rev_id)
        revision.commit()
        self._locks.pop(rev_id, None)
        if advance_head:
            self._head = rev_id
        return revision

    def discard(self, rev_id: SemanticId) -> Revision:
        """Discard a draft. 16.5: the parent must be untouched.

        The head never points at a discarded revision, so a failed job leaves
        the document exactly as it was.
        """
        revision = self.get(rev_id)
        if rev_id == self._head:
            raise RevisionError(
                f"cannot discard {rev_id}: it is the head. Committing then "
                f"discarding the head would leave the document with no valid state."
            )
        revision.discard()
        self._locks.pop(rev_id, None)
        return revision

    def rewind(self, to: SemanticId) -> list[SemanticId]:
        """Move the head back to a committed ancestor (§15.7 job rollback).

        The primitive a job-level atomic discard needs: the Facade commits per
        command and advances the head each time, so a job that fails at step 4
        has three committed revisions between the head and where it started.
        Those revisions are immutable history and stay in the graph -- they
        happened, and the journal that recorded them must keep pointing at
        something -- but their validation status drops to INVALID so nothing
        treats a rolled-back state as current (§3.11: stale or invalid
        artifacts must never be silently treated as current).

        Returns the revisions abandoned, newest first. Refuses anything that
        is not a committed ancestor: rewinding onto a draft or a side branch
        would not be a rollback, it would be time travel with the same name.
        """
        target = self.get(to)
        if target.status is not RevisionStatus.COMMITTED:
            raise RevisionError(
                f"cannot rewind to {to}: it is {target.status.value}, and a "
                f"head must be a committed revision"
            )
        if to != self._head and not self.is_ancestor(to, of=self._head):
            raise RevisionError(
                f"cannot rewind to {to}: it is not an ancestor of the head "
                f"{self._head}"
            )

        abandoned: list[SemanticId] = []
        cursor = self._head
        while cursor != to:
            abandoned.append(cursor)
            revision = self.get(cursor)
            revision.validation_status = ArtifactStatus.INVALID
            if revision.parent is None:  # pragma: no cover - to is an ancestor
                break
            cursor = revision.parent

        self._head = to
        return abandoned

    def move_head(self, to: SemanticId) -> None:
        """Step the head to its parent or to one of its children (ADR-MCP-002).

        DOC.HISTORY.UNDO / .REDO: unlike `rewind`, the revision left behind
        stays valid -- a redo returns to it. Only one step either way, and only
        onto a committed revision.
        """
        target = self.get(to)
        if target.status is not RevisionStatus.COMMITTED:
            raise RevisionError(f"cannot move the head to {to}: it is {target.status.value}")
        if to != self.get(self._head).parent and target.parent != self._head:
            raise RevisionError(f"cannot move the head to {to}: it is neither the parent nor a child "
                                f"of the head {self._head}")
        self._head = to

    def to_dict(self) -> dict:
        return {
            "root": str(self._root),
            "head": str(self._head),
            "revisions": [
                self._revisions[r].to_dict() for r in sorted(self._revisions, key=str)
            ],
        }
