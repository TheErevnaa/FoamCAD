# SPDX-License-Identifier: LGPL-2.1-or-later
"""First-class assembly mates mapped onto native Assembly joints (AS-1, AS-2).

A *mate* is the SolidWorks/Onshape vocabulary (Coincident, Concentric, Tangent,
Symmetric, Width, Distance, Angle...).  FoamCAD keeps no second constraint
model: every mate is created as one or two native ``Assembly::JointObject``
joints and solved by the native MbD solver.  What this module adds is

* **inference** -- from the geometric kind of the two picked references (plane,
  cylinder, sphere, line, circle, point...) the mate the user most likely wants,
  so the card opens on that mate instead of a default "Fixed" joint;
* **mapping** -- the native joint type, value and orientation that realise the
  mate, with limits where the native joint has them (Slider, Hinge, Concentric);
* **verification** -- after the native solve the geometric residual of the mate
  is measured on the solved shapes, so a mate the solver silently dropped is
  refused with an actionable message instead of reported as built.

The classification / inference / mapping half is pure (no FoamCAD import) so it
runs in the plain unit tests; the handler half imports FoamCAD lazily.
"""

from __future__ import annotations

import math
from typing import Any

from ..facade.dispatch import HandlerContext
from ..facade.envelope import OperationArtifact
from . import joint_data
from .assembly_diagnostics import NOT_HELD

TOL = 1.0e-6          # mm
ANGLE_TOL = 1.0e-4    # rad

#: Mate vocabulary shown on the ribbon and in the mate card, in card order.
MATE_TYPES = (
    "Coincident", "Concentric", "Tangent", "Parallel", "Perpendicular", "Distance", "Angle",
    "Symmetric", "Width", "Lock", "Hinge", "Slider", "Ball",
)

#: mate -> native joint type of the (first) joint that realises it.
NATIVE_TYPE = {
    "Coincident": "Distance", "Concentric": "Cylindrical", "Tangent": "Distance",
    "Parallel": "Parallel", "Perpendicular": "Perpendicular", "Distance": "Distance",
    "Angle": "Angle", "Symmetric": "Distance", "Width": "Distance", "Lock": "Fixed",
    "Hinge": "Revolute", "Slider": "Slider", "Ball": "Ball",
}

#: mates whose native joint can carry travel limits, and which limits.
LIMITS = {
    "Concentric": ("length_min", "length_max", "angle_min", "angle_max"),
    "Slider": ("length_min", "length_max"),
    "Hinge": ("angle_min", "angle_max"),
    # BUG-882: a Distance mate with a range is held by a native Parallel joint (faces parallel, free to slide)
    # plus the marker-z translation limit, so the gap may move between the two values (planar faces only).
    "Distance": ("length_min", "length_max"),
    # BUG-882: an Angle mate with a range is held by a native Revolute joint on the hinge axis (reference3 /
    # reference4: the axis on each part) carrying the rotation limit, because only a free rotation can be limited.
    "Angle": ("angle_min", "angle_max"),
}

#: mates that need extra references beyond the first two.
EXTRA_REFERENCES = {"Symmetric": ("reference3",), "Width": ("reference3", "reference4")}

AXIS_KINDS = ("cylinder", "cone", "line", "circle")


# ------------------------------------------------------------------ pure geometry

def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _norm(a):
    return math.sqrt(_dot(a, a))


def _unit(a):
    n = _norm(a)
    return (a[0] / n, a[1] / n, a[2] / n) if n > 0 else (0.0, 0.0, 0.0)


def angle_between(d1, d2, *, directed: bool = False) -> float:
    """Angle in radians between two directions; undirected folds into [0, pi/2]."""
    cos = max(-1.0, min(1.0, _dot(_unit(d1), _unit(d2))))
    theta = math.acos(cos)
    return theta if directed else min(theta, math.pi - theta)


def parallel(d1, d2) -> bool:
    return angle_between(d1, d2) < ANGLE_TOL


def perpendicular(d1, d2) -> bool:
    return abs(angle_between(d1, d2) - math.pi / 2) < ANGLE_TOL


def point_to_plane(point, plane_origin, normal) -> float:
    return _dot(_sub(point, plane_origin), _unit(normal))


def point_to_axis(point, axis_origin, axis_dir) -> float:
    d = _unit(axis_dir)
    return _norm(_cross(_sub(point, axis_origin), d))


def axis_to_axis(k1: dict, k2: dict) -> float:
    """Distance between two (parallel) axes, or the skew distance."""
    d1, d2 = _unit(k1["dir"]), _unit(k2["dir"])
    cross = _cross(d1, d2)
    if _norm(cross) < ANGLE_TOL:
        return point_to_axis(k2["origin"], k1["origin"], d1)
    return abs(_dot(_sub(k2["origin"], k1["origin"]), _unit(cross)))


def describe_kind(kind: str, origin=None, direction=None, radius=None, concave=False) -> dict:
    """A reference descriptor; ``dir`` is the plane normal or the axis direction.

    ``concave`` marks a cylindrical or spherical face whose material is outside it (a bore,
    a socket), which turns a Tangent into an internal contact.
    """
    return {"kind": kind, "origin": tuple(origin) if origin is not None else None,
            "dir": tuple(direction) if direction is not None else None, "radius": radius,
            "concave": bool(concave)}


def axis_pair(k1: dict, k2: dict) -> bool:
    """BUG-4970: two axes the native Distance joint holds parallel at a gap: two edges, straight or circular, or two
    cylindrical faces (pure)."""
    kinds = {k1["kind"], k2["kind"]}
    return kinds <= {"line", "circle"} or kinds == {"cylinder"}


#: Tangent pairs the native Distance joint holds (AssemblyObject::makeMbdJointDistance gives
#: each a surface-distance case); a cone has none there (it falls to the default Planar joint).
TANGENT_PAIRS = ({"plane", "cylinder"}, {"plane", "sphere"}, {"cylinder"},
                 {"cylinder", "sphere"}, {"sphere"})


def tangent_distance(k1: dict, k2: dict) -> float:
    """Native Distance-joint value that makes the two curved faces touch (pure).

    The native joint holds the axis/centre separation at ``distance + r1 + r2`` (external
    contact at 0). Inside a bore or socket the separation must be ``R - r``, so the value is
    ``-2 r`` of the convex (inner) element.
    """
    if "plane" in (k1["kind"], k2["kind"]):
        return 0.0
    c1, c2 = bool(k1.get("concave")), bool(k2.get("concave"))
    if c1 == c2:
        return 0.0
    inner = k2 if c1 else k1
    return -2.0 * float(inner["radius"])


def tangent_apart(d1: dict, d2: dict) -> float:
    """How far apart the axes or centres of two touching curved faces are (pure)."""
    r1, r2 = float(d1["radius"]), float(d2["radius"])
    return abs(r1 - r2) if bool(d1.get("concave")) != bool(d2.get("concave")) else r1 + r2


def tangent_residual(d1: dict, d2: dict) -> float:
    """mm the solved curved-curved pair is from touching (pure); 1e3 if the axes are not parallel."""
    kinds = (d1["kind"], d2["kind"])
    want = tangent_apart(d1, d2)
    if kinds == ("cylinder", "cylinder"):
        if not parallel(d1["dir"], d2["dir"]):
            return 1.0e3
        return abs(axis_to_axis(d1, d2) - want)
    if "cylinder" in kinds:
        cyl, sph = (d1, d2) if kinds[0] == "cylinder" else (d2, d1)
        return abs(point_to_axis(sph["origin"], cyl["origin"], cyl["dir"]) - want)
    return abs(_norm(_sub(d2["origin"], d1["origin"])) - want)


def infer_mate(k1: dict, k2: dict) -> dict:
    """The most likely mate for two reference descriptors (pure).

    Returns ``{mate, reason, supported, alternatives, angle_deg?, distance_mm?}``.
    ``supported`` is False when the native solver has no way to hold that
    geometric relation (the card then opens on ``Distance`` and the reason says
    why), so the default is always something the Create button can honour.
    """
    a, b = k1["kind"], k2["kind"]
    out: dict[str, Any] = {"mate": None, "reason": "", "supported": True, "alternatives": []}

    def done(mate, reason, *alternatives, supported=True, **extra):
        out.update(mate=mate, reason=reason, supported=supported,
                   alternatives=[m for m in alternatives if m != mate], **extra)
        return out

    if "component" in (a, b):
        return done("Lock", "a whole component was picked: lock it where it is "
                    "(pick faces or edges to mate more precisely)", "Distance")
    if a == "plane" and b == "plane":
        theta = math.degrees(angle_between(k1["dir"], k2["dir"]))
        if parallel(k1["dir"], k2["dir"]):
            gap = abs(point_to_plane(k2["origin"], k1["origin"], k1["dir"]))
            return done("Coincident", "two parallel planar faces mate flush (face-to-face or "
                        "aligned, as picked)", "Distance", "Parallel", distance_mm=gap)
        if perpendicular(k1["dir"], k2["dir"]):
            return done("Perpendicular", "two planar faces at right angles", "Angle", "Parallel")
        return done("Angle", "two planar faces at %.2f deg" % theta, "Perpendicular",
                    angle_deg=theta)
    if {a, b} == {"plane", "point"} or (a == "point" and b == "point"):
        return done("Coincident", "a point on a plane or on another point", "Distance")
    if {a, b} == {"plane", "sphere"}:
        return done("Tangent", "a sphere against a planar face touches it at one point",
                    "Distance")
    if {a, b} == {"plane", "cylinder"}:
        cyl = k1 if a == "cylinder" else k2
        pl = k2 if a == "cylinder" else k1
        if perpendicular(cyl["dir"], pl["dir"]):
            return done("Tangent", "a cylinder rests against a planar face along a line",
                        "Distance", "Parallel")
        if parallel(cyl["dir"], pl["dir"]):
            return done("Perpendicular", "a cylinder axis normal to a planar face (a pin on a "
                        "plate)")
        return done("Angle", "a cylinder axis tilted against a planar face", "Distance")
    if a == "sphere" and b == "sphere":
        return done("Concentric", "two spherical faces share their centre", "Ball", "Tangent",
                    "Distance")
    if {a, b} == {"cylinder", "sphere"}:
        return done("Tangent", "a sphere touching a cylindrical face (a ball against a shaft "
                    "or in a bore)", "Distance")
    if a in AXIS_KINDS and b in AXIS_KINDS:
        if a == "line" and b == "line":
            if not parallel(k1["dir"], k2["dir"]):
                if perpendicular(k1["dir"], k2["dir"]):
                    return done("Perpendicular", "two edges at right angles", "Angle")
                return done("Angle", "two edges at %.2f deg" % math.degrees(
                    angle_between(k1["dir"], k2["dir"])), "Perpendicular")
            if axis_to_axis(k1, k2) < TOL:
                return done("Coincident", "two collinear edges", "Parallel", "Distance")
            return done("Parallel", "two parallel edges", "Coincident", "Distance")
        if not parallel(k1["dir"], k2["dir"]):
            if perpendicular(k1["dir"], k2["dir"]):
                return done("Perpendicular", "two axes at right angles", "Angle")
            return done("Angle", "two axes at an angle", "Perpendicular")
        extra = ("Tangent",) if a == b == "cylinder" else ()
        extra += ("Distance",) if axis_pair(k1, k2) else ()
        return done("Concentric", "two cylindrical/circular elements share one axis",
                    *extra, "Parallel", axis_distance_mm=axis_to_axis(k1, k2))
    if {a, b} <= {"plane"} | set(AXIS_KINDS) and "plane" in (a, b):
        axis = k1 if b == "plane" else k2
        plane = k2 if b == "plane" else k1
        if axis["kind"] in ("line", "circle"):
            if parallel(axis["dir"], plane["dir"]):
                return done("Perpendicular" if axis["kind"] == "line" else "Coincident",
                            "an edge normal to a planar face" if axis["kind"] == "line"
                            else "a circular edge in a planar face", "Distance")
            return done("Parallel", "an edge lying along a planar face", "Perpendicular")
    return done("Distance", "no native mate holds %s against %s; use Distance between "
                "two planes, or pick faces" % (a, b), supported=False)


