# SPDX-License-Identifier: LGPL-2.1-or-later
# Copyright (c) 2026 FoamCAD contributors
# Copyright (c) 2025-2026 OficineRobotica
# Ported from ShowRoom dtpanels/models.py (LightModel: actions, active sun preset, aim angles, info, hints) and
# dtpanels/overlay.py (QuickLightModel: Above the model, At the camera), LGPL-2.1-or-later; modified for FoamCAD:
# pure functions returning CAD.SCENE.LIGHT.SET params, so the light card, the light panel and MCP share them.
"""The quick actions of a light (PLAN-028 PA): what each button of the light card and the light panel does.

Pure Python. ``action_params`` turns one action on one light into the CAD.SCENE.LIGHT.SET params it commits (one
undo step); the GUI reads the model box from the cached ``scene_box`` and the camera from the active view, MCP
reads the same through the live view. Nothing here measures the model.

Actions (``ACTIONS``): spot ``aim_at_model`` (target = the model's centre) and ``from_view``; sun ``from_view`` and
the presets ``morning`` / ``noon`` / ``evening``; point ``above_model`` and ``at_camera``.
"""

from __future__ import annotations

import math

from . import model as m

AIM_AT_MODEL, FROM_VIEW, ABOVE_MODEL, AT_CAMERA = "aim_at_model", "from_view", "above_model", "at_camera"
PRESET_ACTIONS = {"morning": "Morning", "noon": "Noon", "evening": "Evening"}
#: the actions of each kind, primary first (upstream overlay.py QuickLightModel.actions)
KIND_ACTIONS = {
    m.KIND_SPOT: (AIM_AT_MODEL, FROM_VIEW),
    m.KIND_DIRECTIONAL: (FROM_VIEW, *PRESET_ACTIONS),
    m.KIND_POINT: (ABOVE_MODEL, AT_CAMERA),
}
ACTIONS = (AIM_AT_MODEL, FROM_VIEW, ABOVE_MODEL, AT_CAMERA, *PRESET_ACTIONS)
ACTION_LABELS = {AIM_AT_MODEL: "Aim at the model", FROM_VIEW: "From the view", ABOVE_MODEL: "Above the model",
                 AT_CAMERA: "At the camera", **PRESET_ACTIONS}
#: a sun preset counts as active within this many degrees (upstream LightModel.active_actions)
PRESET_TOLERANCE = 0.5


class ActionError(ValueError):
    """An action the light cannot take; the message says why."""


def box_extent(box) -> tuple[tuple, float]:
    """(centre, diagonal) of a scene box (xmin, ymin, zmin, xmax, ymax, zmax); ((0, 0, 0), 0) for none."""
    if not box:
        return (0.0, 0.0, 0.0), 0.0
    box = tuple(float(v) for v in box)
    return tuple((box[i] + box[i + 3]) / 2.0 for i in range(3)), math.dist(box[:3], box[3:])


def active_presets(azimuth, elevation) -> list[str]:
    """Names of the sun presets (Morning / Noon / Evening) a sun at (azimuth, elevation) stands on."""
    az = float(azimuth) % 360.0
    return [name for name, (a, e) in m.SUN_PRESETS.items()
            if abs(a - az) < PRESET_TOLERANCE and abs(e - float(elevation)) < PRESET_TOLERANCE]


def aim_angles(direction) -> tuple[float, float]:
    """(aim azimuth, aim elevation) of a spot shining along `direction`: the compass direction it shines from and
    how high above the horizon it shines from (the sun's convention); straight down has azimuth 0."""
    angles = m.angles_of(direction)
    if angles is None:
        return 0.0, 0.0
    azimuth, elevation = angles
    return (azimuth if azimuth is not None else 0.0) % 360.0, elevation


def aim_direction(azimuth, elevation) -> tuple[float, float, float]:
    """The direction of a spot aimed from (azimuth, elevation); inverse of ``aim_angles``."""
    return m.direction_of(float(azimuth), max(-90.0, min(90.0, float(elevation))))


def action_params(kind: str, action: str, values: dict, *, box=None, eye=None, view=None) -> dict:
    """The CAD.SCENE.LIGHT.SET params (without ``light``) of `action` on a light of `kind` whose properties are
    `values` (property names). `box` is the model's cached box, `eye` the camera position, `view` the live view
    read (view_direction, eye, target) for ``from_view``. ActionError when the action does not apply."""
    kind = str(kind)
    if action not in KIND_ACTIONS.get(kind, ()):
        raise ActionError(f"a {kind} light has no {action!r} action; it has {', '.join(KIND_ACTIONS.get(kind, ()))}")
    if action in PRESET_ACTIONS:
        azimuth, elevation = m.SUN_PRESETS[PRESET_ACTIONS[action]]
        return {"azimuth": azimuth, "elevation": elevation}
    if action == FROM_VIEW:
        if not view or not view.get("view_direction"):
            raise ActionError("from_view needs the live view")
        from ..agent.view_tools import from_view_values  # noqa: PLC0415 - the one From the view rule

        return from_view_values(kind, view)
    if action == AT_CAMERA:
        if eye is None:
            raise ActionError("at_camera needs the camera position")
        return {"location": [float(c) for c in eye]}
    if box is None:
        raise ActionError(f"{action} needs the model's box; nothing visible is measured yet")
    centre, size = box_extent(box)
    if action == ABOVE_MODEL:
        return {"location": [centre[0], centre[1], centre[2] + max(size, 10.0) * 0.9]}
    location = tuple(values.get("Location", (0.0, 0.0, 0.0)))
    if math.dist(centre, location) <= 1e-9:
        raise ActionError("the spot stands at the model's centre; move it before aiming it there")
    return {"target": list(centre)}


def light_info(kind: str, on: bool, cast_shadows: bool, scene_shadows: bool) -> list[tuple[str, str, str]]:
    """The status chips of the light panel: [(label, value, status)], status 'none' / 'ok' / 'warn'."""
    if kind not in m.CASTING_KINDS:
        shadows = ("Shadows", "not for point lights", "none")
    elif not cast_shadows:
        shadows = ("Shadows", "off", "none")
    elif scene_shadows:
        shadows = ("Shadows", "cast", "ok")
    else:
        shadows = ("Shadows", "scene shadows off", "warn")
    return [("Light", "on" if on else "off (hidden)", "none" if on else "warn"), shadows]


def light_hint(kind: str) -> str:
    """What the light's handles in the 3D view do (upstream LightModel.hint)."""
    if kind == m.KIND_SPOT:
        return "In the 3D view: drag the blue target onto the model, the orange grip opens the cone."
    if kind == m.KIND_DIRECTIONAL:
        return "In the 3D view: drag the blue grip around the compass and the orange one up the arc."
    return "In the 3D view: drag the icon, or an arrow to move along one axis."


def info_text(chips) -> str:
    """'Light: on · Shadows: cast' -- the chips as one line."""
    return " · ".join(f"{label}: {value}" for label, value, _status in chips)


def aim_params(kind: str, azimuth, elevation, current_direction=None) -> dict:
    """The CAD.SCENE.LIGHT.SET params that aim a spot from (azimuth, elevation) (the light panel's Aim fields,
    upstream AimAzimuth / AimElevation); {} when that is where it already shines from."""
    if kind != m.KIND_SPOT:
        raise ActionError(f"aim azimuth and elevation are for a spot light, not a {kind} light")
    direction = aim_direction(azimuth, elevation)
    if current_direction is not None:
        old = m.normalise(current_direction)
        if all(abs(a - b) <= 1e-6 for a, b in zip(old, direction)):
            return {}
    return {"direction": list(direction)}
