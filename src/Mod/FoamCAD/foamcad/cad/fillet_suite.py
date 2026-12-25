# SPDX-License-Identifier: LGPL-2.1-or-later
"""FT-7 fillet suite behind ``CAD.FILLET``: radius rows, chordal width, full round,
tangent-propagation check and the rolling-ball method.

CR-10 spike (Plan/artifacts/parity-completion-20261020/waveB/B2/cr10_spike.py,
measured against the installed OCCT 7.8 through FoamCAD's ``makeFillet``):

- success: one ``makeFillet`` call with a radius law per edge (constant, linear or
  stations) builds *different radii on different edges in one blend*, so rows
  meet correctly at shared corners;
- success with a measured deviation: a **full round** (``r = width / 2``) is
  refused by OCCT (``BRep_API: command not done``), but ``r = width / 2 * (1 -
  relief)`` blends, leaving a flat strip ``relief * width`` wide between two
  tangent arcs. The relief starts at ``FULL_ROUND_RELIEF`` and climbs a fixed
  ladder; the one used and the strip it leaves are reported, never hidden;
- success: a **chordal width** ``c`` is a radius ``c / (2 sin(a / 2))`` where
  ``a`` is the turning angle between the edge's two face normals, evaluated at
  stations along the edge (constant on planar faces);
- OCCT **always blends a whole tangent chain** (one picked edge of a rounded
  plate blends all eight top edges). The toggle ``propagate=False`` therefore
  cannot switch propagation off; it *refuses* a selection that is not the whole
  chain and names the missing edges;
- refusal (no binding in the Python surface of this OCCT build): setback corners.

E4 (wave E, BUG-920 / 921 / 922 / 1051) adds, outside ``makeFillet``:

- **conic (rho) and two-distance (asymmetric) rows** (``distances``, ``rho``) and
  **propagate=False on part of a tangent chain**, built exactly by
  ``section_blend`` on straight edges between planar faces (refused elsewhere);
- a **face fillet** between two planar faces that need not share an edge (``face_fillet``);
- an **exact full round** (no strip) when the centre face and both sides are planar: a cylinder
  when the side edges are parallel, an exact cone patch when they taper (BUG-922); curved faces
  keep the relief ladder;
- **propagate=False on a curved tangent chain** (BUG-921): the whole chain is blended by OCCT and the
  blend is cut back to planes normal to the picked edges at the vertices they share with the rest
  (``stop_planes`` / ``zone_cut``), refused when the pick is not separable by planes;
- **hold lines**: a curve on a face beside the edge sets the blend's contact line there;
  it becomes a radius law ``r = d / tan(turn / 2)`` at HOLD_STATIONS stations
  (d = distance from the edge to the hold line in the plane normal to the edge) and the
  hold line's distance from the result is reported;
- the suite on a **PartDesign Body**: the feature is a ``PartDesign::FeaturePython`` on the
  Body's tip, so every mode above works on Body features too.

Rolling-ball (``rolling_fillet.py``) is exposed as ``method='rolling_ball'`` for
closed loops of concave edges.
"""

from __future__ import annotations

import json
import math

from ..facade.envelope import OperationArtifact
from .face_links import numbers, unrecorded
from .handlers import (GeometryError, HandlerContext, _blend_diagnosis, _doc, _edge_indices, _object,
                       _record, _recompute, _report_material_moved)
from .units import to_mm, to_scalar

OP = "CAD.FILLET"
METHODS = ("edge", "rolling_ball")
#: Relief ladder of a full round, as a fraction of half the width (see the module note).
FULL_ROUND_RELIEF = (2e-4, 1e-3, 5e-3, 2e-2)
#: Stations along an edge where a chordal width is turned into a radius.
CHORD_STATIONS = (0.0, 0.25, 0.5, 0.75, 1.0)
#: Edges meeting at less than this angle (degrees) at a vertex are one tangent chain.
TANGENT_DEG = 1.0
ROW_KEYS = ("edges", "faces", "radius", "width", "radius_start", "radius_end", "stations", "distances",
            "rho", "hold_line")
#: Stations along an edge where a hold line's distance is turned into a radius.
HOLD_STATIONS = tuple(i / 16.0 for i in range(17))


# ------------------------------------------------------------------ pure


def chord_radius(chord: float, turn_deg: float) -> float:
    """Radius of a fillet arc whose chord is `chord` when the faces turn by `turn_deg`."""
    half = math.radians(turn_deg) / 2.0
    if not 0.0 < half < math.pi / 2.0 - 1e-6:
        raise ValueError(f"the faces turn by {turn_deg:.3g} deg here; a chordal width needs a turn "
                         f"between 0 and 180 degrees")
    return chord / (2.0 * math.sin(half))


def row_stations(row: dict) -> list | None:
    """``[(fraction, radius), ...]`` of a row that carries explicit radii, else None."""
    if "radius" in row:
        return [(0.0, float(row["radius"])), (1.0, float(row["radius"]))]
    if "radius_start" in row:
        out = [(0.0, float(row["radius_start"]))]
        out += [(float(s["at"]), float(s["radius"])) for s in row.get("stations") or ()]
        return out + [(1.0, float(row["radius_end"]))]
    return None


