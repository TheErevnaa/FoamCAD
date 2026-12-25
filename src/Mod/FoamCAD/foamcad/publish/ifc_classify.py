# SPDX-License-Identifier: LGPL-2.1-or-later
"""PUB.IFC_CLASSIFY (DR-7): suggest, and optionally store, an IFC class for FoamCAD solids.

FoamCAD solids carry no BIM semantics, so an export writes them as IfcBuildingElementProxy
unless a class was assigned. This operation proposes one from what the object *is*, with the
rule that chose it, so the user can accept or change it:

1. an existing ``IfcClass`` / stock ``IfcType`` property is kept (never overwritten unless
   ``overwrite`` is true);
2. a word in the object label ("Wall 3", "ground slab", "Column C4") names the class;
3. the proportions of the solid's plan-oriented box (turned to its own horizontal edges, so a wall
   drawn at an angle is still measured along and across, BUG-1002), in millimetres, in building terms:
   slab (thin vertical dimension), wall (one thin horizontal dimension, tall), column
   (small plan, tall), beam (long and low), footing (squat, wide).

A shape that fits none of them stays a proxy; nothing is guessed. ``apply`` stores the class on the
object as ``IfcClass`` (the property the IFC export reads), in one revision.
"""

from __future__ import annotations

import math

from ..facade.dispatch import HandlerContext
from ..facade.envelope import EntityRef, OperationArtifact
from ..facade.params import input_error
from .ifc_writer import CLASSES, PROXY

#: A label word (lower case, matched as a whole word or prefix) -> class.
LABEL_WORDS = (
    ("wall", "IfcWall"), ("slab", "IfcSlab"), ("floor", "IfcSlab"), ("column", "IfcColumn"),
    ("pillar", "IfcColumn"), ("beam", "IfcBeam"), ("girder", "IfcBeam"), ("lintel", "IfcBeam"),
    ("roof", "IfcRoof"), ("rail", "IfcRailing"), ("footing", "IfcFooting"),
    ("foundation", "IfcFooting"), ("plate", "IfcPlate"), ("ceiling", "IfcCovering"),
    ("cladding", "IfcCovering"), ("member", "IfcMember"),
)

#: Largest wall thickness / slab thickness / column side, mm (a masonry wall to a thick raft slab).
MAX_WALL_THICKNESS = 600.0
MAX_SLAB_THICKNESS = 800.0
MAX_COLUMN_SIDE = 1000.0

OVERWRITE_NOTE = "kept: already has a class"


def classify_label(label: str) -> str | None:
    """The class a label's words name, or None."""
    text = "".join(ch.lower() if ch.isalnum() else " " for ch in str(label))
    for word in text.split():
        for key, ifc_class in LABEL_WORDS:
            if word.startswith(key):
                return ifc_class
    return None


def classify_dimensions(dx: float, dy: float, dz: float) -> tuple[str, str]:
    """(class, rule) from bounding-box extents in mm; (proxy, reason) when nothing fits."""
    plan_min, plan_max = sorted((dx, dy))
    if dz <= 0 or plan_max <= 0:
        return PROXY, "degenerate box"
    if dz <= MAX_SLAB_THICKNESS and dz * 4.0 <= plan_min:
        return "IfcSlab", f"thin vertical extent ({dz:g} mm) over a wide plan ({plan_min:g} x {plan_max:g} mm)"
    if plan_min <= MAX_WALL_THICKNESS and plan_max >= 2.0 * plan_min and dz >= 3.0 * plan_min and dz >= 1000.0:
        return "IfcWall", f"{plan_min:g} mm thick, {plan_max:g} mm long, {dz:g} mm tall"
    if plan_max <= MAX_COLUMN_SIDE and dz >= 2.5 * plan_max:
        return "IfcColumn", f"small plan ({dx:g} x {dy:g} mm), {dz:g} mm tall"
    if plan_min <= MAX_COLUMN_SIDE and dz <= MAX_COLUMN_SIDE and plan_max >= 4.0 * max(plan_min, dz):
        return "IfcBeam", f"long ({plan_max:g} mm) and low ({plan_min:g} x {dz:g} mm section)"
    if dz <= MAX_SLAB_THICKNESS and plan_min >= 1000.0 and dz * 1.5 <= plan_min:
        return "IfcFooting", f"squat and wide ({plan_min:g} x {plan_max:g} x {dz:g} mm)"
    return PROXY, "proportions fit no building element class"


def plan_extents(points, angles=()) -> tuple[float, float, float]:
    """``(dx, dy, angle_deg)``: the smallest-area plan rectangle of ``points`` ((x, y) pairs, mm) over the
    candidate ``angles`` (radians; 0 is always tried). ``dx``/``dy`` are measured along/across the angle.

    BUG-2626: the projections are numpy arrays (the same IEEE products and sums as the per-point Python
    expressions, so the same extents); per point in Python it was 16 s of the 21 s classify of the pavilion
    (108k points x 931 angles)."""
    import numpy as np  # noqa: PLC0415

    xy = np.asarray(points, dtype=float).reshape(-1, 2)
    xs, ys = xy[:, 0], xy[:, 1]
    nxs = -xs
    best = None
    for angle in sorted({0.0, *(round(a % (math.pi / 2.0), 12) for a in angles)}):
        c, s = math.cos(angle), math.sin(angle)
        us = xs * c + ys * s
        vs = nxs * s + ys * c
        dx, dy = float(us.max() - us.min()), float(vs.max() - vs.min())
        if best is None or dx * dy < best[0] * best[1] - 1e-6:
            best = (dx, dy, math.degrees(angle))
    return best if best is not None else (0.0, 0.0, 0.0)