def native_plan(mate: str, k1: dict | None, k2: dict | None) -> dict:
    """Native joint(s) that realise ``mate`` for the two kinds (pure).

    Returns ``{joints: [{type, ...}], note}`` or raises ``ValueError`` with an
    actionable message when the native solver cannot hold that relation.
    """
    if mate not in MATE_TYPES:
        raise ValueError("unknown mate %r; choose one of %s" % (mate, ", ".join(MATE_TYPES)))
    a = k1["kind"] if k1 else None
    b = k2["kind"] if k2 else None
    if mate == "Coincident":
        if (a, b) == ("line", "line"):
            return {"joints": [{"type": "Cylindrical"}],
                    "note": "collinear edges: native Cylindrical (slide and spin about the line)"}
        if {a, b} == {"plane", "point"} or (a == b and a in ("plane", "point")):
            return {"joints": [{"type": "Distance", "distance": 0.0}], "note": ""}
        raise ValueError(
            "Coincident holds plane-to-plane, point-to-plane, point-to-point and edge-to-edge "
            "(collinear); %s against %s has no native solver relation. Use Concentric for "
            "cylinders or circular edges, Tangent for a cylinder or sphere on a face."
            % (a, b))
    if mate == "Concentric":
        if a == b == "sphere":
            return {"joints": [{"type": "Ball"}], "note": "spheres: native Ball joint"}
        if a in AXIS_KINDS and b in AXIS_KINDS:
            return {"joints": [{"type": "Cylindrical"}], "note": ""}
        raise ValueError("Concentric needs two cylindrical/conical faces, circular edges or "
                         "axes (or two spheres); got %s and %s" % (a, b))
    if mate == "Tangent":
        if {a, b} in TANGENT_PAIRS:
            value = tangent_distance(k1, k2)
            note = ""
            if a == b == "cylinder":
                note = "cylinders: axes held parallel at %s" % (
                    "R - r (inside the bore)" if value else "r1 + r2")
            elif value:
                note = "internal contact: inside the concave face"
            return {"joints": [{"type": "Distance", "distance": value}], "note": note}
        if {a, b} == {"plane", "cone"}:
            return {"joints": [{"type": "Distance", "distance": 0.0}, {"type": "Angle", "role": "cone_axis"}],
                    "note": "cone on a plane: apex held in the plane (Distance 0) and the axis tilted to the "
                            "half-angle (Angle), so the cone touches along one generator"}
        if "cone" in (a, b):
            raise ValueError(
                "Tangent on a cone (%s against %s) has no native relation: the native Distance "
                "joint has no cone case and falls back to a plane-on-plane joint, which does not "
                "touch the cone. Use Concentric for a cone in a conical seat, or Angle plus "
                "Distance between planar faces." % (a, b))
        raise ValueError(
            "Tangent holds a cylinder or sphere against a planar face, a cylinder or sphere "
            "against a cylinder, or two spheres; %s against %s has no native relation. Use "
            "Distance between planar faces or Concentric." % (a, b))
    if mate in ("Parallel", "Perpendicular", "Angle"):
        ok = {"plane", "line", "cylinder", "circle", "cone"}
        if a not in ok or b not in ok:
            raise ValueError("%s needs faces or edges, got %s and %s" % (mate, a, b))
        return {"joints": [{"type": mate}], "note": ""}
    if mate == "Distance" and axis_pair(k1, k2):  # BUG-4964, 4970: `hold_axes`
        return {"joints": [{"type": "Distance"}], "note": ""}
    if mate == "Distance":
        if {a, b} == {"plane", "cylinder"} and parallel(k1["dir"], k2["dir"]):
            raise ValueError("Distance to the side of a cylinder needs its axis along the planar face; here it stands "
                             "square to the face. Pick the flat end of the cylinder, or turn the part first")
        if (a, b) in (("plane", "plane"), ("plane", "point"), ("point", "plane"),
                      ("point", "point"), ("sphere", "sphere")) or {a, b} in (
                          {"plane", "cylinder"}, {"plane", "sphere"}):
            return {"joints": [{"type": "Distance"}], "note": ""}
        raise ValueError(
            "Distance holds plane-to-plane, point-to-plane, point-to-point, sphere-to-sphere and "
            "cylinder/sphere-to-plane (surface distance), two cylinders or two edges, straight or circular; "
            "%s against %s has no native relation"
            % (a, b))
    if mate == "Lock":
        return {"joints": [{"type": "Fixed"}], "note": ""}
    if mate in ("Hinge", "Slider", "Ball"):
        return {"joints": [{"type": NATIVE_TYPE[mate]}], "note": ""}
    if mate == "Symmetric":
        if a != "plane" or b != "plane":
            raise ValueError("Symmetric mirrors two planar faces about a symmetry plane "
                             "(reference3); got %s and %s" % (a, b))
        return {"joints": [{"type": "Distance", "role": "sym1"},
                           {"type": "Distance", "role": "sym2"}],
                "note": "two native Distance joints from the symmetry plane"}
    if mate == "Width":
        if a != "plane" or b != "plane":
            raise ValueError("Width centres a tab between two parallel planar faces of a slot; "
                             "pick planar faces")
        return {"joints": [{"type": "Distance", "role": "width1"},
                           {"type": "Distance", "role": "width2"}],
                "note": "two native Distance joints, equal clearance on both sides"}
    raise ValueError("unhandled mate %s" % mate)  # pragma: no cover


def check_limits(mate: str, given: dict) -> None:
    """Refuse limits the native joint of ``mate`` cannot enforce (actionable)."""
    wanted = [k for k, v in given.items() if k.endswith(("_min", "_max")) and v is not None]
    allowed = LIMITS.get(mate, ())
    bad = [k for k in wanted if k not in allowed]
    if bad:
        homes = ", ".join("%s (%s)" % (m, "/".join(v)) for m, v in LIMITS.items())
        raise ValueError(
            "%s cannot carry %s: the native %s joint has no such limit. Limits are available on "
            "%s." % (mate, ", ".join(bad), NATIVE_TYPE.get(mate, mate), homes))


# ------------------------------------------------------------------ native side

def _helpers():
    from .handlers import GeometryError, _doc, _object, _record, _recompute, _require
    return GeometryError, _doc, _object, _record, _recompute, _require


def _AO():
    from . import assembly_operations
    return assembly_operations


def reference_shape(assembly, ref):
    """The picked sub-shape of a native joint reference, in assembly coordinates."""
    import Part
    component, subs = ref[0], ref[1]
    sub = subs[0] if subs else ""
    if not sub or sub.endswith("."):
        # a whole component (or a nested link path with no element)
        return None
    shape = Part.getShape(component, sub, needSubElement=True)
    return shape


def classify_shape(shape) -> dict:
    """Descriptor of a face, edge or vertex shape (world coordinates)."""
    if shape is None:
        return describe_kind("component")
    kind = shape.ShapeType
    if kind == "Vertex":
        p = shape.Point
        return describe_kind("point", (p.x, p.y, p.z))
    if kind == "Edge":
        curve = shape.Curve
        name = type(curve).__name__
        if name == "Circle":
            c, n = curve.Center, curve.Axis
            return describe_kind("circle", (c.x, c.y, c.z), (n.x, n.y, n.z), curve.Radius)
        if name == "Line" or shape.Length > 0 and _is_straight(shape):
            a, b = shape.Vertexes[0].Point, shape.Vertexes[-1].Point
            d = b - a
            if d.Length < TOL:
                d = curve.Direction if hasattr(curve, "Direction") else d
            return describe_kind("line", (a.x, a.y, a.z), (d.x, d.y, d.z))
        return describe_kind("other")
    if kind == "Face":
        surface = shape.Surface
        name = type(surface).__name__
        if name == "Plane":
            u, v = surface.parameter(shape.CenterOfMass)
            n = shape.normalAt(u, v)
            c = shape.CenterOfMass
            return describe_kind("plane", (c.x, c.y, c.z), (n.x, n.y, n.z))
        if name in ("Cylinder", "Cone"):
            c, ax = surface.Center, surface.Axis
            made = describe_kind(name.lower(), (c.x, c.y, c.z), (ax.x, ax.y, ax.z),
                                 getattr(surface, "Radius", None), _concave(shape, c, ax))
            if name == "Cone":  # BUG-881: the cone's apex is where a whole-face connector sits
                apex = surface.Apex
                made["apex"] = (apex.x, apex.y, apex.z)
                made["half_angle"] = abs(float(surface.SemiAngle))
            return made
        if name == "Sphere":
            c = surface.Center
            return describe_kind("sphere", (c.x, c.y, c.z), None, surface.Radius,
                                 _concave(shape, c, None))
    return describe_kind("other")


def _concave(face, centre, axis) -> bool:
    """True when the face's outward normal points at its axis/centre (a bore or a socket)."""
    try:
        u0, u1, v0, v1 = face.ParameterRange
        um, vm = (u0 + u1) / 2.0, (v0 + v1) / 2.0
        point, normal = face.valueAt(um, vm), face.normalAt(um, vm)
        radial = point - centre
        if axis is not None:
            radial = radial - axis * radial.dot(axis)
        return normal.dot(radial) < 0
    except Exception:  # noqa: BLE001 - a degenerate face is treated as convex
        return False


def _is_straight(edge) -> bool:
    try:
        return edge.Curve.TypeId == "Part::GeomLine"
    except Exception:  # noqa: BLE001
        return False


def descriptor(assembly, ref) -> dict:
    return classify_shape(reference_shape(assembly, ref))


def _world_to_assembly(assembly, ref):
    return None  # shapes from Part.getShape already include link placements


def _solve(assembly) -> int:
    """The native solver code; 0 as well when a joint does not hold (-7), because the callers measure that themselves."""
    solver = getattr(assembly, "solve", None)
    code = int(solver(False)) if callable(solver) else 0
    return 0 if code == NOT_HELD else code


def _signed_gap(d1: dict, d2: dict) -> float:
    """Current signed separation along the first reference's normal (plane/point)."""
    if d1["kind"] == "plane":
        return point_to_plane(d2["origin"], d1["origin"], d1["dir"])
    if d2["kind"] == "plane":
        return point_to_plane(d1["origin"], d2["origin"], d2["dir"])
    if axis_pair(d1, d2):  # BUG-4964: between the edges, not between their start points
        return axis_to_axis(d1, d2)
    return _norm(_sub(d2["origin"], d1["origin"]))


