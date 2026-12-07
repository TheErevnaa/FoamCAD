# SPDX-License-Identifier: LGPL-2.1-or-later
"""Parameter spec of the CAD.SCENE.* operations (PLAN-028), merged into ``param_spec.SPEC``.

Built from the field tables of ``scene/model.py`` (the handlers in ``scene/handlers.py`` validate with the same
tables), so a key, its type and its default cannot drift from what the handler reads.
"""

from __future__ import annotations

from ..scene import model as m
from .param_spec import P
from .value_types import BOOLEAN, NAME, NUMBER, STRING, AnyOf, Enum, Integer, ListOf, Mapping, Number, QuantityType, Vector

_LENGTH = QuantityType("length", bare_ok=True, bare_meaning="mm")
_ANGLE = QuantityType("angle", bare_ok=True, bare_meaning="degrees")
_COLOR = AnyOf(STRING, Vector(NUMBER, 3))
_POINT = Vector(_LENGTH, 3)
_DIRECTION = Vector(NUMBER, 3)
#: PLAN-028 PC (GR02): a grid's placement, replaced as a whole
_PLACEMENT = Mapping({"base": _POINT, "rotation": Vector(NUMBER, 4), "axis": _DIRECTION, "angle": _ANGLE},
                     extra=False, text="{base: [x, y, z], rotation: [q0, q1, q2, q3]} or {base, axis, angle}")

#: the keys whose plain numbers are no length or angle (params.DIMENSIONLESS)
DIMENSIONLESS_KEYS = {
    m.OP_SET: tuple(f.key for f in m.SCENE_FIELDS if f.kind == "float"),
    m.OP_LIGHT_ADD: tuple(f.key for f in m.LIGHT_FIELDS if f.kind == "float"),
    m.OP_LIGHT_SET: tuple(f.key for f in m.LIGHT_FIELDS if f.kind == "float"),
}


def _source(choices) -> str:
    """BUG-265: an enum reads the contract's own table ("scene.model:NAME"), never a copy of it."""
    name = next(n for n, v in vars(m).items() if n.isupper() and v == tuple(choices))
    return f"scene.model:{name}"


def _type(field: m.Field):
    if field.kind == "bool":
        return BOOLEAN
    if field.kind == "enum":
        # PLAN-028 PB (SC12): the short names stored before still coerce in the handler, so the spec takes them too
        return Enum(source=_source(field.choices), case_insensitive=True,
                    aliases=m.ENUM_ALIASES.get(field.name, {}))
    if field.kind == "int":
        return Integer(field.minimum, field.maximum)
    if field.kind == "float":
        return Number(field.minimum, field.maximum)
    if field.kind in ("length", "distance"):
        return _LENGTH
    if field.kind == "angle":
        return _ANGLE
    if field.kind == "color":
        return _COLOR
    if field.kind == "vector":
        return _DIRECTION if field.name == "Direction" else _POINT
    if field.kind == "placement":
        return _PLACEMENT
    raise ValueError(field.kind)


def _default(field: m.Field) -> str:
    value = field.default
    if field.kind == "placement":
        return "the origin, no turn"
    if isinstance(value, tuple):
        return "[" + ", ".join(f"{v:g}" for v in value) + "]"
    return repr(value)


def _entries(fields, skip=()) -> dict:
    return {f.key: P(_type(f), f.doc + ".", default=_default(f) if f.key != "kind" else None)
            for f in fields if f.key not in skip}


_LIGHT_REF = P(NAME, "The light to change: its name (FoamCADLight...) or label.", required=True)
_ON = P(BOOLEAN, "Switch the light on or off (its visibility).", default="True")
_LABEL = P(NAME, "Label of the light in the tree.", default="the kind's name (Sun, Spot light, Point light)")
_VIEW_DIRECTION = P(_DIRECTION, "Direction the view looks along; the lights are placed for it.",
                    default="[-1, 1, -1] (isometric)")