def check_row(row: dict, index: int) -> None:
    """Raise ValueError when row `index` (1-based, for the message) is not one radius rule."""
    label = f"rows[{index}]"
    stray = sorted(set(row) - set(ROW_KEYS))
    if stray:
        raise ValueError(f"{label}: unknown key(s) {', '.join(stray)}; a row takes {', '.join(ROW_KEYS)}")
    kinds = [k for k in ("radius", "width", "radius_start", "distances", "hold_line") if k in row]
    if len(kinds) != 1:
        raise ValueError(f"{label}: give exactly one of radius, width (chordal), radius_start with "
                         f"radius_end, distances [d1, d2] or hold_line; got {kinds or 'none'}")
    if "rho" in row:
        if not ("radius" in row or "distances" in row):
            raise ValueError(f"{label}: rho shapes a conic section; it goes with radius or distances")
        if not 0.0 < float(row["rho"]) < 1.0:
            raise ValueError(f"{label}: rho must lie strictly between 0 and 1 (0.5 is a parabola), "
                             f"got {float(row['rho']):g}")
    if "distances" in row:
        pair = list(row["distances"])
        if len(pair) != 2 or not all(float(d) > 0.0 for d in pair):
            raise ValueError(f"{label}: distances is [d1, d2], both greater than zero (d1 lies on the "
                             f"lower-numbered face of each edge)")
    if ("radius_start" in row) != ("radius_end" in row):
        raise ValueError(f"{label}: radius_start and radius_end go together")
    if "stations" in row and "radius_start" not in row:
        raise ValueError(f"{label}: stations apply to a variable row (radius_start / radius_end)")
    for key in ("radius", "width", "radius_start", "radius_end"):
        if key in row and not float(row[key]) > 0.0:
            raise ValueError(f"{label}: {key} must be greater than zero, got {float(row[key]):g} mm")
    previous = 0.0
    for n, station in enumerate(row.get("stations") or (), 1):
        at, radius = float(station["at"]), float(station["radius"])
        if not previous < at < 1.0:
            raise ValueError(f"{label}: station {n} is at {at:g}; stations lie strictly between 0 and 1, "
                             f"in increasing order")
        if not radius > 0.0:
            raise ValueError(f"{label}: station {n} radius must be greater than zero")
        previous = at


# ------------------------------------------------------------------ kernel


def _index_of(shape, edge) -> int:
    for i, e in enumerate(shape.Edges, 1):
        if e.isSame(edge):
            return i
    raise ValueError("an edge does not belong to the shape")


def tangent_chain(shape, indices) -> set:
    """1-based edges OCCT will blend along with `indices`: the closure over vertices where the
    edges are tangent (under TANGENT_DEG) and share a face.

    BUG-3532: the walk is local. Candidates for Edge i are the edges of Edge i's own faces (the
    shared-face condition), resolved to indices through the shape's cached index map; faces are looked
    up only for chain edges and tangent candidates. The old form asked ``ancestorsOfType`` for every
    edge of the shape and scanned every edge per chain vertex: 18 s on the GUI thread on the 2172-face
    pavilion."""
    import Part  # noqa: PLC0415

    chain = set(int(i) for i in indices)
    edge_at, faces_at = {}, {}

    def edge(i):
        if i not in edge_at:
            if i < 1:
                raise IndexError(f"Edge{i} does not exist")
            edge_at[i] = shape.getElement(f"Edge{i}")
        return edge_at[i]

    def faces_of(i):
        if i not in faces_at:
            faces_at[i] = shape.ancestorsOfType(edge(i), Part.Face)
        return faces_at[i]

    def tangent_at(edge, vertex):
        first = edge.Vertexes[0].isSame(vertex) and not edge.isClosed()
        last = edge.Vertexes[-1].isSame(vertex) and not edge.isClosed()
        if first:
            return edge.tangentAt(edge.FirstParameter)
        if last:
            return -edge.tangentAt(edge.LastParameter)
        return None

    todo = sorted(chain)
    while todo:
        i = todo.pop()
        this = edge(i)
        near = []  # 1-based edges sharing a face with Edge i
        for face in faces_of(i):
            for _kind, j in shape.findSubShape(face.Edges):
                if j and j != i and j not in near:
                    near.append(j)
        for vertex in this.Vertexes:
            ti = tangent_at(this, vertex)
            if ti is None:
                continue
            for j in near:
                if j in chain:
                    continue
                other = edge(j)
                shared = next((v for v in other.Vertexes if v.isSame(vertex)), None)
                if shared is None:
                    continue
                tj = tangent_at(other, shared)
                if tj is None:
                    continue
                angle = math.degrees(ti.getAngle(-tj))
                if min(angle, 180.0 - angle) > TANGENT_DEG:
                    continue
                if len(faces_of(j)) == 2:
                    chain.add(j)
                    todo.append(j)
    return chain


def turning_angle(shape, edge, fraction: float) -> float:
    """Degrees between the outward normals of `edge`'s two faces at `fraction` of its length."""
    import Part  # noqa: PLC0415

    faces = shape.ancestorsOfType(edge, Part.Face)
    if len(faces) != 2:
        raise ValueError("an edge does not join exactly two faces")
    point = edge.valueAt(edge.getParameterByLength(fraction * edge.Length))
    normals = [f.normalAt(*f.Surface.parameter(point)) for f in faces]
    return math.degrees(normals[0].getAngle(normals[1]))


def chord_law(shape, edge, chord: float) -> list:
    """``[(fraction, radius)]`` along `edge` that keep the fillet's chord at `chord`."""
    out = [(at, chord_radius(chord, turning_angle(shape, edge, at))) for at in CHORD_STATIONS]
    if max(r for _, r in out) - min(r for _, r in out) < 1e-9:
        return [(0.0, out[0][1]), (1.0, out[0][1])]
    return out


def hold_crossing(edge, hold, fraction: float):
    """(edge point, hold-line point) where `hold` crosses the plane normal to `edge` at `fraction`."""
    u = edge.getParameterByLength(fraction * edge.Length)
    p, t = edge.valueAt(u), edge.tangentAt(u)
    samples = hold.discretize(Number=801)
    h = [(q - p).dot(t) for q in samples]
    h = [0.0 if abs(d) < 1e-7 else d for d in h]  # a line as long as the edge ends in this plane, in a turned part too
    best = None
    for i in range(len(h) - 1):
        if h[i] * h[i + 1] > 0.0 or h[i] == h[i + 1]:
            continue
        q = samples[i] + (samples[i + 1] - samples[i]) * (h[i] / (h[i] - h[i + 1]))
        if best is None or (q - p).Length < (best - p).Length:
            best = q
    if best is None:
        raise ValueError(f"the hold line does not reach {fraction * 100:.0f}% along the edge; it must run "
                         f"beside the whole edge")
    return p, best


