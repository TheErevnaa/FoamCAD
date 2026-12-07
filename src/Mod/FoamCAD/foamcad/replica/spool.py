# SPDX-License-Identifier: LGPL-2.1-or-later
"""Directory spool for replica messages between two processes (the `preview_pool` handoff style).

A request `n` is `req-NNNNNNNN.json` (+ `.bin` payload); the reply is `rep-NNNNNNNN.json` (+ `.bin`). The
header is renamed into place last, so a reader never sees a half-written message. Pure file I/O, except a writer that
opts in (`shared`): its payload is a named shared-memory block the header names (BUG-2240).
"""

from __future__ import annotations

import os
import time
import uuid
from pathlib import Path

from . import messages
from .errors import PayloadCorrupt, ProtocolMismatch, TransportError

SHUTDOWN = {"kind": "shutdown"}
BYE = {"kind": "bye"}


def _name(prefix: str, n: int) -> str:
    return f"{prefix}-{n:08d}"


def _path(directory, prefix: str, n: int, suffix: str) -> Path:
    return Path(directory) / (_name(prefix, n) + suffix)


#: BUG-2240: a payload file another process just wrote costs its reader 1-5 ms on Windows (the real-time scan reads it
#: first; 4.4 ms for 190 KB on the lead PC), and its writer and reader four file operations; a named block 0.05 ms.
SHARED_MEMORY = os.name == "nt"


def _shared_block(payload: bytes):
    """(name, mmap) of a new named shared-memory block holding `payload`; None when one cannot be made."""
    import mmap  # noqa: PLC0415

    name = f"foamcad-spool-{os.getpid()}-{uuid.uuid4().hex}"
    try:
        block = mmap.mmap(-1, len(payload), tagname=name)
        block.write(payload)
    except (OSError, ValueError, TypeError):
        return None
    return name, block


def _read_shared(name: str, length: int) -> bytes | None:
    """The payload in block `name`, or None when no such block exists (its writer closed it or is gone)."""
    import ctypes  # noqa: PLC0415
    import mmap  # noqa: PLC0415
    from ctypes import wintypes  # noqa: PLC0415

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenFileMappingW.restype = wintypes.HANDLE
    k32.OpenFileMappingW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    probe = k32.OpenFileMappingW(0x0004, False, name)   # FILE_MAP_READ; mmap below would create an empty one instead
    if not probe:
        return None
    try:
        block = mmap.mmap(-1, length, tagname=name, access=mmap.ACCESS_READ)
    except (OSError, ValueError):
        return None
    finally:
        k32.CloseHandle(probe)
    try:
        return block.read(length)
    finally:
        block.close()


def write(directory, prefix: str, n: int, header: dict, payload: bytes | None = None, shared: bool = False):
    """Write message `n`. `shared` (BUG-2240): a non-empty payload goes in a named shared-memory block instead of the
    .bin file; the block is returned and its writer keeps it open until the reader has taken the message (closing it
    frees it). Returns None otherwise."""
    block = None
    if payload is not None:
        made = _shared_block(payload) if shared and payload and SHARED_MEMORY else None
        if made is not None:
            header, block = dict(header, shm=[made[0], len(payload)]), made[1]
        else:
            tmp = _path(directory, prefix, n, ".bin.tmp")
            tmp.write_bytes(payload)
            os.replace(tmp, _path(directory, prefix, n, ".bin"))
    tmp = _path(directory, prefix, n, ".json.tmp")
    tmp.write_text(messages.header_json(header), encoding="utf-8")
    os.replace(tmp, _path(directory, prefix, n, ".json"))
    return block


#: BUG-2196: on Windows a file that was just renamed into place can be held for a moment by a scanner or by the
#: other side's handle; reading it raises PermissionError (seen about the 245th round trip). Retry for this long.
READ_RETRY_SECONDS = 0.25


def _retrying(action):
    """`action()`, retried while Windows reports a sharing violation; the last error after the window."""
    deadline = None
    while True:
        try:
            return action()
        except PermissionError:
            now = time.monotonic()
            deadline = now + READ_RETRY_SECONDS if deadline is None else deadline
            if now >= deadline:
                raise
            time.sleep(0.001)


