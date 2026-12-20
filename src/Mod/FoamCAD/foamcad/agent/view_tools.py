# SPDX-License-Identifier: LGPL-2.1-or-later
"""The `view_*` MCP tools: camera, draw style, overlays, region display,
section plane, face focus and selection of a live GUI session's 3D view
(ADR-MCP-001, MCP plan P4; focus and selection PLAN-024 BUG-2783 / BUG-2858),
named views (BUG-2779) and the turntable (BUG-2859).

They change how the model is shown, never the model: no facade op, no
revision, no undo step. The GUI host injects the callback that applies them
(`SessionService.view_controller`, like `view_capturer`); each call is a
`VIEW` session event. Headless there is no view, so every one is refused.
The one exception is `view_named` save / delete / rename: a named view is a
document camera (`CAD.CAMERA.*`, the store the Camera panel and view_capture
use), so those go through the facade as one undo step each, as Save View does.

This module is pure: the tool schemas and the value checks the MCP layer and
the GUI host both run. `Gui/view_tools.py` applies them.
"""
from __future__ import annotations

import math
from typing import Any

from ..scene import model as _scene
from .errors import CadApiError, ErrorCode

#: Camera presets: the Display › Orient buttons. "home" is Std_ViewHome (the
#: preference's default orientation, then fit all).
CAMERAS = ("iso", "dimetric", "trimetric", "front", "back", "top", "bottom", "left", "right", "home")

#: view_style keys that are document scene settings (PLAN-028 A3): one CAD.SCENE.SET, not a display change.
SCENE_EFFECTS = ("shadows", "shadow_catcher", "ambient_occlusion")
#: view_style style -> Std_DrawStyle mode (the Display › Style buttons).
STYLES = {"as_is": "As Is", "points": "Point", "wireframe": "Wireframe", "hidden_line": "Hidden Line",
          "no_shading": "No Shading", "shaded": "Shaded", "flat_lines": "Flat Lines"}

#: view_focus modes (Display › Focus: Focus on faces, keep outlines, ghost others) and scopes (all parts, or
#: Hide other faces of this part).
FOCUS_MODES = ("hidden", "wireframe", "transparent")
FOCUS_SCOPES = ("all", "part")

#: view_regions key -> region_display action (the 4 UI.REGION.* controls).
REGION_MODES = {"color_by_region": "color-by-region", "show_unassigned": "show-unassigned",
                "isolate_domain": "isolate-domain", "interface_xray": "interface-xray"}

#: view_set projection -> the camera type Std_PerspectiveCamera / Std_OrthographicCamera set (BUG-2780).
PROJECTIONS = {"perspective": "Perspective", "orthographic": "Orthographic"}

#: view_named actions (Display › Named Views / Save View, Structure › Views; BUG-2779).
NAMED_ACTIONS = ("list", "apply", "save", "delete", "rename")
#: Longest view name: `camera_ops.MAX_NAME`, the store they share.
NAME_MAX = 60

#: Capture / turntable backgrounds -> `View3DInventorPy.saveImage`'s argument (the Capture dialog's four).
BACKGROUNDS = {"current": "Current", "white": "White", "black": "Black", "transparent": "Transparent"}
#: Capture / turntable image sides, pixels: the Capture dialog's limits (`Gui/capture.py`, BUG-2784).
MIN_SIDE, MAX_SIDE = 16, 16384
#: Turntable frames: the Turntable dialog's range.
MIN_FRAMES, MAX_FRAMES = 2, 720

#: BUG-4039/4153: TechDraw Screen Mode, a user preference (Mod/TechDraw/View ScreenMode, default off), also the
#: drawing page's context-menu "Screen Mode" and Preferences > TechDraw > Scale.
DRAWING_SCREEN_MODE_PARAM = ("User parameter:BaseApp/Preferences/Mod/TechDraw/View", "ScreenMode")
DRAWING_SCREEN_MODE_TEXT = ("Drawing sheets' Screen Mode: true draws drawing edges and vertices at a constant size "
                            "on screen whatever the zoom; false (the default) draws them at their paper widths. A "
                            "user preference for every open sheet, not a document setting; prints and exports always "
                            "use the paper widths")

