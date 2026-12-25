# SPDX-License-Identifier: LGPL-2.1-or-later
"""Master side of the sync protocol: tracks each replica's revision and sends change sets.

One `ReplicaMaster` owns one master document and any number of replicas. Everything here runs on the thread
that owns the document (export and apply are not thread-safe, P2-DES risk 13).

Sync of one replica:
  fast path   `ChangeSeq` equal to the acknowledged seq: nothing to send.
  delta       export from the acknowledged seq, send, expect an Ack with the new seq and the master's root digest.
  snapshot    anything else: a missing / diverged replica, a `ResyncRequest`, a journal floor or tombstone cap
              beyond the acknowledged seq, a refused export, or a digest mismatch after a delta.
A mismatch that survives a snapshot is not recoverable and raises `DigestMismatch`.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field, replace
from typing import Any, Callable

from ..support import file_stamps
from . import digest, messages
from .changeset_api import ApiConflict, ApiResyncRequired, ChangeSetApi
from .errors import (
    ChangeSetConflict, DigestMismatch, RESYNC_DIGEST, RESYNC_NO_DOCUMENT, RESYNC_SEQ,
    RESYNC_TOMBSTONES, ReplicaError,
)
from .linked_files import LinkedFiles
from .messages import Ack, ChangeSetMsg, Hello, ResyncRequest, Snapshot, TaskResult
from .sliced_snapshot import register_copy_dir, unregister_copy_dir


class LoopbackTransport:
    """In-process transport. Messages still go through `to_wire` / `from_wire`, so framing and sha256 are tested."""

    def __init__(self, worker):
        self.worker = worker

    def request(self, msg):
        sent = messages.from_wire(*messages.to_wire(msg))
        return messages.from_wire(*messages.to_wire(self.worker.handle(sent)))


def snapshot_digest(path: str, stop: threading.Event | None = None) -> str | None:
    """The sha256 a `Snapshot` message carries for the file at *path*. File reads and hashlib release the GIL, so it
    may run on any thread (BUG-2652: `PoolExecutor` reads a finished priming snapshot off the GUI thread).
    None when *stop* is set before the read ends (checked after every 1 MiB block, BUG-3516)."""
    h = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            if stop is not None and stop.is_set():
                return None
            h.update(block)
    return h.hexdigest()


def copy_with_digest(path: str, dest: str, stop: threading.Event | None = None) -> str | None:
    """BUG-4548: copy *path* to *dest* and return the copy's `snapshot_digest` (one read of *path*). None, and no
    *dest*, when *stop* is set before the copy ends. Raises OSError."""
    h = hashlib.sha256()
    try:
        with open(path, "rb") as src, open(dest, "wb") as out:
            for block in iter(lambda: src.read(1 << 20), b""):
                if stop is not None and stop.is_set():
                    break
                h.update(block)
                out.write(block)
            else:
                return h.hexdigest()
    except OSError:
        _remove_quietly(dest)
        raise
    _remove_quietly(dest)
    return None


def _remove_quietly(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


#: W7-X38 (BUG-3516): the `_FileDigest` reads in flight, by normalised path. A save over a file that is being read
#: here failed with "file is marked as read-only": the save first opens the file for writing with no sharing
#: (`FileInfo::isWritable`), so any open handle reads as a read-only file. A save of that path stops the read (within
#: one block) before its write test; the digest is then None and the owner reads the saved file itself if needed.
_READING: dict = {}
_READING_LOCK = threading.Lock()
_SAVE_GUARD: list = []


def _path_key(path: str) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def stop_file_reads(path: str, timeout_s: float = 5.0) -> int:
    """Stop the file digests reading *path* and wait until they closed it. Returns how many were stopped."""
    with _READING_LOCK:
        jobs = list(_READING.get(_path_key(path), ()))
    for job in jobs:
        job.stop(timeout_s)
    return len(jobs)


class _SaveGuard:
    """Document observer: a save first stops this module's reads of the file it writes (BUG-3516)."""

    def slotStartSaveDocument(self, _document, filename):  # noqa: N802 - FoamCAD observer API
        if filename:
            stop_file_reads(filename)


def _install_save_guard() -> None:
    """Register `_SaveGuard` once, when the host application is loaded (never imported from here: 3.2)."""
    if _SAVE_GUARD:
        return
    import sys  # noqa: PLC0415
    app = sys.modules.get("FoamApp")
    if app is None or not hasattr(app, "addDocumentObserver"):
        return
    _SAVE_GUARD.append(_SaveGuard())
    app.addDocumentObserver(_SAVE_GUARD[0])


