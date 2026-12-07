# SPDX-License-Identifier: LGPL-2.1-or-later
"""The `param_slider` MCP tool: the Parameters panel's sliders and range preview (PLAN-028 PS-1).

    list            every parameter with its control (slider, spin box or none and why), range, step and stops
    begin           open a live edit over parameters (PARAM.EDIT.BEGIN); returns its token
    set             with token: one tick of the edit (PARAM.REGENERATE coalesce=token), the model follows and the
                    edit stays one undo step; without token: one PARAM.REGENERATE (one undo step), as a released
                    slider or a keyboard step commits
    commit          keep the edit as ONE undo step (PARAM.EDIT.COMMIT)
    cancel          put the values at begin back, and the model with them; no undo step (PARAM.EDIT.CANCEL)
    preview         range preview (GUI): each parameter Minimum..Maximum in steps through the preview worker,
                    optionally saving a PNG per frame; the model and the undo stack do not change
    preview_status  how far a running preview is
    preview_stop    stop it, as Esc does

The values a slider can stop on are `foamcad.param.slider`'s (the same maths the GUI cell uses): `set` snaps to
them unless snap=false (a typed value). A refused tick (out of range, a rebuild that fails) leaves the model at
the last good value and the edit open, as a drag goes on after a red cell. The GUI drag previews its ticks on a
worker replica and commits once on release; this tool's ticks rebuild the document inside the edit's one undo
group (the PARAM.EDIT.* path PS-1 built for API clients), so the end states are the same: commit is one Ctrl+Z,
cancel leaves nothing.
"""
from __future__ import annotations

import math
import os
import time
from typing import Any

from ..param import slider as _slider
from .errors import CadApiError, ErrorCode

TOOL = "param_slider"
ACTIONS = ("list", "begin", "set", "commit", "cancel", "preview", "preview_status", "preview_stop")
#: GUI bridge targets (Gui/agent_scene_tools.py), the code the Parameters panel's buttons run.
GUI_PREVIEW, GUI_PREVIEW_STATUS, GUI_PREVIEW_STOP = ("agent_scene_tools:range_preview",
                                                    "agent_scene_tools:range_preview_status",
                                                    "agent_scene_tools:range_preview_stop")
MAX_PREVIEW_STEPS = 200  # the panel's steps spin box
PREVIEW_TIMEOUT_S, MAX_TIMEOUT_S = 300.0, 3600.0
#: Canonical unit of a stored value per dimension (Gui/commands_param.UNITS_BY_DIMENSION's first entries).
CANONICAL_UNITS = {"length": "mm", "angle": "deg", "area": "mm2", "volume": "mm3"}

_NAMES = {"type": "array", "items": {"type": "string"}}
TOOLS = [
    (TOOL, "The Parameters panel's sliders (PLAN-028). list: each parameter's control (slider over Minimum.."
     "Maximum, a spin box for an integer, or none and why), value, range, step and number of stops. begin: open "
     "a live edit over parameters (PARAM.EDIT.BEGIN), returns token. set: values {export_name: number in the "
     "parameter's canonical unit (mm, deg)}; with token each call is one tick of the edit and the model follows, "
     "without token it is one PARAM.REGENERATE and one undo step (a released slider); values snap to the "
     "slider's stops unless snap=false; a refused value leaves the model at the last good one and the edit open. "
     "commit: the whole edit is ONE undo step. cancel: the values at begin and the model come back, no undo step. "
     "preview (GUI only): range preview, each parameter Minimum..Maximum in steps through the background preview "
     "worker, optionally a PNG per frame into directory; the model and the undo stack do not change; "
     "preview_status / preview_stop (as Esc)",
     {"action": {"type": "string", "enum": list(ACTIONS), "description": "What to do"},
      "parameters": {**_NAMES, "description": "list / begin / preview: export names (default every one; begin "
                                              "needs them)"},
      "label": {"type": "string", "description": "begin: the undo step's name (default 'Drag <parameter>')"},
      "token": {"type": "string", "description": "set / commit / cancel: the token begin returned"},
      "values": {"type": "object", "description": "set: {export_name: number} in the canonical unit; an integer "
                                                  "parameter takes a whole number"},
      "snap": {"type": "boolean", "description": "set: snap to the slider's stops (default true; false sends the "
                                                "number as typed)"},
      "steps": {"type": "integer", "description": f"preview: steps Minimum..Maximum, 1..{MAX_PREVIEW_STEPS} "
                                                  f"(default {_slider.PREVIEW_STEPS})"},
      "directory": {"type": "string", "description": "preview: existing folder (absolute) for one PNG per frame "
                                                    "(<export_name>_<n>.png); default none saved"},
      "wait": {"type": "boolean", "description": "preview: wait until it ends (default true)"},
      "timeout_s": {"type": "number", "description": f"preview with wait: give up waiting after this many seconds "
                                                     f"(default {PREVIEW_TIMEOUT_S:g}, at most {MAX_TIMEOUT_S:g}); "
                                                     "the preview goes on"}},
     ("action",)),
]

