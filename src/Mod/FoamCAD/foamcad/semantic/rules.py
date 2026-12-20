# SPDX-License-Identifier: LGPL-2.1-or-later
"""Rule-based selection: the §12.8 predicate engine.

§12.8 lists eighteen predicate families and then adds the two requirements that
shape this module more than the list does:

    Rules must be previewable and must report how many entities they match.

and, from §6.1:

    Convert a saved selection into a dynamic rule.
    Reinvoke a saved selection after geometry changes.

A rule is therefore not a filter expression that runs once. It is an
*engineering statement* -- "the boundary is every planar face whose normal
opposes the flow direction" -- that must survive being written to a project
file, read back, and re-evaluated against geometry it has never seen. §3.6
("names are engineering data") applies to the rule that produces the name just
as much as to the name, so every predicate here serializes to a plain dict and
parses back to an equal object.

Two design rules follow from that, and both are load-bearing:

  * **Predicates are pure functions of an `EntityInfo` record**, never of a
    live kernel handle. The adapter reads each face once; a predicate that
    re-queried OCCT per candidate would make a rule O(n) kernel calls, and
    would make this module untestable without a runtime. That is the same
    choice `direct/selection.py` made, for the same reason.
  * **Absence is not a match.** A radius predicate asked about a planar face
    returns False rather than raising. A rule evaluated against a changed model
    must degrade to "matches fewer things", never to an exception in the middle
    of a reconciliation -- §12.13 puts rule-based selectors at rung 7 of the
    remapping ladder, and a rung that can throw is a rung that cannot be
    climbed automatically.

Relationship to `direct/selection.py`: that module holds the *interactive*
pairwise intents (§7.1 -- "grow from this face to its tangent chain"), which
are a function of a seed and a candidate. This module holds the *persisted*
rule predicates, which are a function of one entity and a document-level
context. §6.1 forbids two incompatible selection models, and there is only one
here: both operate on the same extracted data, and `entity_from_face_info`
is the bridge. The layering runs one way -- `direct` may read this module, and
this module imports nothing from an adapter package, so it stays loadable in a
Worker (§19.5).
"""

from __future__ import annotations

import fnmatch
import math
import re
from collections.abc import Mapping as MappingABC
from dataclasses import dataclass, field, replace
from enum import Enum
from typing import Any, ClassVar, Iterable, Mapping, Sequence

from .ids import IdKind, SemanticId, new_selection_rule_id
from .region import SurfaceType

#: Slack on range comparisons. A user who types "area between 100 and 200" and
#: gets a 200.0000000001 mm2 face excluded has been failed by binary floating
#: point, not by the rule.
RANGE_SLACK = 1e-9

#: Default angular tolerance for direction predicates, in degrees. Not 1e-9:
#: an imported STEP face normal is the result of a fit, and a rule that only
#: matches an exactly axis-aligned normal matches nothing on real geometry.
DEFAULT_ANGLE_TOL_DEG = 0.1

#: Default linear tolerance, in the document's length unit (mm internally).
DEFAULT_LINEAR_TOL = 1e-6


class RuleError(ValueError):
    """A rule could not be built, parsed, or evaluated.

    Raised for malformed *rules* -- an unknown predicate name in a project
    file, a zero-length axis, a range whose minimum exceeds its maximum. Never
    raised for geometry that simply does not match; see the module docstring.
    """


class EntityKind(str, Enum):
    """What a rule selects (§12.7: named selections may target ...).

    §6.1 requires selecting body, solid, shell, face, wire, edge, vertex,
    sketch, datum, component, and assembly occurrence. A rule declares its kind
    up front so that "faces larger than 100 mm2" cannot silently return edges
    when the same predicate happens to be true of an edge record.
    """

    FACE = "face"
    EDGE = "edge"
    VERTEX = "vertex"
    WIRE = "wire"
    SHELL = "shell"
    SOLID = "solid"
    BODY = "body"
    COMPONENT = "component"
    DATUM = "datum"
    COORDINATE_SYSTEM = "coordinate_system"
    SKETCH = "sketch"
    ANY = "any"


class DirectionMode(str, Enum):
    """How a direction predicate treats sign (§12.8: normal parallel to an axis).

    Sign matters: `SAME` is the difference between the inlet and the outlet of
    a duct whose two caps are both normal to +X. `EITHER` is the right answer
    for "select every face parallel to the XY plane", where the user means the
    orientation and not the facing.
    """

    SAME = "same"
    OPPOSITE = "opposite"
    EITHER = "either"


class BoxSide(str, Enum):
    """A side of the model bounding box (§12.8: bounding-box side)."""

    X_MIN = "x_min"
    X_MAX = "x_max"
    Y_MIN = "y_min"
    Y_MAX = "y_max"
    Z_MIN = "z_min"
    Z_MAX = "z_max"


#: Friendly aliases for box sides, so an enclosure rule can say "top".
_BOX_SIDE_ALIASES: dict[str, BoxSide] = {
    "left": BoxSide.X_MIN,
    "right": BoxSide.X_MAX,
    "front": BoxSide.Y_MIN,
    "back": BoxSide.Y_MAX,
    "rear": BoxSide.Y_MAX,
    "bottom": BoxSide.Z_MIN,
    "ground": BoxSide.Z_MIN,
    "top": BoxSide.Z_MAX,
    "xmin": BoxSide.X_MIN,
    "xmax": BoxSide.X_MAX,
    "ymin": BoxSide.Y_MIN,
    "ymax": BoxSide.Y_MAX,
    "zmin": BoxSide.Z_MIN,
    "zmax": BoxSide.Z_MAX,
}

#: The §12.8 surface vocabulary ("planar, cylindrical, conical, spherical,
#: toroidal, NURBS"), the `SurfaceType` wire values, and the OCCT class names
#: that `direct/handlers.face_info` reads off a live face -- all mapping to one
#: enum. Three vocabularies exist whether or not this table does; the choice is
#: whether they are reconciled in one auditable place or at each call site.
_SURFACE_ALIASES: dict[str, SurfaceType] = {
    "planar": SurfaceType.PLANE,
    "plane": SurfaceType.PLANE,
    "flat": SurfaceType.PLANE,
    "cylindrical": SurfaceType.CYLINDER,
    "cylinder": SurfaceType.CYLINDER,
    "conical": SurfaceType.CONE,
    "cone": SurfaceType.CONE,
    "spherical": SurfaceType.SPHERE,
    "sphere": SurfaceType.SPHERE,
    "toroidal": SurfaceType.TORUS,
    "torus": SurfaceType.TORUS,
    "toroid": SurfaceType.TORUS,
    "nurbs": SurfaceType.BSPLINE,
    "bspline": SurfaceType.BSPLINE,
    "bsplinesurface": SurfaceType.BSPLINE,
    "b_spline": SurfaceType.BSPLINE,
    "bezier": SurfaceType.BEZIER,
    "beziersurface": SurfaceType.BEZIER,
    "revolution": SurfaceType.REVOLUTION,
    "surfaceofrevolution": SurfaceType.REVOLUTION,
    "extrusion": SurfaceType.EXTRUSION,
    "surfaceofextrusion": SurfaceType.EXTRUSION,
    "linearextrusion": SurfaceType.EXTRUSION,
    "other": SurfaceType.OTHER,
}

#: Surface types that a user means by "NURBS" (§12.8). Both are free-form
#: fitted surfaces; neither has an analytic radius or a single normal.
NURBS_TYPES: frozenset[SurfaceType] = frozenset(
    {SurfaceType.BSPLINE, SurfaceType.BEZIER}
)


def parse_surface_type(value: Any) -> SurfaceType:
    """Coerce §12.8 / OCCT / wire spellings to one `SurfaceType`.

    Raises RuleError rather than defaulting to OTHER: a rule that silently
    matched nothing because "cylinrical" was misspelled would be diagnosed as
    a geometry problem, and the user would go looking in the wrong place.
    """
    if isinstance(value, SurfaceType):
        return value
    text = str(value).strip()
    resolved = _SURFACE_ALIASES.get(text.lower())
    if resolved is None:
        known = ", ".join(sorted({k for k in _SURFACE_ALIASES if k.isascii()}))
        raise RuleError(f"unknown surface type {value!r}; known: {known}")
    return resolved


def surface_type_of(value: Any) -> SurfaceType:
    """Coerce an OCCT-REPORTED surface name, tolerating unknown families.

    Deliberately different from `parse_surface_type`, which is for rule input a
    human wrote. There, an unrecognised word is a typo and must raise -- a rule
    that silently matched nothing because "cylinrical" was misspelled would be
    diagnosed as a geometry problem and the user would look in the wrong place.

    Here the string comes from the kernel. A surface class this table does not
    list is not a mistake, it is a family nobody has catalogued yet, and the
    honest answer is OTHER. Raising instead would mean an interactive selection
    -- `DIRECT.SELECT intent=tangent_chain`, say -- threw an exception on a
    model containing one unusual face, which is a worse failure than declining
    to classify it.
    """
    if isinstance(value, SurfaceType):
        return value
    return _SURFACE_ALIASES.get(str(value).strip().lower(), SurfaceType.OTHER)


def parse_box_side(value: Any) -> BoxSide:
    if isinstance(value, BoxSide):
        return value
    text = str(value).strip().lower()
    try:
        return BoxSide(text)
    except ValueError:
        resolved = _BOX_SIDE_ALIASES.get(text)
        if resolved is None:
            known = ", ".join(sorted({s.value for s in BoxSide} | set(_BOX_SIDE_ALIASES)))
            raise RuleError(f"unknown bounding-box side {value!r}; known: {known}") from None
        return resolved


def parse_entity_kind(value: Any) -> EntityKind:
    if isinstance(value, EntityKind):
        return value
    try:
        return EntityKind(str(value).strip().lower())
    except ValueError:
        known = ", ".join(k.value for k in EntityKind)
        raise RuleError(f"unknown entity kind {value!r}; known: {known}") from None


def parse_direction_mode(value: Any) -> DirectionMode:
    if isinstance(value, DirectionMode):
        return value
    try:
        return DirectionMode(str(value).strip().lower())
    except ValueError:
        known = ", ".join(m.value for m in DirectionMode)
        raise RuleError(f"unknown direction mode {value!r}; known: {known}") from None


# ------------------------------------------------------------------ vectors


Vector = tuple[float, float, float]


def _vector(value: Any, *, name: str) -> Vector:
    try:
        x, y, z = (float(component) for component in value)
    except (TypeError, ValueError) as exc:
        raise RuleError(f"{name} must be three numbers, got {value!r}") from exc
    return (x, y, z)


def _unit(value: Any, *, name: str) -> Vector:
    x, y, z = _vector(value, name=name)
    magnitude = math.sqrt(x * x + y * y + z * z)
    if magnitude < 1e-12:
        raise RuleError(f"{name} must not be a zero-length vector")
    return (x / magnitude, y / magnitude, z / magnitude)