def shape_plan_extents(shape) -> tuple[float, float, float, float]:
    """``(dx, dy, dz, angle_deg)`` of a shape's plan-oriented box; the candidate angles are its
    horizontal straight edges' directions."""
    points = [(v.X, v.Y) for v in shape.Vertexes]
    angles = []
    for edge in shape.Edges:
        if getattr(edge, "Degenerated", False):
            continue  # BUG-3453: a sphere's or cone's pole edge is a point and has no curve (TypeError)
        curve = getattr(edge, "Curve", None)
        if type(curve).__name__ in ("Line", "LineSegment"):
            a, b = edge.Vertexes[0].Point, edge.Vertexes[-1].Point
            d = b - a
            if math.hypot(d.x, d.y) > 1e-6 and abs(d.z) <= 1e-6 * max(1.0, d.Length):
                angles.append(math.atan2(d.y, d.x))
        else:
            points.extend((p.x, p.y) for p in edge.discretize(24))
    dx, dy, angle = plan_extents(points, angles) if points else (0.0, 0.0, 0.0)
    return dx, dy, shape.BoundBox.ZLength, angle


def suggest(label: str, dims, stored: str | None = None) -> dict:
    """One suggestion: {class, rule, source} for an object's label and (dx, dy, dz)."""
    if stored:
        return {"class": stored, "rule": OVERWRITE_NOTE, "source": "stored"}
    named = classify_label(label)
    if named:
        return {"class": named, "rule": f"the label names it ({label!r})", "source": "label"}
    ifc_class, rule = classify_dimensions(*dims)
    return {"class": ifc_class, "rule": rule, "source": "geometry" if ifc_class != PROXY else "none"}


def _objects(ctx: HandlerContext) -> list:
    from . import handlers as H  # noqa: PLC0415 - handlers imports this package

    # a BIM space is an IfcSpace by itself, never one of the element classes
    return H._export_objects(ctx, flatten_containers=True)


def ifc_classify(ctx: HandlerContext) -> None:
    """PUB.IFC_CLASSIFY: propose (and with ``apply`` store) an IFC class per solid."""
    from . import ifc_export as E  # noqa: PLC0415
    from .model_bodies import export_shape  # noqa: PLC0415

    params = ctx.command.params
    apply = bool(params.get("apply", True))
    overwrite = bool(params.get("overwrite", False))
    if ctx.document is None:
        raise input_error(E._fail(ctx, "needs an open document to read the solids from"))
    objects = _objects(ctx)
    rows, changed = [], 0
    for obj in objects:
        stored = E.infer_class(E._get(obj, E.PROP_CLASS)) or E.infer_class(E._get(obj, "IfcType"))
        dx, dy, dz, angle = shape_plan_extents(export_shape(obj))
        found = suggest(obj.Label, (dx, dy, dz), None if overwrite else stored)
        if found["source"] == "geometry" and abs(angle) > 1e-6:
            found["rule"] += f" (measured along its edges, turned {angle:g} deg in plan)"
        row = {"object": obj.Name, "label": obj.Label, "class": found["class"], "rule": found["rule"],
               "source": found["source"], "extent_mm": [dx, dy, dz], "plan_angle_deg": angle,
               "previous": stored or ""}
        if apply and found["class"] != PROXY and found["source"] != "stored":
            if E._set_prop(obj, E.PROP_CLASS, found["class"], "IFC class written for this object"):
                ctx.modified.append(EntityRef("object", obj.Name))
                changed += 1
            row["stored"] = True
        else:
            row["stored"] = found["source"] == "stored"
        rows.append(row)
    counts = {c: sum(1 for r in rows if r["class"] == c) for c in sorted({r["class"] for r in rows})}
    report = {"schema": "foamcad.ifc_classify/1", "applied": apply, "overwrite": overwrite, "changed": changed,
              "counts": counts, "objects": rows,
              "classes": list(CLASSES),
              "note": "Classes come from the label words and the plan-oriented box proportions in millimetres; "
                      "review them before exporting. A proxy means no rule matched."}
    ctx.artifacts.append(OperationArtifact(kind="ifc_classify", path="", payload=report))
    proxies = counts.get(PROXY, 0)
    if proxies:
        ctx.warnings.append(f"{proxies} object(s) fit no building class and stay IfcBuildingElementProxy")


__all__ = ["LABEL_WORDS", "classify_label", "classify_dimensions", "plan_extents", "shape_plan_extents", "suggest",
           "ifc_classify"]
