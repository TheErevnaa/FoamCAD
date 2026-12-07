# SPDX-License-Identifier: LGPL-2.1-or-later
# Copyright (c) 2026 FoamCAD contributors
# Copyright (c) 2025-2026 OficineRobotica
# Ported from ShowRoom (create_scene_config.py, CoinLights/*.py, HelperTools/dynamic_grid.py,
# SceneFX/textures.py), LGPL-2.1-or-later; modified for FoamCAD: the fields are a pure table that the facade
# validates, and the document objects are FoamCAD's own (foamcad/scene/objects.py).
"""The scene contract (PLAN-028 A1, A2, A4): what a FoamCAD document stores about its display scene.

Pure Python, importable without FoamCAD. Three kinds of document object carry the scene; their property names,
types, defaults and limits are the tables below, and the facade operations in ``OPERATIONS`` are the only way
anything writes them (GUI, MCP and scripts alike):

* ``FoamCADScene``  -- one per document (``SCENE_OBJECT``): the effect settings (A1). A group; the lights and the
  grid of the document are its members.
* ``FoamCADLight``  -- any number: ``Kind`` Point / Directional / Spot (A2). Visibility of the object is the
  light's on/off switch.
* ``FoamCADGrid``   -- any number (``GRID_OBJECT`` is the name prefix): the dynamic grids (A4, drawn by lane
  SR-3; several per document since PLAN-028 PC, parity row GR25).
* ``FoamCADSceneFolder`` -- a plain tree folder holding the lights of one rig (Three-point, Studio).

Texture properties (A4) live on the shape objects themselves; their names are ``TEXTURE_FIELDS``.

Each field has a facade key (snake_case, what ``CAD.SCENE.SET`` / ``CAD.SCENE.LIGHT.SET`` /
``CAD.SCENE.GRID.SET`` take) and a property name (CamelCase, what the document object and the view code read).
``validate`` turns facade params into {property: value}, refusing anything out of range with the reason.

Every object carries ``TYPE_PROPERTY`` = ``"Scene"`` / ``"Light"`` / ``"Grid"``; ``scene_type(obj)`` reads it, so
view code never has to guess from names.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any, Iterable

# --------------------------------------------------------------------------------------------- operations

OP_ENSURE = "CAD.SCENE.ENSURE"
OP_SET = "CAD.SCENE.SET"
OP_RESET = "CAD.SCENE.RESET"
OP_LIGHT_ADD = "CAD.SCENE.LIGHT.ADD"
OP_LIGHT_SET = "CAD.SCENE.LIGHT.SET"
OP_LIGHT_DELETE = "CAD.SCENE.LIGHT.DELETE"
OP_RIG = "CAD.SCENE.RIG"
OP_GRID_SET = "CAD.SCENE.GRID.SET"
OPERATIONS = (OP_ENSURE, OP_SET, OP_RESET, OP_LIGHT_ADD, OP_LIGHT_SET, OP_LIGHT_DELETE, OP_RIG, OP_GRID_SET)

# ------------------------------------------------------------------------------------------ object identity

SCENE_OBJECT = "FoamCADScene"          # Name of the one scene object of a document
LIGHT_OBJECT = "FoamCADLight"          # Name prefix of the lights (FoamCADLight, FoamCADLight001, ...)
GRID_OBJECT = "FoamCADGrid"            # Name prefix of the dynamic grids (FoamCADGrid, FoamCADGrid001, ...)
FOLDER_OBJECT = "FoamCADSceneFolder"   # Name prefix of a light rig's tree folder inside the scene (PLAN-028 PA)
TYPE_PROPERTY = "FoamCADSceneType"     # hidden string property on each: TYPE_SCENE / TYPE_LIGHT / TYPE_GRID
TYPE_SCENE, TYPE_LIGHT, TYPE_GRID, TYPE_FOLDER = "Scene", "Light", "Grid", "Folder"
SCENE_TYPES = (TYPE_SCENE, TYPE_LIGHT, TYPE_GRID, TYPE_FOLDER)

#: User preferences holding the default scene (the "Scene" section of the FoamCAD preferences page). Keys are
#: the scene property names (``ShadowDarkness`` ...) plus the GUI keys in ``GUI_PREFERENCES``.
PREFERENCES_PATH = "User parameter:BaseApp/Preferences/Mod/FoamCAD/Scene"
#: GUI-only preferences in the same group: key -> default.
GUI_PREFERENCES = {
    "FloatingLightCard": True,     # show the floating light card in the view corner when a light is selected
    "ShowGizmos": True,            # new lights show their gizmo
    "GizmoSize": "M",              # S / M / L
    "SnapTarget": True,            # a spot's target snaps to the surface under the cursor
    "TextureTileSize": 0.0,        # mm; 0 = from the object (SR-3)
}
GIZMO_SIZES = {"S": 0.8, "M": 1.0, "L": 1.25}

# PLAN-028 PB --------------------------------------------------------------- new-document scene and panels
#: Preferences of the reference ShowRoom 1.3.0 Utils/prefs.py, same group as the scene defaults: key -> default.
PB_PREFERENCES = {
    "AutoScene": True,             # a new document gets the scene, the start rig and the grid (PF01)
    "StartRig": "Three-point",     # None / Sun / Three-point / Studio (PF02)
    "AutoGrid": True,              # the new-document scene has the dynamic grid (PF03)
    "AutoGroundPlane": False,      # ... with its ground plane (PF04)
    "AutoSceneOnOpen": False,      # an opened document without a scene gets one (PF05)
    "UserTextureDir": "",          # folder whose images join the texture gallery (PF06)
    "DefGridStyle": "Grid",        # style of a new grid (PF07)
    "FontScale": 1.0,              # text size of the scene panels and the light card, 0.8..1.4 (PF08)
    "FloatingPanel": False,        # the property view floats over the 3D view (PF34)
    "PanelVisibility": "Fixed",    # Fixed / Rolled up / Autohide
    "AutoTask": True,              # a task dialog shows in the floating panel
    "KeepOpenOnTask": True,        # the floating panel stays open while a task runs
    "ShowOnSelection": True,       # a rolled up / hidden panel opens on a selection
    "PanelAnimMs": 200,            # roll up / slide time, 0..2000 ms
    "PanelEasing": "OutQuart",     # the curve of that animation (PANEL_EASINGS)
    "PanelGeometry": "",           # "x,y,w,h" of the floating panel; x < 0 counts from the right edge
    "WarnDisplayTools": True,      # warn once when the older Display Tools add-on is installed (OT02)
}
GUI_PREFERENCES.update(PB_PREFERENCES)
#: the reference's key of the one-time warning about the older add-on (OT02)
WARN_ADDON_KEY = "WarnDisplayTools"
RIG_NONE = "None"
#: StartRig choices, the reference order
START_RIGS = ("None", "Sun", "Three-point", "Studio")
PANEL_VISIBILITIES = ("Fixed", "Rolled up", "Autohide")
#: stock QEasingCurve names, the reference's order
PANEL_EASINGS = ("OutQuart", "OutCubic", "OutQuint", "OutExpo", "OutBack", "InOutExpo", "InOutCubic", "Linear")
FONT_SCALE_RANGE = (0.8, 1.4)
#: CAD.SCENE.ENSURE keys of the new-document scene (SC19); ``populate: true`` fills the others from PB_PREFERENCES
POPULATE_KEYS = ("populate", "rig", "grid", "ground_plane", "grid_style", "switches", "view_direction", "view_up")

#: OpenGL fixed-function lights; the viewer's headlight, backlight and fill light take three of them.
MAX_GL_LIGHTS = 8
STOCK_LIGHTS = 3


class SceneError(ValueError):
    """A scene request the contract refuses; the message says why. The facade reports it as INVALID_INPUT."""

    error_code = "INVALID_INPUT"


# ----------------------------------------------------------------------------------------------- the fields

#: Field kinds -> the document property type that stores them.
PROPERTY_TYPES = {
    "bool": "App::PropertyBool",
    "float": "App::PropertyFloat",
    "int": "App::PropertyInteger",
    "enum": "App::PropertyEnumeration",
    "length": "App::PropertyLength",
    "distance": "App::PropertyDistance",
    "angle": "App::PropertyAngle",
    "color": "App::PropertyColor",
    "vector": "App::PropertyVector",
    "placement": "App::PropertyPlacement",  # PLAN-028 PC (GR02): ((x, y, z), (q0, q1, q2, q3))
}


@dataclass(frozen=True)
class Field:
    """One stored setting: facade key, property name, kind, default and limits."""

    key: str
    name: str
    kind: str
    default: Any
    group: str
    doc: str
    minimum: float | None = None
    maximum: float | None = None
    choices: tuple = ()
    #: a value of exactly zero is refused (TurntablePeriod)
    nonzero: bool = False

    @property
    def property_type(self) -> str:
        return PROPERTY_TYPES[self.kind]


# A1 -------------------------------------------------------------------------------------- scene settings

SHADOW_QUALITIES = ("Low", "Medium", "High")
#: shadow map size per quality (pixels a side)
SHADOW_MAP_SIZES = {"Low": 1024, "Medium": 2048, "High": 4096}
AO_QUALITIES = ("Low", "Medium", "High")
#: PLAN-028 PB (SC12): the stored strings of the reference ShowRoom 1.3.0 add-on
NAV_PAUSE_ALL, NAV_PAUSE_AO, NAV_KEEP = "Pause all effects", "Pause ambient occlusion", "Keep effects"
NAVIGATION_MODES = (NAV_PAUSE_ALL, NAV_PAUSE_AO, NAV_KEEP)
#: PLAN-028 PB (SC12): the short names stored before still read and coerce ({property: {lower name: choice}})
ENUM_ALIASES = {"WhileNavigating": {"pause all": NAV_PAUSE_ALL, "pause ao": NAV_PAUSE_AO, "keep": NAV_KEEP}}
#: AORadius 0 = automatic: this fraction of the scene's diagonal
AO_AUTO_RADIUS_FRACTION = 0.06

SCENE_FIELDS: tuple[Field, ...] = (
    Field("shadows", "Shadows", "bool", True, "Shadows",
          "Real-time shadows cast by the directional and spot lights that have CastShadows on"),
    Field("shadow_darkness", "ShadowDarkness", "float", 0.5, "Shadows", "How dark the shadows are, 0..1",
          0.0, 1.0),
    Field("shadow_softness", "ShadowSoftness", "float", 0.3, "Shadows", "Blur of the shadow borders, 0..1",
          0.0, 1.0),
    Field("shadow_quality", "ShadowQuality", "enum", "High", "Shadows",
          "Shadow map resolution: Low 1024, Medium 2048, High 4096 pixels", choices=SHADOW_QUALITIES),
    Field("shadow_catcher", "ShadowCatcher", "bool", False, "Shadows",
          "Soft shadow of the model on an invisible ground at the lowest point of the scene"),
    Field("ambient_occlusion", "AmbientOcclusion", "bool", True, "Ambient occlusion",
          "Screen-space ambient occlusion: darkens creases, holes and contact areas"),
    Field("ao_intensity", "AOIntensity", "float", 1.0, "Ambient occlusion", "Strength of the darkening, 0..4",
          0.0, 4.0),
    Field("ao_radius", "AORadius", "length", 0.0, "Ambient occlusion",
          "Distance within which surfaces occlude each other; 0 = automatic (6 % of the scene size)", 0.0, None),
    Field("ao_quality", "AOQuality", "enum", "High", "Ambient occlusion",
          "Number of samples and resolution of the effect", choices=AO_QUALITIES),
    Field("while_navigating", "WhileNavigating", "enum", NAV_PAUSE_ALL, "Performance",
          "What the effects do while the view is orbited, panned or zoomed", choices=NAVIGATION_MODES),
    Field("navigation_resume_delay", "NavigationResumeDelay", "int", 250, "Performance",
          "Milliseconds the view stays still before paused effects come back, 0..5000", 0, 5000),
    Field("turntable_period", "TurntablePeriod", "float", 15.0, "Turntable",
          "Seconds for one full turn of the live turntable; negative turns the other way", -3600.0, 3600.0,
          nonzero=True),
)

#: PLAN-028 PB (SC18): the on/off effects. A scene made on the way (a light, a rig, the grid, a toggle) starts
#: with them off, as the reference's createSceneFolder does; Scene Settings and AutoScene apply the defaults.
SWITCHES = ("Shadows", "AmbientOcclusion", "ShadowCatcher")

# A2 ---------------------------------------------------------------------------------------------- lights

KIND_POINT, KIND_DIRECTIONAL, KIND_SPOT = "Point", "Directional", "Spot"
LIGHT_KINDS = (KIND_POINT, KIND_DIRECTIONAL, KIND_SPOT)
#: kinds that can cast shadows (a point light cannot: SoShadowGroup has no cube maps)
CASTING_KINDS = (KIND_DIRECTIONAL, KIND_SPOT)
#: the viewer's headlight is already at full strength; an extra light at 1.0 burns the scene out
DEFAULT_INTENSITY = 0.6
DEFAULT_LIGHT_COLOR = (1.0, 0.94, 0.91)
DEFAULT_DIRECTION = (0.35, 0.6, -1.0)   # not normalised; normalise() before storing

LIGHT_FIELDS: tuple[Field, ...] = (
    Field("kind", "Kind", "enum", KIND_DIRECTIONAL, "Light",
          "Point (shines every way), Directional (parallel rays, a sun) or Spot (a cone); fixed once added",
          choices=LIGHT_KINDS),
    Field("color", "Color", "color", DEFAULT_LIGHT_COLOR, "Light", "Colour of the light"),
    Field("intensity", "Intensity", "float", DEFAULT_INTENSITY, "Light", "Intensity of the light, 0..1",
          0.0, 1.0),
    Field("location", "Location", "vector", (0.0, -1.0, 0.0), "Light",
          "Position of a point or spot light, mm"),
    Field("target", "Target", "vector", (0.0, 0.0, 0.0), "Light",
          "Point a spot light aims at; moving the light keeps it aimed there", ),
    Field("direction", "Direction", "vector", DEFAULT_DIRECTION, "Light",
          "Direction the light travels (directional, spot); linked to Azimuth/Elevation and Target"),
    Field("azimuth", "Azimuth", "angle", 0.0, "Sun position",
          "Compass direction a directional light comes from: 0 = from +Y, 90 = from +X; linked to Direction",
          0.0, 360.0),
    Field("elevation", "Elevation", "angle", 45.0, "Sun position",
          "Height of a directional light above the horizon, -90..90 deg; linked to Direction", -90.0, 90.0),
    Field("cut_off_angle", "CutOffAngle", "angle", 45.0, "Spot", "Half angle of a spot light's cone, 1..90 deg",
          1.0, 90.0),
    Field("drop_off_rate", "DropOffRate", "float", 0.0, "Spot",
          "How fast a spot light fades from its axis to the cone border, 0..1", 0.0, 1.0),
    Field("cast_shadows", "CastShadows", "bool", True, "Light",
          "This light casts shadows when the scene's Shadows are on (directional and spot only)"),
    Field("show_manipulator", "ShowManipulator", "bool", True, "Manipulator",
          "Show the light's gizmo in the 3D view"),
)

#: the fields each kind uses (the others exist on every light, hidden, so the schema is uniform)
KIND_FIELDS = {
    KIND_POINT: ("Kind", "Color", "Intensity", "Location", "ShowManipulator"),
    KIND_DIRECTIONAL: ("Kind", "Color", "Intensity", "Direction", "Azimuth", "Elevation", "CastShadows",
                       "ShowManipulator"),
    KIND_SPOT: ("Kind", "Color", "Intensity", "Location", "Target", "Direction", "CutOffAngle", "DropOffRate",
                "CastShadows", "ShowManipulator"),
}
#: CastShadows of a new light of each kind
DEFAULT_CAST_SHADOWS = {KIND_POINT: False, KIND_DIRECTIONAL: True, KIND_SPOT: False}
#: a kind's own defaults over the shared table (upstream spot_light.py: Direction (-1, 0, 0) and the Target 50 mm
#: down that beam from the default Location)
KIND_DEFAULTS = {KIND_SPOT: {"Direction": (-1.0, 0.0, 0.0), "Target": (-50.0, -1.0, 0.0)}}
#: the light's on/off switch is its Visibility; LIGHT.SET takes it as ``on``
LIGHT_ON_KEY = "on"

RIG_SUN, RIG_THREE_POINT, RIG_STUDIO = "Sun", "Three-point", "Studio"
RIGS = (RIG_SUN, RIG_THREE_POINT, RIG_STUDIO)
#: sun presets of the light card: (azimuth, elevation) in degrees
SUN_PRESETS = {"Morning": (100.0, 18.0), "Noon": (180.0, 62.0), "Evening": (260.0, 14.0)}
#: colour swatches of the light card and the light panel (upstream dtpanels/models.py LIGHT_COLORS)
LIGHT_COLORS = ("#ffffff", "#fff2dc", "#ffe0b3", "#dce8ff", "#ffd2a6")

# A4 ------------------------------------------------------------------------------------ grid and textures

GRID_STYLES = ("Grid", "Compass rose")

GRID_FIELDS: tuple[Field, ...] = (
    Field("size", "Size", "length", 100.0, "Grid", "Length of the side of the grid, mm", 1.0, 1e6),
    Field("spacing", "Spacing", "length", 10.0, "Grid", "Distance between the grid lines, mm", 0.01, 1e6),
    Field("color", "Color", "color", (0.5, 0.5, 0.5), "Grid", "Colour of the grid lines"),
    Field("style", "Style", "enum", "Grid", "Grid", "Square grid, or a compass rose (north = +Y)",
          choices=GRID_STYLES),
    Field("dynamic", "Dynamic", "bool", True, "Grid", "Keep the grid at the lowest point of the visible scene"),
    Field("z_offset", "ZOffset", "distance", 0.0, "Grid",
          "Dynamic grid: distance from the lowest point of the scene (negative = below it), mm"),
    Field("center_on_scene", "CenterOnScene", "bool", False, "Grid", "Dynamic grid: keep it centred under the scene"),
    Field("ground_plane", "GroundPlane", "bool", False, "Ground",
          "Draw a solid plane under the grid; it receives the shadows"),
    Field("ground_color", "GroundColor", "color", (0.85, 0.85, 0.85), "Ground", "Colour of the ground plane"),
    # PLAN-028 PC (GR02): the grid can be moved and turned, as upstream
    Field("placement", "Placement", "placement", ((0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0)), "Base",
          "Position and orientation of the grid: a fixed grid sits here; a dynamic one keeps its turn (and its x, y "
          "unless centred) and takes its height from the scene"),
)
#: CAD.SCENE.GRID.SET key that removes the grid object (``remove: true``)
GRID_REMOVE_KEY = "remove"
# PLAN-028 PC (GR25, GR29): several grids, and the panel's colour presets (upstream dtpanels/models.py)
#: CAD.SCENE.GRID.SET key naming the grid to change (Name or Label); the first grid when left out
GRID_REF_KEY = "grid"
#: CAD.SCENE.GRID.SET key that makes a new grid even when the document has one (``add: true``)
GRID_ADD_KEY = "add"
GRID_COLOR_PRESETS = ("#808080", "#b0b0b0", "#5a5a5a", "#3d7bd6")
GROUND_COLOR_PRESETS = ("#d9d9d9", "#f2f2f2", "#9a9a9a", "#e8e0d0")

#: texture properties on a shape object (A4, SR-3): image embedded in the document, tile size, rotation, source
TEXTURE_IMAGE, TEXTURE_SCALE, TEXTURE_ROTATION, TEXTURE_SOURCE = (
    "TextureImage", "TextureScale", "TextureRotation", "TextureSource")
TEXTURE_FIELDS = (TEXTURE_IMAGE, TEXTURE_SCALE, TEXTURE_ROTATION, TEXTURE_SOURCE)
TEXTURE_PROPERTY_TYPES = {TEXTURE_IMAGE: "App::PropertyFileIncluded", TEXTURE_SCALE: "App::PropertyLength",
                          TEXTURE_ROTATION: "App::PropertyAngle", TEXTURE_SOURCE: "App::PropertyString"}
#: the procedural gallery (generated at runtime; no image files ship) plus the user's own image
TEXTURE_GALLERY = ("Wood", "Brushed metal", "Concrete", "Carbon fibre", "Plastic grain", "Checker")
TEXTURE_NONE, TEXTURE_IMAGE_CHOICE = "None", "Image"
TEXTURE_CHOICES = (TEXTURE_NONE, *TEXTURE_GALLERY, TEXTURE_IMAGE_CHOICE)


# ------------------------------------------------------------------------------------------------ look-ups

def fields_by_key(fields: Iterable[Field]) -> dict[str, Field]:
    return {f.key: f for f in fields}


def fields_by_name(fields: Iterable[Field]) -> dict[str, Field]:
    return {f.name: f for f in fields}


def defaults(fields: Iterable[Field]) -> dict[str, Any]:
    """{property name: default} of a field table."""
    return {f.name: f.default for f in fields}


def scene_type(obj) -> str | None:
    """``"Scene"`` / ``"Light"`` / ``"Grid"`` for a scene object, None for anything else."""
    value = getattr(obj, TYPE_PROPERTY, None) if TYPE_PROPERTY in (getattr(obj, "PropertiesList", None) or ()) \
        else None
    return value if value in SCENE_TYPES else None


_NAME_PREFIXES = (SCENE_OBJECT, LIGHT_OBJECT, GRID_OBJECT)
NAME_PATTERN = "^(" + "|".join(_NAME_PREFIXES) + ")"  # Document.findObjects(Name=...): the same prefix test


def is_scene_object(obj) -> bool:
    """Whether `obj` is scene data (scene, light, grid): never a body, never a feature.

    Cheap for the hot paths (top-level object walks of large assemblies): the Name prefix is checked first."""
    name = getattr(obj, "Name", None)
    if not isinstance(name, str) or not name.startswith(_NAME_PREFIXES):
        return False
    return scene_type(obj) is not None


# --------------------------------------------------------------------------------------------- validation

def _number(value, field: Field) -> float:
    if hasattr(value, "unit") and hasattr(value, "value"):  # a facade Quantity
        from ..cad import units  # noqa: PLC0415 - pure, but keep the contract import-light

        if field.kind == "angle":
            value = units.to_deg(value)
        elif field.kind in ("length", "distance"):
            value = units.to_mm(value)
        else:
            value = units.to_scalar(value, bare_ok=True)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SceneError(f"{field.key} must be a number, not {value!r}")
    value = float(value)
    if not math.isfinite(value):
        raise SceneError(f"{field.key} must be finite")
    return value


def parse_color(value, key: str = "color") -> tuple[float, float, float]:
    """'#RRGGBB', [r, g, b] in 0..1, or [r, g, b] in 0..255 (any component above 1) -> (r, g, b) in 0..1."""
    if isinstance(value, str):
        match = re.fullmatch(r"#?([0-9a-fA-F]{6})", value.strip())
        if not match:
            raise SceneError(f"{key} {value!r} is not '#RRGGBB' or [r, g, b]")
        text = match.group(1)
        return tuple(int(text[i:i + 2], 16) / 255.0 for i in (0, 2, 4))  # type: ignore[return-value]
    try:
        parts = [float(v) for v in value][:4]
    except (TypeError, ValueError):
        raise SceneError(f"{key} {value!r} is not '#RRGGBB' or [r, g, b]") from None
    if len(parts) < 3 or not all(math.isfinite(p) for p in parts):
        raise SceneError(f"{key} {value!r} is not '#RRGGBB' or [r, g, b]")
    parts = parts[:3]
    if any(p > 1.0 for p in parts):
        parts = [p / 255.0 for p in parts]
    if not all(0.0 <= p <= 1.0 for p in parts):
        raise SceneError(f"{key} components must be 0..1 (or 0..255)")
    return tuple(parts)  # type: ignore[return-value]


def parse_vector(value, key: str) -> tuple[float, float, float]:
    """[x, y, z] (numbers or length Quantities) -> (x, y, z) in mm."""
    if isinstance(value, dict):
        value = [value.get(c) for c in ("x", "y", "z")]
    try:
        items = list(value)
    except TypeError:
        raise SceneError(f"{key} must be [x, y, z]") from None
    if len(items) != 3:
        raise SceneError(f"{key} must be [x, y, z]")
    probe = Field(key, key, "length", 0.0, "", "")
    return tuple(_number(v, probe) for v in items)  # type: ignore[return-value]


def canonical_choice(name: str, text: str) -> str:
    """`text` with a legacy alias of property `name` replaced by its current choice (SC12)."""
    return ENUM_ALIASES.get(name, {}).get(str(text).lower(), text)


def parse_placement(value, key: str = "placement"):
    """PLAN-028 PC (GR02): {base: [x, y, z], rotation: [q0, q1, q2, q3]} or {base, axis: [x, y, z], angle: deg}
    (each part optional: the origin, no turn) -> ((x, y, z), unit quaternion). It replaces the whole placement."""
    if not isinstance(value, dict):
        raise SceneError(f"{key} must be {{base: [x, y, z], rotation: [q0, q1, q2, q3]}} or {{base, axis, angle}}")
    unknown = sorted(set(value) - {"base", "rotation", "axis", "angle"})
    if unknown:
        raise SceneError(f"{key}: unknown key(s) {', '.join(unknown)}; it takes base, rotation, axis, angle")
    base = parse_vector(value["base"], f"{key}.base") if value.get("base") is not None else (0.0, 0.0, 0.0)
    if value.get("rotation") is not None and ("axis" in value or "angle" in value):
        raise SceneError(f"{key}: give rotation or axis and angle, not both")
    if value.get("rotation") is not None:
        try:
            q = [float(c) for c in value["rotation"]]
        except (TypeError, ValueError):
            raise SceneError(f"{key}.rotation must be [q0, q1, q2, q3]") from None
        length = math.sqrt(sum(c * c for c in q)) if len(q) == 4 and all(map(math.isfinite, q)) else 0.0
        if length < EPS:
            raise SceneError(f"{key}.rotation must be a non-zero quaternion [q0, q1, q2, q3]")
        return base, tuple(c / length for c in q)
    angle = _number(value.get("angle", 0.0), Field(f"{key}.angle", "", "angle", 0.0, "", ""))
    axis = _normalised(parse_vector(value.get("axis", (0.0, 0.0, 1.0)), f"{key}.axis"))
    if axis is None:
        raise SceneError(f"{key}.axis must not be zero")
    half = math.radians(angle) / 2.0
    return base, (axis[0] * math.sin(half), axis[1] * math.sin(half), axis[2] * math.sin(half), math.cos(half))


def coerce(field: Field, value) -> Any:
    """One facade value -> the stored value for `field`, or SceneError with the reason."""
    if field.kind == "bool":
        if not isinstance(value, bool):
            raise SceneError(f"{field.key} must be true or false")
        return value
    if field.kind == "enum":
        text = canonical_choice(field.name, str(value))
        for choice in field.choices:
            if choice.lower() == text.lower():
                return choice
        raise SceneError(f"{field.key} must be one of {', '.join(field.choices)}, not {value!r}")
    if field.kind == "color":
        return parse_color(value, field.key)
    if field.kind == "vector":
        return parse_vector(value, field.key)
    if field.kind == "placement":
        return parse_placement(value, field.key)
    number = _number(value, field)
    if field.kind == "int":
        if number != int(number):
            raise SceneError(f"{field.key} must be a whole number")
        number = int(number)
    if field.minimum is not None and number < field.minimum:
        raise SceneError(f"{field.key} {number:g} is below the minimum {field.minimum:g}")
    if field.maximum is not None and number > field.maximum:
        raise SceneError(f"{field.key} {number:g} is above the maximum {field.maximum:g}")
    if field.nonzero and number == 0:
        raise SceneError(f"{field.key} cannot be 0")
    return number


def validate(fields: Iterable[Field], params: dict, *, ignore: Iterable[str] = ()) -> dict[str, Any]:
    """Facade params -> {property name: stored value}; unknown keys and bad values are refused with the reason.

    Keys in `ignore` (an op's own non-field keys such as ``light`` or ``name``) are skipped."""
    table = fields_by_key(fields)
    skip = set(ignore)
    out: dict[str, Any] = {}
    unknown = sorted(k for k in params if k not in table and k not in skip)
    if unknown:
        raise SceneError(f"unknown key(s) {', '.join(unknown)}; this takes {', '.join(sorted(table))}")
    for key, value in params.items():
        if key in skip:
            continue
        field = table[key]
        out[field.name] = coerce(field, value)
    return out


# ----------------------------------------------------------------------- light geometry (linked properties)

EPS = 1e-9


def _normalised(v) -> tuple[float, float, float] | None:
    x, y, z = (float(c) for c in v)
    length = math.sqrt(x * x + y * y + z * z)
    if length < EPS:
        return None
    return (x / length, y / length, z / length)


def normalise(v) -> tuple[float, float, float]:
    out = _normalised(v)
    if out is None:
        raise SceneError("a direction cannot be the zero vector")
    return out


def angles_of(direction) -> tuple[float | None, float] | None:
    """(azimuth, elevation) in degrees of the light travelling along `direction`.

    Azimuth is the compass direction the light comes *from* (0 = from +Y, 90 = from +X), elevation its height
    above the horizon. Straight up or down has any azimuth: (None, +-90). None for the zero vector."""
    d = _normalised(direction)
    if d is None:
        return None
    sx, sy, sz = -d[0], -d[1], -d[2]
    elevation = math.degrees(math.asin(max(-1.0, min(1.0, sz))))
    if abs(sx) < 1e-9 and abs(sy) < 1e-9:
        return None, elevation
    return math.degrees(math.atan2(sx, sy)) % 360.0, elevation


def direction_of(azimuth: float, elevation: float) -> tuple[float, float, float]:
    """The unit direction a light coming from (azimuth, elevation) travels in; inverse of `angles_of`."""
    elevation = max(-90.0, min(90.0, float(elevation)))
    az, el = math.radians(float(azimuth)), math.radians(elevation)
    return (-math.sin(az) * math.cos(el), -math.cos(az) * math.cos(el), -math.sin(el))


def spot_direction(location, target) -> tuple[float, float, float] | None:
    """Unit direction from `location` to `target`, None when they coincide."""
    return _normalised(tuple(t - l for t, l in zip(target, location)))


def spot_target(location, direction, target) -> tuple[float, float, float]:
    """The target a new `direction` puts along the beam, at the old target's distance (50 mm if none)."""
    d = normalise(direction)
    distance = math.dist(location, target)
    if distance < 1e-6:
        distance = max(math.sqrt(sum(c * c for c in location)), 50.0)
    return tuple(l + c * distance for l, c in zip(location, d))  # type: ignore[return-value]


def link_light(kind: str, current: dict, changes: dict) -> dict:
    """The full set of property changes for `changes` on a light whose properties are `current`.

    Keeps the linked properties consistent, as the upstream light objects' onChanged did:
    * Directional: Direction <-> Azimuth/Elevation (whichever was given wins; Direction wins over both);
    * Spot: Location/Target -> Direction (the light stays aimed at the target); Direction -> Target (moved along
      the new beam at the same distance). Target wins over Direction if both are given.
    Returns `changes` plus the derived properties. Pure; SceneError for a zero direction or a spot whose
    location equals its target."""
    out = dict(changes)
    if kind == KIND_DIRECTIONAL:
        if "Direction" in out:
            out["Direction"] = normalise(out["Direction"])
            angles = angles_of(out["Direction"])
            azimuth, elevation = angles  # type: ignore[misc]
            if azimuth is not None:
                out["Azimuth"] = azimuth
            out["Elevation"] = elevation
        elif "Azimuth" in out or "Elevation" in out:
            azimuth = out.get("Azimuth", current.get("Azimuth", 0.0))
            elevation = out.get("Elevation", current.get("Elevation", 45.0))
            out["Azimuth"] = float(azimuth) % 360.0
            out["Elevation"] = float(elevation)
            out["Direction"] = direction_of(azimuth, elevation)
    elif kind == KIND_SPOT:
        location = tuple(out.get("Location", current.get("Location", (0.0, 0.0, 0.0))))
        target = tuple(out.get("Target", current.get("Target", (0.0, 0.0, 0.0))))
        if "Location" in out or "Target" in out:
            d = spot_direction(location, target)
            if d is None:
                raise SceneError("a spot light's location and target cannot be the same point")
            out["Direction"] = d
        elif "Direction" in out:
            out["Direction"] = normalise(out["Direction"])
            out["Target"] = spot_target(location, out["Direction"], target)
    elif "Direction" in out:
        out["Direction"] = normalise(out["Direction"])
    return out


# ------------------------------------------------------------------------------------- the 8-light budget

@dataclass(frozen=True)
class LightSlot:
    """What the budget needs to know about one light."""

    name: str
    kind: str
    on: bool = True
    cast_shadows: bool = False


def light_budget(lights: Iterable[LightSlot], *, shadows: bool = False,
                 available: int = MAX_GL_LIGHTS - STOCK_LIGHTS) -> tuple[list[str], list[str]]:
    """(kept, left out) light names within the OpenGL budget. Lights that are off take no slot.

    With the scene's shadows on, the lights that cast shadows (directional and spot with CastShadows) are kept
    first; the rest follow in document order. The order of `kept` is document order."""
    on = [light for light in lights if light.on]
    order = list(on)
    if shadows:
        order.sort(key=lambda light: 0 if (light.cast_shadows and light.kind in CASTING_KINDS) else 1)
    chosen = {light.name for light in order[:max(0, int(available))]}
    kept = [light.name for light in on if light.name in chosen]
    left = [light.name for light in on if light.name not in chosen]
    return kept, left


def budget_notice(left_out: list[str], available: int = MAX_GL_LIGHTS - STOCK_LIGHTS) -> str:
    """The notice that names the lights left out ('' when none are)."""
    if not left_out:
        return ""
    return (f"Only {available} scene lights can shine at once (OpenGL allows {MAX_GL_LIGHTS}; the viewer's "
            f"headlight, backlight and fill light take {STOCK_LIGHTS}). Left out: {', '.join(left_out)}. "
            "Switch a light off or delete one to bring them back.")
