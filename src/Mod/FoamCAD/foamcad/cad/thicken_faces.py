# SPDX-License-Identifier: LGPL-2.1-or-later
"""Per-face offsets for CAD.SURFACE.THICKEN (SM-25 T6, `face_offsets`).

Design: Plan/artifacts/thicken-w2-20261013/t6-faces/DESIGN.md.  Face i's solid spans
[-offset2_i, +offset1_i] along the common (oriented) normal.  On a side s (+1 along the normal, -1 against
it) a face has material from distance a_i to b_i (`side_reach`); the result is, over both sides,
(outer - inner): face slabs to b_i plus the wedges at convex edges, minus the same to a_i.

Across a shared edge whose faces reach differently the solid STEPS: the wall is the ruled surface between
the two end profiles.  On a convex edge the wedge is then two sector halves split at the bisector of the
two normals (radius b_i on face i's half, b_j on face j's), so every point keeps its own face's offset.
A corner (a ring of convex edges at a vertex) is blended only when every face of the ring reaches the same;
otherwise the call is refused.  The result is verified: one valid solid, no part lost, every face's skins
inside the tolerance, nothing but walls and wedges farther out.
"""

from __future__ import annotations

import json
import math
import re
import time

from ..facade.params import input_error
from .handlers import GeometryError
from .thicken_robust import (LADDER, SKIP_GAP_MM, TIME_BUDGET_S, _angle, _cone, _distinct, _rings, _stations,
                             budget_scale, clock, reliable_volume, sector_volume, vertex_blend, wedge)
from .units import UnitError, to_mm

#: A face reference 'Obj.FaceN'.
_FACE_REF = re.compile(r"[^.\s]+\.Face[1-9]\d*")
#: Two reaches closer than this are the same reach.
STEP_EPS = 1e-9
#: A fuse of more parts than this is checked by volume where that proves a part present (a boolean per part
#: costs 0.05 s each), and by VOLUME_SLACK, the relative agreement of the figures `Shape.Volume` gives.
BRACKET_FROM = 40
VOLUME_SLACK = 1e-5
#: A result of more faces than this is checked on fewer samples per face (check_skin does the same).
DENSE_FACES = 120
#: A skin of at least this many faces whose faces mostly share one pair of offsets is thickened uniformly (the OCCT
#: thick solid, 4 s for 200 faces) and corrected locally; a slab per face and one fuse of 200 slabs costs 9 s.
LOCAL_FROM = 24


def _foamcad():
    import FoamApp  # noqa: PLC0415 - kernel side only
    import Part  # noqa: PLC0415
    return FoamApp, Part


def _su():
    from . import surface_utils  # noqa: PLC0415 - imported late: surface_utils imports this module
    return surface_utils


# ------------------------------------------------------------------ pure helpers


def side_reach(offset1, offset2, side):
    """(a, b): how near and how far from its face a solid spanning [-offset2, +offset1] has material on
    `side` (+1 along the normal, -1 against it). Both are distances (>= 0); b = 0 means no material there."""
    hi, lo = offset1, -offset2
    if side > 0:
        return max(lo, 0.0), max(hi, 0.0)
    return max(-hi, 0.0), max(-lo, 0.0)


def reach_span(offset1, offset2):
    """(dmin, dmax): the distances from its face at which the face's solid has material."""
    hi, lo = offset1, -offset2
    return (0.0 if lo <= 0 <= hi else min(abs(hi), abs(lo))), max(abs(hi), abs(lo))


def varies(offsets, offset1, offset2):
    """True when some face's pair differs from the default pair (otherwise the uniform route applies)."""
    return any(abs(a - offset1) > STEP_EPS or abs(b - offset2) > STEP_EPS for a, b in offsets)


def connect_problem(shared, offsets, tolerance):
    """A message when two faces sharing an edge would give solids touching along it only, else None.

    `shared` is check_faces' [(i, j, edge)], `offsets` one (offset1, offset2) per face. At a shared edge the
    two spans [-offset2, +offset1] must overlap by more than the tolerance, or the result is two solids.
    """
    for i, j, _edge in shared:
        lo = max(-offsets[i][1], -offsets[j][1])
        hi = min(offsets[i][0], offsets[j][0])
        if hi - lo <= tolerance:
            return (f"faces {i + 1} and {j + 1} share an edge but their offsets "
                    f"[{-offsets[i][1]:g}, {offsets[i][0]:g}] and [{-offsets[j][1]:g}, {offsets[j][0]:g}] mm "
                    f"overlap by only {max(hi - lo, 0):g} mm: the two solids would touch along the edge "
                    f"only. Give both faces material on a common side")
    return None


