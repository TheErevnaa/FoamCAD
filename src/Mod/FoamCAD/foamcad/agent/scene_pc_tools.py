# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-028 parity lane PC: MCP tools for the controls the lane added (registered through `tool_hooks`).

- `scene_textures`: the Appearance texture gallery (TX16, TX19): list the choices (None, the generated gallery,
  the pictures of Your texture folder), apply one to objects (CAD.APPEARANCE.SET, one undo step; a folder
  picture by its label) and Default look (TX23). Your texture folder itself is the UserTextureDir row of
  `scene_pb_preferences`.
- `scene_spacemouse`: the SpaceMouse switches and options (SM01-SM05): get / set the locks, Rotate around
  selection and its options, No rotation while editing a sketch. Device settings, not the model: GUI session.

The lane's grid keys (several grids, a fixed grid's Placement: GR02, GR25) extend `scene_grid` in `scene_tools`.
The GUI-only actions run `Gui/agent_scene_pc_tools.py` through the session's GUI bridge, which calls the code
the GUI's own controls run.
"""
from __future__ import annotations

from typing import Any

from ..scene import model as _scene
from ..scene import textures as _textures
from .errors import CadApiError, ErrorCode

TEXTURES_TOOL, SPACEMOUSE_TOOL = "scene_textures", "scene_spacemouse"
PREFERENCES_TARGET = "agent_scene_pb:scene_pb_preferences"
SPACEMOUSE_TARGET = "agent_scene_pc_tools:spacemouse"

TEXTURE_ACTIONS = ("list", "apply", "default_look")
SPACEMOUSE_ACTIONS = ("get", "set")
#: scene_spacemouse values -> what the GUI switch is (Gui/spacemouse_services.state keys)
SPACEMOUSE_KEYS = ("lock_rotation", "lock_translation", "lock_horizon", "orbit_selection", "center_selection",
                   "lock_pan", "sketch_no_rotation")
APPEARANCE_OP = "CAD.APPEARANCE.SET"


def _refuse(message: str) -> None:
    raise CadApiError(ErrorCode.INVALID_INPUT, message)


TOOLS = [
    (TEXTURES_TOOL, "Textures of the Appearance form (Display › Appearance): list the choices (None, the "
     "generated gallery, the pictures of Your texture folder by label); apply one to objects (texture: a "
     "gallery name, a folder picture's label or an image path; tile_size mm, rotation deg, fit: tile size from "
     "the object), one CAD.APPEARANCE.SET, one undo step; default_look: the colour, lines and points a new body "
     "has and no texture. Your texture folder is scene_pb_preferences UserTextureDir",
     {"action": {"type": "string", "enum": list(TEXTURE_ACTIONS), "description": "What to do"},
      "objects": {"type": "array", "items": {"type": "string"}, "description": "apply / default_look: names"},
      "texture": {"type": "string", "description": "apply: gallery name, folder picture label or image path"},
      "tile_size": {"type": "number", "description": "apply: size of one repeat, mm"},
      "rotation": {"type": "number", "description": "apply: texture rotation, deg"},
      "fit": {"type": "boolean", "description": "apply: tile size from the object"},
      "folder": {"type": "string", "description": "list: a folder to read instead of UserTextureDir"}},
     ("action",)),
    (SPACEMOUSE_TOOL, "SpaceMouse switches of the attached GUI session (Display › Orient › Lock SpaceMouse "
     "Rotation and its menu, Preferences › FoamCAD SpaceMouse options): get them; set some (values: "
     "lock_rotation, lock_translation, lock_horizon, orbit_selection (rotate around the selection; sets the "
     "rotation mode Window center while on), center_selection, lock_pan, sketch_no_rotation -- each true or "
     "false). Built-in SpaceMouse support only; ignored when the 3Dconnexion driver is in control",
     {"action": {"type": "string", "enum": list(SPACEMOUSE_ACTIONS), "description": "What to do"},
      "values": {"type": "object", "description": "set: {switch: true | false}"}},
     ("action",)),
]


def _only(tool: str, args: dict, allowed: tuple) -> None:
    extra = sorted(set(args) - {"action", *allowed})
    if extra:
        _refuse(f"{tool} action={args['action']} does not take {', '.join(extra)}")


def _validate_textures(args: dict) -> None:
    action = args["action"]
    allowed = {"list": ("folder",), "apply": ("objects", "texture", "tile_size", "rotation", "fit"),
               "default_look": ("objects",)}
    _only(TEXTURES_TOOL, args, allowed[action])
    if action in ("apply", "default_look"):
        objects = args.get("objects")
        if not (isinstance(objects, list) and objects and all(isinstance(o, str) and o for o in objects)):
            _refuse(f"action={action} needs objects (a list of object names)")
    if action == "apply" and not any(k in args for k in ("texture", "tile_size", "rotation", "fit")):
        _refuse("action=apply needs texture, tile_size, rotation or fit")
    if "folder" in args and not isinstance(args["folder"], str):
        _refuse("folder must be a path")


def _validate_spacemouse(args: dict) -> None:
    action = args["action"]
    if (action == "set") != ("values" in args):
        _refuse("values goes with action=set, and action=set needs it")
    if action != "set":
        return
    values = args["values"]
    if not isinstance(values, dict) or not values:
        _refuse("values must map one or more switches to true or false")
    for key, value in values.items():
        if key not in SPACEMOUSE_KEYS:
            _refuse(f"unknown SpaceMouse switch {key!r}; the switches are {', '.join(SPACEMOUSE_KEYS)}")
        if not isinstance(value, bool):
            _refuse(f"{key} must be true or false")


def validate(tool: str, args: dict) -> None:
    if tool == TEXTURES_TOOL:
        _validate_textures(args)
    elif tool == SPACEMOUSE_TOOL:
        _validate_spacemouse(args)


def texture_choices(folder: str | None) -> dict:
    """The gallery as the Appearance form lists it, with the folder's pictures by label."""
    names, paths, _start = _textures.texture_choices(_scene.TEXTURE_NONE, _textures.user_images(folder))
    return {"choices": names, "folder": folder or "", "pictures": paths}