def read(directory, prefix: str, n: int) -> tuple[dict, bytes | None] | None:
    head = _path(directory, prefix, n, ".json")
    try:
        text = _retrying(lambda: head.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    header = messages.header_from_json(text)
    shared = header.pop("shm", None) if isinstance(header, dict) else None
    if shared is not None:
        return header, _read_shared(str(shared[0]), int(shared[1])) if SHARED_MEMORY else None
    binary = _path(directory, prefix, n, ".bin")
    try:
        payload = _retrying(binary.read_bytes)
    except FileNotFoundError:
        payload = None
    return header, payload


def remove(directory, prefix: str, n: int) -> None:
    for suffix in (".json", ".bin"):
        try:
            _retrying(_path(directory, prefix, n, suffix).unlink)
        except OSError:
            pass


#: BUG-2198: a 10 ms poll alone costs 11-24 ms per round trip (P3 transport probe: p50 11.4 ms at 10 ms, 4.4 ms
#: at 1 ms). While requests are arriving the server polls this fast; after `HOT_SECONDS` of silence it relaxes.
HOT_POLL = 0.001
HOT_SECONDS = 2.0
#: BUG-2483: longest OS wait of an idle server between two looks (idle timeout, a missed notification).
IDLE_WAIT = 1.0


class DirectoryWaiter:
    """BUG-2483: block until a file or folder is created, renamed or removed in `directory`, or `seconds` pass.

    On Windows an OS wait on a change-notification handle (FindFirstChangeNotificationW): an idle server uses no CPU
    and wakes as soon as a request is renamed into place. The handle is re-armed right after it fires and before the
    caller looks again, so a request that lands between that look and the next wait leaves it signalled (no lost
    wake-up). `os_wait` is False elsewhere (or when the handle cannot be made): the caller polls as before."""

    def __init__(self, directory):
        self._k32 = self._handle = None
        if os.name == "nt":
            import ctypes  # noqa: PLC0415
            from ctypes import wintypes  # noqa: PLC0415

            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.FindFirstChangeNotificationW.restype = wintypes.HANDLE
            k32.FindFirstChangeNotificationW.argtypes = [wintypes.LPCWSTR, wintypes.BOOL, wintypes.DWORD]
            k32.FindNextChangeNotification.argtypes = [wintypes.HANDLE]
            k32.FindCloseChangeNotification.argtypes = [wintypes.HANDLE]
            k32.WaitForSingleObject.restype = wintypes.DWORD
            k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
            handle = k32.FindFirstChangeNotificationW(str(Path(directory).resolve()), False, 0x3)  # FILE_NAME|DIR_NAME
            if handle and handle != ctypes.c_void_p(-1).value:
                self._k32, self._handle = k32, handle

    @property
    def os_wait(self) -> bool:
        return self._handle is not None

    def wait(self, seconds: float) -> None:
        if self._handle is None:
            time.sleep(seconds)
            return
        if self._k32.WaitForSingleObject(self._handle, max(0, int(seconds * 1000))) == 0:
            self._k32.FindNextChangeNotification(self._handle)

    def close(self) -> None:
        if self._handle is not None:
            self._k32.FindCloseChangeNotification(self._handle)
            self._handle = None


class DirectoriesWaiter:
    """BUG-2240: `DirectoryWaiter` over several spool folders, for a master waiting on replies from several replicas:
    it sleeps in the OS until something lands in any of them instead of polling each every millisecond (23 % of a core
    on the lead PC, taken from the workers' clock and power budget on a laptop). A handle that fired is re-armed before
    the caller looks again; the others stay signalled until they are waited on (no lost wake-up). `os_wait` is False
    off Windows, for more than 64 folders, or when a handle cannot be made: the caller sleeps its poll instead."""

    def __init__(self, directories):
        self._waiters = [DirectoryWaiter(d) for d in directories]
        self._handles = None
        if self._waiters and len(self._waiters) <= 64 and all(w.os_wait for w in self._waiters):
            import ctypes  # noqa: PLC0415
            from ctypes import wintypes  # noqa: PLC0415

            k32 = self._waiters[0]._k32
            k32.WaitForMultipleObjects.restype = wintypes.DWORD
            k32.WaitForMultipleObjects.argtypes = [wintypes.DWORD, ctypes.c_void_p, wintypes.BOOL, wintypes.DWORD]
            self._k32 = k32
            self._handles = (wintypes.HANDLE * len(self._waiters))(*[w._handle for w in self._waiters])

    @property
    def os_wait(self) -> bool:
        return self._handles is not None

    def wait(self, seconds: float) -> None:
        if self._handles is None:
            time.sleep(seconds)
            return
        fired = self._k32.WaitForMultipleObjects(len(self._waiters), self._handles, False, max(0, int(seconds * 1000)))
        if fired < len(self._waiters):
            self._k32.FindNextChangeNotification(self._waiters[fired]._handle)

    def close(self) -> None:
        self._handles = None
        for waiter in self._waiters:
            waiter.close()


def idle_wait(waiter: DirectoryWaiter, served: int, idle_since: float, now: float, idle_timeout, poll: float,
              hot_poll: float | None = HOT_POLL) -> None:
    """One idle step of a spool server: an OS wait when it has one (no hot polling needed: the wake-up is the
    rename itself), else the BUG-2198 hot poll after recent work and `poll` otherwise."""
    if waiter.os_wait:
        left = IDLE_WAIT if idle_timeout is None else min(IDLE_WAIT, max(0.0, idle_since + idle_timeout - now) + 0.001)
        waiter.wait(left)
        return
    hot = hot_poll is not None and served > 0 and now - idle_since < HOT_SECONDS
    time.sleep(hot_poll if hot else poll)


def serve(worker, directory, *, poll: float = 0.01, hot_poll: float | None = HOT_POLL,
          idle_timeout: float | None = None, shared: bool = False) -> int:
    """Answer requests in `directory` in order until a shutdown request; returns the count served. `shared`
    (BUG-2240): reply payloads travel in shared memory (`write`), each block kept until the master took its reply."""
    waiter = DirectoryWaiter(directory)
    blocks: dict = {}
    try:
        return _serve(worker, directory, waiter, poll, hot_poll, idle_timeout, shared, blocks)
    finally:
        waiter.close()
        for block in blocks.values():
            block.close()


def _release_taken(directory, blocks: dict) -> None:
    """Close the shared blocks of replies the master has read (it removes a reply's header once it has it)."""
    for k in [k for k in blocks if not _path(directory, "rep", k, ".json").exists()]:
        blocks.pop(k).close()


def _serve(worker, directory, waiter, poll, hot_poll, idle_timeout, shared=False, blocks=None) -> int:
    n = served = 0
    idle_since = time.monotonic()
    blocks = {} if blocks is None else blocks
    while True:
        if blocks:
            _release_taken(directory, blocks)
        item = read(directory, "req", n)
        if item is None:
            now = time.monotonic()
            if idle_timeout is not None and now - idle_since > idle_timeout:
                return served
            idle_wait(waiter, served, idle_since, now, idle_timeout, poll, hot_poll)
            continue
        idle_since = time.monotonic()
        header, payload = item
        if header.get("kind") == SHUTDOWN["kind"]:
            write(directory, "rep", n, BYE)
            remove(directory, "req", n)
            return served
        try:
            reply = worker.handle(messages.from_wire(header, payload))
            reply_header, reply_payload = messages.to_wire(reply)
        except (ProtocolMismatch, PayloadCorrupt) as exc:
            reply_header, reply_payload = {"kind": "error", "error": type(exc).__name__, "detail": str(exc)}, None
        block = write(directory, "rep", n, reply_header, reply_payload, shared=shared)
        if block is not None:
            blocks[n] = block
        remove(directory, "req", n)
        n += 1
        served += 1


class SpoolTransport:
    """Master side: `request(msg)` writes request n and waits (blocking, with a timeout) for reply n.

    Blocking is for the headless lane. A GUI-thread caller must use `send` / `poll` (the non-blocking
    halves) from the scheduler instead (P3).
    """

    def __init__(self, directory, *, timeout: float = 120.0, poll: float = 0.001, shared: bool = False):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.timeout = timeout
        self.poll_interval = poll
        self._n = 0
        self.last_reply_bytes = 0   # BUG-2636: the size of the last reply `poll` read (header + payload)
        #: BUG-2240: request payloads in shared memory (`write`); each block is kept until the request's reply arrives
        self.shared = shared
        self._blocks: dict = {}

    def send(self, msg) -> int:
        header, payload = (msg, None) if isinstance(msg, dict) else messages.to_wire(msg)
        n = self._n
        self._n += 1
        block = write(self.directory, "req", n, header, payload, shared=self.shared)
        if block is not None:
            self._blocks[n] = block
        return n

    def poll(self, n: int):
        """The reply to request `n`, or None when it has not arrived."""
        item = read(self.directory, "rep", n)
        if item is None:
            return None
        block = self._blocks.pop(n, None)   # the worker read the request before it answered
        if block is not None:
            block.close()
        remove(self.directory, "rep", n)
        header, payload = item
        self.last_reply_bytes = len(messages.header_json(header)) + len(payload or b"")
        if header.get("kind") == "error":
            raise ProtocolMismatch(f"{header.get('error')}: {header.get('detail')}")
        if header.get("kind") == BYE["kind"]:
            return header
        return messages.from_wire(header, payload)

    def request(self, msg):
        n = self.send(msg)
        deadline = time.monotonic() + self.timeout
        while True:
            reply = self.poll(n)
            if reply is not None:
                return reply
            if time.monotonic() > deadline:
                raise TransportError(f"no reply to request {n} within {self.timeout}s")
            time.sleep(self.poll_interval)

    def shutdown(self):
        try:
            return self.request(dict(SHUTDOWN))
        finally:
            for block in self._blocks.values():
                block.close()
            self._blocks.clear()