def face_offsets_option(raw, tolerance):
    """{'Obj.FaceN': (offset1, offset2)} in mm from the `face_offsets` mapping (every pair obeys the
    offset1 / offset2 rules: lengths, offset1 + offset2 > tolerance, either may be negative)."""
    op = "CAD.SURFACE.THICKEN"
    if not isinstance(raw, dict) or not raw:
        raise input_error(GeometryError(f"{op}: face_offsets must map 'Obj.FaceN' to [offset1, offset2]; got {raw!r}"))
    out = {}
    for ref, pair in raw.items():
        if not isinstance(ref, str) or not _FACE_REF.fullmatch(ref):
            raise input_error(GeometryError(f"{op}: face_offsets key {ref!r} must be a face reference 'Obj.FaceN'"))
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            raise input_error(GeometryError(f"{op}: face_offsets[{ref}] must be [offset1, offset2]; got {pair!r}"))
        try:
            o1, o2 = (to_mm(v) for v in pair)
        except UnitError as exc:
            raise input_error(GeometryError(f"{op}: face_offsets[{ref}]: {exc}")) from None
        if not (math.isfinite(o1) and math.isfinite(o2)):
            raise input_error(GeometryError(f"{op}: face_offsets[{ref}] must be finite lengths"))
        if o1 + o2 <= tolerance:
            raise input_error(GeometryError(f"{op}: face_offsets[{ref}]: the solid must be thicker than the tolerance: "
                                f"offset1 + offset2 = {o1 + o2:g} mm, tolerance {tolerance:g} mm"))
        out[ref] = (o1, o2)
    return out


def face_offsets_from_value(value, tolerance):
    """The JSON text a Thicken stores in FaceOffsets for an edit value (CAD.FEATURE.SET): a dict, or its JSON
    text, of 'Obj.FaceN' -> [offset1, offset2]; numbers are mm. None, '' or {} clear the overrides ('')."""
    from ..facade.envelope import Quantity  # noqa: PLC0415

    if isinstance(value, str):
        if not value.strip():
            return ""
        try:
            value = json.loads(value)
        except ValueError:
            raise input_error(GeometryError(f"FaceOffsets must be JSON of 'Obj.FaceN': [offset1, offset2]; got {value!r}")) from None
    if value is None or value == {}:
        return ""
    if isinstance(value, dict):
        value = {k: [Quantity(float(v), "mm") if isinstance(v, (int, float)) and not isinstance(v, bool) else v
                     for v in pair] if isinstance(pair, (list, tuple)) else pair for k, pair in value.items()}
    mapping = face_offsets_option(value, tolerance)
    return json.dumps({k: list(v) for k, v in mapping.items()})


def resolve_face_offsets(refs, mapping, default, error=GeometryError):
    """One (offset1, offset2) per source face: `mapping`'s value where the face is listed, else `default`.

    `refs` are the source faces as 'Obj.FaceN' in the order of `_faces_of`. A listed face that is not one of
    them is refused with `error` (a face of the object that was not picked counts as not in the source)."""
    index = {ref: k for k, ref in enumerate(refs)}
    out = [tuple(default)] * len(refs)
    for ref, pair in mapping.items():
        if ref not in index:
            shown = ", ".join(refs[:6]) + (", ..." if len(refs) > 6 else "")
            raise input_error(error(f"CAD.SURFACE.THICKEN: face_offsets names {ref}, which is not one of the source "
                                    f"faces ({shown})"))
        out[index[ref]] = tuple(pair)
    return out


# ------------------------------------------------------------------ geometry


def _sector(f1, f2, edge, r, s, stations):
    """Sector solid of radius r around `edge` from f1's (signed) normal to the bisector with f2's, or None
    when the gap is narrower than SKIP_GAP_MM."""
    _, Part = _foamcad()
    su = _su()
    planar = (edge.Curve.TypeId == "Part::GeomLine" and f1.Surface.TypeId == "Part::GeomPlane"
              and f2.Surface.TypeId == "Part::GeomPlane")
    count = 2 if planar else max(2, min(stations, int(edge.Length / (0.25 * r)) + 2))
    profiles, theta = [], 0.0
    for p in _stations(edge, count):
        n1, n2 = su._normal(f1, p) * s, su._normal(f2, p) * s
        mid = n1 + n2
        if mid.Length < 1e-9:
            raise su.SurfaceUtilityError("the faces fold back onto each other at a shared edge")
        mid.normalize()
        quarter = n1 + mid
        quarter.normalize()
        theta = max(theta, _angle(n1, mid))
        a, c, b = p + n1 * r, p + quarter * r, p + mid * r
        profiles.append(Part.Wire([Part.LineSegment(p, a).toShape(), Part.Arc(a, c, b).toShape(),
                                   Part.LineSegment(b, p).toShape()]))
    if r * theta < SKIP_GAP_MM:
        return None
    return Part.makeLoft(profiles, True, False)


def _wedges(fi, fj, edge, ri, rj, s, stations, tolerance, ids=None):
    """The solids filling the gap at a convex edge on side s when the faces reach ri and rj.

    `ids` = (i, j), the faces' indices: an OCCT failure is raised as a SurfaceUtilityError naming them and the edge centre."""
    if ri <= 0 and rj <= 0:
        return []
    try:
        if abs(ri - rj) <= STEP_EPS:
            w = wedge(fi, fj, edge, s * ri, stations, tolerance)
            return [w] if w is not None else []
        halves = []
        if ri > 0:
            halves.append(_sector(fi, fj, edge, ri, s, stations))
        if rj > 0:
            halves.append(_sector(fj, fi, edge, rj, s, stations))
        return [h for h in halves if h is not None]
    except _su().SurfaceUtilityError:
        raise
    except Exception as exc:  # noqa: BLE001 - OCCT raises plain messages (StdFail_NotDone) from lofts
        raise _wedge_error(ids, edge, exc) from None