def surface_offset(d1: dict, d2: dict) -> float:
    """BUG-4965, 4970: how much farther than its value a Distance mate holds the axes or centres: the radius of each
    cylinder and sphere, and of a circular edge against another edge, because the native joint holds the gap between
    them (pure)."""
    round_kinds = ("cylinder", "sphere", "circle") if axis_pair(d1, d2) else ("cylinder", "sphere")
    return sum(float(d["radius"]) for d in (d1, d2) if d["kind"] in round_kinds)


def beside_plane(d1: dict, d2: dict) -> bool:
    """A planar face with a point, cylinder or sphere, which can stand on either side of it (pure)."""
    return "plane" in (d1["kind"], d2["kind"]) and bool({d1["kind"], d2["kind"]} & {"point", "cylinder", "sphere"})


def measured(d1: dict, d2: dict) -> dict:
    """The distance (mm) and the angle (deg) the two references stand at: what a Distance or Angle mate made
    without a value holds (pure)."""
    out = {}
    if d1.get("origin") is not None and d2.get("origin") is not None:
        out["distance_mm"] = abs(_signed_gap(d1, d2)) - surface_offset(d1, d2)
    if d1.get("dir") is not None and d2.get("dir") is not None:
        out["angle_deg"] = math.degrees(angle_between(d1["dir"], d2["dir"], directed=True))
    return out


def cone_plane_residual(d1: dict, d2: dict) -> float:
    """How far (mm; the axis tilt is scaled by 100 mm per unit cosine) a cone is from resting on a plane (pure)."""
    plane, cone = (d1, d2) if d1["kind"] == "plane" else (d2, d1)
    apex = point_to_plane(cone["apex"], plane["origin"], plane["dir"])
    tilt = abs(_dot(_unit(cone["dir"]), _unit(plane["dir"])))
    return abs(apex) + 100.0 * abs(tilt - math.sin(cone["half_angle"]))


def cone_plane_angles(d1: dict, d2: dict) -> tuple:
    """(current axis-to-normal angle, the two angles that make the cone tangent) in degrees, in reference order."""
    cone, plane = (d1, d2) if d1["kind"] == "cone" else (d2, d1)
    half = math.degrees(cone["half_angle"])
    here = math.degrees(angle_between(d1["dir"], d2["dir"], directed=True))
    return here, (90.0 - half, 90.0 + half)


def is_range_distance(mate: str, given: dict) -> bool:
    """A Distance mate carrying length_min / length_max: held as a range, not at one value."""
    return mate == "Distance" and any(given.get(k) is not None for k in ("length_min", "length_max"))


def is_range_angle(mate: str, given: dict) -> bool:
    """An Angle mate carrying angle_min / angle_max: a hinge limited to a range of angles."""
    return mate == "Angle" and any(given.get(k) is not None for k in ("angle_min", "angle_max"))


def angle_range_residual(here_deg: float, low=None, high=None) -> float:
    """How far (degrees) ``here_deg`` is outside [low, high] (0 inside; pure)."""
    over = 0.0
    if low is not None and here_deg < low:
        over = low - here_deg
    if high is not None and here_deg > high:
        over = max(over, here_deg - high)
    return over


def range_residual(d1: dict, d2: dict, low=None, high=None) -> float:
    """How far (mm) the gap between two parallel planes is outside [low, high] (0 inside; pure)."""
    if d1["kind"] != "plane" or d2["kind"] != "plane" or not parallel(d1["dir"], d2["dir"]):
        return 1.0e3
    gap = point_to_plane(d2["origin"], d1["origin"], d1["dir"])
    over = 0.0
    if low is not None and gap < low:
        over = low - gap
    if high is not None and gap > high:
        over = max(over, gap - high)
    return over


def residual(mate: str, d1: dict, d2: dict, *, distance=None, angle_deg=None) -> float:
    """How far (mm, or deg for Angle) the solved geometry is from the mate (pure)."""
    if mate in ("Coincident", "Distance", "Tangent"):
        want = (distance or 0.0) if mate != "Tangent" else 0.0
        kinds = {d1["kind"], d2["kind"]}
        if mate == "Distance" and axis_pair(d1, d2):
            return abs(axis_to_axis(d1, d2) - surface_offset(d1, d2) - want) if parallel(d1["dir"], d2["dir"]) else 1.0e3
        if mate == "Tangent" and "plane" not in kinds and kinds <= {"cylinder", "sphere"}:
            return tangent_residual(d1, d2)
        if mate == "Tangent" and kinds == {"plane", "cone"}:
            return cone_plane_residual(d1, d2)
        if mate == "Tangent" and ("cylinder" in kinds or "sphere" in kinds):
            plane = d1 if d1["kind"] == "plane" else d2
            shape = d2 if plane is d1 else d1
            dist = abs(point_to_plane(shape["origin"], plane["origin"], plane["dir"]))
            if shape["kind"] == "cylinder" and not perpendicular(shape["dir"], plane["dir"]):
                return dist  # axis not parallel to the plane: not a line contact
            return abs(dist - shape["radius"])
        if d1["kind"] == "plane" and d2["kind"] == "plane":
            if not parallel(d1["dir"], d2["dir"]):
                return 1.0e3
            return abs(abs(point_to_plane(d2["origin"], d1["origin"], d1["dir"])) - abs(want))
        if beside_plane(d1, d2) or kinds == {"sphere"}:
            if "cylinder" in kinds and not perpendicular(d1["dir"], d2["dir"]):
                return 1.0e3  # the axis is not parallel to the plane
            return abs(abs(_signed_gap(d1, d2)) - abs(want + surface_offset(d1, d2)))
        if d1["kind"] == "line" and d2["kind"] == "line":
            return axis_to_axis(d1, d2) if parallel(d1["dir"], d2["dir"]) else 1.0e3
        return abs(_norm(_sub(d2["origin"], d1["origin"])) - abs(want))
    if mate == "Concentric":
        if d1["kind"] == "sphere":
            return _norm(_sub(d2["origin"], d1["origin"]))
        return axis_to_axis(d1, d2) if parallel(d1["dir"], d2["dir"]) else 1.0e3
    if mate == "Parallel":
        return math.degrees(angle_between(d1["dir"], d2["dir"]))
    if mate == "Perpendicular":
        return abs(math.degrees(angle_between(d1["dir"], d2["dir"])) - 90.0)
    if mate == "Angle":
        return abs(math.degrees(angle_between(d1["dir"], d2["dir"], directed=True)) -
                   (angle_deg or 0.0))
    return 0.0


def _qmm(value) -> float:
    from .units import to_mm
    return to_mm(value)


def _qdeg(value) -> float:
    from .units import to_deg
    return to_deg(value)


def native_angle(angle_deg: float, z1, n1, z2, n2) -> float:
    """The native Angle joint value that puts the two references' directions at ``angle_deg`` (pure).

    The native joint holds the angle between its two connector Z axes; a connector Z can point against its
    face normal (the second connector of two facing planes does), and then the normals end up at 180 - angle
    (BUG-2801: 30 deg gave 150, residual 120)."""
    same = (_dot(z1, n1) >= 0.0) == (_dot(z2, n2) >= 0.0)
    return angle_deg if same else 180.0 - angle_deg


def _connector_axis(joint, index):
    """World Z axis of the joint's connector ``index`` (1 or 2), as a 3-tuple."""
    import FoamApp
    _JointObject, UtilsAssembly = _AO()._native_joint_modules()
    plc = UtilsAssembly.getJcsGlobalPlc(getattr(joint, f"Placement{index}"), getattr(joint, f"Reference{index}"))
    z = plc.Rotation.multVec(FoamApp.Vector(0, 0, 1))
    return (z.x, z.y, z.z)


def _new_joint(ctx, assembly, joint_type, ref1, ref2, name, *, keep_position=False, connect=None):
    """One native joint, built exactly as CAD.ASSEMBLY.JOINT.CREATE builds it. ``connect(joint, ref1, ref2)``
    sets its references in place of the native way."""
    from . import assembly_joint_repair as joint_repair
    AO = _AO()
    JointObject, _utils = AO._native_joint_modules()
    AO._same_component(ref1, ref2)
    AO._ground_sub_assembly_base(ctx, assembly, joint_type, ref1, ref2)
    AO.forget_undo(assembly)
    group = AO._joint_group(assembly)
    joint = group.newObject("App::FeaturePython", name)
    JointObject.Joint(joint, JointObject.JointTypes.index(joint_type))
    joint.Label = name
    AO._attach_native_view(joint, "ViewProviderJoint")
    if connect is not None:
        connect(joint, ref1, ref2)
        ref1, ref2 = joint.Reference1, joint.Reference2
    elif keep_position:
        AO._connect_in_place(joint, ref1, ref2)
    else:
        joint.Proxy.setJointConnectors(joint, [ref1, ref2])
    joint_repair.store_identity(joint, 1, ref1)
    joint_repair.store_identity(joint, 2, ref2)
    return joint


def _set_limits(joint, mate, params) -> list[str]:
    from ..facade.envelope import Quantity  # noqa: F401
    applied = []
    for key, prop, conv in (("length_min", "LengthMin", _qmm), ("length_max", "LengthMax", _qmm),
                            ("angle_min", "AngleMin", _qdeg), ("angle_max", "AngleMax", _qdeg)):
        if key not in params:
            continue
        value = params[key]
        if value is None:
            setattr(joint, "Enable" + prop, False)
            continue
        setattr(joint, prop, conv(value))
        setattr(joint, "Enable" + prop, True)
        applied.append(key)
    return applied


def _refs(ctx, assembly, keys):
    AO = _AO()
    out = []
    for key in keys:
        raw = ctx.command.params.get(key)
        if raw is None:
            raise _helpers()[0](f"{ctx.command.command_id}: {key} is required")
        out.append(AO._joint_reference(ctx, raw, assembly))
    return out


def infer(ctx: HandlerContext) -> None:
    """CAD.ASSEMBLY.MATE.INFER: the mate two picked references suggest (read-only)."""
    GeometryError = _helpers()[0]
    AO = _AO()
    assembly = AO._assembly(ctx)
    ref1, ref2 = _refs(ctx, assembly, ("reference1", "reference2"))
    d1, d2 = descriptor(assembly, ref1), descriptor(assembly, ref2)
    result = infer_mate(d1, d2)
    result.update(measured(d1, d2))  # BUG-4959: whatever mate is inferred, Distance and Angle can start from here
    result["reference_kinds"] = [d1["kind"], d2["kind"]]
    result["native_type"] = NATIVE_TYPE.get(result["mate"] or "", "Distance")
    ctx.artifacts.append(OperationArtifact(kind="assembly_operation",
                                           payload={"operation": "mate.infer", **result}))
    del GeometryError


