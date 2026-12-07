# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run a facade command without blocking the GUI thread (PLAN-019 P3, lane L4).

The param / naming panels all had the shape `result = invoke(op, ...)` followed by code that reads `result`. With
the scheduler (`Facade.submit`) that code has to run when the worker has finished, so it moves into a `then`
callback. `invoke(command_id, then=..., **params)` is the GUI entry point for that (CONTRACT.md section 4); until
the installed `invoke` accepts `then` this helper runs the command synchronously and calls `then(result)` itself,
so one call site works in both states and in `FOAMCAD_EXECUTION=inline`.

The caller passes its own `invoke` (the name it imported), so a test that replaces it still takes effect.
"""

from __future__ import annotations

import inspect


def _takes_then(invoke) -> bool:
    try:
        return "then" in inspect.signature(invoke).parameters
    except (TypeError, ValueError):
        return False


def call(invoke, command_id, then=None, **params):
    """`invoke(command_id, **params)`; `then(result)` runs when the command has finished, on this thread.

    Returns what `invoke` returns: the result in the synchronous path, the receipt (or None while pending) when the
    command was scheduled. `then` is not called for a command that never ran (no active document, `invoke`
    returned nothing and no scheduler is in use) except in the synchronous path, where it gets `None` exactly as
    the code after `invoke` used to.
    """
    if then is None:
        return invoke(command_id, **params)
    if _takes_then(invoke):
        return invoke(command_id, then=then, **params)
    result = invoke(command_id, **params)
    when_done(result, then)
    return result


def when_done(value, then):
    """`then(result)` now, or, for the pending Receipt a wrapper without `then` hands back over the GUI `invoke`
    (2D.2), when it ends. Local, not `commands.when_done`: this module stays importable without the GUI."""
    if hasattr(value, "add_done_callback"):
        value.add_done_callback(lambda done: then(done.result))
    else:
        then(value)

