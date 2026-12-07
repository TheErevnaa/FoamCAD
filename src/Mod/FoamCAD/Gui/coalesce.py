# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run an expensive refresh once per burst of change notifications (BUG-1673).

A click on a face makes the selection emit clear / add / (promotion) add events; every status-bar observer call
re-read the whole selection three times. `Coalescer.request()` records that a refresh is wanted and asks the
scheduler for exactly one call; further requests before it runs cost nothing. Pure Python: the scheduler is injected
(``QTimer.singleShot(0, fn)`` in the application, a list in tests).
"""

from __future__ import annotations


class Coalescer:
    def __init__(self, action, schedule):
        self._action = action
        self._schedule = schedule
        self._pending = False
        self.runs = 0
        self.requests = 0

    @property
    def pending(self) -> bool:
        return self._pending

    def request(self) -> None:
        self.requests += 1
        if self._pending:
            return
        self._pending = True
        self._schedule(self._run)

    def flush(self) -> None:
        """Run a pending refresh now (a caller that must read the result at once)."""
        if self._pending:
            self._run()

    def _run(self) -> None:
        if not self._pending:
            return
        self._pending = False
        self.runs += 1
        self._action()


class BurstCache:
    """Values looked up once per burst of change notifications (BUG-3163).

    A box selection or a C++ command adds its picks one native notification at a time; an observer that resolves the
    picked object (``Document.getObject``: an attribute lookup through the document's properties) or its hidden faces
    at every add did it 2172 times for one pavilion box selection. ``get(key, compute)`` computes a key once; the
    first entry asks the scheduler to forget them all, so the next burst reads the model again.
    """

    def __init__(self, schedule):
        self._schedule = schedule
        self._values = {}

    def get(self, key, compute):
        try:
            return self._values[key]
        except KeyError:
            pass
        if not self._values:
            self._schedule(self._values.clear)
        value = self._values[key] = compute()
        return value