def wrong_side(mate: str, d1: dict, d2: dict, flip=False) -> str:
    """BUG-4225: why a solved Coincident (two planar faces) or Tangent (a cylinder or sphere on a planar face) sits
    on the wrong side, or "" (pure). Coincident seats the faces flush, outward normals opposite, so the parts touch
    from outside; Flip asks for them aligned. Tangent puts a convex cylinder or sphere on the outward side of the
    face (outside the part), Flip on the other side. The residual alone accepts both, and the solver can settle on
    the one inside the other part."""
    if mate == "Coincident" and d1["kind"] == d2["kind"] == "plane" and parallel(d1["dir"], d2["dir"]):
        aligned = _dot(_unit(d1["dir"]), _unit(d2["dir"])) > 0.0
        if aligned != bool(flip):
            return ("the faces ended up facing the same way, so one part sits inside the other" if aligned else
                    "the faces ended up facing each other, but Flip asks for them aligned")
        return ""
    if mate == "Tangent" and {d1["kind"], d2["kind"]} & {"cylinder", "sphere"} and "plane" in (d1["kind"], d2["kind"]):
        plane = d1 if d1["kind"] == "plane" else d2
        shape = d2 if plane is d1 else d1
        if shape.get("concave"):
            return ""
        outside = point_to_plane(shape["origin"], plane["origin"], plane["dir"]) > 0.0
        if outside == bool(flip):
            return ("the %s ended up inside the part of the planar face" % shape["kind"] if not outside else
                    "the %s ended up outside the face, but Flip asks for the other side" % shape["kind"])
    return ""


def flipped_inside(mate: str, d1: dict, d2: dict, flip=False) -> str:
    """BUG-4252: the hint for a Flip Tangent whose convex cylinder or sphere now sits on the inner side of the planar
    face, overlapping that part, or "" (pure)."""
    if not flip or mate != "Tangent" or "plane" not in (d1["kind"], d2["kind"]):
        return ""
    plane = d1 if d1["kind"] == "plane" else d2
    shape = d2 if plane is d1 else d1
    if shape["kind"] not in ("cylinder", "sphere") or shape.get("concave"):
        return ""
    if point_to_plane(shape["origin"], plane["origin"], plane["dir"]) >= 0.0:
        return ""
    return ("Flip seated the %s on the inner side of the planar face, so it overlaps that part; clear Flip to seat "
            "it on the outside" % shape["kind"])


#: BUG-4226: mates that hold only the orientation; their Flip turns the part where it is.
ORIENTATION_ONLY = ("Parallel", "Perpendicular", "Angle")


def kept_point_shift(before, after) -> tuple:
    """The translation that takes the moved connector origin *after* back to *before* (pure)."""
    return tuple(b - a for a, b in zip(after, before))


def _connector(joint, index):
    """The world place of the joint's connector ``index``."""
    _JointObject, UtilsAssembly = _AO()._native_joint_modules()
    return UtilsAssembly.getJcsGlobalPlc(getattr(joint, f"Placement{index}"), getattr(joint, f"Reference{index}"))


def _free_shift(joint, shift, normal) -> tuple:
    """The part of ``shift`` along the directions the joint leaves free (pure): all of it for one that holds the
    orientation or two axes, along the faces for two planar ones, along the axis for a Cylindrical one, else none."""
    kind = joint_data.shown_type(joint)
    along = tuple(_dot(shift, normal) * c for c in normal)
    if kind in ORIENTATION_ONLY or kind == "Distance" and joint.JointType != kind:
        return shift
    if kind == "Distance":
        found = [descriptor(None, getattr(joint, name)) for name in ("Reference1", "Reference2")]
        return _sub(shift, along) if found[0]["kind"] == found[1]["kind"] == "plane" else shift if axis_pair(*found) else (0.0,) * 3
    return along if kind == "Cylindrical" else (0.0,) * 3


def _turned(assembly, member, origin, direction):
    """The member's place after half a turn about the world axis through ``origin`` along ``direction``."""
    import FoamApp  # noqa: PLC0415
    centre = FoamApp.Vector(*origin)
    half = FoamApp.Placement(FoamApp.Vector(), FoamApp.Rotation(FoamApp.Vector(*_unit(direction)), 180), centre)
    world = _world(assembly)
    return world.inverse().multiply(half).multiply(world).multiply(member.Placement)


def _flip_in_place(joint) -> None:
    """BUG-4226: the native flip (``matchJCS``) turns the free part AND moves its connector onto the other one;
    an orientation-only mate (Parallel...) then also moved the part across the assembly. The part keeps its place along
    every direction the mate leaves free (PLAN-038 F-6-33): it turns about its own connector."""
    import FoamApp  # noqa: PLC0415

    assembly = joint.Proxy.getAssembly(joint)
    members = [m for m in getattr(assembly, "Group", ()) if hasattr(m, "Placement")]
    before = {m.Name: FoamApp.Placement(m.Placement) for m in members}
    stood = [_connector(joint, index) for index in (1, 2)]
    joint.Proxy.flipOnePart(joint)
    moved = [m for m in members if not m.Placement.isSame(before[m.Name], 1e-9)]
    index = next((n for n in (2, 1) if getattr(joint, f"Reference{n}")[0] in moved), 0)
    if not index:
        return
    axis, across = (tuple(stood[index - 1].Rotation.multVec(FoamApp.Vector(*v))) for v in ((0, 0, 1), (1, 0, 0)))
    if parallel(axis, tuple(stood[2 - index].Rotation.multVec(FoamApp.Vector(0, 0, 1)))) \
            and joint_data.shown_type(joint) in ("Distance", "Cylindrical", *ORIENTATION_ONLY):
        for member in moved:  # the free part and the parts downstream of it; not turned about the normal as well
            member.Placement = before[member.Name]
            member.Placement = _turned(assembly, member, tuple(stood[index - 1].Base), across)
        home = tuple(stood[2 - index].Base)
        back = kept_point_shift(home, tuple(stood[index - 1].Base))
        shift = _sub(_free_shift(joint, back, axis), back)
    else:
        back = kept_point_shift(tuple(stood[index - 1].Base), tuple(_connector(joint, index).Base))
        shift = _free_shift(joint, back, axis)
    local = _world(assembly).Rotation.inverted().multVec(FoamApp.Vector(*shift))
    for member in moved:
        member.Placement = FoamApp.Placement(member.Placement.Base + local, member.Placement.Rotation)


def _flip_about_free_axis(joint) -> None:
    """PLAN-038 F-6-32: Flip of a part another relation holds already: half a turn about the one direction those relations
    leave it to turn about, when that is square to this mate. Nothing moves when there is none."""
    import FoamApp  # noqa: PLC0415
    from .assembly_joint_repair import joints_referencing  # noqa: PLC0415

    assembly = joint.Proxy.getAssembly(joint)
    members = list(getattr(assembly, "Group", ()))
    for index, part in ((2, joint.Reference2[0]), (1, joint.Reference1[0])):
        holding = [j for _owner, j in joints_referencing(assembly.Document, part)
                   if j is not joint and not getattr(j, "Suppressed", False)]
        if part not in members or any(hasattr(j, "ObjectToGround") for j in holding):
            continue
        hung = [getattr(found, "obj", found) for found in assembly.getDownstreamParts(part, joint)]
        axes = []
        for other in holding:
            ends = (other.Reference1, other.Reference2)
            if not all(ends) or any(end[0] in hung for end in ends):
                continue
            plc = _connector(other, 1)
            kind = str(other.JointType)
            axes.append((kind, tuple(plc.Base), tuple(plc.Rotation.multVec(FoamApp.Vector(0, 0, 1)))))
        own = _connector(joint, index)
        origin, normal = tuple(own.Base), tuple(own.Rotation.multVec(FoamApp.Vector(0, 0, 1)))
        turning = [a for a in axes if a[0] in ("Revolute", "Cylindrical")]
        if not axes or any(a[0] not in ("Revolute", "Cylindrical", "Distance", "Parallel") for a in axes):
            continue
        _kind, centre, direction = turning[0] if turning else (None, origin, axes[0][2])
        if abs(_dot(direction, normal)) > 1.0e-6 or any(not parallel(direction, a[2]) for a in axes) \
                or any(_norm(_cross(_sub(a[1], centre), direction)) > TOL for a in turning):
            continue
        for member in (part, *(m for m in hung if m in members)):
            member.Placement = _turned(assembly, member, centre, direction)
        return


def flip_part(ctx, joint, ref1, ref2) -> None:
    """Turn one of the joint's two parts over; refused when neither may turn."""
    same_way = joint.Proxy.areJcsSameDir(joint)
    for turn in (_flip_in_place, _flip_about_free_axis):
        turn(joint)
        if joint.Proxy.areJcsSameDir(joint) != same_way:
            return
    raise _helpers()[0](
        f"{ctx.command.command_id}: Flip cannot turn {ref1[0].Label} or {ref2[0].Label}: both are already held by other "
        "relations. Clear Flip, or suppress the relation that holds one of them first")


#: BUG-4307: Flip of a Perpendicular mate is applied after the solve. The native flip points the free part's face
#: against the other's (180 deg); the Perpendicular constraint (normals at 90 deg) has no slope there, so the solver
#: stayed put ("did not hold the Perpendicular mate (residual 90)").
FLIP_AFTER_SOLVE = ("Perpendicular",)


def _turn_mover(assembly, mover, origin, direction, angle) -> None:
    """Turn ``mover`` by ``angle`` degrees about the world axis through ``origin`` along ``direction``."""
    import FoamApp  # noqa: PLC0415

    world = _world(assembly)
    to_local = world.inverse()
    rot_w = FoamApp.Rotation(FoamApp.Vector(*_unit(direction)), angle)
    centre = to_local.multVec(FoamApp.Vector(*origin))
    rot = to_local.Rotation.multiply(rot_w).multiply(world.Rotation)
    turn = FoamApp.Placement(centre, rot).multiply(FoamApp.Placement(-centre, FoamApp.Rotation()))
    mover.Placement = turn.multiply(mover.Placement)


def _flip_perpendicular(ctx, assembly, mate, ref1, ref2, d1, d2, *, distance, angle_deg):
    """BUG-4307: Flip of a solved Perpendicular mate: the free part turns half a turn about the other face's normal,
    through its own face, so its face points the other way and stays at 90 deg (and in place). Returns the
    descriptors and residual after a solve; raises when no part may turn or the solve turned it back."""
    GeometryError = _helpers()[0]
    mover, which = _mover(assembly, ref1, ref2)
    moving, fixed = (d2, d1) if which > 0 else (d1, d2)
    if mover is not None:
        _turn_mover(assembly, mover, moving["origin"], fixed["dir"], 180.0)
        assembly.Document.recompute()
        d1b, d2b, res = _verify_or_raise(ctx, assembly, mate, d1, (ref1, ref2), distance=distance,
                                         angle_deg=angle_deg)
        if _dot(_unit((d2b if which > 0 else d1b)["dir"]), _unit(moving["dir"])) < 0.0:
            return d1b, d2b, res
    raise GeometryError(
        f"CAD.ASSEMBLY.MATE.CREATE: Flip cannot turn {ref1[0].Label} or {ref2[0].Label}: both are already "
        "held by other relations. Clear Flip, or suppress the relation that holds one of them first")


