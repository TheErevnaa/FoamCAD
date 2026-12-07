# SPDX-License-Identifier: LGPL-2.1-or-later
"""FT-13 Scale (``CAD.SCALE``): scale bodies uniformly or per axis about a point.

``factor`` scales uniformly with a similarity transform, which keeps every face analytic (a cylinder stays a
cylinder). ``factors`` = [fx, fy, fz] scales per axis along the world axes; OCCT can only apply that by
converting the faces to B-splines (``transformGeometry``), which the result reports. The centre is the origin,
the centre of mass, the bounding-box centre, a point [x, y, z], a picked ``Obj.VertexN`` or a datum coordinate
system (D18): its origin is the centre and per-axis factors act along its axes.

Every target is scaled about the same centre and published as its own ``Part::Feature``; the originals are
hidden unless ``copy`` is true. A negative factor is a mirror and is refused (use CAD.MIRROR). Tolerance:
the volume ratio must equal fx x fy x fz to 1e-9 relative (1e-5 for a per-axis scale, whose B-spline faces are
integrated adaptively), else the operation fails.
"""

from __future__ import annotations

from ..facade.envelope import OperationArtifact
from .feature_common import check_solid, publish, refuse, split_ref
from .handlers import GeometryError, HandlerContext, _foamcad, _object, _require
from .units import to_mm, to_scalar
from .thicken_finish import previewing
from .volume import volume as precise_volume
from ..direct.stack import mark_valid

OP = "CAD.SCALE"
ABOUT = ("origin", "centre_of_mass", "bounding_box_centre")
#: D18: a datum coordinate system named as ``about`` (CAD.DATUM.CREATE kind lcs makes the first two).
COORDINATE_SYSTEMS = ("PartDesign::CoordinateSystem", "Part::LocalCoordinateSystem", "App::LocalCoordinateSystem")
#: BUG-4090: an axis, plane or point is never scaled as a body (a datum plane is infinite; OCCT failed on it).
DATUM_GEOMETRY = ("App::Line", "App::Plane", "App::Point", "App::Origin", "Part::DatumLine", "Part::DatumPlane",
                  "Part::DatumPoint", "PartDesign::Line", "PartDesign::Plane", "PartDesign::Point")
FACTOR_MIN, FACTOR_MAX = 1e-6, 1e6
VOLUME_TOL = 1e-9
#: A per-axis scale leaves B-spline faces; the adaptive volume integral is good to about this.
SPLINE_VOLUME_TOL = 1e-5


def _factor(value, what: str) -> float:
    try:
        f = to_scalar(value, bare_ok=True)
    except Exception as exc:  # noqa: BLE001 - the unit error text is the actionable part
        raise refuse(OP, f"{what} must be a plain number ({exc})") from exc
    if f < 0:
        raise refuse(OP, f"{what} {f:g} is negative, which mirrors the body; use CAD.MIRROR to mirror, "
                         f"or give a positive scale")
    if f <= 0:
        raise refuse(OP, f"{what} must be greater than zero")
    if not FACTOR_MIN <= f <= FACTOR_MAX:
        raise refuse(OP, f"{what} {f:g} must be between {FACTOR_MIN:g} and {FACTOR_MAX:g}")
    return f


def _targets(ctx: HandlerContext):
    raw = _require(ctx, "target")
    names = [raw] if isinstance(raw, str) else list(raw)
    if not names:
        raise refuse(OP, "pass target: the body or bodies to scale")
    out = []
    for name in names:
        obj = _object(ctx, str(name))
        if getattr(obj, "TypeId", "") in COORDINATE_SYSTEMS + DATUM_GEOMETRY:  # BUG-4090
            raise refuse(OP, f"{obj.Name} is datum geometry, not a body to scale; name a coordinate system as about")
        shape = getattr(obj, "Shape", None)
        if shape is None or shape.isNull():
            raise refuse(OP, f"{obj.Name} has no shape to scale")
        out.append(obj)
    return out


