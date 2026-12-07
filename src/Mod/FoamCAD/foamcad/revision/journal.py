# SPDX-License-Identifier: LGPL-2.1-or-later
"""Operation journal (Master Plan 16.1, 15.1).

Every mutation -- governed, observed-native, or external -- leaves a record.
21.1 requires recording "actor, command, parameters, and results"; 3.5 requires
that native and external mutations be journaled so they cannot silently reach a
publication.

The journal is append-only. A mutation history that can be edited is not
evidence, and 16.2 makes the journal part of what a revision *is*.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from enum import Enum

from ..capability.modes import MutationClass
from ..semantic.ids import IdKind, SemanticId


class JournalError(RuntimeError):
    """An append-only rule was violated."""


@dataclass(frozen=True)
class JournalEntry:
    """One recorded mutation (21.1).

    Frozen: an entry is evidence about a moment, and evidence that can be
    amended afterwards is worthless.
    """

    entry_id: SemanticId
    revision: SemanticId
    mutation_class: MutationClass
    command_id: str
    actor: str
    source: str
    params: dict
    status: str
    created: list[str] = field(default_factory=list)
    modified: list[str] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)
    semantic_impacts: list[str] = field(default_factory=list)
    findings: list[str] = field(default_factory=list)
    idempotency_key: str = ""
    #: The revision the command was built against. Contract A.5 scopes
    #: idempotency to this, not to `revision` (which is what the command
    #: produced) -- a replay must match before the head has moved.
    expected_revision: SemanticId | None = None
    note: str = ""

    def __post_init__(self) -> None:
        if self.entry_id.kind is not IdKind.OPERATION:
            raise ValueError(
                f"journal entry requires an ID of kind 'op', got {self.entry_id.kind.value!r}"
            )

    def to_dict(self) -> dict:
        return {
            "entry_id": str(self.entry_id),
            "revision": str(self.revision),
            "mutation_class": self.mutation_class.value,
            "command_id": self.command_id,
            "actor": self.actor,
            "source": self.source,
            "params": self.params,
            "status": self.status,
            "created": self.created,
            "modified": self.modified,
            "deleted": self.deleted,
            "semantic_impacts": self.semantic_impacts,
            "findings": self.findings,
            "idempotency_key": self.idempotency_key,
            "expected_revision": (
                str(self.expected_revision) if self.expected_revision else None
            ),
            "note": self.note,
        }


class OperationJournal:
    """Append-only log of every mutation (16.1).

    Also the idempotency index (Contract A.5): a replayed command with a known
    key returns its original result instead of executing twice, which is what
    makes 15.7's worker retries safe.
    """

    def __init__(self) -> None:
        self._entries: list[JournalEntry] = []
        self._by_key: dict[tuple[str, SemanticId], JournalEntry] = {}

    def __len__(self) -> int:
        return len(self._entries)

    def __iter__(self):
        return iter(self._entries)

    def append(self, entry: JournalEntry) -> JournalEntry:
        """Record a mutation. There is deliberately no update or delete."""
        self._entries.append(entry)
        if entry.idempotency_key:
            scope = (
                entry.expected_revision
                if entry.expected_revision is not None
                else entry.revision
            )
            key = (entry.idempotency_key, scope)
            if key in self._by_key:
                raise JournalError(
                    f"idempotency key {entry.idempotency_key!r} already recorded for "
                    f"revision {entry.revision}; this indicates a double execution, "
                    f"which Contract A.5 exists to prevent"
                )
            self._by_key[key] = entry
        return entry

    def find_by_idempotency(
        self, key: str, revision: SemanticId
    ) -> JournalEntry | None:
        """Contract A.5: same key + same revision returns the original."""
        return self._by_key.get((key, revision))

    def for_revision(self, revision: SemanticId) -> list[JournalEntry]:
        return [e for e in self._entries if e.revision == revision]

    def by_mutation_class(self, mutation_class: MutationClass) -> list[JournalEntry]:
        return [e for e in self._entries if e.mutation_class is mutation_class]

    @property
    def has_external_mutations(self) -> bool:
        """3.5 class 3: an external mutation forces full certification."""
        return any(
            e.mutation_class is MutationClass.EXTERNAL for e in self._entries
        )

    @property
    def has_ungoverned_mutations(self) -> bool:
        """Anything that did not go through the Facade (3.5 classes 2 and 3)."""
        return any(
            e.mutation_class is not MutationClass.GOVERNED for e in self._entries
        )

    def to_json(self, *, indent: int = 2) -> str:
        return json.dumps(
            [e.to_dict() for e in self._entries], indent=indent, sort_keys=True
        )