_NAMES = {"type": "array", "items": {"type": "string"},
          "description": "Object names (document_inspect); default every visible shape object"}
_VECTOR = {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3}
_PLANE_REF = ("'Obj.FaceN' (a planar face) or an object with a placement (a sketch, a datum plane)")

#: The status bar's selection filter kinds (Gui/selection_tools.CHOICES; BUG-3253).
SELECTION_FILTERS = ("Smart", "Body", "Component", "Face", "Edge", "Vertex")  # i18n-ok: filter codes


def _scene_schema(field) -> dict:
    """JSON schema of one scene/model.py field (PLAN-028): the same table the facade validates with."""
    if field.kind == "bool":
        return {"type": "boolean", "description": field.doc}
    if field.kind == "enum":
        return {"type": "string", "enum": list(field.choices), "description": field.doc}
    if field.kind == "int":
        return {"type": "integer", "description": field.doc}
    if field.kind in ("color", "vector"):
        return {**_VECTOR, "description": field.doc + (" (red, green, blue 0..1)" if field.kind == "color" else "")}
    return {"type": "number", "description": field.doc}


#: PLAN-028 scene tools: they change the document's display state (scene settings and lights, saved with the
#: file), so each call is one CAD.SCENE.* facade command and one undo step, as the Display > Scene buttons do.
SCENE_ACTIONS = ("add", "set", "delete", "rig")
SCENE_RESETS = ("preferences", "factory")
_SCENE_SET_KEYS = {f.key: _scene_schema(f) for f in _scene.SCENE_FIELDS}
_LIGHT_KEYS = {f.key: _scene_schema(f) for f in _scene.LIGHT_FIELDS}
SCENE_TOOL_ROWS = [
    ("scene_set", "Scene settings of the attached live document (Display › Scene › Scene Settings): shadows, "
     "shadow catcher, ambient occlusion, what the effects do while navigating, turntable period. One "
     "CAD.SCENE.SET (or CAD.SCENE.RESET with reset) command, one undo step, saved with the file. Turning shadows "
     "on with no shadow-casting light adds a Sun",
     {**_SCENE_SET_KEYS,
      "reset": {"type": "string", "enum": list(SCENE_RESETS),
                "description": "Put every setting back to the preference defaults or FoamCAD's factory ones; alone"}},
     ()),
    ("scene_light", "Lights of the attached live document (Display › Scene › Lights). add: a Sun "
     "(Directional), Spot or Point light placed for the live view; set: change one (light = its name or label); "
     "delete: remove light or lights; rig: Sun, Three-point or Studio lights placed for the live view. One "
     "CAD.SCENE.LIGHT.* / CAD.SCENE.RIG command, one undo step, saved with the file. Only "
     f"{_scene.MAX_GL_LIGHTS - _scene.STOCK_LIGHTS} scene lights shine at once; the result names any left out",
     {"action": {"type": "string", "enum": list(SCENE_ACTIONS), "description": "What to do"},
      **_LIGHT_KEYS,
      "light": {"type": "string", "description": "set / delete: the light's name (FoamCADLight...) or label"},
      "lights": {"type": "array", "items": {"type": "string"}, "description": "delete: several lights"},
      "label": {"type": "string", "description": "add / set: the light's label in the tree"},
      "on": {"type": "boolean", "description": "add / set: switch the light on or off"},
      "rig": {"type": "string", "enum": list(_scene.RIGS), "description": "rig: which lights to add"},
      "sun_preset": {"type": "string", "enum": list(_scene.SUN_PRESETS),
                     "description": "set: the light card's sun preset (its azimuth and elevation); not with "
                                    "azimuth, elevation or direction"},
      "from_view": {"type": "boolean", "description": "add / set: aim the light along the live view (a sun "
                                                      "shines from behind the camera, a spot or point light "
                                                      "moves to the camera and a spot aims at what it looks at)"}},
     ("action",)),
]
SCENE_TOOLS = tuple(row[0] for row in SCENE_TOOL_ROWS)