def _wedge_error(ids, edge, exc):
    """The refusal for a wedge or sector OCCT could not loft: which two faces, where on the edge, and OCCT's words."""
    su = _su()
    c = edge.valueAt(0.5 * (edge.FirstParameter + edge.LastParameter))
    where = f"between face {ids[0] + 1} and face {ids[1] + 1} " if ids else ""
    return su.SurfaceUtilityError(
        f"wedge {where}at the shared edge, edge centre ({c.x:.4g}, {c.y:.4g}, {c.z:.4g}), could not be built "
        f"({' '.join(str(exc).split()) or type(exc).__name__}); give the two faces the same offsets or split the edge")


def _fuse(parts, fuzzy, budget_end, overlap=0.0, keep_first=False):
    """(solid, lost fraction) of `parts` fused; raises SurfaceUtilityError saying why it is rejected.

    A part lost by the fuse is found by a boolean per part (0.05 s each: 10 s for 200 slabs) unless the volume of
    the result already proves it is there: the fuse of parts that overlap by at most `overlap` (mm3, an
    estimate) has the volume of the parts less that overlap, within VOLUME_SLACK.  A part larger than the
    allowed deficit cannot be lost without the volume showing it; the smaller ones keep their boolean.
    With `keep_first` the first part is a whole solid (the uniform skin): a boolean against its fuse costs seconds
    and returns an empty common for a slab of offset B-spline surfaces that is in the result, so no part is
    checked by boolean; the fuse must not be smaller than that solid, and the caller's far-skin check (which a
    lost part fails) judges the rest."""
    su = _su()
    if len(parts) == 1:
        result = parts[0]
    else:
        try:
            result = (parts[0].multiFuse(parts[1:], fuzzy) if fuzzy else parts[0].multiFuse(parts[1:])).removeSplitter()
        except Exception as exc:  # noqa: BLE001 - a failed fuse tries the next rung
            raise su.SurfaceUtilityError(f"fuse failed ({exc})") from None
    if result.isNull() or not result.isValid() or len(result.Solids) != 1:
        raise su.SurfaceUtilityError(f"{len(result.Solids)} solids (valid: {result.isValid()})")
    lost = 0.0
    if len(parts) > 1:
        sizes = [float(x.Volume) for x in parts]
        total = sum(sizes)
        deficit = 1.2 * overlap + VOLUME_SLACK * total
        covered = len(parts) > BRACKET_FROM and total - deficit <= float(result.Volume) <= total * (1.0 + VOLUME_SLACK)
        if keep_first and float(result.Volume) < sizes[0] * (1.0 - VOLUME_SLACK):
            raise su.SurfaceUtilityError("the fuse is smaller than the uniform solid it was made from")
        for x, size in ([] if keep_first else zip(parts, sizes)):
            if covered and size > 3.0 * deficit:
                continue  # losing it would take the volume below the bracket
            if clock() > budget_end:
                raise su.SurfaceUtilityError(f"the {TIME_BUDGET_S:g} s time limit was hit while checking the fuse")
            lost = max(lost, 1.0 - result.common(x).Volume / x.Volume)
    if lost > su.LOST_FRACTION:
        raise su.SurfaceUtilityError(f"the fuse lost {lost:.3%} of a part")
    return result, lost


def _cut(outer, inner, fuzzy):
    su = _su()
    result = (outer.cut(inner, fuzzy) if fuzzy else outer.cut(inner)).removeSplitter()
    if result.isNull() or not result.isValid() or len(result.Solids) != 1:
        raise su.SurfaceUtilityError(f"the cut left {len(result.Solids)} solids (valid: {result.isValid()})")
    gap = abs(result.Volume - (outer.Volume - inner.Volume)) / outer.Volume
    if gap > su.LOST_FRACTION:
        raise su.SurfaceUtilityError(f"the cut changed the volume by {gap:.3%}")
    return result, gap


# ------------------------------------------------------------------ verification


class _Near:
    """Distance from a point to the source, measured against the faces whose bounding box (grown by `reach`)
    holds the point: the nearest face within `reach` is one of them, and the distance to 200 faces costs
    2 ms where to the three or four around the point it costs 0.2 ms.  A point no box holds is measured
    against the whole source (it is farther than `reach` from every face)."""

    def __init__(self, faces, source, reach):
        FoamApp, _ = _foamcad()
        self.faces, self.source = list(faces), source
        self.boxes = []
        for f in self.faces:
            b = f.BoundBox
            self.boxes.append(FoamApp.BoundBox(b.XMin - reach, b.YMin - reach, b.ZMin - reach,
                                               b.XMax + reach, b.YMax + reach, b.ZMax + reach))

    def around(self, point):
        return [f for f, box in zip(self.faces, self.boxes) if box.isInside(point)]

    def dist(self, point):
        _, Part = _foamcad()
        near = self.around(point)
        return (Part.Compound(near) if near else self.source).distToShape(Part.Vertex(point))


