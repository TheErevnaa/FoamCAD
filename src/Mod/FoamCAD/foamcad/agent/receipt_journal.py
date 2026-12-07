# SPDX-License-Identifier: LGPL-2.1-or-later
"""Crash-safe receipt journal for session idempotency records."""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any

#: BUG-212: a journal keeps only the newest MAX_RECEIPTS committed receipts
#: (same cap as the session cache, BUG-202). A request_id whose commit is older
#: than that is forgotten and a replay of it runs as a new request. Prepared
#: requests with no complete commit are never evicted. The file is compacted
#: once it holds more than COMPACT_FACTOR * MAX_RECEIPTS commits.
MAX_RECEIPTS = 1024
COMPACT_FACTOR = 2


class ReceiptJournalCorruptionError(RuntimeError):
    """A durable journal cannot be replayed without guessing its state."""


class ReceiptJournalInUseError(RuntimeError):
    """Another live owner already holds this journal's writer lease."""


class ReceiptJournalPoisonedError(RuntimeError):
    """A write failed and this instance cannot safely append again."""


class ReceiptJournal:
    """Append-only, fsync-backed receipt state.

    A prepared request is intentionally retained until a complete committed
    response is recoverable. If the process dies after the CAD call with no
    complete commit record (or only a torn one), the request remains unresolved
    and callers must not retry it automatically. A complete valid commit can be
    recovered after restart even when the original fsync reported failure: its
    response describes the CAD call that already completed. One process owns
    the writer lease at a time; call ``close()`` before a replacement session
    opens the same journal.

    Retention (BUG-212): only the newest ``max_receipts`` commits are kept,
    oldest-first, in memory and after compaction on disk; an older request_id
    is treated as new. In-flight prepares are never evicted. Compaction writes
    every in-flight prepare plus each retained prepare/commit pair to a
    sibling temp file, fsyncs it and ``os.replace``s the journal under the
    held writer lease, so a crash at any point leaves either the old or the
    new journal, each replaying to a valid state. A stale temp file is
    discarded on open. A failed compaction leaves the journal as it was.

    BUG-241: the writer checks, before every append, that the file is still
    the one it wrote (same file identity and size). A journal deleted,
    replaced or truncated under a live writer poisons the instance instead of
    being silently extended. ``close()`` records the journal size in a
    ``.state`` sidecar; a journal found shorter (or missing) on the next open
    fails closed instead of reopening empty, which would have dropped
    duplicate-execution protection. ``quarantine_journal`` moves a journal
    aside when a person decides to start over.
    """

    def __init__(self, path: Path | str, max_receipts: int = MAX_RECEIPTS) -> None:
        if max_receipts < 1:
            raise ValueError("max_receipts must be positive")
        self.path = Path(path)
        self.max_receipts = max_receipts
        self._compact_path = self.path.with_name(self.path.name + ".compact")
        self._state_path = state_path(self.path)
        # BUG-241: (st_dev, st_ino) and size of the journal as this writer left it.
        self._identity: tuple[int, int] | None = None
        self._expected_size = 0
        self._loaded = False  # a failed open must not overwrite the state record
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._lock_stream: Any | None = None
        self._closed = False
        self._poisoned = False
        self.receipts: dict[str, dict[str, Any]] = {}
        self.inflight: dict[str, dict[str, Any]] = {}
        # Prepared record of each retained receipt, needed to rewrite the pair.
        self._receipt_prepares: dict[str, dict[str, Any]] = {}
        self._file_commits = 0
        self.last_compaction_error: BaseException | None = None
        self._acquire_writer_lock()
        try:
            self._check_closed_state()
            self._load()
            self._capture_identity()
            self._loaded = True
            self._maybe_compact()
        except BaseException:
            self.close()
            raise

    def _acquire_writer_lock(self) -> None:
        lock_path = self.path.with_name(self.path.name + ".lock")
        stream = lock_path.open("a+b")
        try:
            if os.name == "nt":
                import msvcrt

                stream.seek(0, os.SEEK_END)
                if stream.tell() == 0:
                    stream.write(b"\0")
                    stream.flush()
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except (OSError, PermissionError) as exc:
            stream.close()
            raise ReceiptJournalInUseError(
                f"Receipt journal {self.path} already has a live writer"
            ) from exc
        self._lock_stream = stream

    def close(self) -> None:
        """Release this journal's exclusive writer lease."""
        with self._lock:
            if self._closed:
                return
            stream = self._lock_stream
            self._lock_stream = None
            self._closed = True
            if stream is None:
                return
            try:
                if self._loaded:
                    self._write_state(self._expected_size)
            except OSError:
                pass  # the lease is released regardless; the next open checks less
            try:
                if os.name == "nt":
                    import msvcrt

                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
            finally:
                stream.close()

    def __enter__(self) -> ReceiptJournal:
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        self.close()

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass

    def _check_closed_state(self) -> None:
        """BUG-241: a journal shorter than at its last close was cut or deleted."""
        try:
            recorded = int(json.loads(self._state_path.read_text(encoding="utf-8"))["size"])
        except (OSError, ValueError, KeyError, TypeError):
            return  # no (readable) record: nothing to compare against
        try:
            actual = self.path.stat().st_size
        except FileNotFoundError:
            actual = -1
        if max(actual, 0) < recorded:
            found = "is missing" if actual < 0 else f"has {actual} bytes"
            raise ReceiptJournalCorruptionError(
                f"Receipt journal {self.path} {found} but held {recorded} bytes when it was "
                "last closed: it was deleted or truncated, and replaying it would forget "
                "requests that already ran. Use quarantine_journal() to start a new one."
            )

    def _write_state(self, size: int) -> None:
        with self._state_path.open("w", encoding="utf-8") as stream:
            stream.write(json.dumps({"size": size}))
            stream.flush()
            os.fsync(stream.fileno())

    def _capture_identity(self, stat: os.stat_result | None = None) -> None:
        if stat is None:
            try:
                stat = self.path.stat()
            except FileNotFoundError:
                self._identity, self._expected_size = None, 0
                return
        self._identity, self._expected_size = (stat.st_dev, stat.st_ino), stat.st_size

    def _check_identity(self) -> None:
        """BUG-241: refuse to append to a journal another process replaced or cut."""
        try:
            stat = self.path.stat()
            current = ((stat.st_dev, stat.st_ino), stat.st_size)
        except FileNotFoundError:
            current = (None, 0)
        if current != (self._identity, self._expected_size):
            self._poisoned = True
            raise ReceiptJournalPoisonedError(
                f"Receipt journal {self.path} was deleted, replaced or truncated by "
                "another process; this writer will not append to it"
            )

    def _load(self) -> None:
        # A crash between writing the compaction temp file and replacing the
        # journal leaves the temp behind; the journal itself is authoritative.
        try:
            self._compact_path.unlink()
        except OSError:
            pass  # harmless: compaction truncates it before reuse
        if not self.path.is_file():
            return
        try:
            payload = self.path.read_bytes()
        except OSError as exc:
            raise ReceiptJournalCorruptionError(
                f"Unable to read receipt journal {self.path}: {exc}"
            ) from exc

        lines = payload.splitlines(keepends=True)
        valid_bytes = 0
        for index, raw_line in enumerate(lines, start=1):
            terminated = raw_line.endswith((b"\n", b"\r"))
            if index == len(lines) and not terminated:
                # Every append includes a newline. Even if the prefix happens
                # to parse as JSON, an unterminated last record did not finish
                # the journal write and must not become replayable. Remove it
                # so a later append cannot concatenate onto corrupt bytes.
                self._truncate_torn_tail(valid_bytes)
                break
            try:
                record = json.loads(raw_line.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ReceiptJournalCorruptionError(
                    f"Invalid receipt journal record at line {index} in {self.path}"
                ) from exc
            self._apply_loaded(record, index)
            valid_bytes += len(raw_line)

    def _truncate_torn_tail(self, valid_bytes: int) -> None:
        try:
            with self.path.open("r+b") as stream:
                stream.truncate(valid_bytes)
                stream.flush()
                os.fsync(stream.fileno())
        except OSError as exc:
            raise ReceiptJournalCorruptionError(
                f"Unable to repair torn receipt journal {self.path}: {exc}"
            ) from exc

    def _apply_loaded(self, record: Any, line_number: int) -> None:
        if not isinstance(record, dict):
            self._corrupt(line_number, "record is not an object")
        request_id = record.get("request_id")
        fingerprint = record.get("fingerprint")
        if not isinstance(request_id, str) or not request_id:
            self._corrupt(line_number, "request_id is missing")
        if not isinstance(fingerprint, str) or not fingerprint:
            self._corrupt(line_number, "fingerprint is missing")

        kind = record.get("kind")
        if kind == "prepared":
            if request_id in self.inflight:
                self._corrupt(line_number, "request was prepared more than once")
            if request_id in self.receipts:
                # The writer only re-prepares a request_id after evicting its
                # receipt (BUG-212), possibly under a smaller cap than ours.
                del self.receipts[request_id]
                del self._receipt_prepares[request_id]
            if not isinstance(record.get("operation_id"), str):
                self._corrupt(line_number, "operation_id is missing")
            self.inflight[request_id] = record
            return
        if kind == "committed":
            prepared = self.inflight.get(request_id)
            if prepared is None:
                self._corrupt(line_number, "commit has no matching prepare")
            if prepared["fingerprint"] != fingerprint:
                self._corrupt(line_number, "commit fingerprint differs from prepare")
            if not isinstance(record.get("response"), dict):
                self._corrupt(line_number, "committed response is missing")
            self._retain(request_id, self.inflight.pop(request_id), record)
            self._file_commits += 1
            return
        self._corrupt(line_number, f"unsupported record kind {kind!r}")

    def _corrupt(self, line_number: int, reason: str) -> None:
        raise ReceiptJournalCorruptionError(
            f"Corrupt receipt journal {self.path} at line {line_number}: {reason}"
        )

    def _retain(
        self, request_id: str, prepared: dict[str, Any], committed: dict[str, Any]
    ) -> None:
        self.receipts[request_id] = committed
        self._receipt_prepares[request_id] = prepared
        while len(self.receipts) > self.max_receipts:
            oldest = next(iter(self.receipts))
            del self.receipts[oldest]
            del self._receipt_prepares[oldest]

    @staticmethod
    def _encode(record: dict[str, Any]) -> bytes:
        return (
            json.dumps(
                record,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            )
            + "\n"
        ).encode("utf-8")

    def _maybe_compact(self) -> None:
        if self._file_commits <= COMPACT_FACTOR * self.max_receipts:
            return
        if self._closed or self._poisoned:
            return
        try:
            self._compact()
        except Exception as exc:
            # The original journal is untouched (or atomically replaced by a
            # complete equivalent), so state stays valid; retry next commit.
            self.last_compaction_error = exc
            try:
                self._compact_path.unlink()
            except OSError:
                pass

    def _compact(self) -> None:
        self._check_identity()
        with self._compact_path.open("wb") as stream:
            for request_id, committed in self.receipts.items():
                stream.write(self._encode(self._receipt_prepares[request_id]))
                stream.write(self._encode(committed))
            for prepared in self.inflight.values():
                stream.write(self._encode(prepared))
            stream.flush()
            os.fsync(stream.fileno())
        # Record the smaller size first: a crash after this leaves the old,
        # longer journal, which still passes the next open's size check.
        self._write_state(self._compact_path.stat().st_size)
        os.replace(self._compact_path, self.path)
        self._capture_identity()
        self._file_commits = len(self.receipts)
        self.last_compaction_error = None
        _fsync_directory(self.path.parent)

    def _append(self, record: dict[str, Any]) -> None:
        if self._closed:
            raise ReceiptJournalPoisonedError("Receipt journal is closed")
        if self._poisoned:
            raise ReceiptJournalPoisonedError(
                "Receipt journal had an earlier write failure; close and reopen it"
            )
        self._check_identity()
        try:
            line = self._encode(record)
            with self.path.open("ab") as stream:
                stream.write(line)
                stream.flush()
                os.fsync(stream.fileno())
                self._capture_identity(os.fstat(stream.fileno()))
        except BaseException:
            # The bytes on disk may be complete, partial, or absent. Retrying
            # on this instance could append behind a torn tail, so recovery is
            # only allowed by closing and reopening under a fresh writer lock.
            self._poisoned = True
            raise

    def prepare(self, request_id: str, fingerprint: str, operation_id: str) -> None:
        record = {
            "kind": "prepared",
            "request_id": request_id,
            "fingerprint": fingerprint,
            "operation_id": operation_id,
        }
        with self._lock:
            if request_id in self.inflight or request_id in self.receipts:
                raise ValueError(f"Request {request_id!r} already exists in receipt journal")
            self._append(record)
            self.inflight[request_id] = record

    def commit(self, request_id: str, fingerprint: str, response: dict[str, Any]) -> None:
        record = {
            "kind": "committed",
            "request_id": request_id,
            "fingerprint": fingerprint,
            "response": response,
        }
        with self._lock:
            prepared = self.inflight.get(request_id)
            if prepared is None:
                raise ValueError(f"Request {request_id!r} was not prepared")
            if prepared["fingerprint"] != fingerprint:
                raise ValueError(f"Request {request_id!r} fingerprint changed before commit")
            self._append(record)
            self._retain(request_id, self.inflight.pop(request_id), record)
            self._file_commits += 1
            self._maybe_compact()


def state_path(path: Path | str) -> Path:
    """The sidecar holding a journal's size at its last close (BUG-241)."""
    path = Path(path)
    return path.with_name(path.name + ".state")


def quarantine_journal(path: Path | str) -> Path | None:
    """Move a journal (and its state record) aside so a new one can start.

    A person's decision, never automatic: the moved file keeps the receipts,
    and requests it recorded may run again. Returns the new name of the
    journal, or None when there was no journal file.
    """
    import time

    path = Path(path)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    moved = None
    if path.exists():
        moved = path.with_name(f"{path.name}.quarantined-{stamp}")
        os.replace(path, moved)
    state = state_path(path)
    if state.exists():
        os.replace(state, state.with_name(f"{state.name}.quarantined-{stamp}"))
    return moved


def _fsync_directory(directory: Path) -> None:
    """Best-effort durability of a rename; Windows cannot open a directory."""
    if os.name == "nt":
        return
    try:
        fd = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)
