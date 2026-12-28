# SPDX-License-Identifier: LGPL-2.1-or-later
"""MCP tools contributed by modules (PLAN-028): the registration hook.

A module listed in `MODULES` adds MCP tools without touching `mcp.py`, `session.py` or the GUI host. It defines

    TOOLS = [(name, description, properties, required), ...]   # the `mcp.TOOLS` row shape
    def run(ctx, tool, args) -> dict                           # one call; `ctx` is a `ToolContext`
    def validate(tool, args) -> None                           # optional: value checks beyond the schema
    def reply_seconds(tool, args) -> float                     # optional: extra seconds a call may wait

and its tools appear in `tools/list`, are checked against their schema, and run through `ctx`:

- `ctx.command(operation_id, params)`: one facade command as the agent (one undo step, a revision), on the
  document's owner thread when a GUI session is attached;
- `ctx.read(fn)`: `fn(facade)` on the owner thread, for reads (`Facade.parameters()` ...);
- `ctx.gui(target, args)`: a GUI-only action, through the GUI bridge (`Gui/agent_session.py`) into the code the
  GUI's own button runs. `target` is ``"module:function"`` of the FoamCAD GUI package, called as
  ``function(document, args)`` on the GUI thread; headless there is no GUI, so it is refused with why.

A parity lane adds its tools by writing its module (its name is already listed below); nothing else changes. A
listed module that does not exist yet is skipped; one that exists but does not import, or breaks the contract,
fails loudly (`Test/test_p28_mcp_tools.py` checks every listed module).
"""
from __future__ import annotations

import importlib
import importlib.util
import threading
import time
import uuid
from typing import Any, Callable

from .errors import CadApiError, ErrorCode

#: The contributing modules (in `foamcad.agent`), in tools/list order. One line per module.
MODULES = (
    "param_tools",      # PLAN-028 PS-1: parameter sliders
    "scene_tools",      # PLAN-028 MCP lane: grid, scene preferences, GUI-only scene actions
    "scene_pa_tools",   # PLAN-028 parity lane PA: gizmos, lights, navigation
    "scene_pb_tools",   # PLAN-028 parity lane PB: panels, preferences, scene, other
    "scene_pc_tools",   # PLAN-028 parity lane PC: grid, textures, turntable, ao, capture, catcher, shadows
    "show_steps",       # BUG-5244: show steps made by a connected program, follow the agent
)

_LOADED: list[tuple[Any, ...]] = []


def _modules() -> list[Any]:
    if not _LOADED:
        found = []
        for name in MODULES:
            qualified = f"{__package__}.{name}"
            if importlib.util.find_spec(qualified) is None:
                continue  # a parity lane's module not written yet
            module = importlib.import_module(qualified)
            if not isinstance(getattr(module, "TOOLS", None), list) or not callable(getattr(module, "run", None)):
                raise TypeError(f"{qualified} must define TOOLS (a list of tool rows) and run(ctx, tool, args)")
            found.append(module)
        _LOADED.append(tuple(found))
    return list(_LOADED[0])


def tools() -> list[tuple]:
    """Every contributed tool row, in `MODULES` order. A name used twice is refused."""
    rows, seen = [], set()
    for module in _modules():
        for row in module.TOOLS:
            if row[0] in seen:
                raise ValueError(f"MCP tool {row[0]!r} is contributed twice ({module.__name__})")
            seen.add(row[0])
            rows.append(row)
    return rows


def names() -> tuple[str, ...]:
    return tuple(row[0] for row in tools())


def owner(tool: str) -> Any:
    """The module that contributes `tool`."""
    for module in _modules():
        if any(row[0] == tool for row in module.TOOLS):
            return module
    raise CadApiError(ErrorCode.INVALID_INPUT, f"unknown tool {tool!r}")


def _row(tool: str) -> tuple:
    return next(row for row in owner(tool).TOOLS if row[0] == tool)


def validate(tool: str, args: Any) -> dict:
    """The schema checks every client gets (types, enums, required, unknown keys), then the module's own."""
    row = _row(tool)
    if not isinstance(args, dict):
        raise CadApiError(ErrorCode.INVALID_INPUT, f"{tool} arguments must be an object")
    unknown = sorted(set(args) - set(row[2]))
    if unknown:
        raise CadApiError(ErrorCode.INVALID_INPUT,
                          f"{tool} does not accept {', '.join(unknown)}; it takes {', '.join(row[2])}")
    for key, spec in row[2].items():
        if key not in args:
            continue
        if spec.get("type") == "boolean" and not isinstance(args[key], bool):
            raise CadApiError(ErrorCode.INVALID_INPUT, f"{key} must be true or false")
        if "enum" in spec and args[key] not in spec["enum"]:
            raise CadApiError(ErrorCode.INVALID_INPUT, f"{key} must be one of {', '.join(map(str, spec['enum']))}")
    missing = [key for key in (row[3] if len(row) > 3 else ()) if key not in args]
    if missing:
        raise CadApiError(ErrorCode.INVALID_INPUT, f"{tool} needs {', '.join(missing)}")
    check = getattr(owner(tool), "validate", None)
    if callable(check):
        check(tool, args)
    return args