_ALLOWED = {"list": {"parameters"}, "begin": {"parameters", "label"}, "set": {"token", "values", "snap"},
            "commit": {"token"}, "cancel": {"token"},
            "preview": {"parameters", "steps", "directory", "wait", "timeout_s"},
            "preview_status": set(), "preview_stop": set()}


def _refuse(text: str, code: ErrorCode = ErrorCode.INVALID_INPUT) -> None:
    raise CadApiError(code, text)


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def validate(tool: str, args: dict) -> None:
    action = args["action"]
    extra = sorted(set(args) - _ALLOWED[action] - {"action"})
    if extra:
        _refuse(f"action={action} does not take {', '.join(extra)}")
    names = args.get("parameters")
    if names is not None and not (isinstance(names, list) and names
                                  and all(isinstance(n, str) and n.strip() for n in names)):
        _refuse("parameters must name one or more parameters (export names)")
    if action == "begin" and names is None:
        _refuse("action=begin needs parameters (the ones the edit moves)")
    if action in ("commit", "cancel") and not (isinstance(args.get("token"), str) and args["token"].strip()):
        _refuse(f"action={action} needs token (begin returned it)")
    if "token" in args and not (isinstance(args["token"], str) and args["token"].strip()):
        _refuse("token must be the string begin returned")
    if action == "set":
        values = args.get("values")
        if not (isinstance(values, dict) and values):
            _refuse("action=set needs values {export_name: number}")
        bad = sorted(str(k) for k, v in values.items() if not _number(v))
        if bad:
            _refuse(f"values must be finite numbers; {', '.join(bad)} is not")
    if "steps" in args:
        steps = args["steps"]
        if isinstance(steps, bool) or not isinstance(steps, int) or not 1 <= steps <= MAX_PREVIEW_STEPS:
            _refuse(f"steps must be a whole number in 1..{MAX_PREVIEW_STEPS}")
    if "directory" in args:
        folder = args["directory"]
        if not (isinstance(folder, str) and os.path.isabs(folder)):
            _refuse("directory must be an absolute path of an existing folder")
    if "timeout_s" in args and not (_number(args["timeout_s"]) and 0 < args["timeout_s"] <= MAX_TIMEOUT_S):
        _refuse(f"timeout_s must be a number in (0, {MAX_TIMEOUT_S:g}]")
    if "timeout_s" in args and args.get("wait") is False:
        _refuse("timeout_s is how long wait waits; do not pass it with wait=false")


def reply_seconds(tool: str, args: dict) -> float:
    if args.get("action") == "preview" and args.get("wait", True):
        return float(args.get("timeout_s", PREVIEW_TIMEOUT_S))
    return 0.0


# --------------------------------------------------------------------------------------------- the rows


def canonical_unit(row: dict) -> str:
    return CANONICAL_UNITS.get(str(row.get("dimension") or ""), "")


def slider_row(row: dict) -> dict:
    """One parameter as the Parameters panel shows it: its control, range, step and stops."""
    control, reason = _slider.control_for(row)
    out = {key: row.get(key) for key in ("export_name", "display_name", "type", "value", "minimum", "maximum",
                                        "formula")}
    out.update(unit=canonical_unit(row), control=control, reason=reason)
    if control == _slider.SLIDER:
        scale = _slider.slider_scale(row["minimum"], row["maximum"])
        out.update(step=scale.step, positions=scale.count, decimals=scale.decimals)
    elif control == _slider.SPIN:
        low, high = math.ceil(float(row["minimum"])), math.floor(float(row["maximum"]))
        out.update(step=1, positions=int(high - low + 1), decimals=0)
    return out


def snapped(row: dict, value: float) -> float | int:
    """The stop the slider (or spin box) would land on nearest `value`."""
    control, reason = _slider.control_for(row)
    if control == _slider.NONE:
        _refuse(f"{row.get('export_name')}: {reason}")
    if control == _slider.SPIN:
        low, high = math.ceil(float(row["minimum"])), math.floor(float(row["maximum"]))
        return int(min(max(round(value), low), high))
    scale = _slider.slider_scale(row["minimum"], row["maximum"])
    return scale.value_at(scale.index_of(value))


def payload(row: dict, value: Any) -> Any:
    """The value as `PARAM.REGENERATE` takes it (Gui/commands_param.value_payload): a Quantity in the canonical
    unit for a dimensional one, a whole number for an integer one."""
    from ..facade import Quantity

    kind = str(row.get("type", "continuous"))
    if kind == "integer":
        if not float(value).is_integer():
            _refuse(f"{row.get('export_name')} is an integer parameter; {value!r} is not a whole number")
        return int(value)
    return Quantity(float(value), canonical_unit(row))


def _rows(ctx) -> list[dict]:
    return list(ctx.read(lambda facade: facade.parameters()) or [])


def _named(rows: list[dict], names) -> list[dict]:
    if names is None:
        return rows
    by_name = {}
    for row in rows:
        for key in ("export_name", "display_name", "param_id"):
            if row.get(key):
                by_name.setdefault(str(row[key]), row)
    missing = [n for n in names if n not in by_name]
    if missing:
        _refuse(f"no parameter named {', '.join(missing)}; list shows the export names",
                ErrorCode.MISSING_REFERENCE)
    return [by_name[n] for n in names]