#: (name, description, properties, required) rows appended to `mcp.TOOLS`.
TOOLS = [
    ("view_set", "Set the attached live document's 3D camera (Display › Orient). Applied in this order: "
     "projection, camera preset, align_to, rotate, fit, region, zoom. Changes only the view: no revision, no undo "
     "step",
     {"projection": {"type": "string", "enum": list(PROJECTIONS),
                     "description": "Perspective or Orthographic camera (Display › Perspective / Orthographic)"},
      "camera": {"type": "string", "enum": list(CAMERAS),
                 "description": "Preset orientation; home is the preference's default orientation plus fit all"},
      "align_to": {"type": "string", "description": f"Look square-on at {_PLANE_REF}, as Align to Selection / "
                                                    "View Sketch do; not with camera"},
      "rotate": {"type": "number", "description": "Spin the view about the screen normal by this many degrees, "
                                                  "counter-clockwise positive (the Spin button is -90), -360..360"},  # M7 D-B063-2
      "fit": {"type": "string", "enum": ["all", "selection", "objects"],
              "description": "Zoom extents (all), Zoom Selection (the user's selection) or fit the named objects"},
      "objects": {**_NAMES, "description": "Object names for fit=objects"},
      "region": {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4,
                 "description": "Box Zoom: [x0, y0, x1, y1] view pixels from the top-left corner (ui_state "
                                "view.size); the box fills the view, as dragging the Box Zoom rectangle does"},
      "zoom": {"type": "number", "description": "Zoom factor 0.05..20: 2 shows half as much (zoom in), "
                                                "0.5 twice as much (zoom out)"}},
     ()),
    ("view_style", "Set the attached live document's draw style (Display › Style), make objects "
     "translucent (Translucent) and/or give them random colours (Random Color), and switch the viewport "
     "effects of Display › Scene (shadows, shadow_catcher, ambient_occlusion). Style and translucent are "
     "display only: no revision, no undo step, the modified flag kept; random_color records the Random "
     "Color button's undo step. The effects are document settings: one CAD.SCENE.SET (one undo step, the "
     "revision moves); shadows=true with no light casting adds a Sun in that step. The reply's state.effects "
     "lists the effects the view draws and the capture of view_capture keeps them. Per-object view "
     "properties (display tessellation Deviation / AngularDeflection, DisplayMode, PointSize, the Property "
     "view's View tab) are session_execute CAD.DISPLAY.SET",
     {"style": {"type": "string", "enum": list(STYLES), "description": "Std_DrawStyle mode of the 3D view"},
      "translucent": {"type": "boolean", "description": "true: the objects get the Toggle Transparency "
                                                        "preference's transparency (default 70 %); false: opaque"},
      "random_color": {"type": "boolean", "description": "true: Std_RandomColor on the objects (default the "
                                                         "GUI selection); the selection is kept"},
      "objects": {**_NAMES, "description": "Objects for translucent (default every visible shape object) or "
                                           "random_color (default the selection)"},
      "shadows": {"type": "boolean", "description": "Real-time shadows from the directional and spot lights that "
                                                    "cast shadows (Display › Scene › Shadows)"},
      "shadow_catcher": {"type": "boolean", "description": "Soft shadow on an invisible ground at the lowest "
                                                           "point of the model (Display › Scene › Shadow Catcher)"},
      "ambient_occlusion": {"type": "boolean", "description": "Screen-space ambient occlusion: darkens corners "
                                                              "and creases (Display › Scene › Ambient Occlusion)"}},
     ()),
    ("view_overlay", "Show or hide 3D view overlays (Display › Show): the Draft grid, the axis cross, "
     "and per-object bounding boxes; and drawing sheets' Screen Mode. Display only: no revision, no undo step",
     {"grid": {"type": "boolean", "description": "Draft working-plane grid"},
      "axes": {"type": "boolean", "description": "Axis cross in the view corner"},
      "bounding_box": {"type": "boolean", "description": "Draw each object's bounding box"},
      "objects": {**_NAMES, "description": "Objects for bounding_box; default every visible shape object"},
      "drawing_screen_mode": {"type": "boolean", "description": DRAWING_SCREEN_MODE_TEXT}},
     ()),
    ("view_regions", "Turn the region display modes on or off (Display › Region Display); they recolour the "
     "view from the named-region read model and are reversible. restore=true turns every mode off and puts the "
     "original colours back. Activates the attached document. Display only: no revision",
     {**{key: {"type": "boolean", "description": text} for key, text in (
         ("color_by_region", "Colour each face by its named region"),
         ("show_unassigned", "Highlight faces in no region"),
         ("isolate_domain", "Show only the fluid domain bodies"),
         ("interface_xray", "Make bodies see-through so interfaces show"))},
      "restore": {"type": "boolean", "description": "true: every mode off, original colours restored"}},
     ()),
    ("view_section", "Section the 3D view with a clipping plane (Display › Section View, Sketch › View "
     "Section). The plane hides the side its normal points to; it changes only the view, not the model "
     "(DIRECT.SECTION_EDIT cuts geometry)",
     {"enabled": {"type": "boolean", "description": "true: place (or move) the plane; false: remove it"},
      "point": {**_VECTOR, "description": "A point on the plane [x,y,z] in mm (with normal)"},
      "normal": {**_VECTOR, "description": "Plane normal [x,y,z]; the side it points to is hidden"},
      "at": {"type": "string", "description": f"Put the plane on {_PLANE_REF} instead of point/normal"},
      "offset": {"type": "number", "description": "Shift the plane along its normal, mm (default 0)"},
      "flip": {"type": "boolean", "description": "Hide the other side (reverse the normal)"},
      "cap": {"type": "boolean", "description": "Fill the cut faces (the panel's cap); default the panel's "
                                                "current setting"}},
     ("enabled",)),
    ("view_focus", "Focus on faces (Display › Focus): show only the faces given and hide, outline or ghost "
     "every other face, as the Focus buttons do; exit=true is Exit focus. Display only: no revision, no undo "
     "step, nothing saved. ui_state view.focus reads it back",
     {"faces": {"type": "array", "items": {"type": "string"},
                "description": "Faces 'Obj.FaceN' to focus on; default the faces selected in the GUI"},
      "mode": {"type": "string", "enum": list(FOCUS_MODES),
               "description": "hidden (default): other faces disappear; wireframe: they keep their edges; "
                              "transparent: they turn see-through"},
      "scope": {"type": "string", "enum": list(FOCUS_SCOPES),
                "description": "all (default): every visible part; part: only the parts holding the faces "
                               "(Hide other faces of this part)"},
      "exit": {"type": "boolean", "description": "true: leave focus, every face back to its look"}},
     ()),
    ("view_named", "Named views of the attached live document (Display › Named Views / Save View, Structure › "
     "Views). A named view is a document camera: the same store as CAD.CAMERA.* (the Camera panel, view_capture "
     "camera=), so every one is listed and any can be applied. list: the names; apply: restore one (camera, and "
     "the draw style and shown objects a Save View kept), display only; save: keep the current camera, draw "
     "style and shown objects under name (CAD.CAMERA.SET, one undo step, replaces a camera of that name); "
     "delete: remove one (CAD.CAMERA.DELETE, one undo step); rename: name -> new_name (one undo step)",
     {"action": {"type": "string", "enum": list(NAMED_ACTIONS), "description": "What to do"},
      "name": {"type": "string", "description": f"The view, 1..{NAME_MAX} characters (not with list)"},
      "new_name": {"type": "string", "description": "rename: the new name"}},
     ("action",)),
    ("view_turntable", "Turntable capture (Display › Turntable): orbit the camera about the vertical axis through "
     "the point looked at and write one PNG per step, turntable_001.png..., into directory, then optionally an "
     "animated GIF or an MP4 (ffmpeg, encoded in the background); the camera is put back. Changes no model: no "
     "revision, no undo step",
     {"directory": {"type": "string", "description": "Existing folder for the frames (absolute path)"},
      "frames": {"type": "integer", "description": f"Number of frames {MIN_FRAMES}..{MAX_FRAMES} (default 36)"},
      "degrees": {"type": "number", "description": "Total turn, more than 0 and at most 720 degrees (default "
                                                   "360, as the dialog)"},
      "width": {"type": "integer", "description": f"Frame width {MIN_SIDE}..{MAX_SIDE} px (default 1280)"},
      "height": {"type": "integer", "description": f"Frame height {MIN_SIDE}..{MAX_SIDE} px (default 720)"},
      "background": {"type": "string", "enum": list(BACKGROUNDS), "description": "Background (default current)"},
      "video": {"type": "string", "enum": ["none", "gif", "mp4"],
                "description": "Also join the frames: gif (no encoder needed) or mp4 (needs ffmpeg); default none"},
      "fps": {"type": "integer", "description": "Frames per second of the gif or mp4, 1..240 (default 24)"}},
     ("directory",)),
    ("view_select", "Select in the attached live document as Select All (Ctrl+A, no datums), Select visible "
     "or Clear do, and/or set the status bar's selection filter (the Smart/Body/Component/Face/Edge/Vertex chip) "
     "that restricts later viewport picks; returns the selection, and the state names the filter "
     "(selection_filter). Changes only the GUI selection: no revision, no undo step",
     {"select": {"type": "string", "enum": ["all", "visible", "none"],
                 "description": "all: every object; visible: every shown object; none: clear the selection"},
      "filter": {"type": "string",
                 "description": "Selection filter: " + ", ".join(SELECTION_FILTERS) + ", or several kinds joined "
                                "by '+' (e.g. Face+Edge); Smart is the native behaviour (BUG-3253)"}},
     ()),
    *SCENE_TOOL_ROWS,
]