def _dot(a: Sequence[float], b: Sequence[float]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _sub(a: Sequence[float], b: Sequence[float]) -> Vector:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _cross(a: Sequence[float], b: Sequence[float]) -> Vector:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _magnitude(a: Sequence[float]) -> float:
    return math.sqrt(_dot(a, a))


def _normalized(a: Sequence[float]) -> Vector | None:
    magnitude = _magnitude(a)
    if magnitude < 1e-12:
        return None
    return (a[0] / magnitude, a[1] / magnitude, a[2] / magnitude)


def angle_between_deg(a: Sequence[float], b: Sequence[float]) -> float:
    """Angle between two vectors in degrees, clamped against domain error.

    `acos` of 1.0000000002 -- which a dot product of two unit vectors reaches
    routinely -- is a ValueError, and a rule that raised on a perfectly aligned
    normal would fail exactly on the case it was written for.
    """
    ua, ub = _normalized(a), _normalized(b)
    if ua is None or ub is None:
        return 180.0
    return math.degrees(math.acos(max(-1.0, min(1.0, _dot(ua, ub)))))


def directions_agree(
    a: Sequence[float] | None,
    b: Sequence[float] | None,
    mode: DirectionMode,
    angle_tol_deg: float,
) -> bool:
    """Do two directions agree, under the given sign convention?"""
    if a is None or b is None:
        return False
    angle = angle_between_deg(a, b)
    if mode is DirectionMode.SAME:
        return angle <= angle_tol_deg
    if mode is DirectionMode.OPPOSITE:
        return angle >= 180.0 - angle_tol_deg
    return angle <= angle_tol_deg or angle >= 180.0 - angle_tol_deg


def _in_range(
    value: float, minimum: float | None, maximum: float | None
) -> bool:
    if minimum is not None and value < minimum - RANGE_SLACK:
        return False
    if maximum is not None and value > maximum + RANGE_SLACK:
        return False
    return True


def _check_range(minimum: float | None, maximum: float | None, *, name: str) -> None:
    if minimum is None and maximum is None:
        raise RuleError(f"{name} needs a minimum, a maximum, or both")
    if minimum is not None and maximum is not None and minimum > maximum:
        raise RuleError(
            f"{name}: minimum {minimum} is greater than maximum {maximum}; "
            f"that range can never match"
        )


def distance_to_plane(
    point: Sequence[float], origin: Sequence[float], normal: Sequence[float]
) -> float:
    """Signed distance from a point to a plane (§12.8: distance from plane)."""
    unit = _normalized(normal)
    if unit is None:
        raise RuleError("plane normal must not be a zero-length vector")
    return _dot(_sub(point, origin), unit)


def distance_to_axis(
    point: Sequence[float], origin: Sequence[float], direction: Sequence[float]
) -> float:
    """Perpendicular distance from a point to an infinite line (§12.8)."""
    unit = _normalized(direction)
    if unit is None:
        raise RuleError("axis direction must not be a zero-length vector")
    return _magnitude(_cross(_sub(point, origin), unit))


def distance_to_point(a: Sequence[float], b: Sequence[float]) -> float:
    return _magnitude(_sub(a, b))


def distance_to_box(point: Sequence[float], bounds: Sequence[float]) -> float:
    """Distance from a point to an axis-aligned box; 0 when inside.

    Used for §12.8's "distance from body". A body's exact distance field needs
    the kernel; the bounding box is the approximation this layer can compute
    purely, and the limitation is declared on the capability row rather than
    hidden behind a name that implies exactness.
    """
    if len(bounds) != 6:
        raise RuleError(f"bounds must be (xmin, ymin, zmin, xmax, ymax, zmax), got {bounds!r}")
    gaps = []
    for index in range(3):
        low, high = bounds[index], bounds[index + 3]
        gaps.append(max(low - point[index], 0.0, point[index] - high))
    return math.sqrt(sum(gap * gap for gap in gaps))


def union_bounds(boxes: Iterable[Sequence[float]]) -> tuple[float, ...] | None:
    boxes = [b for b in boxes if b is not None]
    if not boxes:
        return None
    lows = [min(b[i] for b in boxes) for i in range(3)]
    highs = [max(b[i + 3] for b in boxes) for i in range(3)]
    return tuple(lows + highs)


# ------------------------------------------------------------------- entity


@dataclass(frozen=True)
class EntityInfo:
    """Everything a §12.8 predicate may ask about one entity.

    Extracted once by the geometry adapter, then matched many times. Every
    field beyond `reference` has a default, because the record is built from
    whatever the source can supply: an imported STEP face knows its colour and
    layer, a face produced by a Boolean knows the feature that created it, and
    neither knows the other's.

    A field that is absent is `None` or empty, never a sentinel value like -1.
    Predicates read absence as "does not match", so a fabricated default would
    turn missing data into false matches.
    """

    reference: str  # "Face7", "Edge3", or an object name for body-level rules
    kind: EntityKind = EntityKind.FACE

    # -- geometry
    surface_type: SurfaceType = SurfaceType.OTHER
    area: float = 0.0
    length: float | None = None  # edges and wires; a face has none
    centroid: Vector = (0.0, 0.0, 0.0)
    normal: Vector | None = None
    axis: Vector | None = None
    radius: float | None = None
    plane_offset: float | None = None
    bounds: tuple[float, ...] | None = None  # xmin, ymin, zmin, xmax, ymax, zmax

    # -- topology
    #
    # All four default to None, which is the invariant above applied to the
    # fields that most tempted a fabricated default. `loop_count = 1` read as
    # "this face has exactly one boundary loop" and was asserted about every
    # record whose adapter never counted wires, so `loop_count == 1` matched
    # the entire model -- a false positive, which is the dangerous direction.
    # `free_edge_count = 0` and `is_opening = False` were definite *no*
    # answers about data nobody measured, and a wetted-surface rule reading
    # them would have published an opening as a wall.
    is_internal: bool | None = None
    is_opening: bool | None = None
    free_edge_count: int | None = None
    loop_count: int | None = None
    edge_keys: frozenset[str] = frozenset()
    # BUG-3630: the edge keys along which the face meets its neighbour smoothly, measured at the edge by the
    # adapter; None when not measured
    smooth_edge_keys: frozenset[str] | None = None

    # -- provenance (§8.3 import naming preservation, §12.8 feature origin)
    object_name: str = ""  # parent body or solid: FoamCAD internal Name
    component: str = ""  # assembly component or part container
    color: Vector | None = None
    layer: str = ""
    imported_label: str = ""
    created_by: str = ""  # feature that produced this entity
    created_by_operation: str = ""  # the operation ID, e.g. "DIRECT.PULL.PLANAR"

    # -- semantics known at extraction time
    adjacent_volumes: frozenset[str] = frozenset()
    tags: frozenset[str] = frozenset()

    @property
    def measure(self) -> float:
        """Area for faces, length for edges -- the entity's natural size.

        An edge whose length was never extracted measures 0.0 here rather than
        None: `measure` is arithmetic (statistics sum it), and the predicate
        that must refuse an unmeasured length is `length_range`, which reads
        the field itself.
        """
        if self.kind is EntityKind.EDGE or self.kind is EntityKind.WIRE:
            return self.length or 0.0
        return self.area

    @property
    def effective_bounds(self) -> tuple[float, ...]:
        """Bounds if known, else a degenerate box at the centroid."""
        if self.bounds is not None:
            return tuple(self.bounds)
        x, y, z = self.centroid
        return (x, y, z, x, y, z)

    def is_nurbs(self) -> bool:
        return self.surface_type in NURBS_TYPES

    def to_dict(self) -> dict:
        return {
            "reference": self.reference,
            "kind": self.kind.value,
            "surface_type": self.surface_type.value,
            "area": self.area,
            "centroid": list(self.centroid),
            "object_name": self.object_name,
        }


#: The `EntityInfo` fields `entity_from_face_info` can fill from a face record.
#:
#: A capability statement, not a census of one document: `component` is here
#: because a face inside an assembly container carries one, and a document with
#: no container yields "" -- a measured absence, which is a different answer
#: from "this route can never know". The fields *not* here are the second kind.
#: Colour, layer and imported label reach a face only through §8.3 import
#: metadata, which is recorded against the imported object and has no path into
#: a `FaceInfo`; the creating feature and operation live in the revision
#: journal (§12.13's lineage rungs), likewise unreachable from a shape; and a
#: face has no length. Feeding this to `unmatchable_predicates` is what lets a
#: builder disclose the gap instead of offering a dead control (§3.10).
FACE_EXTRACTION_FIELDS: frozenset[str] = frozenset({
    "kind",
    "surface_type",
    "area",
    "centroid",
    "normal",
    "axis",
    "radius",
    "plane_offset",
    "bounds",
    "is_internal",
    "is_opening",
    "free_edge_count",
    "loop_count",
    "edge_keys",
    "object_name",
    "component",
})


def entity_from_face_info(face: Any, **overrides: Any) -> EntityInfo:
    """Bridge a `direct.selection.FaceInfo` into an `EntityInfo` (§6.1).

    Duck-typed on purpose. The semantic layer must not import an adapter
    package -- `direct` reaches the kernel, and this module has to stay
    loadable in a Worker (§19.5) -- so the bridge reads attributes rather than
    the type. Any record with the same field names works, which is also what
    lets a test build one in three lines.

    §6.1's "there must not be separate incompatible selection models" is kept
    by this function existing: the interactive selection and the persisted rule
    read the same extracted data, rather than each extracting its own.

    Every field is read with a default of *absent*, never of a plausible
    measurement. A record that does not carry `loop_count` yields None and the
    loop predicates decline it; the alternative -- reading a missing attribute
    as 1 -- is the defect `EntityInfo`'s docstring names.
    """
    edge_keys = frozenset(
        str(key) for key in getattr(face, "edge_hashes", None) or ()
    )
    fields: dict[str, Any] = {
        "reference": getattr(face, "reference"),
        "kind": EntityKind.FACE,
        # The kernel's own name for the surface, so an uncatalogued family
        # becomes OTHER rather than raising (see surface_type_of).
        "surface_type": surface_type_of(getattr(face, "surface_type", "other")),
        "area": float(getattr(face, "area", 0.0) or 0.0),
        "length": _optional_float(getattr(face, "length", None)),
        "centroid": tuple(getattr(face, "centroid", (0.0, 0.0, 0.0))),
        "normal": _optional_vector(getattr(face, "normal", None)),
        "axis": _optional_vector(getattr(face, "axis", None)),
        "radius": _optional_float(getattr(face, "radius", None)),
        "plane_offset": _optional_float(getattr(face, "plane_offset", None)),
        "bounds": _optional_bounds(getattr(face, "bounds", None)),
        "is_internal": getattr(face, "is_internal", None),
        "is_opening": _optional_bool(getattr(face, "is_opening", None)),
        "free_edge_count": _optional_int(getattr(face, "free_edge_count", None)),
        "loop_count": _optional_int(getattr(face, "loop_count", None)),
        "edge_keys": edge_keys,
        "smooth_edge_keys": (None if getattr(face, "smooth_edges", None) is None
                             else frozenset(str(key) for key in face.smooth_edges)),
        "object_name": str(getattr(face, "object_name", "") or ""),
        "component": str(getattr(face, "component", "") or ""),
    }
    fields.update(overrides)
    return EntityInfo(**fields)


def _optional_vector(value: Any) -> Vector | None:
    if value is None:
        return None
    return tuple(float(component) for component in value)  # type: ignore[return-value]


def _optional_float(value: Any) -> float | None:
    return None if value is None else float(value)


def _optional_int(value: Any) -> int | None:
    return None if value is None else int(value)


def _optional_bool(value: Any) -> bool | None:
    return None if value is None else bool(value)


def _optional_bounds(value: Any) -> tuple[float, ...] | None:
    """A six-number axis-aligned box, or absence.

    A malformed box is absence rather than an error: this bridge runs once per
    face during a preview, and a rule that raised halfway through extraction
    would fail §12.13's rung 7 for a field no predicate may even ask about.
    """
    if value is None:
        return None
    box = tuple(float(component) for component in value)
    return box if len(box) == 6 else None


# ------------------------------------------------------------------ context


@dataclass(frozen=True)
class RuleContext:
    """Document-level facts a predicate may need beyond one entity.

    "Connected to another named region" and "adjacent to a volume" are not
    properties of a face; they are properties of a face *in a model*. Keeping
    them here rather than baking them into `EntityInfo` means the same
    extracted entity list can be re-evaluated against a changed region table
    without re-reading geometry -- which is what §6.1's "reinvoke a saved
    selection" does after a rename.
    """

    entities: Mapping[str, EntityInfo] = field(default_factory=dict)
    region_members: Mapping[str, frozenset[str]] = field(default_factory=dict)
    volume_members: Mapping[str, frozenset[str]] = field(default_factory=dict)
    body_bounds: Mapping[str, tuple[float, ...]] = field(default_factory=dict)
    model_bounds: tuple[float, ...] | None = None
    datum_planes: Mapping[str, tuple[Vector, Vector]] = field(default_factory=dict)
    datum_axes: Mapping[str, tuple[Vector, Vector]] = field(default_factory=dict)
    datum_points: Mapping[str, Vector] = field(default_factory=dict)
    flow_direction: Vector | None = None

    @classmethod
    def from_entities(
        cls, entities: Iterable[EntityInfo], **overrides: Any
    ) -> "RuleContext":
        """Derive what can be derived: per-body bounds and the model bounds.

        A caller that already knows the true body bounds should pass them;
        these are the union of the member entities' bounds, which is exact when
        every face of the body is present and conservative when it is not.
        """
        entities = list(entities)
        by_reference = {entity.reference: entity for entity in entities}

        per_body: dict[str, list[tuple[float, ...]]] = {}
        for entity in entities:
            if entity.object_name:
                per_body.setdefault(entity.object_name, []).append(
                    entity.effective_bounds
                )

        body_bounds = {
            name: union_bounds(boxes)
            for name, boxes in per_body.items()
            if union_bounds(boxes) is not None
        }
        model_bounds = union_bounds(e.effective_bounds for e in entities)

        fields: dict[str, Any] = {
            "entities": by_reference,
            "body_bounds": body_bounds,
            "model_bounds": model_bounds,
        }
        fields.update(overrides)
        return cls(**fields)

    def region(self, name: str) -> frozenset[str]:
        return frozenset(self.region_members.get(name, frozenset()))

    def volume(self, name: str) -> frozenset[str]:
        return frozenset(self.volume_members.get(name, frozenset()))

    def entity(self, reference: str) -> EntityInfo | None:
        return self.entities.get(reference)


#: A context with nothing in it. Predicates that need document facts return
#: False against it rather than raising, so a rule can always be evaluated.
EMPTY_CONTEXT = RuleContext()


# --------------------------------------------------------------- predicates


_REGISTRY: dict[str, type["Predicate"]] = {}


def _predicate(kind: str, *, reads: tuple[str, ...] = ()):
    """Register a predicate under its wire name (§3.6: rules persist).

    `reads` names the `EntityInfo` fields the predicate consults *about the
    entity*, and it is declared here rather than inferred because it answers a
    question no caller can answer for itself: given a source of entity records
    that populates some fields and not others, which rules can never match?

    §3.10 forbids presenting a capability as available when it is not, and a
    predicate offered in a builder that will report 0 for every value the user
    types is exactly that. `unmatchable_predicates` turns these declarations
    into that disclosure. An empty tuple means the predicate reads no entity
    field it could be starved of -- `reference_in` needs only a reference, the
    combinators need nothing, and `bounding_box_side` reads a centroid every
    record has -- so no extraction gap can render it dead.
    """

    def decorate(cls: type["Predicate"]) -> type["Predicate"]:
        if kind in _REGISTRY:  # pragma: no cover - programming error
            raise RuleError(f"predicate {kind!r} is already registered")
        cls.kind = kind
        cls.reads = tuple(reads)
        _REGISTRY[kind] = cls
        return cls

    return decorate


def unmatchable_predicates(populated: Iterable[str]) -> tuple[str, ...]:
    """Predicate wire names that cannot match a record carrying only *populated*.

    A predicate is unmatchable against a source when *none* of the entity
    fields it reads is populated by that source: `color` asked about a face
    record with no colour reads the empty string and declines every value, so
    offering it without saying so promises a capability the data cannot honour.

    Any overlap is enough to keep a predicate off this list. `coplanar_with`
    reads four fields and needs the normal; a source supplying normals is a
    source it can work against, and declaring it dead because it also reads
    `plane_offset` would be the opposite error -- a warning on a rule that
    works, which teaches users to ignore warnings.
    """
    have = frozenset(populated)
    return tuple(
        sorted(
            kind
            for kind, cls in _REGISTRY.items()
            if cls.reads and not (frozenset(cls.reads) & have)
        )
    )


@dataclass(frozen=True)
class Predicate:
    """One §12.8 test, composable and serializable.

    Frozen so a rule cannot mutate between preview and application -- the same
    reason `Command` is frozen (Contract A.3). Previewing a rule and then
    applying a different one is precisely the failure §12.8's preview
    requirement exists to prevent.

    Subclasses implement `matches`, `describe`, and `params`; `to_dict` and
    `from_dict` are then free and always agree with each other.
    """

    kind: ClassVar[str] = ""

    #: `EntityInfo` field names this predicate reads about the entity. Stamped
    #: by the registration decorator; see `_predicate` for what it is for.
    reads: ClassVar[tuple[str, ...]] = ()

    def matches(self, entity: EntityInfo, context: RuleContext) -> bool:
        raise NotImplementedError  # pragma: no cover - abstract

    def describe(self) -> str:
        raise NotImplementedError  # pragma: no cover - abstract

    def params(self) -> dict:
        return {}

    @classmethod
    def from_params(cls, data: Mapping[str, Any]) -> "Predicate":
        raise NotImplementedError  # pragma: no cover - abstract

    def children(self) -> tuple["Predicate", ...]:
        return ()

    def walk(self) -> Iterable["Predicate"]:
        """Every predicate in this subtree, including self (depth first)."""
        yield self
        for child in self.children():
            yield from child.walk()

    def to_dict(self) -> dict:
        return {"predicate": self.kind, **self.params()}

    def __str__(self) -> str:
        return self.describe()

    # Composition operators. §12.8 requires boolean combinations; making them
    # operators means a rule reads like the sentence the engineer said.
    def __and__(self, other: "Predicate") -> "Predicate":
        return And((self, other))

    def __or__(self, other: "Predicate") -> "Predicate":
        return Or((self, other))

    def __invert__(self) -> "Predicate":
        return Not(self)


def predicate_from_dict(data: Mapping[str, Any]) -> Predicate:
    """Rebuild a predicate tree from its serialized form (§3.6).

    The inverse of `Predicate.to_dict`, and tested as such: a rule read from a
    project file must select the same entities it selected when it was written,
    or the name it produced was never reproducible.
    """
    if not isinstance(data, MappingABC):
        raise RuleError(f"a predicate must be a mapping, got {type(data).__name__}")
    try:
        kind = data["predicate"]
    except KeyError:
        raise RuleError(
            f"predicate mapping has no 'predicate' key: {sorted(data)}"
        ) from None
    cls = _REGISTRY.get(str(kind))
    if cls is None:
        known = ", ".join(sorted(_REGISTRY))
        raise RuleError(f"unknown predicate {kind!r}; known: {known}")
    try:
        return cls.from_params(data)
    except KeyError as exc:
        # A bare KeyError reads as "'axis'" -- name the field and the rule.
        raise RuleError(
            f"predicate {kind!r} needs the field {exc.args[0]!r}"
        ) from None


def predicate_template(kind: str) -> dict:
    """A body for *kind* that `predicate_from_dict` accepts as it stands.

    Read off the registered dataclass, so a builder cannot offer a field the
    predicate does not have. A required field gets a placeholder of its type
    rather than null: the GUI drops nulls as "not constrained", and dropping a
    required one sent a rule that could only fail (TD-L6-005). A range with no
    bound at all is refused, so its template starts at a minimum of 0.
    """
    import dataclasses  # noqa: PLC0415

    body: dict = {"predicate": kind}
    cls = _REGISTRY.get(kind)
    if cls is None:
        return body
    for item in dataclasses.fields(cls):
        if item.default is not dataclasses.MISSING:
            value = item.default
        elif item.default_factory is not dataclasses.MISSING:
            value = item.default_factory()
        else:
            value = _placeholder(item.name, str(item.type))
        body[item.name] = (
            list(value) if isinstance(value, (tuple, frozenset)) else
            value.value if isinstance(value, Enum) else value
        )
    if "minimum" in body and body["minimum"] is None and body.get("maximum") is None:
        try:
            predicate_from_dict(body)
        except RuleError:
            body["minimum"] = 0
    return body


def _placeholder(name: str, annotation: str) -> Any:
    """A valid stand-in for a required field, by its annotation."""
    if annotation == "Vector":
        return [0.0, 0.0, 0.0] if name in ("point", "origin") else [0.0, 0.0, 1.0]
    if annotation == "Predicate":
        return {"predicate": "always"}
    if annotation.startswith("tuple"):
        return []
    if annotation == "float":
        return 0.0
    if annotation == "int":
        return 0
    if annotation == "bool":
        return False
    if annotation == "str":
        return "z" if name == "axis" else ""
    enum = globals().get(annotation)
    if isinstance(enum, type) and issubclass(enum, Enum):
        return next(iter(enum)).value
    return None


def registered_predicates() -> tuple[str, ...]:
    """Every wire name this build understands. Used by the tests and the UI."""
    return tuple(sorted(_REGISTRY))


# ---- identity and provenance -------------------------------------------


@_predicate("entity_type", reads=("kind",))
@dataclass(frozen=True)
class EntityTypeIs(Predicate):
    """§12.8: entity type."""

    entity_kind: EntityKind

    def __post_init__(self) -> None:
        object.__setattr__(self, "entity_kind", parse_entity_kind(self.entity_kind))

    def matches(self, entity: EntityInfo, context: RuleContext) -> bool:
        if self.entity_kind is EntityKind.ANY:
            return True
        return entity.kind is self.entity_kind

    def describe(self) -> str:
        return f"entity type is {self.entity_kind.value}"

    def params(self) -> dict:
        return {"entity_kind": self.entity_kind.value}

    @classmethod
    def from_params(cls, data: Mapping[str, Any]) -> "EntityTypeIs":
        return cls(entity_kind=parse_entity_kind(data["entity_kind"]))


@_predicate("parent_body", reads=("object_name",))
@dataclass(frozen=True)
class ParentBodyIs(Predicate):
    """§12.8: parent body.

    Compares the FoamCAD internal Name, not the Label. A Label is a display
    string a user may change at any moment; a rule keyed on it would quietly
    stop matching after a rename, which is the class of failure §12.2 exists to
    prevent.
    """

    name: str

    def matches(self, entity: EntityInfo, context: RuleContext) -> bool:
        return bool(entity.object_name) and entity.object_name == self.name

    def describe(self) -> str:
        return f"parent body is {self.name!r}"

    def params(self) -> dict:
        return {"name": self.name}

    @classmethod
    def from_params(cls, data: Mapping[str, Any]) -> "ParentBodyIs":
        return cls(name=str(data["name"]))


@_predicate("parent_component", reads=("component",))
@dataclass(frozen=True)
class ParentComponentIs(Predicate):
    """§12.8: parent component (assembly occurrence, §6.6)."""

    name: str

    def matches(self, entity: EntityInfo, context: RuleContext) -> bool:
        return bool(entity.component) and entity.component == self.name

    def describe(self) -> str:
        return f"parent component is {self.name!r}"

    def params(self) -> dict:
        return {"name": self.name}

    @classmethod
    def from_params(cls, data: Mapping[str, Any]) -> "ParentComponentIs":
        return cls(name=str(data["name"]))


@_predicate("surface_type", reads=("surface_type",))
@dataclass(frozen=True)
class SurfaceTypeIs(Predicate):
    """§12.8: surface type -- planar, cylindrical, conical, spherical,
    toroidal, NURBS."""

    surface_type: SurfaceType

    def __post_init__(self) -> None:
        object.__setattr__(self, "surface_type", parse_surface_type(self.surface_type))

    def matches(self, entity: EntityInfo, context: RuleContext) -> bool:
        return entity.surface_type is self.surface_type

    def describe(self) -> str:
        return f"surface is {self.surface_type.value}"

    def params(self) -> dict:
        return {"surface_type": self.surface_type.value}

    @classmethod
    def from_params(cls, data: Mapping[str, Any]) -> "SurfaceTypeIs":
        return cls(surface_type=parse_surface_type(data["surface_type"]))

    @staticmethod
    def nurbs() -> Predicate:
        """"NURBS" in §12.8 covers both fitted surface families."""
        return Or(tuple(SurfaceTypeIs(t) for t in sorted(NURBS_TYPES, key=lambda t: t.value)))


# ---- direction -----------------------------------------------------------


@_predicate("normal_direction", reads=("normal",))
@dataclass(frozen=True)
class NormalDirectionIs(Predicate):
    """§12.8: surface normal direction."""

    direction: Vector
    mode: DirectionMode = DirectionMode.SAME
    angle_tol_deg: float = DEFAULT_ANGLE_TOL_DEG

    def __post_init__(self) -> None:
        object.__setattr__(self, "direction", _unit(self.direction, name="direction"))
        object.__setattr__(self, "mode", parse_direction_mode(self.mode))
        if self.angle_tol_deg < 0:
            raise RuleError(f"angle tolerance must not be negative: {self.angle_tol_deg}")

    def matches(self, entity: EntityInfo, context: RuleContext) -> bool:
        return directions_agree(
            entity.normal, self.direction, self.mode, self.angle_tol_deg
        )

    def describe(self) -> str:
        return (
            f"normal is {self.mode.value} as {self.direction} "
            f"(within {self.angle_tol_deg} deg)"
        )

    def params(self) -> dict:
        return {
            "direction": list(self.direction),
            "mode": self.mode.value,
            "angle_tol_deg": self.angle_tol_deg,
        }

    @classmethod
    def from_params(cls, data: Mapping[str, Any]) -> "NormalDirectionIs":
        return cls(
            direction=_vector(data["direction"], name="direction"),
            mode=parse_direction_mode(data.get("mode", DirectionMode.SAME)),
            angle_tol_deg=float(data.get("angle_tol_deg", DEFAULT_ANGLE_TOL_DEG)),
        )


@_predicate("normal_parallel_to_axis", reads=("normal",))
@dataclass(frozen=True)
class NormalParallelToAxis(Predicate):
    """§12.8: normal parallel to an axis.

    Separate from `NormalDirectionIs` although the maths is shared, because the
    intents differ: "parallel to Z" defaults to accepting both facings, while
    "normal is +Z" means the one facing. Collapsing them would make the default
    wrong for one of the two.
    """

    axis: Vector
    mode: DirectionMode = DirectionMode.EITHER
    angle_tol_deg: float = DEFAULT_ANGLE_TOL_DEG

    def __post_init__(self) -> None:
        object.__setattr__(self, "axis", _unit(self.axis, name="axis"))
        object.__setattr__(self, "mode", parse_direction_mode(self.mode))

    def matches(self, entity: EntityInfo, context: RuleContext) -> bool:
        return directions_agree(entity.normal, self.axis, self.mode, self.angle_tol_deg)

    def describe(self) -> str:
        return f"normal is {self.mode.value}-parallel to axis {self.axis}"

    def params(self) -> dict:
        return {
            "axis": list(self.axis),
            "mode": self.mode.value,
            "angle_tol_deg": self.angle_tol_deg,
        }

    @classmethod
    def from_params(cls, data: Mapping[str, Any]) -> "NormalParallelToAxis":
        return cls(
            axis=_vector(data["axis"], name="axis"),
            mode=parse_direction_mode(data.get("mode", DirectionMode.EITHER)),
            angle_tol_deg=float(data.get("angle_tol_deg", DEFAULT_ANGLE_TOL_DEG)),
        )


@_predicate("axis_parallel_to", reads=("axis",))
@dataclass(frozen=True)
class AxisParallelTo(Predicate):
    """A cylinder or cone whose *axis* runs along a direction.

    Not the same question as the normal: every point on a cylinder has a
    different normal, so "the bores drilled along Z" can only be asked of the
    axis. §6.1's "select cylindrical or conical faces of the same radius" is
    usually this predicate and-ed with a radius range.
    """

    axis: Vector
    mode: DirectionMode = DirectionMode.EITHER
    angle_tol_deg: float = DEFAULT_ANGLE_TOL_DEG

    def __post_init__(self) -> None:
        object.__setattr__(self, "axis", _unit(self.axis, name="axis"))
        object.__setattr__(self, "mode", parse_direction_mode(self.mode))

    def matches(self, entity: EntityInfo, context: RuleContext) -> bool:
        return directions_agree(entity.axis, self.axis, self.mode, self.angle_tol_deg)

    def describe(self) -> str:
        return f"surface axis is {self.mode.value}-parallel to {self.axis}"

    def params(self) -> dict:
        return {
            "axis": list(self.axis),
            "mode": self.mode.value,
            "angle_tol_deg": self.angle_tol_deg,
        }

    @classmethod
    def from_params(cls, data: Mapping[str, Any]) -> "AxisParallelTo":
        return cls(
            axis=_vector(data["axis"], name="axis"),
            mode=parse_direction_mode(data.get("mode", DirectionMode.EITHER)),
            angle_tol_deg=float(data.get("angle_tol_deg", DEFAULT_ANGLE_TOL_DEG)),
        )


# ---- size ----------------------------------------------------------------


@_predicate("area_range", reads=("area",))
@dataclass(frozen=True)
class AreaBetween(Predicate):
    """§12.8: area or area range. §6.1: select faces by area range."""

    minimum: float | None = None
    maximum: float | None = None

    def __post_init__(self) -> None:
        _check_range(self.minimum, self.maximum, name="area range")

    def matches(self, entity: EntityInfo, context: RuleContext) -> bool:
        return _in_range(entity.area, self.minimum, self.maximum)

    def describe(self) -> str:
        return f"area in [{_bound(self.minimum)}, {_bound(self.maximum)}]"

    def params(self) -> dict:
        return {"minimum": self.minimum, "maximum": self.maximum}

    @classmethod
    def from_params(cls, data: Mapping[str, Any]) -> "AreaBetween":
        return cls(
            minimum=_optional_float(data.get("minimum")),
            maximum=_optional_float(data.get("maximum")),
        )


@_predicate("area_equals", reads=("area",))
@dataclass(frozen=True)
class AreaEquals(Predicate):
    """§12.8: area. Relative tolerance, because areas span many decades in one
    model and an absolute tolerance that suits a 5000 mm2 wall is meaningless
    on a 0.02 mm2 fillet."""

    value: float
    rel_tol: float = 1e-6

    def __post_init__(self) -> None:
        if self.value < 0:
            raise RuleError(f"area must not be negative: {self.value}")

    def matches(self, entity: EntityInfo, context: RuleContext) -> bool:
        if self.value == 0:
            return abs(entity.area) <= self.rel_tol
        return abs(entity.area - self.value) / self.value <= self.rel_tol

    def describe(self) -> str:
        return f"area is {self.value} (within {self.rel_tol:.1e} relative)"

    def params(self) -> dict:
        return {"value": self.value, "rel_tol": self.rel_tol}

    @classmethod
    def from_params(cls, data: Mapping[str, Any]) -> "AreaEquals":
        return cls(value=float(data["value"]), rel_tol=float(data.get("rel_tol", 1e-6)))


@_predicate("length_range", reads=("length",))
@dataclass(frozen=True)
class LengthBetween(Predicate):
    """§6.1: select edges by length.

    A face has no length, and an entity that carries none does not match even
    an unbounded range -- the same rule `RadiusBetween` states for a plane. The
    field used to default to 0.0, so "edges shorter than 5 mm" admitted every
    *face* in a model that contains no edge records at all.
    """

    minimum: float | None = None
    maximum: float | None = None

    def __post_init__(self) -> None:
        _check_range(self.minimum, self.maximum, name="length range")

    def matches(self, entity: EntityInfo, context: RuleContext) -> bool:
        if entity.length is None:
            return False
        return _in_range(entity.length, self.minimum, self.maximum)

    def describe(self) -> str:
        return f"length in [{_bound(self.minimum)}, {_bound(self.maximum)}]"

    def params(self) -> dict:
        return {"minimum": self.minimum, "maximum": self.maximum}

    @classmethod
    def from_params(cls, data: Mapping[str, Any]) -> "LengthBetween":
        return cls(
            minimum=_optional_float(data.get("minimum")),
            maximum=_optional_float(data.get("maximum")),
        )


@_predicate("radius_range", reads=("radius",))
@dataclass(frozen=True)
class RadiusBetween(Predicate):
    """§12.8: radius or radius range.

    A face with no radius does not match, even against an unbounded range: a
    plane is not a cylinder of unknown radius.
    """

    minimum: float | None = None
    maximum: float | None = None

    def __post_init__(self) -> None:
        _check_range(self.minimum, self.maximum, name="radius range")

    def matches(self, entity: EntityInfo, context: RuleContext) -> bool:
        if entity.radius is None:
            return False
        return _in_range(entity.radius, self.minimum, self.maximum)

    def describe(self) -> str:
        return f"radius in [{_bound(self.minimum)}, {_bound(self.maximum)}]"

    def params(self) -> dict:
        return {"minimum": self.minimum, "maximum": self.maximum}

    @classmethod
    def from_params(cls, data: Mapping[str, Any]) -> "RadiusBetween":
        return cls(
            minimum=_optional_float(data.get("minimum")),
            maximum=_optional_float(data.get("maximum")),
        )


@_predicate("radius_equals", reads=("radius",))
@dataclass(frozen=True)
class RadiusEquals(Predicate):
    """§12.8: radius. §6.1: cylindrical or conical faces of the same radius."""

    value: float
    tolerance: float = DEFAULT_LINEAR_TOL

    def matches(self, entity: EntityInfo, context: RuleContext) -> bool:
        if entity.radius is None:
            return False
        return abs(entity.radius - self.value) <= self.tolerance

    def describe(self) -> str:
        return f"radius is {self.value} (+/- {self.tolerance})"

    def params(self) -> dict:
        return {"value": self.value, "tolerance": self.tolerance}

    @classmethod
    def from_params(cls, data: Mapping[str, Any]) -> "RadiusEquals":
        return cls(
            value=float(data["value"]),
            tolerance=float(data.get("tolerance", DEFAULT_LINEAR_TOL)),
        )


# ---- position ------------------------------------------------------------


_AXIS_INDEX = {"x": 0, "y": 1, "z": 2}


def _axis_index(value: Any) -> int:
    text = str(value).strip().lower()
    if text not in _AXIS_INDEX:
        raise RuleError(f"axis must be 'x', 'y', or 'z', got {value!r}")
    return _AXIS_INDEX[text]


@_predicate("centroid_range", reads=("centroid",))
@dataclass(frozen=True)
class CentroidWithin(Predicate):
    """§12.8: centroid position or coordinate range, on one axis.

    One axis per predicate, combined with `And` for a box. That is more verbose
    than a six-number box, and it is what makes "everything above z = 0"
    expressible without inventing infinities for the other four bounds.
    """

    axis: str
    minimum: float | None = None
    maximum: float | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "axis", str(self.axis).strip().lower())
        _axis_index(self.axis)
        _check_range(self.minimum, self.maximum, name="centroid range")

    def matches(self, entity: EntityInfo, context: RuleContext) -> bool:
        value = entity.centroid[_axis_index(self.axis)]
        return _in_range(value, self.minimum, self.maximum)

    def describe(self) -> str:
        return f"centroid {self.axis} in [{_bound(self.minimum)}, {_bound(self.maximum)}]"

    def params(self) -> dict:
        return {"axis": self.axis, "minimum": self.minimum, "maximum": self.maximum}

    @classmethod
    def from_params(cls, data: Mapping[str, Any]) -> "CentroidWithin":
        return cls(
            axis=str(data["axis"]),
            minimum=_optional_float(data.get("minimum")),
            maximum=_optional_float(data.get("maximum")),
        )