def _hits(box, focus):
    return any(box.intersect(b) for b in focus)


def _focus(parts, tolerance):
    """Bounding boxes of `parts`, grown by the tolerance: where a boolean with the uniform solid could change a skin."""
    FoamApp, _ = _foamcad()
    g = 4.0 * tolerance
    return [FoamApp.BoundBox(b.XMin - g, b.YMin - g, b.ZMin - g, b.XMax + g, b.YMax + g, b.ZMax + g)
            for b in (p.BoundBox for p in parts)]


def _boundary_error(result, faces, offsets, source, tolerance, focus=None):
    """Largest distance from a point p + s*n_i (a face's skin) to the result's boundary.

    Skipped where the point is hidden more than `tolerance` inside the solid by a neighbour or where another
    part of the source is nearer than |s| (the skin is cut away there)."""
    su = _su()
    _, Part = _foamcad()
    boundary = Part.Compound(result.Faces)
    worst = 0.0
    grid = 3 if len(faces) <= DENSE_FACES else 1
    near = _Near(faces, source, max(abs(d) for o in offsets for d in o) + tolerance)
    reach = max(abs(d) for o in offsets for d in o)
    for f, (o1, o2) in zip(faces, offsets):
        if focus is not None:
            b = f.BoundBox
            if not _hits(_grown(b, reach), focus):
                continue
        for p in su._samples(f, grid):
            n = su._normal(f, p)
            for sk in (d for d in (o1, -o2) if d != 0):
                q = p + n * sk
                if focus is not None and not any(b.isInside(q) for b in focus):
                    continue
                if near.dist(q)[0] < abs(sk) * (1 - 1e-9) - 1e-9:
                    continue
                d = boundary.distToShape(Part.Vertex(q))[0]
                # isInside-ok: a sampled bound; OCCT's false "outside" only over-reports the deviation
                if d > tolerance and result.isInside(q, 1e-7, False):  # isInside-ok
                    continue
                worst = max(worst, d)
    return worst


def _skin_error(result, faces, offsets, source, floor, tolerance, focus=None):
    """(far face count, largest distance from a far-skin sample to every face's own skins).

    A far face of the result (all samples farther than floor/2 from the source) must lie, sample by sample, at
    some face's own skin distance (|offset1| or |offset2|), except where the sample's nearest source point is
    on a source edge (a free-boundary wall, a step wall, a wedge): there it need only lie within the reach
    span of the faces meeting at that point."""
    su = _su()
    FoamApp, Part = _foamcad()
    spans = [reach_span(*o) for o in offsets]
    skin_of = [sorted({abs(d) for d in (o1, -o2) if d != 0}) for o1, o2 in offsets]
    edges = Part.Compound(source.Edges)
    # a point is at a skin distance of a face only if it lies within the largest skin of the face's bounding box
    reach = max(abs(d) for sks in skin_of for d in sks) + tolerance
    nearest = _Near(faces, source, reach)
    boxes = nearest.boxes
    tight = []
    for fk in faces:
        b = fk.BoundBox
        tight.append(FoamApp.BoundBox(b.XMin - 1e-5, b.YMin - 1e-5, b.ZMin - 1e-5,
                                      b.XMax + 1e-5, b.YMax + 1e-5, b.ZMax + 1e-5))
    every_skin = sorted({d for sks in skin_of for d in sks})
    worst, far = 0.0, 0
    for f in result.Faces:
        if focus is not None and not _hits(f.BoundBox, focus):
            continue
        pts = su._face_points(f) if len(result.Faces) <= DENSE_FACES else _few_points(f)
        if focus is not None:  # only the samples inside a rebuilt piece's box: the rest is the verified uniform solid
            pts = [p for p in pts if any(b.isInside(p) for b in focus)]
        if not pts:
            continue
        near = [nearest.dist(p) for p in pts]
        if min(x[0] for x in near) <= floor / 2:
            continue
        far += 1
        err = 0.0
        for p, (d, sols, _info) in zip(pts, near):
            # the faces round p, nearest box centre first: the right face is found at once (the verdict is the same
            # as the minimum over all of them, which is only needed when none is within the tolerance)
            vertex, best = Part.Vertex(p), None
            for k in sorted((k for k, box in enumerate(boxes) if box.isInside(p)),
                            key=lambda k: (boxes[k].Center - p).Length):
                if not skin_of[k]:
                    continue
                dk = faces[k].distToShape(vertex)[0]
                best = min(abs(dk - sk) for sk in skin_of[k]) if best is None else min(best, *(abs(dk - sk) for sk in skin_of[k]))
                if best <= tolerance:
                    break
            if best is None:
                best = min(abs(d - sk) for sk in every_skin)
            if best <= tolerance:
                continue
            # E5 BUG-1150: every face as near as the nearest one counts (a tie at a corner: distToShape returns
            # one of the faces' edge points, which one depends on the rounding, i.e. on where the part sits)
            ids = []
            for k, fk in enumerate(faces):
                dk, pk, _ = fk.distToShape(vertex)
                if dk <= d + tolerance and edges.distToShape(Part.Vertex(pk[0][0]))[0] < 1e-6:
                    ids.append(k)
            if ids and (min(spans[k][0] for k in ids) - tolerance <= d
                        <= max(spans[k][1] for k in ids) + tolerance):
                continue
            err = max(err, best)
        worst = max(worst, err)
    return far, worst


