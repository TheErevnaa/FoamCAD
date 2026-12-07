# SPDX-License-Identifier: LGPL-2.1-or-later
"""D5 (R2-B19): ``CAD.SURFACE.TOLERANCE``, a read-only per-edge tolerance and gap report.

A sewn or healed surface carries a tolerance on every edge and vertex; the largest is what a downstream
tool sees as the model's real precision. The report lists the worst edges with their references, the count
above a limit, and a histogram, so a heal (``PREP.HEAL``, which this op never calls or changes) can be
read before and after. Nothing in the document changes.

E5 (BUG-1063): a stored tolerance is only an upper bound, so the report also MEASURES the real gaps:

- per edge, the largest distance between its 3D curve and its curve on each face it bounds (the edge's
  pcurve mapped through the face's surface at ``GAP_SAMPLES`` stations, same parameter as OCCT assumes);
  an edge with no pcurve on a face is measured as the distance of its 3D curve to that face;
- per vertex, the largest distance from the vertex point to the ends of the edges meeting there;
- open gaps: pairs of free edges (bounding one face) that run within ``GAP_SEARCH_FACTOR`` x limit of each
  other, measured as the largest distance of one to the other: the seams a sew or heal must still close.
"""

from __future__ import annotations

from ..facade.envelope import OperationArtifact
from .handlers import GeometryError, _foamcad, _object, _require
from .units import UnitError, to_mm

OP = "CAD.SURFACE.TOLERANCE"
DEFAULT_LIMIT_MM = 0.01
DEFAULT_WORST = 10
#: Histogram bucket upper edges (mm); a last bucket takes everything above.
BUCKETS = (1e-6, 1e-5, 1e-4, 1e-3, 1e-2, 1e-1)
#: Stations per edge where the 3D curve is compared with its curves on the faces.
GAP_SAMPLES = 17
#: Free edges closer than this multiple of the limit are reported as an open gap.
GAP_SEARCH_FACTOR = 100.0


def edge_tolerances(shape):
    """[(edge ref index 1-based, tolerance mm)] for every edge of *shape*."""
    return [(i, float(e.Tolerance)) for i, e in enumerate(shape.Edges, 1)]


def _station_params(edge, count=GAP_SAMPLES):
    a, b = edge.FirstParameter, edge.LastParameter
    return [a + (b - a) * k / (count - 1) for k in range(count)]


def edge_face_gap(edge, face):
    """Largest distance (mm) between the 3D curve of *edge* and its curve on *face*."""
    import Part  # noqa: PLC0415

    params = _station_params(edge)
    try:
        found = face.curveOnSurface(edge)
    except Exception:  # noqa: BLE001 - no pcurve: measured against the face itself below
        found = None
    if found:
        curve2d, surface = found[0], face.Surface
        try:
            return max((edge.valueAt(t) - surface.value(*_uv(curve2d.value(t)))).Length for t in params)
        except Exception:  # noqa: BLE001 - a pcurve that cannot be evaluated falls back to the distance
            pass
    return max(face.distToShape(Part.Vertex(edge.valueAt(t)))[0] for t in params)


def _uv(point2d):
    return (point2d.x, point2d.y)


def edge_gaps(shape):
    """[(edge index 1-based, measured gap mm, faces bounded)] for every edge of *shape*."""
    import Part  # noqa: PLC0415

    rows = []
    for i, edge in enumerate(shape.Edges, 1):
        if edge.Length < 1e-12:
            rows.append((i, 0.0, 0))
            continue
        faces = shape.ancestorsOfType(edge, Part.Face) if shape.Faces else []
        gap = max((edge_face_gap(edge, f) for f in faces), default=0.0)
        rows.append((i, gap, len(faces)))
    return rows


def vertex_gaps(shape):
    """Largest distance (mm) from each vertex to the ends of the edges meeting at it."""
    import Part  # noqa: PLC0415

    out = []
    for vertex in shape.Vertexes:
        point, worst = vertex.Point, 0.0
        for edge in shape.ancestorsOfType(vertex, Part.Edge):
            ends = (edge.valueAt(edge.FirstParameter), edge.valueAt(edge.LastParameter))
            worst = max(worst, min((point - e).Length for e in ends))
        out.append(worst)
    return out


