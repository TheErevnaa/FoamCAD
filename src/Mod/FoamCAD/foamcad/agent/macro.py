# SPDX-License-Identifier: LGPL-2.1-or-later
"""D8 (UX-10): record and replay Facade operations as a macro.

FoamCAD's own macro recorder writes GUI commands, which is the wrong layer for a
product whose model edits all go through the Facade: it records clicks, not what
was asked of the model. This recorder keeps the committed Facade calls
(operation id and parameters), saves them as a small JSON file and replays them
through the same entry point, so a replayed edit is governed, journalled and
undoable like a typed one.

Object references are kept by name: a macro replays on a document whose objects
carry the names it was recorded against.
"""

from __future__ import annotations

import json
from contextlib import contextmanager
from dataclasses import dataclass

from .codec import decode, encode

FORMAT = "foamcad-macro/1"

#: Calls that read or measure; they change nothing, so a macro does not keep them.
_NOT_RECORDED_PREFIXES = ("QUERY.",)
#: BUG-5033: the analyses too; a curvature read carries every view vertex of its body, and that line in the Python
#: console held the window for 9 s on the pavilion.
_NOT_RECORDED = frozenset({"CAD.MEASURE", "CAD.CURVATURE", "CAD.CURVE.ANALYZE", "CAD.SURFACE.CONTINUITY",
                           "CAD.SURFACE.DEVIATION", "CAD.COMPARE.BODIES", "CAD.ANALYZE.DRAFT"})


def _copy(value):
    if isinstance(value, dict):
        return {k: _copy(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return type(value)(_copy(v) for v in value)
    return value


class MacroRecorder:
    def __init__(self) -> None:
        self.recording = False
        self.steps: list[dict] = []
        self._paused = 0

    def start(self) -> None:
        self.steps = []
        self.recording = True

    def stop(self) -> list:
        self.recording = False
        return list(self.steps)

    @contextmanager
    def paused(self):
        """Replay runs inside this so it is not recorded a second time."""
        self._paused += 1
        try:
            yield
        finally:
            self._paused -= 1

    @property
    def replaying(self) -> bool:
        """True inside `paused()`: a replay needs each step's result at once, so it is not offloaded (BUG-1093)."""
        return self._paused > 0

    def record(self, command_id, params, result) -> bool:
        if not self.recording or self._paused or result is None:
            return False
        if not (getattr(result, "succeeded", False) or getattr(result, "needs_review", False)):
            return False
        if command_id in _NOT_RECORDED or command_id.startswith(_NOT_RECORDED_PREFIXES):
            return False
        self.steps.append({"op": command_id, "params": _copy(dict(params))})
        return True


def stock_line(command_id, params) -> str:
    """D-B089-1: the runnable line the stock macro recorder keeps for a committed Facade call (it kept only the
    selection, so a recorded macro changed nothing). The line runs the call through `Gui.commands_macro.run_step`."""
    text = json.dumps({"op": command_id, "params": encode(_copy(dict(params)))}, separators=(",", ":"))
    return "import Gui.commands_macro\nGui.commands_macro.run_step(%r)" % text


def step(text) -> tuple:
    """(operation id, parameters) of a `stock_line` step."""
    row = json.loads(text)
    return row["op"], decode(row["params"])


def dump(steps, name="Macro") -> str:
    rows = [{"op": step["op"], "params": encode(step["params"])} for step in steps]
    return json.dumps({"format": FORMAT, "name": name, "steps": rows}, indent=2)


def load(text) -> list:
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise ValueError(f"not a FoamCAD macro file: {exc}") from exc
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise ValueError(f"not a FoamCAD macro file: expected format {FORMAT!r}")
    rows = data.get("steps")
    if not isinstance(rows, list):
        raise ValueError("macro file has no step list")
    steps = []
    for number, row in enumerate(rows, 1):
        if not isinstance(row, dict) or not isinstance(row.get("op"), str):
            raise ValueError(f"macro step {number} has no operation id")
        if not isinstance(row.get("params"), dict):
            raise ValueError(f"macro step {number} ({row['op']}) has no parameter table")
        steps.append({"op": row["op"], "params": decode(row["params"])})
    return steps


@dataclass(frozen=True)
class ReplayReport:
    ok: bool
    done: int
    total: int
    failed_at: int = 0
    message: str = ""


def replay(steps, run) -> ReplayReport:
    """Run *steps* through ``run(op, **params)``; stop at the first one that does not commit."""
    total = len(steps)
    for number, step in enumerate(steps, 1):
        result = run(step["op"], **step["params"])
        if result is None or not (getattr(result, "succeeded", False) or getattr(result, "needs_review", False)):
            why = str(getattr(result, "message", "") or "no result (the operation did not run)")
            return ReplayReport(False, number - 1, total, number,
                                f"macro stopped at step {number} ({step['op']}): {why}")
    return ReplayReport(True, total, total, 0, f"macro replayed: {total} step{'' if total == 1 else 's'}")


_RECORDER = MacroRecorder()


def recorder() -> MacroRecorder:
    return _RECORDER


__all__ = ["FORMAT", "MacroRecorder", "ReplayReport", "dump", "load", "recorder", "replay"]