VIEW_TOOLS = tuple(row[0] for row in TOOLS)
#: The tools a `view_capture` setup may run: the display-only ones that set what the picture shows.
SETUP_TOOLS = tuple(t for t in VIEW_TOOLS if t not in ("view_named", "view_turntable", *SCENE_TOOLS))


def pick_space(view_size: tuple, image_size: tuple, origin: tuple | None = None, ratio: float = 1.0) -> dict:
    """BUG-3623: how a `view_capture` image maps onto the pixels `input_pointer` takes (the 3D view's own, logical).

    A capture is rendered at the size asked for (1584 px wide, say) while the view a click lands in may be 1224 px
    wide with the Tasks panel shown, so pixels read off the image missed. `origin` is where the view sits in a
    window grab (image pixels) and `ratio` that grab's device pixel ratio; `scale` divides image pixels into view
    pixels, and is None when a view capture's aspect differs from the view's, since the camera then frames a
    different region.
    """
    view_w, view_h = int(view_size[0]), int(view_size[1])
    image_w, image_h = int(image_size[0]), int(image_size[1])
    space = {"width": view_w, "height": view_h, "origin": list(origin) if origin is not None else [0, 0]}
    if origin is not None:  # a window grab: the view is shown as it is, at the screen's pixel ratio
        space["scale"] = round(float(ratio), 6)
        space["note"] = "subtract origin, then divide by scale, for input_pointer view pixels"
        return space
    same = view_w > 0 and view_h > 0 and abs(image_w / max(image_h, 1) - view_w / view_h) <= 0.01 * (view_w / view_h)
    space["scale"] = round(image_w / view_w, 6) if same else None
    space["note"] = ("divide image pixels by scale for input_pointer view pixels" if same else
                     "the image aspect differs from the view's, so its pixels do not map onto picks; capture with "
                     "width/height %d x %d (or target='window')" % (view_w, view_h))
    return space