def open_gaps(shape, edge_rows, search):
    """[(edge a, edge b, gap mm)]: free-edge pairs running within *search* of each other (the largest
    distance of the shorter edge's stations to the other edge), smallest gap first."""
    import Part  # noqa: PLC0415

    edges = shape.Edges
    free = [i for i, _gap, nfaces in edge_rows if nfaces == 1]
    face_of = {i: shape.ancestorsOfType(edges[i - 1], Part.Face)[0] for i in free}
    found = []
    for k, a in enumerate(free):
        ea = edges[a - 1]
        box = ea.BoundBox
        box.enlarge(search)
        for b in free[k + 1:]:
            eb = edges[b - 1]
            if not box.intersect(eb.BoundBox) or ea.isSame(eb) or face_of[a].isSame(face_of[b]):
                continue  # two boundary edges of one face are its outline, not a gap between faces
            short, other = (ea, eb) if ea.Length <= eb.Length else (eb, ea)
            if short.distToShape(other)[0] > search:
                continue
            gap = max(other.distToShape(Part.Vertex(short.valueAt(t)))[0] for t in _station_params(short))
            if gap <= search:
                found.append((a, b, gap))
    return sorted(found, key=lambda r: r[2])


def histogram(values):
    counts = [0] * (len(BUCKETS) + 1)
    for v in values:
        for k, top in enumerate(BUCKETS):
            if v <= top:
                counts[k] += 1
                break
        else:
            counts[-1] += 1
    labels = ["<= %g" % top for top in BUCKETS] + ["> %g" % BUCKETS[-1]]
    return [{"upto_mm": label, "edges": n} for label, n in zip(labels, counts)]


def report(shape, label, limit, worst):
    rows = edge_tolerances(shape)
    if not rows:
        raise GeometryError(f"{OP}: {label} has no edges")
    values = [t for _, t in rows]
    vertex = [float(v.Tolerance) for v in shape.Vertexes]
    over = [r for r in rows if r[1] > limit]
    top = sorted(rows, key=lambda r: -r[1])[:worst]
    owner = label.partition('.')[0]
    gaps = edge_gaps(shape)
    tolerance_of = dict(rows)
    gap_values = [g for _, g, _n in gaps]
    gap_over = [r for r in gaps if r[1] > limit]
    vgaps = vertex_gaps(shape)
    search = GAP_SEARCH_FACTOR * limit
    seams = open_gaps(shape, gaps, search)
    seams_over = [r for r in seams if r[2] > limit]
    return {"target": label, "edges": len(rows), "max_edge_mm": max(values), "mean_edge_mm": sum(values) / len(values),
            "max_vertex_mm": max(vertex) if vertex else 0.0, "limit_mm": limit, "edges_over_limit": len(over),
            "worst": [{"edge": f"{owner}.Edge{i}", "tolerance_mm": t} for i, t in top],
            "histogram": histogram(values),
            "max_gap_mm": max(gap_values), "mean_gap_mm": sum(gap_values) / len(gap_values),
            "max_vertex_gap_mm": max(vgaps) if vgaps else 0.0, "edges_gap_over_limit": len(gap_over),
            "gap_worst": [{"edge": f"{owner}.Edge{i}", "gap_mm": g, "tolerance_mm": tolerance_of[i], "faces": n}
                          for i, g, n in sorted(gaps, key=lambda r: -r[1])[:worst]],
            "gap_histogram": histogram(gap_values),
            "free_edges": sum(1 for _i, _g, n in gaps if n == 1),
            "open_gap_search_mm": search, "open_gaps_over_limit": len(seams_over),
            "open_gaps": [{"edges": [f"{owner}.Edge{a}", f"{owner}.Edge{b}"], "gap_mm": g} for a, b, g in seams[:worst]],
            "passed": not over and not gap_over and not seams_over,
            "note": "tolerance: the stored per-edge bound; gap: measured (3D curve against its curve on each face, "
                    "vertex to edge ends, free-edge pairs within the search distance); run PREP.HEAL and report "
                    "again to see the change"}


def surface_tolerance(ctx) -> None:
    params = ctx.command.params
    name, _, sub = str(_require(ctx, "target")).partition(".")
    obj = _object(ctx, name)
    if not hasattr(obj, "Shape"):
        raise GeometryError(f"{OP}: {obj.Name} has no shape")
    try:
        shape = obj.Shape.getElement(sub) if sub else obj.Shape
    except Exception as exc:  # noqa: BLE001
        raise GeometryError(f"{OP}: {obj.Name}.{sub} does not exist") from exc
    try:
        limit = to_mm(params["limit"]) if params.get("limit") is not None else DEFAULT_LIMIT_MM
    except UnitError as exc:
        raise GeometryError(f"{OP}: limit: {exc}") from None
    worst = int(params.get("worst", DEFAULT_WORST))
    if limit <= 0 or worst < 1:
        raise GeometryError(f"{OP}: limit and worst must be above zero")
    _foamcad()
    ctx.artifacts.append(OperationArtifact(kind="surface_tolerance_report",
                                           payload=report(shape, str(params["target"]), limit, worst)))


TOLERANCE_HANDLERS = {OP: surface_tolerance}