@_predicate("centroid_near", reads=("centroid",))
@dataclass(frozen=True)
class CentroidNear(Predicate):
    """§12.8: centroid position."""

    point: Vector
    tolerance: float = DEFAULT_LINEAR_TOL

    def __post_init__(self) -> None:
        object.__setattr__(self, "point", _vector(self.point, name="point"))
        if self.tolerance < 0:
            raise RuleError(f"tolerance must not be negative: {self.tolerance}")

    def matches(self, entity: EntityInfo, context: RuleContext) -> bool:
        return distance_to_point(entity.centroid, self.point) <= self.tolerance + RANGE_SLACK

    def describe(self) -> str:
        return f"centroid within {self.tolerance} of {self.point}"

    def params(self) -> dict:
        return {"point": list(self.point), "tolerance": self.tolerance}

    @classmethod
    def from_params(cls, data: Mapping[str, Any]) -> "CentroidNear":
        return cls(
            point=_vector(data["point"], name="point"),
            tolerance=float(data.get("tolerance", DEFAULT_LINEAR_TOL)),
        )


@_predicate("bounding_box_side", reads=("centroid",))
@dataclass(frozen=True)
class OnBoundingBoxSide(Predicate):
    """§12.8: bounding-box side.

    The canonical enclosure rule (§11.1): the six outer faces of a wind tunnel
    are exactly "on a side of the model bounding box". Needs the model bounds,
    so it returns False against an empty context rather than guessing -- a rule
    that invented a bounding box would name the wrong faces `farfield`.
    """

    side: BoxSide
    tolerance: float = DEFAULT_LINEAR_TOL

    def __post_init__(self) -> None:
        object.__setattr__(self, "side", parse_box_side(self.side))
        if self.tolerance < 0:
            raise RuleError(f"tolerance must not be negative: {self.tolerance}")

    def matches(self, entity: EntityInfo, context: RuleContext) -> bool:
        bounds = context.model_bounds
        if bounds is None:
            return False
        index = _AXIS_INDEX[self.side.value[0]]
        is_max = self.side.value.endswith("max")
        limit = bounds[index + 3] if is_max else bounds[index]
        value = entity.centroid[index]
        return abs(value - limit) <= self.tolerance + RANGE_SLACK

    def describe(self) -> str:
        return f"lies on the {self.side.value} side of the model bounding box"

    def params(self) -> dict:
        return {"side": self.side.value, "tolerance": self.tolerance}

    @classmethod
    def from_params(cls, data: Mapping[str, Any]) -> "OnBoundingBoxSide":
        return cls(
            side=parse_box_side(data["side"]),
            tolerance=float(data.get("tolerance", DEFAULT_LINEAR_TOL)),
        )