def _refuse(text: str) -> None:
    raise CadApiError(ErrorCode.INVALID_INPUT, text)


def _names(args: dict, key: str = "objects") -> None:
    names = args.get(key)
    if names is not None and not (isinstance(names, list) and names
                                  and all(isinstance(n, str) and n.strip() for n in names)):
        _refuse(f"{key} must name one or more objects")


def _number(args: dict, key: str, low: float, high: float) -> None:
    if key not in args:
        return
    value = args[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) \
            or not low <= value <= high:
        _refuse(f"{key} must be a number in {low:g}..{high:g}")


def _vector(args: dict, key: str, direction: bool) -> None:
    value = args[key]
    if not (isinstance(value, list) and len(value) == 3 and all(
            isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in value)):
        _refuse(f"{key} must be three numbers [x, y, z]")
    if direction and math.hypot(*value) < 1e-9:
        _refuse(f"{key} must not be the zero vector")


def _integer(args: dict, key: str, low: int, high: int) -> None:
    if key not in args:
        return
    value = args[key]
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        _refuse(f"{key} must be a whole number in {low}..{high}")


def _view_name(args: dict, key: str) -> None:
    value = args.get(key)
    if not isinstance(value, str) or not " ".join(value.split()) or len(" ".join(value.split())) > NAME_MAX:
        _refuse(f"{key} must be a view name of 1..{NAME_MAX} characters")


