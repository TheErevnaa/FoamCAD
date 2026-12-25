# SPDX-License-Identifier: LGPL-2.1-or-later
"""Durable autosave checkpoints: digested, retained, and safely restored.

FC11 requires autosave and recovery that survive a forced termination
("Recovery works after forced termination", closure plan Phase 6). The
sibling :mod:`foamcad.release.recovery` module answers the *release* question
-- classifying candidates found on disk and producing recovery evidence. This
module answers the *runtime* question: taking the checkpoints in the first
place, and handing one back without making the user's situation worse.

Four guarantees carry the weight here:

* **Integrity is checked, never assumed.** Every checkpoint records the
  SHA-256 of its payload and :meth:`RecoveryStore.verify` re-reads the file.
  A forced termination can truncate an autosave mid-write, and a truncated
  file that restores silently is worse than one that refuses.
* **Restore never overwrites.** Recovery runs exactly when the user can least
  afford a second loss, so writing over an existing file is refused outright
  rather than backed-up-and-replaced.
* **Payload names are untrusted input.** A record is metadata that has been
  on disk since it was written, so its ``file`` field is validated as a plain
  filename before it is ever joined to a path.
* **A corrupt neighbour is not total loss.** :meth:`RecoveryStore.scan`
  carries per-file errors instead of raising, so one unreadable metadata file
  cannot hide every other recoverable document.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path

from .model import atomic_json, digest_file, load_json
from .recovery import RecoveryError
from .recovery_validate import validate_payload


@dataclass(frozen=True)
class CheckpointRecord:
    """One autosave checkpoint: what was saved, when, and its digest."""

    document: str
    created_ns: int
    file: str
    sha256: str
    #: Payload size in bytes. Recorded rather than derived on demand so a
    #: checkpoint can be judged non-empty from its metadata alone -- a
    #: recovery listing should not have to stat every payload, and a
    #: zero-byte autosave is exactly the case worth spotting without one.
    size: int
    reason: str
    source_path: str
    source_mtime_ns: int
    #: BUG-3611/3970: the process that wrote it, ``"<pid>:<start>"`` (`process_token`). While that process
    #: runs the document is live in it, not crashed, so no other window offers it. Blank in older records.
    owner: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


def _process_start(pid: int):
    """The creation time of process `pid` (an opaque integer), or None when it does not run."""
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except PermissionError:
            return 0
        except OSError:
            return None
        return 0
    import ctypes  # noqa: PLC0415 - Windows only
    from ctypes import wintypes  # noqa: PLC0415

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    handle = kernel32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        code = wintypes.DWORD()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value != 259:  # STILL_ACTIVE
            return None
        times = [wintypes.FILETIME() for _ in range(4)]
        if not kernel32.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
            return 0
        return (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
    finally:
        kernel32.CloseHandle(handle)


def process_token(pid=None) -> str:
    """``"<pid>:<start>"`` for a running process (this one by default): a reused pid gets another token."""
    pid = os.getpid() if pid is None else int(pid)
    try:
        start = _process_start(pid)
    except Exception:  # noqa: BLE001 - no process API: the pid alone
        start = 0
    return "%d:%d" % (pid, start or 0)


def owner_alive(token: str) -> bool:
    """Whether the process named by a record's `owner` token still runs (the same process, not a reused pid)."""
    try:
        pid, start = (int(part) for part in str(token).split(":", 1))
    except ValueError:
        return False
    try:
        now = _process_start(pid)
    except Exception:  # noqa: BLE001 - unknown: offer the checkpoint, as before owners were recorded
        return False
    return now is not None and (start == 0 or now == 0 or now == start)


@dataclass(frozen=True)
class CheckpointCatalog:
    """A scan result: the records that parsed, and the ones that did not."""

    records: tuple[CheckpointRecord, ...]
    errors: tuple[str, ...]


def _norm_path(path) -> str:
    """BUG-2667: one spelling per file (case, separators, 8.3 short names and links resolved)."""
    return os.path.normcase(os.path.realpath(os.path.abspath(str(path))))


def _safe_component(name: str) -> str:
    """A filesystem-safe directory name for a document label."""
    cleaned = "".join(c if (c.isalnum() or c in " ._-") else "_" for c in name)
    return cleaned.strip(" .") or "document"


#: A label longer than this gets a cut folder name: Windows takes no path of more than 259 characters.
_LONG_LABEL = 100


def _payload_name(created_ns: int, document) -> str:
    """``<created_ns>-<document>.foamcad``. The document's Uid is in the name, not in the record: 1.1.6 takes a record
    with a field it does not know for a damaged one, and deletes its payload."""
    uid = "".join(c for c in str(getattr(document, "Uid", "") or "") if c.isalnum())[:12]
    return f"{created_ns}-{uid}.foamcad" if uid else f"{created_ns}.foamcad"


