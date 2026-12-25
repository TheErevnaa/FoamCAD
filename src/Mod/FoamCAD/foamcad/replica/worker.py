# SPDX-License-Identifier: LGPL-2.1-or-later
"""Replica side of the sync protocol: applies change sets and snapshots, answers with seq + digest."""

from __future__ import annotations

import hashlib
from typing import Any, Callable

from . import digest, messages
from .changeset_api import ApiConflict, ChangeSetApi
from .errors import (
    ApplyFailed, PayloadCorrupt, ProtocolMismatch, RESYNC_APPLY_ERROR, RESYNC_CONFLICT, RESYNC_DIGEST,
    RESYNC_NO_DOCUMENT, RESYNC_PAYLOAD, RESYNC_PROTO, RESYNC_SEQ, RESYNC_UUID,
)
from .linked_files import linked_documents
from .messages import (
    Ack, ChangeSetMsg, Hello, RelaySet, ResyncRequest, SaveReport, SaveRequest, Snapshot, TaskResult,
)


def _file_sha(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


class ReplicaWorker:
    """One replica document. `handle(msg)` returns the reply message; protocol trouble that a snapshot
    cures becomes a `ResyncRequest`, never an exception. The replica never recomputes."""

    def __init__(self, api: ChangeSetApi, doc: Any = None, *, verify_digest: bool = True, name: str = "Replica"):
        self.api = api
        self.doc = doc
        self.verify_digest = verify_digest
        self.name = name
        #: (kind, detail) log of what the replica did, for evidence.
        self.log: list[tuple[str, str]] = []
        self.applied = 0
        self.snapshots = 0
        #: P6-SAVE: header property hashes the replica document already carries (see `header.apply`)
        self.header_cache: dict = {}
        self.saves = 0
        #: BUG-4773: copies of the files the document links to, open beside it: path -> [document, the name the
        #: document has where the user works, its seq when it was opened]
        self.companions: dict = {}

    def seq(self) -> int:
        return self.api.seq(self.doc) if self.doc is not None else -1

    def root_digest(self) -> str:
        return digest.root_digest(self.api.object_digests(self.doc)) if self.doc is not None else ""

    def _ack(self) -> Ack:
        return Ack(self.seq(), self.root_digest() if self.verify_digest else "")

    def _resync(self, reason: str, detail: str = "") -> ResyncRequest:
        self.log.append(("resync", f"{reason} {detail}".strip()))
        return ResyncRequest(reason, self.seq(), detail)

    def handle(self, msg):
        if getattr(msg, "proto", messages.PROTO) != messages.PROTO:
            return self._resync(RESYNC_PROTO, f"proto {msg.proto}")
        if isinstance(msg, Hello):
            return self._hello(msg)
        if isinstance(msg, ChangeSetMsg):
            return self._changeset(msg)
        if isinstance(msg, RelaySet):
            return self._relay(msg)
        if isinstance(msg, Snapshot):
            return self._snapshot(msg)
        if isinstance(msg, SaveRequest):
            return self._save(msg)
        raise ProtocolMismatch(f"replica cannot handle {type(msg).__name__}")

    def _hello(self, msg: Hello):
        if self.doc is None:
            return self._resync(RESYNC_NO_DOCUMENT)
        if self.api.doc_uuid(self.doc) != msg.doc_uuid:
            return self._resync(RESYNC_UUID)
        if msg.adopt and msg.expect_seq >= 0 and self.seq() != msg.expect_seq:
            return self._resync(RESYNC_SEQ, f"adopt: have {self.seq()} != {msg.expect_seq}")
        if msg.adopt:
            # An empty digest is a master that does not verify (the pool's hot path): trust the seq handover.
            if msg.root_digest and self.root_digest() != msg.root_digest:
                return self._resync(RESYNC_DIGEST, "adopt: content differs")
            self.api.adopt_seq(self.doc, msg.seq)
            self.log.append(("adopt", str(msg.seq)))
        return self._ack()

    def _changeset(self, msg: ChangeSetMsg):
        if self.doc is None:
            return self._resync(RESYNC_NO_DOCUMENT)
        if hashlib.sha256(msg.payload).hexdigest() != msg.payload_sha256:
            return self._resync(RESYNC_PAYLOAD, "changeset sha256")
        if msg.rewind:
            self.api.adopt_seq(self.doc, msg.base_seq)
        have = self.seq()
        if msg.base_seq != have:
            return self._resync(RESYNC_SEQ, f"base {msg.base_seq} != have {have}")
        try:
            self.api.apply(self.doc, msg.payload, strict=True, record=False, adopt_seq=True)
        except ApiConflict as exc:
            return self._resync(RESYNC_CONFLICT, str(exc))
        except Exception as exc:  # the state is unknown after a failed apply: a snapshot replaces it
            return self._resync(RESYNC_APPLY_ERROR, f"{type(exc).__name__}: {exc}")
        self.applied += 1
        if self.seq() != msg.to_seq:
            return self._resync(RESYNC_SEQ, f"after apply seq {self.seq()} != {msg.to_seq}")
        self.log.append(("apply", f"{msg.base_seq}->{msg.to_seq}"))
        return self._ack()

    def _relay(self, msg: RelaySet):
        """BUG-2240: take the other bins' results of a parallel run. The replica must stand where its own task left
        it (`skip`'s seq) or, when it produced none, at the base; each other set applies after a rewind to the base.
        Their shapes are queued for decoding on Part's C++ threads first (`api.prepare`), so they decode side by side
        while the sets apply one after another."""
        if self.doc is None:
            return self._resync(RESYNC_NO_DOCUMENT)
        start = msg.sets[msg.skip][0] if 0 <= msg.skip < len(msg.sets) else msg.base_seq
        if self.seq() != start:
            return self._resync(RESYNC_SEQ, f"relay: have {self.seq()} != {start}")
        prepare = getattr(self.api, "prepare", None)
        chunks = [(index, to, data, hashlib.sha256(data).hexdigest() if prepare else None)
                  for index, to, data in msg.chunks() if index != msg.skip]
        for _index, _to, data, key in chunks:
            if prepare is not None:
                prepare(data, key)
        pending = [key for _i, _t, _d, key in chunks if key is not None]
        try:
            for _index, to, data, key in chunks:
                self.api.adopt_seq(self.doc, msg.base_seq)
                if key is not None:
                    pending.remove(key)   # the apply releases what it did not take
                try:
                    if key is None:
                        self.api.apply(self.doc, data, strict=True, record=False, adopt_seq=True)
                    else:
                        self.api.apply(self.doc, data, strict=True, record=False, adopt_seq=True, prepared=key)
                except Exception as exc:  # noqa: BLE001 - ApiConflict or a failed apply: a snapshot replaces the state
                    reason = RESYNC_CONFLICT if isinstance(exc, ApiConflict) else RESYNC_APPLY_ERROR
                    return self._resync(reason, f"relay: {type(exc).__name__}: {exc}")
                self.applied += 1
                if self.seq() != to:
                    return self._resync(RESYNC_SEQ, f"relay: after apply seq {self.seq()} != {to}")
        finally:
            for key in pending:
                self.api.release(key)
        if msg.root_digest and self.root_digest() != msg.root_digest:
            return self._resync(RESYNC_DIGEST, "relay: content differs")
        self.api.adopt_seq(self.doc, msg.seq)
        self.log.append(("relay", f"{msg.base_seq}->{msg.seq} ({len(chunks)} sets)"))
        return self._ack()

    def _snapshot(self, msg: Snapshot):
        if msg.blank_uid:   # BUG-2586: a never-saved document's base is an empty document (its state at seq 0)
            try:
                new = self.api.new_blank(self.name, msg.blank_uid)
            except Exception as exc:
                raise ApplyFailed(f"blank base failed: {type(exc).__name__}: {exc}") from exc
        else:
            if _file_sha(msg.path) != msg.sha256:
                raise PayloadCorrupt(f"snapshot {msg.path}: sha256 does not match its header")
            if msg.companions or self.companions:
                try:
                    why = self._open_companions(msg.companions)
                except Exception as exc:  # noqa: BLE001 - a missing or unreadable copy
                    why = f"{type(exc).__name__}: {exc}"
                if why:
                    return self._resync(RESYNC_UUID, f"linked file: {why}")
            try:
                new = self.api.open_snapshot(msg.path, self.name)
            except Exception as exc:
                raise ApplyFailed(f"snapshot open failed: {type(exc).__name__}: {exc}") from exc
        old, self.doc = self.doc, new
        self.header_cache = {}
        if old is not None and old is not new:   # BUG-2214: a same-path open returns the open document; never close it
            self.api.close(old)
        self.api.adopt_seq(self.doc, msg.seq)
        self.snapshots += 1
        self.log.append(("snapshot", f"{msg.seq} blank" if msg.blank_uid else str(msg.seq)))
        return self._ack()

    # -- linked files (BUG-4773) ---------------------------------------------------------------------------
    def _open_companions(self, wanted: list) -> str:
        """Open the copies of the linked files, in place of what is open; why they do not serve, or ""."""
        self.close()
        for path, name, uid, date in wanted:
            doc = self.api.open_snapshot(path, name)
            self.companions[path] = [doc, name, self.api.seq(doc)]
            if str(doc.Uid) != uid or str(doc.LastModifiedDate) != date:
                return f"{name} is not the document that is open"
        return ""

    def companions_changed(self) -> bool:
        return any(self.api.seq(doc) != seq for doc, _name, seq in self.companions.values())

    def links_wrong(self, expected: list) -> str:
        """Why the links of the replica do not lead where the user's lead (`expected`: names of documents), or ""."""
        if self.companions_changed():
            return "a linked file was changed"
        names = {doc.Name: name for doc, name, _seq in self.companions.values()}
        found = {names.get(d.Name, d.Name) for d in linked_documents(self.doc)}
        return "" if found == set(expected) else f"links lead to {sorted(found)}, not to {sorted(expected)}"

    def linked_names(self) -> dict:
        """Document names here that differ from the user's: {name here: the user's}."""
        return {doc.Name: name for doc, name, _seq in self.companions.values() if doc.Name != name}

    def close(self) -> None:
        """Close the replica document, then what it links to."""
        if self.doc is not None:
            self.api.close(self.doc)
            self.doc = None
        for doc, _name, _seq in reversed(list(self.companions.values())):
            self.api.close(doc)
        self.companions = {}

    def _save(self, msg: SaveRequest):
        from . import save_task  # noqa: PLC0415

        why = self.links_wrong(msg.linked) if msg.linked and self.doc is not None else ""
        if why:
            self.log.append(("save", f"{msg.seq} {why}"))
            return SaveReport(msg.save_id, "resync", seq=self.seq(), detail=why)
        report = save_task.run_save(self.api, self.doc, msg, self.header_cache)
        if report.status == "done":
            self.saves += 1
        self.log.append(("save", f"{msg.seq} {report.status}"))
        return report

    def run_task(self, work: Callable[[Any], Any]) -> tuple[TaskResult, Any]:
        """Run `work(doc)` on the replica (it may recompute); return what it changed and its value.

        `base_seq` is the replica's seq before the work, equal to the master's when the replica was in
        step. Apply the result on the master with `ReplicaMaster.merge_task_result`.
        """
        if self.doc is None:
            raise ApplyFailed("replica has no document")
        base = self.seq()
        value = work(self.doc)
        data, info = self.api.export(self.doc, base)
        self.log.append(("task", f"{base}->{info.get('to')}"))
        return TaskResult.make(base, data, info.get("nObjects", 0), info.get("nDeleted", 0)), value