def reply_seconds(tool: str, args: dict) -> float:
    """Extra seconds the client waits for a call that waits on the GUI (a range preview); 0 for the rest."""
    try:
        extra = getattr(owner(tool), "reply_seconds", None)
        return float(extra(tool, args)) if callable(extra) else 0.0
    except Exception:  # noqa: BLE001 - an unknown tool or bad args: the call is refused anyway
        return 0.0


def run(ctx: "ToolContext", tool: str, args: dict) -> dict:
    validate(tool, args)
    value = owner(tool).run(ctx, tool, args)
    return {**value, "tool": tool}


# --------------------------------------------------------------------------------------------- contexts


def _artifacts(items) -> list[dict]:
    out = []
    for item in items or ():
        if isinstance(item, dict):
            out.append({"kind": item.get("kind"), "payload": item.get("payload") or {}})
        else:
            out.append({"kind": getattr(item, "kind", ""), "payload": getattr(item, "payload", None) or {}})
    return out


class ToolContext:
    """What a contributed tool may do. `live` is True in a GUI session (a 3D view and a GUI bridge)."""

    live = False

    def command(self, operation_id: str, params: dict) -> dict:  # pragma: no cover - interface
        raise NotImplementedError

    def read(self, fn: Callable[[Any], Any]) -> Any:  # pragma: no cover - interface
        raise NotImplementedError

    def gui(self, target: str, args: dict | None = None) -> dict:
        raise CadApiError(ErrorCode.UNSUPPORTED_OPERATION,
                          f"{target.partition(':')[2] or target} is a FoamCAD GUI action and needs a GUI session; "
                          "this session is headless (call session_list, then session_attach)")

    def can_wait(self) -> bool:
        """Whether this call may wait for the GUI (it is not running on the GUI thread itself)."""
        return False

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)


class HeadlessContext(ToolContext):
    """A server with no GUI: commands go to its own Facade as the agent, as `view_capture`'s headless render."""

    def __init__(self, facade: Any) -> None:
        self.facade = facade

    def command(self, operation_id: str, params: dict) -> dict:
        from ..facade import Actor, Command, Source

        result = self.facade.execute(Command(command_id=operation_id, actor=Actor.AGENT, source=Source.API,
                                             expected_revision=self.facade.head, idempotency_key=str(uuid.uuid4()),
                                             params=params))
        return {"ok": bool(result.succeeded or result.needs_review), "operation": operation_id,
                "status": getattr(result.status, "value", str(result.status)), "message": result.message or "",
                "revision": str(self.facade.head), "warnings": list(result.warnings or ()),
                "artifacts": _artifacts(result.artifacts)}

    def read(self, fn: Callable[[Any], Any]) -> Any:
        return fn(self.facade)


class LiveContext(ToolContext):
    """An attached session (`SessionService`): commands and reads on the owner thread, GUI actions through its
    `gui_bridge` (`live` when the GUI host set one)."""

    def __init__(self, service: Any) -> None:
        self.service = service
        self.live = getattr(service, "gui_bridge", None) is not None

    def command(self, operation_id: str, params: dict) -> dict:
        from .protocol import ApiRequest

        service = self.service
        response = service.execute_command(ApiRequest(operation_id, params, expected_revision=str(service.facade.head),
                                                      session_id=service.session_id))
        # BUG-4768: a change that asks for review landed, as `HeadlessContext` has it (`response.ok` is False for it)
        return {"ok": bool(response.ok or response.status == "REQUIRES_REVIEW"), "operation": operation_id, "status": str(response.status),
                "message": response.message or "", "revision": response.after_revision,
                "warnings": list(getattr(response, "warnings", None) or ()),
                "artifacts": _artifacts(getattr(response, "artifacts", None))}

    def read(self, fn: Callable[[Any], Any]) -> Any:
        return self.service._on_owner(lambda: fn(self.service.facade))  # noqa: SLF001 - the service's own hop

    def gui(self, target: str, args: dict | None = None) -> dict:
        bridge = getattr(self.service, "gui_bridge", None)
        if bridge is None:
            return super().gui(target, args)
        return self.service._on_owner(lambda: bridge(target, dict(args or {})))  # noqa: SLF001

    def can_wait(self) -> bool:
        return self.service._on_owner(threading.get_ident) != threading.get_ident()  # noqa: SLF001


__all__ = ["HeadlessContext", "LiveContext", "MODULES", "ToolContext", "names", "owner", "reply_seconds", "run",
           "tools", "validate"]