def _sided(mate: str, d1: dict, d2: dict) -> bool:
    """Whether ``wrong_side`` judges this pair: Coincident of two planar faces, Tangent of a convex cylinder or
    sphere on a planar face (pure)."""
    kinds = (d1["kind"], d2["kind"])
    if mate == "Coincident":
        return kinds == ("plane", "plane")
    other = d2 if d1["kind"] == "plane" else d1
    return mate == "Tangent" and "plane" in kinds and other["kind"] in ("cylinder", "sphere") \
        and not other.get("concave")


def _mover(assembly, ref1, ref2):
    """(the component the solver may move, +1 for the second reference / -1 for the first), or (None, 0)."""
    grounded = {getattr(j, "ObjectToGround", None) for j in assembly.Document.Objects
                if "ObjectToGround" in j.PropertiesList}
    members = list(getattr(assembly, "Group", ()))
    if ref2[0] not in grounded and ref2[0] in members:
        return ref2[0], 1
    if ref1[0] not in grounded and ref1[0] in members:
        return ref1[0], -1
    return None, 0


def _world(assembly):
    try:
        return assembly.getGlobalPlacement()
    except Exception:  # noqa: BLE001 - an assembly with no global placement uses its own
        return assembly.Placement


def _preseat(assembly, ref1, ref2, d1, d2, mate, flip=False):
    """BUG-4225: start the solver on the side the mate asks for (``wrong_side``): turn the moving part half a turn
    about its face so two planar faces meet flush (aligned with Flip), or move a cylinder or sphere to the outward
    side of the planar face. Returns the references' descriptors after the move."""
    planes = mate == "Coincident" and d1["kind"] == d2["kind"] == "plane"
    if not (wrong_side(mate, d1, d2, flip) or planes and not parallel(d1["dir"], d2["dir"])):
        return d1, d2
    mover, which = _mover(assembly, ref1, ref2)
    if mover is None:
        return d1, d2
    import FoamApp  # noqa: PLC0415

    world = _world(assembly)
    to_local = world.inverse()
    moving, fixed = (d2, d1) if which > 0 else (d1, d2)
    if mate == "Coincident":
        want = tuple(c if flip else -c for c in _unit(fixed["dir"]))
        rot_w = FoamApp.Rotation(FoamApp.Vector(*_unit(moving["dir"])), FoamApp.Vector(*want))
        centre = to_local.multVec(FoamApp.Vector(*moving["origin"]))
        rot = to_local.Rotation.multiply(rot_w).multiply(world.Rotation)
        turn = FoamApp.Placement(centre, rot).multiply(FoamApp.Placement(-centre, FoamApp.Rotation()))
        mover.Placement = turn.multiply(mover.Placement)
    elif mate == "Tangent":
        plane = d1 if d1["kind"] == "plane" else d2
        shape = d2 if plane is d1 else d1
        n = _unit(plane["dir"])
        signed = point_to_plane(shape["origin"], plane["origin"], n)
        radius = float(shape.get("radius") or 0.0)
        target = -radius if flip else radius
        step = (target - signed) * (1.0 if shape is moving else -1.0)
        shift = world.Rotation.inverted().multVec(FoamApp.Vector(*(step * c for c in n)))
        mover.Placement = FoamApp.Placement(mover.Placement.Base + shift, mover.Placement.Rotation)
    else:
        return d1, d2
    assembly.Document.recompute()
    return descriptor(assembly, ref1), descriptor(assembly, ref2)


def turn_about(axis_origin, axis_dir, point, target):
    """BUG-4253: the angle in degrees (right-handed about ``axis_dir``) that turns ``point`` onto ``target`` about the
    axis, or None when the two are not at the same distance from it (pure)."""
    u = _unit(axis_dir)

    def radial(p):
        v = _sub(p, axis_origin)
        along = _dot(v, u)
        return (v[0] - along * u[0], v[1] - along * u[1], v[2] - along * u[2])

    a, b = radial(point), radial(target)
    ra, rb = _norm(a), _norm(b)
    if ra < 1.0e-6 or abs(ra - rb) > 1.0e-3 * max(1.0, ra):
        return None
    return math.degrees(math.atan2(_dot(u, _cross(a, b)), _dot(a, b)))


def _held_axes(assembly, mover):
    """(origin, direction) of each cylindrical relation (Concentric, Cylindrical, Revolute) already holding ``mover``."""
    from .assembly_joint_repair import joints_referencing  # noqa: PLC0415

    for _owner, joint in joints_referencing(assembly.Document, mover):
        if getattr(joint, "Suppressed", False) or str(getattr(joint, "JointType", "")) not in ("Cylindrical", "Revolute"):
            continue
        for name in ("Reference1", "Reference2"):
            ref = getattr(joint, name, None)
            if not ref or ref[0] is not mover:
                continue
            try:
                held = descriptor(assembly, ref)
            except Exception:  # noqa: BLE001 - an unreadable reference holds nothing we can use
                continue
            if held["kind"] in ("cylinder", "circle"):
                yield held["origin"], held["dir"]


def _turn_onto_held_axis(assembly, ref1, ref2, d1, d2):
    """BUG-4253: a second Concentric (a bolt hole after the bore) locks the turn the first one leaves free. Two
    native Cylindrical joints on parallel axes are redundant, and from a start where the holes are apart the native
    solver diverged ("residual 1000" / "native solve returned -1") in every order. When the moving part already
    turns about a parallel axis and both holes sit at the same distance from it, the part is turned about that axis
    until the holes line up, so the solver starts at the answer. Returns the descriptors after the turn."""
    if not (d1["kind"] in ("cylinder", "circle") and d2["kind"] in ("cylinder", "circle")
            and parallel(d1["dir"], d2["dir"])):
        return d1, d2
    mover, which = _mover(assembly, ref1, ref2)
    if mover is None:
        return d1, d2
    moving, fixed = (d2, d1) if which > 0 else (d1, d2)
    for origin, direction in _held_axes(assembly, mover):
        off_axis = _norm(_cross(_sub(moving["origin"], origin), _unit(direction)))
        if not parallel(direction, moving["dir"]) or off_axis < 1.0e-6:
            continue  # not parallel, or the hole is the held axis itself (nothing to turn)
        angle = turn_about(origin, direction, moving["origin"], fixed["origin"])
        if angle is None or abs(angle) < 1.0e-9:
            return d1, d2
        import FoamApp  # noqa: PLC0415

        world = _world(assembly)
        to_local = world.inverse()
        rot_w = FoamApp.Rotation(FoamApp.Vector(*_unit(direction)), angle)
        centre = to_local.multVec(FoamApp.Vector(*origin))
        rot = to_local.Rotation.multiply(rot_w).multiply(world.Rotation)
        turn = FoamApp.Placement(centre, rot).multiply(FoamApp.Placement(-centre, FoamApp.Rotation()))
        mover.Placement = turn.multiply(mover.Placement)
        assembly.Document.recompute()
        return descriptor(assembly, ref1), descriptor(assembly, ref2)
    return d1, d2


def _flip_plane_connector(joint, d1, d2, ref1, ref2) -> bool:
    """BUG-4252: turn the planar face's connector of a Tangent joint over (its Offset, half a turn about X), so the
    native solver seats the cylinder or sphere on the other side of the face. False when the joint holds no plane
    reference it can turn (a detached connector, an older joint without Offsets)."""
    import FoamApp  # noqa: PLC0415

    plane_ref = ref1 if d1["kind"] == "plane" else ref2 if d2["kind"] == "plane" else None
    if plane_ref is None:
        return False
    for index in (1, 2):
        ref = getattr(joint, f"Reference{index}", None)
        if not ref or ref[0] is not plane_ref[0] or f"Offset{index}" not in joint.PropertiesList                 or getattr(joint, f"Detach{index}", False):
            continue
        offset = getattr(joint, f"Offset{index}")
        setattr(joint, f"Offset{index}", offset.multiply(
            FoamApp.Placement(FoamApp.Vector(), FoamApp.Rotation(FoamApp.Vector(1, 0, 0), 180))))
        joint.Proxy.updateJCSPlacements(joint)
        return True
    return False


def _prealign_planes(assembly, ref1, ref2, d1, d2, mate, start_gap: float = 0.0) -> None:
    """Start the solver with two far-apart planes already touching: the free component slides along the first
    plane's normal. From a start hundreds of mm away the native solver can settle on a spurious solution that
    turns the whole assembly, grounded part included, about its origin (the joints' own frames are part-local,
    so moving the component after the joint exists is safe). ``start_gap`` is the clearance to start from: a
    Distance range starts inside its limits, because the solver does not push a start that already breaks one."""
    if mate not in ("Coincident", "Distance") or d1["kind"] != "plane" or d2["kind"] != "plane":
        return
    gap = point_to_plane(d2["origin"], d1["origin"], d1["dir"])
    if abs(gap - math.copysign(start_gap, gap)) < 1.0:
        return
    gap -= math.copysign(start_gap, gap)
    grounded = {getattr(j, "ObjectToGround", None) for j in assembly.Document.Objects
                if "ObjectToGround" in j.PropertiesList}
    link1, link2 = ref1[0], ref2[0]
    members = list(getattr(assembly, "Group", ()))
    if link2 not in grounded and link2 in members:
        mover, sign = link2, -1.0
    elif link1 not in grounded and link1 in members:
        mover, sign = link1, 1.0
    else:
        return
    n = _unit(d1["dir"])
    world = assembly.Placement
    try:
        world = assembly.getGlobalPlacement()
    except Exception:  # noqa: BLE001 - an assembly with no global placement uses its own
        pass
    import FoamApp  # noqa: PLC0415

    shift = world.Rotation.inverted().multVec(FoamApp.Vector(*(sign * gap * c for c in n)))
    mover.Placement = FoamApp.Placement(mover.Placement.Base + shift, mover.Placement.Rotation)
    assembly.Document.recompute()


#: Axes closer than this (the last decimal the cards show) are held as one axis (``hold_axes``).
ONE_AXIS = 1.0e-3  # mm


def connect_axes(joint, ref1, ref2) -> None:
    """Set the references of a Distance between two axes without a solve; ``hold_axes`` follows. The native joint wants
    a straight edge before a circular one and would swap them itself."""
    if (descriptor(None, ref1)["kind"], descriptor(None, ref2)["kind"]) == ("circle", "line"):
        ref1, ref2 = ref2, ref1
    label = joint.Label  # a default label follows the native type
    joint.JointType = "Cylindrical"  # a reference or a value set on this type does not solve
    joint.Reference1, joint.Reference2 = ref1, ref2
    joint.Label = label