def _grown(b, grow):
    """`b` grown by `grow` on every side."""
    FoamApp, _ = _foamcad()
    return FoamApp.BoundBox(b.XMin - grow, b.YMin - grow, b.ZMin - grow, b.XMax + grow, b.YMax + grow, b.ZMax + grow)


def _few_points(face):
    """Sample points of `face` on a coarse grid (a large result is checked on a few points per face)."""
    su = _su()
    for n in (2, 4, 12, 32):
        pts = su._samples(face, n)
        if pts:
            return pts
    return []


# ------------------------------------------------------------------ the operation


def _uniform_plan(faces, shared, offsets, tolerance, why=None):
    """The plan to thicken the skin uniformly and correct it locally, or None for the per-face slabs.

    The commonest pair of offsets D is the uniform pair when LOCAL_FROM or more faces have it, they are at
    least as many as the others, and no face has an inner offset (that needs the per-side cut). The faces whose
    pair differs are rebuilt at their own offsets; the rest of the uniform solid is kept. A plan is dropped when the uniform thicken of the whole skin does not verify
    (its 30 s budget under machine load, for one); `why` (a list) then receives the reason."""
    su = _su()
    pairs = {}
    for k, (o1, o2) in enumerate(offsets):
        pairs.setdefault((round(o1, 9), round(o2, 9)), []).append(k)
    (o1, o2), members = max(pairs.items(), key=lambda kv: len(kv[1]))
    if (len(members) < LOCAL_FROM or len(members) < len(faces) - len(members) or len(members) == len(faces)
            or any(min(a, b) < 0 for a, b in offsets)):
        return None
    try:
        # The user chose per-face offsets on a large skin: its whole-skin thicken gets a budget scaled to the
        # face count (at most 10x); the slab fallback keeps the usual budget.
        with budget_scale(min(10.0, max(1.0, len(faces) / 40.0))):
            base, info = su._thicken(faces, o1, o2, tolerance, False)
    except su.SurfaceUtilityError as exc:
        if why is not None:
            why.append(" ".join(str(exc).split()))
        return None
    inside = set(members)
    changed = {k for k in range(len(faces)) if k not in inside}
    dreach = {s: side_reach(o1, o2, s)[1] for s in (1, -1)}
    reduced = {k for k in changed
               if any(side_reach(*offsets[k], s)[1] < dreach[s] - STEP_EPS for s in (1, -1))}
    return {"base": base, "info": info, "pair": (o1, o2), "changed": changed, "reduced": reduced,
            "dreach": dreach}


def _own_pieces(faces, shared, members, radius, stations, tolerance, edges_of=None):
    """The solids that belong to the `members` faces alone: their slabs, their half of the wedge at every convex edge
    (the whole wedge where both faces are members), and their cell of every convex corner.
    `radius[s][k]` is how far face k reaches on side s (0 = no material). Together with the other faces' pieces
    they make the per-face solid; SurfaceUtilityError when a piece cannot be built. With `edges_of` only the
    edges and corners that touch one of those faces get wedges and cells (an edge between two faces that keep
    the uniform pair is in the uniform solid)."""
    su = _su()
    parts = []
    edges_of = members if edges_of is None else edges_of
    for s in (1, -1):
        for k in sorted(members):
            if radius[s][k] > 0:
                parts.append(su._slab(faces[k].copy(), s * radius[s][k]))
        gaps = []
        for i, j, e in shared:
            if (i not in members and j not in members) or (i not in edges_of and j not in edges_of)                     or not su._convex(faces[i], faces[j], e, s):
                continue
            gaps.append((i, j, e, float(s)))
            ri = radius[s][i] if i in members else 0.0
            rj = radius[s][j] if j in members else 0.0
            if i in members and j in members:
                parts += _wedges(faces[i], faces[j], e, ri, rj, s, stations, tolerance, (i, j))
            else:
                mine, other, r = (i, j, ri) if i in members else (j, i, rj)
                if r > 0:
                    try:
                        half = _sector(faces[mine], faces[other], e, r, s, stations)
                    except su.SurfaceUtilityError:
                        raise
                    except Exception as exc:  # noqa: BLE001 - OCCT raises plain messages from lofts
                        raise _wedge_error((mine, other), e, exc) from None
                    if half is not None:
                        parts.append(half)
        for point, _d, ring in _rings(faces, gaps):
            if not (set(ring) & members) or not (set(ring) & edges_of):
                continue
            radii = [radius[s][k] if k in members else 0.0 for k in ring]
            normals = [su._normal(faces[k], point) * s for k in ring]
            if len(_distinct(normals)) < 3 or not any(r > 0 for r in radii):
                continue
            if all(k in members for k in ring) and len({round(r, 9) for r in radii}) == 1:
                blend = vertex_blend(point, normals, s * radii[0])
                if blend is None:
                    raise su.SurfaceUtilityError(f"the corner blend at ({point.x:.4g}, {point.y:.4g}, "
                                                 f"{point.z:.4g}) could not be built")
                parts.append(blend)
            else:
                parts += _cell_blends(point, normals, radii, s)
    return parts


