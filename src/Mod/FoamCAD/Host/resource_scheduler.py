# SPDX-License-Identifier: LGPL-2.1-or-later
"""Per-user, cross-process admission for contained CAD workers.

SQLite's write transaction is the arbitration lock. Worker containment remains
the supervisor's responsibility; a reservation only controls when it may start.
"""
from __future__ import annotations

import os
import sqlite3
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path


#: D1 (open-190): requests at or above this priority (lower number) are interactive previews (see `acquire`).
INTERACTIVE_PRIORITY = 0


class AdmissionError(RuntimeError):
    pass


class QueueCancelled(AdmissionError):
    pass


@dataclass(frozen=True)
class ResourceBudget:
    worker_slots: int = 4
    memory_bytes: int = 16 * 1024**3

    def __post_init__(self):
        if self.worker_slots < 1 or self.memory_bytes < 16 * 1024**2:
            raise ValueError("resource budget must have positive slots and memory")


def default_budget():
    """Initial global cap: one worker slot per budgeted core, three quarters of physical memory (4 GiB at least)."""
    from foamcad.compute import budget  # noqa: PLC0415

    return ResourceBudget(budget.core_budget(), budget.memory_pool())


def default_state_path():
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return Path(local) / "FoamCAD" / "resource-admission.sqlite3"
    return Path.home() / ".local" / "share" / "FoamCAD" / "resource-admission.sqlite3"