def _reference(args: dict, key: str) -> None:
    value = args.get(key)
    if value is not None and not (isinstance(value, str) and value.strip()):
        _refuse(f"{key} must name {_PLANE_REF}")


def validate(tool: str, args: Any) -> dict:
    """Refuse a `tool` call the view could only half-honour, naming why; returns `args`.

    Types and enums are checked against the tool schema by the MCP layer;
    this checks values and combinations, for any client.
    """
    if tool not in VIEW_TOOLS:
        _refuse(f"unknown view tool {tool!r}; expected one of {', '.join(VIEW_TOOLS)}")
    row = next(r for r in TOOLS if r[0] == tool)
    if not isinstance(args, dict):
        _refuse(f"{tool} arguments must be an object")
    unknown = sorted(set(args) - set(row[2]))
    if unknown:
        _refuse(f"{tool} does not accept {', '.join(unknown)}; it takes {', '.join(row[2])}")
    for key, spec in row[2].items():
        if key in args and spec["type"] == "boolean" and not isinstance(args[key], bool):
            _refuse(f"{key} must be true or false")
        if key in args and "enum" in spec and args[key] not in spec["enum"]:
            _refuse(f"{key} must be one of {', '.join(spec['enum'])}")
    missing = [key for key in row[3] if key not in args]
    if missing:
        _refuse(f"{tool} needs {', '.join(missing)}")
    if tool == "view_set":
        if not args:
            _refuse("view_set needs at least one of projection, camera, align_to, rotate, fit, region, zoom")
        if "camera" in args and "align_to" in args:
            _refuse("Pass camera (a preset) or align_to (a face or sketch), not both")
        _reference(args, "align_to")
        _number(args, "rotate", -360, 360)
        _number(args, "zoom", 0.05, 20)
        _names(args)
        if ("objects" in args) != (args.get("fit") == "objects"):
            _refuse("fit=objects needs objects, and objects needs fit=objects")
        if "region" in args:
            box = args["region"]
            if not (isinstance(box, list) and len(box) == 4 and all(
                    isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in box)):
                _refuse("region must be four numbers [x0, y0, x1, y1] in view pixels")
            if abs(box[2] - box[0]) < 2 or abs(box[3] - box[1]) < 2:
                _refuse("region is an empty box; drag at least 2 pixels each way, as Box Zoom needs")
            if "fit" in args:
                _refuse("Pass fit (extents) or region (a box to fill the view), not both")
    elif tool == "view_style":
        if not {"style", "translucent", "random_color", *SCENE_EFFECTS} & set(args):
            _refuse("view_style needs style, translucent, random_color, shadows, shadow_catcher and/or "
                    "ambient_occlusion")
        if args.get("random_color") is False:
            _refuse("random_color=false does nothing; pass random_color=true")
        _names(args)
        if "objects" in args and not {"translucent", "random_color"} & set(args):
            _refuse("objects selects what translucent or random_color applies to; pass one of them too")
    elif tool == "view_overlay":
        if not {"grid", "axes", "bounding_box", "drawing_screen_mode"} & set(args):
            _refuse("view_overlay needs at least one of grid, axes, bounding_box, drawing_screen_mode")
        _names(args)
        if "objects" in args and "bounding_box" not in args:
            _refuse("objects selects what bounding_box applies to; pass bounding_box too")
    elif tool == "view_regions":
        if not args:
            _refuse("view_regions needs at least one of " + ", ".join([*REGION_MODES, "restore"]))
        if "restore" in args and len(args) > 1:
            _refuse("restore turns every mode off; do not combine it with a mode")
        if args.get("restore") is False:
            _refuse("restore=false does nothing; pass restore=true or a mode")
    elif tool == "view_section":
        placed = [key for key in ("point", "normal", "at", "offset", "flip", "cap") if key in args]
        if not args["enabled"]:
            if placed:
                _refuse(f"enabled=false removes the plane; do not also pass {', '.join(placed)}")
        else:
            if "at" in args and ({"point", "normal"} & set(args)):
                _refuse("Pass at (a face or sketch) or point and normal, not both")
            if "at" not in args and not {"point", "normal"} <= set(args):
                _refuse("enabled=true needs point and normal [x,y,z], or at")
            if "point" in args:
                _vector(args, "point", direction=False)
            if "normal" in args:
                _vector(args, "normal", direction=True)
            _reference(args, "at")
            _number(args, "offset", -1e7, 1e7)
    elif tool == "view_focus":
        if "exit" in args:
            if args["exit"] is False:
                _refuse("exit=false does nothing; pass exit=true, or faces to focus on")
            if len(args) > 1:
                _refuse("exit=true leaves focus; do not combine it with faces, mode or scope")
        faces = args.get("faces")
        if faces is not None and not (isinstance(faces, list) and faces and all(
                isinstance(f, str) and f.partition(".")[0].strip() and f.partition(".")[2].startswith("Face")
                and f.partition(".")[2][4:].isdigit() and int(f.partition(".")[2][4:]) >= 1 for f in faces)):
            _refuse("faces must name one or more faces 'Obj.FaceN'")
    elif tool == "view_select":
        if not {"select", "filter"} & set(args):
            _refuse("view_select needs select and/or filter")
        if "filter" in args:
            value = args["filter"]
            parts = [p.strip() for p in value.split("+")] if isinstance(value, str) else [None]
            if not parts or any(p not in SELECTION_FILTERS for p in parts):
                _refuse(f"filter must be one of {', '.join(SELECTION_FILTERS)}, or kinds joined by '+'")
    elif tool == "view_named":
        action = args["action"]
        if action == "list":
            if len(args) > 1:
                _refuse("action=list takes no name or new_name")
        else:
            _view_name(args, "name")
            if action == "rename":
                _view_name(args, "new_name")
            elif "new_name" in args:
                _refuse("new_name is only for action=rename")
    elif tool == "view_turntable":
        directory = args["directory"]
        if not isinstance(directory, str) or not directory.strip():
            _refuse("directory must name an existing folder")
        _integer(args, "frames", MIN_FRAMES, MAX_FRAMES)
        _number(args, "degrees", 0, 720)
        if args.get("degrees") == 0:
            _refuse("degrees must be more than 0; a turntable needs a turn")
        _integer(args, "width", MIN_SIDE, MAX_SIDE)
        _integer(args, "height", MIN_SIDE, MAX_SIDE)
        _integer(args, "fps", 1, 240)
        if "fps" in args and args.get("video", "none") == "none":
            _refuse("fps is for the gif or video; pass video too")
        if args.get("background") == "transparent" and args.get("video") == "mp4":
            _refuse("mp4 has no transparency; use background white, black or current, or video gif")
    elif tool in SCENE_TOOLS:
        _validate_scene(tool, args)
    return args