def _thicken_local(faces, shared, offsets, reach, plan, tolerance, reverse, flipped, split, started, end):
    """(solid, report): the uniform solid of the whole skin with the faces that differ rebuilt at their own offsets.

    solid = (uniform - pieces of the reduced faces at the uniform reach) + pieces of the changed faces and their
    neighbours at their own reach. Only the faces round those pieces are judged again (the rest is the uniform
    solid, verified by its own thicken)."""
    su = _su()
    _, Part = _foamcad()
    base, changed, reduced = plan["base"], plan["changed"], plan["reduced"]
    members = changed  # their neighbours keep the uniform solid's own pieces (coincident skins fuse badly)
    own = {s: {k: reach[s][k][1] for k in members} for s in (1, -1)}
    uniform = {s: {k: plan["dreach"][s] for k in reduced} for s in (1, -1)}
    overlap = 0.0
    for s in (1, -1):
        for i, j, e in shared:
            r = min(reach[s][i][1], reach[s][j][1])
            if r > 0 and (i in changed or j in changed) and not su._convex(faces[i], faces[j], e, s):
                overlap += sector_volume(faces[i], faces[j], e, s * r)
    source = Part.Compound(faces)
    skins = {d for o1, o2 in offsets for d in (o1, -o2) if d != 0}
    floor = min(abs(d) for d in skins)
    n_edges = sum(1 for i, j, _e in shared if i in changed or j in changed)
    last = None
    for fuzzy, stations in LADDER:
        if not n_edges and stations > LADDER[0][1]:
            continue
        cutters = []
        try:
            added = _own_pieces(faces, shared, members, own, stations, tolerance)
            kept = base
            if reduced:
                cutters = _own_pieces(faces, shared, reduced, uniform, stations, tolerance)
                kept = (base.cut(cutters, fuzzy) if fuzzy else base.cut(cutters)).removeSplitter()
                if kept.isNull() or not kept.isValid() or len(kept.Solids) != 1:
                    raise su.SurfaceUtilityError(f"removing the reduced faces' material left {len(kept.Solids)} "
                                                 f"solids (valid: {kept.isValid()})")
                # the adaptive volume: Shape.Volume of offset B-spline surfaces is off by 2e-5 or more (BUG-287)
                cut_volume = sum(reliable_volume(c)[0] for c in cutters)
                base_volume = reliable_volume(base)[0]
                if base_volume - reliable_volume(kept)[0] > cut_volume * (1 + su.LOST_FRACTION) + VOLUME_SLACK * base_volume:
                    raise su.SurfaceUtilityError("removing the reduced faces' material took more than the pieces hold")
            result, lost = _fuse([kept] + added, fuzzy, end, overlap, keep_first=True)
        except su.SurfaceUtilityError as exc:
            last = str(exc)
            continue
        except Exception as exc:  # noqa: BLE001 - OCCT raises plain messages from lofts and booleans
            last = " ".join(str(exc).split()) or type(exc).__name__
            continue
        focus = _focus(added + cutters, tolerance)
        far, err_back = _skin_error(result, faces, offsets, source, floor, tolerance, focus)
        err = max(err_back, _boundary_error(result, faces, offsets, source, tolerance, focus))
        if err > tolerance:
            last = f"the far skin is {err:.4g} mm off its face's offset"
            continue
        solid = result.Solids[0]
        volume, raw = reliable_volume(solid)
        return solid, {"method": "uniform_and_local", "transition": "step", "faces": len(faces),
                       "uniform_faces": len(faces) - len(changed), "rebuilt_faces": len(members),
                       "uniform_seconds": plan["info"].get("seconds"),
                       "flipped_faces": flipped, "wedges": n_edges, "vertex_blends": 0,
                       "transition_edges": sum(1 for i, j, _e in shared if offsets[i] != offsets[j]),
                       "stations": stations, "fuzzy": fuzzy, "volume_mm3": volume, "raw_volume_mm3": raw,
                       "edge_splits": split, "far_faces": far, "far_skin_error_mm": err, "lost_fraction": lost,
                       "tolerance_mm": tolerance, "reverse": reverse, "attempts": [],
                       "seconds": round(time.perf_counter() - started, 3),
                       "face_offsets_mm": [list(o) for o in offsets],
                       "sides": "walls ruled along the surface normals at the free boundary"}
    raise su.SurfaceUtilityError(f"no thickened solid verified ({last})")