@_predicate("distance_from_plane", reads=("centroid",))
@dataclass(frozen=True)
class DistanceFromPlane(Predicate):
    """§12.8: distance from a plane.

    `signed` distinguishes "within 5 mm of the symmetry plane" from
    "everything on the +Y side of it". Both are asked for in practice, and an
    unsigned-only predicate cannot express the second.
    """

    origin: Vector
    normal: Vector
    minimum: float | None = None
    maximum: float | None = None
    signed: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "origin", _vector(self.origin, name="origin"))
        object.__setattr__(self, "normal", _unit(self.normal, name="normal"))
        _check_range(self.minimum, self.maximum, name="distance range")

    def matches(self, entity: EntityInfo, context: RuleContext) -> bool:
        distance = distance_to_plane(entity.centroid, self.origin, self.normal)
        if not self.signed:
            distance = abs(distance)
        return _in_range(distance, self.minimum, self.maximum)

    def describe(self) -> str:
        kind = "signed distance" if self.signed else "distance"
        return (
            f"{kind} from plane (origin {self.origin}, normal {self.normal}) "
            f"in [{_bound(self.minimum)}, {_bound(self.maximum)}]"
        )

    def params(self) -> dict:
        return {
            "origin": list(self.origin),
            "normal": list(self.normal),
            "minimum": self.minimum,
            "maximum": self.maximum,
            "signed": self.signed,
        }

    @classmethod
    def from_params(cls, data: Mapping[str, Any]) -> "DistanceFromPlane":
        return cls(
            origin=_vector(data["origin"], name="origin"),
            normal=_vector(data["normal"], name="normal"),
            minimum=_optional_float(data.get("minimum")),
            maximum=_optional_float(data.get("maximum")),
            signed=bool(data.get("signed", False)),
        )