def _scene_values(fields, args: dict) -> None:
    try:
        _scene.validate(fields, {k: v for k, v in args.items() if k in {f.key for f in fields}})
    except _scene.SceneError as exc:
        _refuse(str(exc))


def _validate_scene(tool: str, args: dict) -> None:
    """PLAN-028: refuse a scene call the CAD.SCENE.* command would refuse, before it reaches the document."""
    if tool == "scene_set":
        if not args:
            _refuse("scene_set needs at least one setting, or reset")
        if "reset" in args and len(args) > 1:
            _refuse("reset puts every setting back; do not combine it with settings")
        _scene_values(_scene.SCENE_FIELDS, args)
        return
    action = args["action"]
    allowed = {"add": {*_LIGHT_KEYS, "label", "on", "from_view"},
               "set": {*_LIGHT_KEYS, "light", "label", "on", "from_view", "sun_preset"},
               "delete": {"light", "lights"}, "rig": {"rig"}}[action]
    extra = sorted(set(args) - allowed - {"action"})
    if extra:
        _refuse(f"action={action} does not take {', '.join(extra)}")
    if action == "set":
        if not isinstance(args.get("light"), str) or not args["light"].strip():
            _refuse("action=set needs light (its name or label)")
        if len(args) == 2:
            _refuse("action=set needs at least one change besides light")
        if "sun_preset" in args and {"azimuth", "elevation", "direction", "from_view"} & set(args):
            _refuse("sun_preset sets azimuth and elevation; do not combine it with azimuth, elevation, direction "
                    "or from_view")
    if action == "delete":
        if ("light" in args) == ("lights" in args):
            _refuse("action=delete needs light or lights (not both)")
        names = [args["light"]] if "light" in args else args["lights"]
        if not (isinstance(names, list) and names and all(isinstance(n, str) and n.strip() for n in names)):
            _refuse("light / lights must name one or more lights")
    if action == "rig" and "rig" not in args:
        _refuse(f"action=rig needs rig ({', '.join(_scene.RIGS)})")
    if "label" in args and not (isinstance(args["label"], str) and args["label"].strip()):
        _refuse("label must be a non-blank name")
    _scene_values(_scene.LIGHT_FIELDS, args)