def appearance_params(args: dict, pictures: dict) -> dict:
    """The CAD.APPEARANCE.SET params of one scene_textures apply / default_look (a folder label -> its path)."""
    params = {"objects": list(args["objects"])}
    if args["action"] == "default_look":
        params[_textures.KEY_DEFAULT_LOOK] = True
        return params
    if "texture" in args:
        params[_textures.KEY_TEXTURE] = pictures.get(args["texture"], args["texture"])
    for key, name in (("tile_size", _textures.KEY_SCALE), ("rotation", _textures.KEY_ROTATION),
                      ("fit", _textures.KEY_FIT)):
        if key in args:
            params[name] = args[key]
    return params


def _folder(ctx: Any, args: dict) -> str | None:
    """The folder given, else the preference when a GUI session is attached (headless: none)."""
    if "folder" in args:
        return args["folder"]
    if getattr(ctx, "live", False):
        return ctx.gui(PREFERENCES_TARGET, {"action": "get"})["values"].get(_textures.USER_FOLDER_KEY) or None
    return None


def run(ctx: Any, tool: str, args: dict) -> dict:
    action = args["action"]
    if tool == TEXTURES_TOOL:
        if action == "list":
            return {"ok": True, **texture_choices(_folder(ctx, args))}
        pictures = texture_choices(_folder(ctx, {}))["pictures"] if action == "apply" and getattr(
            ctx, "live", False) else {}
        return ctx.command(APPEARANCE_OP, appearance_params(args, pictures))
    return {"ok": True, **ctx.gui(SPACEMOUSE_TARGET, args)}  # headless: refused with why


__all__ = ["SPACEMOUSE_KEYS", "SPACEMOUSE_TOOL", "TEXTURES_TOOL", "TOOLS", "appearance_params", "run",
           "texture_choices", "validate"]