def hold_law(shape, index: int, hold) -> tuple:
    """(``[(fraction, radius)]``, face index) of the radius law that puts the blend's contact line on
    `hold`, a curve lying on one of the two faces beside Edge `index`."""
    import Part  # noqa: PLC0415

    edge = shape.Edges[index - 1]
    faces = shape.ancestorsOfType(edge, Part.Face)
    if len(faces) != 2:
        raise ValueError(f"Edge{index} does not join exactly two faces")
    size = max(edge.Length, 1.0)
    on = [i for i, f in enumerate(faces) if all(
        f.distToShape(Part.Vertex(q))[0] < 1e-4 * size for q in hold.discretize(Number=9))]
    if not on:
        raise ValueError(f"the hold line does not lie on either face beside Edge{index}")
    law = []
    for at in HOLD_STATIONS:
        p, q = hold_crossing(edge, hold, at)
        d = (q - p).Length
        if not d > 1e-9:
            raise ValueError(f"the hold line touches Edge{index} at {at * 100:.0f}% of its length")
        turn = turning_angle(shape, edge, at)
        if not 1e-6 < turn < 180.0 - 1e-6:
            raise ValueError(f"the faces beside Edge{index} are tangent at {at * 100:.0f}%; nothing to round")
        law.append((at, d / math.tan(math.radians(turn) / 2.0)))
    return law, _index_of_face(shape, faces[on[0]])


def _index_of_face(shape, face) -> int:
    for i, f in enumerate(shape.Faces, 1):
        if f.isSame(face):
            return i
    raise ValueError("a face does not belong to the shape")


def hold_deviation(result, hold) -> float:
    """Worst distance from the hold line to the edges of the blended shape (sampled)."""
    import Part  # noqa: PLC0415

    edges = Part.Compound(result.Edges)
    return max(edges.distToShape(Part.Vertex(q))[0] for q in hold.discretize(Number=17))


def is_section_row(row: dict) -> bool:
    """A row ``makeFillet`` cannot build: a conic (rho) or two-distance section."""
    return "distances" in row or "rho" in row


def section_items(shape, spec: dict) -> list:
    """``section_blend.edge_blends`` items for every row of `spec` (radius rows become circular)."""
    from . import section_blend as sb  # noqa: PLC0415

    items = []
    for n, row in enumerate(spec.get("rows") or (), 1):
        if not ("radius" in row or "distances" in row):
            raise ValueError(f"rows[{n}]: only constant radius, conic (rho) and distances rows can stop "
                             f"short of the tangent chain or share a fillet with a conic row")
        for index in row["edges"]:
            edge = shape.Edges[index - 1]
            why = sb.edge_reason(shape, edge)
            if why:
                from . import conic_sweep  # noqa: PLC0415

                if conic_sweep.edge_reason(shape, edge):
                    raise ValueError(f"Edge{index}: an exact section blend needs an edge between two "
                                     f"faces; {why}")
                swept = {"edge": index, "swept": True, "rho": row.get("rho")}
                if "distances" in row:
                    swept["d1"], swept["d2"] = (float(d) for d in row["distances"])
                else:
                    swept["radius"] = float(row["radius"])
                items.append(swept)
                continue
            if "distances" in row:
                d1, d2 = (float(d) for d in row["distances"])
            else:
                d1 = d2 = sb.tangent_distance(float(row["radius"]), sb.edge_frame(shape, edge)["angle"])
            items.append({"edge": index, "d1": d1, "d2": d2, "rho": row.get("rho")})
    return items


def _shared(shape, face, other) -> list:
    return [e for e in face.Edges if any(e.isSame(x) for x in other.Edges)]


def full_round_sides(shape, face_index: int, sides) -> tuple:
    """(face, side A, side B, edges of A, edges of B) of a full round across `face_index`."""
    count = len(shape.Faces)
    if not 1 <= face_index <= count:
        raise ValueError(f"face {face_index} does not exist; {count} faces (1-based)")
    face = shape.Faces[face_index - 1]
    neighbours = [f for f in shape.Faces if not f.isSame(face) and _shared(shape, face, f)]
    if sides:
        picked = []
        for s in sides:
            if not 1 <= int(s) <= count:
                raise ValueError(f"side face {s} does not exist; {count} faces (1-based)")
            picked.append(shape.Faces[int(s) - 1])
    elif len(neighbours) == 2:
        picked = neighbours
    else:
        raise ValueError(f"face {face_index} has {len(neighbours)} neighbouring faces; name the two "
                         f"it rounds between as sides=[a, b]")
    if len(picked) != 2 or picked[0].isSame(picked[1]):
        raise ValueError("a full round needs two different side faces")
    a, b = (_shared(shape, face, f) for f in picked)
    if not a or not b:
        raise ValueError("each side face must share an edge with the face being rounded")
    return face, picked[0], picked[1], a, b


def full_round_laws(shape, face_index: int, sides, relief: float):
    """(laws for ``makeFillet``, report) of a full round: the radius at each station is half the
    local distance to the opposite side's edges, less `relief`."""
    import Part  # noqa: PLC0415

    _face, _a, _b, edges_a, edges_b = full_round_sides(shape, face_index, sides)
    groups = ((edges_a, Part.Compound(edges_b)), (edges_b, Part.Compound(edges_a)))
    laws, widest, narrowest = [], 0.0, float("inf")
    for edges, other in groups:
        for edge in edges:
            law = []
            for at in (0.0, 0.25, 0.5, 0.75, 1.0):
                u = edge.getParameterByLength(at * edge.Length)
                width = other.distToShape(Part.Vertex(edge.valueAt(u)))[0]
                widest, narrowest = max(widest, width), min(narrowest, width)
                law.append((u, width / 2.0 * (1.0 - relief)))
            laws.append((edge, law))
    return laws, {"relief": relief, "width_min_mm": narrowest, "width_max_mm": widest,
                  "strip_mm": relief * widest,
                  "edges": [_index_of(shape, e) for e in edges_a + edges_b]}