@_predicate("distance_from_point", reads=("centroid",))
@dataclass(frozen=True)
class DistanceFromPoint(Predicate):
    """§12.8: distance from a point."""

    point: Vector
    minimum: float | None = None
    maximum: float | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "point", _vector(self.point, name="point"))
        _check_range(self.minimum, self.maximum, name="distance range")

    def matches(self, entity: EntityInfo, context: RuleContext) -> bool:
        return _in_range(
            distance_to_point(entity.centroid, self.point), self.minimum, self.maximum
        )

    def describe(self) -> str:
        return (
            f"distance from {self.point} in "
            f"[{_bound(self.minimum)}, {_bound(self.maximum)}]"
        )

    def params(self) -> dict:
        return {
            "point": list(self.point),
            "minimum": self.minimum,
            "maximum": self.maximum,
        }

    @classmethod
    def from_params(cls, data: Mapping[str, Any]) -> "DistanceFromPoint":
        return cls(
            point=_vector(data["point"], name="point"),
            minimum=_optional_float(data.get("minimum")),
            maximum=_optional_float(data.get("maximum")),
        )


@_predicate("distance_from_axis", reads=("centroid",))
@dataclass(frozen=True)
class DistanceFromAxis(Predicate):
    """§12.8: distance from an axis.

    The rotating-region rule (§11.4): "everything within 60 mm of the shaft
    axis" is a cylinder of interest, not a sphere, so this is a perpendicular
    distance to an infinite line rather than to its origin point.
    """

    origin: Vector
    direction: Vector
    minimum: float | None = None
    maximum: float | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "origin", _vector(self.origin, name="origin"))
        object.__setattr__(self, "direction", _unit(self.direction, name="direction"))
        _check_range(self.minimum, self.maximum, name="distance range")

    def matches(self, entity: EntityInfo, context: RuleContext) -> bool:
        distance = distance_to_axis(entity.centroid, self.origin, self.direction)
        return _in_range(distance, self.minimum, self.maximum)

    def describe(self) -> str:
        return (
            f"distance from axis (origin {self.origin}, direction {self.direction}) "
            f"in [{_bound(self.minimum)}, {_bound(self.maximum)}]"
        )

    def params(self) -> dict:
        return {
            "origin": list(self.origin),
            "direction": list(self.direction),
            "minimum": self.minimum,
            "maximum": self.maximum,
        }

    @classmethod
    def from_params(cls, data: Mapping[str, Any]) -> "DistanceFromAxis":
        return cls(
            origin=_vector(data["origin"], name="origin"),
            direction=_vector(data["direction"], name="direction"),
            minimum=_optional_float(data.get("minimum")),
            maximum=_optional_float(data.get("maximum")),
        )


@_predicate("distance_from_body", reads=("centroid",))
@dataclass(frozen=True)
class DistanceFromBody(Predicate):
    """§12.8: distance from a body.

    Measured to the body's bounding box, which is what this pure layer can
    compute; a true distance field is a kernel operation. The approximation is
    conservative in the direction that matters -- it never reports a distance
    larger than the true one -- and it is declared rather than hidden.
    """

    body: str
    minimum: float | None = None
    maximum: float | None = None

    def __post_init__(self) -> None:
        _check_range(self.minimum, self.maximum, name="distance range")

    def matches(self, entity: EntityInfo, context: RuleContext) -> bool:
        bounds = context.body_bounds.get(self.body)
        if bounds is None:
            return False
        return _in_range(
            distance_to_box(entity.centroid, bounds), self.minimum, self.maximum
        )

    def describe(self) -> str:
        return (
            f"distance from body {self.body!r} in "
            f"[{_bound(self.minimum)}, {_bound(self.maximum)}] (bounding-box approximation)"
        )

    def params(self) -> dict:
        return {"body": self.body, "minimum": self.minimum, "maximum": self.maximum}

    @classmethod
    def from_params(cls, data: Mapping[str, Any]) -> "DistanceFromBody":
        return cls(
            body=str(data["body"]),
            minimum=_optional_float(data.get("minimum")),
            maximum=_optional_float(data.get("maximum")),
        )


# ---- relationships -------------------------------------------------------


@_predicate("connected_to_region", reads=("edge_keys",))
@dataclass(frozen=True)
class ConnectedToRegion(Predicate):
    """§12.8: connected to another named region.

    "Connected" means shares an edge with a member. Members themselves are
    excluded by default, because the intent is almost always "the ring of faces
    around `inlet`", not "`inlet` and its ring" -- and `Or`-ing the region back
    in is easy, while subtracting it out after the fact is not.
    """

    region: str
    include_members: bool = False

    def matches(self, entity: EntityInfo, context: RuleContext) -> bool:
        members = context.region(self.region)
        if not members:
            return False
        if entity.reference in members:
            return self.include_members
        for reference in members:
            other = context.entity(reference)
            if other is not None and (entity.edge_keys & other.edge_keys):
                return True
        return False

    def describe(self) -> str:
        tail = " (members included)" if self.include_members else ""
        return f"connected to region {self.region!r}{tail}"

    def params(self) -> dict:
        return {"region": self.region, "include_members": self.include_members}

    @classmethod
    def from_params(cls, data: Mapping[str, Any]) -> "ConnectedToRegion":
        return cls(
            region=str(data["region"]),
            include_members=bool(data.get("include_members", False)),
        )


@_predicate("member_of_region")
@dataclass(frozen=True)
class MemberOfRegion(Predicate):
    """Membership of a named region -- the building block for refining one
    named selection into another (§12.7)."""

    region: str

    def matches(self, entity: EntityInfo, context: RuleContext) -> bool:
        return entity.reference in context.region(self.region)

    def describe(self) -> str:
        return f"is a member of region {self.region!r}"

    def params(self) -> dict:
        return {"region": self.region}

    @classmethod
    def from_params(cls, data: Mapping[str, Any]) -> "MemberOfRegion":
        return cls(region=str(data["region"]))


@_predicate("adjacent_to_volume")
@dataclass(frozen=True)
class AdjacentToVolume(Predicate):
    """§12.8: adjacent to a volume.

    Reads the adjacency the adapter recorded on the entity first, and falls
    back to the context's volume membership. Both exist because adjacency is
    known at two different times: a face bounding a fluid volume knows it at
    extraction, while a face that became adjacent when a region was defined
    only knows it from the region table.
    """

    volume: str

    def matches(self, entity: EntityInfo, context: RuleContext) -> bool:
        if self.volume in entity.adjacent_volumes:
            return True
        return entity.reference in context.volume(self.volume)

    def describe(self) -> str:
        return f"adjacent to volume {self.volume!r}"

    def params(self) -> dict:
        return {"volume": self.volume}

    @classmethod
    def from_params(cls, data: Mapping[str, Any]) -> "AdjacentToVolume":
        return cls(volume=str(data["volume"]))


@_predicate("tangent_to", reads=("surface_type", "normal", "axis", "edge_keys"))
@dataclass(frozen=True)
class TangentTo(Predicate):
    """§12.8: tangency, against a named reference entity.

    Tangency here means "shares an edge and meets it smoothly", the same
    definition `direct/selection.tangent` uses for the interactive chain. It is
    a G1 approximation: a true test needs curvature at the shared edge, and the
    limitation is declared on the capability row.
    """

    reference: str
    angle_tol_deg: float = DEFAULT_ANGLE_TOL_DEG

    def matches(self, entity: EntityInfo, context: RuleContext) -> bool:
        other = context.entity(self.reference)
        if other is None or other.reference == entity.reference:
            return False
        return tangent_entities(entity, other, self.angle_tol_deg)

    def describe(self) -> str:
        return f"tangent to {self.reference}"

    def params(self) -> dict:
        return {"reference": self.reference, "angle_tol_deg": self.angle_tol_deg}

    @classmethod
    def from_params(cls, data: Mapping[str, Any]) -> "TangentTo":
        return cls(
            reference=str(data["reference"]),
            angle_tol_deg=float(data.get("angle_tol_deg", DEFAULT_ANGLE_TOL_DEG)),
        )


@_predicate(
    "coplanar_with", reads=("surface_type", "normal", "plane_offset", "centroid")
)
@dataclass(frozen=True)
class CoplanarWith(Predicate):
    """§12.8: coplanarity, against a named reference entity.

    Same plane means same normal *and* same offset. Testing only the normal
    would select every parallel face in the model -- a different and usually
    unwanted intent, and the same trap `direct/selection.coplanar` documents.
    """

    reference: str
    tolerance: float = 1e-6
    angle_tol_deg: float = DEFAULT_ANGLE_TOL_DEG
    either_facing: bool = False

    def matches(self, entity: EntityInfo, context: RuleContext) -> bool:
        other = context.entity(self.reference)
        if other is None:
            return False
        return coplanar_entities(
            entity,
            other,
            tolerance=self.tolerance,
            angle_tol_deg=self.angle_tol_deg,
            either_facing=self.either_facing,
        )

    def describe(self) -> str:
        return f"coplanar with {self.reference}"

    def params(self) -> dict:
        return {
            "reference": self.reference,
            "tolerance": self.tolerance,
            "angle_tol_deg": self.angle_tol_deg,
            "either_facing": self.either_facing,
        }

    @classmethod
    def from_params(cls, data: Mapping[str, Any]) -> "CoplanarWith":
        return cls(
            reference=str(data["reference"]),
            tolerance=float(data.get("tolerance", 1e-6)),
            angle_tol_deg=float(data.get("angle_tol_deg", DEFAULT_ANGLE_TOL_DEG)),
            either_facing=bool(data.get("either_facing", False)),
        )


