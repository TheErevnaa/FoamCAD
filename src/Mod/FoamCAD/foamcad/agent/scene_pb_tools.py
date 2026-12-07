# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-028 parity lane PB: MCP tools for the scene, panel, preference and appearance rows (via `tool_hooks`).

- `scene_populate`: the new-document scene (SC19): CAD.SCENE.ENSURE with ``populate`` and the keys that
  override the preferences (rig, grid, ground plane, grid style, the effect switches). One command, one undo
  step; works headless too.
- `appearance_view_style`: the Appearance form's view-style rows (AP03-AP10): shininess, display mode,
  lighting, draw style, point colour and point size, with the colour presets named. One CAD.APPEARANCE.SET.
- `scene_pb_preferences`: the PB rows of Preferences > FoamCAD (AutoScene, StartRig, AutoGrid ..., FontScale,
  the floating property view's keys). User preferences: GUI session only; the floating panel follows at once.
- `scene_pb_gui`: what only the GUI holds: the floating property view (on / off / mode / state), the Scene
  Settings panel (open, its chips, close) and the one-time import of the reference add-on's settings. GUI
  session only, through `Gui/agent_scene_pb.py`. The light card's quick actions and Close are lane PA's
  (`scene_pa_tools.scene_light_card`).
"""
from __future__ import annotations

from typing import Any

from ..cad import appearance_style as _style
from ..scene import model as _scene
from .errors import CadApiError, ErrorCode

POPULATE_TOOL, APPEARANCE_TOOL = "scene_populate", "appearance_view_style"
PREFERENCES_TOOL, GUI_TOOL = "scene_pb_preferences", "scene_pb_gui"
PREFERENCES_TARGET, GUI_TARGET = "agent_scene_pb:scene_pb_preferences", "agent_scene_pb:scene_pb_gui"

PREFERENCE_ACTIONS = ("get", "set", "factory")
GUI_ACTIONS = ("floating_on", "floating_off", "floating_mode", "floating_state", "scene_panel_open",
               "scene_panel_state", "scene_panel_close", "import_reference")

#: preference key -> (JSON type, choices or None, (minimum, maximum) or None)
PREFERENCE_TYPES = {
    "AutoScene": ("boolean", None, None), "StartRig": ("string", _scene.START_RIGS, None),
    "AutoGrid": ("boolean", None, None), "AutoGroundPlane": ("boolean", None, None),
    "AutoSceneOnOpen": ("boolean", None, None), "UserTextureDir": ("string", None, None),
    "DefGridStyle": ("string", _scene.GRID_STYLES, None), "FontScale": ("number", None, _scene.FONT_SCALE_RANGE),
    "FloatingPanel": ("boolean", None, None), "PanelVisibility": ("string", _scene.PANEL_VISIBILITIES, None),
    "AutoTask": ("boolean", None, None), "KeepOpenOnTask": ("boolean", None, None),
    "ShowOnSelection": ("boolean", None, None), "PanelAnimMs": ("integer", None, (0, 2000)),
    "PanelEasing": ("string", _scene.PANEL_EASINGS, None), "PanelGeometry": ("string", None, None),
    _scene.WARN_ADDON_KEY: ("boolean", None, None),
}

_COLOUR = {"type": ["string", "array"], "description": "'#RRGGBB' or [r, g, b]"}
TOOLS = [
    (POPULATE_TOOL, "The scene a new document starts with (Preferences > FoamCAD > New documents get a scene): "
     "the scene settings with shadows and ambient occlusion on, the StartRig lights and the dynamic grid. "
     "populate: fill every key not given from the preferences; rig None/Sun/Three-point/Studio; grid; "
     "ground_plane; grid_style; switches: the effect switches from the preferences (on by default). An existing "
     "grid is kept. One CAD.SCENE.ENSURE command, one undo step, saved with the file",
     {"populate": {"type": "boolean", "description": "Fill the keys not given from the preferences"},
      "rig": {"type": "string", "enum": list(_scene.START_RIGS), "description": "Lights to add ('None': none)"},
      "grid": {"type": "boolean", "description": "Add the dynamic grid when there is none"},
      "ground_plane": {"type": "boolean", "description": "The new grid's solid ground"},
      "grid_style": {"type": "string", "enum": list(_scene.GRID_STYLES), "description": "Style of the new grid"},
      "switches": {"type": "boolean", "description": "Shadows / AO / catcher from the preferences"}},
     ()),
    (APPEARANCE_TOOL, "View style of bodies (the Appearance form's Shininess, Display mode, Lighting and the "
     "Lines and points section): shininess 0..1, display_mode Flat Lines/Shaded/Wireframe/Points, lighting One "
     "side/Two side, draw_style Solid/Dashed/Dotted/Dashdot, point_color, point_size 1..12 px; preset names a "
     "colour of the form's swatches (shape: color, line: edge_color / point_color). One CAD.APPEARANCE.SET "
     "command, one undo step",
     {"objects": {"type": "array", "items": {"type": "string"}, "description": "Bodies, folders or components"},
      "shininess": {"type": "number", "description": "0 = matte, 1 = small sharp highlights"},
      "display_mode": {"type": "string", "enum": list(_style.DISPLAY_MODES), "description": "Display mode"},
      "lighting": {"type": "string", "enum": list(_style.LIGHTINGS), "description": "Lighting"},
      "draw_style": {"type": "string", "enum": list(_style.DRAW_STYLES), "description": "Line style"},
      "point_color": _COLOUR, "point_size": {"type": "number", "description": "Vertex size, px"},
      "color": _COLOUR, "edge_color": _COLOUR,
      "shape_preset": {"type": "integer", "description": "1..6: a colour swatch of the form, as color"},
      "line_preset": {"type": "integer", "description": "1..4: a line swatch, as edge_color"},
      "point_preset": {"type": "integer", "description": "1..4: a line swatch, as point_color"}},
     ("objects",)),
    (PREFERENCES_TOOL, "PB rows of Preferences > FoamCAD, live GUI session only: get them; set some (values: "
     + ", ".join(PREFERENCE_TYPES) + "); factory: FoamCAD's own values. Saved at once, as OK on the page; the "
     "floating property view follows",
     {"action": {"type": "string", "enum": list(PREFERENCE_ACTIONS), "description": "What to do"},
      "values": {"type": "object", "description": "set: {preference key: value}"}},
     ("action",)),
    (GUI_TOOL, "GUI-only panel controls of the attached live view: floating_on / floating_off / floating_mode "
     "(Fixed, Rolled up, Autohide) / floating_state (the floating property view), scene_panel_open / "
     "scene_panel_state / scene_panel_close (Scene Settings, its chips; close cancels), import_reference (the "
     "older add-on's stored settings into FoamCAD's, once)",
     {"action": {"type": "string", "enum": list(GUI_ACTIONS), "description": "What to do"},
      "mode": {"type": "string", "enum": list(_scene.PANEL_VISIBILITIES), "description": "floating_mode"}},
     ("action",)),
]


def _refuse(message: str) -> None:
    raise CadApiError(ErrorCode.INVALID_INPUT, message)


def _check_preference(key: str, value: Any) -> None:
    if key not in PREFERENCE_TYPES:
        _refuse(f"unknown preference {key!r}; the keys are {', '.join(PREFERENCE_TYPES)}")
    kind, choices, bounds = PREFERENCE_TYPES[key]
    if kind == "boolean":
        if not isinstance(value, bool):
            _refuse(f"{key} must be true or false")
    elif kind in ("number", "integer"):
        if isinstance(value, bool) or not isinstance(value, (int, float)) or (kind == "integer" and value != int(value)):
            _refuse(f"{key} must be a {'whole ' if kind == 'integer' else ''}number")
        if bounds and not bounds[0] <= value <= bounds[1]:
            _refuse(f"{key} must be {bounds[0]:g}..{bounds[1]:g}")
    elif not isinstance(value, str) or (choices and value not in choices):
        _refuse(f"{key} must be " + (", ".join(choices) if choices else "text"))


def _preset(index: Any, colours: tuple, name: str) -> str:
    if isinstance(index, bool) or not isinstance(index, int) or not 1 <= index <= len(colours):
        _refuse(f"{name} must be 1..{len(colours)}")
    return colours[index - 1]


def appearance_params(args: dict) -> dict:
    """The CAD.APPEARANCE.SET params of one appearance_view_style call (presets resolved to their colours)."""
    out = {k: v for k, v in args.items() if not k.endswith("_preset")}
    for key, target, colours in (("shape_preset", "color", _style.SHAPE_COLORS),
                                 ("line_preset", "edge_color", _style.LINE_COLORS),
                                 ("point_preset", "point_color", _style.LINE_COLORS)):
        if key in args:
            if target in args:
                _refuse(f"give {key} or {target}, not both")
            out[target] = _preset(args[key], colours, key)
    return out


def validate(tool: str, args: dict) -> None:
    if tool == POPULATE_TOOL:
        if not args:
            _refuse("scene_populate needs populate or at least one key (rig, grid, ground_plane, grid_style, "
                    "switches)")
    elif tool == APPEARANCE_TOOL:
        objects = args.get("objects")
        if not isinstance(objects, list) or not objects or not all(isinstance(o, str) and o for o in objects):
            _refuse("objects must list one or more object names")
        params = appearance_params(args)
        if len(params) == 1:
            _refuse("give at least one style key or preset")
        try:
            from ..cad.assembly_operations import _parse_color

            _style.check_view_style(params, _parse_color)
            for key in ("color", "edge_color"):
                if key in params and _parse_color(params[key]) is None:
                    _refuse(f"{key} {params[key]!r} is not '#RRGGBB' or [r, g, b]")
        except ValueError as exc:
            _refuse(str(exc))
        size = params.get("point_size")
        if size is not None and not 1 <= size <= 12:
            _refuse("point_size must be 1..12 px (the form's range)")
    elif tool == PREFERENCES_TOOL:
        action = args["action"]
        if (action == "set") != ("values" in args):
            _refuse("values goes with action=set, and action=set needs it")
        if action == "set":
            values = args["values"]
            if not isinstance(values, dict) or not values:
                _refuse("values must map one or more preference keys to values")
            for key, value in values.items():
                _check_preference(key, value)
    elif tool == GUI_TOOL:
        action = args["action"]
        wanted = action == "floating_mode"
        if wanted and "mode" not in args:
            _refuse(f"action={action} needs mode")
        if not wanted and "mode" in args:
            _refuse(f"action={action} does not take mode")


def populate_params(args: dict) -> dict:
    """The CAD.SCENE.ENSURE params of one scene_populate call."""
    return dict(args)


def run(ctx: Any, tool: str, args: dict) -> dict:
    if tool == POPULATE_TOOL:
        return ctx.command(_scene.OP_ENSURE, populate_params(args))
    if tool == APPEARANCE_TOOL:
        return ctx.command("CAD.APPEARANCE.SET", appearance_params(args))
    target = PREFERENCES_TARGET if tool == PREFERENCES_TOOL else GUI_TARGET
    return {"ok": True, **ctx.gui(target, args)}  # headless: refused with why


__all__ = ["APPEARANCE_TOOL", "GUI_ACTIONS", "GUI_TOOL", "POPULATE_TOOL", "PREFERENCES_TOOL", "PREFERENCE_TYPES",
           "TOOLS", "appearance_params", "populate_params", "run", "validate"]