def document_key(record: CheckpointRecord) -> tuple:
    """F-1-1/F-1-2: the document a checkpoint is of. Every first unsaved model has the label Design_00, so the label
    and the source say nothing: the session, the document's Uid and its file do (1.1.6 wrote no Uid: the label)."""
    uid = Path(record.file).stem.partition("-")[2]
    return record.owner, uid or "label:" + record.document, record.source_path


@dataclass
class PendingCheckpoint:
    """A checkpoint payload written by the owner thread, not yet recorded.

    Everything that needs the live document happens in
    :meth:`RecoveryStore.begin_checkpoint`; :meth:`RecoveryStore.finish_checkpoint`
    needs only files and can run on a worker thread.
    """

    document: object
    label: str
    created_ns: int
    filename: str
    payload: Path
    reason: str
    source_path: str
    source_mtime_ns: int
    retire_generation: int
    #: Identities of the checkpoints the payload's own save signal asked to
    #: retire; applied only once this checkpoint's record is durable.
    superseded: tuple = ()
    #: ``{"objects", "digest"}`` taken when a sliced save began; when present the payload
    #: is validated against it before any record names it.
    manifest: dict | None = None


class RecoveryStore:
    """Autosave checkpoints for one recovery root."""

    def __init__(self, root, *, keep: int = 5, clock_ns=None, owner=None, alive=None) -> None:
        if keep < 1:
            raise RecoveryError("keep must retain at least one checkpoint")
        self.root = Path(root)
        # BUG-3611/3970: recovery is scoped to the owner process; see CheckpointRecord.owner.
        self.owner = process_token() if owner is None else str(owner)
        self._alive = owner_alive if alive is None else alive
        self.keep = keep
        self._clock_ns = clock_ns or time.time_ns
        self._system_clock = clock_ns is None
        self._last_created_ns = 0
        # Runtime ownership is intentionally not reconstructed from labels or
        # paths. Only checkpoints created for this exact live document may be
        # retired when its save later succeeds.
        self._owned = {}
        self._bound_sources = {}
        # ``_lock`` guards the two dicts above and the retirement counters; it
        # is never held across file I/O. ``_marker_lock`` serialises the
        # read-modify-write of ``.retired`` markers.
        self._lock = threading.RLock()
        self._marker_lock = threading.Lock()
        self._retire_generation = {}
        self._copying = None  # document key while begin_checkpoint saves
        self._copying_path = ""  # BUG-2667: that copy's payload (normalized); set and cleared with _copying
        self._carried = {}
        self._executor = None
        self._futures = {}
        # BUG-4082: start-up associations (associate_source_async), apart from the checkpoint writer above.
        self._association_executor = None
        self._associations = {}
        # PLAN-027 X-H1 (proposed row): scan() reads every checkpoint's metadata, and a document open ran it on
        # the GUI thread over the whole store (994 files) each time; parsed metadata is kept per file, keyed by
        # (mtime_ns, size).
        self._metadata_cache = {}
        self._scan_lock = threading.Lock()

    # ------------------------------------------------------------- layout

    def _created_ns(self, document) -> int:
        """The creation stamp of a checkpoint about to be taken.

        BUG-2168: with the system clock, a checkpoint taken now cannot predate a write that already happened,
        yet the clock (precise) and the file system's modification time (coarser, set by the kernel) differ by
        up to a tick, and ``pending`` drops a checkpoint whose stamp is not after its source's mtime. A
        checkpoint taken within a tick of the save was then dropped: nothing was offered after the crash. An
        injected clock (tests) is taken as given.
        """
        now = int(self._clock_ns())
        if self._system_clock:
            source = str(getattr(document, "FileName", "") or "")
            if source:
                try:
                    now = max(now, Path(source).stat().st_mtime_ns + 1)
                except OSError:
                    pass
            with self._lock:  # the stamp names the payload file: two checkpoints never share one
                now = max(now, self._last_created_ns + 1)
                self._last_created_ns = now
        return now

    def _directory(self, document: str) -> Path:
        name = _safe_component(document)
        directory = self.root / name
        if len(name) > _LONG_LABEL and not directory.is_dir():
            digest = hashlib.sha256(name.encode("utf-8", "surrogatepass")).hexdigest()[:12]
            return self.root / f"{name[:_LONG_LABEL].strip(' .')}-{digest}"
        return directory

    def _metadata_path(self, record: CheckpointRecord) -> Path:
        return self._directory(record.document) / f"{record.created_ns}.json"

    def _retirement_path(self, document: str) -> Path:
        # Deliberately has no .json suffix: checkpoint discovery treats every
        # *.json file as CheckpointRecord metadata.
        return self._directory(document) / ".retired"

    @staticmethod
    def _record_identity(record: CheckpointRecord) -> str:
        """Stable identity for retirement without changing old metadata."""
        return f"{record.document}:{record.created_ns}:{record.file}:{record.sha256}"

    @staticmethod
    def _document_key(document):
        name = str(getattr(document, "Name", "") or "")
        return ("name", name) if name else ("object", id(document))

    @staticmethod
    def _document_label(document) -> str:
        label = getattr(document, "Label", None) or getattr(document, "Name", None)
        return str(label or "document")

    # --------------------------------------------------------- checkpoint

    def checkpoint(self, document, *, reason: str = "") -> CheckpointRecord:
        """Save a copy of ``document`` and record its digest (all on this thread)."""
        return self.finish_checkpoint(self.begin_checkpoint(document, reason=reason))

    def begin_checkpoint(self, document, *, reason: str = "") -> PendingCheckpoint:
        """The part that must run on the thread that owns ``document``.

        ``saveCopy`` serializes the live document, so it cannot move; the
        digest, metadata, ownership and retention work in
        :meth:`finish_checkpoint` can. FoamCAD writes the payload under a
        temporary name and renames it into place, and the record that makes
        it recoverable is written (atomically) only by ``finish_checkpoint``,
        so a crash before then leaves the previous checkpoints untouched.
        """
        from ..facade.dispatch import refuse_if_restoring

        # BUG-086: a recovery copy of a half-read model would restore as damage.
        refuse_if_restoring(document, "recovery checkpoint")
        label = self._document_label(document)
        created_ns = self._created_ns(document)
        directory = self._directory(label)
        directory.mkdir(parents=True, exist_ok=True)

        filename = _payload_name(created_ns, document)
        payload = directory / filename
        key = self._document_key(document)
        # The save emits FinishSave, and the history observer answers with
        # retire(): this document's earlier checkpoints stop being offered.
        # Hold that back until the new record is durable, so a failure in
        # between never leaves the document with nothing to recover.
        self._copying, self._copying_path = key, _norm_path(payload)
        try:
            document.saveCopy(str(payload))
        except BaseException:
            # Disk full or a killed save: no record will name this payload, so
            # nothing would ever clean it up (CR-02).
            for leftover in (payload, *directory.glob(filename + ".*")):
                try:
                    leftover.unlink()
                except OSError:
                    pass
            raise
        finally:
            self._copying, self._copying_path = None, ""
        superseded = self._carried.pop(key, ())

        source = str(getattr(document, "FileName", "") or "")
        source_mtime_ns = 0
        if source:
            try:
                source_mtime_ns = Path(source).stat().st_mtime_ns
            except OSError:
                source_mtime_ns = 0
        with self._lock:
            generation = self._retire_generation.get(key, 0)
        return PendingCheckpoint(
            document, label, created_ns, filename, payload, reason,
            source, source_mtime_ns, generation, superseded,
        )

    def finish_checkpoint(self, pending: PendingCheckpoint) -> CheckpointRecord:
        """Digest, record and retain a payload written by ``begin_checkpoint``."""
        payload = pending.payload
        if not payload.is_file():
            raise RecoveryError(f"checkpoint payload was not written: {payload}")
        if pending.manifest is not None:
            try:
                validate_payload(payload, pending.manifest)
            except BaseException:
                # Never promoted: no record names it, the previous checkpoint stays current.
                try:
                    payload.unlink()
                except OSError:
                    pass
                raise
        record = CheckpointRecord(
            document=pending.label,
            created_ns=pending.created_ns,
            file=pending.filename,
            sha256=digest_file(payload),
            size=payload.stat().st_size,
            reason=pending.reason,
            source_path=pending.source_path,
            source_mtime_ns=pending.source_mtime_ns,
            owner=self.owner,
        )
        try:
            atomic_json(self._metadata_path(record), record.to_dict())
        except BaseException:
            # No record will ever name this payload, so nothing would clean it up.
            try:
                payload.unlink()
            except OSError:
                pass
            raise
        # The record is durable. Only now may the checkpoints it supersedes
        # (and, when a real save raced the worker, itself) stop being offered.
        key = self._document_key(pending.document)
        identity = self._record_identity(record)
        with self._lock:
            owner = self._owned.get(key)
            if owner is None or owner[0] is not pending.document:
                owner = (pending.document, {})
                self._owned[key] = owner
            retired = {i: owner[1].pop(i) for i in pending.superseded if i in owner[1]}
            owner[1][identity] = record
            if self._retire_generation.get(key, 0) != pending.retire_generation:
                retired[identity] = owner[1].pop(identity)
        if retired:
            self._write_retirement(
                retired.values(), reason="saved",
                saved_path=str(getattr(pending.document, "FileName", "") or ""))
        self._enforce_retention(pending.label)
        return record

    # ---------------------------------------------------- background work

    def checkpoint_async(self, document, *, reason: str = "", on_done=None) -> bool:
        """``begin_checkpoint`` here, ``finish_checkpoint`` on a worker thread.

        Returns False without saving when this document's previous checkpoint
        is still being written, so checkpoints never overlap or pile up behind
        a slow disk. ``on_done(record, error)`` runs on the worker thread.
        """
        key = self._document_key(document)
        with self._lock:
            running = self._futures.get(key)
            if running is not None and not running.done():
                return False
        pending = self.begin_checkpoint(document, reason=reason)

        def work():
            try:
                record, error = self.finish_checkpoint(pending), None
            except Exception as exc:  # noqa: BLE001 - reported, never raised into the pool
                record, error = None, exc
            if on_done is not None:
                try:
                    on_done(record, error)
                except Exception:  # noqa: BLE001 - a bad callback cannot stop the worker
                    pass
            return record

        self._submit(key, work)
        return True

    def _submit(self, key, work) -> None:
        with self._lock:
            if self._executor is None:
                self._executor = ThreadPoolExecutor(
                    max_workers=1, thread_name_prefix="foamcad-recovery")
            self._futures[key] = self._executor.submit(work)

    def worker_busy(self, document) -> bool:
        """True while this document's previous checkpoint is still being finished."""
        with self._lock:
            running = self._futures.get(self._document_key(document))
            return running is not None and not running.done()

    def begin_sliced(self, document, *, reason: str = "", skip_thumbnail: bool = True,
                     on_done=None) -> "SlicedCheckpoint":
        """Start a sliced save-copy (``Document.beginSaveCopy``) of ``document``.

        Returns at once; the caller drives :meth:`SlicedCheckpoint.step` from its event
        loop. When the last slice completes the payload is validated and recorded on the
        worker thread exactly like :meth:`checkpoint_async` (``on_done(record, error)``).
        """
        from ..facade.dispatch import refuse_if_restoring

        refuse_if_restoring(document, "recovery checkpoint")
        label = self._document_label(document)
        created_ns = self._created_ns(document)
        directory = self._directory(label)
        directory.mkdir(parents=True, exist_ok=True)
        filename = _payload_name(created_ns, document)
        payload = directory / filename
        key = self._document_key(document)
        self._copying, self._copying_path = key, _norm_path(payload)  # begin runs StartSave observers
        try:
            manifest = document.beginSaveCopy(str(payload), skip_thumbnail)
        except BaseException:
            self._discard_payload(payload, directory, filename)
            raise
        finally:
            self._copying, self._copying_path = None, ""
        return SlicedCheckpoint(self, document, key, label, created_ns, filename, payload,
                                reason, manifest, on_done)

    def begin_external(self, document, *, reason: str = "", on_done=None) -> "ExternalCheckpoint":
        """Name a checkpoint payload that a worker replica will write; see :class:`ExternalCheckpoint`."""
        from ..facade.dispatch import refuse_if_restoring

        refuse_if_restoring(document, "recovery checkpoint")
        label = self._document_label(document)
        created_ns = self._created_ns(document)
        directory = self._directory(label)
        directory.mkdir(parents=True, exist_ok=True)
        filename = _payload_name(created_ns, document)
        return ExternalCheckpoint(self, document, self._document_key(document), label, created_ns, filename,
                                  directory / filename, reason, on_done)

    @staticmethod
    def _discard_payload(payload, directory, filename) -> None:
        for leftover in (payload, *directory.glob(filename + ".*")):
            try:
                leftover.unlink()
            except OSError:
                pass

    def flush(self, timeout=None) -> bool:
        """Wait for background checkpoints; True when none is still running."""
        with self._lock:
            futures = [f for f in self._futures.values() if not f.done()]
            futures += [f for _, f in self._associations.values() if not f.done()]
        end = None if timeout is None else time.monotonic() + timeout
        for future in futures:
            try:
                future.result(None if end is None else max(0.0, end - time.monotonic()))
            except Exception:  # noqa: BLE001 - a failure was already given to on_done
                pass
        with self._lock:
            return all(f.done() for f in self._futures.values())                 and all(f.done() for _, f in self._associations.values())

    #: A payload no record names is a killed or failed autosave. A worker may
    #: still be about to record a recent one, so only old ones are swept.
    _ORPHAN_AGE_S = 3600

    def _in_other_window(self, record) -> bool:
        """BUG-4936: whether another FoamCAD that still runs wrote it: not this window's to clean or to retire."""
        return record.owner not in ("", self.owner) and self._alive(record.owner)

    def _enforce_retention(self, document: str) -> None:
        """Keep the ``keep`` newest checkpoints of each document of one label.

        The directory is named by label, and two documents that share one, open together or in a session that crashed
        (F-1-1), must not evict each other's work, nor may two windows (BUG-4936): each cleans its own and those of
        windows that have ended. Checkpoints that are no longer offered (retired, or older than the file) share one
        budget per source file.
        """
        seen = {}
        retired = self._retired_identities(self._directory(document))
        for record in self.list(document):  # newest first
            if self._in_other_window(record):
                continue
            offered = self._record_identity(record) not in retired and self._newer_than_source(record)
            key = document_key(record) if offered else record.source_path
            seen[key] = seen.get(key, 0) + 1
            if seen[key] <= self.keep:
                continue
            directory = self._directory(record.document)
            for path in (directory / record.file, self._metadata_path(record)):
                try:
                    path.unlink()
                except OSError:
                    pass  # retention is best-effort; never fail a save over it
        self._sweep_orphans(document)

    def _sweep_orphans(self, document: str) -> None:
        directory = self._directory(document)
        named = {".retired"}
        for record in self.list(document):
            named.update((record.file, self._metadata_path(record).name))
        cutoff = time.time() - self._ORPHAN_AGE_S
        try:
            entries = list(directory.iterdir())
        except OSError:
            return
        for path in entries:
            if path.name in named or path.suffix == ".json":
                continue  # an unreadable .json is reported by scan(), not deleted
            if path.suffix == ".foamcad" and (directory / (path.stem.partition("-")[0] + ".json")).exists():
                continue  # nor is the payload it names: a newer version may have written both
            try:
                if path.is_file() and path.stat().st_mtime < cutoff:
                    path.unlink()
            except OSError:
                pass

    # --------------------------------------------------------------- read

    def list(self, document: str) -> tuple:
        """Checkpoints for one document, newest first."""
        directory = self._directory(document)
        if not directory.is_dir():
            return ()
        found = []
        for metadata in directory.glob("*.json"):
            try:
                found.append(CheckpointRecord(**load_json(metadata)))
            except Exception:
                continue  # reported by scan(), which is the auditing entry point
        return tuple(sorted(found, key=lambda r: r.created_ns, reverse=True))

    def scan(self) -> CheckpointCatalog:
        """Every readable checkpoint, plus a note for each that is not.

        BUG-4082: scans take turns, so the start-up association and the recovery dialog's scan (both on workers)
        parse a cold store once between them; the second is answered from the per-file cache."""
        with self._scan_lock:
            return self._scan()

    def _scan(self) -> CheckpointCatalog:
        if not self.root.is_dir():
            return CheckpointCatalog((), ())
        records = []
        errors = []
        seen = {}
        for metadata in sorted(self.root.glob("*/*.json")):
            try:
                stat = metadata.stat()
                stamp = (stat.st_mtime_ns, stat.st_size)
                cached = self._metadata_cache.get(metadata)
                record = (cached[1] if cached is not None and cached[0] == stamp
                          else CheckpointRecord(**load_json(metadata)))
                seen[metadata] = (stamp, record)
                records.append(record)
            except Exception as exc:
                errors.append(f"{metadata}: {exc}")
        self._metadata_cache = seen  # files gone since the last scan drop out
        records.sort(key=lambda r: r.created_ns, reverse=True)
        return CheckpointCatalog(tuple(records), tuple(errors))

    def copy_in_flight(self, document, filename) -> bool:
        """BUG-2667: True when ``filename`` is the payload of this store's checkpoint copy of ``document`` that is
        being written right now (``begin_checkpoint``, ``begin_sliced`` or a sliced ``step``). Its Start/FinishSave
        are not a user save. Both the document token and the exact payload path must match, so a user save that
        runs while a checkpoint is open is still a save."""
        if not filename or self._copying is None:
            return False
        try:
            return (self._copying == self._document_key(document)
                    and self._copying_path == _norm_path(filename))
        except (TypeError, ValueError, OSError):
            return False

    def retire(self, document, *, reason: str = "saved", saved_path: str = "") -> int:
        """Durably stop offering this document's existing checkpoints.

        Payloads and their metadata are retained.  The exact checkpoint
        identities are recorded separately, so a checkpoint created after a
        successful save is still recoverable even when it uses the same
        document label.  Callers must invoke this only after a save succeeds,
        or after an explicit discard has been observed.
        """
        key = self._document_key(document)
        with self._lock:
            self._retire_generation[key] = self._retire_generation.get(key, 0) + 1
            owner = self._owned.get(key)
            if owner is None or owner[0] is not document:
                return 0
            owned = dict(owner[1])
            if self._copying == key:
                # The signal of begin_checkpoint's own saveCopy, not a user save.
                self._carried[key] = tuple(owned)
                return 0
        count = self._write_retirement(
            owned.values(), reason=reason,
            saved_path=str(saved_path or getattr(document, "FileName", "") or ""))
        # Forgotten only after the marker is durable: a failed write leaves
        # ownership in place for the next save to retry.
        with self._lock:
            if self._owned.get(key, (None,))[0] is document:
                self._owned.pop(key, None)
            self._bound_sources.pop(key, None)
        return count

    def mark_recovered(self, record: CheckpointRecord, restored_path: str = "") -> int:
        """Stop offering a restored checkpoint and its older siblings.

        Siblings are the earlier checkpoints of the same document (`document_key`), so
        recovering one document never hides another document's work, nor that of a window still running.
        """
        older = [r for r in self.scan().records
                 if document_key(r) == document_key(record)
                 and r.created_ns <= record.created_ns and not self._in_other_window(r)]
        return self._write_retirement(older or [record], reason="recovered", saved_path=str(restored_path))

    def _write_retirement(self, records, *, reason, saved_path) -> int:
        groups = {}
        count = 0
        for record in records:
            groups.setdefault(record.document, {})[self._record_identity(record)] = record
            count += 1
        for label, group in groups.items():
            path = self._retirement_path(label)
            with self._marker_lock:
                retired = set(group)
                if path.is_file():
                    try:
                        previous = load_json(path)
                        retired.update(str(item) for item in previous.get("records", ()))
                    except Exception:
                        pass  # replacing a bad marker cannot damage its payloads
                atomic_json(path, {
                    "reason": str(reason),
                    "records": sorted(retired),
                    "saved_path": str(saved_path),
                    "schema_version": 1,
                })
        return count

    @staticmethod
    def _canonical_path(path) -> str:
        try:
            return os.path.normcase(str(Path(path).resolve()))
        except OSError:
            return os.path.normcase(str(Path(path).absolute()))

    def associate_source(self, document, source_path=None) -> int:
        """Adopt prior-session checkpoints proven equal to a source snapshot.

        A matching label or path alone is insufficient: an autosave at that
        path may contain newer work absent from the reopened file. Association
        therefore requires the recorded source path to match and the verified
        checkpoint payload to have exactly the source file's digest.
        """
        plan = self._association_plan(document, source_path)
        if plan is None:
            return 0
        return self._adopt(plan, self._associated_records(plan))

    def associate_source_async(self, document, source_path=None, on_done=None) -> bool:
        """BUG-4082: ``associate_source`` with its scan, hashing and payload checks on a worker thread.

        At start-up the GUI associated each reopened document on its own thread: a scan of the whole store (994
        metadata files, 1.3 GB, hang-41620) plus a digest of the source and of each matching payload. Only the
        document's key and the source's identity are read here; the worker finds and verifies the matches and
        adopts them under the store's lock. A save (``retire``) that lands while it runs is honoured: the matches
        it would have retired are retired then. Returns False when there is nothing to do or this document's
        association for the same source is already running. ``on_done(count, error)`` runs on the worker.
        """
        plan = self._association_plan(document, source_path)
        if plan is None:
            return False
        key = plan[1]
        with self._lock:
            running = self._associations.get(key)
            if running is not None and not running[1].done() and running[0] == plan[3]:
                return False

        def work():
            try:
                count, error = self._adopt(plan, self._associated_records(plan)), None
            except Exception as exc:  # noqa: BLE001 - reported, never raised into the pool
                count, error = 0, exc
            if on_done is not None:
                try:
                    on_done(count, error)
                except Exception:  # noqa: BLE001 - a bad callback cannot stop the worker
                    pass
            return count

        with self._lock:
            if self._association_executor is None:
                self._association_executor = ThreadPoolExecutor(
                    max_workers=1, thread_name_prefix="foamcad-recovery-associate")
            self._associations[key] = (plan[3], self._association_executor.submit(work))
        return True

    def _association_plan(self, document, source_path):
        """(document, key, source path, source identity, retire generation), read on the calling thread; or
        None when the document has no source file or is already bound to this exact source."""
        source = Path(source_path or getattr(document, "FileName", "") or "")
        if not str(source) or not source.is_file():
            return None
        try:
            stat = source.stat()
            source_identity = (
                self._canonical_path(source), stat.st_mtime_ns, stat.st_size,
            )
        except OSError:
            return None
        key = self._document_key(document)
        with self._lock:
            bound = self._bound_sources.get(key)
            if bound is not None and bound[0] is document and bound[1] == source_identity:
                return None
            generation = self._retire_generation.get(key, 0)
        return document, key, source, source_identity, generation

    def _associated_records(self, plan):
        """The verified checkpoints equal to the plan's source (file I/O only; any thread), or None."""
        source, source_identity = plan[2], plan[3]
        matches = {}
        source_digest = None  # PLAN-027 X-H1: the whole file is hashed only when a checkpoint names its path
        for record in self.scan().records:
            if not record.source_path:
                continue
            if self._canonical_path(record.source_path) != source_identity[0]:
                continue
            if source_digest is None:
                try:
                    source_digest = digest_file(source)
                except OSError:
                    return None
            if record.sha256 != source_digest:
                continue
            try:
                self.verify(record)
            except RecoveryError:
                continue
            matches[self._record_identity(record)] = record
        return matches

    def _adopt(self, plan, matches) -> int:
        if matches is None:
            return 0
        document, key, _source, source_identity, generation = plan
        with self._lock:
            saved_since = self._retire_generation.get(key, 0) != generation
            if not saved_since:
                if matches:
                    owner = self._owned.get(key)
                    if owner is None or owner[0] is not document:
                        owner = (document, {})
                        self._owned[key] = owner
                    owner[1].update(matches)
                self._bound_sources[key] = (document, source_identity)
        if saved_since and matches:  # BUG-4082: the save ran while the worker looked; retire as it would have
            self._write_retirement(matches.values(), reason="saved",
                                   saved_path=str(getattr(document, "FileName", "") or ""))
        return len(matches)

    def retire_closed(self, document) -> int:
        """BUG-4132: `document` was closed in this live process, so the checkpoints this process wrote for it are
        no longer offered. A close is answered first: the window's save prompt, a script's own call, or
        ``document_close`` with ``save`` or ``discard_unsaved``. A crash or a hang restart never closes the document,
        so its checkpoints stay. Checkpoints adopted from an earlier session (``associate_source``) also stay,
        because nobody has been offered them yet. A checkpoint still in flight is retired when it lands."""
        key = self._document_key(document)
        with self._lock:
            self._retire_generation[key] = self._retire_generation.get(key, 0) + 1
            owner = self._owned.get(key)
            mine = [] if owner is None or owner[0] is not document else [
                record for record in owner[1].values() if record.owner == self.owner]
        count = self._write_retirement(mine, reason="closed", saved_path="") if mine else 0
        self.forget(document)
        return count

    def forget(self, document) -> None:
        """Release runtime ownership without retiring recovery candidates."""
        key = self._document_key(document)
        with self._lock:
            owner = self._owned.get(key)
            if owner is not None and owner[0] is document:
                self._owned.pop(key, None)
            bound = self._bound_sources.get(key)
            if bound is not None and bound[0] is document:
                self._bound_sources.pop(key, None)

    @staticmethod
    def _newer_than_source(record) -> bool:
        """Whether *record* was taken after its source file was last written."""
        source_mtime_ns = record.source_mtime_ns
        if record.source_path:
            try:
                source_mtime_ns = max(source_mtime_ns, Path(record.source_path).stat().st_mtime_ns)
            except OSError:
                pass  # A missing source makes recovery more useful.
        return record.created_ns > source_mtime_ns

    def _retired_identities(self, directory=None) -> set[str]:
        """The retired checkpoints of the store, or of one label's *directory*."""
        retired = set()
        if not self.root.is_dir():
            return retired
        for path in self.root.glob("*/.retired") if directory is None else (directory / ".retired",):
            try:
                payload = load_json(path)
                retired.update(str(item) for item in payload.get("records", ()))
            except Exception:
                # A damaged marker must not hide a potentially useful payload.
                continue
        return retired

    def pending(self, *, after_ns=None) -> CheckpointCatalog:
        """Checkpoints holding work the saved document does not.

        A checkpoint is only worth offering if it was taken after the source
        file was last written. ``after_ns`` additionally drops anything at or
        before a watermark, so a session that has already offered its
        recovery does not offer it again while a newer checkpoint is still
        discovered.
        """
        catalog = self.scan()
        retired = self._retired_identities()
        keep = []
        live = {}
        for record in catalog.records:
            if self._record_identity(record) in retired:
                continue
            if record.owner and record.owner != self.owner:  # BUG-3611/3970: live in another window, not crashed
                if record.owner not in live:
                    live[record.owner] = self._alive(record.owner)
                if live[record.owner]:
                    continue
            if not self._newer_than_source(record):
                continue
            if after_ns is not None and record.created_ns <= after_ns:
                continue
            keep.append(record)
        return CheckpointCatalog(tuple(keep), catalog.errors)

    # ------------------------------------------------------------- verify

    def verify(self, record: CheckpointRecord) -> Path:
        """Confirm the payload is present, safely named, and digest-matched."""
        name = record.file
        if name in ("", ".", "..") or name != Path(name).name or os.path.isabs(name):
            raise RecoveryError(f"unsafe checkpoint payload name: {name!r}")
        payload = self._directory(record.document) / name
        if not payload.is_file():
            raise RecoveryError(f"checkpoint payload is missing: {payload}")
        if digest_file(payload) != record.sha256:
            raise RecoveryError(
                f"checkpoint integrity check failed for {payload}: the payload "
                "does not match its recorded digest"
            )
        return payload

    # ------------------------------------------------------------ restore

    def restore(self, record: CheckpointRecord, destination) -> Path:
        """Copy a verified checkpoint to ``destination``, never overwriting."""
        target = Path(destination)
        if target.exists():
            raise RecoveryError(
                f"refusing to overwrite an existing file during recovery: {target}"
            )
        payload = self.verify(record)
        target.parent.mkdir(parents=True, exist_ok=True)
        # Beside the target and renamed into place: a failed copy (disk full)
        # must not leave a partial file that this method then refuses to replace.
        partial = target.with_name(f"{target.name}.{os.getpid()}.partial")
        from ..cad.pack_and_go import copy_for_folder  # noqa: PLC0415

        try:
            # F-22-15: the payload has its links as the document had them, relative to the folder of its file
            if not record.source_path or not copy_for_folder(payload, partial, record.source_path, target):
                shutil.copy2(payload, partial)
            os.replace(partial, target)
        except BaseException:
            try:
                partial.unlink()
            except OSError:
                pass
            raise
        return target