def _plane_offset(entity: EntityInfo) -> float | None:
    """The signed distance of a planar face's plane from the origin.

    Falls back to centroid . normal when the adapter did not record it: for a
    plane, any point on the face gives the same answer, and the centroid of a
    planar face lies on its plane.
    """
    if entity.plane_offset is not None:
        return entity.plane_offset
    if entity.surface_type is SurfaceType.PLANE and entity.normal is not None:
        return _dot(entity.centroid, entity.normal)
    return None


def coplanar_entities(
    a: EntityInfo,
    b: EntityInfo,
    *,
    tolerance: float = 1e-6,
    angle_tol_deg: float = DEFAULT_ANGLE_TOL_DEG,
    either_facing: bool = False,
) -> bool:
    """§12.8 coplanarity between two entities (§6.1: select coplanar faces)."""
    if a.surface_type is not SurfaceType.PLANE or b.surface_type is not SurfaceType.PLANE:
        return False
    mode = DirectionMode.EITHER if either_facing else DirectionMode.SAME
    if not directions_agree(a.normal, b.normal, mode, angle_tol_deg):
        return False
    offset_a, offset_b = _plane_offset(a), _plane_offset(b)
    if offset_a is None or offset_b is None:
        return False
    if either_facing and a.normal is not None and b.normal is not None:
        if _dot(a.normal, b.normal) < 0:
            offset_b = -offset_b
    return abs(offset_a - offset_b) <= tolerance + RANGE_SLACK


def tangent_entities(
    a: EntityInfo, b: EntityInfo, angle_tol_deg: float = DEFAULT_ANGLE_TOL_DEG
) -> bool:
    """§12.8 tangency between two entities (§6.1: select tangent face chain)."""
    if not (a.edge_keys & b.edge_keys):
        return False
    if a.smooth_edge_keys is not None and b.smooth_edge_keys is not None:
        # BUG-3630: measured at the shared edge, as Offset Face's chain check does. The surface rules below miss
        # a drafted corner round (a cone meeting drafted planes and a torus): Select Tangent Chain found nothing
        # while Offset Face refused the face alone as part of a tangent chain.
        return bool(a.edge_keys & b.edge_keys & a.smooth_edge_keys & b.smooth_edge_keys)
    if a.surface_type is SurfaceType.PLANE and b.surface_type is SurfaceType.PLANE:
        return directions_agree(a.normal, b.normal, DirectionMode.SAME, angle_tol_deg)
    if a.radius is not None and b.radius is not None:
        if abs(a.radius - b.radius) > DEFAULT_LINEAR_TOL:
            return False
        if a.axis is not None and b.axis is not None:
            return directions_agree(a.axis, b.axis, DirectionMode.EITHER, angle_tol_deg)
        return True
    # A plane meeting a cylinder is tangent when the plane contains the axis
    # direction -- i.e. the surface normal is perpendicular to the axis.
    plane, curved = (a, b) if a.surface_type is SurfaceType.PLANE else (b, a)
    if plane.surface_type is SurfaceType.PLANE and curved.axis is not None:
        if plane.normal is None:
            return False
        return abs(_dot(plane.normal, curved.axis)) <= math.sin(
            math.radians(angle_tol_deg)
        )
    return False


# ---- import provenance ---------------------------------------------------


@_predicate("color", reads=("color",))
@dataclass(frozen=True)
class ColorIs(Predicate):
    """§12.8: imported colour (§8.3: import naming preservation).

    Per-channel tolerance, because an 8-bit colour round-tripped through a STEP
    file arrives as 0.8039215686274510 rather than 0.8, and an equality test on
    floats would match nothing.
    """

    color: Vector
    tolerance: float = 1.0 / 255.0

    def __post_init__(self) -> None:
        object.__setattr__(self, "color", _vector(self.color, name="color"))

    def matches(self, entity: EntityInfo, context: RuleContext) -> bool:
        if entity.color is None:
            return False
        return all(
            abs(channel - target) <= self.tolerance + RANGE_SLACK
            for channel, target in zip(entity.color, self.color)
        )

    def describe(self) -> str:
        return f"imported colour is {self.color}"

    def params(self) -> dict:
        return {"color": list(self.color), "tolerance": self.tolerance}

    @classmethod
    def from_params(cls, data: Mapping[str, Any]) -> "ColorIs":
        return cls(
            color=_vector(data["color"], name="color"),
            tolerance=float(data.get("tolerance", 1.0 / 255.0)),
        )


@_predicate("layer", reads=("layer",))
@dataclass(frozen=True)
class LayerIs(Predicate):
    """§12.8: imported layer."""

    layer: str
    ignore_case: bool = True

    def matches(self, entity: EntityInfo, context: RuleContext) -> bool:
        if not entity.layer:
            return False
        if self.ignore_case:
            return entity.layer.casefold() == self.layer.casefold()
        return entity.layer == self.layer

    def describe(self) -> str:
        return f"imported layer is {self.layer!r}"

    def params(self) -> dict:
        return {"layer": self.layer, "ignore_case": self.ignore_case}

    @classmethod
    def from_params(cls, data: Mapping[str, Any]) -> "LayerIs":
        return cls(
            layer=str(data["layer"]),
            ignore_case=bool(data.get("ignore_case", True)),
        )


@_predicate("label", reads=("imported_label",))
@dataclass(frozen=True)
class LabelMatches(Predicate):
    """§12.8: imported label.

    Glob by default (`inlet_*`), regular expression on request. A bad pattern
    is a RuleError at construction, not a silent non-match at evaluation:
    "matched nothing" and "your pattern is invalid" must not look the same to a
    user staring at an empty preview.
    """

    pattern: str
    regex: bool = False
    ignore_case: bool = True

    def __post_init__(self) -> None:
        if self.regex:
            try:
                re.compile(self.pattern)
            except re.error as exc:
                raise RuleError(f"invalid label regex {self.pattern!r}: {exc}") from None

    def matches(self, entity: EntityInfo, context: RuleContext) -> bool:
        label = entity.imported_label
        if not label:
            return False
        if self.regex:
            flags = re.IGNORECASE if self.ignore_case else 0
            return re.search(self.pattern, label, flags) is not None
        if self.ignore_case:
            return fnmatch.fnmatch(label.casefold(), self.pattern.casefold())
        return fnmatch.fnmatchcase(label, self.pattern)

    def describe(self) -> str:
        style = "regex" if self.regex else "glob"
        return f"imported label matches {style} {self.pattern!r}"

    def params(self) -> dict:
        return {
            "pattern": self.pattern,
            "regex": self.regex,
            "ignore_case": self.ignore_case,
        }

    @classmethod
    def from_params(cls, data: Mapping[str, Any]) -> "LabelMatches":
        return cls(
            pattern=str(data["pattern"]),
            regex=bool(data.get("regex", False)),
            ignore_case=bool(data.get("ignore_case", True)),
        )


@_predicate("created_by_feature", reads=("created_by",))
@dataclass(frozen=True)
class CreatedByFeature(Predicate):
    """§12.8: created by a specific feature.

    This is rung 3 of the §12.13 ladder expressed as a selector: "the faces the
    fan-blade subtraction made" is a statement about what happened, not about
    what the result looks like.
    """

    feature: str

    def matches(self, entity: EntityInfo, context: RuleContext) -> bool:
        return bool(entity.created_by) and entity.created_by == self.feature

    def describe(self) -> str:
        return f"created by feature {self.feature!r}"

    def params(self) -> dict:
        return {"feature": self.feature}

    @classmethod
    def from_params(cls, data: Mapping[str, Any]) -> "CreatedByFeature":
        return cls(feature=str(data["feature"]))


@_predicate("created_by_operation", reads=("created_by_operation",))
@dataclass(frozen=True)
class CreatedByOperation(Predicate):
    """§12.8: created by a specific operation, e.g. `DIRECT.PULL.PLANAR`."""

    operation: str

    def matches(self, entity: EntityInfo, context: RuleContext) -> bool:
        return (
            bool(entity.created_by_operation)
            and entity.created_by_operation == self.operation
        )

    def describe(self) -> str:
        return f"created by operation {self.operation!r}"

    def params(self) -> dict:
        return {"operation": self.operation}

    @classmethod
    def from_params(cls, data: Mapping[str, Any]) -> "CreatedByOperation":
        return cls(operation=str(data["operation"]))


@_predicate("has_tag", reads=("tags",))
@dataclass(frozen=True)
class HasTag(Predicate):
    """§6.1: select by material tag or other user tag."""

    tag: str

    def matches(self, entity: EntityInfo, context: RuleContext) -> bool:
        return self.tag in entity.tags

    def describe(self) -> str:
        return f"tagged {self.tag!r}"

    def params(self) -> dict:
        return {"tag": self.tag}

    @classmethod
    def from_params(cls, data: Mapping[str, Any]) -> "HasTag":
        return cls(tag=str(data["tag"]))


# ---- topology status -----------------------------------------------------


@_predicate("is_opening", reads=("is_opening",))
@dataclass(frozen=True)
class IsOpening(Predicate):
    """§12.8: opening status (§6.1: select openings and free-edge loops)."""

    opening: bool = True

    def matches(self, entity: EntityInfo, context: RuleContext) -> bool:
        # An entity whose opening status was never determined matches neither
        # `IsOpening(True)` nor `IsOpening(False)`, for the reason `IsInternal`
        # spells out: "unknown" is not "no", and a rule that read it as "no"
        # would publish an unmeasured opening as a wall.
        if entity.is_opening is None:
            return False
        return bool(entity.is_opening) is self.opening

    def describe(self) -> str:
        return "is an opening" if self.opening else "is not an opening"

    def params(self) -> dict:
        return {"opening": self.opening}

    @classmethod
    def from_params(cls, data: Mapping[str, Any]) -> "IsOpening":
        return cls(opening=bool(data.get("opening", True)))


@_predicate("free_edges", reads=("free_edge_count",))
@dataclass(frozen=True)
class HasFreeEdges(Predicate):
    """§12.8: free-edge status.

    A free edge borders no second face. On a closed solid there are none; on an
    imported shell they are exactly the holes that will leak in a mesh, which
    is why §9.1 diagnoses them and §12.8 lets a rule select them.
    """

    minimum: int = 1

    def matches(self, entity: EntityInfo, context: RuleContext) -> bool:
        # A count nobody took is not a count of zero: `HasFreeEdges(minimum=0)`
        # must not sweep up every entity whose adapter never walked the
        # incidence map.
        if entity.free_edge_count is None:
            return False
        return entity.free_edge_count >= self.minimum

    def describe(self) -> str:
        return f"has at least {self.minimum} free edge(s)"

    def params(self) -> dict:
        return {"minimum": self.minimum}

    @classmethod
    def from_params(cls, data: Mapping[str, Any]) -> "HasFreeEdges":
        return cls(minimum=int(data.get("minimum", 1)))


@_predicate("is_internal", reads=("is_internal",))
@dataclass(frozen=True)
class IsInternal(Predicate):
    """§12.8: internal or external status (§6.1: select internal or external faces).

    An entity whose internal status was never determined matches neither
    `IsInternal(True)` nor `IsInternal(False)`. That is deliberate: "unknown"
    is not "external", and a wetted-surface rule that swallowed unknowns would
    publish the outside of a part as a fluid boundary.
    """

    internal: bool = True

    def matches(self, entity: EntityInfo, context: RuleContext) -> bool:
        if entity.is_internal is None:
            return False
        return bool(entity.is_internal) is self.internal

    def describe(self) -> str:
        return "is internal" if self.internal else "is external"

    def params(self) -> dict:
        return {"internal": self.internal}

    @classmethod
    def from_params(cls, data: Mapping[str, Any]) -> "IsInternal":
        return cls(internal=bool(data.get("internal", True)))