def laws_for(shape, spec: dict, relief: float | None = None):
    """(laws for ``makeFillet``, report) from `spec` (see FilletSuiteFeature)."""
    from .variable_fillet import laws as station_laws  # noqa: PLC0415

    report: dict = {"rows": []}
    laws = []
    seen: dict = {}
    for n, row in enumerate(spec.get("rows") or (), 1):
        resolved = []
        for index in row["edges"]:
            if index in seen:
                raise ValueError(f"Edge{index} is in rows[{seen[index]}] and rows[{n}]; each edge "
                                 f"takes one radius rule")
            seen[index] = n
            edge = shape.Edges[index - 1]
            if "width" in row:
                stations = chord_law(shape, edge, float(row["width"]))
                resolved.append({"edge": index, "radius_mm": [round(r, 6) for _, r in stations]})
            else:
                stations = row_stations(row)
                resolved.append({"edge": index, "radius_mm": [round(r, 6) for _, r in stations]})
            laws += station_laws(shape, [index], stations)
        report["rows"].append({"row": n, "kind": "width" if "width" in row else (
            "variable" if "radius_start" in row else "radius"), "edges": resolved})
    full = spec.get("full_round")
    if full:
        extra, info = full_round_laws(shape, int(full["face"]), full.get("sides"),
                                      relief if relief is not None else FULL_ROUND_RELIEF[0])
        for edge, _law in extra:
            index = _index_of(shape, edge)
            if index in seen:
                raise ValueError(f"Edge{index} of the full round is also in a radius row")
            seen[index] = "full_round"
        laws += extra
        report["full_round"] = info
    return laws, report


def _out_of_edge(edge, vertex):
    """Unit tangent of `edge` at `vertex`, pointing away from the edge's interior (None for a closed edge)."""
    if edge.isClosed():
        return None
    if edge.Vertexes[0].isSame(vertex):
        t = -edge.tangentAt(edge.FirstParameter)
    elif edge.Vertexes[-1].isSame(vertex):
        t = edge.tangentAt(edge.LastParameter)
    else:
        return None
    t.normalize()
    return t


def stop_planes(shape, picked) -> list:
    """``[(point, outward tangent)]`` where a blend of `picked` edges must stop on a tangent chain.

    Each is the plane normal to the picked edge at a vertex it shares with a tangent edge that is not
    picked (E4 tail, BUG-921): material on the picked edge's side keeps the blend, the other side
    stays sharp. Raises ValueError when the stopped blend would not be exactly the picked edges: a
    picked edge crosses a plane, or an unpicked chain edge reaches into the kept region."""
    chain = tangent_chain(shape, picked)
    extra = sorted(chain - set(picked))
    planes = []
    for i in picked:
        edge = shape.Edges[i - 1]
        for vertex in edge.Vertexes:
            if any(any(vertex.isSame(w) for w in shape.Edges[j - 1].Vertexes) for j in extra):
                t = _out_of_edge(edge, vertex)
                if t is not None:
                    planes.append((vertex.Point, t))
    size = max(shape.BoundBox.DiagonalLength, 1.0)
    tol = 1e-6 * size

    def kept(p):
        return all((p - q).dot(t) <= tol for q, t in planes)

    for i in picked:
        edge = shape.Edges[i - 1]
        if not all(kept(p) for p in edge.discretize(Number=17)):
            raise ValueError(f"Edge{i} crosses the plane where the blend would stop; the picked part of the "
                             f"tangent chain wraps back on itself")
    for j in extra:
        inner = shape.Edges[j - 1].discretize(Number=17)[1:-1]
        if any(kept(p) for p in inner):
            raise ValueError(f"Edge{j}, which continues the chain, reaches into the part that is blended; "
                             f"the picked part of the tangent chain is not separable by planes")
    return planes


def zone_cut(shape, filleted, planes):
    """`shape` blended only on the stopped side: `filleted` kept where `planes` allow, `shape` elsewhere.

    The removed material is ``shape - filleted`` clipped to the kept side of every plane; cutting that
    from `shape` leaves the OCCT blend's own faces (exactly tangent) and a flat end at each plane."""
    from . import section_blend as sb  # noqa: PLC0415

    removed = shape.cut(filleted)
    size = max(shape.BoundBox.DiagonalLength, 1.0)
    for point, outward in planes:
        removed = sb._clip_halfspace(removed, point, outward, size)  # noqa: SLF001
    if removed.isNull() or not removed.Volume > 0.0:
        raise ValueError("stopping the blend at the picked edges removed nothing")
    return sb.apply_tools(shape, [removed], [])