class SlicedCheckpoint:
    """One in-flight sliced checkpoint; the owner thread calls :meth:`step` until done."""

    def __init__(self, store, document, key, label, created_ns, filename, payload, reason,
                 manifest, on_done) -> None:
        self.store = store
        self.document = document
        self.key = key
        self.label = label
        self.created_ns = created_ns
        self.filename = filename
        self.payload = payload
        self.reason = reason
        self.manifest = dict(manifest)
        self.on_done = on_done
        self.state = "running"
        self.abort_reason = ""
        self.slice_ms: list[float] = []

    def step(self, budget_ms: float) -> str:
        """Run one slice; returns ``running``, ``done`` or ``aborted``. Raises on a write error."""
        store = self.store
        started = time.perf_counter()
        # the final slice emits this document's FinishSave
        store._copying, store._copying_path = self.key, _norm_path(self.payload)
        try:
            state = self.document.stepSaveCopy(budget_ms)
        except BaseException:
            self.state = "failed"
            store._discard_payload(self.payload, self.payload.parent, self.filename)
            raise
        finally:
            store._copying, store._copying_path = None, ""
            self.slice_ms.append((time.perf_counter() - started) * 1000.0)
        if state == "running":
            return state
        if state == "aborted":
            self.state = "aborted"
            self.abort_reason = self.document.saveCopyAbortReason()
            store._carried.pop(self.key, None)
            store._discard_payload(self.payload, self.payload.parent, self.filename)
            return "aborted"
        if state != "done":  # "idle": the session vanished (document closed?)
            self.state = "aborted"
            self.abort_reason = "the save session was closed"
            store._discard_payload(self.payload, self.payload.parent, self.filename)
            return "aborted"
        self.state = "done"
        self._finish()
        return "done"

    def abort(self, reason: str = "") -> None:
        if self.state == "running":
            self.document.abortSaveCopy(reason)
            self.state = "aborted"
            self.abort_reason = reason or "aborted by caller"
            self.store._discard_payload(self.payload, self.payload.parent, self.filename)

    def _finish(self) -> None:
        store = self.store
        superseded = store._carried.pop(self.key, ())
        source = str(getattr(self.document, "FileName", "") or "")
        source_mtime_ns = 0
        if source:
            try:
                source_mtime_ns = Path(source).stat().st_mtime_ns
            except OSError:
                source_mtime_ns = 0
        with store._lock:
            generation = store._retire_generation.get(self.key, 0)
        pending = PendingCheckpoint(
            self.document, self.label, self.created_ns, self.filename, self.payload, self.reason,
            source, source_mtime_ns, generation, superseded, self.manifest,
        )

        def work():
            try:
                record, error = store.finish_checkpoint(pending), None
            except Exception as exc:  # noqa: BLE001 - reported, never raised into the pool
                record, error = None, exc
            if self.on_done is not None:
                try:
                    self.on_done(record, error)
                except Exception:  # noqa: BLE001 - a bad callback cannot stop the worker
                    pass
            return record

        store._submit(self.key, work)


