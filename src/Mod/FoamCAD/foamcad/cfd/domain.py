# SPDX-License-Identifier: LGPL-2.1-or-later
"""Fluid-domain sizing (Master Plan FC6, §11).

The arithmetic behind an external enclosure: given what the model occupies and
how much clearance the analyst wants around it, where do the domain's walls go.

Pure, and deliberately so. Sizing an enclosure is where a CFD case is silently
ruined -- an under-sized domain blocks the flow it was meant to resolve, and
the geometry is *valid* either way, so nothing downstream complains. That makes
it exactly the kind of arithmetic that must be checkable without a kernel, a
document, or a GUI. `handlers.py` turns these numbers into solids and does no
arithmetic of its own.

Everything here is millimetres. Unit conversion happens at the Facade boundary
(Contract A.3), so a Quantity never reaches this module.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

#: Axis names to index. Flow and "up" are given as signed axes ("+x", "-z").
_AXES = {"x": 0, "y": 1, "z": 2}


class DomainError(ValueError):
    """A domain cannot be sized from what was asked for."""


def parse_axis(text: str) -> tuple[int, float]:
    """"+x" -> (0, 1.0); "-z" -> (2, -1.0). A bare "y" means "+y"."""
    raw = str(text).strip().lower()
    if not raw:
        raise DomainError("an axis is required, e.g. '+x'")
    sign = 1.0
    if raw[0] in "+-":
        sign = -1.0 if raw[0] == "-" else 1.0
        raw = raw[1:]
    if raw not in _AXES:
        raise DomainError(
            f"unknown axis {text!r}; use one of "
            f"{sorted('+' + a for a in _AXES) + sorted('-' + a for a in _AXES)}"
        )
    return _AXES[raw], sign


@dataclass(frozen=True)
class Bounds:
    """An axis-aligned box in millimetres."""

    xmin: float
    ymin: float
    zmin: float
    xmax: float
    ymax: float
    zmax: float

    def __post_init__(self) -> None:
        for low, high, axis in (
            (self.xmin, self.xmax, "x"),
            (self.ymin, self.ymax, "y"),
            (self.zmin, self.zmax, "z"),
        ):
            if high < low:
                raise DomainError(
                    f"bounds are inverted on {axis}: {low} > {high}"
                )

    @property
    def lengths(self) -> tuple[float, float, float]:
        return (
            self.xmax - self.xmin,
            self.ymax - self.ymin,
            self.zmax - self.zmin,
        )

    @property
    def centre(self) -> tuple[float, float, float]:
        return (
            (self.xmin + self.xmax) / 2.0,
            (self.ymin + self.ymax) / 2.0,
            (self.zmin + self.zmax) / 2.0,
        )

    @property
    def minimum(self) -> tuple[float, float, float]:
        return (self.xmin, self.ymin, self.zmin)

    @property
    def maximum(self) -> tuple[float, float, float]:
        return (self.xmax, self.ymax, self.zmax)

    @property
    def diagonal(self) -> float:
        return math.sqrt(sum(length * length for length in self.lengths))

    @property
    def volume(self) -> float:
        """The box's volume in mm^3.

        Closed-form by construction, which is the point: an overset region's
        overlap and a custom enclosure's clearance are both answered in this
        arithmetic, and a caller that had to build a solid to learn a box's
        volume could not check its own sizing.
        """
        length, width, height = self.lengths
        return length * width * height

    @property
    def is_degenerate(self) -> bool:
        """True when the model is flat in some direction.

        Not an error: a baffle or a wing surface is legitimately zero-thickness,
        and §11 expects those. It matters because a *cylinder* or *sphere* sized
        from a degenerate box can still be valid, while a box enclosure with
        zero clearance on the flat axis cannot -- see `box_enclosure`.
        """
        return any(length <= 0.0 for length in self.lengths)

    @classmethod
    def of(cls, boundbox) -> "Bounds":
        """Adapt FoamCAD's BoundBox without importing FoamCAD.

        Duck-typed on purpose: this module stays pure, and the only thing it
        needs from a BoundBox is six numbers.
        """
        return cls(
            xmin=float(boundbox.XMin),
            ymin=float(boundbox.YMin),
            zmin=float(boundbox.ZMin),
            xmax=float(boundbox.XMax),
            ymax=float(boundbox.YMax),
            zmax=float(boundbox.ZMax),
        )

    def to_dict(self) -> dict:
        return {
            "min": list(self.minimum),
            "max": list(self.maximum),
            "lengths": list(self.lengths),
        }


@dataclass(frozen=True)
class Margins:
    """Clearance around the model, in millimetres.

    Named for the flow, not for the axes, because that is how an analyst thinks
    and how §20.3's corpus case is written: `upstream: 2000mm, downstream:
    6000mm, side: 1500mm, top: 1500mm`. Which axis each one lands on depends on
    the flow direction, which is what `box_enclosure` resolves.

    `downstream` is usually the large one -- a wake needs room to develop, and
    an outlet placed in a recirculating wake is a boundary condition applied to
    a lie. Nothing here enforces that: it is the analyst's call, and §2.4 does
    not make FoamCAD the judge of a physics decision.
    """

    upstream: float = 0.0
    downstream: float = 0.0
    side: float = 0.0
    top: float = 0.0
    bottom: float = 0.0

    def __post_init__(self) -> None:
        for name in ("upstream", "downstream", "side", "top", "bottom"):
            value = getattr(self, name)
            if value < 0.0:
                raise DomainError(
                    f"{name} margin is negative ({value} mm). A negative "
                    f"clearance would put the domain boundary inside the "
                    f"model, which is not a domain."
                )

    @classmethod
    def uniform(cls, clearance: float) -> "Margins":
        return cls(
            upstream=clearance,
            downstream=clearance,
            side=clearance,
            top=clearance,
            bottom=clearance,
        )

    def to_dict(self) -> dict:
        return {
            "upstream": self.upstream,
            "downstream": self.downstream,
            "side": self.side,
            "top": self.top,
            "bottom": self.bottom,
        }


def _resolve_axes(flow_axis: str, up_axis: str) -> tuple[int, float, int, float, int]:
    """(flow index, flow sign, up index, up sign, side index)."""
    flow_index, flow_sign = parse_axis(flow_axis)
    up_index, up_sign = parse_axis(up_axis)
    if flow_index == up_index:
        raise DomainError(
            f"flow ({flow_axis}) and up ({up_axis}) are the same axis. They "
            f"must be perpendicular, or 'top' and 'downstream' would name the "
            f"same face."
        )
    side_index = ({0, 1, 2} - {flow_index, up_index}).pop()
    return flow_index, flow_sign, up_index, up_sign, side_index


def box_enclosure(
    bounds: Bounds,
    margins: Margins,
    *,
    flow_axis: str = "+x",
    up_axis: str = "+z",
) -> Bounds:
    """CFD.ENCLOSURE.BOX: the far-field box around a model (§11).

    The margins are named for the flow, so this is where they become axes.
    `flow_axis` is the direction the fluid *travels*: with "+x", upstream is the
    -X face (where fluid enters) and downstream is +X (where the wake leaves).
    Getting that backwards puts the short clearance behind the body, which is
    exactly the mistake that produces a confidently wrong drag number -- so it
    is resolved here, once, rather than at each call site.

    A degenerate model (a baffle, a wing surface) is allowed, but only if the
    flat axis gets clearance: otherwise the enclosure is flat too, and a
    zero-thickness "solid" is not a domain.
    """
    flow_index, flow_sign, up_index, up_sign, side_index = _resolve_axes(
        flow_axis, up_axis
    )

    low = list(bounds.minimum)
    high = list(bounds.maximum)

    # Along the flow: upstream is behind the fluid's travel direction.
    if flow_sign > 0:
        low[flow_index] -= margins.upstream
        high[flow_index] += margins.downstream
    else:
        high[flow_index] += margins.upstream
        low[flow_index] -= margins.downstream

    # Along up: 'top' follows the up direction, whichever way it points.
    if up_sign > 0:
        low[up_index] -= margins.bottom
        high[up_index] += margins.top
    else:
        high[up_index] += margins.bottom
        low[up_index] -= margins.top

    low[side_index] -= margins.side
    high[side_index] += margins.side

    enclosure = Bounds(
        xmin=low[0], ymin=low[1], zmin=low[2],
        xmax=high[0], ymax=high[1], zmax=high[2],
    )

    if enclosure.is_degenerate:
        flat = [
            name
            for name, length in zip("xyz", enclosure.lengths)
            if length <= 0.0
        ]
        raise DomainError(
            f"the enclosure is flat on {', '.join(flat)}: the model has no "
            f"extent there and no clearance was given for it. A zero-thickness "
            f"enclosure is not a fluid domain. Give a margin on that axis."
        )
    return enclosure


#: The six faces of an axis-aligned box, as `padded_box` names them.
PADDING_FACES = ("-x", "+x", "-y", "+y", "-z", "+z")


def padded_box(bounds: Bounds, padding: dict) -> Bounds:
    """CFD.ENCLOSURE.BOX with `padding=` (IB-13): a clearance per box face.

    The flow-named margins give both side faces one clearance. A ground
    vehicle beside a wall, or a half model on a symmetry plane, needs each face
    on its own: `{"-x": 500, "+x": 2000, "-y": 0, ...}`, millimetres, missing
    faces 0. An unknown key is refused rather than ignored -- a mistyped face
    would silently get no clearance.
    """
    unknown = set(padding) - set(PADDING_FACES)
    if unknown:
        raise DomainError(
            f"unknown padding face(s) {sorted(unknown)}; use {list(PADDING_FACES)}"
        )
    low, high = list(bounds.minimum), list(bounds.maximum)
    for face, value in padding.items():
        value = float(value)
        if value < 0.0:
            raise DomainError(
                f"{face} padding is negative ({value} mm); the domain boundary "
                f"would cut into the model"
            )
        index = "xyz".index(face[1])
        if face[0] == "-":
            low[index] -= value
        else:
            high[index] += value
    enclosure = Bounds(
        xmin=low[0], ymin=low[1], zmin=low[2],
        xmax=high[0], ymax=high[1], zmax=high[2],
    )
    if enclosure.is_degenerate:
        raise DomainError(
            "the enclosure is flat: the model has no extent on an axis and no "
            "padding was given for it"
        )
    return enclosure


def flow_faces(flow_axis: str) -> tuple[str, str]:
    """``(upstream face, downstream face)`` of a box for a flow direction.

    With "+x" the fluid enters through -X and the wake leaves through +X.
    """
    index, sign = parse_axis(flow_axis)
    axis = "xyz"[index]
    return ("-" + axis, "+" + axis) if sign > 0 else ("+" + axis, "-" + axis)


def face_padding(padding: dict, default: float = 0.0) -> dict:
    """All six faces' clearance: the given ones, the rest at ``default``.

    The refinement volume's per-side margins (+X/-X/...) start from one
    uniform margin and override it face by face. Unknown faces and negative
    clearances are refused, as in `padded_box`.
    """
    unknown = set(padding) - set(PADDING_FACES)
    if unknown:
        raise DomainError(
            f"unknown margin face(s) {sorted(unknown)}; use {list(PADDING_FACES)}"
        )
    faces = {face: float(padding.get(face, default)) for face in PADDING_FACES}
    for face, value in faces.items():
        if not value >= 0.0:
            raise DomainError(
                f"{face} margin is negative ({value} mm); the box would cut into the model"
            )
    return faces


def extended_padding(padding: dict, flow_axis: str | None = None,
                     upstream: float = 0.0, downstream: float = 0.0) -> dict:
    """Per-face clearance with an extension added along the flow.

    The upstream and downstream (wake) extensions are lengths on top of the
    margin of the face the fluid enters through and the face it leaves by.
    """
    total = face_padding(padding)
    upstream, downstream = float(upstream), float(downstream)
    for name, value in (("upstream", upstream), ("downstream", downstream)):
        if not value >= 0.0:
            raise DomainError(f"{name} extension is negative ({value} mm)")
    if not flow_axis:
        if upstream or downstream:
            raise DomainError(
                "an upstream/downstream extension needs a flow direction to "
                "say which faces it extends"
            )
        return total
    up_face, down_face = flow_faces(flow_axis)
    total[up_face] += upstream
    total[down_face] += downstream
    return total


def snap_axis(vector) -> tuple[str, float]:
    """The signed principal axis nearest a direction, and the angle off it in degrees.

    A refinement box is axis-aligned, so a flow direction taken from a picked
    face normal or edge lands on the nearest axis; the angle says how far
    that is from what was picked.
    """
    components = [float(v) for v in vector]
    length = math.sqrt(sum(v * v for v in components))
    if not length > 1e-12:
        raise DomainError("the flow direction has no length")
    index = max(range(3), key=lambda i: abs(components[i]))
    cosine = min(1.0, abs(components[index]) / length)
    sign = "+" if components[index] > 0 else "-"
    return sign + "xyz"[index], math.degrees(math.acos(cosine))


@dataclass(frozen=True)
class Cylinder:
    """A cylindrical domain, in millimetres."""

    radius: float
    length: float
    #: Centre of the base face, and the direction the axis runs.
    base: tuple[float, float, float]
    axis: tuple[float, float, float]

    def to_dict(self) -> dict:
        return {
            "radius": self.radius,
            "length": self.length,
            "base": list(self.base),
            "axis": list(self.axis),
        }


def cylinder_enclosure(
    bounds: Bounds,
    margins: Margins,
    *,
    flow_axis: str = "+x",
) -> Cylinder:
    """CFD.ENCLOSURE.CYLINDER: a tube around the model, aligned to the flow.

    The radius covers the worst radial reach of the bounding box -- its corner,
    not its half-width. Sizing on half-width would leave the box's corners
    outside the tube, and the obstacle would poke through the far field.

    `top` and `bottom` do not apply: a tube has no top. `side` is the radial
    clearance, and the other radial margins are ignored rather than quietly
    averaged into it.
    """
    flow_index, flow_sign = parse_axis(flow_axis)
    lengths = bounds.lengths
    radial = [length for index, length in enumerate(lengths) if index != flow_index]

    # Half-diagonal of the cross-section: the bounding box's corner distance.
    corner = math.sqrt(sum((half / 2.0) ** 2 for half in radial))
    radius = corner + margins.side
    if radius <= 0.0:
        raise DomainError(
            "the cylinder has no radius: the model is a line along the flow "
            "axis and no side clearance was given."
        )

    along = lengths[flow_index]
    length = along + margins.upstream + margins.downstream
    if length <= 0.0:
        raise DomainError(
            "the cylinder has no length: the model is flat across the flow "
            "axis and no upstream or downstream clearance was given."
        )

    base = list(bounds.centre)
    axis = [0.0, 0.0, 0.0]
    axis[flow_index] = 1.0 if flow_sign > 0 else -1.0

    # The base sits at the upstream face, so the axis runs downstream.
    if flow_sign > 0:
        base[flow_index] = bounds.minimum[flow_index] - margins.upstream
    else:
        base[flow_index] = bounds.maximum[flow_index] + margins.upstream

    return Cylinder(
        radius=radius,
        length=length,
        base=(base[0], base[1], base[2]),
        axis=(axis[0], axis[1], axis[2]),
    )


@dataclass(frozen=True)
class Sphere:
    """A spherical far field, in millimetres."""

    radius: float
    centre: tuple[float, float, float]

    def to_dict(self) -> dict:
        return {"radius": self.radius, "centre": list(self.centre)}


def sphere_enclosure(
    bounds: Bounds,
    *,
    clearance: float = 0.0,
    radius: float | None = None,
) -> Sphere:
    """CFD.ENCLOSURE.SPHERE: an omnidirectional far field.

    A sphere has no upstream, so `Margins` does not apply and is not accepted:
    picking one of its five fields to mean "radius" would be a guess dressed as
    an API. Either give the radius, or give a clearance added to the model's
    circumscribing radius.
    """
    if radius is not None:
        if radius <= 0.0:
            raise DomainError(f"the sphere radius must be positive, got {radius} mm")
        enclosing = float(radius)
        if enclosing < bounds.diagonal / 2.0:
            raise DomainError(
                f"a sphere of radius {radius} mm does not contain the model, "
                f"whose circumscribing radius is {bounds.diagonal / 2.0:.3f} mm. "
                f"The obstacle would protrude through the far field."
            )
    else:
        if clearance < 0.0:
            raise DomainError(f"clearance is negative ({clearance} mm)")
        enclosing = bounds.diagonal / 2.0 + clearance
        if enclosing <= 0.0:
            raise DomainError(
                "the sphere has no radius: the model is a point and no "
                "clearance was given."
            )

    return Sphere(radius=enclosing, centre=bounds.centre)


#: The six walls of an axis-aligned domain, and how each one's clearance from
#: the model is measured. A minimum-side wall is clear by how far the model
#: sits above it; a maximum-side wall by how far it sits below.
_WALLS = (
    ("xmin", 0, False),
    ("xmax", 0, True),
    ("ymin", 1, False),
    ("ymax", 1, True),
    ("zmin", 2, False),
    ("zmax", 2, True),
)


@dataclass(frozen=True)
class CustomEnclosure:
    """A domain whose walls were given rather than derived from margins."""

    bounds: Bounds
    #: Clearance from the model to each of the six walls, in millimetres.
    #: Never negative -- `custom_enclosure` refuses those -- but zero is
    #: allowed and meaningful.
    clearances: dict[str, float]

    @property
    def flush_walls(self) -> tuple[str, ...]:
        """Walls the model touches exactly.

        Legitimate and common: a half-model on a symmetry plane, or a car body
        on the ground plane, is flush by design. It is reported rather than
        refused because refusing it would forbid the two most ordinary external
        cases, and reported rather than ignored because a wall the analyst
        thought was clear is a boundary condition applied to the model itself.
        """
        return tuple(name for name, *_ in _WALLS if self.clearances[name] == 0.0)

    def to_dict(self) -> dict:
        return {
            "bounds": self.bounds.to_dict(),
            "clearances": dict(self.clearances),
            "flush_walls": list(self.flush_walls),
        }


def custom_enclosure(model: Bounds, given: Bounds) -> CustomEnclosure:
    """CFD.ENCLOSURE.CUSTOM: a domain the analyst dimensioned, not FoamCAD.

    The box/cylinder/sphere enclosures derive their walls from clearances, so
    containment is guaranteed by construction and there is nothing to check.
    Here the walls arrive as absolute coordinates -- typed in, or read from a
    shape the analyst supplied -- and containment becomes the whole question.
    An enclosure that does not contain the model is geometry the kernel builds
    without complaint and a mesher meshes without complaint: the obstacle
    simply protrudes through its own far field, and the first sign of it is a
    drag number nobody can explain.

    So the arithmetic here is the check. `given` is the enclosure's axis-aligned
    extent -- for an explicit box that is the box, for a supplied shape it is
    its bounding box, and for a non-box shape bounding-box containment is
    *necessary but not sufficient*. The caller with a kernel owes the exact
    test; this function owes the one that can be run without one.
    """
    if given.is_degenerate:
        flat = [name for name, length in zip("xyz", given.lengths) if length <= 0.0]
        raise DomainError(
            f"the given enclosure is flat on {', '.join(flat)}: its walls "
            f"coincide there. A zero-thickness enclosure is not a fluid domain."
        )

    clearances = {}
    for name, index, is_max in _WALLS:
        if is_max:
            clearances[name] = given.maximum[index] - model.maximum[index]
        else:
            clearances[name] = model.minimum[index] - given.minimum[index]

    protruding = {n: c for n, c in clearances.items() if c < 0.0}
    if protruding:
        detail = ", ".join(
            f"{name} by {-gap:.6g} mm" for name, gap in sorted(protruding.items())
        )
        raise DomainError(
            f"the model protrudes through the given enclosure: {detail}. The "
            f"enclosure spans {list(given.minimum)} to {list(given.maximum)} "
            f"and the model spans {list(model.minimum)} to "
            f"{list(model.maximum)}. An obstacle outside its own far field is "
            f"valid geometry and meaningless physics."
        )

    return CustomEnclosure(bounds=given, clearances=clearances)


def box_overlap(first: Bounds, second: Bounds) -> "Bounds | None":
    """The axis-aligned intersection of two boxes, or None if they are apart.

    Boxes that meet exactly on a face overlap in zero volume, which is not an
    overlap: an overset region tangent to the background shares no cells with
    it. So a touching pair returns None rather than a flat `Bounds`.
    """
    low = [max(a, b) for a, b in zip(first.minimum, second.minimum)]
    high = [min(a, b) for a, b in zip(first.maximum, second.maximum)]
    if any(hi <= lo for lo, hi in zip(low, high)):
        return None
    return Bounds(
        xmin=low[0], ymin=low[1], zmin=low[2],
        xmax=high[0], ymax=high[1], zmax=high[2],
    )


@dataclass(frozen=True)
class Overset:
    """An overset (chimera) component region and how it meets the background."""

    region: Bounds
    background: Bounds
    #: The axis-aligned intersection. Never None: `overset_bounds` refuses a
    #: region whose bounding box misses the background entirely.
    overlap: Bounds

    @property
    def outside_volume(self) -> float:
        """Region volume with no background behind it, in mm^3.

        Zero when the region is contained. Non-zero means part of the component
        grid has no donor to interpolate from -- see `is_contained`.
        """
        return self.region.volume - self.overlap.volume

    @property
    def is_contained(self) -> bool:
        """Does the region sit wholly inside the background's box?

        Bounding-box containment, so on a non-box background this is
        *necessary but not sufficient*: a region inside the background's box
        can still poke out of a cylinder. The caller with a kernel owes the
        exact answer; this is the one that needs no kernel.
        """
        return self.outside_volume <= 0.0

    @property
    def overlap_fraction(self) -> float:
        """How much of the region has background behind it, 0..1."""
        return self.overlap.volume / self.region.volume

    def to_dict(self) -> dict:
        return {
            "region": self.region.to_dict(),
            "background": self.background.to_dict(),
            "overlap": self.overlap.to_dict(),
            "region_volume_mm3": self.region.volume,
            "overlap_volume_mm3": self.overlap.volume,
            "outside_volume_mm3": self.outside_volume,
            "overlap_fraction": self.overlap_fraction,
            "contained": self.is_contained,
        }


def overset_bounds(
    model: Bounds,
    margins: Margins,
    background: Bounds,
    *,
    flow_axis: str = "+x",
    up_axis: str = "+z",
) -> Overset:
    """CFD.OVERSET_REGION: a component region sized around a body (§11, §17.5).

    An overset region **overlaps the background by construction** -- that
    overlap is where the two grids exchange their solution, so it is the point
    of the operation and never a modelling error. That is what makes this
    different from `CFD.ROTATING_REGION`, which carves the fluid into disjoint
    halves: nothing is cut here, and the background is left exactly as it was.

    Two things about that overlap *are* findings, and both are geometry, which
    is what §17.5 puts on FoamCAD's side of the line:

      * **No overlap at all.** A component grid that misses the background has
        no donor cells anywhere and no solution to interpolate. Refused here.
      * **Region outside the background.** Where the region leaves the
        background, its cells have nothing behind them -- an unfilled hole in
        the interpolation. Not refused: a component grid legitimately reaches a
        domain boundary, and §2.4 does not make FoamCAD the judge of that. It
        is measured and reported instead, so the decision is taken by someone.

    Nothing about cell counts, fringe layers, donor search or interpolation
    order appears here or is accepted by the caller. §17.5 gives FoamCAD exact
    region geometry and a stable ID, and gives the mesher and the solver everything
    that decides how the overlap is actually resolved.
    """
    region = box_enclosure(model, margins, flow_axis=flow_axis, up_axis=up_axis)
    overlap = box_overlap(region, background)
    if overlap is None:
        raise DomainError(
            f"the overset region spans {list(region.minimum)} to "
            f"{list(region.maximum)} and the background spans "
            f"{list(background.minimum)} to {list(background.maximum)}: they "
            f"do not overlap. An overset region exists to exchange a solution "
            f"with the background, and one that touches it nowhere has no "
            f"donor cells and nothing to interpolate."
        )
    return Overset(region=region, background=background, overlap=overlap)