def _identity(pid):
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel.GetProcessTimes.argtypes = (wintypes.HANDLE, ctypes.c_void_p,
                                           ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
        kernel.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = kernel.OpenProcess(0x1000 | 0x00100000, False, pid)
        if not handle:
            error = ctypes.get_last_error()
            if error == 87:  # ERROR_INVALID_PARAMETER: no such PID
                return -1.0
            raise OSError(error, "unable to inspect resource-reservation owner")
        try:
            state = kernel.WaitForSingleObject(handle, 0)
            if state == 0:  # WAIT_OBJECT_0, even if the exit code was 259
                return -1.0
            if state != 0x102:  # WAIT_TIMEOUT
                raise OSError(ctypes.get_last_error(), "unable to inspect owner wait state")
            exit_code = wintypes.DWORD()
            if not kernel.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                raise OSError(ctypes.get_last_error(), "unable to inspect owner exit code")
            if exit_code.value != 259:
                return -1.0
            created = wintypes.FILETIME()
            exited = wintypes.FILETIME()
            kernel_time = wintypes.FILETIME()
            user_time = wintypes.FILETIME()
            if not kernel.GetProcessTimes(handle, ctypes.byref(created),
                                          ctypes.byref(exited), ctypes.byref(kernel_time),
                                          ctypes.byref(user_time)):
                raise OSError(ctypes.get_last_error(), "unable to inspect owner start time")
            return float((created.dwHighDateTime << 32) | created.dwLowDateTime)
        finally:
            kernel.CloseHandle(handle)
    if Path("/proc").is_dir():
        try:
            return float((Path("/proc") / str(pid)).stat().st_ctime_ns)
        except FileNotFoundError:
            return -1.0
        except PermissionError:
            raise
    try:
        import psutil
        return float(psutil.Process(pid).create_time())
    except ImportError:
        raise OSError("process identity inspection unavailable")
    except Exception as exc:
        if exc.__class__.__name__ == "NoSuchProcess":
            return -1.0
        raise


def _owner_alive(pid, born):
    try:
        return _identity(pid) == born
    except (OSError, PermissionError):
        return None


class Reservation:
    def __init__(self, scheduler, token, waited_seconds):
        self.scheduler = scheduler
        self.token = token
        self.waited_seconds = waited_seconds
        self.closed = False

    def release(self):
        if not self.closed:
            self.scheduler.release(self.token)
            self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.release()


class ResourceScheduler:
    """FIFO within priority, with ageing to prevent persistent preview starvation."""

    def __init__(self, path=None, *, initial_budget=None, poll_seconds=.05):
        self.path = Path(path or default_state_path()).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.poll_seconds = poll_seconds
        self.initial_budget = initial_budget or default_budget()
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS budget (id INTEGER PRIMARY KEY CHECK(id=1), slots INTEGER NOT NULL, memory INTEGER NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS tickets (token TEXT PRIMARY KEY, pid INTEGER NOT NULL, born REAL NOT NULL, submitted REAL NOT NULL, priority INTEGER NOT NULL, slots INTEGER NOT NULL, memory INTEGER NOT NULL, state TEXT NOT NULL)")
            columns = {row[1] for row in db.execute("PRAGMA table_info(tickets)")}
            if "exclusive" not in columns:
                db.execute("ALTER TABLE tickets ADD COLUMN exclusive INTEGER NOT NULL DEFAULT 0")
            db.execute("INSERT OR IGNORE INTO budget VALUES (1, ?, ?)",
                       (self.initial_budget.worker_slots, self.initial_budget.memory_bytes))

    @contextmanager
    def _connect(self, timeout=30):
        db = sqlite3.connect(str(self.path), timeout=timeout, isolation_level=None)
        db.execute("PRAGMA busy_timeout=%d" % int(timeout * 1000))
        try:
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def budget(self):
        # Waits like every other store access: this runs on a supervisor thread, and a store busy for
        # a moment (another process committing on a loaded disk) must delay an admission, not refuse it
        # (BUG-316: a refused preview child showed "Background preview did not complete").
        with self._connect() as db:
            row = db.execute("SELECT slots, memory FROM budget WHERE id=1").fetchone()
        return ResourceBudget(*row)

    def configure(self, budget):
        """Explicit user/global setting; constructors never reset an existing budget."""
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self._clean_stale(db)
            current = ResourceBudget(*db.execute(
                "SELECT slots,memory FROM budget WHERE id=1").fetchone())
            used = db.execute("SELECT COALESCE(SUM(slots),0),COALESCE(SUM(memory),0) FROM tickets WHERE state='active'").fetchone()
            if used != (0, 0) and budget != current:
                raise AdmissionError("cannot change shared budget while active reservations exist")
            if used[0] > budget.worker_slots or used[1] > budget.memory_bytes:
                raise AdmissionError("cannot shrink shared budget below active reservations")
            db.execute("UPDATE budget SET slots=?, memory=? WHERE id=1",
                       (budget.worker_slots, budget.memory_bytes))
            db.commit()

    def _clean_stale(self, db):
        for token, pid, born in db.execute("SELECT token,pid,born FROM tickets").fetchall():
            if _owner_alive(pid, born) is False:
                db.execute("DELETE FROM tickets WHERE token=?", (token,))

    def acquire(self, *, memory_bytes, slots=1, priority=10, cancellation=None,
                exclusive=False):
        budget = self.budget()
        if slots < 1 or memory_bytes < 1 or slots > budget.worker_slots or memory_bytes > budget.memory_bytes:
            raise AdmissionError("worker request exceeds the shared resource budget")
        token = uuid.uuid4().hex
        submitted = time.time()
        began = time.monotonic()
        pid = os.getpid()
        born = _identity(pid)
        if born < 0:
            raise AdmissionError("process identity unavailable for stale-owner recovery")
        with self._connect() as db:
            db.execute("INSERT INTO tickets (token,pid,born,submitted,priority,slots,memory,state,exclusive) VALUES (?,?,?,?,?,?,?,?,?)",
                       (token, pid, born, submitted, priority, slots, memory_bytes,
                        "queued", int(exclusive)))
        try:
            while True:
                if cancellation is not None and cancellation.requested:
                    raise QueueCancelled("worker cancelled while waiting for shared resources")
                with self._connect() as db:
                    db.execute("BEGIN IMMEDIATE")
                    self._clean_stale(db)
                    budget = ResourceBudget(*db.execute(
                        "SELECT slots,memory FROM budget WHERE id=1").fetchone())
                    if slots > budget.worker_slots or memory_bytes > budget.memory_bytes:
                        raise AdmissionError("shared resource budget changed below queued request")
                    if priority <= INTERACTIVE_PRIORITY and not exclusive:
                        # D1 (open-190): an interactive preview is a lane of its own. It waited 81.6 s behind two
                        # offload jobs holding 16.2 of 17.2 GB of reservations. It counts only interactive
                        # reservations, queues only behind interactive requests, and still waits for an exclusive
                        # build. Reservations are per-worker ceilings (each is enforced by its job object), so
                        # interactive work oversubscribes batch reservations by at most its own budget.
                        lane = "AND priority<=%d" % INTERACTIVE_PRIORITY
                        if db.execute("SELECT 1 FROM tickets WHERE state='active' AND exclusive=1").fetchone():
                            db.commit()
                            time.sleep(self.poll_seconds)
                            continue
                    else:
                        lane = ""
                    used = db.execute("SELECT COALESCE(SUM(slots),0),COALESCE(SUM(memory),0) FROM tickets "
                                      "WHERE state='active' " + lane).fetchone()
                    waiting = db.execute("SELECT token,submitted,priority,slots,memory FROM tickets "
                                         "WHERE state='queued' " + lane).fetchall()
                    now = time.time()
                    # The oldest effective-priority request holds the gate even
                    # while it cannot fit. Capacity drains instead of letting
                    # an endless stream of small requests starve it.
                    waiting.sort(key=lambda row: (row[2] - int(max(0, now-row[1]) / 5), row[1]))
                    fits = ((used == (0, 0)) if exclusive else
                            (slots <= budget.worker_slots-used[0] and
                             memory_bytes <= budget.memory_bytes-used[1]))
                    if waiting and waiting[0][0] == token and fits:
                        if exclusive:
                            db.execute("UPDATE tickets SET state='active',slots=?,memory=? WHERE token=?",
                                       (budget.worker_slots, budget.memory_bytes, token))
                        else:
                            db.execute("UPDATE tickets SET state='active' WHERE token=?", (token,))
                        db.commit()
                        return Reservation(self, token, time.monotonic()-began)
                    db.commit()
                time.sleep(self.poll_seconds)
        except BaseException:
            self.release(token)
            raise

    def release(self, token):
        with self._connect() as db:
            db.execute("DELETE FROM tickets WHERE token=?", (token,))

    def acquire_exclusive(self, *, priority=20, cancellation=None):
        return self.acquire(memory_bytes=1, slots=1, priority=priority,
                            cancellation=cancellation, exclusive=True)

    def diagnostics(self):
        try:
            with self._connect(timeout=.2) as db:
                rows = db.execute("SELECT state,slots,memory FROM tickets").fetchall()
                budget = ResourceBudget(*db.execute(
                    "SELECT slots,memory FROM budget WHERE id=1").fetchone())
        except sqlite3.OperationalError as exc:
            return {"path": str(self.path), "status": "unavailable", "reason": str(exc)}
        active = [row for row in rows if row[0] == "active"]
        return {"path": str(self.path), "budget": {
            "worker_slots": budget.worker_slots, "memory_bytes": budget.memory_bytes},
            "active_workers": len(active), "queued_workers": len(rows)-len(active),
            "reserved_slots": sum(row[1] for row in active),
            "reserved_memory_bytes": sum(row[2] for row in active)}
