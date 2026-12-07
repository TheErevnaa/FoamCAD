# SPDX-License-Identifier: LGPL-2.1-or-later
"""Heavy display work off the GUI thread (PLAN-028: nothing in the display effects may hang the interface).

``submit(key, work, done)`` runs ``work()`` on a Python worker thread and calls ``done(result)`` on the GUI
thread through a queued Qt signal. A newer job for the same ``key`` supersedes an older one: the older result is
dropped when it arrives, so a slider dragged across ten values applies only the last. ``work`` must only touch
data it was given (copied fields, file paths, numbers), never the live scene graph or document.
"""

from __future__ import annotations

import threading
import time

try:
    from PySide import QtCore
except ImportError:  # pragma: no cover - flat import path
    from PySide6 import QtCore  # type: ignore[no-redef]

_LATEST: dict = {}
_LOCK = threading.Lock()
_OWNER = [None]
_RUNNING = [0]
#: (key, seconds the worker took, seconds the GUI thread took to apply), newest last; read by the GUI checks.
TIMINGS: list = []


class _Owner(QtCore.QObject):
    call = QtCore.Signal(object)

    def __init__(self):
        super().__init__()
        self.call.connect(self._run, QtCore.Qt.QueuedConnection)

    def _run(self, fn):
        fn()


def _owner() -> _Owner:
    if _OWNER[0] is None:
        _OWNER[0] = _Owner()  # made on the GUI thread: the first submit comes from it
    return _OWNER[0]


def submit(key, work, done, failed=None) -> int:
    """Run ``work()`` off the GUI thread, then ``done(result)`` on it (unless a newer job for ``key`` came)."""
    owner = _owner()
    with _LOCK:
        ticket = _LATEST.get(key, 0) + 1
        _LATEST[key] = ticket
        _RUNNING[0] += 1

    def deliver(result, error, took):
        with _LOCK:
            current = _LATEST.get(key) == ticket
            _RUNNING[0] -= 1
        if not current:
            return
        start = time.perf_counter()
        try:
            if error is None:
                done(result)
            elif failed is not None:
                failed(error)
        finally:
            TIMINGS.append((key, took, time.perf_counter() - start))
            del TIMINGS[:-200]

    def run():
        start = time.perf_counter()
        try:
            result, error = work(), None
        except Exception as exc:  # noqa: BLE001 - reported on the GUI thread
            result, error = None, exc
        took = time.perf_counter() - start
        owner.call.emit(lambda: deliver(result, error, took))

    threading.Thread(target=run, name="FoamCADSceneFx", daemon=True).start()
    return ticket


def cancel(key) -> None:
    """Drop the pending result for ``key`` (the work itself finishes and is thrown away)."""
    with _LOCK:
        _LATEST[key] = _LATEST.get(key, 0) + 1


def busy() -> bool:
    """A job is running or its result is still on its way to the GUI thread (GUI checks wait on this)."""
    return _RUNNING[0] > 0