def _centre(ctx: HandlerContext, objects):
    """(centre, kind, frame): ``frame`` is the coordinate system's global placement for about=<LCS>, else None."""
    FoamApp = _foamcad()
    about = ctx.command.params.get("about", "origin")
    if isinstance(about, (list, tuple)):
        if len(about) != 3:
            raise refuse(OP, f"about must be a point [x, y, z], got {len(about)} values")
        return FoamApp.Vector(*(to_mm(c) for c in about)), "point", None
    text = str(about)
    if text.lower() in ABOUT:
        kind = text.lower()
        if kind == "origin":
            return FoamApp.Vector(0, 0, 0), kind, None
        if kind == "centre_of_mass":
            total, weighted = 0.0, FoamApp.Vector(0, 0, 0)
            for obj in objects:
                # PLAN-027 R518: a compound (a Draft array, a fused pattern) has no CenterOfMass of its own: each
                # solid (else face) counts with its own centre, as the compound's mass is theirs.
                shape = obj.Shape
                parts = shape.Solids or shape.Faces or [shape]
                for part in parts:
                    weight = part.Volume if shape.Solids else (part.Area if shape.Faces else 1.0)
                    centre = getattr(part, "CenterOfMass", None)
                    weighted += (centre if centre is not None else part.BoundBox.Center) * weight
                    total += weight
            if total <= 0:
                raise refuse(OP, "the targets have no volume or area; use about=origin or a point")
            return weighted * (1.0 / total), kind, None
        box = FoamApp.BoundBox(objects[0].Shape.BoundBox)
        for obj in objects[1:]:
            box.add(obj.Shape.BoundBox)
        return box.Center, kind, None
    if "." in text:
        name, kind, index = split_ref(OP, text)
        if kind != "Vertex":
            raise refuse(OP, f"about {text!r} must be a vertex reference such as Part.Vertex2")
        shape = _object(ctx, name).Shape
        if not 1 <= index <= len(shape.Vertexes):
            raise refuse(OP, f"{name}.Vertex{index} does not exist; {name} has {len(shape.Vertexes)} vertices",
                         "MISSING_REFERENCE")
        return shape.Vertexes[index - 1].Point, "vertex", None
    obj = ctx.document.getObject(text) if ctx.document is not None else None
    if obj is not None:
        if getattr(obj, "TypeId", "") not in COORDINATE_SYSTEMS:
            raise refuse(OP, f"about {text!r} is a {obj.TypeId}, not a coordinate system; pick a datum coordinate "
                             f"system, a vertex or a point")
        frame = obj.getGlobalPlacement() if hasattr(obj, "getGlobalPlacement") else obj.Placement
        return FoamApp.Vector(frame.Base), "coordinate_system", frame
    raise refuse(OP, f"unknown about {about!r}; supported: {', '.join(ABOUT)}, a point [x, y, z], Object.VertexN "
                     f"or a coordinate system")


def _scaled(shape, factors, centre, frame=None):
    FoamApp = _foamcad()
    copy = shape.copy()
    if factors[0] == factors[1] == factors[2]:
        copy.scale(factors[0], centre)
        return copy, True
    from .surface_deform import _keep_planes  # noqa: PLC0415 - BUG-3729: a plane stays a plane

    if frame is not None:  # D18: along the coordinate system's axes, about its origin: F * S * F^-1
        scale = FoamApp.Matrix()
        scale.A11, scale.A22, scale.A33 = factors
        to_frame = frame.toMatrix()
        # PLAN-027 INT: BUG-3729's plane restore applies along a coordinate system's axes too
        matrix = to_frame.multiply(scale).multiply(to_frame.inverse())
        return _keep_planes(copy.transformGeometry(matrix), 1e-5)[0], False
    matrix = FoamApp.Matrix()
    matrix.A11, matrix.A22, matrix.A33 = factors
    matrix.A14 = (1.0 - factors[0]) * centre.x
    matrix.A24 = (1.0 - factors[1]) * centre.y
    matrix.A34 = (1.0 - factors[2]) * centre.z
    return _keep_planes(copy.transformGeometry(matrix), 1e-5)[0], False


