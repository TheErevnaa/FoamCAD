# SPDX-License-Identifier: LGPL-2.1-or-later
"""Document Change Observer (Architecture Contract B, WP-F3).

Master Plan 3.5 gives this module its job: the Facade governs FoamCAD's own
automation, but native FoamCAD commands and third-party plugins legitimately
mutate the document without asking. The Observer is the reconciliation
authority for those.

    An approved native FoamCAD command modifies the document. A Document Change
    Observer records affected objects and properties, invalidates dependent
    artifacts, triggers semantic reconciliation, and requires applicable
    validation before publication.

Detection precision is **RG3-gated**. Two strategies exist:

  * Precise    -- FoamCAD DocumentObserver signals plus property-level diffing.
  * Fallback   -- shape-hash snapshot diff at transaction boundaries, then
                  broad invalidation.

The fallback ships first and is always correct; RG3 only decides how much
precision we buy on top. That ordering matters: 27 accepts "conservative broad
invalidation fallback" as a mitigation, so the programme is never blocked on
the gate.

This module is pure Python and takes snapshots as plain data, so it is testable
without FoamCAD and reusable by the Worker build.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from enum import Enum

from ..capability.modes import ModePolicy, MutationClass
from ..revision.journal import JournalEntry, OperationJournal
from ..revision.model import ArtifactStatus
from ..semantic.ids import IdKind, SemanticId
from .dependency import Artifact, DependencyState, ImpactDeclaration


class ChangeType(str, Enum):
    """Change classes the Observer must detect (3.11)."""

    OBJECT_CREATED = "object_created"
    OBJECT_DELETED = "object_deleted"
    SHAPE_CHANGED = "shape_changed"
    PLACEMENT_CHANGED = "placement_changed"
    SKETCH_CHANGED = "sketch_changed"
    EXPRESSION_CHANGED = "expression_changed"
    SPREADSHEET_CHANGED = "spreadsheet_changed"
    SUPPRESSION_CHANGED = "suppression_changed"
    SOURCE_REPLACED = "imported_source_replaced"
    PROPERTY_CHANGED = "property_changed"
    UNKNOWN = "unknown"


#: Changes that alter geometry and therefore semantic membership.
_GEOMETRIC = frozenset(
    {
        ChangeType.OBJECT_CREATED,
        ChangeType.OBJECT_DELETED,
        ChangeType.SHAPE_CHANGED,
        ChangeType.PLACEMENT_CHANGED,
        ChangeType.SKETCH_CHANGED,
        ChangeType.SUPPRESSION_CHANGED,
        ChangeType.SOURCE_REPLACED,
        ChangeType.UNKNOWN,  # conservative: unclassified is treated as geometric
    }
)


@dataclass(frozen=True)
class ObjectSnapshot:
    """A hashable summary of one document object.

    Deliberately not the object itself: the Observer compares snapshots, so it
    works identically for the precise and fallback strategies, and can be taken
    in a worker without holding a document open.
    """

    name: str
    type_id: str
    shape_hash: str
    placement_hash: str
    visible: bool = True
    suppressed: bool = False
    properties: tuple[tuple[str, str], ...] = ()

    @classmethod
    def of(
        cls,
        name: str,
        type_id: str,
        *,
        shape_bytes: bytes = b"",
        placement: tuple = (),
        visible: bool = True,
        suppressed: bool = False,
        properties: dict[str, object] | None = None,
    ) -> "ObjectSnapshot":
        return cls(
            name=name,
            type_id=type_id,
            shape_hash=hashlib.sha256(shape_bytes).hexdigest() if shape_bytes else "",
            placement_hash=hashlib.sha256(
                repr(placement).encode("utf-8")
            ).hexdigest()[:16],
            visible=visible,
            suppressed=suppressed,
            properties=tuple(
                sorted((k, repr(v)) for k, v in (properties or {}).items())
            ),
        )


@dataclass
class DocumentSnapshot:
    """The state of a document at one instant (Contract B.2 fallback)."""

    objects: dict[str, ObjectSnapshot] = field(default_factory=dict)

    def add(self, snapshot: ObjectSnapshot) -> None:
        self.objects[snapshot.name] = snapshot

    def digest(self) -> str:
        payload = repr(sorted(self.objects.items())).encode("utf-8")
        return hashlib.sha256(payload).hexdigest()


@dataclass(frozen=True)
class Change:
    """One detected change (3.11)."""

    change_type: ChangeType
    object_name: str
    detail: str = ""

    @property
    def is_geometric(self) -> bool:
        return self.change_type in _GEOMETRIC

    def __str__(self) -> str:
        return f"{self.change_type.value}({self.object_name}){': ' + self.detail if self.detail else ''}"


def diff(before: DocumentSnapshot, after: DocumentSnapshot) -> list[Change]:
    """Snapshot diff (Contract B.2 fallback strategy).

    Always correct, never precise: it reports *that* a shape changed, not which
    face. RG3 decides whether we add the precise strategy on top; until then
    this is what ships, and 3.14 explicitly sanctions that choice.
    """
    changes: list[Change] = []

    for name in sorted(set(after.objects) - set(before.objects)):
        changes.append(Change(ChangeType.OBJECT_CREATED, name))

    for name in sorted(set(before.objects) - set(after.objects)):
        changes.append(Change(ChangeType.OBJECT_DELETED, name))

    for name in sorted(set(before.objects) & set(after.objects)):
        old, new = before.objects[name], after.objects[name]

        if old.type_id != new.type_id:
            changes.append(
                Change(
                    ChangeType.SOURCE_REPLACED,
                    name,
                    f"{old.type_id} -> {new.type_id}",
                )
            )
            continue

        if old.shape_hash != new.shape_hash:
            changes.append(Change(ChangeType.SHAPE_CHANGED, name))
        if old.placement_hash != new.placement_hash:
            changes.append(Change(ChangeType.PLACEMENT_CHANGED, name))
        if old.suppressed != new.suppressed:
            changes.append(
                Change(
                    ChangeType.SUPPRESSION_CHANGED,
                    name,
                    f"suppressed={new.suppressed}",
                )
            )
        if old.properties != new.properties:
            changed = {k for k, _ in set(new.properties) ^ set(old.properties)}
            changes.append(
                Change(
                    ChangeType.PROPERTY_CHANGED,
                    name,
                    ", ".join(sorted(changed)),
                )
            )

    return changes


class DocumentChangeObserver:
    """Records, classifies, and invalidates on non-Facade mutations (3.5).

    The Facade journals its own work, so a governed mutation arrives here
    already accounted for. What this class exists for is everything else.
    """

    def __init__(
        self,
        *,
        journal: OperationJournal,
        policy: ModePolicy,
        dependencies: DependencyState | None = None,
    ):
        self._journal = journal
        self._policy = policy
        # Test against None rather than truthiness: if DependencyState ever
        # gains __len__, `or` would silently swap a caller's empty state for a
        # throwaway. See the same bug fixed in facade/dispatch.py.
        self._dependencies = DependencyState() if dependencies is None else dependencies
        self._baseline: DocumentSnapshot | None = None

    @property
    def dependencies(self) -> DependencyState:
        return self._dependencies

    def set_baseline(self, snapshot: DocumentSnapshot) -> None:
        """Record the state to compare against at the next observation."""
        self._baseline = snapshot

    def observe(
        self,
        snapshot: DocumentSnapshot,
        *,
        revision: SemanticId,
        source: str = "native",
    ) -> list[Change]:
        """Detect, classify, journal, and invalidate (3.5 classes 2 and 3).

        Returns the detected changes. Callers do not get to decide whether to
        invalidate -- that already happened.
        """
        if revision.kind is not IdKind.REVISION:
            raise ValueError(f"expected a revision ID, got {revision.kind.value!r}")

        if self._baseline is None:
            self._baseline = snapshot
            return []

        changes = diff(self._baseline, snapshot)
        self._baseline = snapshot

        if not changes:
            return []

        # 3.5: an unknown extension means we cannot classify what happened, so
        # the mutation is external regardless of what it looked like.
        mutation_class = (
            MutationClass.EXTERNAL
            if self._policy.marks_externally_modified
            else MutationClass.OBSERVED_NATIVE
        )

        impact = self._impact_of(changes, mutation_class)
        affected = self._dependencies.apply(impact)

        self._journal.append(
            JournalEntry(
                entry_id=SemanticId.new(IdKind.OPERATION),
                revision=revision,
                mutation_class=mutation_class,
                command_id="OBSERVER.DETECTED_CHANGE",
                actor=source,
                source=source,
                params={"changes": [str(c) for c in changes]},
                status="OBSERVED",
                modified=[c.object_name for c in changes],
                note=(
                    f"{len(changes)} change(s) detected outside the Facade; "
                    f"invalidated {len(affected)} downstream artifact(s)"
                ),
            )
        )
        return changes

    def _impact_of(
        self, changes: list[Change], mutation_class: MutationClass
    ) -> ImpactDeclaration:
        """Map changes to an impact declaration (Contract B.4).

        Conservative by construction. An external mutation invalidates
        everything, because 3.5 requires full certification before an
        externally modified revision may publish -- there is nothing to be
        gained by a narrower guess.
        """
        if mutation_class is MutationClass.EXTERNAL:
            return ImpactDeclaration.everything()

        if any(c.is_geometric for c in changes):
            return ImpactDeclaration.everything()

        # Non-geometric native change (a colour, a label). Geometry stands;
        # publication and reports may not.
        return ImpactDeclaration(
            publication=True,
            report_generation=True,
        )

    def requires_certification(self) -> tuple[bool, str]:
        """Whether the observed state blocks publication (3.5, 21.4)."""
        if self._journal.has_external_mutations:
            return (
                True,
                "external mutations recorded; 3.5 requires full certification "
                "before this revision may be published",
            )
        if not self._dependencies.is_publishable:
            stale = [a.value for a in self._dependencies.stale_artifacts()]
            return True, f"stale artifacts require revalidation: {stale}"
        return False, ""