class _FileDigest:
    """BUG-3299 (row 3): the `snapshot_digest` of the file at key (path, size, mtime_ns), read on its own thread when
    the file basis is armed, so the first replica seeded from the file does not read the whole file on the owner
    thread. `value` is None when the read failed or the file changed meanwhile (the owner then reads it itself)."""

    def __init__(self, key: tuple, copy: str = ""):
        self.key = key
        self.copy = copy      # BUG-4548: where the file is copied while it is read ("": digest only)
        self.value = None
        self._done = threading.Event()
        self._stop = threading.Event()
        _install_save_guard()
        with _READING_LOCK:
            _READING.setdefault(_path_key(key[0]), set()).add(self)
        threading.Thread(target=self._run, name="foamcad-file-digest", daemon=True).start()

    def _run(self):
        try:
            if self.copy:
                sha = copy_with_digest(self.key[0], self.copy, self._stop)
            else:
                sha = snapshot_digest(self.key[0], self._stop)
            st = os.stat(self.key[0])
            if sha is not None and (self.key[0], st.st_size, st.st_mtime_ns) == self.key:
                self.value = sha
        except OSError:
            pass
        finally:
            with _READING_LOCK:
                jobs = _READING.get(_path_key(self.key[0]))
                if jobs is not None:
                    jobs.discard(self)
                    if not jobs:
                        del _READING[_path_key(self.key[0])]
            self._done.set()

    def stop(self, timeout_s: float | None = None) -> bool:
        """BUG-3516: end the read early (value stays None) and wait until the file is closed."""
        self._stop.set()
        return self._done.wait(timeout_s)

    def wait(self, timeout_s: float | None = None) -> bool:
        return self._done.wait(timeout_s)


@dataclass
class SyncResult:
    replica: str
    kind: str  # noop | delta | snapshot
    from_seq: int = -1
    to_seq: int = -1
    reason: str = ""
    payload_bytes: int = 0
    n_objects: int = 0
    n_deleted: int = 0
    seconds: float = 0.0
    #: Resync causes seen on the way (a delta that fell back to a snapshot has one entry).
    resyncs: list = field(default_factory=list)


@dataclass
class SyncPlan:
    """What `ReplicaMaster.plan_sync` decided: the messages to send (in order) and where the replica ends up."""
    replica: str
    kind: str  # noop | delta | snapshot
    to_seq: int
    from_seq: int
    messages: list
    root_digest: str = ""
    bytes: int = 0
    seconds: float = 0.0
    cleanup: str = ""


class PendingPlan:
    """BUG-3299: a `plan_sync` result whose change set is still being written off the owner thread
    (`ReplicaMaster.begin_plan` / `begin_settle`). `wait` runs on any thread and never raises; `finish` (owner
    thread, once `wait` is True) gives the SyncPlan (kind "settle": the rewind message), or None when the export
    failed; `claim` records what sending it implies, so call it only when the plan is sent; `discard` gives it up."""

    pending = True

    def __init__(self, master, name, kind, from_seq, cur, digest_now, started, *, job=None, head=None, waits=(),
                 blank=None, after=None):
        self.master, self.name, self.kind = master, name, kind
        self.from_seq, self.cur, self.digest_now, self.started = from_seq, cur, digest_now, started
        self.job, self.head, self.waits, self.blank, self.after = job, head, tuple(waits), blank, after

    @property
    def key(self):
        return (self.from_seq, self.cur)

    def wait(self, timeout_s: float | None = None) -> bool:
        deadline = None if timeout_s is None else time.monotonic() + timeout_s
        for item in (*self.waits, self.job):
            if item is None:
                continue
            left = None if deadline is None else max(0.0, deadline - time.monotonic())
            try:
                if not item.wait(left):
                    return False
            except Exception:  # noqa: BLE001 - `finish` reports it on the owner thread
                return True
        return True

    def finish(self):
        return self.master._finish_pending(self)

    def claim(self) -> None:
        if self.blank is not None:
            self.master.replicas[self.name].blank = self.blank
            if self.blank:
                self.master._log(replica=self.name, kind="blank-base", to=self.cur, bytes=0)

    def discard(self) -> None:
        if self.job is not None:
            if self.master._exports.get(self.key) is self.job:
                del self.master._exports[self.key]
            self.job.discard()


@dataclass
class _Replica:
    name: str
    transport: Any
    acked_seq: int | None = None
    root_digest: str = ""
    #: BUG-2586: the replica was seeded from an empty document, not the document's file: its Uid is its own
    blank: bool = False