@_predicate("loop_count", reads=("loop_count",))
@dataclass(frozen=True)
class LoopCountBetween(Predicate):
    """Boundary-loop count: a face with more than one loop has a hole in it."""

    minimum: int | None = None
    maximum: int | None = None

    def __post_init__(self) -> None:
        _check_range(self.minimum, self.maximum, name="loop count range")

    def matches(self, entity: EntityInfo, context: RuleContext) -> bool:
        # The field this predicate reads is the one the fabricated default did
        # the most damage through: `loop_count == 1` used to be true of every
        # record whose wires were never counted, so the commonest loop rule of
        # all -- "faces with no hole in them" -- selected the whole model.
        if entity.loop_count is None:
            return False
        return _in_range(entity.loop_count, self.minimum, self.maximum)

    def describe(self) -> str:
        return f"loop count in [{_bound(self.minimum)}, {_bound(self.maximum)}]"

    def params(self) -> dict:
        return {"minimum": self.minimum, "maximum": self.maximum}

    @classmethod
    def from_params(cls, data: Mapping[str, Any]) -> "LoopCountBetween":
        return cls(
            minimum=None if data.get("minimum") is None else int(data["minimum"]),
            maximum=None if data.get("maximum") is None else int(data["maximum"]),
        )


@_predicate("reference_in")
@dataclass(frozen=True)
class ReferenceIn(Predicate):
    """An explicit entity list, as a predicate.

    §12.7 calls a static named selection "an explicit current entity list", and
    §6.1 requires converting a saved selection into a dynamic rule. Having the
    static case *be* a predicate is what makes that conversion a widening of an
    existing rule rather than a change of type -- and it lets a hybrid rule
    (§12.7) say "these faces, validated by these predicates".
    """

    references: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "references", tuple(str(r) for r in self.references))

    def matches(self, entity: EntityInfo, context: RuleContext) -> bool:
        return entity.reference in self.references

    def describe(self) -> str:
        if len(self.references) <= 4:
            return f"reference in {list(self.references)}"
        return f"reference in an explicit list of {len(self.references)}"

    def params(self) -> dict:
        return {"references": list(self.references)}

    @classmethod
    def from_params(cls, data: Mapping[str, Any]) -> "ReferenceIn":
        return cls(references=tuple(str(r) for r in data["references"]))


# ---- boolean combination -------------------------------------------------


@_predicate("and")
@dataclass(frozen=True)
class And(Predicate):
    """§12.8: boolean combination. All terms must hold.

    An empty `And` is True, matching the mathematical convention and the useful
    one: an unconstrained rule selects everything of its entity kind, which is
    what a user who has not yet added a condition expects to see in the
    preview.
    """

    terms: tuple[Predicate, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "terms", _as_terms(self.terms, name="and"))

    def matches(self, entity: EntityInfo, context: RuleContext) -> bool:
        return all(term.matches(entity, context) for term in self.terms)

    def describe(self) -> str:
        if not self.terms:
            return "always"
        return "(" + " and ".join(term.describe() for term in self.terms) + ")"

    def children(self) -> tuple[Predicate, ...]:
        return self.terms

    def params(self) -> dict:
        return {"terms": [term.to_dict() for term in self.terms]}

    @classmethod
    def from_params(cls, data: Mapping[str, Any]) -> "And":
        return cls(terms=tuple(predicate_from_dict(t) for t in data.get("terms", ())))


@_predicate("or")
@dataclass(frozen=True)
class Or(Predicate):
    """§12.8: boolean combination. At least one term must hold.

    An empty `Or` is False -- the dual of `And`, and equally deliberate: an
    alternation with no alternatives cannot be satisfied.
    """

    terms: tuple[Predicate, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "terms", _as_terms(self.terms, name="or"))

    def matches(self, entity: EntityInfo, context: RuleContext) -> bool:
        return any(term.matches(entity, context) for term in self.terms)

    def describe(self) -> str:
        if not self.terms:
            return "never"
        return "(" + " or ".join(term.describe() for term in self.terms) + ")"

    def children(self) -> tuple[Predicate, ...]:
        return self.terms

    def params(self) -> dict:
        return {"terms": [term.to_dict() for term in self.terms]}

    @classmethod
    def from_params(cls, data: Mapping[str, Any]) -> "Or":
        return cls(terms=tuple(predicate_from_dict(t) for t in data.get("terms", ())))


@_predicate("not")
@dataclass(frozen=True)
class Not(Predicate):
    """§12.8: boolean combination. Negation.

    Note the interaction with "absence is not a match": `Not(RadiusBetween(...))`
    selects planes, because a plane fails the radius test. That is the correct
    reading of "not a cylinder of radius 5" and it is worth stating, because the
    alternative reading -- "has a radius, and it is not 5" -- is what a user
    sometimes means. That one is `And(RadiusBetween(0, None), Not(...))`.
    """

    term: Predicate

    def __post_init__(self) -> None:
        if not isinstance(self.term, Predicate):
            raise RuleError(f"not: expected a predicate, got {type(self.term).__name__}")

    def matches(self, entity: EntityInfo, context: RuleContext) -> bool:
        return not self.term.matches(entity, context)

    def describe(self) -> str:
        return f"not {self.term.describe()}"

    def children(self) -> tuple[Predicate, ...]:
        return (self.term,)

    def params(self) -> dict:
        return {"term": self.term.to_dict()}

    @classmethod
    def from_params(cls, data: Mapping[str, Any]) -> "Not":
        return cls(term=predicate_from_dict(data["term"]))


@_predicate("always")
@dataclass(frozen=True)
class Always(Predicate):
    """A constant. Useful as a rule's starting point and in tests."""

    value: bool = True

    def matches(self, entity: EntityInfo, context: RuleContext) -> bool:
        return self.value

    def describe(self) -> str:
        return "always" if self.value else "never"

    def params(self) -> dict:
        return {"value": self.value}

    @classmethod
    def from_params(cls, data: Mapping[str, Any]) -> "Always":
        return cls(value=bool(data.get("value", True)))


def _as_terms(terms: Any, *, name: str) -> tuple[Predicate, ...]:
    if isinstance(terms, Predicate):
        terms = (terms,)
    resolved = tuple(terms)
    for term in resolved:
        if not isinstance(term, Predicate):
            raise RuleError(
                f"{name}: every term must be a Predicate, got {type(term).__name__}"
            )
    return resolved


def _bound(value: float | None) -> str:
    return "unbounded" if value is None else f"{value:g}"


# ------------------------------------------------------------------ results


def natural_key(reference: str) -> tuple:
    """Sort "Face2" before "Face10" (§20.5: deterministic output).

    Lexicographic order would put Face10 before Face2, and a preview that
    reorders itself between runs is a preview a reviewer cannot diff.
    """
    parts = re.split(r"(\d+)", reference)
    return tuple(int(p) if p.isdigit() else p for p in parts)


@dataclass(frozen=True)
class RuleDiff:
    """What changed when a rule was re-invoked (§6.1).

    §6.1 requires reinvoking a saved selection after geometry changes, and
    §12.13 puts rule-based selectors on the remapping ladder. Both need the
    answer to "and what moved?", not just the new list -- a rule that silently
    picks up three extra faces after an edit has changed a boundary condition.
    """

    added: tuple[str, ...] = ()
    removed: tuple[str, ...] = ()
    retained: tuple[str, ...] = ()

    @property
    def is_stable(self) -> bool:
        return not self.added and not self.removed

    @property
    def churn(self) -> int:
        return len(self.added) + len(self.removed)

    def to_dict(self) -> dict:
        return {
            "added": list(self.added),
            "removed": list(self.removed),
            "retained": list(self.retained),
            "stable": self.is_stable,
            "churn": self.churn,
        }


@dataclass(frozen=True)
class RuleMatch:
    """The result of evaluating a rule (§12.8).

    §12.8: "Rules must be previewable and must report how many entities they
    match." `count` is that number, and it is computed for every evaluation --
    preview and application take the identical path, so what the preview showed
    is necessarily what the application does.
    """

    references: tuple[str, ...] = ()
    evaluated: int = 0
    entity_kind: EntityKind = EntityKind.FACE
    rule_name: str = ""
    rule_id: str = ""
    statistics: Mapping[str, Any] = field(default_factory=dict)

    @property
    def count(self) -> int:
        """§12.8: how many entities the rule matches."""
        return len(self.references)

    @property
    def is_empty(self) -> bool:
        return not self.references

    def diff(self, previous: "RuleMatch | Iterable[str]") -> RuleDiff:
        """Compare against an earlier evaluation (§6.1: reinvoke)."""
        before = set(
            previous.references if isinstance(previous, RuleMatch) else previous
        )
        now = set(self.references)
        return RuleDiff(
            added=tuple(sorted(now - before, key=natural_key)),
            removed=tuple(sorted(before - now, key=natural_key)),
            retained=tuple(sorted(now & before, key=natural_key)),
        )

    def to_dict(self) -> dict:
        return {
            "rule_id": self.rule_id,
            "rule_name": self.rule_name,
            "entity_kind": self.entity_kind.value,
            "references": list(self.references),
            "count": self.count,
            "evaluated": self.evaluated,
            "statistics": dict(self.statistics),
        }


def _statistics(matched: Sequence[EntityInfo]) -> dict:
    """§6.1: display selection statistics and geometric properties."""
    if not matched:
        return {"count": 0, "total_area": 0.0, "total_length": 0.0, "surface_types": []}
    areas = [e.area for e in matched]
    return {
        "count": len(matched),
        "total_area": round(sum(areas), 9),
        "min_area": round(min(areas), 9),
        "max_area": round(max(areas), 9),
        # `or 0.0`, not a filter: an entity with no length contributes nothing
        # to a total length, and the total stays reported so a caller cannot
        # mistake "no lengths were known" for "the key is missing".
        "total_length": round(sum(e.length or 0.0 for e in matched), 9),
        "surface_types": sorted({e.surface_type.value for e in matched}),
        "bodies": sorted({e.object_name for e in matched if e.object_name}),
    }


# -------------------------------------------------------------------- rules


