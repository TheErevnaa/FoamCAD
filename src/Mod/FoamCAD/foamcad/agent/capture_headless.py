# SPDX-License-Identifier: LGPL-2.1-or-later
"""`view_capture` without a GUI: its arguments as a CAD.CAMERA.RENDER request.

An exact camera (`camera` as an object, or the name of one stored with CAD.CAMERA.SET), or a `view` preset /
custom `direction` that is fitted to the visible bodies, can be drawn by the headless renderer, so an agent
gets the same image and model-to-pixel `scale` with no window. Options that need the live viewer (window
grabs, section clips, zebra/curvature maps, draw-style overrides, `setup`, saved session cameras) are refused
here with the reason, never half-honoured.
"""

from __future__ import annotations

from .errors import CadApiError, ErrorCode

#: Preset name -> (direction the camera looks along, screen-up); the GUI's stock views (FreeCAD axonometry).
PRESETS = {
    "iso": ((-1.0, 1.0, -1.0), (0.0, 0.0, 1.0)),
    "front": ((0.0, 1.0, 0.0), (0.0, 0.0, 1.0)),
    "back": ((0.0, -1.0, 0.0), (0.0, 0.0, 1.0)),
    "top": ((0.0, 0.0, -1.0), (0.0, 1.0, 0.0)),
    "bottom": ((0.0, 0.0, 1.0), (0.0, -1.0, 0.0)),
    "left": ((1.0, 0.0, 0.0), (0.0, 0.0, 1.0)),
    "right": ((-1.0, 0.0, 0.0), (0.0, 0.0, 1.0)),
}

#: view_capture options only the live viewer can honour.
LIVE_ONLY = ("clip", "zebra", "curvature", "setup", "save_camera", "fit_target", "background")


def can_render_headless(args: dict) -> bool:
    return not headless_refusal(args)


def headless_refusal(args: dict) -> str:
    """Why this capture needs the GUI, or '' when the headless renderer can draw it."""
    if args.get("target", "view") == "window":
        return "target=window grabs the FoamCAD window"
    for key in LIVE_ONLY:
        if key in args:
            return f"{key} needs the live 3D view"
    if args.get("display", "current") not in ("current", "shaded", "shaded_no_edges"):
        return f"display={args['display']!r} needs the live 3D view"
    camera = args.get("camera")
    if camera is None and args.get("view", "iso") in ("current",):
        return "view=current keeps the user's camera, which only a live view has"
    return ""


def render_params(args: dict) -> dict:
    """The CAD.CAMERA.RENDER params for `args` (already checked by `validate_view_capture`)."""
    why = headless_refusal(args)
    if why:
        raise CadApiError(ErrorCode.UNSUPPORTED_OPERATION,
                          f"view_capture cannot render this headless: {why}. Attach a live GUI session "
                          "(session_list, session_attach), or pass an exact `camera` with no live-only options")
    params = {"path": args["path"]}
    for key in ("width", "height", "scale", "scale_bar"):
        if key in args:
            params[key] = args[key]
    if not isinstance(params.get("scale_bar", False), bool):
        # BUG-2300: view_capture documents a scale_bar number as millimetres; CAD.CAMERA.RENDER takes a length
        from ..cad.units import mm  # noqa: PLC0415

        params["scale_bar"] = mm(float(params["scale_bar"]))
    camera = args.get("camera")
    if camera is not None:
        params["camera"] = camera
        if args.get("fit"):
            params["fit"] = True
        return params
    if "direction" in args:
        direction, up = tuple(args["direction"]), tuple(args.get("up", (0.0, 0.0, 1.0)))
        if "up" not in args and abs(direction[2]) >= 0.999 * (sum(c * c for c in direction) ** 0.5):
            up = (0.0, 1.0, 0.0)
    else:
        direction, up = PRESETS[args.get("view", "iso")]
    # Any eye along -direction works: the renderer's fit re-centres the target and re-distances the eye.
    params["camera"] = {"eye": [-c for c in direction], "target": [0.0, 0.0, 0.0], "up": list(up),
                        "width": int(args.get("width", 1280)), "height": int(args.get("height", 960))}
    params["fit"] = bool(args.get("fit", True))
    return params


#: BUG-4303: the scene tools a headless server runs (their CAD.SCENE.* command needs no view)
HEADLESS_SCENE_TOOLS = ("scene_set", "scene_light", "view_style")


def scene_call(tool: str, args: dict, command) -> dict:
    """BUG-4303: scene_set / scene_light / view_style's scene effects on a server with no GUI: the CAD.SCENE.*
    command the live session sends (one undo step), run through `command(operation_id, params)` (a
    `tool_hooks.HeadlessContext.command`). Calls that read or change the live view are refused with why."""
    from .view_tools import SCENE_EFFECTS, scene_command  # noqa: PLC0415

    if tool == "view_style":
        rest = sorted(set(args) - set(SCENE_EFFECTS))
        if rest or not args:
            raise CadApiError(ErrorCode.UNSUPPORTED_OPERATION,
                              f"view_style {', '.join(rest) or 'without shadows, shadow_catcher or ambient_occlusion'} "
                              "changes a live FoamCAD 3D view; no GUI session is attached (call session_list, then "
                              "session_attach). Headless, view_style takes only shadows, shadow_catcher and "
                              "ambient_occlusion")
        operation_id, params = "CAD.SCENE.SET", dict(args)
    else:
        if args.get("from_view"):
            raise CadApiError(ErrorCode.UNSUPPORTED_OPERATION,
                              "from_view aims the light along the live view, and a headless server has none; give "
                              "direction (or azimuth / elevation) for a sun, location and target for a spot or point "
                              "light, or attach a GUI session")
        operation_id, params = scene_command(tool, args, None)
    result = command(operation_id, params)
    if not result.get("ok"):
        raise CadApiError(ErrorCode.INVALID_INPUT, result.get("message") or f"{operation_id} {result.get('status')}")
    payload = next((a.get("payload") or {} for a in result.get("artifacts") or () if a.get("kind") == "scene"), {})
    return {"committed": True, "tool": tool, "operation": operation_id, "revision": result.get("revision"),
            "warnings": list(result.get("warnings") or ()), "scene": payload}