def hold_axes(ctx, assembly, joint, distance, flip=False) -> None:
    """Make ``joint`` hold its two axes (``axis_pair``) parallel with ``distance`` between their surfaces or edges, solve
    and verify it (BUG-4964, 4970, 4971, 4972).

    The native Distance joint has no direction to part two axes that lie on each other in. Axes that are to coincide
    are held by a native Cylindrical joint, which keeps the value (``joint_data.shown_type`` still reads it as a Distance); any others start at the asked
    distance, so nothing solves before they do."""
    GeometryError = _helpers()[0]
    ref1, ref2 = joint.Reference1, joint.Reference2
    d1, d2 = descriptor(assembly, ref1), descriptor(assembly, ref2)
    offset = surface_offset(d1, d2)
    if not offset:
        distance = abs(distance)
    apart = distance + offset
    if apart < -ONE_AXIS:
        raise GeometryError(f"{ctx.command.command_id}: a distance of {distance:.6g} mm is not possible between these "
                            f"two: at {-offset:.6g} mm their axes already lie on each other")
    if apart < ONE_AXIS:
        distance, apart = -offset, 0.0
    label = joint.Label
    joint.JointType = "Cylindrical"
    joint.Distance = distance
    if apart:
        joint.JointType = "Distance"
    joint.Label = label
    joint.Proxy.updateJCSPlacements(joint)
    held = not getattr(joint, "Suppressed", False)
    if held and not parallel(d1["dir"], d2["dir"]):
        joint.Proxy.preSolve(joint)
    if flip:
        flip_part(ctx, joint, ref1, ref2)
    if not held:
        return
    _prealign_axes(assembly, ref1, ref2, descriptor(assembly, ref1), descriptor(assembly, ref2), apart)
    from .assembly_couplings import fixed_names
    # neither part is free to move: the solve from one axis is the one that fails (BUG-4971)
    stuck = apart and axis_to_axis(descriptor(assembly, ref1), descriptor(assembly, ref2)) < TOL
    code = None if stuck else _solve(assembly)
    if code == -6 or not fixed_names(assembly):
        return  # nothing is grounded: the native joint is not solved either
    off = residual("Distance", descriptor(assembly, ref1), descriptor(assembly, ref2), distance=distance)
    if code != 0 or off > 1.0e-4:
        raise GeometryError(f"{ctx.command.command_id}: {ref1[0].Label} and {ref2[0].Label} cannot be held "
                            f"{distance:.6g} mm apart here (off by {off:.4g} mm{f', native solve {code}' if code else ''}); "
                            "both may be fixed, or held by another relation. Suppress or remove that one, or give another "
                            "distance")


def _prealign_axes(assembly, ref1, ref2, d1, d2, distance) -> None:
    """BUG-4964: start two parallel axes at ``distance`` apart (``hold_axes``)."""
    mover, which = _mover(assembly, ref1, ref2)
    if mover is None or not parallel(d1["dir"], d2["dir"]):
        return
    import FoamApp  # noqa: PLC0415

    from .assembly_joint_repair import joints_referencing  # noqa: PLC0415

    moving, fixed = (d2, d1) if which > 0 else (d1, d2)
    u = _unit(fixed["dir"])
    apart = _sub(moving["origin"], fixed["origin"])
    apart = _sub(apart, tuple(_dot(apart, u) * c for c in u))
    gap = _norm(apart)
    if gap < TOL:
        apart = _cross(u, (1.0, 0.0, 0.0) if abs(u[0]) < 0.9 else (0.0, 1.0, 0.0))
        if joints_referencing(assembly.Document, mover):  # slanted: part of it lies in any face the part slides on
            apart = tuple(a + b for a, b in zip(apart, _cross(u, apart)))
    shift = _world(assembly).Rotation.inverted().multVec(
        FoamApp.Vector(*((distance - gap) * c for c in _unit(apart))))
    mover.Placement = FoamApp.Placement(mover.Placement.Base + shift, mover.Placement.Rotation)


def _start_beside(assembly, ref1, ref2, d1, d2) -> tuple:
    """BUG-4978: a Tangent of two curved faces on one axis or centre starts where they touch, as the native solve has no
    direction to part them in; two of one radius, one inside the other, touch there (BUG-4979). Returns the
    descriptors."""
    GeometryError, apart = _helpers()[0], tangent_apart(d1, d2)
    if apart < ONE_AXIS:
        return d1, d2
    axis = d1["dir"] or d2["dir"] or (0.0, 0.0, 1.0)
    axes = [dict(d, dir=d["dir"] or axis) for d in (d1, d2)]
    centres = d1["kind"] == d2["kind"] == "sphere"
    gap = _norm(_sub(d2["origin"], d1["origin"])) if centres else axis_to_axis(*axes)
    if parallel(axes[0]["dir"], axes[1]["dir"]) and gap < TOL:
        _prealign_axes(assembly, ref1, ref2, *axes, apart)
        d1, d2 = descriptor(assembly, ref1), descriptor(assembly, ref2)
        if abs(tangent_residual(d1, d2) - apart) < TOL:
            raise GeometryError(f"CAD.ASSEMBLY.MATE.CREATE: {ref1[0].Label} and {ref2[0].Label} stand on one axis and both "
                                "are fixed, so neither can move to where they touch. Unfix one of them"
                                f"{', or use Concentric' if d1['kind'] == d2['kind'] else ''}")
    return d1, d2


def _verify_or_raise(ctx, assembly, mate, d_before, refs, *, distance, angle_deg):
    """Solve, re-measure, and return the residual; raises if the solve itself failed."""
    GeometryError = _helpers()[0]
    code = _solve(assembly)
    if code not in (0,):
        meaning = {-6: "no grounded component: fix one component first (Assembly > Fix / Float)",
                   -3: "conflicting with the existing mates", -4: "over-constrained",
                   -2: "redundant with an existing mate", -1: "the native solver diverged "
                   "(the parts may be too far apart or the references incompatible)"}
        raise GeometryError(f"{ctx.command.command_id}: native solve returned {code} - "
                            f"{meaning.get(code, 'solver error')}")
    d1, d2 = descriptor(assembly, refs[0]), descriptor(assembly, refs[1])
    return d1, d2, residual(mate, d1, d2, distance=distance, angle_deg=angle_deg)