def build(shape, spec: dict):
    """(shape, report) of `shape` blended per `spec`; raises ValueError / StdFail on a refusal."""
    from . import section_blend as sb  # noqa: PLC0415

    keep = spec.get("keep_features")
    if keep:  # BUG-1051: blend, then put back what the blend took from the named features
        from .fillet_keep import keep_features  # noqa: PLC0415

        blended, report = build(shape, {k: v for k, v in spec.items() if k != "keep_features"})
        kept, info = keep_features(shape, blended, keep)
        report["keep_features"] = info
        return kept, report
    if spec.get("setback"):  # BUG-920
        from . import setback  # noqa: PLC0415

        rows = spec.get("rows") or []
        if not rows or any("radius" not in r or len(r) > 2 and set(r) - {"edges", "radius"} for r in rows):
            raise ValueError("a setback needs constant radius rows")
        radii = {float(r["radius"]) for r in rows}
        if len(radii) != 1:
            raise ValueError("a setback takes one radius for all its edges")
        out, info = setback.build(shape, sorted({e for r in rows for e in r["edges"]}), radii.pop(),
                                  float(spec["setback"]))
        return out, {"rows": [], "setback": info}
    face_fillet = spec.get("face_fillet")
    if face_fillet:
        a, b = (int(f) for f in face_fillet["faces"])
        if "radius" in face_fillet:
            d1 = d2 = sb.tangent_distance(float(face_fillet["radius"]), sb.face_pair_frame(shape, a, b)["angle"])
        else:
            d1, d2 = float(face_fillet["d1"]), float(face_fillet["d2"])
        out, info = sb.face_blend(shape, a, b, d1, d2, face_fillet.get("rho"))
        return out, {"rows": [], "face_fillet": info}
    if spec.get("stop_chain"):
        picked = sorted({e for row in spec.get("rows") or () for e in row["edges"]})
        planes = stop_planes(shape, picked)
        laws, report = laws_for(shape, spec, None)
        try:
            result = shape.makeFillet(laws)
        except Exception as exc:  # noqa: BLE001 - OCCT reports a refused blend by raising
            raise ValueError(f"OCCT could not blend the picked edges: {exc}") from exc
        problem = _output_problem(shape, result)
        if problem:
            raise ValueError(problem)
        report["stop_chain"] = {"planes": len(planes), "edges": picked}
        return zone_cut(shape, result, planes), report
    full = spec.get("full_round")
    rows = spec.get("rows") or []
    if spec.get("section") or any(is_section_row(r) for r in rows):
        if full:
            raise ValueError("a conic / distances row and a full round cannot share one fillet; make two fillets")
        out, info = sb.edge_blends(shape, section_items(shape, spec))
        return out, {"rows": [], "section": info}
    if full and not rows:
        face, side_a, side_b, edges_a, edges_b = full_round_sides(shape, int(full["face"]), full.get("sides"))
        try:
            out, info = sb.full_round_exact(shape, face, side_a, side_b, edges_a + edges_b)
        except ValueError as exc:
            exact_refused = str(exc)
        else:
            info["edges"] = [_index_of(shape, e) for e in edges_a + edges_b]
            return out, {"rows": [], "full_round": info}
    else:
        exact_refused = "radius rows share the fillet" if full else None
    ladder = FULL_ROUND_RELIEF if full else (None,)
    last = None
    for relief in ladder:
        laws, report = laws_for(shape, spec, relief)
        try:
            result = shape.makeFillet(laws)
        except Exception as exc:  # noqa: BLE001 - OCCT reports a refused blend by raising
            last = exc
            continue
        problem = _output_problem(shape, result)
        if problem:
            last = ValueError(problem)
            continue
        if full:
            report["full_round"].update(method="relief", exact_refused=exact_refused)
        return result, report
    named = sorted({_index_of(shape, e) for e, _law in laws}) if laws and isinstance(laws[0], tuple) else []
    where = f" on {', '.join('Edge%d' % i for i in named)}" if named else ""
    raise ValueError(f"OCCT could not blend{where}: {last}") from last


def _output_problem(shape, result) -> str | None:
    """Why `result` (the blend of `shape`) cannot be accepted, else None: null, solid count, validity, orientation."""
    if result is None or result.isNull():
        return "OCCT returned a null shape"
    if len(result.Solids) != 1:
        return f"OCCT returned {len(result.Solids)} solids; a blend keeps one"
    if not result.isValid():
        return "OCCT returned an invalid solid"
    if not result.Volume > 0.0:
        return f"OCCT returned a solid of volume {result.Volume:.6g} mm3 (inside out)"
    return None


# ------------------------------------------------------------------ feature


class FilletSuiteFeature:
    """FeaturePython: Base blended by the JSON ``Spec`` (rows, full round); recomputes like Part::Fillet."""

    def __init__(self, obj):
        obj.Proxy = self

    @staticmethod
    def setup(obj, base, spec: dict):
        obj.addProperty("App::PropertyLink", "Base", "Fillet", "The solid to blend")
        obj.addProperty("App::PropertyString", "Spec", "Fillet",
                        "Radius rows and full round, as JSON (edges are 1-based edges of Base)")
        obj.addProperty("App::PropertyIntegerList", "Edges", "Fillet", "Every edge the blend names", 1)
        obj.addProperty("App::PropertyLength", "FullRoundStrip", "Result",
                        "Flat strip a full round leaves between its two arcs", 1)
        obj.Base = base
        obj.Spec = json.dumps(spec)
        obj.Edges = sorted({e for row in spec.get("rows") or () for e in row["edges"]})
        FilletSuiteFeature(obj)

    @staticmethod
    def spec(obj, source) -> dict:
        """``Spec`` with the numbers its edges and faces have now (PLAN-038 F-5-1)."""
        spec = json.loads(obj.Spec)
        rows, full, face_fillet = spec.get("rows") or [], spec.get("full_round") or {}, spec.get("face_fillet") or {}
        edges = iter(numbers(obj, source, "SpecEdges", "Edge", [e for row in rows for e in row["edges"]]))
        for row in rows:
            row["edges"] = [i for _ in row["edges"] for i in next(edges)]
        single = [*([full["face"]] if full else []), *full.get("sides", ()), *face_fillet.get("faces", ())]
        faces = numbers(obj, source, "SpecFaces", "Face", [*single, *spec.get("keep_features", ())], one=len(single))
        alone = iter([found[0] for found in faces[:len(single)]])
        if full:
            full["face"] = next(alone)
            if "sides" in full:
                full["sides"] = [next(alone) for _ in full["sides"]]
        if face_fillet:
            face_fillet["faces"] = [next(alone) for _ in face_fillet["faces"]]
        if spec.get("keep_features"):
            spec["keep_features"] = list(dict.fromkeys(i for found in faces[len(single):] for i in found))
        if spec != json.loads(obj.Spec):
            obj.Spec = json.dumps(spec)
            obj.Edges = sorted({e for row in rows for e in row["edges"]})
        return spec

    def execute(self, obj):
        # On a Body (BUG-1051) the blend follows the Body: BaseFeature is the feature before it.
        source = getattr(obj, "BaseFeature", None) or obj.Base
        shape, report = build(source.Shape, self.spec(obj, source))
        info = report.get("full_round")
        obj.FullRoundStrip = float(info["strip_mm"]) if info else 0.0
        if info:
            obj.Edges = sorted(set(obj.Edges) | set(info["edges"]))
        obj.Shape = shape
        self.report = report

    def onDocumentRestored(self, obj):
        obj.Proxy = self
        source = getattr(obj, "BaseFeature", None) or obj.Base
        if unrecorded(obj, "SpecEdges", source) and unrecorded(obj, "SpecFaces", source):
            self.spec(obj, source)

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        pass


