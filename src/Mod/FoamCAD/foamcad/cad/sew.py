# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-26: CAD.SURFACE.SEW -- faces to a watertight shell or solid, measured.

Spike SM-26a (Plan/artifacts/surface-modeling-20261001/sm26a/DECISION.md)
measured OCCT sewing: it never moves a surface, it closes every gap at or
below the tolerance (a bridged edge's tolerance grows to ~1.05 x its gap) --
including a designed 0.05 mm slot sewn at 0.1 mm, silently -- it reorients a
reversed face, and it leaves the third face of a T loose. The PREP heal stack
capped at the tolerance removes only features smaller than it.

So the tolerance is the one bound, and everything sewing and healing did within
it is measured and reported: sampled deviation both ways, the shape tolerance
before and after, every bridged edge with its measured gap, reoriented faces,
every remaining free edge located (source face, length, the gap to its nearest
free partner -- the tolerance that would close it) and every non-manifold edge.
Closed shells become outward solids on request. A result that moved more than
the tolerance, grew the shape tolerance past it, lost faces without `heal`, or
is invalid, is refused; so is `solid` on an open or non-manifold shell.

The result is a FeaturePython linked to its sources: editing a source re-sews
and re-runs the checks. The option parser at the top is pure and unit-tested.
"""

from __future__ import annotations

from collections import Counter

from .face_links import followed
from .handlers import GeometryError, HandlerContext, _doc
from .safe_solid import solid_from_shell
from .shapefix_reuse import fix_small_faces
from .surface_utils import _Feature, _faces_of, _finish, _foamcad, _length, _links, _samples

OP = "CAD.SURFACE.SEW"
DEFAULT_TOLERANCE_MM = 1e-4  # OD-10: as the Sew panel opens (the finest its length box shows)
POLYLINE_POINTS = 12  # samples of each located edge (the free-edge graphic)
LISTED = 50  # located entries kept in the report (counts are always complete)
NAMED = 5  # free edges named in a refusal message
SAMPLES = 5
EDGE_SAMPLES = 5


class SewError(ValueError):
    """A sew the op refuses; the message names the cause and where it is."""


def sew_options(params) -> dict:
    opts = {"tolerance": _length(params, "tolerance", OP, DEFAULT_TOLERANCE_MM)}
    for key in ("solid", "heal"):
        value = params.get(key, False)
        if not isinstance(value, bool):
            raise GeometryError(f"{OP}: {key} must be true or false; got {value!r}")
        opts[key] = value
    return opts


# ------------------------------------------------------------------ kernel side


def _max_tolerance(shape):
    return max([v.Tolerance for v in shape.Vertexes] + [e.Tolerance for e in shape.Edges]
               + [f.Tolerance for f in shape.Faces])


def _uses(shape):
    """How many times each edge bounds a face, over wires so a seam counts twice."""
    uses = Counter()
    for face in shape.Faces:
        for wire in face.Wires:
            for edge in wire.OrderedEdges:
                if not edge.Degenerated:
                    uses[edge.hashCode()] += 1
    return uses


def _point(face):
    pts = _samples(face, 3) or _samples(face, SAMPLES)
    return pts[0] if pts else face.Vertexes[0].Point


def _boxes(faces, reach):
    """Bounds of `faces` that contain them, enlarged by `reach`. BUG-177: ``BoundBox``
    reads the display mesh once the GUI has tessellated a face, and the mesh lies
    inside a convex surface, so a filter on it dropped the face a point is on.
    ``optimalBoundingBox`` is not exact either: on a B-spline face it fell 0.04 mm
    short (BUG-189), so a B-spline or Bezier face adds its poles, whose hull
    contains it."""
    FoamApp, _ = _foamcad()
    boxes = []
    for face in faces:
        box = face.optimalBoundingBox(False, False)
        poles = getattr(face.Surface, "getPoles", None)
        if poles is not None:
            for row in poles():
                for p in row:
                    box.add(FoamApp.Vector(p))
        box.enlarge(reach)
        boxes.append(box)
    return boxes


def _nearest(point, faces, boxes):
    """Index of the face in `faces` nearest `point` and its distance (bbox-filtered)."""
    _, Part = _foamcad()
    vertex, best = Part.Vertex(point), (None, float("inf"))
    for i, (face, box) in enumerate(zip(faces, boxes)):
        if not box.isInside(point):
            continue
        d = face.distToShape(vertex)[0]
        if d < best[1]:
            best = (i, d)
    return best


def _deviation(before, after, reach):
    """Sampled two-sided distance between the input faces and the result's faces."""
    worst = 0.0
    for a, b in ((before, after), (after, before)):
        boxes = _boxes(b, reach)
        for face in a:
            for p in _samples(face, SAMPLES) or [_point(face)]:
                worst = max(worst, _nearest(p, b, boxes)[1])
    return worst


def _normal(face, point):
    u, v = face.Surface.parameter(point)
    n = face.Surface.normal(u, v)
    return n * -1 if face.Orientation == "Reversed" else n


def _edge_points(edge):
    a, b = edge.FirstParameter, edge.LastParameter
    return [edge.valueAt(a + (b - a) * (i + 0.5) / EDGE_SAMPLES) for i in range(EDGE_SAMPLES)]


def _mid(edge):
    return [round(c, 6) for c in edge.valueAt(0.5 * (edge.FirstParameter + edge.LastParameter))]


def _gap_to(edge, others):
    """Largest distance from points of `edge` to the nearest of `others` (None if none)."""
    if not others:
        return None
    _, Part = _foamcad()
    target = Part.Compound(others)
    return max(target.distToShape(Part.Vertex(p))[0] for p in _edge_points(edge))


def _heal(shape, tolerance):
    """The PREP heal stack, every step capped at the sewing tolerance (SM-26a)."""
    _, Part = _foamcad()
    wire = Part.ShapeFix.Wireframe(fix_small_faces(shape, tolerance, tolerance))
    wire.Precision = tolerance
    wire.MaxTolerance = tolerance
    wire.ModeDropSmallEdges = True
    wire.fixSmallEdges()
    wire.fixWireGaps()
    fix = Part.ShapeFix.Shape(wire.shape())
    fix.Precision = tolerance
    fix.MinTolerance = tolerance
    fix.MaxTolerance = tolerance
    fix.perform()
    return fix.shape()


def _outward(solid):
    """`solid`, reversed when a point well outside it classifies as inside."""
    App, _ = _foamcad()
    box = solid.BoundBox
    outside = App.Vector(box.XMax + box.DiagonalLength + 1.0, box.Center.y, box.Center.z)
    if solid.isInside(outside, 1e-6, True):  # isInside-ok: orientation test; OCCT's own True flags a reversed solid
        solid.reverse()
        return solid, True
    return solid, False


def _bridged(shape, inputs, before, tolerance):
    """Edges whose tolerance sewing/healing raised, each with its measured gap."""
    _, Part = _foamcad()
    input_edges = [(i, e) for i, f in enumerate(inputs) for e in f.Edges]
    found = []
    for edge in shape.Edges:
        if edge.Degenerated or edge.Tolerance <= before * (1 + 1e-6) + 1e-12:
            continue
        reach = max(edge.Tolerance, tolerance) * 1.5
        near = [(i, e) for i, e in input_edges
                if max(e.distToShape(Part.Vertex(p))[0] for p in _edge_points(edge)) <= reach]
        gaps = [_gap_to(e, [d for j, d in near if j != i]) for i, e in near
                if any(j != i for j, _ in near)]
        found.append({"at": _mid(edge), "length_mm": edge.Length,
                      "gap_mm": max(gaps) if gaps else edge.Tolerance,
                      "edge_tolerance_mm": edge.Tolerance})
    return found


def sew(faces, refs, tolerance, solid=False, heal=False):
    """Sew `faces` (named by `refs`) at `tolerance`; returns (shape, report) or raises SewError."""
    _, Part = _foamcad()
    if not faces:
        raise SewError("the selection contains no faces")
    before = max(_max_tolerance(f) for f in faces)
    shape = Part.Compound([f.copy() for f in faces])
    shape.sewShape(tolerance)
    healed = None
    if heal:
        fixed = _heal(shape, tolerance)
        healed = {"faces_removed": len(shape.Faces) - len(fixed.Faces),
                  "edges_removed": len(shape.Edges) - len(fixed.Edges)}
        shape = fixed
    elif len(shape.Faces) != len(faces):
        raise SewError(f"sewing returned {len(shape.Faces)} faces from {len(faces)}; "
                       f"faces are never dropped without heal")

    bound = max(tolerance, before)
    deviation = _deviation(faces, shape.Faces, bound * 2 + 1e-6)
    if deviation > bound * (1 + 1e-9) + 1e-12:
        raise SewError(f"the result is {deviation:.6g} mm from the source faces, more than "
                       f"the tolerance {tolerance:g} mm")
    after = _max_tolerance(shape)
    if after > bound * (1 + 1e-6) + 1e-12:
        raise SewError(f"the shape tolerance would rise to {after:.6g} mm, above the requested "
                       f"{tolerance:g} mm; nothing is sewn past the tolerance")

    boxes = _boxes(faces, bound * 2 + 1e-6)
    match = [_nearest(_point(f), faces, boxes)[0] for f in shape.Faces]
    owner = {}
    for j, face in enumerate(shape.Faces):
        for edge in face.Edges:
            owner.setdefault(edge.hashCode(), j)

    def ref(edge):
        j = owner.get(edge.hashCode())
        return refs[match[j]] if j is not None and match[j] is not None else None

    reoriented = 0
    for j, face in enumerate(shape.Faces):
        if match[j] is not None:
            p = _point(face)
            if _normal(face, p).dot(_normal(faces[match[j]], p)) < 0:
                reoriented += 1

    uses = _uses(shape)
    free = [e for e in shape.Edges if not e.Degenerated and uses[e.hashCode()] == 1]
    shared = [e for e in shape.Edges if uses[e.hashCode()] == 2]
    over = [e for e in shape.Edges if uses[e.hashCode()] > 2]
    on_shared = []
    if shared:
        target = Part.Compound(shared)
        for e in free:
            reach = bound + e.Tolerance
            if all(target.distToShape(Part.Vertex(p))[0] <= reach for p in _edge_points(e)):
                on_shared.append(e)
    def line(e):  # D5 (R2-B10): the edge's polyline, so the panel can draw it before anything is made
        return [[round(c, 6) for c in (q.x, q.y, q.z)] for q in e.discretize(Number=POLYLINE_POINTS)]

    non_manifold = [{"at": _mid(e), "length_mm": e.Length, "face": ref(e), "polyline": line(e)}
                    for e in over + on_shared]
    open_edges = [e for e in free if all(not e.isSame(n) for n in on_shared)]
    located = []
    for e in open_edges:
        gap = _gap_to(e, [o for o in free if not o.isSame(e)])
        located.append({"at": _mid(e), "length_mm": e.Length, "face": ref(e),
                        "gap_mm": None if gap is None else round(gap, 9), "polyline": line(e)})
    located.sort(key=lambda r: float("inf") if r["gap_mm"] is None else r["gap_mm"])

    shells = shape.Shells
    closed = bool(shells) and not free and not over and all(s.isClosed() for s in shells) \
        and sum(len(s.Faces) for s in shells) == len(shape.Faces)
    reversed_solids = 0
    if solid:
        if non_manifold:
            where = "; ".join(f"{r['face']} at {r['at']}" for r in non_manifold[:NAMED])
            raise SewError(f"cannot make a solid: {len(non_manifold)} non-manifold edge(s) "
                           f"(a third face on a shared edge): {where}")
        if not closed:
            where = "; ".join(
                f"{r['face']} at {r['at']} (gap {r['gap_mm']:.6g} mm)" if r["gap_mm"] is not None
                else f"{r['face']} at {r['at']} (no partner edge)" for r in located[:NAMED])
            raise SewError(f"cannot make a solid: the sewn shell is open at {tolerance:g} mm with "
                           f"{len(located)} free edge(s): {where}. A gap closes at a tolerance at "
                           f"or above its width; an opening needs a face (CAD.SURFACE.FILL)")
        solids = []
        for s in shells:
            out, flipped = _outward(solid_from_shell(s))
            reversed_solids += flipped
            solids.append(out)
        shape = solids[0] if len(solids) == 1 else Part.Compound(solids)
    if not shape.isValid():
        raise SewError("the sewn result is not a valid shape")

    bridged = _bridged(shape, faces, before, tolerance)
    report = {
        "input_faces": len(faces), "output_faces": len(shape.Faces), "tolerance_mm": tolerance,
        "closed": closed, "solid": solid, "shells": len(shells), "heal": heal, "healed": healed,
        "deviation_mm": deviation, "max_tolerance_before_mm": before,
        "max_tolerance_after_mm": _max_tolerance(shape), "reoriented_faces": reoriented,
        "reversed_solids": reversed_solids,
        "bridged_count": len(bridged), "bridged": bridged[:LISTED],
        "free_edge_count": len(located), "free_edges": located[:LISTED],
        "non_manifold_count": len(non_manifold), "non_manifold": non_manifold[:LISTED],
    }
    if solid:
        report["volume_mm3"] = shape.Volume
    return shape, report


# ------------------------------------------------------------------ feature


def _refs(links):
    refs = []
    for obj, subs in links:
        subs = [s for s in (subs or []) if s]
        if subs:
            refs.extend(f"{obj.Name}.{s}" for s in subs)
        else:
            refs.extend(f"{obj.Name}.Face{i}" for i in range(1, len(obj.Shape.Faces) + 1))
    return refs


class SewFeature(_Feature):
    """FeaturePython: linked faces sewn at a tolerance, optionally healed and solidified."""

    def __init__(self, obj):
        obj.Proxy = self

    @staticmethod
    def setup(obj, source, tolerance, solid, heal):
        obj.addProperty("App::PropertyLinkSubList", "Source", "Sew", "Faces to sew")
        obj.addProperty("App::PropertyLength", "Tolerance", "Sew", "Largest gap sewn; also the healing cap")
        obj.addProperty("App::PropertyBool", "Solid", "Sew", "Make the closed shell a solid")
        obj.addProperty("App::PropertyBool", "Heal", "Sew", "Remove features smaller than the tolerance")
        obj.Source, obj.Tolerance, obj.Solid, obj.Heal = source, tolerance, solid, heal
        SewFeature(obj)

    @followed()
    def execute(self, obj):
        out, _ = sew(_faces_of(obj.Source), _refs(obj.Source), float(obj.Tolerance),
                     bool(obj.Solid), bool(obj.Heal))
        obj.Shape = out


def surface_sew(ctx: HandlerContext) -> None:
    """CAD.SURFACE.SEW (6.5, SM-26): sew faces into a shell or solid with located diagnostics."""
    params = ctx.command.params
    opts = sew_options(params)
    source = _links(ctx, "sources", OP)
    try:
        _, report = sew(_faces_of(source), _refs(source), opts["tolerance"], opts["solid"], opts["heal"])
    except SewError as exc:
        raise GeometryError(f"{OP}: {exc}") from None
    obj = _doc(ctx).addObject("Part::FeaturePython", params.get("name", "Sewn"))
    SewFeature.setup(obj, source, opts["tolerance"], opts["solid"], opts["heal"])
    _finish(ctx, obj, OP, "sew_report", report)
    tol = opts["tolerance"]
    if report["bridged_count"]:
        widest = max(b["gap_mm"] for b in report["bridged"])
        ctx.warnings.append(
            f"{obj.Name}: sewing closed {report['bridged_count']} gap(s) up to {widest:.6g} mm at "
            f"{tol:g} mm; a designed gap narrower than the tolerance is closed too -- lower the "
            f"tolerance to keep it")
    if report["healed"] and (report["healed"]["faces_removed"] or report["healed"]["edges_removed"]):
        ctx.warnings.append(
            f"{obj.Name}: healing removed {report['healed']['faces_removed']} face(s) and "
            f"{report['healed']['edges_removed']} edge(s) smaller than {tol:g} mm "
            f"(deviation {report['deviation_mm']:.6g} mm)")
    if not report["closed"]:
        ctx.warnings.append(
            f"{obj.Name} is an open shell after sewing at {tol:g} mm: "
            f"{report['free_edge_count']} free edge(s), {report['non_manifold_count']} "
            f"non-manifold (6.5)")


SEW_HANDLERS = {OP: surface_sew}