class ExternalCheckpoint:
    """A checkpoint whose payload a worker replica writes (PLAN-019 P6-SAVE, design 2.3).

    ``RecoveryStore.begin_external`` allocates the record's name; the caller writes the archive at
    :attr:`payload` (a worker at the document's revision, plus the GUI sidecar) and then calls
    :meth:`complete`, which records it exactly as ``SlicedCheckpoint`` does. :meth:`abandon` discards it.
    """

    def __init__(self, store, document, key, label, created_ns, filename, payload, reason, on_done) -> None:
        self.store = store
        self.document = document
        self.key = key
        self.label = label
        self.created_ns = created_ns
        self.filename = filename
        self.payload = payload
        self.reason = reason
        self.on_done = on_done
        self.state = "open"

    def complete(self) -> None:
        if self.state != "open":
            return
        self.state = "done"
        store = self.store
        superseded = store._carried.pop(self.key, ())
        source = str(getattr(self.document, "FileName", "") or "")
        source_mtime_ns = 0
        if source:
            try:
                source_mtime_ns = Path(source).stat().st_mtime_ns
            except OSError:
                source_mtime_ns = 0
        with store._lock:
            generation = store._retire_generation.get(self.key, 0)
        pending = PendingCheckpoint(
            self.document, self.label, self.created_ns, self.filename, self.payload, self.reason,
            source, source_mtime_ns, generation, superseded,
        )

        def work():
            try:
                record, error = store.finish_checkpoint(pending), None
            except Exception as exc:  # noqa: BLE001 - reported, never raised into the pool
                record, error = None, exc
            if self.on_done is not None:
                try:
                    self.on_done(record, error)
                except Exception:  # noqa: BLE001 - a bad callback cannot stop the worker
                    pass
            return record

        store._submit(self.key, work)

    def abandon(self) -> None:
        if self.state == "open":
            self.state = "abandoned"
            self.store._discard_payload(self.payload, self.payload.parent, self.filename)