_SCENE_BOX = P(Vector(_LENGTH, 6), "Box of the visible model [xmin, ymin, zmin, xmax, ymax, zmax] to place against; "
               "the GUI passes its cached box so the operation measures nothing.", default="None (measured)")
_VIEW_UP = P(_DIRECTION, "Up direction of the view.", default="[0, 0, 1]")

SCENE_SPEC = {
    m.OP_ENSURE: {  # PLAN-028 PB (SC19): no keys = the bare scene; keys = the new-document scene, one undo step
        "populate": P(BOOLEAN, "Fill the keys not given from the AutoScene preferences (StartRig, AutoGrid, "
                      "AutoGroundPlane, DefGridStyle) and switch the default effects on.", default="False"),
        "rig": P(Enum(source=_source(m.START_RIGS), case_insensitive=True), "Start rig added to the scene.",
                 default="'None'"),
        "grid": P(BOOLEAN, "Add the dynamic grid when the document has none.", default="False"),
        "ground_plane": P(BOOLEAN, "The added grid draws its ground plane.", default="False"),
        "grid_style": P(Enum(source=_source(m.GRID_STYLES), case_insensitive=True), "Style of the added grid.",
                        default="'Grid'"),
        "switches": P(BOOLEAN, "Set Shadows, AmbientOcclusion and ShadowCatcher to the preference defaults.",
                      default="False"),
        "view_direction": _VIEW_DIRECTION,
        "view_up": _VIEW_UP,
    },
    m.OP_SET: _entries(m.SCENE_FIELDS),
    m.OP_RESET: {
        "factory": P(BOOLEAN, "Reset to FoamCAD's factory defaults instead of the preference defaults.",
                     default="False"),
    },
    m.OP_LIGHT_ADD: {
        **_entries(m.LIGHT_FIELDS),
        "kind": P(Enum(source=_source(m.LIGHT_KINDS), case_insensitive=True), "Point, Directional (a sun) or Spot.",
                  default="'Directional'"),
        "label": _LABEL,
        m.LIGHT_ON_KEY: _ON,
        "scene_box": _SCENE_BOX,
    },
    m.OP_LIGHT_SET: {
        **_entries(m.LIGHT_FIELDS, skip=("kind",)),
        "light": _LIGHT_REF,
        "kind": P(Enum(source=_source(m.LIGHT_KINDS), case_insensitive=True),
                  "The light's own kind (accepted as a check; a kind is fixed once added).", default="None"),
        "label": P(NAME, "New label of the light.", default="None (unchanged)"),
        m.LIGHT_ON_KEY: P(BOOLEAN, "Switch the light on or off (its visibility).", default="None (unchanged)"),
    },
    m.OP_LIGHT_DELETE: {
        "light": P(NAME, "The light to delete: its name or label.", default="None (give lights)"),
        "lights": P(ListOf(NAME, min_items=1), "The lights to delete: names or labels.", default="None"),
    },
    m.OP_RIG: {
        "rig": P(Enum(source=_source(m.RIGS), case_insensitive=True), "Sun, Three-point (key casts shadows, fill, rim) or Studio "
                 "(soft top light and two side lights).", required=True),
        "view_direction": _VIEW_DIRECTION,
        "view_up": _VIEW_UP,
    },
    m.OP_GRID_SET: {
        **_entries(m.GRID_FIELDS),
        m.GRID_REMOVE_KEY: P(BOOLEAN, "Delete the dynamic grid (no other keys).", default="False"),
        "fit": P(BOOLEAN, "Size the grid to the visible model (1.5 x its diagonal, 20 lines a side; a compass rose "
                 "just around it). A new grid, or a change of style, is fitted without it.",
                 default="False"),
        "scene_box": _SCENE_BOX,
        # PLAN-028 PC (GR25): several grids
        m.GRID_REF_KEY: P(NAME, "The grid to change or remove (Name or Label).", default="None (the first grid)"),
        m.GRID_ADD_KEY: P(BOOLEAN, "Make a new grid even when the document has one (fitted to the model unless "
                          "size or spacing is given).", default="False"),
    },
}
