# SPDX-License-Identifier: LGPL-2.1-or-later
"""Typed errors of the replica sync protocol (PLAN-019 section 4.2, P2-DES section 2)."""

from __future__ import annotations

#: Why a replica was (or must be) brought back in step with a full snapshot.
RESYNC_NO_DOCUMENT = "no_document"
RESYNC_UUID = "uuid_mismatch"
RESYNC_SEQ = "seq_mismatch"
RESYNC_DIGEST = "digest_mismatch"
RESYNC_CONFLICT = "conflict"
RESYNC_APPLY_ERROR = "apply_error"
RESYNC_PROTO = "proto_mismatch"
RESYNC_PAYLOAD = "payload_corrupt"
RESYNC_JOURNAL = "journal_floor"
RESYNC_TOMBSTONES = "tombstone_cap"
RESYNC_MERGE = "merge_diverged"

RESYNC_REASONS = frozenset({
    RESYNC_NO_DOCUMENT, RESYNC_UUID, RESYNC_SEQ, RESYNC_DIGEST, RESYNC_CONFLICT, RESYNC_APPLY_ERROR,
    RESYNC_PROTO, RESYNC_PAYLOAD, RESYNC_JOURNAL, RESYNC_TOMBSTONES, RESYNC_MERGE,
})


class ReplicaError(Exception):
    """Base of every replica-protocol error."""


class ProtocolMismatch(ReplicaError):
    """The peer speaks another protocol version, or sent a malformed message."""


class PayloadCorrupt(ReplicaError):
    """A payload file does not match its recorded sha256."""


class ResyncRequired(ReplicaError):
    """The incremental path cannot continue; a full snapshot is needed. `reason` is one of RESYNC_REASONS."""

    def __init__(self, reason: str, detail: str = ""):
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason
        self.detail = detail


class ChangeSetConflict(ReplicaError):
    """A change set could not be applied: base moved, or an (id, property) / name collision. Nothing changed."""


class ApplyFailed(ReplicaError):
    """Applying a change set raised something other than a conflict."""


class DigestMismatch(ReplicaError):
    """A replica still disagrees with the master after a full snapshot: not recoverable by resync."""

    def __init__(self, message: str, differing: tuple = ()):
        super().__init__(message)
        self.differing = tuple(differing)


class TransportError(ReplicaError):
    """The channel to a replica failed (timeout, closed)."""