# ------------------------------------------------------------------ handler


def wanted(params) -> bool:
    """True when CAD.FILLET was given anything beyond one constant radius on edges/faces."""
    return any(params.get(k) is not None for k in (
        "rows", "width", "full_round", "method", "distances", "rho", "hold_line", "face_fillet",
        "keep_features", "setback")) or (
        params.get("propagate") is not None)


def _mm(value, label):
    try:
        return to_mm(value)
    except Exception as exc:  # noqa: BLE001
        raise GeometryError(f"{OP}: {label}: {exc}") from None


def _row_mm(row: dict) -> dict:
    out = {}
    for key, value in row.items():
        if key in ("radius", "width", "radius_start", "radius_end"):
            out[key] = _mm(value, key)
        elif key == "distances":
            out[key] = [_mm(d, "distances") for d in value]
        elif key == "rho":
            out[key] = float(to_scalar(value, bare_ok=True))
        elif key == "stations":
            out[key] = [{"at": float(s["at"]), "radius": _mm(s["radius"], "stations.radius")}
                        for s in value]
        else:
            out[key] = value
    return out


def _spec_of(ctx: HandlerContext, base) -> dict:
    """The validated spec for the call: rows (explicit or the top-level radius/width) + full round."""
    params = ctx.command.params
    raw_rows = params.get("rows")
    rows = []
    if raw_rows is not None:
        if not isinstance(raw_rows, (list, tuple)) or not raw_rows:
            raise GeometryError(f"{OP}: rows must be a non-empty list of radius rows")
        rows = [_row_mm(dict(r)) for r in raw_rows]
        if any(params.get(k) is not None for k in _TOP_RULES + ("rho",)):
            raise GeometryError(f"{OP}: give rows, or a single radius / width / distances / hold_line; not both")
    elif any(params.get(k) is not None for k in _TOP_RULES):
        given = [k for k in _TOP_RULES if params.get(k) is not None]
        if len(given) != 1:
            raise GeometryError(f"{OP}: give one of radius, width (chordal), distances or hold_line; got "
                                f"{', '.join(given)}")
        key = given[0]
        rows = [_row_mm({key: params[key], **({"rho": params["rho"]} if params.get("rho") is not None else {})})]
    elif params.get("rho") is not None:
        raise GeometryError(f"{OP}: rho shapes a conic section; give it with radius or distances")
    for n, row in enumerate(rows, 1):
        try:
            check_row(row, n)
        except ValueError as exc:
            raise GeometryError(f"{OP}: {exc}") from None
        if "edges" in row or "faces" in row:
            sub = _SubContext(ctx, {"edges": row.get("edges"), "faces": row.get("faces")})
            row["edges"] = _edge_indices(sub, base)
        else:
            row["edges"] = _edge_indices(ctx, base)
        row.pop("faces", None)
    holds = []
    for row in [r for r in rows if "hold_line" in r]:
        hold, ref = _hold_shape(ctx, row["hold_line"])
        rows.remove(row)
        for index in row["edges"]:
            try:
                law, face = hold_law(base.Shape, index, hold)
            except ValueError as exc:
                raise GeometryError(f"{OP}: hold line {ref}: {exc}") from None
            rows.append({"edges": [index], "radius_start": law[0][1], "radius_end": law[-1][1],
                         "stations": [{"at": at, "radius": r} for at, r in law[1:-1]]})
            holds.append({"hold_line": ref, "edge": index, "face": face,
                          "radius_mm": [round(r, 6) for _, r in law]})
    full = params.get("full_round")
    spec: dict = {"rows": rows}
    if holds:
        spec["hold_lines"] = holds
    if full is not None:
        if not isinstance(full, dict) or "face" not in full:
            raise GeometryError(f"{OP}: full_round must be {{face: n, sides: [a, b]}}")
        spec["full_round"] = {"face": int(full["face"]),
                              **({"sides": [int(s) for s in full["sides"]]} if full.get("sides") else {})}
    if params.get("keep_features") is not None:
        from .fillet_keep import parse_faces  # noqa: PLC0415

        try:
            spec["keep_features"] = parse_faces(params["keep_features"], len(base.Shape.Faces))
        except ValueError as exc:
            raise GeometryError(f"{OP}: {exc}") from None
    if params.get("setback") is not None:
        if full is not None or not rows or any("radius" not in r for r in rows):
            raise GeometryError(f"{OP}: setback goes with a constant radius (and no full round)")
        spec["setback"] = _mm(params["setback"], "setback")
        if not spec["setback"] > 0.0:
            raise GeometryError(f"{OP}: setback must be greater than zero")
    face_fillet = params.get("face_fillet")
    if face_fillet is not None:
        if rows or full is not None:
            raise GeometryError(f"{OP}: face_fillet is a fillet of its own; give it without radius rows or a "
                                f"full round")
        spec["face_fillet"] = _face_fillet_spec(face_fillet)
        return spec
    if not rows and full is None:
        raise GeometryError(f"{OP}: give a radius, a chordal width, distances, a hold line, rows, a full_round "
                            f"or a face_fillet")
    return spec


