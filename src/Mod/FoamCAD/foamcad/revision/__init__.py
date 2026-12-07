# SPDX-License-Identifier: LGPL-2.1-or-later
"""Project and revision model (Architecture Contract D)."""

from .journal import JournalEntry, JournalError, OperationJournal
from .persistence import (
    DOCUMENT_PROPERTY,
    PersistenceError,
    SchemaVersionError,
    decode,
    encode,
    from_json,
    has_metadata,
    load_from_document,
    save_to_document,
    to_json,
)
from .model import (
    ArtifactStatus,
    Revision,
    RevisionConflict,
    RevisionError,
    RevisionGraph,
    RevisionStatus,
    SoftwareStamp,
    SourceAsset,
)

__all__ = [
    "DOCUMENT_PROPERTY",
    "ArtifactStatus",
    "JournalEntry",
    "JournalError",
    "OperationJournal",
    "Revision",
    "RevisionConflict",
    "RevisionError",
    "RevisionGraph",
    "RevisionStatus",
    "SoftwareStamp",
    "PersistenceError",
    "SchemaVersionError",
    "SourceAsset",
    "decode",
    "encode",
    "from_json",
    "has_metadata",
    "load_from_document",
    "save_to_document",
    "to_json",
]