@dataclass(frozen=True)
class SelectionRuleDefinition:
    """A persisted, named, re-invokable §12.8 rule.

    Frozen, and identified by a `selrule_...` ID rather than by its name, for
    the reason §12.2 gives for every other entity: a rule the user renames must
    still be the rule the named region points at.

    §3.6 makes this engineering data. `to_dict`/`from_dict` round-trip exactly,
    and the round-trip is asserted, because a rule that comes back from a
    project file subtly different is a rule that renames a boundary on reload.
    """

    predicate: Predicate = field(default_factory=lambda: And(()))
    entity_kind: EntityKind = EntityKind.FACE
    name: str = ""
    description: str = ""
    rule_id: SemanticId | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.predicate, Predicate):
            raise RuleError(
                f"a rule needs a Predicate, got {type(self.predicate).__name__}"
            )
        object.__setattr__(self, "entity_kind", parse_entity_kind(self.entity_kind))

    @classmethod
    def create(cls, predicate: Predicate, **kw: Any) -> "SelectionRuleDefinition":
        """Build a rule with a fresh stable ID."""
        kw.setdefault("rule_id", new_selection_rule_id())
        return cls(predicate=predicate, **kw)

    # -- evaluation

    def matches(self, entity: EntityInfo, context: RuleContext = EMPTY_CONTEXT) -> bool:
        if self.entity_kind is not EntityKind.ANY and entity.kind is not self.entity_kind:
            return False
        return self.predicate.matches(entity, context)

    def evaluate(
        self,
        entities: Iterable[EntityInfo],
        context: RuleContext | None = None,
    ) -> RuleMatch:
        """Apply the rule. §12.8: reports how many entities it matches."""
        entities = list(entities)
        if context is None:
            context = RuleContext.from_entities(entities)
        matched = [e for e in entities if self.matches(e, context)]
        return RuleMatch(
            references=tuple(sorted((e.reference for e in matched), key=natural_key)),
            evaluated=len(entities),
            entity_kind=self.entity_kind,
            rule_name=self.name,
            rule_id=str(self.rule_id) if self.rule_id else "",
            statistics=_statistics(matched),
        )

    def preview(
        self,
        entities: Iterable[EntityInfo],
        context: RuleContext | None = None,
    ) -> RuleMatch:
        """§12.8: rules must be previewable.

        Identical to `evaluate` by construction rather than by discipline. A
        preview implemented separately from the application is a preview that
        can disagree with it, and a user who approved the disagreement has
        approved nothing.
        """
        return self.evaluate(entities, context)

    def explain(
        self,
        entities: Iterable[EntityInfo],
        context: RuleContext | None = None,
    ) -> dict:
        """Why the preview looks like that.

        Reports, per leaf predicate, how many candidates it would admit on its
        own. An empty preview is otherwise undiagnosable: the user cannot see
        whether the area range or the surface type is the term that excluded
        everything.
        """
        entities = list(entities)
        if context is None:
            context = RuleContext.from_entities(entities)
        of_kind = [
            e
            for e in entities
            if self.entity_kind is EntityKind.ANY or e.kind is self.entity_kind
        ]
        terms = []
        for term in self.predicate.walk():
            if term.children():
                continue
            admitted = sum(1 for e in of_kind if term.matches(e, context))
            terms.append(
                {
                    "predicate": term.kind,
                    "description": term.describe(),
                    "admits": admitted,
                }
            )
        match = self.evaluate(entities, context)
        return {
            "rule": self.describe(),
            "entity_kind": self.entity_kind.value,
            "candidates": len(entities),
            "of_declared_kind": len(of_kind),
            "count": match.count,
            "terms": terms,
        }

    def reinvoke(
        self,
        entities: Iterable[EntityInfo],
        previous: RuleMatch | Iterable[str],
        context: RuleContext | None = None,
    ) -> tuple[RuleMatch, RuleDiff]:
        """§6.1: reinvoke a saved selection after geometry changes.

        Returns both the new match and what moved, so a caller can decide
        whether the change is benign. §12.15's rule stands: the engine reports,
        and a critical region does not silently absorb three new faces.
        """
        match = self.evaluate(entities, context)
        return match, match.diff(previous)

    # -- composition

    def where(self, *terms: Predicate) -> "SelectionRuleDefinition":
        """Narrow the rule, keeping its identity."""
        return replace(self, predicate=And((self.predicate, *terms)))

    def describe(self) -> str:
        return f"{self.entity_kind.value} where {self.predicate.describe()}"

    # -- persistence (§3.6)

    def to_dict(self) -> dict:
        return {
            "rule_id": str(self.rule_id) if self.rule_id else None,
            "name": self.name,
            "description": self.description,
            "entity_kind": self.entity_kind.value,
            "predicate": self.predicate.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "SelectionRuleDefinition":
        raw_id = data.get("rule_id")
        tree = data["predicate"]
        if isinstance(tree, str):  # D-B034-9: a bare predicate tree is taken as the rule's predicate
            return cls(predicate=predicate_from_dict(dict(data)),
                       entity_kind=parse_entity_kind(data.get("entity_kind", EntityKind.FACE)))
        return cls(
            predicate=predicate_from_dict(tree),
            entity_kind=parse_entity_kind(data.get("entity_kind", EntityKind.FACE)),
            name=str(data.get("name", "")),
            description=str(data.get("description", "")),
            rule_id=SemanticId.parse(str(raw_id)) if raw_id else None,
        )

    # -- backward compatibility

    @classmethod
    def from_legacy(
        cls,
        *,
        surface_type: Any = None,
        min_area: float | None = None,
        max_area: float | None = None,
        min_radius: float | None = None,
        max_radius: float | None = None,
        normal_parallel_to: Sequence[float] | None = None,
        internal: bool | None = None,
        **kw: Any,
    ) -> "SelectionRuleDefinition":
        """Build a rule from the original `DIRECT.SELECT.RULE` parameters.

        The first `SelectionRule` had seven fixed optional fields. Those
        parameters are a published Facade contract (`DIRECT.SELECT.RULE`), so
        they keep working exactly as they did -- this function is how, and it
        is what lets the richer engine replace the old matcher without any
        caller changing.
        """
        terms: list[Predicate] = []
        if surface_type is not None:
            terms.append(SurfaceTypeIs(parse_surface_type(surface_type)))
        if min_area is not None or max_area is not None:
            terms.append(AreaBetween(minimum=min_area, maximum=max_area))
        if min_radius is not None or max_radius is not None:
            terms.append(RadiusBetween(minimum=min_radius, maximum=max_radius))
        if normal_parallel_to is not None:
            terms.append(
                NormalParallelToAxis(
                    axis=_vector(normal_parallel_to, name="normal_parallel_to"),
                    mode=DirectionMode.EITHER,
                )
            )
        if internal is not None:
            terms.append(IsInternal(internal=bool(internal)))
        return cls(predicate=And(tuple(terms)), **kw)


# ------------------------------------------------------- named selections


class SelectionMode(str, Enum):
    """§12.7: how a named selection determines its members."""

    STATIC = "static"
    RULE = "rule"
    HISTORY = "history"
    HYBRID = "hybrid"


def parse_selection_mode(value: Any) -> SelectionMode:
    """Coerce to a `SelectionMode`, accepting a member or its value.

    Not `SelectionMode(str(value))`. Since Python 3.11 `str(SelectionMode.STATIC)`
    is "SelectionMode.STATIC", not "static", so round-tripping a member through
    str() raises -- and a caller passing the enum would fail while a caller
    passing a string worked.
    """
    if isinstance(value, SelectionMode):
        return value
    try:
        return SelectionMode(str(value).strip().lower())
    except ValueError:
        known = ", ".join(m.value for m in SelectionMode)
        raise RuleError(
            f"unknown selection mode {value!r}; known: {known}"
        ) from None


@dataclass(frozen=True)
class NamedSelection:
    """A §12.7 named-selection group.

    The four modes are not four implementations. STATIC is an explicit list,
    RULE is a predicate, HISTORY is a list supplied by the modelling history,
    and HYBRID is §12.7's "history mapping followed by rule validation" -- the
    history proposes and the rule confirms. That last one is the only mode
    §12.15 lets near a critical region without review, because it carries both
    a lineage statement and an independent geometric check.
    """

    name: str
    mode: SelectionMode = SelectionMode.STATIC
    entity_kind: EntityKind = EntityKind.FACE
    members: tuple[str, ...] = ()
    rule: SelectionRuleDefinition | None = None
    selection_id: SemanticId | None = None
    description: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "mode", parse_selection_mode(self.mode))
        object.__setattr__(self, "entity_kind", parse_entity_kind(self.entity_kind))
        object.__setattr__(self, "members", tuple(str(m) for m in self.members))
        if self.mode in (SelectionMode.RULE, SelectionMode.HYBRID) and self.rule is None:
            raise RuleError(
                f"named selection {self.name!r} is {self.mode.value}-based but has no rule"
            )
        if self.mode is SelectionMode.HYBRID and not self.members:
            # An empty *static* selection is legal -- a group the user has not
            # filled yet. An empty hybrid one is contradictory: §12.7 defines
            # hybrid as history mapping validated by a rule, and a validation
            # with nothing to validate is a rule-based selection wearing the
            # wrong label, which would silently select the whole model.
            raise RuleError(
                f"named selection {self.name!r} is hybrid but has no history "
                f"members to validate; use mode='rule' for a pure rule"
            )

    @classmethod
    def create(cls, name: str, **kw: Any) -> "NamedSelection":
        kw.setdefault("selection_id", SemanticId.new(_SELECTION_KIND))
        return cls(name=name, **kw)

    def resolve(
        self,
        entities: Iterable[EntityInfo],
        context: RuleContext | None = None,
    ) -> RuleMatch:
        """Current members, for this revision's geometry."""
        entities = list(entities)
        if context is None:
            context = RuleContext.from_entities(entities)

        if self.mode is SelectionMode.RULE:
            assert self.rule is not None  # guarded in __post_init__
            return replace(self.rule.evaluate(entities, context), rule_name=self.name)

        if self.mode is SelectionMode.HYBRID:
            assert self.rule is not None
            proposed = set(self.members)
            kept = [
                e
                for e in entities
                if e.reference in proposed and self.rule.matches(e, context)
            ]
            return RuleMatch(
                references=tuple(sorted((e.reference for e in kept), key=natural_key)),
                evaluated=len(entities),
                entity_kind=self.entity_kind,
                rule_name=self.name,
                rule_id=str(self.rule.rule_id) if self.rule.rule_id else "",
                statistics=_statistics(kept),
            )

        # STATIC and HISTORY both carry an explicit list; they differ in where
        # the list came from, which matters to §12.13's evidence, not here.
        present = [e for e in entities if e.reference in set(self.members)]
        return RuleMatch(
            references=tuple(sorted((e.reference for e in present), key=natural_key)),
            evaluated=len(entities),
            entity_kind=self.entity_kind,
            rule_name=self.name,
            statistics=_statistics(present),
        )

    def missing_members(self, entities: Iterable[EntityInfo]) -> tuple[str, ...]:
        """Members that no longer exist (§12.4: names pointing at missing entities)."""
        if self.mode is SelectionMode.RULE:
            return ()
        present = {e.reference for e in entities}
        return tuple(sorted(set(self.members) - present, key=natural_key))

    def as_rule(self) -> SelectionRuleDefinition:
        """§6.1: convert a saved selection into a dynamic rule.

        A static list becomes a `ReferenceIn` predicate, which is a rule that
        happens to name its members. The user can then widen it a term at a
        time instead of starting again.
        """
        if self.rule is not None:
            return self.rule
        return SelectionRuleDefinition.create(
            predicate=ReferenceIn(self.members),
            entity_kind=self.entity_kind,
            name=self.name,
            description=self.description,
        )

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "mode": self.mode.value,
            "entity_kind": self.entity_kind.value,
            "members": list(self.members),
            "rule": self.rule.to_dict() if self.rule else None,
            "selection_id": str(self.selection_id) if self.selection_id else None,
            "description": self.description,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "NamedSelection":
        raw_id = data.get("selection_id")
        raw_rule = data.get("rule")
        return cls(
            name=str(data["name"]),
            mode=parse_selection_mode(data.get("mode", SelectionMode.STATIC)),
            entity_kind=parse_entity_kind(data.get("entity_kind", EntityKind.FACE)),
            members=tuple(str(m) for m in data.get("members", ())),
            rule=SelectionRuleDefinition.from_dict(raw_rule) if raw_rule else None,
            selection_id=SemanticId.parse(str(raw_id)) if raw_id else None,
            description=str(data.get("description", "")),
        )


#: Named selections reuse the selection-rule ID kind: both are "a saved way of
#: pointing at entities", and §6.1 requires converting one into the other, so a
#: separate prefix would change the identity across a conversion the user
#: experiences as widening a filter.
_SELECTION_KIND = IdKind.SELECTION_RULE


@dataclass
class RuleLibrary:
    """The saved rules and named selections of one document (§3.6, §12.7).

    Mutable, unlike everything it holds: the library is a collection that grows
    as the user works, while each rule in it is a frozen statement that must
    not change under the region pointing at it.
    """

    selections: dict[str, NamedSelection] = field(default_factory=dict)

    def add(self, selection: NamedSelection) -> NamedSelection:
        if selection.name in self.selections:
            raise RuleError(f"a named selection called {selection.name!r} already exists")
        self.selections[selection.name] = selection
        return selection

    def replace_selection(self, selection: NamedSelection) -> NamedSelection:
        self.selections[selection.name] = selection
        return selection

    def get(self, name: str) -> NamedSelection:
        try:
            return self.selections[name]
        except KeyError:
            known = ", ".join(sorted(self.selections)) or "none"
            raise RuleError(f"no named selection {name!r}; known: {known}") from None

    def remove(self, name: str) -> None:
        self.selections.pop(name, None)

    def resolve_all(
        self,
        entities: Iterable[EntityInfo],
        context: RuleContext | None = None,
    ) -> dict[str, RuleMatch]:
        entities = list(entities)
        if context is None:
            context = RuleContext.from_entities(entities)
        return {
            name: selection.resolve(entities, context)
            for name, selection in sorted(self.selections.items())
        }

    def context_from(
        self,
        entities: Iterable[EntityInfo],
        **overrides: Any,
    ) -> RuleContext:
        """Build a context whose `region_members` are this library's selections.

        This is what makes `ConnectedToRegion` composable with the library:
        a rule can refer to a named selection resolved a moment earlier, which
        is how "the ring of faces around `inlet`" is expressible at all.
        """
        entities = list(entities)
        base = RuleContext.from_entities(entities, **overrides)
        resolved = {
            name: frozenset(match.references)
            for name, match in self.resolve_all(entities, base).items()
        }
        merged = dict(base.region_members)
        merged.update(resolved)
        return replace(base, region_members=merged)

    def to_dict(self) -> dict:
        return {
            "selections": [
                self.selections[name].to_dict() for name in sorted(self.selections)
            ]
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "RuleLibrary":
        library = cls()
        for entry in data.get("selections", ()):
            library.add(NamedSelection.from_dict(entry))
        return library