def _cell_rays(normals, k):
    """The rays (unit vectors, in order) bounding cell k of the angular Voronoi partition of the cone of the
    ring `normals`: the directions in the cone nearer (by angle) to normals[k] than to any other normal.

    The cone is cut by the planes x.(n_k - n_j) = 0, the bisectors of the normals (the planes the step walls
    of the edge wedges lie in). Done on the polygon where the cone meets the plane x.mean = 1."""
    FoamApp, _ = _foamcad()
    mean = FoamApp.Vector()
    for n in normals:
        mean += n
    mean.normalize()
    poly = [n * (1.0 / n.dot(mean)) for n in normals]
    for j, nj in enumerate(normals):
        if j == k:
            continue
        w = normals[k] - nj
        if w.Length < 1e-9:
            continue
        h = [p.dot(w) for p in poly]
        clipped = []
        for a in range(len(poly)):
            b = (a + 1) % len(poly)
            if h[a] >= 0:
                clipped.append(poly[a])
            if (h[a] > 0 > h[b]) or (h[a] < 0 < h[b]):
                clipped.append(poly[a] + (poly[b] - poly[a]) * (h[a] / (h[a] - h[b])))
        poly = clipped
        if len(poly) < 3:
            return []
    rays = []
    for p in poly:
        p = FoamApp.Vector(p)
        p.normalize()
        rays.append(p)
    return _distinct(rays)


def _cell_blends(point, normals, radii, s):
    """The corner pieces of a ring whose faces reach different distances `radii` (one per ring face, 0 = no
    material): face k's piece is the spherical sector of radius radii[k] over its Voronoi cell of the cone of
    normals, so every point of the corner keeps its own face's offset and the pieces meet in planar step walls
    on the bisectors (the same walls as the edge wedges' halves). Raises SurfaceUtilityError if one is not built."""
    su = _su()
    FoamApp, Part = _foamcad()
    pieces = []
    for k, r in enumerate(radii):
        if r <= 0:
            continue
        rays = _cell_rays(normals, k)
        piece = None
        if len(rays) >= 3:
            cone = _cone(point, rays, r)
            if cone is not None:
                axis = FoamApp.Vector()
                for ray in rays:
                    axis += ray
                axis.normalize()
                piece = Part.makeSphere(r, point, axis * -1.0).common(cone)
        if piece is None or piece.isNull() or not piece.Solids or piece.Volume <= 0:
            raise su.SurfaceUtilityError(f"the corner piece of ring face {k + 1} at ({point.x:.4g}, {point.y:.4g}, "
                                         f"{point.z:.4g}) could not be built")
        pieces.append(piece.Solids[0])
    return pieces


def _blends(faces, shared, reach, s, tolerance):
    """({'outer': [solids], 'inner': [solids]}, ring count) for the convex corners on side s.

    A ring of convex edges around a vertex is blended with the one radius its faces share (outer b, inner a).
    Faces of a ring that reach differently get a piece each, a sector of their own radius over their cell of
    the normal cone (`_cell_blends`)."""
    su = _su()
    gaps = [(i, j, e, float(s)) for i, j, e in shared if su._convex(faces[i], faces[j], e, s)]
    out = {"outer": [], "inner": []}
    rings = _rings(faces, gaps)
    for point, _d, ring in rings:
        pairs = {reach[s][k] for k in ring}
        normals = [su._normal(faces[k], point) * s for k in ring]
        unequal = len({round(a, 9) for a, _ in pairs}) > 1 or len({round(b, 9) for _, b in pairs}) > 1
        for key, which in (("outer", 1), ("inner", 0)):
            radii = [reach[s][k][which] for k in ring]
            if not any(r > 0 for r in radii):
                continue
            if unequal and len({round(r, 9) for r in radii}) > 1:
                if len(_distinct(normals)) < 3:
                    continue  # the ring's normals are one direction: the edge wedges fill it
                out[key] += _cell_blends(point, normals, radii, s)
                continue
            blend = vertex_blend(point, normals, s * radii[0])
            if blend is None and len(_distinct(normals)) >= 3:
                raise su.SurfaceUtilityError(f"the corner blend at ({point.x:.4g}, {point.y:.4g}, "
                                             f"{point.z:.4g}) could not be built")
            if blend is not None:
                out[key].append(blend)
    return out, len(rings)


