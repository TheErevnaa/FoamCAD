# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-5244: a connected program's operations shown one at a time, and the `show_steps` MCP tool.

With *Show steps made by a connected program* above 0, an operation that changes the model is announced in the
window with its values, one at a time, then runs, then what it made stays marked for the set number of seconds. Every
wait is on the client's own session thread, between two calls to the GUI thread: the window answers all the time, and
nothing here opens an edit or a transaction. A call's own `show_steps_seconds` counts for that call only.

`service.step_view` (Gui/agent_show_steps.StepView) draws; without one (headless) nothing is shown and nothing waits.
"""
from __future__ import annotations

import threading
from typing import Any

from .errors import CadApiError, ErrorCode

TOOL = "show_steps"
GUI_TARGET = "agent_show_steps:settings"
#: The per-call argument of session_execute, workflow_run and model_rebuild, and the same in a tools/call `_meta`.
ARGUMENT = "show_steps_seconds"
META = "X-Show-Steps-Seconds"
MAX_SECONDS = 30.0

#: Between two values of one operation: this share of the hold, and no more than the hold itself for all of them.
VALUE_SHARE = 0.3
#: An operation's card lists this many values; the rest are counted.
MAX_VALUES = 12

SCHEMA = {"type": "number", "description": "Seconds FoamCAD holds each shown step, for this call only (0 = no pause, "
          "nothing shown). Left out: the person's setting (tool show_steps)"}

TOOLS = [
    (TOOL, "The person's settings for watching a connected program work, live GUI session only; no argument reads "
     "them. seconds: Show steps made by a connected program (default 1; 0 = off): each changing operation is shown "
     "with its values, runs, and what it made stays marked that long. follow: Follow the agent (default on inside "
     "Erevnaa.AI): the view brings what a step made into view, unless the person has just moved the camera. For one "
     f"call without pauses pass {ARGUMENT}=0 to session_execute, workflow_run or model_rebuild instead",
     {"seconds": {"type": "number", "description": f"0 to {MAX_SECONDS:g}"}, "follow": {"type": "boolean"}}, ()),
]


def checked_seconds(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= MAX_SECONDS:
        raise CadApiError(ErrorCode.INVALID_INPUT, f"{ARGUMENT} must be a number of seconds, 0 to {MAX_SECONDS:g}")
    return float(value)


def validate(tool: str, args: dict) -> None:
    if "seconds" in args:
        checked_seconds(args["seconds"])


def run(ctx: Any, tool: str, args: dict) -> dict:
    return ctx.gui(GUI_TARGET, args)


# ---------------------------------------------------------------------------------------------- what is shown


def _plain(value: Any) -> Any:
    """*value* out of a stored recipe's wire form (`codec.encode`); a quantity and an output are read as they are."""
    tag = value.get("$type") if isinstance(value, dict) else None
    if tag in ("mapping", "tuple"):
        return value["items"]
    return value["identifier"] if tag == "entity" else value


def value_text(value: Any) -> str:
    """One parameter value as a person would write it: ``3 m``, ``(0, 0, 3 m)``, ``Pad, Pad001``, ``4 entries``."""
    value = _plain(value)
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        return f"{value:.6g}"
    if hasattr(value, "unit") and hasattr(value, "value"):
        return f"{value.value:.6g} {value.unit}"
    if isinstance(value, dict):
        if set(value) >= {"value", "unit"}:
            return f"{value_text(value['value'])} {value['unit']}"
        if value.get("$type") == "output":
            return f"result of {value.get('step')}"
        return ", ".join(f"{key} {value_text(item)}" for key, item in value.items()) if len(value) <= 6 \
            else f"{len(value)} entries"
    if isinstance(value, (list, tuple)):
        if len(value) > 4 or any(isinstance(item, (dict, list, tuple)) and "unit" not in item for item in value):
            return f"{len(value)} entries"
        texts = [value_text(item) for item in value]
        return f"({', '.join(texts)})" if value and not isinstance(value[0], str) else ", ".join(texts)
    text = str(value)
    return text if len(text) <= 60 else text[:59] + "\u2026"


def cards(operation_id: str, params: Any) -> list[tuple[str, list[tuple[str, str]]]]:
    """``(operation id, [(parameter, value text)])`` of a request: one, or one per child of a CAD.BATCH."""
    params = _plain(params) if isinstance(params, dict) else {}
    children = params.get("steps") if operation_id == "CAD.BATCH" else None
    if isinstance(children, (list, tuple)) and children and all(isinstance(row, dict) for row in children):
        return [card for row in children
                for card in cards(str(row.get("operation") or row.get("command_id") or ""), row.get("params"))]
    return [(operation_id, [(str(key), value_text(value)) for key, value in params.items() if value is not None])]


class Showing:
    """One call's shown steps, on the session thread. Steps of two clients of a window never mix."""

    _TURN = threading.Lock()

    def __init__(self, view: Any, seconds: float, stop: threading.Event | None = None) -> None:
        self.view, self.seconds = view, seconds
        self.stop = stop or threading.Event()

    def __enter__(self) -> "Showing":
        self._TURN.acquire()
        return self

    def __exit__(self, *_exc: Any) -> None:
        try:
            self._draw("clear")
        finally:
            self._TURN.release()

    def _draw(self, method: str, *args: Any) -> bool:
        """False when nobody can see it (window minimised, document's view not in front) or it cannot be drawn."""
        try:
            return bool(getattr(self.view, method)(*args))
        except Exception:  # noqa: BLE001 - showing never fails the operation it shows
            return False

    def before(self, operation_id: str, values: list, index: int = 1, total: int = 1) -> None:
        shown = values[:MAX_VALUES]
        more = len(values) - len(shown)
        pause = min(VALUE_SHARE, 1.0 / max(len(shown), 1)) * self.seconds
        for count in range(0 if not shown else 1, len(shown) + 1):
            if self.stop.is_set():
                return
            last = count == len(shown)
            if not self._draw("card", operation_id, shown[:count], more if last else 0, index, total):
                return
            self.stop.wait(pause)

    def after(self, names: list[str]) -> None:
        """Mark what the step made or changed and hold it."""
        if self._draw("mark", names, self.seconds):
            self.stop.wait(self.seconds)


__all__ = ["ARGUMENT", "MAX_SECONDS", "META", "SCHEMA", "Showing", "TOOL", "TOOLS", "cards", "checked_seconds", "run",
           "validate", "value_text"]