class ReplicaMaster:
    def __init__(self, doc: Any, api: ChangeSetApi, *, snapshot_dir: str | None = None, verify: bool = True,
                 suspend: Callable[[Any], contextlib.AbstractContextManager] | None = None):
        self.doc = doc
        self.api = api
        self.verify = verify
        self._suspend = suspend or (lambda _doc: contextlib.nullcontext())
        self._own_dir = snapshot_dir is None
        self.snapshot_dir = snapshot_dir or tempfile.mkdtemp(prefix="foamcad-replica-")
        self.replicas: dict[str, _Replica] = {}
        #: Everything the master did, for evidence and for the "logs it" requirement of PLAN-019 4.2.
        self.events: list[dict] = []
        self._last_detail = ""
        #: BUG-2218: a blank replica may open the master's own file (state at ChangeSeq 0) and take the delta from 0,
        #: instead of waiting for `saveCopy` (9 s on a 357-object document). Off unless the executor opts in: in
        #: one process (loopback) a second `openDocument` of the same path would return the master's own document.
        self.file_base = False
        self._file_sha: tuple = ()
        self._file_armed: tuple = ()   # (path, size, mtime_ns) when file_base was switched on
        #: BUG-2586: with the file basis on, a never-saved document (no FileName, nothing tombstoned) may seed a replica
        #: from an empty document plus the delta from seq 0. The replica document has its own Uid (it cannot be set),
        #: so only a caller whose output does not carry the Uid (a recovery checkpoint) switches this on.
        self.blank_base = False
        self._export_memo = None       # ((from_seq, seq), payload, info) of the last delta export (BUG-2266)
        self._exports: dict = {}       # BUG-3299: (from_seq, seq) -> export job being written off the owner thread
        self._file_job = None          # BUG-3299: the armed file's digest, read on its own thread
        #: BUG-4548: a replica is seeded from a private copy of the document's file, never from the file itself: a
        #: worker process reading the user's file (digest, then openDocument) holds it open, and the core's write test
        #: (`FileInfo::isWritable`, an open with no sharing) then refused the first save of a just reopened document
        #: as "read-only" (B392 run3). The copy is made while `_FileDigest` reads the file; (key, path) of it.
        self._file_copy: tuple = ()
        self.linked = LinkedFiles(doc, self.snapshot_dir)   # BUG-4773: copies of the files the document links to
        self.companions: list = []     # what goes with every snapshot: `linked.companions` once they stand
        self._home = self.snapshot_dir

    # -- helpers -----------------------------------------------------------------------------------------
    def link_state(self) -> tuple[str, str]:
        """BUG-4773: `LinkedFiles.state`. When new copies stand, every replica is made again beside them."""
        state, why = self.linked.state()
        if state == "ready" and self.linked.folder != self.snapshot_dir:
            armed = self._file_armed
            self._drop_file_job()
            self._drop_file_copy()
            unregister_copy_dir(self.snapshot_dir)
            self.snapshot_dir, self.companions = self.linked.folder, self.linked.companions
            register_copy_dir(self.snapshot_dir)
            for rs in self.replicas.values():
                rs.acked_seq = None
            if self.file_base:
                self.arm_file_base()
                self.file_base = not armed or armed == self._file_armed
        return state, why

    def _log(self, **event):
        self.events.append(event)

    def seq(self) -> int:
        return self.api.seq(self.doc)

    def root_digest(self) -> str:
        return digest.root_digest(self.api.object_digests(self.doc)) if self.verify else ""

    def _check_ack(self, reply, want_seq: int, want_digest: str):
        """None when the Ack agrees with the master, else the resync reason."""
        self._last_detail = ""
        if isinstance(reply, ResyncRequest):
            self._last_detail = reply.detail
            return reply.reason
        if isinstance(reply, Ack) and reply.seq == want_seq and reply.root_digest and reply.root_digest != want_digest:
            self._last_detail = "replica digest differs"
        if not isinstance(reply, Ack):
            return RESYNC_SEQ
        if reply.seq != want_seq:
            return RESYNC_SEQ
        if self.verify and reply.root_digest and reply.root_digest != want_digest:
            return RESYNC_DIGEST
        return None

    # -- replicas ----------------------------------------------------------------------------------------
    def attach(self, name: str, transport) -> SyncResult:
        """Register a replica and bring it in step (handshake, then a snapshot if it is not already equal)."""
        rs = self.replicas[name] = _Replica(name, transport)
        started = time.perf_counter()
        seq, root = self.seq(), self.root_digest()
        reply = transport.request(Hello(self.api.doc_uuid(self.doc), seq, root))
        reason = self._check_ack(reply, seq, root)
        if reason is None:
            rs.acked_seq, rs.root_digest = seq, root
            return SyncResult(name, "noop", seq, seq, seconds=time.perf_counter() - started)
        return self._snapshot(rs, reason or RESYNC_NO_DOCUMENT, [reason], started)

    def detach(self, name: str):
        self.replicas.pop(name, None)

    def acked_seq(self, name: str):
        return self.replicas[name].acked_seq

    def sync(self, name: str | None = None) -> list[SyncResult]:
        return [self._sync_one(self.replicas[n]) for n in ([name] if name else list(self.replicas))]

    # -- delta -------------------------------------------------------------------------------------------
    def _sync_one(self, rs: _Replica) -> SyncResult:
        started = time.perf_counter()
        cur = self.seq()
        if rs.acked_seq is None:
            return self._snapshot(rs, RESYNC_NO_DOCUMENT, [], started)
        if cur == rs.acked_seq:
            return SyncResult(rs.name, "noop", cur, cur, seconds=time.perf_counter() - started)
        if self.api.tomb_floor(self.doc) > rs.acked_seq:
            return self._snapshot(rs, RESYNC_TOMBSTONES, [RESYNC_TOMBSTONES], started)
        try:
            payload, info = self.api.export(self.doc, rs.acked_seq)
        except ApiResyncRequired as exc:
            return self._snapshot(rs, exc.reason, [exc.reason], started)
        to = int(info.get("to", cur))
        msg = ChangeSetMsg.make(rs.acked_seq, to, info.get("nObjects", 0), info.get("nDeleted", 0), payload)
        reply = rs.transport.request(msg)
        root = self.root_digest()
        reason = self._check_ack(reply, to, root)
        if reason is not None:
            return self._snapshot(rs, reason, [reason], started, self._last_detail)
        base = rs.acked_seq
        rs.acked_seq, rs.root_digest = to, root
        self._log(replica=rs.name, kind="delta", from_seq=base, to_seq=to, bytes=len(payload))
        return SyncResult(rs.name, "delta", base, to, payload_bytes=len(payload), n_objects=msg.n_objects,
                          n_deleted=msg.n_deleted, seconds=time.perf_counter() - started)

    # -- snapshot ----------------------------------------------------------------------------------------
    def _snapshot(self, rs: _Replica, reason: str, resyncs: list, started: float, detail: str = "") -> SyncResult:
        seq = self.seq()
        path = os.path.join(self.snapshot_dir, f"snap-{rs.name}-{seq}-{uuid.uuid4().hex[:8]}.FCStd")
        self.api.save_snapshot(self.doc, path)
        h = hashlib.sha256()
        with open(path, "rb") as handle:
            for block in iter(lambda: handle.read(1 << 20), b""):
                h.update(block)
        reply = rs.transport.request(Snapshot(seq, path, h.hexdigest(), companions=self.companions))
        root = self.root_digest()
        bad = self._check_ack(reply, seq, root)
        try:
            os.remove(path)
        except OSError:
            pass
        self._log(replica=rs.name, kind="snapshot", reason=reason, detail=detail, seq=seq, had=rs.acked_seq)
        if bad is not None:
            rs.acked_seq = None
            raise DigestMismatch(f"replica {rs.name!r} still differs after a snapshot at seq {seq} ({bad})")
        previous, rs.acked_seq, rs.root_digest = rs.acked_seq, seq, root
        rs.blank = False
        return SyncResult(rs.name, "snapshot", -1 if previous is None else previous, seq, reason=reason,
                          seconds=time.perf_counter() - started, resyncs=list(resyncs))

    # -- results coming back -----------------------------------------------------------------------------
    def merge_task_result(self, name: str, result: TaskResult, *, transaction_label: str | None = None) -> dict:
        """Apply a replica's result on the master in merge mode (`strict=False, record=True`).

        A refusal (an (id, property) changed on the master after `base_seq`, or an id / name collision)
        raises `ChangeSetConflict` and changes nothing; P3 rebases and re-runs. `transaction_label` opens a
        transaction around the apply when the caller has none open (the facade normally owns it).
        """
        scope = self.api.transaction(self.doc, transaction_label) if transaction_label else contextlib.nullcontext()
        with scope:
            info, before, after = self.apply_result(name, result)
        rs = self.replicas[name]
        msg = self.settle_message(name, result, before, after)
        if msg is None:
            rs.acked_seq = None
            return info
        reply = rs.transport.request(msg)
        root = self.root_digest()
        if self._check_ack(reply, after, root) is None:
            rs.acked_seq, rs.root_digest = after, root
        else:
            rs.acked_seq = None
        return info

    def apply_result(self, name: str, result: TaskResult) -> tuple[dict, int, int]:
        """The document half of a merge: apply `result` on the master. Returns (info, seq before, seq after).

        Does not touch the replica; `settle_message` says how to bring it in step. A refusal raises
        `ChangeSetConflict` and changes nothing. The caller owns any transaction (the facade does)."""
        if hashlib.sha256(result.changeset).hexdigest() != result.changeset_sha256:
            raise ReplicaError("task result payload does not match its sha256")
        before = self.seq()
        try:
            with self._suspend(self.doc):
                if getattr(self.api, "prepare", None) is not None:   # BUG-2219: its prepare step ran off-thread
                    info = self.api.apply(self.doc, result.changeset, strict=False, record=True, adopt_seq=False,
                                          prepared=result.changeset_sha256)
                else:
                    info = self.api.apply(self.doc, result.changeset, strict=False, record=True, adopt_seq=False)
        except ApiConflict as exc:
            raise ChangeSetConflict(str(exc)) from exc
        after = self.seq()
        self._log(replica=name, kind="merge", base_seq=result.base_seq, master_before=before, master_after=after)
        # BUG-2219 (b): keep-warm forwards these bytes instead of re-exporting them on the owner thread (`plan_sync`)
        self._forward = (result.base_seq, after, int(info.get("to", -1)), result.changeset, info) \
            if before == result.base_seq and "to" in info else None
        return info, before, after

    def settle_message(self, name: str, result: TaskResult, before: int, after: int, *, trust: bool = False):
        """The message that puts the replica that produced `result` in step with the master after the merge.

        No commit came between (`before == base_seq`): the replica already holds exactly the master's content,
        only its seq differs, so it adopts `after` (a `Hello`). Otherwise (BUG-2197) the master moved on while
        the task ran: the replica holds base + the task's changes and lacks the commits in between, so the master
        exports from `base_seq` (the in-between commits plus the merged task changes, which re-apply as a fixed
        point) and the replica rewinds to `base_seq` first. None when the replica must be re-snapshotted (the
        export was refused)."""
        if before == result.base_seq:
            return Hello(self.api.doc_uuid(self.doc), after, "" if trust else self.root_digest(), adopt=True)
        try:
            payload, info = self.api.export(self.doc, result.base_seq)
        except ApiResyncRequired:
            return None
        return replace(ChangeSetMsg.make(result.base_seq, int(info.get("to", after)), info.get("nObjects", 0),
                                         info.get("nDeleted", 0), payload), rewind=True)

    def settle_group(self, base_seq: int):
        """BUG-2266: the ONE message that puts every replica whose task started at `base_seq` in step with the master
        after all their results were merged: a rewind to `base_seq` plus the master's change set from there (the merged
        task changes re-apply as a fixed point). The per-bin `settle_message` exports once per merge and grows with each
        one; a group export is paid once however many replicas share the base. None: the export was refused (the
        replicas must be re-snapshotted)."""
        try:
            payload, info = self.api.export(self.doc, base_seq)
        except ApiResyncRequired:
            return None
        return replace(ChangeSetMsg.make(base_seq, int(info.get("to", self.seq())), info.get("nObjects", 0),
                                         info.get("nDeleted", 0), payload), rewind=True)

    # -- non-blocking halves (P3: the GUI thread never waits for a reply) -------------------------------------
    def attach_nowait(self, name: str) -> None:
        """Register a replica without talking to it: its first `plan_sync` is a snapshot."""
        self.replicas[name] = _Replica(name, None)

    def plan_sync(self, name: str, allow_snapshot: bool = True, digest_now: str | None = None) -> "SyncPlan | None":
        """The messages that bring replica `name` to the master's current seq; sends nothing, waits for nothing.

        `allow_snapshot=False` (P6-SAVE: the GUI thread must not run `saveCopy`) returns None where only a
        `saveCopy` snapshot would do.

        Runs on the owner thread (export is not thread-safe). A snapshot is a `saveCopy`, which is a real block
        of the owner thread (P6 makes it asynchronous); a delta is milliseconds.

        `digest_now` (BUG-2240): the master's `root_digest()`, when the caller took it for several replicas at the same
        document state (`par_recompute.prepare_bins`); otherwise it is computed here, once per call."""
        rs = self.replicas[name]
        started = time.perf_counter()
        cur = self.seq()
        if digest_now is None:
            digest_now = self.root_digest()
        if rs.acked_seq is not None and cur == rs.acked_seq:
            return SyncPlan(name, "noop", cur, cur, [], digest_now)
        forward = getattr(self, "_forward", None)
        if forward is not None and rs.acked_seq == forward[0] and cur == forward[1]:
            # BUG-2219 (b): a replica at the merged task's base takes the worker's own change set (what the producing
            # replica applied to itself from that base) and then adopts the master's seq: no export on the owner
            # thread. Correct exactly when the producer's settle Hello is: the master moved only by this apply
            # (before == base, and cur == after: a later edit, rebind_proxies included, moves cur and falls back to
            # the export). Under verify the Hello carries the master's root digest, so a replica that differs resyncs.
            base, after, to, payload, info = forward
            msgs = [ChangeSetMsg.make(base, to, info.get("objects", 0), info.get("deleted", 0), payload),
                    Hello(self.api.doc_uuid(self.doc), after, digest_now, adopt=True, expect_seq=to)]
            return SyncPlan(name, "forward", after, base, msgs, digest_now, bytes=len(payload),
                            seconds=time.perf_counter() - started)
        if rs.acked_seq is not None and self.api.tomb_floor(self.doc) <= rs.acked_seq:
            try:
                payload, info = self._export_shared(rs.acked_seq, cur)
            except ApiResyncRequired:
                pass
            else:
                to = int(info.get("to", cur))
                msg = ChangeSetMsg.make(rs.acked_seq, to, info.get("nObjects", 0), info.get("nDeleted", 0), payload)
                return SyncPlan(name, "delta", to, rs.acked_seq, [msg], digest_now,
                                bytes=len(payload), seconds=time.perf_counter() - started)
        if self.file_base and rs.acked_seq is None:
            plan = self._file_base_plan(name, cur, digest_now, started)
            if plan is not None:
                return plan
        if not allow_snapshot:
            return None
        path = os.path.join(self.snapshot_dir, f"snap-{name}-{cur}-{uuid.uuid4().hex[:8]}.FCStd")
        self.api.save_snapshot(self.doc, path)
        rs.blank = False
        h = hashlib.sha256()
        with open(path, "rb") as handle:
            for block in iter(lambda: handle.read(1 << 20), b""):
                h.update(block)
        return SyncPlan(name, "snapshot", cur, -1, [Snapshot(cur, path, h.hexdigest(), companions=self.companions)],
                        digest_now, seconds=time.perf_counter() - started, cleanup=path)

    def begin_plan(self, name: str, digest_now: str | None = None):
        """BUG-3299: `plan_sync(name, allow_snapshot=False)` for the background warmer, without writing a change set
        on the owner thread: the set's data is taken now (`api.begin_export`) and its ZIP (the shapes' BREP and the
        deflate, 0.3-1.5 s of a GUI turn on the pavilion) is written on a C++ thread.

        Returns a SyncPlan when nothing is left to write (noop, forward, a delta already exported for this revision),
        a PendingPlan (`wait` off the owner thread, then `finish` on it), or None where only a `saveCopy` snapshot
        would do. An api without `begin_export` plans as `plan_sync` does."""
        rs = self.replicas[name]
        if getattr(self.api, "begin_export", None) is None:
            return self.plan_sync(name, allow_snapshot=False, digest_now=digest_now)
        started = time.perf_counter()
        cur = self.seq()
        acked = rs.acked_seq
        if acked is None:
            if not self.file_base:
                return None
            return self._file_base_plan(name, cur, self.root_digest() if digest_now is None else digest_now, started,
                                        defer=True)
        forward = getattr(self, "_forward", None)
        memo = self._export_memo
        if (cur == acked or (forward is not None and acked == forward[0] and cur == forward[1])
                or self.api.tomb_floor(self.doc) > acked or (memo is not None and memo[0] == (acked, cur))):
            return self.plan_sync(name, allow_snapshot=False, digest_now=digest_now)
        try:
            job = self._begin_shared(acked, cur)
        except ApiResyncRequired:
            return None
        if job is None:
            return self.plan_sync(name, allow_snapshot=False, digest_now=digest_now)
        return PendingPlan(self, name, "delta", acked, cur, self.root_digest() if digest_now is None else digest_now,
                           started, job=job)

    def begin_settle(self, name: str, result: TaskResult, before: int, after: int, *, trust: bool = False):
        """BUG-3299: `settle_message` whose rewind export is written off the owner thread: the message (or None) when
        nothing has to be exported, else a PendingPlan of kind "settle" whose `finish` gives the message."""
        if before == result.base_seq or getattr(self.api, "begin_export", None) is None:
            return self.settle_message(name, result, before, after, trust=trust)
        cur = self.seq()
        try:
            job = self._begin_shared(result.base_seq, cur)
        except ApiResyncRequired:
            return None
        if job is None:
            return self.settle_message(name, result, before, after, trust=trust)
        return PendingPlan(self, name, "settle", result.base_seq, cur, self.root_digest(), time.perf_counter(),
                           job=job, after=after)

    def _begin_shared(self, from_seq: int, cur: int):
        """BUG-3299: one export job per (from_seq, current seq), shared like `_export_shared`'s result. None when the
        api cannot write off the owner thread. Raises ApiResyncRequired."""
        key = (from_seq, cur)
        job = self._exports.get(key)
        if job is None:
            job = self.api.begin_export(self.doc, from_seq)
            if job is not None:
                # jobs of an older revision stay with the plans that hold them; nothing new may share them
                self._exports = {k: v for k, v in self._exports.items() if k[1] == cur}
                self._exports[key] = job
        return job

    def _finish_pending(self, p: PendingPlan):
        payload = info = None
        if p.job is not None:
            try:
                got = p.job.result()
            except (ApiResyncRequired, RuntimeError) as exc:
                if self._exports.get(p.key) is p.job:
                    del self._exports[p.key]
                self._log(replica=p.name, kind="export-failed", detail=str(exc))
                return None
            if got is None:
                return None
            payload, info = got
            if self._exports.get(p.key) is p.job:
                del self._exports[p.key]
            self._export_memo = (p.key, payload, info)   # the next sync at this revision takes it (BUG-2266)
        if p.kind == "settle":
            return replace(ChangeSetMsg.make(p.from_seq, int(info.get("to", p.after)), info.get("nObjects", 0),
                                             info.get("nDeleted", 0), payload), rewind=True)
        try:
            msgs = list(p.head()) if p.head is not None else []
        except OSError:
            return None
        to, nbytes = (p.cur if p.kind == "delta" else 0), 0
        if payload is not None:
            to, nbytes = int(info.get("to", p.cur)), len(payload)
            msgs.append(ChangeSetMsg.make(p.from_seq, to, info.get("nObjects", 0), info.get("nDeleted", 0), payload))
        return SyncPlan(p.name, p.kind, to, p.from_seq if p.kind == "delta" else -1, msgs, p.digest_now,
                        bytes=nbytes, seconds=time.perf_counter() - p.started)

    def plan_from_snapshot_file(self, name: str, path: str, seq: int, sha256: str | None = None) -> "SyncPlan":
        """BUG-2256: the plan that sends `path`, a snapshot of the document at revision `seq` written beforehand in
        slices (`sliced_snapshot`), to replica `name`; the file is removed when the replica acknowledges it.
        BUG-2652: *sha256* is the file's `snapshot_digest`, read off the owner thread; without it the file is read
        here."""
        return SyncPlan(name, "snapshot", seq, -1,
                        [Snapshot(seq, path, sha256 or snapshot_digest(path), companions=self.companions)],
                        self.root_digest(), cleanup=path)

    def _export_shared(self, from_seq: int, cur: int):
        """`api.export(doc, from_seq)` once per (from_seq, current seq): replicas that stand at the same revision all
        need the same delta (BUG-2266: eight replicas paid eight exports of the same bytes on the owner thread)."""
        memo = getattr(self, "_export_memo", None)
        if memo is not None and memo[0] == (from_seq, cur):
            return memo[1], memo[2]
        payload, info = self.api.export(self.doc, from_seq)
        self._export_memo = ((from_seq, cur), payload, info)
        return payload, info

    def arm_file_base(self) -> None:
        """Switch the file basis on and remember the file as it is now; a later change disables it (guard)."""
        self.file_base = True
        path = self._base_file()
        try:
            st = os.stat(path)
            self._file_armed = (path, st.st_size, st.st_mtime_ns)
        except OSError:
            self._file_armed = ()
        # BUG-3299 (row 3): read the file's digest now, off the owner thread, for the first replica seeded from it
        self._drop_file_copy()
        self._drop_file_job()
        copy = self._copy_name(self._file_armed[0]) if self._file_armed else ""
        self._file_job = _FileDigest(self._file_armed, copy) if self._file_armed else None

    def _base_file(self) -> str:
        """The file the model was read from or last saved to, or "" when somebody else wrote it since: the delta
        would then be laid over another model (F-26-3)."""
        known = file_stamps.base(self.doc)
        if known is None:                # not followed: the file the document is named after
            return getattr(self.doc, "FileName", "") or ""
        path, was = known
        return path if was is not None and file_stamps.same(file_stamps.stamp(path), was) else ""

    def _copy_name(self, path: str) -> str:
        """A new name for a private copy of *path* in the snapshot folder (same extension: it is opened by type)."""
        ext = os.path.splitext(path)[1] or ".FCStd"
        return os.path.join(self.snapshot_dir, f"base-{uuid.uuid4().hex[:8]}{ext}")

    def _drop_file_job(self) -> None:
        """Stop the armed digest and remove its copy unless a replica plan adopted it."""
        job, self._file_job = self._file_job, None
        if job is not None and job.copy and self._file_copy[1:] != (job.copy,):
            job.stop(5.0)
            _remove_quietly(job.copy)

    def _drop_file_copy(self) -> None:
        if self._file_copy:
            _remove_quietly(self._file_copy[1])
        self._file_copy = ()

    def _file_snapshot(self, key: tuple) -> "Snapshot":
        """BUG-4548: the seq-0 `Snapshot` of the file at key: a private copy of it, which the worker reads instead of
        the user's file (made by the armed `_FileDigest`, or here when it did not finish). Raises OSError."""
        sha = self._file_digest(key)
        if self._file_copy[:1] != (key,):
            self._drop_file_copy()
            dest = self._copy_name(key[0])
            if copy_with_digest(key[0], dest) != sha:
                _remove_quietly(dest)
                raise OSError(f"{key[0]} changed while it was copied")
            self._file_copy = (key, dest)
        known = file_stamps.base(self.doc)
        if known is not None and not file_stamps.same(file_stamps.stamp(self._file_copy[1]), known[1]):
            # F-26-3: the copy the worker starts from is judged, so nobody can write the file after the look at it
            self._drop_file_copy()
            raise OSError(f"{key[0]} was written by another program or window")
        return Snapshot(0, self._file_copy[1], sha, companions=self.companions)

    def _file_digest(self, key: tuple) -> str:
        """The `snapshot_digest` of the file at key (path, size, mtime_ns): the one `arm_file_base` started reading
        (waited for only if it is still running), else read here. Raises OSError."""
        if self._file_sha[:1] != (key,):
            job, sha = self._file_job, None
            if job is not None and job.key == key:
                job.wait()
                sha = job.value
                if sha and job.copy and os.path.isfile(job.copy):
                    self._drop_file_copy()
                    self._file_copy = (key, job.copy)
                elif job.copy:
                    _remove_quietly(job.copy)
            self._file_sha = (key, sha or snapshot_digest(key[0]))
        return self._file_sha[1]

    def drop_blank(self, name: str) -> None:
        """BUG-2586: forget a replica seeded from an empty document, so the next plan seeds it from the file (a save
        must carry the document's own Uid)."""
        rs = self.replicas.get(name)
        if rs is not None and rs.blank:
            rs.acked_seq, rs.blank = None, False

    def _file_base_plan(self, name: str, cur: int, digest_now: str, started: float, defer: bool = False):
        """The document's file plus the delta from seq 0, or None when that is not safe (no file, tombstones past 0).

        A save in the session does not change ChangeSeq, and a delta overwrites every object it names, so a file
        that is newer than the open state still converges; a file changed by another program does not, and is no base.

        BUG-2586: a document that never had a file starts empty at seq 0, so with `blank_base` an empty document is its
        base (no `saveCopy` at all).

        `defer` (BUG-3299): a PendingPlan when the delta or the file's digest is still being written / read."""
        path = getattr(self.doc, "FileName", "") or ""
        read_from = file_stamps.base(self.doc)
        if not path and self.blank_base and not (read_from and read_from[0]):  # a sample was read and has no name
            return self._blank_base_plan(name, cur, digest_now, started, defer)
        if read_from is not None:
            path = self._base_file()        # F-26-3: also after a Save As over a file that was there already
        elif path and self._file_armed and not os.path.isfile(path):
            path = self._file_armed[0]      # BUG-1483 Save As: the name moved before its file exists; the armed one is the base
        try:
            if not path or not os.path.isfile(path) or self.api.tomb_floor(self.doc) > 0:
                return None
            stat = os.stat(path)
            key = (path, stat.st_size, stat.st_mtime_ns)
            if self._file_armed and key != self._file_armed:
                self._log(kind="file-base-changed", path=path)
                self.file_base = False      # the file is no longer the state the delta is relative to
                return None
            job = self._file_job
            waits = (job,) if (defer and self._file_sha[:1] != (key,) and job is not None and job.key == key
                               and not job.wait(0)) else ()
            return self._base_plan(name, cur, digest_now, started, lambda: [self._file_snapshot(key)],
                                   False, defer, waits)
        except (OSError, ApiResyncRequired):
            return None

    def _blank_base_plan(self, name: str, cur: int, digest_now: str, started: float, defer: bool = False):
        try:
            if self.api.tomb_floor(self.doc) > 0:
                return None
            uid = self.api.doc_uuid(self.doc)
            return self._base_plan(name, cur, digest_now, started, lambda: [Snapshot(0, "", "", blank_uid=uid)],
                                   True, defer)
        except ApiResyncRequired:
            return None

    def _base_plan(self, name, cur, digest_now, started, head, blank: bool, defer: bool, waits=()):
        """A replica seeded at seq 0 (`head()` gives the seeding messages) plus the delta from 0. `defer` (BUG-3299): a
        PendingPlan while that delta or the file's digest (`waits`) is still being written / read."""
        if defer and (cur > 0 or waits):
            job = self._begin_shared(0, cur) if cur > 0 else None
            if job is not None or cur == 0:
                return PendingPlan(self, name, "snapshot", 0, cur, digest_now, started, job=job, head=head,
                                   waits=waits, blank=blank)
        msgs: list = list(head())
        to, nbytes = 0, 0
        if cur > 0:
            payload, info = self.api.export(self.doc, 0)
            to = int(info.get("to", cur))
            nbytes = len(payload)
            msgs.append(ChangeSetMsg.make(0, to, info.get("nObjects", 0), info.get("nDeleted", 0), payload))
        self.replicas[name].blank = blank
        if blank:
            self._log(replica=name, kind="blank-base", to=to, bytes=nbytes)
        return SyncPlan(name, "snapshot", to, -1, msgs, digest_now, bytes=nbytes,
                        seconds=time.perf_counter() - started)

    def note_ack(self, name: str, plan: "SyncPlan", reply) -> bool:
        """Record the replica's answer to the last message of `plan`. False when it must be re-synced."""
        rs = self.replicas.get(name)
        if rs is None:
            return False
        if plan.cleanup:
            try:
                os.remove(plan.cleanup)
            except OSError:
                pass
        bad = self._check_ack(reply, plan.to_seq, plan.root_digest)
        if bad is not None:
            self._log(replica=name, kind="resync", reason=bad)
            rs.acked_seq = None
            return False
        rs.acked_seq, rs.root_digest = plan.to_seq, plan.root_digest
        return True

    def optimistic(self, name: str, plan: "SyncPlan") -> None:
        """The replica is assumed to apply `plan`; `note_ack` corrects the record if it does not."""
        self.replicas[name].acked_seq = plan.to_seq

    def close(self):
        self._drop_file_job()
        self._drop_file_copy()
        self.linked.close()
        if self._own_dir:
            try:
                os.rmdir(self._home)
            except OSError:
                pass
