# SPDX-License-Identifier: LGPL-2.1-or-later
"""Unified selection and power selection (Master Plan 6.1, 7.1, 12.8, FC4).

6.1 states the rule that shapes this module:

    The selection system must serve both interactive modelling and semantic
    naming. There must not be separate incompatible selection models for CAD
    and CFD regions.

So there is one predicate vocabulary here, and both the Direct Edit tools
(7.1) and the rule-based named regions (12.8) draw from it. A second selection
model for CFD would guarantee the two drift, and then "select the faces I named
inlet" and "select these faces" would mean subtly different things.

Predicates are pure functions of a `FaceInfo` record rather than of a live
FoamCAD face, which keeps the matching logic testable on a bare interpreter and
lets the same rules run in a Worker (19.5).
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from functools import lru_cache

from ..semantic.rules import (
    DEFAULT_ANGLE_TOL_DEG,
    DEFAULT_LINEAR_TOL,
    RadiusEquals,
    RuleContext,
    entity_from_face_info,
    tangent_entities,
)

_TOL = 1e-7


class SelectionIntent(str, Enum):
    """Power-selection intents (6.1, 7.1)."""

    SINGLE = "single"
    TANGENT_CHAIN = "tangent_chain"
    COPLANAR = "coplanar"
    SAME_RADIUS = "same_radius"
    CONNECTED = "connected"
    PARALLEL_NORMAL = "parallel_normal"
    OPPOSITE_NORMAL = "opposite_normal"
    SAME_AREA = "same_area"
    ALL_HOLES = "all_holes"
    INTERNAL = "internal"
    EXTERNAL = "external"
    # BUG-4275: chamfer faces of one width joined end to end; it needs the shape, so the facade grows it
    # (`prep.defeature_rules.chamfer_chain`), not `expand`
    CHAMFER_CHAIN = "chamfer_chain"
    # F13 (FoamMesh hand-off): the faces the seed lands on under a transform (a periodic partner), and the
    # faces of the seed's type with its radius and area
    TRANSFORM_MATCH = "transform_match"
    SAME_TYPE_AND_SIZE = "same_type_and_size"


@dataclass(frozen=True)
class FaceInfo:
    """What the selection engine knows about one face.

    Deliberately plain data: extracted once by the adapter, then matched
    without touching the kernel again. A predicate that re-queried OCCT per
    candidate would make rule evaluation O(n) kernel calls on large models,
    which RG6 would then have to explain.
    """

    reference: str  # "FaceN" within its parent shape
    surface_type: str  # Plane | Cylinder | Cone | Sphere | Toroid | ...
    area: float
    centroid: tuple[float, float, float]
    normal: tuple[float, float, float] | None
    radius: float | None
    axis: tuple[float, float, float] | None
    is_internal: bool
    edge_hashes: frozenset[int] = frozenset()
    plane_offset: float | None = None  # signed distance of the plane from origin

    # -- topology the face knows only in the company of its siblings.
    #
    # Free-edge status is not a property of a face on its own: an edge is free
    # when *no second face in the parent shape* uses it, so the whole shape has
    # to be walked once to answer it. That is why these arrive through
    # `all_face_info` and default to None here -- a record built for one face
    # in isolation has not measured them, and §12.8's opening predicates must
    # read that as "unknown", never as "no".
    loop_count: int | None = None  # boundary wires; >1 means the face has a hole
    free_edge_count: int | None = None
    is_opening: bool | None = None
    bounds: tuple[float, float, float, float, float, float] | None = None

    # -- provenance (§12.8: "parent body or component")
    object_name: str = ""  # the document object this face belongs to
    component: str = ""  # its assembly container, when it has one

    # BUG-3630: hashes of this face's edges along which it meets its neighbour smoothly (normals agree at the
    # edge's middle), measured by `all_face_info`; None when not measured.
    smooth_edges: frozenset[int] | None = None

    @property
    def index(self) -> int:
        return int(self.reference[4:])


def _dot(a, b) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _parallel(a, b, tol: float = _TOL) -> bool:
    return abs(abs(_dot(a, b)) - 1.0) < tol


def _same_direction(a, b, tol: float = _TOL) -> bool:
    return abs(_dot(a, b) - 1.0) < tol


def _opposite(a, b, tol: float = _TOL) -> bool:
    return abs(_dot(a, b) + 1.0) < tol


# ------------------------------------------------ the bridge to the §12.8 engine
#
# §6.1: "There must not be separate incompatible selection models." Two
# predicates here -- same-radius and tangency -- have an exact counterpart in
# `semantic/rules.py`, and for a while there were two implementations of each
# that disagreed on real geometry: this module's `tangent` fell through to
# `return True` for any mixed plane/curved pair sharing an edge, so a tangent
# chain grown from a fillet on a filleted block returned all ten faces
# including the two caps that meet every fillet at ninety degrees, where the
# §12.8 `tangent_to` predicate correctly returned two. The interactive intent
# is *the same geometric question* as the persisted predicate; it now asks the
# §12.8 engine rather than answering it a second time.
#
# The layering runs the way `semantic/rules.py` documents it: `direct` reads
# the semantic module, never the reverse, so the rule engine stays loadable in
# a Worker (§19.5).

#: An empty document context. The two §12.8 predicates borrowed here are
#: properties of the entities themselves -- a radius, an axis, a shared edge --
#: and never read the document, so one shared empty context is exact and
#: allocating one per candidate would allocate for nothing.
_NO_CONTEXT = RuleContext()


@lru_cache(maxsize=2048)
def _as_entity(face: FaceInfo):
    """Bridge one `FaceInfo` into the `EntityInfo` the §12.8 engine reads.

    Cached because `_grow` is quadratic in the face count and converts the same
    record many times over one gesture. `FaceInfo` is frozen and compares by
    value, so an entry cannot go stale: two records that hash equal describe
    the same face.
    """
    return entity_from_face_info(face)


# ------------------------------------------------------------- predicates


def coplanar(seed: FaceInfo, candidate: FaceInfo, tol: float = 1e-6) -> bool:
    """6.1: select coplanar faces.

    Same plane means same normal *and* same offset. Testing only the normal
    would select every parallel face in the model, which is a different and
    usually unwanted intent.
    """
    if seed.surface_type != "Plane" or candidate.surface_type != "Plane":
        return False
    if seed.normal is None or candidate.normal is None:
        return False
    if not _same_direction(seed.normal, candidate.normal, tol):
        return False
    if seed.plane_offset is None or candidate.plane_offset is None:
        return False
    return abs(seed.plane_offset - candidate.plane_offset) < tol


def same_radius(
    seed: FaceInfo, candidate: FaceInfo, tol: float = DEFAULT_LINEAR_TOL
) -> bool:
    """6.1: select cylindrical **or** conical faces of the same radius.

    The surface *family* is deliberately not part of the test. 6.1 names both
    families in one breath because they occur in one breath: a turned shaft is
    a cylinder and its tip is a cone of the same base radius, and a user asking
    for "everything at radius 9" means the feature, not the half of it that
    happens to be cylindrical. Requiring `seed.surface_type ==
    candidate.surface_type` returned the shaft alone.

    The comparison is not written out here. It *is* the 12.8 `radius_equals`
    predicate, so the interactive intent and the persisted rule cannot drift
    apart into the two incompatible selection models 6.1 forbids. A face with
    no radius -- every plane -- carries nothing to compare and never matches.
    """
    if seed.radius is None:
        return False
    return RadiusEquals(value=seed.radius, tolerance=tol).matches(
        _as_entity(candidate), _NO_CONTEXT
    )


def parallel_normal(seed: FaceInfo, candidate: FaceInfo, tol: float = 1e-6) -> bool:
    if seed.normal is None or candidate.normal is None:
        return False
    return _same_direction(seed.normal, candidate.normal, tol)


def opposite_normal(seed: FaceInfo, candidate: FaceInfo, tol: float = 1e-6) -> bool:
    if seed.normal is None or candidate.normal is None:
        return False
    return _opposite(seed.normal, candidate.normal, tol)


def same_area(seed: FaceInfo, candidate: FaceInfo, rel_tol: float = 1e-6) -> bool:
    """6.1: select faces by area range."""
    if seed.area <= 0:
        return False
    return abs(candidate.area - seed.area) / seed.area < rel_tol


def tangent(
    seed: FaceInfo, candidate: FaceInfo, angle_tol_deg: float = DEFAULT_ANGLE_TOL_DEG
) -> bool:
    """Tangent continuity across a shared edge (6.1: tangent face chain).

    Approximated as: the faces share an edge and their surfaces meet smoothly.
    A true G1 test needs curvature at the shared edge; that limitation is
    declared on the capability row and is unchanged.

    What did change is that there is now one implementation of it. This
    function used to decide tangency itself and fell through to `return True`
    whenever one face was planar and the other curved -- which made *sharing an
    edge* sufficient, so `intent=tangent_chain` grown from a fillet on a
    filleted block returned all ten faces: the two caps meet each fillet at
    ninety degrees and were swept in with the four side planes that genuinely
    blend into it. Construction arithmetic says eight.

    `semantic.rules.tangent_entities` had the correct test for that pair all
    along -- a plane is tangent to a curved face when its normal is
    perpendicular to the curved axis -- so it is the one that survives.
    Tangency is asked here and answered there.
    """
    return tangent_entities(_as_entity(seed), _as_entity(candidate), angle_tol_deg)


def connected(seed: FaceInfo, candidate: FaceInfo) -> bool:
    """6.1: select connected faces -- shares at least one edge."""
    return bool(seed.edge_hashes & candidate.edge_hashes)


#: Relative area tolerance of the pairing intents: the pair checks' 1 % (validate.PAIR_AREA_TOLERANCE).
PAIR_AREA_TOLERANCE = 0.01


def same_type_and_size(seed: FaceInfo, candidate: FaceInfo, rel_tol: float = PAIR_AREA_TOLERANCE,
                       radius_tol: float = DEFAULT_LINEAR_TOL) -> bool:
    """F13: the same surface type, area within 1 % and, for a curved face, the same radius."""
    if candidate.surface_type != seed.surface_type or seed.area <= 0:
        return False
    if abs(candidate.area - seed.area) > rel_tol * max(seed.area, candidate.area):
        return False
    if seed.radius is None and candidate.radius is None:
        return True
    if seed.radius is None or candidate.radius is None:
        return False
    return abs(seed.radius - candidate.radius) <= radius_tol


_SURFACE_TYPES = {"Plane": "plane", "Cylinder": "cylinder", "Cone": "cone", "Sphere": "sphere",
                  "Toroid": "torus", "Torus": "torus", "BSplineSurface": "bspline", "BezierSurface": "bezier",
                  "SurfaceOfRevolution": "revolution", "SurfaceOfExtrusion": "extrusion"}


def _signature(face: FaceInfo):
    """A face as the signature the pair checks read (type, area, centroid, normal, radius)."""
    from ..semantic.region import GeometricSignature, SurfaceType  # noqa: PLC0415

    kind = SurfaceType(_SURFACE_TYPES.get(face.surface_type, "other"))
    return GeometricSignature(surface_type=kind, area=face.area, centroid=tuple(face.centroid),
                              normal=tuple(face.normal) if face.normal is not None else None,
                              radius=face.radius, parent_body=face.object_name)


def _lands_on(seed: FaceInfo, candidate: FaceInfo, transform: dict, tol: float) -> bool:
    from ..semantic.pair_checks import normal_map, point_map  # noqa: PLC0415

    if not same_type_and_size(seed, candidate, radius_tol=max(tol, DEFAULT_LINEAR_TOL)):
        return False
    target = point_map(transform)(seed.centroid)
    if sum((target[i] - candidate.centroid[i]) ** 2 for i in range(3)) ** 0.5 > tol:
        return False
    if seed.normal is not None and candidate.normal is not None:
        moved = normal_map(transform)(seed.normal)
        norm = _dot(moved, moved) ** 0.5 * _dot(candidate.normal, candidate.normal) ** 0.5
        if norm <= 0 or abs(abs(_dot(moved, candidate.normal)) / norm - 1.0) > 1e-6:
            return False
    return True


def transform_match(seed: FaceInfo, candidates: list[FaceInfo], transform=None,
                    tol: float | None = None) -> list[str]:
    """F13: the faces `seed` lands on when moved by `transform` (same type, area within 1 %, centroid within
    `tol`, normal parallel), with the seed, in index order.

    `transform` is a pair transform ({"type": "translational", ...} / "rotational" / "coincident", see
    `semantic.pair_checks.normalise_transform`), or None / "infer": the F11 search limited to the seed
    (`pair_search.face_transform`: coincident on another body, a translation between opposite faces facing
    away from each other, or the rotation that turns the seed onto the candidate). `tol` defaults to the periodic
    gate's 1e-3 of the seed's size (square root of its area). Pure: plain `FaceInfo` data only.
    """
    from ..semantic.pair_checks import normalise_transform  # noqa: PLC0415
    from ..semantic.pair_search import Candidate, face_transform  # noqa: PLC0415

    tol = 1e-3 * seed.area ** 0.5 if tol is None else float(tol)
    fixed = None if transform in (None, "infer") else normalise_transform(transform)
    matched = {seed.reference}
    for candidate in candidates:
        if candidate.reference == seed.reference and candidate.object_name == seed.object_name:
            continue
        mapping = fixed
        if mapping is None:
            if not same_type_and_size(seed, candidate):
                continue
            mapping = face_transform(Candidate(seed.reference, seed.object_name, _signature(seed)),
                                     Candidate(candidate.reference, candidate.object_name, _signature(candidate)))
            if mapping is None:
                continue
        if _lands_on(seed, candidate, mapping, tol):
            matched.add(candidate.reference)
    return sorted(matched, key=lambda r: int(r[4:]))


def match_transform(seed: FaceInfo, partner: FaceInfo):
    """M7 D-B033-3: the transform `transform_match` inferred from `seed` onto `partner` (a pair transform dict),
    or None. Pure."""
    from ..semantic.pair_search import Candidate, face_transform  # noqa: PLC0415

    return face_transform(Candidate(seed.reference, seed.object_name, _signature(seed)),
                          Candidate(partner.reference, partner.object_name, _signature(partner)))


_PREDICATES = {
    SelectionIntent.COPLANAR: coplanar,
    SelectionIntent.SAME_RADIUS: same_radius,
    SelectionIntent.PARALLEL_NORMAL: parallel_normal,
    SelectionIntent.OPPOSITE_NORMAL: opposite_normal,
    SelectionIntent.SAME_AREA: same_area,
    SelectionIntent.TANGENT_CHAIN: tangent,
    SelectionIntent.CONNECTED: connected,
    SelectionIntent.SAME_TYPE_AND_SIZE: same_type_and_size,
}


def expand(
    seed: FaceInfo, candidates: list[FaceInfo], intent: SelectionIntent, transform=None
) -> list[str]:
    """Grow a selection from one face by intent (6.1, 7.1).

    Returns face references including the seed, in stable index order so the
    result is deterministic (20.5). `transform` is read by TRANSFORM_MATCH only
    (None infers it; see `transform_match`).
    """
    if intent is SelectionIntent.SINGLE:
        return [seed.reference]

    if intent is SelectionIntent.TRANSFORM_MATCH:
        return transform_match(seed, candidates, transform)

    if intent in (SelectionIntent.INTERNAL, SelectionIntent.EXTERNAL):
        want = intent is SelectionIntent.INTERNAL
        return sorted(
            (c.reference for c in candidates if c.is_internal == want),
            key=lambda r: int(r[4:]),
        )

    if intent is SelectionIntent.ALL_HOLES:
        # 6.1: select openings. A hole is an internal cylindrical face.
        return sorted(
            (
                c.reference
                for c in candidates
                if c.surface_type == "Cylinder" and c.is_internal
            ),
            key=lambda r: int(r[4:]),
        )

    predicate = _PREDICATES.get(intent)
    if predicate is None:
        raise ValueError(f"unsupported selection intent {intent!r}")

    if intent in (SelectionIntent.TANGENT_CHAIN, SelectionIntent.CONNECTED):
        return _grow(seed, candidates, predicate)

    matched = {seed.reference}
    for candidate in candidates:
        if predicate(seed, candidate):
            matched.add(candidate.reference)
    return sorted(matched, key=lambda r: int(r[4:]))


def _grow(seed: FaceInfo, candidates: list[FaceInfo], predicate) -> list[str]:
    """Transitively grow through adjacency (6.1: grow selection through adjacency).

    A tangent chain is transitive: a fillet running around a part is a sequence
    of faces each tangent to the next, not all tangent to the first. Matching
    only against the seed would return the seed's immediate neighbours and stop.
    """
    by_reference = {c.reference: c for c in candidates}
    matched = {seed.reference}
    frontier = [seed]

    while frontier:
        current = frontier.pop()
        for candidate in candidates:
            if candidate.reference in matched:
                continue
            if predicate(current, candidate):
                matched.add(candidate.reference)
                frontier.append(by_reference[candidate.reference])

    return sorted(matched, key=lambda r: int(r[4:]))


def blend_chain(seed: FaceInfo, candidates: list[FaceInfo]) -> list[str]:
    """The round a user picked, for Fill Round (7.4): curved faces only.

    A tangent chain legitimately runs through the planar walls a fillet
    blends into, and from those walls into every other fillet on the part --
    so filling the tangent chain of one fillet deleted every round and cone
    and the walls between them (TI-A-04). A round is the blend itself: grow
    tangentially, but never into or through a plane.
    """
    curved = [c for c in candidates if c.surface_type != "Plane"]
    if seed.surface_type == "Plane":
        return []
    return _grow(seed, curved, tangent)


@dataclass(frozen=True)
class SelectionRule:
    """The seven-field rule of the original `DIRECT.SELECT.RULE` contract.

    Superseded by `foamcad.semantic.rules.SelectionRuleDefinition`, which
    implements the full §12.8 predicate set, boolean combination, persistence,
    and re-invocation. This type is kept because these seven fields *are* the
    published Facade parameters: `SelectionRuleDefinition.from_legacy` builds
    the equivalent rule, and `Test/test_selection_rules.py::TestLegacyContract`
    asserts the two agree face for face on the same input.

    Prefer the semantic engine for anything new. Two rule implementations that
    can disagree is exactly the split §6.1 forbids -- so this one does not grow
    a predicate, ever; it stays the frozen definition of the old contract that
    the new engine is tested against.
    """

    surface_type: str | None = None
    min_area: float | None = None
    max_area: float | None = None
    min_radius: float | None = None
    max_radius: float | None = None
    normal_parallel_to: tuple[float, float, float] | None = None
    internal: bool | None = None

    def matches(self, face: FaceInfo) -> bool:
        if self.surface_type is not None and face.surface_type != self.surface_type:
            return False
        if self.min_area is not None and face.area < self.min_area:
            return False
        if self.max_area is not None and face.area > self.max_area:
            return False
        if self.min_radius is not None:
            if face.radius is None or face.radius < self.min_radius:
                return False
        if self.max_radius is not None:
            if face.radius is None or face.radius > self.max_radius:
                return False
        if self.normal_parallel_to is not None:
            if face.normal is None or not _parallel(face.normal, self.normal_parallel_to):
                return False
        if self.internal is not None and face.is_internal != self.internal:
            return False
        return True

    def apply(self, candidates: list[FaceInfo]) -> list[str]:
        """12.8: rules must be previewable and report how many entities match."""
        return sorted(
            (c.reference for c in candidates if self.matches(c)),
            key=lambda r: int(r[4:]),
        )

    def to_dict(self) -> dict:
        return {
            "surface_type": self.surface_type,
            "min_area": self.min_area,
            "max_area": self.max_area,
            "min_radius": self.min_radius,
            "max_radius": self.max_radius,
            "normal_parallel_to": list(self.normal_parallel_to)
            if self.normal_parallel_to
            else None,
            "internal": self.internal,
        }