def scene_command(tool: str, args: dict, view: dict | None = None) -> tuple[str, dict]:
    """(operation id, params) of one scene tool call. `view` is the live view's read for add / rig / from_view:
    {view_direction, view_up, eye, target, scene_box (the GUI's cached box, or None), kind (set: the light's)}."""
    view = view or {}
    if tool == "scene_set":
        if "reset" in args:
            return _scene.OP_RESET, {"factory": args["reset"] == "factory"}
        return _scene.OP_SET, dict(args)
    action = args["action"]
    params = {k: v for k, v in args.items() if k not in ("action", "from_view", "sun_preset")}
    if "sun_preset" in args:  # the light card's Morning / Noon / Evening buttons (light_card._preset)
        params["azimuth"], params["elevation"] = _scene.SUN_PRESETS[args["sun_preset"]]
    if action == "rig":
        return _scene.OP_RIG, {**params, **{k: view[k] for k in ("view_direction", "view_up") if view.get(k)}}
    if action == "delete":
        return _scene.OP_LIGHT_DELETE, params
    if args.get("from_view") and view.get("view_direction"):
        kind = params.get("kind", _scene.KIND_DIRECTIONAL) if action == "add" else view.get("kind")
        params.update(from_view_values(kind, view))
    if action == "add":
        if view.get("scene_box"):
            params["scene_box"] = list(view["scene_box"])
        return _scene.OP_LIGHT_ADD, params
    return _scene.OP_LIGHT_SET, params


def from_view_values(kind, view: dict) -> dict:
    """From the view: a sun shines along the view (from behind the camera); a point or spot light moves to the
    camera and a spot aims at the point the view looks at."""
    kind = str(kind or _scene.KIND_DIRECTIONAL).capitalize()
    if kind == _scene.KIND_DIRECTIONAL:
        return {"direction": list(view["view_direction"])}
    out = {"location": list(view["eye"])} if view.get("eye") else {}
    if kind == _scene.KIND_SPOT and view.get("target"):
        out["target"] = list(view["target"])
    return out


def validate_setup(setup: Any) -> dict:
    """`view_capture`'s `setup`: {view tool: its arguments}, checked like the tools themselves."""
    if not isinstance(setup, dict) or not setup:
        _refuse(f"setup must map one or more of {', '.join(SETUP_TOOLS)} to their arguments")
    for tool, args in setup.items():
        if tool not in SETUP_TOOLS:
            _refuse(f"setup key {tool!r} is not a view tool a capture can set up; expected "
                    f"{', '.join(SETUP_TOOLS)}")
        validate(tool, args)
    return setup


def ordered_setup(setup: dict) -> list[tuple[str, dict]]:
    """The setup calls in tool order, so one setup always applies the same way."""
    return [(tool, setup[tool]) for tool in SETUP_TOOLS if tool in setup]


__all__ = ["BACKGROUNDS", "CAMERAS", "FOCUS_MODES", "FOCUS_SCOPES", "MAX_FRAMES", "MAX_SIDE", "MIN_FRAMES",
           "MIN_SIDE", "NAMED_ACTIONS", "NAME_MAX", "PROJECTIONS", "REGION_MODES", "SCENE_TOOLS", "SETUP_TOOLS",
           "STYLES", "TOOLS", "VIEW_TOOLS", "from_view_values", "ordered_setup", "scene_command", "validate", "validate_setup"]