#: Top-level shorthands for a single row.
_TOP_RULES = ("radius", "width", "distances", "hold_line")


def _face_fillet_spec(raw) -> dict:
    """{faces, d1, d2, rho} from ``face_fillet`` = {faces: [a, b], radius | distances, rho}."""
    from . import section_blend as sb  # noqa: PLC0415

    if not isinstance(raw, dict) or len(list(raw.get("faces") or ())) != 2:
        raise GeometryError(f"{OP}: face_fillet is {{faces: [a, b], radius or distances [d1, d2], rho}}")
    if ("radius" in raw) == ("distances" in raw):
        raise GeometryError(f"{OP}: face_fillet takes radius or distances, one of them")
    out = {"faces": [int(f) for f in raw["faces"]]}
    if raw.get("rho") is not None:
        out["rho"] = float(to_scalar(raw["rho"], bare_ok=True))
        try:
            sb.weight_of(out["rho"], 1.0)
        except ValueError as exc:
            raise GeometryError(f"{OP}: face_fillet: {exc}") from None
    if "distances" in raw:
        out["d1"], out["d2"] = (_mm(d, "face_fillet.distances") for d in raw["distances"])
    else:
        out["radius"] = _mm(raw["radius"], "face_fillet.radius")
    return out


def _hold_shape(ctx: HandlerContext, ref):
    """(curve shape, ref text) of a hold line given as 'Obj' (one curve) or 'Obj.EdgeN'."""
    import Part  # noqa: PLC0415

    name, _, sub = str(ref).partition(".")
    obj = _object(ctx, name)
    if sub:
        if not sub.startswith("Edge"):
            raise GeometryError(f"{OP}: hold_line must be a curve or an edge ('Obj.EdgeN'); got {ref!r}")
        return obj.Shape.getElement(sub), str(ref)
    edges = obj.Shape.Edges
    if not edges:
        raise GeometryError(f"{OP}: hold_line {name} has no curve")
    wires = Part.sortEdges(edges)
    if len(wires) != 1:
        raise GeometryError(f"{OP}: hold_line {name} must be one connected curve")
    return Part.Wire(wires[0]), str(ref)


class _SubContext:
    """A read-only view of `ctx` whose command params are replaced (per-row edge/face picks)."""

    def __init__(self, ctx, params):
        self._ctx = ctx
        self.command = type("Cmd", (), {"params": params, "command_id": ctx.command.command_id})()

    def __getattr__(self, name):
        return getattr(self._ctx, name)


def fillet_advanced(ctx: HandlerContext) -> None:
    """CAD.FILLET beyond one constant radius: rows, chordal width, full round, rolling ball."""
    params = ctx.command.params
    base = _object(ctx, str(ctx.command.params["base"]))
    method = str(params.get("method", "edge"))
    if method not in METHODS:
        raise GeometryError(f"{OP}: method must be one of {METHODS}; got {method!r}")
    _body_tip(base)  # a Body feature that is not the tip is refused before anything is built
    before = base.Shape
    if method == "rolling_ball":
        return _rolling_ball(ctx, base)
    spec = _spec_of(ctx, base)
    picked = sorted({e for row in spec["rows"] for e in row["edges"]})
    propagate = params.get("propagate", True)
    chain = tangent_chain(before, picked) if picked else set()
    extra = sorted(chain - set(picked))
    section = any(is_section_row(r) for r in spec["rows"])
    stops = []
    if extra and (section or not propagate):
        # E4 (BUG-921): an exact section blend stops at the picked edges' own vertices.
        try:
            section_items(before, dict(spec, section=True))
        except ValueError as exc:
            if not section and not spec.get("full_round"):
                # curved tangent chain (BUG-921): OCCT blends the whole chain, the blend is cut back
                # to planes normal to the picked edges at the vertices they share with the rest
                try:
                    stop_planes(before, picked)
                except ValueError as why:
                    raise GeometryError(
                        f"{OP}: propagate is off, but OCCT always blends a whole tangent chain: "
                        f"{', '.join('Edge%d' % e for e in extra)} continue the selection tangentially and "
                        f"would be rounded too, and the pick cannot be stopped on its own ({why}). Select "
                        f"them as well, or turn tangent propagation on.") from None
                spec["stop_chain"] = True
                stops, extra = extra, []
            else:
                raise GeometryError(
                    f"{OP}: propagate is off, but OCCT always blends a whole tangent chain: "
                    f"{', '.join('Edge%d' % e for e in extra)} continue the selection tangentially and would "
                    f"be rounded too, and the pick cannot be blended exactly on its own ({exc}). Select them as "
                    f"well, or turn tangent propagation on.") from None
        if not spec.get("stop_chain"):
            spec["section"] = True
            stops, extra = extra, []
    try:  # a bad row, an edge in two rows, an ambiguous full round: refused before any object exists
        if spec.get("section") or section:
            section_items(before, spec)
        elif spec.get("face_fillet"):
            build(before, spec)
        else:
            laws_for(before, spec, FULL_ROUND_RELIEF[0])
    except ValueError as exc:
        raise GeometryError(f"{OP}: {exc}") from None
    obj, source, body = _new_feature(ctx, base, params.get("name", "Fillet"))
    FilletSuiteFeature.setup(obj, source, spec)
    if getattr(obj, "ViewObject", None) is not None:
        obj.ViewObject.Proxy = 0
    try:
        _recompute(ctx, obj)
    except GeometryError as exc:
        first = next((row for row in spec["rows"] if "radius" in row), None)
        why = ""
        if first is not None:
            why = " " + _blend_diagnosis(before, "Part::Fillet", picked, first["radius"],
                                         first["radius"], "radius")
        if spec.get("full_round"):
            why += (" A full round needs two side faces whose edges bound the face being rounded; "
                    "check sides, or use a radius row.")
        raise GeometryError(f"{exc}{why}") from exc
    shape = obj.Shape
    if shape.isNull() or not shape.Solids:
        raise GeometryError(f"{OP}: {obj.Name} produced no solid; the previous revision is preserved.")
    _record(ctx, obj)
    if body is None:
        try:
            base.Visibility = False
        except Exception:  # noqa: BLE001
            pass
    from ..facade.envelope import EntityRef  # noqa: PLC0415

    ctx.modified.append(EntityRef("object", (body or base).Name))
    report = dict(getattr(obj.Proxy, "report", {}) or {})
    report.update({"feature": obj.Name, "base": base.Name, "propagated_edges": extra,
                   "propagate": bool(propagate), "faces_before": len(before.Faces),
                   "faces_after": len(shape.Faces)})
    if body is not None:
        report["body"] = body.Name
    if stops:
        report["stops_short_of"] = stops
    for hold in spec.get("hold_lines") or ():
        curve, _ref = _hold_shape(ctx, hold["hold_line"])
        hold["deviation_mm"] = round(hold_deviation(shape, curve), 6)
    if spec.get("hold_lines"):
        report["hold_lines"] = spec["hold_lines"]
    ctx.artifacts.append(OperationArtifact(kind="fillet_suite", payload=report))
    if stops:
        kind = "an OCCT blend cut back to planes at" if spec.get("stop_chain") else "an exact section blend that stops at"
        ctx.warnings.append(f"{OP}: {obj.Name} is {kind} the picked edges; "
                            f"{', '.join('Edge%d' % e for e in stops)} continue them tangentially and stay "
                            f"sharp.")
    if "full_round" in report and report["full_round"].get("method") in ("exact", "exact_cone", "exact_rolling"):
        ctx.warnings.append(f"{OP}: {obj.Name} is an exact full round of radius "
                            f"{report['full_round']['radius_mm']:.6g} mm (no flat strip).")
    elif "full_round" in report:
        info = report["full_round"]
        ctx.warnings.append(
            f"{OP}: OCCT refuses a full round at exactly half the width, so {obj.Name} rounds at "
            f"{(1 - info['relief']) * 100:.2f}% of it and leaves a flat strip up to "
            f"{info['strip_mm']:.4g} mm wide between the two arcs (tangent at both).")
    if extra:
        ctx.warnings.append(f"{OP}: OCCT blended the tangent chain as well: "
                            f"{', '.join('Edge%d' % e for e in extra)}.")
    _report_material_moved(ctx, operation=OP, base=base, before=before, after=shape, created=[obj.Name])