def create_mate(ctx: HandlerContext) -> None:
    """CAD.ASSEMBLY.MATE.CREATE: a first-class mate as native joint(s), verified after the solve."""
    GeometryError, _doc, _object, _record, _recompute, _require = _helpers()
    AO = _AO()
    params = ctx.command.params
    assembly = AO._assembly(ctx)
    AO.refresh_joint_data(ctx, assembly)
    before = AO.standing(assembly)
    broken_before = list(before)
    mate = params.get("mate_type", "Auto")
    extra_keys = ()
    ref1, ref2 = _refs(ctx, assembly, ("reference1", "reference2"))
    d1, d2 = descriptor(assembly, ref1), descriptor(assembly, ref2)
    inferred = None
    if mate in (None, "Auto"):
        inferred = infer_mate(d1, d2)
        if not inferred["supported"]:
            raise GeometryError(f"CAD.ASSEMBLY.MATE.CREATE: {inferred['reason']}")
        mate = inferred["mate"]
    if mate not in MATE_TYPES:
        raise GeometryError(f"CAD.ASSEMBLY.MATE.CREATE: unknown mate_type {mate!r}; choose Auto "
                            f"or one of {', '.join(MATE_TYPES)}")
    extra_keys = EXTRA_REFERENCES.get(mate, ())
    extra_refs = _refs(ctx, assembly, extra_keys) if extra_keys else []
    try:
        check_limits(mate, params)
        plan = native_plan(mate, d1, d2)
    except ValueError as exc:
        raise GeometryError(f"CAD.ASSEMBLY.MATE.CREATE: {exc}") from exc

    distance = _qmm(params["distance"]) if params.get("distance") is not None else None
    angle_deg = abs((_qdeg(params["angle"]) + 180.0) % 360.0 - 180.0) if params.get("angle") is not None else None  # F-6-14
    base = str(params.get("name") or mate)
    created = []
    notes = [plan["note"]] if plan["note"] else []

    if mate in ("Symmetric", "Width"):
        created = _create_pair_mate(ctx, assembly, mate, ref1, ref2, extra_refs, base)
    elif is_range_angle(mate, params):
        created = _create_angle_range(ctx, assembly, ref1, ref2, d1, d2, base, params, notes, inferred, before)
        return
    elif mate == "Tangent" and {d1["kind"], d2["kind"]} == {"plane", "cone"}:
        created = _create_cone_plane(ctx, assembly, ref1, ref2, d1, d2, base, params, notes)
    elif mate == "Distance" and axis_pair(d1, d2) and not is_range_distance(mate, params):
        created = _create_axis_distance(ctx, assembly, ref1, ref2, d1, d2, base, params, notes)
    else:
        joint_type = plan["joints"][0]["type"]
        ranged = is_range_distance(mate, params)
        if ranged:
            if d1["kind"] != "plane" or d2["kind"] != "plane":
                raise GeometryError("CAD.ASSEMBLY.MATE.CREATE: a Distance range needs two planar faces; "
                                    "pick planes or give one distance")
            if distance is not None:
                raise GeometryError("CAD.ASSEMBLY.MATE.CREATE: pass distance or length_min/length_max, not both")
            lo = _qmm(params["length_min"]) if params.get("length_min") is not None else None
            hi = _qmm(params["length_max"]) if params.get("length_max") is not None else None
            if lo is not None and hi is not None and lo > hi:
                lo, hi = hi, lo
                params = dict(params, length_min=params["length_max"], length_max=params["length_min"])
            joint_type = "Parallel"
            notes.append("range: native Parallel joint with a translation limit along the face normal")
        if joint_type == "Distance" and mate in ("Distance",) and distance is None:
            distance = measured(d1, d2)["distance_mm"]
        if mate == "Angle" and angle_deg is None:
            angle_deg = measured(d1, d2)["angle_deg"]
        if mate == "Tangent" and params.get("distance") is not None:
            raise GeometryError("CAD.ASSEMBLY.MATE.CREATE: Tangent has no distance; use Distance")
        keep = bool(params.get("keep_position", False)) and joint_type in AO.KEEP_POSITION_TYPES
        # BUG-4225: Coincident planes and Tangent on a plane start (and are checked) on the side the mate means
        seated = not keep and not ranged and _sided(mate, d1, d2)
        if seated:
            d1, d2 = _preseat(assembly, ref1, ref2, d1, d2, mate, params.get("flip"))
        if mate == "Tangent" and {d1["kind"], d2["kind"]} <= {"cylinder", "sphere"}:
            d1, d2 = _start_beside(assembly, ref1, ref2, d1, d2)
        if not keep and mate == "Concentric":
            d1, d2 = _turn_onto_held_axis(assembly, ref1, ref2, d1, d2)  # BUG-4253
        if not keep:
            start = 0.0
            if ranged:
                lo_s = _qmm(params["length_min"]) if params.get("length_min") is not None else 0.0
                hi_s = _qmm(params["length_max"]) if params.get("length_max") is not None else None
                start = lo_s if hi_s is None else min(max(0.0, lo_s), hi_s)
            _prealign_planes(assembly, ref1, ref2, d1, d2, mate, start)
        # BUG-4959: parts that already stand at the angle stay; the new joint is first solved at 0 and could come
        # back on the other side (120 deg became -120). 0.01: the card shows three decimals.
        # BUG-4963/4965: a point, cylinder or sphere at a distance likewise goes from where it stands
        aside = mate == "Distance" and beside_plane(d1, d2)
        # F-6-34: with no distance given two parallel faces hold the gap they have, on the side they stand
        stays = mate == "Distance" and not ranged and params.get("distance") is None \
            and d1["kind"] == d2["kind"] == "plane" and parallel(d1["dir"], d2["dir"])
        stood = [(o, o.Placement) for o in getattr(assembly, "Group", ()) if hasattr(o, "Placement")] \
            if aside or stays or mate == "Distance" and d1["kind"] in ("point", "sphere") \
            or mate == "Angle" and residual(mate, d1, d2, angle_deg=angle_deg) < 0.01 else []
        joint = _new_joint(ctx, assembly, joint_type, ref1, ref2, base, keep_position=keep)
        target = plan["joints"][0].get("distance", distance)
        sign = 1.0
        if joint_type == "Distance":
            joint.Distance = (target or 0.0)
        if joint_type == "Angle" and angle_deg is not None:
            n1, n2 = descriptor(assembly, ref1)["dir"], descriptor(assembly, ref2)["dir"]
            joint.Angle = native_angle(angle_deg, _connector_axis(joint, 1), n1, _connector_axis(joint, 2), n2)
        for part, placement in stood:
            part.Placement = placement
        flip_after = bool(params.get("flip")) and not seated and mate in FLIP_AFTER_SOLVE  # BUG-4307
        if params.get("flip") and not (seated or flip_after or aside):  # BUG-4225: a seated mate starts on its Flip side
            flip_part(ctx, joint, ref1, ref2)  # BUG-4226
        _set_limits(joint, mate, params)
        _recompute(ctx, joint)
        if ranged:
            code = _solve(assembly)
            if code != 0:
                raise GeometryError(f"CAD.ASSEMBLY.MATE.CREATE: native solve returned {code} for the "
                                    f"Distance range (conflicts with the existing mates or no grounded part)")
            d1b, d2b = descriptor(assembly, ref1), descriptor(assembly, ref2)
            res = range_residual(d1b, d2b, lo, hi)
            if res > 1.0e-4:
                raise GeometryError(
                    f"CAD.ASSEMBLY.MATE.CREATE: the gap is {point_to_plane(d2b['origin'], d1b['origin'], d1b['dir']):.4g} mm, "
                    f"outside the range [{lo if lo is not None else '-inf'}, {hi if hi is not None else 'inf'}] "
                    f"(off by {res:.4g} mm); flip the face or widen the range")
            created = [joint]
            AO._hold_edit(ctx, assembly, created, before, made=True)
            notes.append("verified after solve: gap inside the range")
            for made in created:
                joint_data.remember(made, mate, params.get("flip"))
                _record(ctx, made)
            for ref in (ref1, ref2):
                _record(ctx, ref[0], created=False)
            ctx.artifacts.append(OperationArtifact(kind="assembly_operation", payload={
                "operation": "mate.create", "assembly": assembly.Name, "mate": mate,
                "inferred": inferred is not None, "inference": inferred, "joints": [j.Name for j in created],
                "native_types": [str(j.JointType) for j in created],
                "reference_kinds": [d1["kind"], d2["kind"]], "notes": notes}))
            return
        d1b, d2b, res = _verify_or_raise(ctx, assembly, mate, d1, (ref1, ref2),
                                         distance=target, angle_deg=angle_deg)
        if stays and point_to_plane(d2b["origin"], d1b["origin"], d1["dir"]) * _signed_gap(d1, d2) < 0.0:
            joint.Distance = -target
            sign = -1.0
            if not params.get("flip"):
                for part, placement in stood:
                    part.Placement = placement
            d1b, d2b, res = _verify_or_raise(ctx, assembly, mate, d1, (ref1, ref2),
                                             distance=target, angle_deg=angle_deg)
        if aside:
            # the side of the face the part stands on, the other one with Flip; the native joint takes its connector's
            side = (_signed_gap(d1, d2) > -TOL) != bool(params.get("flip"))
            if _signed_gap(d1b, d2b) * (1.0 if side else -1.0) * (target + surface_offset(d1, d2)) < -TOL \
                    and _flip_plane_connector(joint, d1, d2, ref1, ref2):
                for part, placement in stood:
                    part.Placement = placement
                d1b, d2b, res = _verify_or_raise(ctx, assembly, mate, d1, (ref1, ref2),
                                                 distance=target, angle_deg=angle_deg)
        elif res > 1.0e-4 and joint_type == "Distance" and (target or 0.0) != 0.0 \
                and mate != "Tangent":
            # the native sign convention depends on which side the faces started: try the other
            joint.Distance = -target
            sign = -1.0
            d1b, d2b, res = _verify_or_raise(ctx, assembly, mate, d1, (ref1, ref2),
                                             distance=target, angle_deg=angle_deg)
        if flip_after and res <= 1.0e-4:
            d1b, d2b, res = _flip_perpendicular(ctx, assembly, mate, ref1, ref2, d1b, d2b,
                                                distance=target, angle_deg=angle_deg)
        if seated and (res > 1.0e-4 or wrong_side(mate, d1b, d2b, params.get("flip"))):
            # BUG-4225: the solver left the part inside the other (or did not hold): the other match once
            if mate == "Tangent" and _flip_plane_connector(joint, d1, d2, ref1, ref2):
                # BUG-4252: the native line-in-plane seats the cylinder on its plane connector's +Z side, and the
                # connector of a top face (BodyLink.Face1) can point into the part: the axis went to z 3 inside
                # the 8 mm plate. The whole-part flip then stood the hinge on end (residual 35). The plane's
                # connector is turned over instead and the part started on the asked side again.
                _preseat(assembly, ref1, ref2, d1b, d2b, mate, params.get("flip"))
            else:
                joint.Proxy.flipOnePart(joint)
            d1b, d2b, res = _verify_or_raise(ctx, assembly, mate, d1, (ref1, ref2),
                                             distance=target, angle_deg=angle_deg)
            side = wrong_side(mate, d1b, d2b, params.get("flip")) if res <= 1.0e-4 else ""
            if side:
                raise GeometryError(
                    f"CAD.ASSEMBLY.MATE.CREATE: the {mate} mate would hold, but {side}. "
                    f"{'Clear' if params.get('flip') else 'Tick'} Flip, or pick the other face")
        if res > 1.0e-4 and not params.get("keep_position"):
            raise GeometryError(
                f"CAD.ASSEMBLY.MATE.CREATE: the native solver did not hold the {mate} mate "
                f"(residual {res:.4g}); {_refusal_hint(mate, d1, d2, params.get('flip'))}")
        created = [joint]
        notes.append("verified after solve: residual %.3g" % res)
        inside = flipped_inside(mate, d1b, d2b, params.get("flip"))
        if inside:  # BUG-4252: Flip did what it says, but the result overlaps the part; say so
            notes.append(inside)
            ctx.warnings.append("CAD.ASSEMBLY.MATE.CREATE: " + inside)
        if sign < 0:
            notes.append("distance sign flipped to match the picked sides")

    broken = AO.broken_labels(assembly, broken_before + [joint.Name for joint in created])
    if broken:
        raise GeometryError(
            f"CAD.ASSEMBLY.MATE.CREATE: {mate} cannot hold together with {', '.join(broken)}; suppress or remove "
            f"{'that relation' if len(broken) == 1 else 'one of them'}"
            f"{'' if params.get('flip') else ', try Flip'}, or pick different references")
    AO._hold_others(ctx, assembly, created, created, before, made=True)
    for joint in created:
        joint_data.remember(joint, mate, params.get("flip"))
        if mate in ("Width", "Symmetric"):
            joint_data.update(joint, pair=next(j.Name for j in created if j is not joint))
        _record(ctx, joint)
    for ref in (ref1, ref2, *extra_refs):
        _record(ctx, ref[0], created=False)
    ctx.artifacts.append(OperationArtifact(kind="assembly_operation", payload={
        "operation": "mate.create", "assembly": assembly.Name, "mate": mate,
        "inferred": inferred is not None, "inference": inferred,
        "joints": [j.Name for j in created],
        "native_types": [str(j.JointType) for j in created],
        "reference_kinds": [d1["kind"], d2["kind"]], "notes": notes,
    }))


def _refusal_hint(mate, d1, d2, flip=False) -> str:
    if mate in ("Coincident", "Distance") and "line" in (d1["kind"], d2["kind"]) and d1["kind"] != d2["kind"]:
        return "edge-to-face relations are not enforced natively; pick two faces or Concentric"
    if d1["kind"] == d2["kind"] == "plane":  # BUG-3688: Flip is what makes two faces looking the same way meet
        turn = "clear Flip" if flip else "tick Flip"
        return f"{turn}, or pick different references"
    return "turn the Flip option the other way, try Distance between planar faces, or pick different references"


def _create_angle_range(ctx, assembly, ref1, ref2, d1, d2, base, params, notes, inferred, before):
    """BUG-882: Angle with angle_min / angle_max as a native Revolute joint on the hinge axis, verified."""
    GeometryError, _doc, _object, _record, _recompute, _require = _helpers()
    AO = _AO()
    if d1["kind"] != "plane" or d2["kind"] != "plane":
        raise GeometryError("CAD.ASSEMBLY.MATE.CREATE: an Angle range needs two planar faces")
    if params.get("reference3") is None or params.get("reference4") is None:
        raise GeometryError("CAD.ASSEMBLY.MATE.CREATE: an Angle range turns about a hinge axis: give reference3 "
                            "and reference4, the axis (edge or cylinder) on each part that the planes swing about")
    ax1, ax2 = _refs(ctx, assembly, ("reference3", "reference4"))
    for ref in (ax1, ax2):
        kind = descriptor(assembly, ref)["kind"]
        if kind not in AXIS_KINDS:
            raise GeometryError(f"CAD.ASSEMBLY.MATE.CREATE: hinge axis references must be edges, circles or "
                                f"cylinders; got a {kind}")
    lo = _qdeg(params["angle_min"]) if params.get("angle_min") is not None else None
    hi = _qdeg(params["angle_max"]) if params.get("angle_max") is not None else None
    if lo is not None and hi is not None and lo > hi:
        lo, hi = hi, lo
        params = dict(params, angle_min=params["angle_max"], angle_max=params["angle_min"])
    joint = _new_joint(ctx, assembly, "Revolute", ax1, ax2, base)
    _set_limits(joint, "Hinge", params)
    _recompute(ctx, joint)
    code = _solve(assembly)
    if code != 0:
        raise GeometryError(f"CAD.ASSEMBLY.MATE.CREATE: native solve returned {code} for the Angle range "
                            f"(conflicts with the existing mates or no grounded part)")
    d1b, d2b = descriptor(assembly, ref1), descriptor(assembly, ref2)
    # The Revolute limit counts turn from the pose the two hinge frames line up in, i.e. the faces lying flat
    # together (normals opposed): the range is the hinge opening, 180 deg minus the angle between the normals.
    here = 180.0 - math.degrees(angle_between(d1b["dir"], d2b["dir"], directed=True))
    over = angle_range_residual(here, lo, hi)
    if over > 1.0e-3:
        raise GeometryError(
            f"CAD.ASSEMBLY.MATE.CREATE: the hinge is open {here:.4g} deg (0 = faces flat together), outside the range "
            f"[{lo if lo is not None else '-inf'}, {hi if hi is not None else 'inf'}] (off by {over:.4g} deg); "
            f"check the hinge axis picks or flip a face")
    AO._hold_edit(ctx, assembly, [joint], before, made=True)
    notes.append("range: native Revolute joint on the hinge axis with a rotation limit; verified after solve: "
                 "%.4g deg" % here)
    joint_data.remember(joint, "Angle", params.get("flip"))
    _record(ctx, joint)
    for ref in (ref1, ref2, ax1, ax2):
        _record(ctx, ref[0], created=False)
    ctx.artifacts.append(OperationArtifact(kind="assembly_operation", payload={
        "operation": "mate.create", "assembly": assembly.Name, "mate": "Angle", "inferred": inferred is not None,
        "inference": inferred, "joints": [joint.Name], "native_types": [str(joint.JointType)],
        "reference_kinds": [d1["kind"], d2["kind"]], "angle_deg": here, "notes": notes}))
    del AO