def thicken_per_face(faces, shared, offsets, tolerance, reverse=False, flipped=0, split=0):
    """(solid, report): oriented, connected `faces` thickened, face i spanning [-offsets[i][1], +offsets[i][0]].

    `offsets` is parallel to `faces`: one (offset1, offset2) per face; `shared` is check_faces' result. Raises
    SurfaceUtilityError when the input is refused or no verified solid results."""
    su = _su()
    _, Part = _foamcad()
    started = time.perf_counter()
    end = clock() + TIME_BUDGET_S  # CPU time (BUG-331); `started` is wall-clock, for the report
    if len(offsets) != len(faces):
        raise su.SurfaceUtilityError(f"{len(offsets)} face offsets for {len(faces)} faces")
    for k, (o1, o2) in enumerate(offsets):
        if o1 + o2 <= tolerance:
            raise input_error(su.SurfaceUtilityError(f"face {k + 1}: offset1 + offset2 = {o1 + o2:g} mm must exceed the "
                                         f"tolerance {tolerance:g} mm"))
        problem = su._fold_problem([faces[k]], -o2, o1)
        if problem:
            raise input_error(su.SurfaceUtilityError(f"face {k + 1}: {problem}"))
    problem = connect_problem(shared, offsets, tolerance)
    if problem:
        raise input_error(su.SurfaceUtilityError(problem))
    source = Part.Compound(faces)
    reach = {s: [side_reach(o1, o2, s) for o1, o2 in offsets] for s in (1, -1)}
    why = []
    local = _uniform_plan(faces, shared, offsets, tolerance, why)
    if local is not None:
        return _thicken_local(faces, shared, offsets, reach, local, tolerance, reverse, flipped, split, started, end)
    slabs = {}
    for s in (1, -1):
        for k, f in enumerate(faces):
            a, b = reach[s][k]
            if b > 0:
                slabs[("b", s, k)] = su._slab(f.copy(), s * b)
            if a > 0:
                slabs[("a", s, k)] = su._slab(f.copy(), s * a)
    gaps = {s: [(i, j, e) for i, j, e in shared if su._convex(faces[i], faces[j], e, s)] for s in (1, -1)}
    # the slabs of two faces overlap at a concave edge: the estimate bounds what the fuse of the parts may lose
    overlap = 0.0
    for s in (1, -1):
        convex = {id(e) for _i, _j, e in gaps[s]}
        for i, j, e in shared:
            r = min(reach[s][i][1], reach[s][j][1])
            if r > 0 and id(e) not in convex:
                overlap += sector_volume(faces[i], faces[j], e, s * r)
    transitions = [e for i, j, e in shared
                   if any(abs(x - y) > STEP_EPS for s in (1, -1) for x, y in zip(reach[s][i], reach[s][j]))]
    blends, rings = {1: None, -1: None}, 0
    for s in (1, -1):
        blends[s], n = _blends(faces, shared, reach, s, tolerance)
        rings += n
    has_inner = any(a > 0 for s in (1, -1) for a, _ in reach[s])
    n_gaps = sum(1 for s in (1, -1) for i, j, _ in gaps[s] if reach[s][i][1] > 0 or reach[s][j][1] > 0)
    skins = {d for o1, o2 in offsets for d in (o1, -o2) if d != 0}
    floor = min(abs(d) for d in skins)
    last = None
    for fuzzy, stations in LADDER:
        if not n_gaps and stations > LADDER[0][1]:
            continue
        try:
            outer, inner = {1: [], -1: []}, {1: [], -1: []}
            for s in (1, -1):
                outer[s] = [v for (kind, ss, _k), v in slabs.items() if kind == "b" and ss == s] + blends[s]["outer"]
                inner[s] = [v for (kind, ss, _k), v in slabs.items() if kind == "a" and ss == s] + blends[s]["inner"]
                for i, j, e in gaps[s]:
                    outer[s] += _wedges(faces[i], faces[j], e, reach[s][i][1], reach[s][j][1], s, stations, tolerance,
                                           (i, j))
                    inner[s] += _wedges(faces[i], faces[j], e, reach[s][i][0], reach[s][j][0], s, stations, tolerance,
                                           (i, j))
            if not has_inner:
                result, lost = _fuse([p for s in (1, -1) for p in outer[s]], fuzzy, end, overlap)
            else:
                sides, lost = [], 0.0
                for s in (1, -1):
                    if not outer[s]:
                        continue
                    solid_s, l1 = _fuse(outer[s], fuzzy, end, overlap)
                    lost = max(lost, l1)
                    if inner[s]:
                        hollow, _ = _fuse(inner[s], fuzzy, end, overlap)
                        solid_s, l2 = _cut(solid_s, hollow, fuzzy)
                        lost = max(lost, l2)
                    sides.append(solid_s)
                result, l3 = _fuse(sides, fuzzy, end, overlap)
                lost = max(lost, l3)
        except su.SurfaceUtilityError as exc:
            last = str(exc)
            continue
        except Exception as exc:  # noqa: BLE001 - OCCT raises plain messages from lofts and booleans
            last = " ".join(str(exc).split()) or type(exc).__name__
            continue
        far, err_back = _skin_error(result, faces, offsets, source, floor, tolerance)
        err = max(err_back, _boundary_error(result, faces, offsets, source, tolerance))
        if err > tolerance:
            last = f"the far skin is {err:.4g} mm off its face's offset"
            continue
        solid = result.Solids[0]
        volume, raw = reliable_volume(solid)
        return solid, {"method": "slabs_and_steps", "transition": "step", "faces": len(faces),
                       "flipped_faces": flipped, "wedges": n_gaps, "vertex_blends": rings,
                       "transition_edges": len(transitions), "stations": stations if n_gaps else None,
                       "fuzzy": fuzzy, "volume_mm3": volume, "raw_volume_mm3": raw, "edge_splits": split,
                       "far_faces": far, "far_skin_error_mm": err, "lost_fraction": lost,
                       "tolerance_mm": tolerance, "reverse": reverse, "attempts": [],
                       "seconds": round(time.perf_counter() - started, 3),
                       "face_offsets_mm": [list(o) for o in offsets],
                       "sides": "walls ruled along the surface normals at the free boundary", **({"local_route_dropped": why[0]} if why else {})}
    if why:
        last = f"{last}; the local route's uniform thicken of the whole skin had failed first ({why[0]})"
    raise su.SurfaceUtilityError(f"no thickened solid verified ({last})")