def scale(ctx: HandlerContext) -> None:
    """CAD.SCALE (FT-13): scale one or more bodies about a point."""
    p = ctx.command.params
    if p.get("factor") is not None and p.get("factors") is not None:
        raise refuse(OP, "give factor (uniform) or factors (per axis), not both")
    if p.get("factor") is not None:
        f = _factor(p["factor"], "factor")
        factors = (f, f, f)
    elif p.get("factors") is not None:
        raw = p["factors"]
        if not isinstance(raw, (list, tuple)) or len(raw) != 3:
            raise refuse(OP, "factors must be three numbers [fx, fy, fz]")
        factors = tuple(_factor(v, name) for v, name in zip(raw, ("factors[0] (x)", "factors[1] (y)", "factors[2] (z)")))
    else:
        raise refuse(OP, "pass factor (uniform) or factors [fx, fy, fz]")
    objects = _targets(ctx)
    centre, centre_kind, frame = _centre(ctx, objects)
    keep = bool(p.get("copy", False))
    expected = factors[0] * factors[1] * factors[2]
    rows = []
    for obj in objects:
        shape = obj.Shape
        result, exact = _scaled(shape, factors, centre, frame)
        if result is None or result.isNull():
            raise GeometryError(f"{OP}: scaling {obj.Name} produced no shape")
        before_volume, after_volume = precise_volume(shape), precise_volume(result)  # BUG-3551: measured once
        if shape.Solids:
            # BUG-3756: BRepCheck of the scaled pavilion (2336 faces) is 20-40 s, and it ran twice (here and the
            # commit rule). A live preview of a uniform scale (a similarity: same topology, same faces) is drawn
            # unchecked; the commit checks once, here, and the commit rule reads that verdict.
            validate = not (exact and previewing())
            check_solid(OP, result, f"scaled {obj.Name}", single=len(shape.Solids) == 1, validate=validate)
            mark_valid(result)
            tolerance = VOLUME_TOL if exact else SPLINE_VOLUME_TOL
            ratio = after_volume / before_volume
            if abs(ratio - expected) > tolerance * max(1.0, expected):
                raise GeometryError(f"{OP}: scaled {obj.Name} has volume ratio {ratio:.12g}, expected "
                                    f"{expected:.12g}; the result was rejected")
        name = str(p["name"]) if len(objects) == 1 and p.get("name") else f"{obj.Name}_Scaled"
        made = publish(ctx, OP, result, "Scaled", consumed=() if keep else (obj,), name=name)
        if keep:  # BUG-3770 (PLAN-027 AK): a copy consumes nothing, so it names no body to take the colour from
            try:
                from .assembly_operations import carry_appearance  # noqa: PLC0415

                carry_appearance(made, obj)
            except Exception:  # noqa: BLE001 - display state never fails an edit
                pass
        # BUG-3551: both volumes measured the same (adaptive) way, so after/before is the factor the check
        # accepted; the box is the tight one, not the B-spline control-point box
        box = tight_box(result)
        rows.append({"source": obj.Name, "result": made.Name, "volume_before_mm3": round(before_volume, 9),
                     "volume_after_mm3": round(after_volume, 9),
                     "bbox_after_mm": [round(box.XLength, 9), round(box.YLength, 9),
                                       round(box.ZLength, 9)], "analytic_kept": exact})
        if not exact and any(type(f.Surface).__name__ not in ("BSplineSurface", "Plane") for f in shape.Faces):
            ctx.warnings.append(f"{OP}: a per-axis scale converted {obj.Name}'s curved faces to B-spline surfaces "
                                f"(OCCT cannot keep a cylinder or sphere analytic under a non-uniform scale; "
                                f"flat faces stay planes)")
    ctx.artifacts.append(OperationArtifact(kind="scale_report", payload={
        "factors": list(factors), "centre_mm": [round(centre.x, 9), round(centre.y, 9), round(centre.z, 9)],
        "centre": centre_kind, "uniform": factors[0] == factors[1] == factors[2], "targets": rows,
        "tolerance": {"volume_ratio_relative": VOLUME_TOL if factors[0] == factors[1] == factors[2] else SPLINE_VOLUME_TOL}}))


def tight_box(shape):
    """BUG-3551: the shape's tight bounding box (`optimalBoundingBox`); `BoundBox` of a B-spline body can be
    twice the real size. Falls back to `BoundBox` where the tight box cannot be had."""
    try:
        return shape.optimalBoundingBox()
    except Exception:  # noqa: BLE001 - a shape without the call (a stand-in), or one OCCT cannot bound tightly
        return shape.BoundBox


SCALE_HANDLERS = {OP: scale}
