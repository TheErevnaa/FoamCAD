# SPDX-License-Identifier: LGPL-2.1-or-later
"""MCP tools of PLAN-028 parity lane PA (light gizmos, light card, light panel), registered through
`foamcad.agent.tool_hooks` (``TOOLS`` rows, ``validate``, ``run(ctx, tool, args)``).

* ``scene_light_action`` -- a light's quick action (the light card's and the light panel's buttons: Aim at the
  model, From the view, Above the model, At the camera, Morning / Noon / Evening) or a spot's aim as a compass
  direction and height. One CAD.SCENE.LIGHT.SET, one undo step; the params come from ``light_actions``, the
  same function the GUI buttons use. The actions that need the view (camera, looked-at point, the GUI's cached
  model box: nothing is measured here) read it through the GUI bridge; the presets and the aim work headless.
* ``scene_light_card`` -- GUI only: what a double-click on a light's badge or All options does (open_panel), the
  card's Close button (close) and what the card shows (state), through the GUI bridge
  (``Gui/agent_scene_pa_tools``). Commits nothing. Selecting a light and the card's Pin are ``scene_gui``.
"""

from __future__ import annotations

from typing import Any

from ..scene import light_actions as la
from ..scene import model as m
from .errors import CadApiError, ErrorCode

CARD_ACTIONS = ("open_panel", "close", "state")
VIEW_TARGET = "agent_scene_pa_tools:light_view"
CARD_TARGET = "agent_scene_pa_tools:light_card"
#: the actions that read the live view or the cached model box
VIEW_ACTIONS = (la.AIM_AT_MODEL, la.FROM_VIEW, la.ABOVE_MODEL, la.AT_CAMERA)
_LIGHT = {"type": "string", "description": "The light's name (FoamCADLight...) or label"}

TOOLS = [
    ("scene_light_action",
     "A quick action on one light, as the light card's buttons (Display › Scene): spot aim_at_model (target = the "
     "visible model's centre) or from_view; sun from_view or morning / noon / evening; point above_model or "
     "at_camera (the view actions need a live GUI session). Or aim a spot with aim_azimuth and aim_elevation (the "
     "compass direction it shines from and its height above the horizon, the light panel's Aim fields). One "
     "CAD.SCENE.LIGHT.SET command, one undo step, saved with the file",
     {"light": _LIGHT,
      "action": {"type": "string", "enum": list(la.ACTIONS), "description": "The quick action"},
      "aim_azimuth": {"type": "number", "description": "spot: compass direction it shines from, degrees 0..360"},
      "aim_elevation": {"type": "number", "description": "spot: height above the horizon, degrees -90..90"}},
     ("light",)),
    ("scene_light_card",
     "The light card and the light gizmo of the attached live GUI: open_panel (as a double-click on the light's "
     "badge, or All options: the light panel with every option), close (the card's Close: hidden until another "
     "light is selected), state (what the card shows: light, checked sun preset, quick actions, hint). Selecting "
     "a light and Pin are scene_gui. Changes only the GUI: no revision, no undo step",
     {"action": {"type": "string", "enum": list(CARD_ACTIONS), "description": "What to do"},
      "light": _LIGHT},
     ("action",)),
]
TOOL_NAMES = tuple(row[0] for row in TOOLS)


def _refuse(message: str) -> None:
    raise CadApiError(ErrorCode.INVALID_INPUT, message)


def _named(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def validate(tool: str, args: dict) -> None:
    """The checks beyond the schema (tool_hooks has checked enums, required and unknown keys)."""
    if tool == "scene_light_card":
        if args["action"] != "state" and not _named(args.get("light")):
            _refuse(f"scene_light_card {args['action']} needs light (its name or label)")
        return
    if not _named(args.get("light")):
        _refuse("scene_light_action needs light (its name or label)")
    aims = [k for k in ("aim_azimuth", "aim_elevation") if k in args]
    if ("action" in args) == bool(aims):
        _refuse("scene_light_action takes action, or aim_azimuth and aim_elevation (not both)")
    if len(aims) == 1:
        _refuse("aim a spot with both aim_azimuth and aim_elevation")
    for key, low, high in (("aim_azimuth", 0.0, 360.0), ("aim_elevation", -90.0, 90.0)):
        if key not in args:
            continue
        value = args[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not low <= float(value) <= high:
            _refuse(f"{key} must be a number {low:g}..{high:g}")


def command(args: dict, kind: str, values: dict, view: dict | None) -> tuple[str, dict]:
    """(operation id, params) of a scene_light_action call on a light of `kind` with properties `values`; `view`
    is the live view's read (view_direction, eye, target, scene_box). INVALID_INPUT when it cannot apply."""
    view = view or {}
    try:
        if "aim_azimuth" in args:
            params = la.aim_params(kind, args["aim_azimuth"], args["aim_elevation"])
        else:
            params = la.action_params(kind, args["action"], values, box=view.get("scene_box"), eye=view.get("eye"),
                                      view=view)
    except la.ActionError as exc:
        _refuse(f"{args.get('action', 'aim')}: {exc}")
    return m.OP_LIGHT_SET, {"light": args["light"], **params}


def run(ctx: Any, tool: str, args: dict) -> dict:
    if tool == "scene_light_card":
        return {"ok": True, "committed": False, **ctx.gui(CARD_TARGET, args)}  # headless: refused with why

    def read(facade):
        from ..scene import objects as so

        light = so.find_light(facade.document, args["light"])
        return None if light is None else (light.Name, str(light.Kind), so.read_properties(light, m.LIGHT_FIELDS))

    found = ctx.read(read)
    if found is None:
        raise CadApiError(ErrorCode.MISSING_REFERENCE, f"scene_light_action: no light {args['light']!r}")
    name, kind, values = found
    view = ctx.gui(VIEW_TARGET, {"light": name}) if args.get("action") in VIEW_ACTIONS else None
    operation_id, params = command(args, kind, values, view)
    return {**ctx.command(operation_id, params), "params": params}


__all__ = ["CARD_ACTIONS", "TOOLS", "TOOL_NAMES", "command", "run", "validate"]