def _body_tip(base):
    """(Body, tip) when `base` is a Body or its tip, (None, None) outside a Body; refuses another Body feature."""
    from .partdesign import _body_of  # noqa: PLC0415

    body = _body_of(base)
    if body is None:
        return None, None
    tip = body.Tip
    if tip is None or base not in (body, tip):
        raise GeometryError(
            f"{OP}: {base.Name} is inside {body.Name} but is not its tip "
            f"({tip.Name if tip else 'empty'}); pick the edges on the Body, so edge numbers refer to its "
            f"current shape")
    return body, tip


def _new_feature(ctx: HandlerContext, base, name: str):
    """(feature, object it blends, Body or None): a Part feature, or on a Body (BUG-1051) a
    ``PartDesign::FeaturePython`` added on the Body's tip, so the Body's later features build on it."""
    body, tip = _body_tip(base)
    doc = _doc(ctx)
    if body is None:
        return doc.addObject("Part::FeaturePython", name), base, None
    obj = doc.addObject("PartDesign::FeaturePython", name)
    body.addObject(obj)
    return obj, tip, body


def _rolling_ball(ctx: HandlerContext, base) -> None:
    """method='rolling_ball': closed loops of concave edges, constant radius (rolling_fillet.py)."""
    from . import rolling_fillet  # noqa: PLC0415
    from ..facade.envelope import EntityRef  # noqa: PLC0415

    params = ctx.command.params
    if params.get("rows") is not None or params.get("full_round") is not None or (
            params.get("width") is not None):
        raise GeometryError(f"{OP}: method rolling_ball takes edges and one constant radius")
    if params.get("radius") is None:
        raise GeometryError(f"{OP}: method rolling_ball needs radius")
    radius = _mm(params["radius"], "radius")
    if not radius > 0.0:
        raise GeometryError(f"{OP}: radius must be greater than zero")
    indices = _edge_indices(ctx, base)
    shape = base.Shape
    reason = rolling_fillet.applicable(shape, [shape.Edges[i - 1] for i in indices])
    if reason is not None:
        raise GeometryError(f"{OP}: the rolling-ball fillet cannot take this selection: {reason}.")
    obj, source, body = _new_feature(ctx, base, params.get("name", "Fillet"))
    rolling_fillet.RollingFilletFeature.setup(obj, source, indices, radius)
    if getattr(obj, "ViewObject", None) is not None:
        obj.ViewObject.Proxy = 0
    try:
        _recompute(ctx, obj)
    except GeometryError as exc:
        raise GeometryError(f"{exc} The rolling-ball fillet failed on these edges at r {radius:g} mm; "
                            f"try a smaller radius.") from exc
    _record(ctx, obj)
    if body is None:
        try:
            base.Visibility = False
        except Exception:  # noqa: BLE001
            pass
    ctx.modified.append(EntityRef("object", (body or base).Name))
    ctx.artifacts.append(OperationArtifact(kind="fillet_suite", payload={
        "feature": obj.Name, "method": "rolling_ball", "edges": list(indices), "radius_mm": radius,
        "volume_before_mm3": round(float(shape.Volume), 6),
        "volume_after_mm3": round(float(obj.Shape.Volume), 6)}))
    _report_material_moved(ctx, operation=OP, base=base, before=shape, after=obj.Shape,
                           created=[obj.Name])