def _create_axis_distance(ctx, assembly, ref1, ref2, d1, d2, base, params, notes):
    """BUG-4964, 4970: Distance between two edges or two cylinders, verified. Without a value the parts stay."""
    distance = _qmm(params["distance"]) if params.get("distance") is not None else measured(d1, d2)["distance_mm"]
    joint = _new_joint(ctx, assembly, "Distance", ref1, ref2, base, connect=connect_axes)
    hold_axes(ctx, assembly, joint, distance, params.get("flip"))
    apart = axis_to_axis(descriptor(assembly, ref1), descriptor(assembly, ref2))
    notes.append("verified after solve: the axes are held %.6g mm apart (native %s)" % (apart, joint.JointType))
    return [joint]


def _create_cone_plane(ctx, assembly, ref1, ref2, d1, d2, base, params, notes):
    """BUG-881: Tangent of a cone on a plane as two native joints (apex in the plane + axis tilt), verified."""
    GeometryError, _doc, _object, _record, _recompute, _require = _helpers()
    _AO()
    if not d1.get("half_angle") if d1["kind"] == "cone" else not d2.get("half_angle"):
        raise GeometryError("CAD.ASSEMBLY.MATE.CREATE: the cone has no half-angle to hold")
    here, options = cone_plane_angles(d1, d2)
    ordered = sorted(options, key=lambda a: abs(a - abs(here)))
    last = None
    for angle in ordered:
        made = []
        try:
            tilt = _new_joint(ctx, assembly, "Angle", ref1, ref2, f"{base}_axis", keep_position=False)
            tilt.Angle = angle
            made.append(tilt)
            point = _new_joint(ctx, assembly, "Distance", ref1, ref2, f"{base}_apex", keep_position=False)
            point.Distance = 0.0
            made.append(point)
            _recompute(ctx, assembly)
            code = _solve(assembly)
            if code == 0:
                now1, now2 = descriptor(assembly, ref1), descriptor(assembly, ref2)
                res = cone_plane_residual(now1, now2)
                if res <= 1.0e-3:
                    notes.append("verified after solve: residual %.3g (axis tilt %.4g deg)" % (res, angle))
                    return made
                last = f"residual {res:.4g}"
            else:
                last = f"native solve code {code}"
        except GeometryError as exc:
            last = str(exc)
        for joint in made:
            joint.Document.removeObject(joint.Name)
    raise GeometryError(f"CAD.ASSEMBLY.MATE.CREATE: could not rest the cone on the plane ({last}); pick the "
                        "whole conical face (its connector is the apex) and a planar face of another component")


def _create_pair_mate(ctx, assembly, mate, ref1, ref2, extra, base):
    """Symmetric / Width: two native Distance joints with equal clearance, verified."""
    GeometryError, _doc, _object, _record, _recompute, _require = _helpers()
    _AO()
    if mate == "Symmetric":
        (plane_ref,) = extra
        pairs = [(plane_ref, ref1, "sym1"), (plane_ref, ref2, "sym2")]
        target = None
    else:
        ref3, ref4 = extra
        pairs = [(ref1, ref3, "width1"), (ref2, ref4, "width2")]
        target = None
    shapes = [descriptor(assembly, r) for r in (ref1, ref2, *extra)]
    if mate == "Symmetric":
        sp, f1, f2 = shapes[2], shapes[0], shapes[1]
        if not parallel(sp["dir"], f1["dir"]) or not parallel(sp["dir"], f2["dir"]):
            raise GeometryError("CAD.ASSEMBLY.MATE.CREATE: Symmetric needs two faces parallel "
                                "to the symmetry plane")
        half = abs(point_to_plane(f1["origin"], sp["origin"], sp["dir"]) -
                   point_to_plane(f2["origin"], sp["origin"], sp["dir"])) / 2.0
        target = half
    else:
        s1, s2, t1, t2 = shapes
        if not (parallel(s1["dir"], s2["dir"]) and parallel(t1["dir"], t2["dir"]) and
                parallel(s1["dir"], t1["dir"])):
            raise GeometryError("CAD.ASSEMBLY.MATE.CREATE: Width needs the slot faces and the "
                                "tab faces all parallel")
        slot = abs(point_to_plane(s2["origin"], s1["origin"], s1["dir"]))
        tab = abs(point_to_plane(t2["origin"], t1["origin"], t1["dir"]))
        if tab > slot + TOL:
            raise GeometryError(f"CAD.ASSEMBLY.MATE.CREATE: the tab ({tab:.4g} mm) is wider than "
                                f"the slot ({slot:.4g} mm)")
        target = (slot - tab) / 2.0
    ordered = [plane_ref, ref1, ref2] if mate == "Symmetric" else [ref1, ref2, *extra]
    last_error = None
    from . import assembly_configs as cfg
    start = cfg._capture_placements(assembly)
    for signs in ((1.0, 1.0), (1.0, -1.0), (-1.0, 1.0), (-1.0, -1.0)):
        made = []
        try:
            for (ra, rb, role), sign in zip(pairs, signs):
                joint = _new_joint(ctx, assembly, "Distance", ra, rb, f"{base}_{role}")
                joint.Distance = sign * target
                made.append(joint)
            # BUG-3997: each joint's connector snap solves at distance 0 and D3 no longer undoes it, so every
            # attempt starts from the pose the user had, not the last attempt's
            cfg._apply_placements(assembly, start)
            _recompute(ctx, assembly)
            code = _solve(assembly)
            # N4: on a part that already stands centred the solver drops a half of the wrong sign, and all looks right
            if code == 0 and _pair_ok(assembly, mate, ordered, target) and all(
                    abs(asked - stands) < 1.0e-3 for asked, stands in (_sides(j, j.Reference2) for j in made)):
                return made
            last_error = f"native solve code {code}" if code else "geometry check failed"
        except GeometryError as exc:
            last_error = str(exc)
        for joint in made:
            joint.Document.removeObject(joint.Name)
        cfg._apply_placements(assembly, start)
    raise GeometryError(f"CAD.ASSEMBLY.MATE.CREATE: could not hold the {mate} mate ({last_error}); "
                        "check that the references are planar, parallel and on the right components")


def _pair_of(joint, mate):
    """The other half of a Width or Symmetric mate, or None: by the stored name, in a file from before by the label."""
    from . import joint_data
    owner = next((o for o in joint.InList if joint in getattr(o, "Group", ())), None)
    group = [j for j in getattr(owner, "Group", ())
             if j is not joint and hasattr(j, "JointType") and joint_data.mate_of(j) == mate]
    name = (joint_data.stored(joint) or {}).get("pair")
    found = [j for j in group if j.Name == name] or [j for j in group if j.Label[:-1] == joint.Label[:-1]]
    return found[0] if len(found) == 1 else None


def pair_distance(joint) -> float | None:
    """What one half of a Width or Symmetric mate has to hold now that the faces stand where they stand, with the sign it
    has; None for any other joint. Raises ValueError when the tab is wider than its slot (PLAN-038 F-6-12)."""
    from . import joint_data
    if joint.JointType != "Distance" or joint.Suppressed:
        return None
    mate = joint_data.mate_of(joint)
    other = _pair_of(joint, mate) if mate in ("Width", "Symmetric") else None
    refs = [list(_AO()._joint_refs(j)) for j in (joint, other)] if other else [[None]]
    if not all(all(pair) for pair in refs):
        return None
    tab = next(((r, s) for r in refs[0] for s in refs[1] if r[0] is s[0] and list(r[1]) != list(s[1])), None)
    if tab is None:
        return None

    def apart(first, second):
        a, b = descriptor(None, first), descriptor(None, second)
        return abs(point_to_plane(b["origin"], a["origin"], a["dir"]))

    if mate == "Symmetric":
        want = apart(*tab) / 2.0
    else:
        slot = apart(*(next(r for r in pair if r is not one) for pair, one in zip(refs, tab)))
        if apart(*tab) > slot + TOL:
            raise ValueError(f"{tab[0][0].Label} is wider than its slot, so {joint.Label} cannot centre it")
        want = max(slot - apart(*tab), 0.0) / 2.0
    # N4: one half stands on each side. Files from before may hold two halves on one side, which no pose satisfies: the one
    # that does not stand where it says takes the side it stands on
    (asked, stands), (other_asked, other_stands) = _sides(joint, tab[0]), _sides(other, tab[1])
    turned = asked * other_asked > 0 and asked * stands < 0 < other_asked * other_stands
    return math.copysign(want, -float(joint.Distance) if turned else float(joint.Distance))


def _sides(joint, tab) -> tuple:
    """How far the face ``tab`` is to stand from the other face of a planar joint, and how far it does, along the world
    direction that comes first in x, y, z."""
    from .assembly_couplings import frame
    import FoamApp
    first, second = frame(joint, 1), frame(joint, 2)
    normal = first.Rotation.multVec(FoamApp.Vector(0, 0, 1))
    way = next(math.copysign(1.0, v) for v in normal if abs(v) > 1.0e-6)
    if list(joint.Reference1[1]) == list(tab[1]) and joint.Reference1[0] is tab[0]:
        way = -way
    return way * float(joint.Distance), way * (second.Base - first.Base).dot(normal)


def _pair_ok(assembly, mate, refs, target) -> bool:
    now = [descriptor(assembly, r) for r in refs]
    if mate == "Symmetric":
        sp, f1, f2 = now
        a = point_to_plane(f1["origin"], sp["origin"], sp["dir"])
        b = point_to_plane(f2["origin"], sp["origin"], sp["dir"])
        return abs(a + b) < 1.0e-4 and abs(abs(a) - target) < 1.0e-4
    s1, s2, t1, t2 = now
    mid_s = point_to_plane(tuple((s1["origin"][i] + s2["origin"][i]) / 2 for i in range(3)),
                           s1["origin"], s1["dir"])
    mid_t = point_to_plane(tuple((t1["origin"][i] + t2["origin"][i]) / 2 for i in range(3)),
                           s1["origin"], s1["dir"])
    return abs(mid_s - mid_t) < 1.0e-4


HANDLERS = {
    "CAD.ASSEMBLY.MATE.CREATE": create_mate,
    "CAD.ASSEMBLY.MATE.INFER": infer,
}

__all__ = ["HANDLERS", "MATE_TYPES", "NATIVE_TYPE", "LIMITS", "infer_mate", "native_plan",
           "describe_kind", "check_limits", "residual", "classify_shape", "descriptor"]