def _payload_of(result: dict, kind: str) -> dict | None:
    return next((a["payload"] for a in result.get("artifacts", ()) if a.get("kind") == kind), None)


def _open_edit(facade) -> dict | None:
    from ..param import edit

    session = edit.session(facade)
    return session.summary() if session is not None else None


def _command(ctx, operation_id: str, params: dict, refusals_are_answers: bool = False) -> dict:
    result = ctx.command(operation_id, params)
    if not result["ok"] and not refusals_are_answers:
        _refuse(result["message"] or f"{operation_id} {result['status']}")
    return result


# --------------------------------------------------------------------------------------------- the tool


def run(ctx, tool: str, args: dict) -> dict:
    action = args["action"]
    if action == "list":
        rows = [slider_row(row) for row in _named(_rows(ctx), args.get("parameters"))]
        return {"action": action, "parameters": rows, "edit": ctx.read(_open_edit),
                "preview_steps": _slider.PREVIEW_STEPS, "tick_interval_s": _slider.TICK_INTERVAL_S}
    if action == "begin":
        params = {"parameters": list(args["parameters"]), **({"label": args["label"]} if "label" in args else {})}
        result = _command(ctx, "PARAM.EDIT.BEGIN", params)
        edit = _payload_of(result, "parameter_edit") or {}
        return {"action": action, "token": edit.get("token"), "edit": edit, "message": result["message"],
                "revision": result["revision"]}
    if action in ("commit", "cancel"):
        operation = "PARAM.EDIT.COMMIT" if action == "commit" else "PARAM.EDIT.CANCEL"
        result = _command(ctx, operation, {"token": args["token"]})
        return {"action": action, "operation": operation, "edit": _payload_of(result, "parameter_edit"),
                "message": result["message"], "revision": result["revision"], "committed": action == "commit"}
    if action == "set":
        return _set(ctx, args)
    return _preview(ctx, action, args)


def _set(ctx, args: dict) -> dict:
    named = _named(_rows(ctx), list(args["values"]))
    if len({row["export_name"] for row in named}) != len(named):
        _refuse("values names one parameter twice")
    by_asked = dict(zip(args["values"], named))
    sent, point = {}, {}
    for asked, value in args["values"].items():
        row = by_asked[asked]
        number = snapped(row, value) if args.get("snap", True) else value
        sent[row["export_name"]] = number
        point[row["export_name"]] = payload(row, number)
    token = args.get("token")
    params = {"values": point, **({"coalesce": token} if token else {})}
    result = _command(ctx, "PARAM.REGENERATE", params, refusals_are_answers=bool(token))
    out = {"action": "set", "operation": "PARAM.REGENERATE", "values": sent, "accepted": result["ok"],
           "message": result["message"], "revision": result["revision"]}
    if token:
        tick = _payload_of(result, "parameter_edit_tick")
        refused = _payload_of(result, "parameter_edit_refused")
        out.update(token=token, tick=tick, refused=refused, coalesced=True)
        if not result["ok"] and refused is None:  # not a tick refusal: a bad token, an edit not open
            _refuse(result["message"] or "PARAM.REGENERATE refused")
    else:
        out["undo_step"] = result["ok"]
    return out


def _preview(ctx, action: str, args: dict) -> dict:
    if action == "preview_status":
        return {"action": action, **ctx.gui(GUI_PREVIEW_STATUS, {})}
    if action == "preview_stop":
        return {"action": action, **ctx.gui(GUI_PREVIEW_STOP, {})}
    if not ctx.live:
        _refuse("a range preview draws its frames in a FoamCAD 3D view through the background preview worker; "
                "this session is headless (attach to a GUI session, or step the values with begin / set / cancel)",
                ErrorCode.UNSUPPORTED_OPERATION)
    folder = args.get("directory")
    if folder is not None and not os.path.isdir(folder):
        _refuse(f"directory {folder!r} is not an existing folder")
    rows = _named(_rows(ctx), args.get("parameters"))
    names = [row["export_name"] for row in rows if _slider.control_for(row)[0] != _slider.NONE]
    if not names:
        _refuse("no parameter with a range to preview (list shows why each has no slider)")
    started = ctx.gui(GUI_PREVIEW, {"parameters": names, "steps": args.get("steps", _slider.PREVIEW_STEPS),
                                    "directory": folder})
    out = {"action": action, "parameters": names, **started}
    if not args.get("wait", True) or started.get("done"):
        return out
    if not ctx.can_wait():
        return {**out, "waited": False, "note": "called on the GUI thread, which cannot wait for its own frames; "
                                                "poll preview_status"}
    limit = time.monotonic() + float(args.get("timeout_s", PREVIEW_TIMEOUT_S))
    state = started
    while not state.get("done") and time.monotonic() < limit:
        ctx.sleep(0.1)
        state = ctx.gui(GUI_PREVIEW_STATUS, {})
    return {**out, **state, "waited": True, "timed_out": not state.get("done")}


__all__ = ["ACTIONS", "TOOL", "TOOLS", "payload", "reply_seconds", "run", "slider_row", "snapped", "validate"]
