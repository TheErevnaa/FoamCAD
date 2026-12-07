# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-028 MCP tools for the rest of Display › Scene (registered through `tool_hooks`).

- `scene_grid`: Display › Scene › Dynamic Grid -- its fields, Fit to model and Remove grid: one CAD.SCENE.GRID.SET,
  one undo step, as the panel's Done / Fit / Remove buttons; works headless too.
- `scene_preferences`: the Scene section of the FoamCAD preferences (the GUI rows and the default scene of new
  documents, with Use the current scene / Factory defaults). User preferences, not the model: GUI session only.
- `scene_gui`: what only the GUI holds: Turntable (live) start / stop, selecting a light (its gizmo and floating
  light card) and the card's Pin. GUI session only.

The GUI-only actions run `Gui/agent_scene_tools.py` through the session's GUI bridge, which calls the code the
GUI's own controls run.
"""
from __future__ import annotations

from typing import Any

from ..scene import model as _scene
from .errors import CadApiError, ErrorCode
from .view_tools import _scene_schema

GRID_TOOL, PREFERENCES_TOOL, GUI_TOOL = "scene_grid", "scene_preferences", "scene_gui"
GUI_PREFERENCES_TARGET = "agent_scene_tools:scene_preferences"
GUI_SCENE_TARGET = "agent_scene_tools:scene_gui"

PREFERENCE_ACTIONS = ("get", "set", "use_current", "factory")
GUI_ACTIONS = ("turntable_start", "turntable_stop", "turntable_status", "select_light", "card_pin", "card_unpin",
               "card_state")
_LIGHT_ACTIONS = ("select_light", "card_pin")

_GRID_KEYS = {f.key: _scene_schema(f) for f in _scene.GRID_FIELDS}
# PLAN-028 PC (GR02, GR25): a fixed grid's Placement, several grids per document (grid / add) and their list.
_GRID_KEYS["placement"] = {"type": "object", "description": "Placement of a grid that does not follow the model "
                           "(dynamic false): {base: [x, y, z] mm, axis: [x, y, z] + angle deg, or rotation "
                           "[q0, q1, q2, q3]}; base z is the panel's Height"}
_GRID_PC_KEYS = {
    "grid": {"type": "string", "description": "The grid to change or remove, by name (from list); default the first"},
    "add": {"type": "boolean", "description": "A new grid (the panel's Add grid), fitted to the visible model"},
    "list": {"type": "boolean", "description": "The document's grids and their fields; takes no other key"},
}
_GRID_COMMAND_KEYS = ("fit", "remove", *_GRID_PC_KEYS)
#: preference key -> (JSON type, enum or None): the GUI rows (model.GUI_PREFERENCES) and the default scene
_PREFERENCE_TYPES = {"FloatingLightCard": ("boolean", None), "ShowGizmos": ("boolean", None),
                     "GizmoSize": ("string", tuple(_scene.GIZMO_SIZES)), "SnapTarget": ("boolean", None),
                     "TextureTileSize": ("number", None)}
_SCENE_PREFERENCES = {f.name: f for f in _scene.SCENE_FIELDS}


def preference_keys() -> tuple[str, ...]:
    """Every key `scene_preferences` sets: the Scene section's GUI rows, then the default scene's properties."""
    return (*_PREFERENCE_TYPES, *_SCENE_PREFERENCES)


def _refuse(message: str) -> None:
    raise CadApiError(ErrorCode.INVALID_INPUT, message)


TOOLS = [
    (GRID_TOOL, "Dynamic grid of the document (Display › Scene › Dynamic Grid): size, spacing, colours, style "
     "(grid or compass rose), follow the lowest point of the visible model, ground plane. fit: size and spacing "
     "from the visible model (Fit to model); remove: delete the grid (Remove grid), alone. One "
     "CAD.SCENE.GRID.SET command, one undo step, saved with the file; made on first use. A document can hold "
     "several grids: add makes another, grid names the one to change or remove, list shows them",
     {**_GRID_KEYS, **_GRID_PC_KEYS,
      "fit": {"type": "boolean", "description": "Size and spacing from the visible model (the panel's Fit to model)"},
      "remove": {"type": "boolean", "description": "Delete the grid (Remove grid); takes no other key"}},
     ()),
    (PREFERENCES_TOOL, "Scene preferences (Preferences › FoamCAD › Scene), live GUI session only: get them; set "
     "some (values: the GUI keys FloatingLightCard, ShowGizmos, GizmoSize S/M/L, SnapTarget, TextureTileSize mm, "
     "and the default scene of new documents by property name, ShadowDarkness ...); use_current: the default "
     "scene from this document's scene settings (Use the current scene); factory: FoamCAD's own defaults "
     "(Factory defaults). Saved at once, as OK on the page; the gizmos and light card follow",
     {"action": {"type": "string", "enum": list(PREFERENCE_ACTIONS), "description": "What to do"},
      "values": {"type": "object", "description": "set: {preference key: value}"}},
     ("action",)),
    (GUI_TOOL, "GUI-only scene controls of the attached live view: turntable_start / turntable_stop / "
     "turntable_status (Display › Scene › Turntable (live): the view spins round the model, Esc stops it; "
     "nothing is stored), select_light (selects it: its gizmo and the floating light card show), card_pin / "
     "card_unpin (the light card's Pin: the card stays on that light when the selection changes), card_state. "
     "Light changes themselves are scene_light (one undo step each)",
     {"action": {"type": "string", "enum": list(GUI_ACTIONS), "description": "What to do"},
      "light": {"type": "string", "description": "select_light / card_pin: the light's name or label"}},
     ("action",)),
]


def _validate_preferences(args: dict) -> None:
    action = args["action"]
    if (action == "set") != ("values" in args):
        _refuse("values goes with action=set, and action=set needs it")
    if action != "set":
        return
    values = args["values"]
    if not isinstance(values, dict) or not values:
        _refuse("values must map one or more preference keys to values")
    for key, value in values.items():
        if key in _PREFERENCE_TYPES:
            kind, choices = _PREFERENCE_TYPES[key]
            ok = (isinstance(value, bool) if kind == "boolean" else value in choices if choices else
                  isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0)
            if not ok:
                _refuse(f"{key} must be " + ("true or false" if kind == "boolean" else
                                             ", ".join(choices) if choices else "a number of mm, 0 or more"))
        elif key in _SCENE_PREFERENCES:
            field = _SCENE_PREFERENCES[key]
            try:
                _scene.validate((field,), {field.key: value})
            except _scene.SceneError as exc:
                _refuse(f"{key}: {exc}")
        else:
            _refuse(f"unknown preference {key!r}; the keys are {', '.join(preference_keys())}")


def validate(tool: str, args: dict) -> None:
    if tool == GRID_TOOL:
        if not args:
            _refuse("scene_grid needs at least one setting, fit or remove")
        if args.get("remove") and set(args) - {"remove", "grid"}:
            _refuse("remove deletes the grid; do not combine it with settings or fit")
        for key in ("remove", "add", "list"):  # PLAN-028 PC: add / list as remove
            if key in args and not args[key]:
                _refuse(f"{key}: pass true, or leave it out")
        if args.get("list") and len(args) > 1:
            _refuse("list shows the grids; do not combine it with anything else")
        if args.get("add") and "grid" in args:
            _refuse("add makes a new grid; grid names an existing one: give one of them")
        if "grid" in args and not (isinstance(args["grid"], str) and args["grid"].strip()):
            _refuse("grid: the grid's name (from list)")
        try:
            _scene.validate(_scene.GRID_FIELDS, {k: v for k, v in args.items() if k not in _GRID_COMMAND_KEYS})
        except _scene.SceneError as exc:
            _refuse(str(exc))
    elif tool == PREFERENCES_TOOL:
        _validate_preferences(args)
    elif tool == GUI_TOOL:
        light = args.get("light")
        if args["action"] in _LIGHT_ACTIONS:
            if not (isinstance(light, str) and light.strip()):
                _refuse(f"action={args['action']} needs light (its name or label)")
        elif "light" in args:
            _refuse(f"action={args['action']} does not take light")


def grid_params(args: dict) -> dict:
    """The CAD.SCENE.GRID.SET params of one scene_grid call (the panel's Done / Fit to model / Remove grid)."""
    return {k: v for k, v in args.items() if not (k == "fit" and not v)}


def _grids(facade: Any) -> dict:
    """PLAN-028 PC (GR25): the document's grids as the facade reports them after each grid change."""
    from ..scene import handlers  # noqa: PLC0415

    doc = getattr(facade, "document", None)
    rows = handlers.scene_state(doc)["grids"] if doc is not None else []
    return {"grids": [{k: list(v) if isinstance(v, tuple) else v for k, v in row.items()} for row in rows]}


def run(ctx: Any, tool: str, args: dict) -> dict:
    if tool == GRID_TOOL:
        if args.get("list"):  # PLAN-028 PC (GR25)
            return {"ok": True, **ctx.read(_grids)}
        return ctx.command(_scene.OP_GRID_SET, grid_params(args))
    target = GUI_PREFERENCES_TARGET if tool == PREFERENCES_TOOL else GUI_SCENE_TARGET
    return {"ok": True, **ctx.gui(target, args)}  # headless: refused with why


__all__ = ["GRID_TOOL", "GUI_ACTIONS", "GUI_TOOL", "PREFERENCES_TOOL", "PREFERENCE_ACTIONS", "TOOLS", "grid_params",
           "preference_keys", "run", "validate"]
