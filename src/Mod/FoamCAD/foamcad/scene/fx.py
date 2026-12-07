# SPDX-License-Identifier: LGPL-2.1-or-later
# Copyright (c) 2026 FoamCAD contributors
# Copyright (c) 2025-2026 OficineRobotica (shadow, catcher and ambient occlusion maths, modified for FoamCAD)
"""PLAN-028 A3: the pure maths and settings reading behind the viewport effects.

Real-time shadows, the shadow catcher and ambient occlusion are view state (Coin nodes in
``Gui/scene_fx``) rebuilt from document data: the ``FoamCADScene`` object's effect fields and the
``FoamCADLight`` objects (PLAN-028 A1/A2, written by the ``CAD.SCENE.*`` operations). This module
reads those objects and holds every number the view needs that does not need a GL context, so it is
tested on a bare interpreter:

* shadow map size and Coin's ``precision`` for a quality, capped by ``GL_MAX_TEXTURE_SIZE``;
* the box a directional light's shadow map is fitted to;
* the automatic ambient occlusion radius (6 % of the scene diagonal);
* the shadow catcher's light, never lower than 15 degrees above the ground, its footprint and the
  matrix that flattens the model onto the ground along the light;
* the OpenGL light budget (8 lights, those of the view included; shadow casters kept first);
* what pauses while the view is navigated (``WhileNavigating``).

Field names, defaults and limits are the scene contract's (``foamcad/scene/model.py``). It never imports
the GUI side (Contract 7) nor the kernel.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from . import model as m

#: Shadow map side (pixels) for each ``ShadowQuality``.
MAP_SIZE = dict(m.SHADOW_MAP_SIZES)
QUALITIES = m.SHADOW_QUALITIES
DEFAULT_QUALITY = "High"
#: Shadow catcher texture side for each quality (it is blurred: half of a shadow map is plenty).
CATCHER_RESOLUTION = {"Low": 512, "Medium": 1024, "High": 2048}
#: Ambient occlusion quality -> (samples, occlusion texture scale, spiral turns).
AO_QUALITY = {"Low": (8, 0.5, 5), "Medium": (14, 0.5, 7), "High": (22, 1.0, 11)}
#: ``AORadius`` 0 means automatic: this fraction of the scene's diagonal.
AO_AUTO_FRACTION = m.AO_AUTO_RADIUS_FRACTION
#: The catcher never takes its light lower than this (a grazing light throws an endless shadow): the unit light
#: direction's z is held at -0.25 or below, as in the upstream product (parity row CA02). A light from the
#: horizon is then taken as atan(0.25) = 14.04 degrees above the ground; a light lower than asin(0.25) = 14.48 is raised.
CATCHER_MIN_SLOPE = 0.25
CATCHER_MIN_ELEVATION_DEG = math.degrees(math.asin(CATCHER_MIN_SLOPE))
#: Light the catcher uses when no light casts shadows: from the front right, high.
DEFAULT_CATCHER_DIRECTION = (0.25, 0.35, -1.0)
CATCHER_MARGIN = 0.12   # of the footprint, room for the blur
CATCHER_FLATTEN = 1e-3  # the flattened model keeps a sliver of depth, so its own faces sort
#: Fixed-function OpenGL (and Coin's shadow shader) handles this many lights, the view's own included.
MAX_GL_LIGHTS = m.MAX_GL_LIGHTS

#: ``WhileNavigating`` choices (PLAN-028 A1) and what each pauses while the camera moves.
PAUSE_ALL, PAUSE_AO, KEEP = m.NAV_PAUSE_ALL, m.NAV_PAUSE_AO, m.NAV_KEEP
NAVIGATION_MODES = m.NAVIGATION_MODES
DEFAULT_NAVIGATION_MODE = PAUSE_ALL
DEFAULT_RESUME_DELAY_MS = 250

#: Light kinds (``FoamCADLight.Kind``) and the ones Coin can cast shadows from.
POINT, DIRECTIONAL, SPOT = m.KIND_POINT, m.KIND_DIRECTIONAL, m.KIND_SPOT
CASTING_KINDS = m.CASTING_KINDS

#: Scene data (scene, lights, grid): never part of the model's bounds, never shadowed or occluded.
is_scene_object = m.is_scene_object


# ------------------------------------------------------------------ settings
def _value(obj, name, default):
    """A property of ``obj`` as a plain value (a Quantity's ``Value``), ``default`` when absent."""
    value = getattr(obj, name, default) if obj is not None else default
    return getattr(value, "Value", value)


def _number(obj, name, default, low=None, high=None):
    try:
        value = float(_value(obj, name, default))
    except (TypeError, ValueError):
        value = float(default)
    if not math.isfinite(value):
        value = float(default)
    if low is not None:
        value = max(low, value)
    if high is not None:
        value = min(high, value)
    return value


def _choice(obj, name, choices, default):
    value = m.canonical_choice(name, str(_value(obj, name, default)))  # PLAN-028 PB (SC12): legacy names
    return value if value in choices else default


@dataclass(frozen=True)
class Settings:
    """The effect fields of a document's ``FoamCADScene`` (defaults when there is none: everything off)."""

    shadows: bool = False
    shadow_darkness: float = 0.5
    shadow_softness: float = 0.3
    shadow_quality: str = DEFAULT_QUALITY
    catcher: bool = False
    ao: bool = False
    ao_intensity: float = 1.0
    ao_radius: float = 0.0
    ao_quality: str = DEFAULT_QUALITY
    navigation_mode: str = DEFAULT_NAVIGATION_MODE
    resume_delay_ms: int = DEFAULT_RESUME_DELAY_MS

    @property
    def any(self) -> bool:
        return self.shadows or self.catcher or self.ao


def read_settings(scene) -> Settings:
    """``Settings`` from a ``FoamCADScene`` object (or None), every value clamped to its range."""
    if scene is None:
        return Settings()
    return Settings(
        shadows=bool(_value(scene, "Shadows", False)),
        shadow_darkness=_number(scene, "ShadowDarkness", 0.5, 0.0, 1.0),
        shadow_softness=_number(scene, "ShadowSoftness", 0.3, 0.0, 1.0),
        shadow_quality=_choice(scene, "ShadowQuality", QUALITIES, DEFAULT_QUALITY),
        catcher=bool(_value(scene, "ShadowCatcher", False)),
        ao=bool(_value(scene, "AmbientOcclusion", False)),
        ao_intensity=_number(scene, "AOIntensity", 1.0, 0.0, 4.0),
        ao_radius=_number(scene, "AORadius", 0.0, 0.0),
        ao_quality=_choice(scene, "AOQuality", QUALITIES, DEFAULT_QUALITY),
        navigation_mode=_choice(scene, "WhileNavigating", NAVIGATION_MODES, DEFAULT_NAVIGATION_MODE),
        resume_delay_ms=int(_number(scene, "NavigationResumeDelay", DEFAULT_RESUME_DELAY_MS, 0.0, 5000.0)),
    )


def _objects(doc, kind: str) -> list:
    try:
        find = getattr(doc, "findObjects", None)
        # BUG-1673: Document.findObjects matches the Name prefix in C++: listing doc.Objects built 2000 Python
        # objects per call on a 2000-occurrence assembly (about 5 ms per ribbon pass)
        objects = (list(find(Name=m.NAME_PATTERN)) if find is not None
                   else list(doc.Objects) if doc is not None else [])
    except (AttributeError, ReferenceError, RuntimeError):
        return []
    # BUG-1673: the Name prefix first (`is_scene_object`): reading every object's PropertiesList cost about 25 ms
    # per call on a 2000-occurrence assembly, and the ribbon's toggles ask on every selection change
    return [obj for obj in objects if m.is_scene_object(obj) and m.scene_type(obj) == kind]


def scene_object(doc):
    """The document's ``FoamCADScene`` object, or None (it is created on first use by CAD.SCENE.ENSURE/SET)."""
    found = _objects(doc, m.TYPE_SCENE)
    return found[0] if found else None


def light_objects(doc) -> list:
    """The document's ``FoamCADLight`` objects, in document order."""
    return _objects(doc, m.TYPE_LIGHT)


@dataclass(frozen=True)
class Light:
    """A ``FoamCADLight`` as the view builds it."""

    name: str
    label: str
    kind: str = DIRECTIONAL
    on: bool = True
    color: tuple = (1.0, 1.0, 1.0)
    intensity: float = 0.6
    location: tuple = (0.0, 0.0, 0.0)
    direction: tuple = (0.0, 0.0, -1.0)
    cutoff_deg: float = 30.0
    drop_off: float = 0.0
    casts: bool = False

    @property
    def can_cast(self) -> bool:
        return self.kind in CASTING_KINDS

    @property
    def casting(self) -> bool:
        return self.on and self.casts and self.can_cast


def _vector(obj, name, default):
    value = getattr(obj, name, None)
    try:
        return tuple(float(v) for v in (value.x, value.y, value.z))
    except AttributeError:
        pass
    try:
        out = tuple(float(v) for v in value)
        return out if len(out) == 3 else default
    except (TypeError, ValueError):
        return default


def _color(obj):
    value = getattr(obj, "Color", None)
    try:
        rgb = tuple(float(v) for v in tuple(value)[:3])
    except (TypeError, ValueError):
        return (1.0, 1.0, 1.0)
    if len(rgb) != 3:
        return (1.0, 1.0, 1.0)
    if max(rgb) > 1.0:  # 0..255
        rgb = tuple(v / 255.0 for v in rgb)
    return tuple(min(max(v, 0.0), 1.0) for v in rgb)


def normalized(vector, default=(0.0, 0.0, -1.0)):
    length = math.sqrt(sum(v * v for v in vector))
    if not math.isfinite(length) or length < 1e-12:
        return default
    return tuple(v / length for v in vector)


def read_light(obj) -> Light:
    """``Light`` from a ``FoamCADLight`` object; a spot's direction comes from Location -> Target when both differ."""
    kind = _choice(obj, "Kind", (POINT, DIRECTIONAL, SPOT), DIRECTIONAL)
    location = _vector(obj, "Location", (0.0, 0.0, 0.0))
    direction = _vector(obj, "Direction", (0.0, 0.0, -1.0))
    if kind == SPOT and hasattr(obj, "Target"):
        target = _vector(obj, "Target", location)
        aim = tuple(t - s for t, s in zip(target, location))
        if math.sqrt(sum(v * v for v in aim)) > 1e-9:
            direction = aim
    on = bool(getattr(obj, "Visibility", True))  # a light's on/off switch is its Visibility (A2)
    return Light(
        name=str(getattr(obj, "Name", "")), label=str(getattr(obj, "Label", getattr(obj, "Name", ""))),
        kind=kind, on=on, color=_color(obj), intensity=_number(obj, "Intensity", 0.6, 0.0, 10.0),
        location=location, direction=normalized(direction),
        cutoff_deg=_number(obj, "CutOffAngle", 30.0, 1.0, 90.0), drop_off=_number(obj, "DropOffRate", 0.0, 0.0, 1.0),
        casts=bool(_value(obj, "CastShadows", False)))


# ------------------------------------------------------------------ shadows
def shadow_map_size(quality: str, max_texture: int | None) -> int:
    """The shadow map side for ``quality``, never above the GPU's ``GL_MAX_TEXTURE_SIZE`` (a power of two)."""
    wanted = MAP_SIZE.get(quality, MAP_SIZE[DEFAULT_QUALITY])
    if max_texture and max_texture > 0:
        cap = 1 << (int(max_texture).bit_length() - 1)
        wanted = min(wanted, cap)
    return wanted


def shadow_precision(quality: str, max_texture: int | None) -> float:
    """Coin's ``SoShadowGroup.precision``: the map is ``precision * GL_MAX_TEXTURE_SIZE`` rounded UP to a power of
    two, so this stays just below the wanted size."""
    size = float(max_texture) if max_texture and max_texture > 0 else 16384.0
    wanted = shadow_map_size(quality, max_texture)
    return min(1.0, (wanted - 1.0) / size)


def fit_box(box):
    """(center, size) the shadow map of a directional light is aimed at: the model with a 5 % margin, never flat.

    None asks Coin for its automatic box ((-1, -1, -1))."""
    if box is None:
        return (0.0, 0.0, 0.0), (-1.0, -1.0, -1.0)
    center = tuple((box[i] + box[i + 3]) / 2.0 for i in range(3))
    extent = max(box[3] - box[0], box[4] - box[1], box[5] - box[2], 1e-3)
    size = tuple(max(box[i + 3] - box[i], 0.02 * extent) * 1.05 for i in range(3))
    return center, size


# -------------------------------------------------------------- ambient occlusion
def diagonal(box) -> float:
    if box is None:
        return 0.0
    return math.sqrt(sum((box[i + 3] - box[i]) ** 2 for i in range(3)))


def auto_ao_radius(box) -> float:
    """6 % of the scene diagonal, rounded to two significant digits so small edits do not rebuild the pass."""
    radius = AO_AUTO_FRACTION * diagonal(box)
    if not math.isfinite(radius) or radius <= 0.0:
        return 0.0
    return float("%.1e" % radius)


def ao_radius(setting: float, box) -> float:
    """The radius the occlusion pass samples: ``AORadius`` when set, else automatic."""
    return float(setting) if setting and setting > 0.0 else auto_ao_radius(box)


def ao_texture_sizes(width: int, height: int, quality: str, max_texture: int = 8192):
    """((depth w, h), (occlusion w, h)) for a viewport: 16-bit scene texture sides, at least 8 pixels."""
    _samples, scale, _turns = AO_QUALITY.get(quality, AO_QUALITY[DEFAULT_QUALITY])
    shrink = min(1.0, float(max_texture) / max(width, height, 1))
    w, h = max(int(width * shrink), 8), max(int(height * shrink), 8)
    return (w, h), (max(int(w * scale), 8), max(int(h * scale), 8))


# ---------------------------------------------------------------- shadow catcher
def elevation_deg(direction) -> float:
    """Height of the light above the ground plane, degrees: 90 straight down, 0 grazing, negative from below."""
    dx, dy, dz = normalized(direction)
    return math.degrees(math.asin(max(-1.0, min(1.0, -dz))))


def clamp_elevation(direction, min_slope: float = CATCHER_MIN_SLOPE):
    """``direction`` (light -> scene, unit length) with its z held at ``-min_slope`` or below, azimuth kept.

    A light below the ground or grazing it would throw an endless shadow. As upstream: the unit vector's z is
    clamped and the x, y parts are kept, so the slopes are those of ``(dx, dy, -min_slope)``."""
    dx, dy, dz = normalized(direction if direction is not None else DEFAULT_CATCHER_DIRECTION)
    if dz <= -min_slope:
        return (dx, dy, dz)
    return normalized((dx, dy, -min_slope))


def catcher_slopes(direction):
    """(sx, sy): how far a shadow moves along x and y per unit of height, for the clamped light."""
    dx, dy, dz = clamp_elevation(direction)
    return dx / -dz, dy / -dz


def catcher_footprint(box, direction, margin: float = CATCHER_MARGIN):
    """(cx, cy, side, z0): the square on the ground (the lowest point of ``box``) that holds the whole shadow."""
    x0, y0, z0, x1, y1, z1 = box
    sx, sy = catcher_slopes(direction)
    height = max(z1 - z0, 0.0)
    fx0, fx1 = min(x0, x0 + sx * height), max(x1, x1 + sx * height)
    fy0, fy1 = min(y0, y0 + sy * height), max(y1, y1 + sy * height)
    side = max(fx1 - fx0, fy1 - fy0, 1e-6) * (1.0 + 2.0 * margin)
    return (fx0 + fx1) / 2.0, (fy0 + fy1) / 2.0, side, z0


def catcher_matrix(direction, z0: float, flatten: float = CATCHER_FLATTEN):
    """Row-vector 4x4 (Coin's SbMatrix order) taking p to where its shadow falls on the plane z = z0:
    (x + sx (z - z0), y + sy (z - z0), z0 + flatten (z - z0))."""
    sx, sy = catcher_slopes(direction)
    return (1.0, 0.0, 0.0, 0.0,
            0.0, 1.0, 0.0, 0.0,
            sx, sy, flatten, 0.0,
            -sx * z0, -sy * z0, z0 * (1.0 - flatten), 1.0)


def catcher_direction(lights):
    """Direction of the first shadow-casting light that is on (any kind with a direction), else the default."""
    for light in lights:
        if light.on and light.casts and light.kind != POINT:
            return light.direction
    return DEFAULT_CATCHER_DIRECTION


def catcher_blur(softness: float) -> float:
    return 0.002 + 0.03 * min(max(softness, 0.0), 1.0)


# ------------------------------------------------------------------ light budget
def light_budget(lights, used_by_view: int, maximum: int = MAX_GL_LIGHTS):
    """(kept, dropped): the lights that are on and fit beside the view's own ``used_by_view`` lights.

    Shadow casters are kept first, then document order; lights that are off cost nothing and are always kept."""
    free = max(maximum - max(int(used_by_view), 1), 0)
    on = [light for light in lights if light.on]
    if len(on) <= free:
        return list(lights), []
    ranked = sorted(on, key=lambda light: not light.casting)  # stable: document order within each class
    keep = {light.name for light in ranked[:free]}
    dropped = [light for light in on if light.name not in keep]
    return [light for light in lights if not light.on or light.name in keep], dropped


# ------------------------------------------------------------------ navigation
def paused_effects(mode: str, navigating: bool) -> dict:
    """What is switched off while the camera moves; the catcher costs nothing then and never pauses."""
    mode = m.canonical_choice("WhileNavigating", mode)
    if not navigating or mode == KEEP:
        return {"shadows": False, "ao": False}
    if mode == PAUSE_AO:
        return {"shadows": False, "ao": True}
    return {"shadows": True, "ao": True}


# ------------------------------------------------------------------ toggles (ribbon and MCP)
#: Ribbon / MCP ``view_style`` key (the ``CAD.SCENE.SET`` key) -> ``FoamCADScene`` property (PLAN-028 A1).
TOGGLES = {"shadows": "Shadows", "shadow_catcher": "ShadowCatcher", "ambient_occlusion": "AmbientOcclusion"}
SCENE_SET = m.OP_SET


def toggle_state(settings: Settings) -> dict:
    """{toggle key: on} of a document's settings."""
    return {"shadows": settings.shadows, "shadow_catcher": settings.catcher, "ambient_occlusion": settings.ao}


def toggle_params(wanted: dict, settings: Settings) -> dict:
    """The ``CAD.SCENE.SET`` params for the toggles in ``wanted`` ({key in TOGGLES: bool}) that change; {} for none.

    One operation, one undo step; when it turns shadows on with no light casting, CAD.SCENE.SET adds the Sun in
    the same step (PLAN-028 A3) and says so in its warnings."""
    unknown = sorted(set(wanted) - set(TOGGLES))
    if unknown:
        raise ValueError("unknown effect(s) %s; the effects are %s" % (", ".join(unknown), ", ".join(TOGGLES)))
    current = toggle_state(settings)
    return {key: bool(value) for key, value in wanted.items() if bool(value) != current[key]}


__all__ = [
    "SCENE_SET", "TOGGLES", "toggle_params", "toggle_state", "is_scene_object",
    "AO_QUALITY", "CATCHER_MIN_ELEVATION_DEG", "CATCHER_MIN_SLOPE", "CATCHER_RESOLUTION", "DEFAULT_NAVIGATION_MODE",
    "DEFAULT_RESUME_DELAY_MS", "KEEP", "Light", "MAP_SIZE", "MAX_GL_LIGHTS", "NAVIGATION_MODES", "PAUSE_AO",
    "PAUSE_ALL", "QUALITIES", "Settings", "ao_radius", "ao_texture_sizes", "auto_ao_radius", "catcher_blur",
    "catcher_direction", "catcher_footprint", "catcher_matrix", "catcher_slopes", "clamp_elevation", "elevation_deg",
    "fit_box", "light_budget", "light_objects", "normalized", "paused_effects", "read_light", "read_settings",
    "scene_object", "shadow_map_size", "shadow_precision",
]
