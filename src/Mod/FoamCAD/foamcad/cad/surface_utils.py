# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-25: surface utilities -- extend, trim/split, offset and thicken.

Spike SM-25a (Plan/artifacts/surface-modeling-20261001/sm25a/DECISION.md)
measured the native routes and chose:

- ``CAD.SURFACE.EXTEND``: an in-house natural extension across one boundary
  edge that is an iso line of the face, by a length. Analytic surfaces keep
  their surface over a wider range; a B-spline's end span is continued by
  de Casteljau extrapolation of its homogeneous poles (exact: the original
  face is unchanged and holes are kept). Stock ``Surface::Extend`` moved the
  original by up to 0.089 mm and dropped holes.
- ``CAD.SURFACE.TRIM``: BOPTools split (exact), then keep or discard pieces
  by picked points; without points every piece is kept (a split).
- ``CAD.SURFACE.OFFSET``: the OCCT skin offset, verified by sampling; when it
  fails (it was 1.5-2.9 mm wrong on some shells) the far skin of the THICKEN
  solid; refused when neither verifies.
- ``CAD.SURFACE.THICKEN``: each face thickened alone (exact), a circular
  sector wedge on every shared edge that is convex on the thickened side,
  fused with a fuzzy-value ladder. A result is accepted only as one valid
  solid that contains every part and whose far skin lies at the thickness.
  ``Part::Thickness`` returned null on every open face and shell; OCCT's own
  fill failed on every shell.

Every result is a FeaturePython with links, so editing a source recomputes it
and re-runs the verification. The pure helpers at the top have no FoamCAD
dependency and are unit-tested.
"""

from __future__ import annotations

import json
import math

from ..facade.envelope import OperationArtifact
from ..facade.params import input_error
from .face_links import followed, keyed, remember
from .handlers import GeometryError, HandlerContext, _doc, _object, _recompute, _record
from .thicken_result import RESULTS, _combine_with_target, _replaced, _result_target, result_options  # noqa: F401 - RESULTS: the spec enum source
from .thicken_faces import face_offsets_option, resolve_face_offsets, thicken_per_face, varies
from .thicken_topology import as_solid, split_c0
from .thicken_finish import finish_report
from .thicken_robust import LADDER, ThickenFailed, check_skin, reliable_volume, split_long_edges, thicken_faces
from .units import UnitError, to_mm

OPS = {"extend": "CAD.SURFACE.EXTEND", "trim": "CAD.SURFACE.TRIM",
       "offset": "CAD.SURFACE.OFFSET", "thicken": "CAD.SURFACE.THICKEN"}
SIDES = ("normal", "reverse", "symmetric")
#: B3 (SF-5): how Extend continues a face: the surface itself, a G1 strip, a G2 strip, or natural with a G2 fallback.
EXTEND_MODES = ("natural", "tangent", "curvature", "auto")
#: Boundary walls of THICKEN (T4): ruled along the normals, or flush in the plane perpendicular to wall_direction.
WALLS = ("normal", "direction")
#: How far from a face's parameter bounds the curvature samples start (fraction of the range).
FOLD_INSET = 0.005
#: The boundary samples of the fold check lie this fraction of the range inside the face, and the grid
#: (cells per side) and local-descent budget that refine them (the tightest radius is often on the boundary).
FOLD_EDGE = 1e-6
FOLD_REFINE_GRID = 16
FOLD_REFINE_STEPS = 40
FOLD_SEEDS = 3
FOLD_ANALYTIC = ("Part::GeomCylinder", "Part::GeomSphere", "Part::GeomTorus", "Part::GeomCone")
#: Offset/thickness verification: largest |distance - thickness| on the far skin.
DEFAULT_TOLERANCE_MM = 0.01
#: A cut part may differ from its ideal by at most this fraction of its volume.
LOST_FRACTION = 1e-6
#: A keep/discard point must lie this close to the target.
PICK_MM = 1.0
#: Relative parameter tolerance for "this edge is the iso line at the bound".
ISO_TOL = 1e-6
SAMPLES = 6


class SurfaceUtilityError(ValueError):
    """The utility cannot build or verify its result; the message says why."""


# ------------------------------------------------------------------ pure helpers


def extrapolate_row(poles, t):
    """Bezier poles over [0, t] of the polynomial whose Bezier poles over [0, 1] are `poles`.

    `poles` are homogeneous points (x*w, y*w, z*w, w). The left part of a de
    Casteljau subdivision at t is the Bezier of [0, t]; for t > 1 that is an
    exact continuation of the polynomial.
    """
    pts = [list(p) for p in poles]
    left = [pts[0][:]]
    while len(pts) > 1:
        pts = [[a + t * (b - a) for a, b in zip(p, q)] for p, q in zip(pts, pts[1:])]
        left.append(pts[0][:])
    return left


def solve_increasing(fn, target, first_guess, iterations=60):
    """x > 0 with fn(x) = target for an increasing fn(0) = 0, by bracketing and bisection."""
    lo, hi = 0.0, max(first_guess, 1e-12)
    for _ in range(60):
        if fn(hi) >= target:
            break
        lo, hi = hi, hi * 2
    else:
        raise SurfaceUtilityError(f"no parameter gives an extension of {target} mm")
    for _ in range(iterations):
        mid = (lo + hi) / 2
        if fn(mid) < target:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def side_distances(thickness, side):
    """Signed offset distances whose slabs make up the thickened solid."""
    return {"normal": (thickness,), "reverse": (-thickness,),
            "symmetric": (thickness / 2, -thickness / 2)}[side]


def legacy_offsets(thickness, side):
    """(offset1, offset2, reverse) for the legacy `thickness` + `side` pair.

    normal -> (t, 0, False); reverse -> (t, 0, True); symmetric -> (t/2, t/2, False).
    """
    if side == "symmetric":
        return thickness / 2, thickness / 2, False
    return thickness, 0.0, side == "reverse"


def skin_positions(offset1, offset2):
    """(hi, lo): where the two skins lie along the first face's (reversed) normal."""
    return offset1, -offset2


def side_mode(offset1, offset2):
    """'both' (the solid straddles the surface or touches it), 'positive' or 'negative' (one side only)."""
    hi, lo = skin_positions(offset1, offset2)
    if lo <= 0 <= hi:
        return "both"
    return "positive" if lo > 0 else "negative"


def quad_roots(j0, b, c):
    """Real roots of c s^2 + b s + j0 = 0 (a linear or constant J gives at most one)."""
    if abs(c) <= 1e-14 * max(abs(b), abs(j0), 1e-300):
        return [-j0 / b] if abs(b) > 1e-300 else []
    disc = b * b - 4 * c * j0
    if disc < 0:
        return []
    root = math.sqrt(disc)
    return [(-b - root) / (2 * c), (-b + root) / (2 * c)]


def components(pairs, count):
    """Connected groups of `count` faces joined by the (i, j) shared-edge `pairs`."""
    parent = list(range(count))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, j in pairs:
        parent[root(i)] = root(j)
    return len({root(i) for i in range(count)})


def orientation_flips(count, relations):
    """Faces to reverse so every shared edge is traversed in opposite directions, or None.

    `relations` are (i, j, same) for each shared edge: `same` is True when faces i and j
    traverse the edge in the same direction as stored (inconsistent orientation). Face 0
    keeps its orientation; each other face is decided by walking the shared edges from it.
    Returns the set of face indices to flip, or None when the faces are non-orientable
    (a closed walk that needs an odd number of flips, as on a Moebius strip).
    """
    adj = {i: [] for i in range(count)}
    for i, j, same in relations:
        adj[i].append((j, bool(same)))
        adj[j].append((i, bool(same)))
    flip = {0: False}
    todo = [0]
    while todo:
        i = todo.pop()
        for j, same in adj[i]:
            want = flip[i] != same
            if j not in flip:
                flip[j] = want
                todo.append(j)
            elif flip[j] != want:
                return None
    return {i for i, f in flip.items() if f}


def _length(params, key, op, default=None, positive=True, signed=False):
    if key not in params:
        if default is None:
            raise GeometryError(f"{op}: {key} is required (a length such as '5 mm')")
        return default
    try:
        value = to_mm(params[key])
    except UnitError as exc:
        raise GeometryError(f"{op}: {key}: {exc}") from None
    if signed:
        if value == 0:
            raise GeometryError(f"{op}: {key} must not be zero")
    elif positive and value <= 0:
        raise GeometryError(f"{op}: {key} must be positive; got {value} mm")
    return value


def _vector(raw, key, op):
    if not isinstance(raw, (list, tuple)) or len(raw) != 3 or not all(
            isinstance(v, (int, float)) and not isinstance(v, bool) for v in raw):
        raise GeometryError(f"{op}: {key} must be a direction [x, y, z]; got {raw!r}")
    if not any(raw):
        raise GeometryError(f"{op}: {key} must not be the zero vector")
    return tuple(float(v) for v in raw)


def _points(raw, key, op):
    if not isinstance(raw, (list, tuple)) or not raw:
        raise GeometryError(f"{op}: {key} must list [x, y, z] points of lengths")
    out = []
    for p in raw:
        if not isinstance(p, (list, tuple)) or len(p) != 3:
            raise GeometryError(f"{op}: every entry of {key} must be an [x, y, z] point of lengths")
        try:
            out.append(tuple(to_mm(c) for c in p))
        except UnitError as exc:
            raise GeometryError(f"{op}: {key}: {exc}") from None
    return out


def _signed_length(params, key, op):
    """A length that may be zero or negative (an offset)."""
    try:
        return to_mm(params[key])
    except UnitError as exc:
        raise GeometryError(f"{op}: {key}: {exc}") from None


def thicken_options(params) -> dict:
    """Parse CAD.SURFACE.THICKEN: offset1 / offset2 / reverse, or the legacy thickness / side.

    Exactly one of `thickness` and `offset1`; `side` only with `thickness`; `offset2` and
    `reverse` only with `offset1`. The solid must be thicker than the tolerance
    (offset1 + offset2 > tolerance); either offset may be negative.
    """
    op = OPS["thicken"]
    params = {k: v for k, v in params.items() if v is not None}  # None is absent (round-3 NEW-11)
    has = {k: k in params for k in ("thickness", "side", "offset1", "offset2", "reverse")}
    if has["thickness"] and has["offset1"]:
        raise GeometryError(f"{op}: give offset1 (First Offset) or the legacy thickness, not both")
    if not has["thickness"] and not has["offset1"]:
        raise GeometryError(f"{op}: offset1 is required (First Offset, a length such as '2 mm'; "
                            f"offset2 is the other side)")
    if has["side"] and not has["thickness"]:
        raise GeometryError(f"{op}: side goes with the legacy thickness; with offset1 use offset2 "
                            f"and reverse")
    if (has["offset2"] or has["reverse"]) and not has["offset1"]:
        raise GeometryError(f"{op}: offset2 and reverse go with offset1, not with the legacy thickness; "
                            f"use side for thickness")
    tolerance = _length(params, "tolerance", op, DEFAULT_TOLERANCE_MM)
    walls = str(params.get("walls", "normal")).lower()
    if walls not in WALLS:
        raise GeometryError(f"{op}: walls must be one of {', '.join(WALLS)}; got {params.get('walls')!r}")
    wall_direction = None
    if walls == "direction":
        if "wall_direction" not in params:
            raise GeometryError(f"{op}: walls=direction needs wall_direction (X, Y, Z or [x, y, z]: the normal of "
                                f"the plane the free boundary lies in; for a half model, the symmetry plane's normal)")
        from .features import _place_axis  # noqa: PLC0415 - the parser of CAD.CURVE.PROJECT.direction
        v = _place_axis(params["wall_direction"])
        wall_direction = (v.x, v.y, v.z)
    elif "wall_direction" in params:
        raise GeometryError(f"{op}: wall_direction goes with walls=direction")
    if has["thickness"]:
        thickness = _length(params, "thickness", op)
        side = str(params.get("side", "normal")).lower()
        if side not in SIDES:
            raise GeometryError(f"{op}: side must be one of {', '.join(SIDES)}; got {params.get('side')!r}")
        offset1, offset2, reverse = legacy_offsets(thickness, side)
    else:
        thickness, side = None, None
        offset1 = _signed_length(params, "offset1", op)
        offset2 = _signed_length(params, "offset2", op) if has["offset2"] else 0.0
        reverse = params.get("reverse", False)
        if not isinstance(reverse, bool):
            raise GeometryError(f"{op}: reverse must be true or false; got {reverse!r}")
    if offset1 + offset2 <= tolerance:
        raise GeometryError(f"{op}: the solid must be thicker than the tolerance: offset1 + offset2 = "
                            f"{offset1 + offset2:g} mm, tolerance {tolerance:g} mm")
    face_offsets = None
    if "face_offsets" in params:  # T6: the faces it does not list take offset1 / offset2 or the legacy thickness
        face_offsets = face_offsets_option(params["face_offsets"], tolerance)
    return {"offset1": offset1, "offset2": offset2, "reverse": reverse, "tolerance": tolerance,
            "thickness": thickness, "side": side, "walls": walls, "wall_direction": wall_direction,
            "face_offsets": face_offsets}


def offset_options(params) -> dict:
    op = OPS["offset"]
    out = {"distance": _length(params, "distance", op, signed=True),
           "tolerance": _length(params, "tolerance", op, DEFAULT_TOLERANCE_MM)}
    raw = params.get("face_distances")
    if raw is not None:
        if not isinstance(raw, dict) or not raw:
            raise GeometryError(f"{op}: face_distances is a mapping 'Obj.FaceN' -> signed distance")
        mapping = {}
        for key, value in raw.items():
            try:
                mapping[str(key)] = float(value)
            except (TypeError, ValueError):
                raise GeometryError(f"{op}: face_distances[{key}] must be a number; got {value!r}") from None
        out["face_distances"] = mapping
    return out


def trim_options(params) -> dict:
    op = OPS["trim"]
    if "keep" in params and "discard" in params:
        raise GeometryError(f"{op}: give keep or discard points, not both")
    mode, points = "split", []
    for key in ("keep", "discard"):
        if key in params:
            mode, points = key, _points(params[key], key, op)
    direction = _vector(params["direction"], "direction", op) if "direction" in params else None
    return {"mode": mode, "points": points, "direction": direction, "mutual": bool(params.get("mutual", False)),
            "world": _world(params, op)}


def _world(params, op) -> bool:
    """BUG-2491: ``frame="world"``: the numbers are world ones and every input shape is taken to the world."""
    from .partdesign import frame_option  # noqa: PLC0415

    return frame_option(params, op)


# ------------------------------------------------------------------ kernel side


def _foamcad():
    import FoamApp  # noqa: PLC0415 - kernel side only
    import Part  # noqa: PLC0415
    return FoamApp, Part


def _copies(faces):
    """Deep copies of `faces` that still share their common edges (copied together as one compound).

    OCCT raises the tolerances of the shapes it is given (offsetting, sewing, fixing), so no
    operation here ever sees a source shape itself (BUG-282).
    """
    _, Part = _foamcad()
    return list(Part.Compound(list(faces)).copy().Faces)


def _samples(face, n=SAMPLES):
    """Points inside `face` on an n x n UV grid."""
    u0, u1, v0, v1 = face.ParameterRange
    pts = []
    for i in range(n):
        for j in range(n):
            u = u0 + (u1 - u0) * (i + 0.5) / n
            v = v0 + (v1 - v0) * (j + 0.5) / n
            if face.isPartOfDomain(u, v):
                pts.append(face.Surface.value(u, v))
    return pts


def _min_radius(faces):
    """Smallest sampled radius of principal curvature over `faces` (None when all flat)."""
    smallest = None
    for f in faces:
        for p in _samples(f, 5):
            try:
                u, v = f.Surface.parameter(p)
                k = max(abs(c) for c in f.curvatureAt(u, v))
            except Exception:  # noqa: BLE001 - a singular point has no curvature to report
                continue
            if k > 1e-12 and (smallest is None or 1 / k < smallest):
                smallest = 1 / k
    return smallest


def _edge_owners(faces):
    """{edge hash: [(face index, edge)]} over `faces` (edges shared by identity)."""
    owners = {}
    for i, f in enumerate(faces):
        for e in f.Edges:
            if e.isClosed() and e.Length < 1e-9:
                continue  # degenerate (a pole)
            owners.setdefault(e.hashCode(), []).append((i, e))
    return owners


def check_faces(faces):
    """Refuse non-manifold edges and disconnected selections; returns the shared-edge pairs."""
    owners = _edge_owners(faces)
    shared = []
    for items in owners.values():
        idx = sorted({i for i, _ in items})
        if len(idx) > 2:
            raise SurfaceUtilityError(f"an edge is shared by {len(idx)} faces (non-manifold); "
                                      f"split the selection so every edge bounds at most two faces")
        if len(idx) == 2:
            shared.append((idx[0], idx[1], items[0][1]))
    groups = components([(i, j) for i, j, _ in shared], len(faces))
    if groups != 1:
        raise SurfaceUtilityError(f"the faces form {groups} separate pieces; sew them into one "
                                  f"shell first (CAD.SURFACE.SEW) or run the op once per piece")
    return shared


def unify_orientation(faces):
    """(faces, flipped): `faces` with every orientation made to agree with the first face.

    The faces are walked from the first one across shared edges; a face whose shared edge
    runs the same way in its neighbour is reversed (a copy; the sources are untouched).
    Requires the connected, manifold selection that check_faces accepts.
    """
    relations = []
    for items in _edge_owners(faces).values():
        by_face = {}
        for i, e in items:
            by_face.setdefault(i, []).append(e)
        idx = sorted(by_face)
        if len(idx) == 2 and all(len(by_face[i]) == 1 for i in idx):
            a, b = by_face[idx[0]][0], by_face[idx[1]][0]
            relations.append((idx[0], idx[1], a.Orientation == b.Orientation))
    flips = orientation_flips(len(faces), relations)
    if flips is None:
        raise SurfaceUtilityError("the faces cannot all face one side (non-orientable, like a Moebius "
                                  "strip); select a part of it that can be given one normal direction")
    return [f.reversed() if i in flips else f for i, f in enumerate(faces)], len(flips)


def _normal(face, point):
    u, v = face.Surface.parameter(point)
    n = face.Surface.normal(u, v)
    return n if face.Orientation == "Forward" else n * -1


def _into(face, edge, point):
    """Unit direction at `point` on `edge`, in `face`'s tangent plane, pointing into the face."""
    t = edge.tangentAt(edge.Curve.parameter(point))
    d = _normal(face, point).cross(t)
    d.normalize()
    probe = 1e-3
    _, Part = _foamcad()
    if face.distToShape(Part.Vertex(point + d * probe))[0] > face.distToShape(Part.Vertex(point - d * probe))[0]:
        d = d * -1
    return d


def _slab(face, d):
    try:
        slab = face.makeOffsetShape(d, 1e-7, False, False, 0, 0, True)
    except Exception as exc:  # noqa: BLE001 - OCCT reports a failed offset by raising
        slab, why = None, str(exc)
    else:
        why = "invalid result"
    if slab is not None and not slab.isNull() and slab.isValid():
        slab = as_solid(slab) or slab  # a face with a pole comes back as a closed shell (BUG-308)
    if slab is None or slab.isNull() or not slab.isValid() or len(slab.Solids) != 1:
        radius = _min_radius([face])
        if radius and abs(d) >= radius:
            hint = (f"; the smallest radius of curvature on the face is {radius:.4g} mm, and an offset "
                    f"past it on the concave side folds over")
        else:
            hint = (f"; the offset is smaller than the smallest radius of curvature "
                    f"({radius:.4g} mm), so this is not a fold" if radius else "")
            if face.Surface.TypeId == "Part::GeomBSplineSurface" and (
                    face.Surface.isUClosed() or face.Surface.isVClosed()):
                hint += ("; OCCT cannot offset this closed B-spline surface even after it was cut along its "
                         "C0 knot lines; split it into faces and thicken them together")
        raise SurfaceUtilityError(f"offsetting a face by {d + 0.0:g} mm failed ({why}){hint}")
    return slab.Solids[0]


def _wedge(f1, f2, edge, d, stations):
    """Sector solid of radius |d| around `edge`, from f1's normal to f2's, lofted through stations."""
    FoamApp, Part = _foamcad()
    s = 1.0 if d > 0 else -1.0
    profiles = []
    for k in range(stations):
        p = edge.valueAt(edge.FirstParameter + (edge.LastParameter - edge.FirstParameter) * k / (stations - 1))
        n1, n2 = _normal(f1, p) * s, _normal(f2, p) * s
        mid = n1 + n2
        if mid.Length < 1e-9:
            raise SurfaceUtilityError("the faces fold back onto each other at a shared edge")
        mid.normalize()
        a, b, c = p + n1 * abs(d), p + mid * abs(d), p + n2 * abs(d)
        profiles.append(Part.Wire([Part.LineSegment(p, a).toShape(), Part.Arc(a, b, c).toShape(),
                                   Part.LineSegment(c, p).toShape()]))
    return Part.makeLoft(profiles, True, False)


def _convex(f1, f2, edge, d):
    """True when the slabs of f1 and f2 leave a gap at `edge` on the side of `d`."""
    p = edge.valueAt((edge.FirstParameter + edge.LastParameter) / 2)
    s = 1.0 if d > 0 else -1.0
    return s * _normal(f1, p).dot(_into(f2, edge, p)) < -1e-9


def _face_points(face):
    """Sample points inside `face`; a denser grid when a narrow or L-shaped face misses the coarse one."""
    for n in (4, 12, 32):
        pts = _samples(face, n)
        if pts:
            return pts
    return []


def _far_faces(result, source, expected, max_spread=None):
    """[(face, distances)] for faces of `result` lying wholly farther than min(expected)/2 from `source`.

    `expected` is one distance or several (one per skin). With `max_spread`, a face whose
    distances vary by more than that is a boundary wall between two skins, not a skin.
    """
    _, Part = _foamcad()
    floor = min(expected) if isinstance(expected, (tuple, list)) else expected
    out = []
    for f in result.Faces:
        dists = [source.distToShape(Part.Vertex(p))[0] for p in _face_points(f)]
        if not dists or min(dists) <= floor / 2:
            continue
        if max_spread is not None and max(dists) - min(dists) > max_spread:
            continue
        out.append((f, dists))
    return out


def _far_error(result, source, expected, max_spread=None):
    """(far faces, largest distance of a far-skin sample from its nearest expected skin distance)."""
    far = _far_faces(result, source, expected, max_spread)
    skins = list(expected) if isinstance(expected, (tuple, list)) else [expected]
    return len(far), max((min(abs(x - e) for e in skins) for _, d in far for x in d), default=0.0)


def _forward_error(result, faces, source, skins):
    """Largest distance from a point offset off the source to the result's boundary.

    For each sample of each source face and each skin position s, p + s*n must lie on the result's
    boundary (skipped where another part of the source is nearer than |s|: the skin is cut away there).
    """
    _, Part = _foamcad()
    boundary = Part.Compound(result.Faces)
    worst = 0.0
    for f in faces:
        for p in _samples(f, 3):
            n = _normal(f, p)
            for s in skins:
                q = p + n * s
                if source.distToShape(Part.Vertex(q))[0] < abs(s) * (1 - 1e-9) - 1e-9:
                    continue
                worst = max(worst, boundary.distToShape(Part.Vertex(q))[0])
    return worst


def _fold_terms(f, surf, sigma, u, v):
    """(j0, b, c) of the Jacobian J(s) = j0 + b s + c s^2 of the offset map at (u, v), or None at a singular point."""
    try:
        Su, Sv = surf.getDN(u, v, 1, 0), surf.getDN(u, v, 0, 1)
        Suu, Suv, Svv = surf.getDN(u, v, 2, 0), surf.getDN(u, v, 1, 1), surf.getDN(u, v, 0, 2)
    except Exception:  # noqa: BLE001 - a singular point has no derivatives to report
        return None
    W = Su.cross(Sv)
    w = W.Length
    if w < 1e-14:
        return None
    nn = W * (1.0 / w)
    Wu, Wv = Suu.cross(Sv) + Su.cross(Suv), Suv.cross(Sv) + Su.cross(Svv)
    Nu = (Wu - nn * nn.dot(Wu)) * (sigma / w)
    Nv = (Wv - nn * nn.dot(Wv)) * (sigma / w)

    def jac(s):
        return (Su + Nu * s).cross(Sv + Nv * s).dot(nn)

    j0, j1, jm = jac(0.0), jac(1.0), jac(-1.0)
    return j0, (j1 - jm) / 2, (j1 + jm) / 2 - j0


def _fold_reach(terms, lo, hi):
    """(folded, [roots of J inside the slab]) for `terms`: J reaches zero inside [lo, hi] (or touches it at an end)."""
    j0, b, c = terms
    probes = [lo, hi]
    if abs(c) > 1e-300 and lo < -b / (2 * c) < hi:
        probes.append(-b / (2 * c))
    if not any(j0 + b * s + c * s * s <= 1e-9 * j0 for s in probes):
        return False, []
    return True, [r for r in quad_roots(j0, b, c) if min(lo, 0.0) <= r <= max(hi, 0.0) and r != 0.0]


def _refined_fold_points(f, surf, sigma, start, bounds):
    """Local descent from the sample `start` towards the (u, v) where a root of J is nearest, on each side.

    The radius of curvature of a freeform face can drop from metres to a fraction of a millimetre within
    a fraction of a percent of the parameter range, at the boundary (the tail of the airliner, NEW-W2-3), so
    the grid alone cannot be trusted.  Returns every point the descent evaluated."""
    u0, u1, v0, v1 = bounds
    found = []
    for side in (1, -1):
        u, v = start
        terms = _fold_terms(f, surf, sigma, u, v)
        if terms is None:
            continue

        def score(t):
            j0, b, c = t
            roots = [r * side for r in quad_roots(j0, b, c) if r * side > 0.0]
            return min(roots) if roots else float("inf")

        best = score(terms)
        step = 0.5 / FOLD_REFINE_GRID
        for _ in range(FOLD_REFINE_STEPS):
            moved = False
            for du, dv in ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (-1, -1), (1, -1), (-1, 1)):
                nu = min(max(u + du * step * (u1 - u0), u0 + FOLD_EDGE * (u1 - u0)), u1 - FOLD_EDGE * (u1 - u0))
                nv = min(max(v + dv * step * (v1 - v0), v0 + FOLD_EDGE * (v1 - v0)), v1 - FOLD_EDGE * (v1 - v0))
                if (nu, nv) == (u, v) or not f.isPartOfDomain(nu, nv):
                    continue
                t = _fold_terms(f, surf, sigma, nu, nv)
                if t is None:
                    continue
                found.append(t)
                sc = score(t)
                if sc < best:
                    best, u, v, moved = sc, nu, nv, True
            if not moved:
                step *= 0.5
        found.append(_fold_terms(f, surf, sigma, u, v))
    return [t for t in found if t is not None]


def _fold_problem(faces, lo, hi, n=9):
    """A message when the slab s in [lo, hi] along the oriented normals passes a centre of curvature.

    The Jacobian of the offset map J(s) = ((Su + s Nu) x (Sv + s Nv)) . N is quadratic in s; it
    reaches zero at s = 1/k for a principal curvature k, and past that the offset folds over.
    Returns None when J stays positive over the slab at every sampled point.  The samples are a grid that
    includes the face boundary (FOLD_EDGE inside it) plus a local descent from the most critical ones on
    each side of the source: the smallest radius of a freeform face is often on its boundary.
    """
    reach = None  # smallest distance to a zero of J, over the samples
    folded = False
    for f in faces:
        surf = f.Surface
        if surf.TypeId == "Part::GeomPlane":
            continue
        sigma = 1.0 if f.Orientation == "Forward" else -1.0
        u0, u1, v0, v1 = f.ParameterRange
        grid = []
        # an analytic surface has a smooth curvature: its nine-by-nine grid is enough (and 200 faces stay cheap)
        dense = FOLD_REFINE_GRID if surf.TypeId not in FOLD_ANALYTIC else 0
        for i in range(dense + 1 if dense else 0):
            u = u0 + (u1 - u0) * (FOLD_EDGE + (1 - 2 * FOLD_EDGE) * i / dense)
            for j in range(dense + 1):
                v = v0 + (v1 - v0) * (FOLD_EDGE + (1 - 2 * FOLD_EDGE) * j / dense)
                grid.append((u, v))
        for i in range(n):
            u = u0 + (u1 - u0) * (FOLD_INSET + (1 - 2 * FOLD_INSET) * i / (n - 1))
            for j in range(n):
                grid.append((u, v0 + (v1 - v0) * (FOLD_INSET + (1 - 2 * FOLD_INSET) * j / (n - 1))))
        samples = []
        for u, v in grid:
            if f.isPartOfDomain(u, v):
                terms = _fold_terms(f, surf, sigma, u, v)
                if terms is not None:
                    samples.append(((u, v), terms))
        # the most critical samples on each side seed a local descent
        extra = []
        for side in (1, -1) if dense else ():
            extent = hi if side > 0 else -lo
            if extent <= 0.0:
                continue
            scored = []
            for point, (j0, b, c) in samples:
                roots = [r * side for r in quad_roots(j0, b, c) if r * side > 0.0]
                if roots and min(roots) < 4.0 * extent:
                    scored.append((min(roots), point))
            scored.sort()
            for _, point in scored[:FOLD_SEEDS]:
                extra.extend(_refined_fold_points(f, surf, sigma, point, (u0, u1, v0, v1)))
        for terms in [t for _, t in samples] + extra:
            hit, roots = _fold_reach(terms, lo, hi)
            if hit:
                folded = True
                for r in roots:
                    reach = abs(r) if reach is None else min(reach, abs(r))
    if not folded:
        return None
    where = f", {reach:.4g} mm from it" if reach is not None else ""
    return (f"the offset ({lo + 0.0:g} to {hi + 0.0:g} mm from the face) is past the radius of curvature of the "
            f"surface, so it passes a centre of curvature{where}: past that distance the offset "
            f"folds over itself. Use a smaller offset or offset to the other side")


def _free_edges(faces):
    """Edges bounding exactly one face once (not a seam, not a pole): the boundary of the selection."""
    free = 0
    for items in _edge_owners(faces).values():
        if len({i for i, _ in items}) != 1:
            continue
        i, e = items[0]
        if sum(1 for w in faces[i].Wires for oe in w.OrderedEdges if oe.isSame(e)) == 1:
            free += 1
    return free


def thicken(faces, offset1, offset2, tolerance, reverse=False, face_offsets=None):
    """`_thicken` with the solid's own `Shape.Volume` made to agree with the reported volume (BUG-312, BUG-299)."""
    solid, report = _thicken(faces, offset1, offset2, tolerance, reverse, face_offsets)
    return finish_report(solid, report, tolerance)


def _thicken(faces, offset1, offset2, tolerance, reverse=False, face_offsets=None):
    """The verified solid spanning [-offset2, +offset1] along the first face's normal, and its report.

    With n the first face's normal (negated by `reverse`), the solid lies between the skin at
    s = offset1 and the skin at s = -offset2; either may be negative (both skins on one side).
    The source shapes are never modified: everything works on copies. `face_offsets` (T6) is one
    (offset1, offset2) per face, parallel to `faces`; when one differs from the default pair the
    faces are thickened at their own offsets (thicken_faces.thicken_per_face).
    """
    _, Part = _foamcad()
    faces, origin, c0_pieces = split_c0(_copies(faces))
    if face_offsets is not None and c0_pieces:
        face_offsets = [face_offsets[k] for k in origin]  # the pieces of a face keep its offsets
    faces, split = split_long_edges(faces)
    shared = check_faces(faces)
    if not _free_edges(faces):
        raise SurfaceUtilityError("the faces form a closed surface (every edge is shared); there is no "
                                  "open skin to thicken. For a solid use Solid > Thickness (CAD.SHELL)")
    faces, flipped = unify_orientation(faces)
    if reverse:
        faces = [f.reversed() for f in faces]
    source = Part.Compound(faces)
    if face_offsets is not None and varies(face_offsets, offset1, offset2):
        return thicken_per_face(faces, shared, face_offsets, tolerance, reverse, flipped, split)
    hi, lo = skin_positions(offset1, offset2)
    problem = _fold_problem(faces, lo, hi)
    if problem:
        raise SurfaceUtilityError(problem)
    mode = side_mode(offset1, offset2)
    skins = [d for d in (hi, lo) if d != 0]
    # One solid when it touches or straddles the surface; otherwise the farther one-sided solid minus
    # the nearer one. Each solid is built and verified by thicken_robust (OCCT thick solid or slabs,
    # wedges and vertex blends); a refusal carries the reason of every attempt.
    # `skins` leaves out a skin at 0 (the source itself): a single negative offset (First -s, Second 0) is one
    # one-sided solid, not a band whose inner skin is a zero offset OCCT cannot make (BUG-330)
    groups = [skins] if mode == "both" else [[d] for d in sorted(skins, key=lambda d: -abs(d))]
    built = []
    for group in groups:
        try:
            built.append(thicken_faces(faces, shared, group, tolerance))
        except ThickenFailed as exc:
            raise SurfaceUtilityError(str(exc)) from None
    solid, info = built[0]
    far, err = info["far_faces"], info["far_skin_error_mm"]
    if len(built) == 2:
        outer, inner = built[0][0], built[1][0]
        result = outer.cut(inner).removeSplitter()
        if result.isNull() or not result.isValid() or len(result.Solids) != 1:
            raise SurfaceUtilityError(f"the cut left {len(result.Solids)} solids (valid: {result.isValid()})")
        # The cut must lie in the outer solid and share nothing with the inner one (volumes of
        # independent integrations differ by ~1e-5 on B-splines, so compare common parts).
        gap = max(1.0 - result.common(outer).Volume / result.Volume, result.common(inner).Volume / inner.Volume)
        if gap > LOST_FRACTION:
            raise SurfaceUtilityError(f"the cut is not the outer solid minus the inner one ({gap:.3%} off)")
        far, err = check_skin(result, source, skins, tolerance)
        err = max(err, _forward_error(result, faces, source, skins))
        if err > tolerance:
            raise SurfaceUtilityError(f"no thickened solid verified (the far skin is {err:.4g} mm off the offset)")
        solid = result.Solids[0]
        volume, raw = reliable_volume(solid)
        info = dict(info, volume_mm3=volume, raw_volume_mm3=raw, method="band_cut",
                    wedges=sum(i["wedges"] for _, i in built),
                    vertex_blends=sum(i["vertex_blends"] for _, i in built))
    report = {"method": info["method"], "offset1_mm": offset1, "offset2_mm": offset2, "reverse": reverse,
              "faces": len(faces), "flipped_faces": flipped, "wedges": info["wedges"],
              "vertex_blends": info["vertex_blends"], "stations": info["stations"], "fuzzy": info["fuzzy"],
              "volume_mm3": info["volume_mm3"], "raw_volume_mm3": info["raw_volume_mm3"], "edge_splits": split, "c0_pieces": c0_pieces,
              "far_faces": far, "far_skin_error_mm": err, "tolerance_mm": tolerance,
              "attempts": info["tried"], "seconds": info["total_seconds"],
              "walls": "normal", "sides": "walls ruled along the surface normals at the free boundary"}
    return solid, report


def thicken_walled(faces, offset1, offset2, tolerance, reverse=False, walls="normal", wall_direction=None,
                   face_offsets=None):
    """`thicken` with the chosen boundary walls: 'normal' (ruled along the normals) or 'direction' (T4)."""
    if walls == "direction":
        from .thicken_walls import thicken_direction  # noqa: PLC0415
        solid, report = thicken_direction(faces, offset1, offset2, tolerance, wall_direction, reverse, face_offsets)
        return finish_report(solid, report, tolerance)
    return thicken(faces, offset1, offset2, tolerance, reverse, face_offsets)


def offset(faces, distance, tolerance):
    """The verified offset skin of `faces` and its report."""
    _, Part = _foamcad()
    faces = _copies(faces)
    check_faces(faces)
    source = faces[0] if len(faces) == 1 else Part.Shell(faces)
    tried = []
    try:
        skin = source.makeOffsetShape(distance, 1e-7, False, False, 0, 0, False)
    except Exception as exc:  # noqa: BLE001 - fall through to the thicken route
        tried.append(f"OCCT skin failed ({exc})")
    else:
        why = _skin_problem(skin, source, distance, tolerance, boundary=True)
        if why is None:
            return skin, _skin_report("occt_skin", skin, source, distance, tolerance)
        tried.append(f"OCCT skin: {why}")
    try:
        solid, _ = _thicken(faces, abs(distance), 0.0, tolerance, reverse=distance < 0)
    except SurfaceUtilityError as exc:
        tried.append(f"thicken route: {exc}")
    else:
        far = [f for f, _ in _far_faces(solid, source, abs(distance))]
        skin = Part.Shell(far) if len(far) > 1 else (far[0] if far else Part.Shape())
        if len(far) > 1:
            skin = skin.removeSplitter()
        why = _skin_problem(skin, source, distance, tolerance)
        if why is None:
            return skin, _skin_report("thicken_far_skin", skin, source, distance, tolerance)
        tried.append(f"thicken far skin: {why}")
    radius = _min_radius(faces)
    hint = f"; the smallest radius of curvature is {radius:.4g} mm" if radius and not any(
        "radius of curvature" in t for t in tried) else ""
    raise SurfaceUtilityError("no offset verified: " + "; ".join(tried) + hint)


def joined_per_face(faces, distances, tolerance):
    """(skin, report): one joined skin with face i at its own distance (E5, BUG-933), or raise.

    Every distance must lie on one side (all positive or all negative, along the first face's normal). The
    faces are thickened per face (``thicken_per_face``: wedges at convex seams, overlaps trimmed at concave
    ones, step walls where two neighbours' distances differ); the joined skin is every face of that solid
    that does not touch the source: the offset faces plus the step walls between them. It is verified: one
    valid shell, each offset face within the tolerance of one of the asked distances, each step wall between
    the smallest and largest distance."""
    _, Part = _foamcad()
    if any(d == 0 for d in distances) or len({d > 0 for d in distances}) != 1:
        raise SurfaceUtilityError("per-face distances on both sides of the surface (or a zero distance) cannot "
                                  "join into one skin")
    reverse = distances[0] < 0
    sizes = [abs(d) for d in distances]
    solid, _report = _thicken(faces, sizes[0], 0.0, tolerance, reverse=reverse,
                              face_offsets=[(s, 0.0) for s in sizes])
    source = Part.Compound([f.copy() for f in faces])
    far = [f for f in solid.Faces if f.distToShape(source)[0] > min(sizes) / 2]
    if not far:
        raise SurfaceUtilityError("the thickened solid has no face away from the surface")
    skin = Part.Compound([f.copy() for f in far])
    skin.sewShape(max(tolerance, 1e-7))
    if len(skin.Shells) != 1 or not skin.isValid() or len(skin.Faces) != len(far):
        raise SurfaceUtilityError(f"the offset faces did not sew into one shell ({len(skin.Shells)} shells, "
                                  f"valid {skin.isValid()})")
    skin = skin.Shells[0]
    worst, walls = 0.0, 0
    for f in skin.Faces:
        dists = [source.distToShape(Part.Vertex(p))[0] for p in _face_points(f)]
        if not dists:
            continue
        if max(dists) - min(dists) > tolerance:
            walls += 1
            worst = max(worst, min(sizes) - min(dists), max(dists) - max(sizes), 0.0)
        else:
            worst = max(worst, max(min(abs(x - s) for s in sizes) for x in dists))
    if worst > tolerance:
        raise SurfaceUtilityError(f"the joined skin is {worst:.4g} mm off the asked distances")
    return skin, {"method": "per_face_joined", "faces": len(skin.Faces), "step_walls": walls,
                  "offset_error_mm": worst, "tolerance_mm": tolerance, "joined": True, "area_mm2": skin.Area}


def side_groups(distances):
    """{+1: [indices], -1: [indices]} of the faces offset along (+1) and against (-1) their normals, in pick order."""
    if any(d == 0 for d in distances):
        raise SurfaceUtilityError("a zero offset distance has no skin to join")
    out = {}
    for i, d in enumerate(distances):
        out.setdefault(1 if d > 0 else -1, []).append(i)
    return out


def pick_wall_edge(candidates, distance, seam_length, tolerance):
    """Index of the candidate (distance to the seam, length) that is the seam's offset by *distance*: at that
    distance within max(tolerance, 5 % of it), and of the seam's length within a factor of two; None if none is."""
    best, best_err = None, None
    for i, (gap, length) in enumerate(candidates):
        err = abs(gap - abs(distance))
        if err > max(tolerance, 0.05 * abs(distance)) or not 0.5 * seam_length <= length <= 2.0 * seam_length:
            continue
        if best_err is None or err < best_err:
            best, best_err = i, err
    return best


def joined_two_sided(faces, distances, tolerance):
    """(skin, report): faces offset to both sides of the surface, joined into one shell (BUG-933), or raise.

    The faces of each side are offset together (``joined_per_face`` when their distances differ, ``offset``
    otherwise). Across every seam between a face of one side and a face of the other, a ruled wall joins the
    two offset images of the seam; the pieces are sewn and the result must be one valid shell."""
    _, Part = _foamcad()
    groups = side_groups(distances)
    if len(groups) != 2:
        raise SurfaceUtilityError("all the distances are on one side; there is nothing to bridge")
    faces = _copies(faces)
    skins = {}
    for sign, idx in groups.items():
        sub, dist = [faces[i] for i in idx], [distances[i] for i in idx]
        if len({round(d, 9) for d in dist}) > 1:
            skins[sign], _ = joined_per_face(sub, dist, tolerance)
        else:
            skins[sign], _ = offset(sub, dist[0], tolerance)
    walls, seams = [], 0
    for i in groups[1]:
        for j in groups[-1]:
            for seam in faces[i].Edges:
                if not any(seam.isSame(e) for e in faces[j].Edges):
                    continue
                seams += 1
                pair = []
                for sign, k in ((1, i), (-1, j)):
                    free = [e for e in skins[sign].Edges if len(skins[sign].ancestorsOfType(e, Part.Face)) == 1]
                    cands = [(e.distToShape(seam)[0], e.Length) for e in free]
                    at = pick_wall_edge(cands, distances[k], seam.Length, tolerance)
                    if at is None:
                        raise SurfaceUtilityError(f"no free edge of the {'positive' if sign > 0 else 'negative'}"
                                                  f" skin is the offset of the seam between faces {i + 1} and {j + 1}")
                    pair.append(free[at])
                try:
                    walls.append(Part.makeRuledSurface(pair[0], pair[1]))
                except Exception as exc:  # noqa: BLE001
                    raise SurfaceUtilityError(f"the wall across the seam of faces {i + 1} and {j + 1}: {exc}") from None
    if not seams:
        raise SurfaceUtilityError("the faces offset to opposite sides share no seam to bridge")
    whole = Part.Compound([skins[1].copy(), skins[-1].copy()] + walls)
    whole.sewShape(max(tolerance, 1e-6))
    if len(whole.Shells) != 1 or not whole.isValid():
        raise SurfaceUtilityError(f"the two skins and {len(walls)} wall(s) did not sew into one valid shell "
                                  f"({len(whole.Shells)} shells, valid {whole.isValid()})")
    shell = whole.Shells[0]
    return shell, {"method": "per_face_two_sided", "faces": len(shell.Faces), "walls": len(walls),
                   "seams_bridged": seams, "joined": True, "tolerance_mm": tolerance, "area_mm2": shell.Area}


def offset_per_face(faces, distances, tolerance):
    """Faces offset each by its own signed distance, joined into one skin when they can be.

    ``joined_per_face`` is tried first (one side, thicken route). Otherwise one verified skin per distinct
    distance: those skins are NOT joined (their edges no longer meet); the report says so and why.
    """
    _, Part = _foamcad()
    why = None
    if len({round(d, 9) for d in distances}) > 1 or len({d > 0 for d in distances}) > 1:
        try:
            if len({d > 0 for d in distances}) > 1:
                skin, report = joined_two_sided(faces, distances, tolerance)  # BUG-933: opposite sides
            else:
                skin, report = joined_per_face(faces, distances, tolerance)
        except SurfaceUtilityError as exc:
            why = str(exc)
        else:
            report["distances_mm"] = sorted({round(d, 9) for d in distances})
            return skin, report
    groups = {}
    for face, d in zip(faces, distances):
        groups.setdefault(round(d, 9), []).append(face)
    skins, rows = [], []
    for d, members in groups.items():
        skin, report = offset(members, d, tolerance)
        skins.append(skin)
        rows.append({"distance_mm": d, "faces": len(members), "offset_error_mm": report["offset_error_mm"],
                     "method": report["method"]})
    shape = skins[0] if len(skins) == 1 else Part.Compound(skins)
    return shape, {"method": "per_face", "groups": rows, "faces": len(shape.Faces), "tolerance_mm": tolerance,
                   "offset_error_mm": max(r["offset_error_mm"] for r in rows), "joined": len(skins) == 1,
                   "not_joined_because": why, "area_mm2": shape.Area}


def _skin_error(skin, source, distance, boundary=False):
    """Largest |distance to the source - |distance|| over the skin; `boundary` adds the skin's edges.

    An OCCT skin folded past the source's curvature radius is wrong first along its trimmed boundary,
    which the interior grid steps over (Q09, BUG-540). The thicken route's far skin keeps its wall
    junctions on its boundary, which are not at the offset distance, so it is not sampled there."""
    _, Part = _foamcad()
    return max((abs(source.distToShape(Part.Vertex(p))[0] - abs(distance))
                for f in skin.Faces
                for p in _face_points(f) + ([q for e in f.Edges for q in e.discretize(17)] if boundary else [])),
               default=0.0)


def _skin_problem(skin, source, distance, tolerance, boundary=False):
    if skin.isNull() or not skin.Faces:
        return "empty result"
    if not skin.isValid():
        return "invalid result"
    pieces = len(skin.Shells) if skin.Shells else len(skin.Faces)
    if pieces != 1:
        return f"{pieces} separate pieces"
    err = _skin_error(skin, source, distance, boundary)
    if err > tolerance:
        return f"{err:.4g} mm off the offset distance"
    return None


def _skin_report(method, skin, source, distance, tolerance):
    return {"method": method, "distance_mm": distance, "faces": len(skin.Faces),
            "offset_error_mm": _skin_error(skin, source, distance), "tolerance_mm": tolerance,
            "area_mm2": skin.Area}


# ---------------------------------------------------------- extend (kernel side)


def _near(a, b, span):
    return abs(a - b) <= ISO_TOL * max(span, 1.0)


def _iso_side(face, edge):
    """('u'|'v', at_end) when `edge` is the iso line at one of the face's parameter bounds."""
    u0, u1, v0, v1 = face.ParameterRange
    uvs = []
    for k in range(7):
        p = edge.valueAt(edge.FirstParameter + (edge.LastParameter - edge.FirstParameter) * k / 6)
        uvs.append(face.Surface.parameter(p))
    for axis, (lo, hi), idx in (("u", (u0, u1), 0), ("v", (v0, v1), 1)):
        span = hi - lo
        period = _period(face.Surface, axis)
        for bound, at_end in ((lo, False), (hi, True)):
            def matches(x):
                if _near(x, bound, span):
                    return True
                return period is not None and (_near(x + period, bound, span) or _near(x - period, bound, span))
            if all(matches(uv[idx]) for uv in uvs):
                return axis, at_end
    return None


def _period(surface, axis):
    periodic = surface.isUPeriodic() if axis == "u" else surface.isVPeriodic()
    if not periodic:
        return None
    return surface.UPeriod() if axis == "u" else surface.VPeriod()


def _check_rectangle(face):
    """Refuse a face whose outer boundary is not its parameter rectangle."""
    for e in face.OuterWire.Edges:
        if e.Length < 1e-9:
            continue
        if _iso_side(face, e) is None:
            raise SurfaceUtilityError("the face's outer boundary is trimmed (an outer edge is not an "
                                      "iso line of its surface); only untrimmed outer boundaries extend")


def _value(surface, axis, u, v):
    return surface.value(u, v) if axis == "u" else surface.value(v, u)


def _cross_length(surface, axis, bound, other, delta, at_end, segments=64):
    """Arc length of the iso curve from `bound` to `bound +/- delta` at `other`."""
    sign = 1.0 if at_end else -1.0
    prev, total = _value(surface, axis, bound, other), 0.0
    for k in range(1, segments + 1):
        p = _value(surface, axis, bound + sign * delta * k / segments, other)
        total += (p - prev).Length
        prev = p
    return total


def _extend_bspline(surface, axis, at_end, new_bound):
    """A copy of the B-spline continued past one end to `new_bound` (exact continuation)."""
    FoamApp, Part = _foamcad()
    s = surface.copy()
    if axis == "v":
        s.exchangeUV()
    deg = s.UDegree
    knots, mults = s.getUKnots(), s.getUMultiplicities()
    restore = None
    if len(knots) > 2:
        inner_index = len(knots) - 2 if at_end else 1
        have = mults[inner_index]
        if have < deg:
            s.insertUKnot(knots[inner_index], deg - have, 1e-12)
            restore = (inner_index + 1, deg - have)
    knots, mults = s.getUKnots(), s.getUMultiplicities()
    poles, weights = s.getPoles(), s.getWeights()
    a, b = (knots[-2], knots[-1]) if at_end else (knots[0], knots[1])
    span = b - a
    t = (new_bound - a) / span if at_end else (b - new_bound) / span
    rows = list(range(len(poles) - deg - 1, len(poles))) if at_end else list(range(deg + 1))
    for j in range(len(poles[0])):
        hom = [[poles[i][j].x * weights[i][j], poles[i][j].y * weights[i][j],
                poles[i][j].z * weights[i][j], weights[i][j]] for i in rows]
        if not at_end:
            hom = hom[::-1]
        ext = extrapolate_row(hom, t)
        if not at_end:
            ext = ext[::-1]
        for k, i in enumerate(rows):
            w = ext[k][3]
            if w <= 0:
                raise SurfaceUtilityError("a rational weight turns non-positive in the extension; "
                                          "extend by less")
            poles[i][j] = FoamApp.Vector(ext[k][0] / w, ext[k][1] / w, ext[k][2] / w)
            weights[i][j] = w
    if at_end:
        knots[-1] = new_bound
    else:
        knots[0] = new_bound
    out = Part.BSplineSurface()
    out.buildFromPolesMultsKnots(poles, mults, s.getVMultiplicities(), knots, s.getVKnots(),
                                 False, s.isVPeriodic(), deg, s.VDegree, weights)
    if restore is not None:
        out.removeUKnot(restore[0], mults[restore[0] - 1] - restore[1], 1e-9)
    if axis == "v":
        out.exchangeUV()
    return out


def _cut_holes(face, holes):
    """`face` with the regions inside the `holes` wires removed (split, then drop the hole pieces).

    Part.Face(surface, wires) cannot carry hole edges built on another surface object, so
    the face is split by the hole edges and every piece bounded wholly by a hole is dropped.
    """
    if not holes:
        return face
    _, Part = _foamcad()
    hole_edges = Part.Compound([e for w in holes for e in w.Edges])
    pieces = face.generalFuse(hole_edges.Edges, 1e-7)[0].Faces

    def on_hole(piece):
        probes = [v.Point for v in piece.Vertexes] + [e.valueAt((e.FirstParameter + e.LastParameter) / 2)
                                                      for e in piece.Edges]
        return all(hole_edges.distToShape(Part.Vertex(p))[0] < 1e-6 for p in probes)

    kept = [p for p in pieces if not on_hole(p)]
    if len(kept) != 1:
        raise SurfaceUtilityError(f"cutting the holes into the extended face left {len(kept)} pieces")
    return kept[0]


def _along_edge(face, edge):
    """BUG-3873: a planar `face` rebuilt on the same plane with its X axis along the straight `edge`. A plane's own
    parameter axes are arbitrary, so a rectangle turned in them is not the trimmed face `_iso_side` takes it for."""
    FoamApp, Part = _foamcad()
    start, end = edge.Vertexes[0].Point, edge.Vertexes[-1].Point
    surface = Part.Plane(start, end, start + face.Surface.Axis.cross(end - start))
    out = Part.Face(surface, face.Wires)
    uv = face.Surface.parameter(start)
    if out.normalAt(*surface.parameter(start)).dot(face.normalAt(*uv)) < 0:
        out.reverse()
    return out


def extend(face, edge, length):
    """`face` extended by `length` across `edge`, and the report."""
    _, Part = _foamcad()
    if not any(edge.isSame(e) for e in face.OuterWire.Edges):
        raise SurfaceUtilityError("the edge bounds a hole; only outer boundary edges extend")
    side = _iso_side(face, edge)
    if side is None and face.Surface.__class__.__name__ == "Plane" and edge.Curve.__class__.__name__ == "Line":
        face = _along_edge(face, edge)
        side = _iso_side(face, edge)
    if side is None:
        raise SurfaceUtilityError("the edge is not an iso line at the face's parameter bounds; only "
                                  "untrimmed boundary edges extend")
    _check_rectangle(face)
    axis, at_end = side
    surface = face.Surface
    kind = surface.__class__.__name__
    if kind == "BezierSurface":
        surface = surface.toBSpline()
        kind = "BSplineSurface"
    u0, u1, v0, v1 = face.ParameterRange
    lo, hi, olo, ohi = (u0, u1, v0, v1) if axis == "u" else (v0, v1, u0, u1)
    bound = hi if at_end else lo
    mid = (olo + ohi) / 2
    guess = (hi - lo) * length / max(_cross_length(surface, axis, bound, mid, (hi - lo) * 1e-3, at_end) * 1e3,
                                     1e-12)
    delta = solve_increasing(lambda x: _cross_length(surface, axis, bound, mid, x, at_end), length, guess)
    new_lo, new_hi = (lo, hi + delta) if at_end else (lo - delta, hi)
    period = _period(surface, axis)
    if period is not None and hi - lo >= period * (1 - ISO_TOL):
        raise SurfaceUtilityError(f"the face is closed along {axis}; the edge is a seam, not a boundary")
    if period is not None and new_hi - new_lo > period * (1 + ISO_TOL):
        raise SurfaceUtilityError(f"the extension overlaps the face itself (the surface is periodic "
                                  f"along {axis}); extend by at most "
                                  f"{_cross_length(surface, axis, bound, mid, period - (hi - lo), at_end):.4g} mm")
    b = surface.bounds()
    smin, smax = (b[0], b[1]) if axis == "u" else (b[2], b[3])
    new_bound = new_hi if at_end else new_lo
    inside = (new_bound <= smax + 1e-12) if at_end else (new_bound >= smin - 1e-12)
    if period is not None or inside:
        extended = surface
        method = "wider_range"
    elif kind == "BSplineSurface":
        extended = _extend_bspline(surface, axis, at_end, new_bound)
        method = "bspline_extrapolation"
    else:
        raise SurfaceUtilityError(f"the {kind} ends at {axis} = {smax if at_end else smin:.6g}; it "
                                  f"cannot extend past its natural bound")
    rng = (new_lo, new_hi, olo, ohi) if axis == "u" else (olo, ohi, new_lo, new_hi)
    holes = [w for w in face.Wires if not w.isSame(face.OuterWire)]
    out = _cut_holes(extended.toShape(*rng), holes)
    if not out.isValid():
        raise SurfaceUtilityError("the extended face is invalid")
    if len(out.Wires) != len(face.Wires):
        raise SurfaceUtilityError(f"the extended face lost holes ({len(out.Wires) - 1} of "
                                  f"{len(face.Wires) - 1} kept)")
    deviation = max((out.distToShape(Part.Vertex(p))[0] for p in _samples(face)), default=0.0)
    # The new strip must be the original surface continued: OCCT evaluates past a bound by the same
    # end-span polynomial, so the original surface sampled outside its range is the reference.
    continuation = 0.0
    for i in range(1, 5):
        for j in range(5):
            x = bound + (1 if at_end else -1) * delta * i / 4
            y = olo + (ohi - olo) * j / 4
            continuation = max(continuation, (_value(extended, axis, x, y) - _value(surface, axis, x, y)).Length)
    if continuation > 1e-6:
        raise SurfaceUtilityError(f"the extension departs from the surface's continuation by {continuation:.3g} mm")
    widths = [_cross_length(surface, axis, bound, olo + (ohi - olo) * k / 8, delta, at_end) for k in range(9)]
    return out, {"method": method, "surface": out.Surface.__class__.__name__, "direction": axis,
                 "at_end": at_end, "length_mm": length, "width_min_mm": min(widths),
                 "width_max_mm": max(widths), "width_mid_mm": widths[4], "original_deviation_mm": deviation,
                 "continuation_deviation_mm": continuation,
                 "holes_kept": len(holes), "area_mm2": out.Area}


def extend_any(face, edge, length, mode="natural"):
    """`extend` by *mode*: natural (the surface continued), tangent / curvature (a G1 / G2 strip,
    any boundary edge), auto (natural, falling back to a G2 strip where natural refuses)."""
    if mode == "natural":
        out, report = extend(face, edge, length)
        report["mode"] = "natural"
        return out, report
    from .surface_create import extend_strip  # noqa: PLC0415 - surface_create imports this module

    if mode in ("tangent", "curvature"):
        out, report = extend_strip(face, edge, length, 1 if mode == "tangent" else 2)
        report["mode"] = mode
        return out, report
    try:
        out, report = extend(face, edge, length)
        report["mode"] = "natural"
    except SurfaceUtilityError as exc:
        out, report = extend_strip(face, edge, length, 2)
        report.update(mode="curvature", fallback_from="natural", fallback_reason=str(exc))
    return out, report


#: Stations per outer edge when a trimmed boundary is offset in (u, v).
TRIM_EXTEND_STATIONS = 24


def _uv_loop(face):
    """The face's outer loop as (u, v) points in wire order, from the edges' curves on the face."""
    pts = []
    for edge in face.OuterWire.OrderedEdges:
        found = face.curveOnSurface(edge)
        if not found:
            raise SurfaceUtilityError("an outer edge has no curve on the face; Heal the face first")
        c2d, a, b = found[0], found[1], found[2]
        row = [c2d.value(a + (b - a) * k / TRIM_EXTEND_STATIONS) for k in range(TRIM_EXTEND_STATIONS + 1)]
        if edge.Orientation == "Reversed":
            row.reverse()
        for p in row:
            if not pts or abs(p.x - pts[-1][0]) + abs(p.y - pts[-1][1]) > 1e-12:
                pts.append((p.x, p.y))
    if len(pts) > 1 and abs(pts[0][0] - pts[-1][0]) + abs(pts[0][1] - pts[-1][1]) < 1e-9:
        pts.pop()
    return pts


def _widened(surface, lo_u, hi_u, lo_v, hi_v):
    """*surface* covering the (u, v) box given: a B-spline is continued exactly past its ends; any other
    surface must already cover it (planes, cylinders, cones are unbounded along their rulings)."""
    kind = surface.__class__.__name__
    b = surface.bounds()
    if kind == "BezierSurface":
        surface, kind = surface.toBSpline(), "BSplineSurface"
    out = surface
    for axis, at_end, want, have in (("u", False, lo_u, b[0]), ("u", True, hi_u, b[1]),
                                     ("v", False, lo_v, b[2]), ("v", True, hi_v, b[3])):
        if _period(out, axis) is not None:
            continue
        past = want > have + 1e-12 if at_end else want < have - 1e-12
        if not past:
            continue
        if kind != "BSplineSurface":
            raise SurfaceUtilityError(f"the {kind} ends at {axis} = {have:.6g}; the extension would leave it")
        out = _extend_bspline(out, axis, at_end, want)
    return out


def extend_trimmed(face, length):
    """*face* (any outline, holes kept) grown by *length* across its whole outer boundary (E5, BUG-931).

    A planar face is offset exactly in its plane (``makeOffset2D``, sharp corners by intersection). Any other
    face is offset in its (u, v) space scaled by the surface's speeds |dS/du|, |dS/dv| at the face centre
    (exact for a cylinder, close for a gently varying surface), on the surface continued past its ends; the
    widths actually reached across the boundary are measured and reported, and a width off by more than
    a quarter of the length is refused.
    """
    FoamApp, Part = _foamcad()
    holes = [w for w in face.Wires if not w.isSame(face.OuterWire)]
    surface = face.Surface
    if surface.__class__.__name__ == "Plane":
        outer = face.OuterWire.makeOffset2D(length, 2, False, False, False)
        out = _cut_holes(Part.Face(outer), holes)
        method = "planar_offset"
    else:
        u0, u1, v0, v1 = face.ParameterRange
        uc, vc = (u0 + u1) / 2, (v0 + v1) / 2
        try:
            uvc = face.Surface.parameter(face.CenterOfMass)
            uc, vc = uvc[0], uvc[1]
        except Exception:  # noqa: BLE001 - the box centre is used
            pass
        h = 1e-6 * max(u1 - u0, v1 - v0, 1e-9)
        su = (surface.value(uc + h, vc) - surface.value(uc - h, vc)).Length / (2 * h)
        sv = (surface.value(uc, vc + h) - surface.value(uc, vc - h)).Length / (2 * h)
        if su < 1e-12 or sv < 1e-12:
            raise SurfaceUtilityError("the surface is degenerate at the face centre; extend edge by edge")
        loop = _uv_loop(face)
        poly = Part.makePolygon([FoamApp.Vector(u * su, v * sv, 0) for u, v in loop] +
                                [FoamApp.Vector(loop[0][0] * su, loop[0][1] * sv, 0)])
        grown = poly.makeOffset2D(length, 0, False, False, False)
        flat = grown.discretize(Distance=max(length / 4, 1e-3)) if grown.Length > 0 else []
        uv = [(p.x / su, p.y / sv) for p in flat]
        if len(uv) > 2 and (FoamApp.Vector(*uv[0], 0) - FoamApp.Vector(*uv[-1], 0)).Length < 1e-9:
            uv.pop()
        if len(uv) < 4:
            raise SurfaceUtilityError("the offset outline is degenerate")
        extended = _widened(surface, min(p[0] for p in uv), max(p[0] for p in uv),
                            min(p[1] for p in uv), max(p[1] for p in uv))
        c2d = Part.Geom2d.BSplineCurve2d()
        c2d.interpolate([FoamApp.Base.Vector2d(u, v) for u, v in uv], PeriodicFlag=True)
        edge = c2d.toShape(extended)
        out = Part.Face(extended, Part.Wire([edge]))
        if out.Area < face.Area:
            out = Part.Face(extended, Part.Wire([edge]).reversed())
        out = _cut_holes(out, holes)
        method = "uv_offset"
    if not out.isValid():
        fixed = out.copy()
        fixed.fix(1e-7, 1e-7, 1e-5)
        out = fixed
    if out.isNull() or not out.isValid() or not out.Faces:
        raise SurfaceUtilityError("the extended face is invalid")
    out = out.Faces[0]
    if len(out.Wires) != len(face.Wires):
        raise SurfaceUtilityError(f"the extended face lost holes ({len(out.Wires) - 1} of {len(face.Wires) - 1} kept)")
    # the width reached: from the original boundary out to the new one, measured at the original edges' stations
    new_outer = out.OuterWire
    widths = [new_outer.distToShape(Part.Vertex(p))[0]
              for e in face.OuterWire.Edges for p in e.discretize(9)[1:-1]]
    deviation = max((out.distToShape(Part.Vertex(p))[0] for p in _samples(face)), default=0.0)
    if method == "uv_offset" and widths and (min(widths) < 0.75 * length or max(widths) > 1.25 * length):
        raise SurfaceUtilityError(f"the (u, v) offset reaches widths {min(widths):.4g}..{max(widths):.4g} mm for "
                                  f"{length:g} mm (the surface's speed varies too much over the face); extend "
                                  "edge by edge instead")
    return out, {"mode": "natural", "whole_boundary": True, "trimmed": True, "method": method,
                 "length_mm": length, "width_min_mm": min(widths) if widths else None,
                 "width_max_mm": max(widths) if widths else None, "original_deviation_mm": deviation,
                 "holes_kept": len(holes), "surface": out.Surface.__class__.__name__, "area_mm2": out.Area}


def extend_whole(face, length):
    """*face* extended naturally by *length* across every outer boundary edge, and the report.

    A face whose outer boundary is not its parameter rectangle goes to ``extend_trimmed`` (E5, BUG-931)."""
    try:
        _check_rectangle(face)
    except SurfaceUtilityError:
        return extend_trimmed(face, length)
    current, sides, skipped = face, [], []
    for axis, at_end in (("u", False), ("u", True), ("v", False), ("v", True)):
        edge = next((e for e in current.OuterWire.Edges
                     if e.Length > 1e-9 and _iso_side(current, e) == (axis, at_end)), None)
        if edge is None:
            continue
        try:
            current, rep = extend(current, edge, length)
        except SurfaceUtilityError as exc:
            skipped.append(f"{axis}{'1' if at_end else '0'}: {exc}")
            continue
        sides.append(f"{axis}{'1' if at_end else '0'}")
    if not sides:
        raise SurfaceUtilityError("no boundary edge of the face could be extended" + (f" ({'; '.join(skipped)})"
                                                                                      if skipped else ""))
    return current, {"mode": "natural", "whole_boundary": True, "sides": sides, "skipped": skipped,
                     "length_mm": length, "area_mm2": current.Area}


def whole_methods(mode):
    """The ways ``extend_whole_any`` tries for a continuity *mode*, in order (BUG-931): natural continues the
    surface; tangent / curvature add a G1 / G2 strip across every outer edge; auto is natural, else strips."""
    return {"natural": ["natural"], "tangent": ["strips"], "curvature": ["strips"],
            "auto": ["natural", "strips"]}[mode]


def extend_whole_any(face, length, mode="natural"):
    """`extend_whole` by continuity *mode*: natural, or a strip per outer edge (tangent G1, curvature G2, with the
    corners closed), or auto (natural, else curvature strips). The report names the method used."""
    from .surface_create import extend_strips_whole  # noqa: PLC0415 - surface_create imports this module

    failed = None
    for how in whole_methods(mode):
        try:
            if how == "natural":
                out, report = extend_whole(face, length)
                report["mode"] = "natural"
            else:
                out, report = extend_strips_whole(face, length, 1 if mode == "tangent" else 2)
                report["mode"] = mode
        except SurfaceUtilityError as exc:
            failed = exc
            continue
        if failed is not None:
            report.update(fallback_from="natural", fallback_reason=str(failed))
        return out, report
    raise failed


def extend_length_to(face, edge, mode, target, what):
    """The length at which the extension of *edge* first reaches *target* (a Part vertex or face)."""
    FoamApp, Part = _foamcad()
    d0 = face.distToShape(target)[0]
    if d0 <= 1e-6:
        raise SurfaceUtilityError(f"the face already reaches the {what}; nothing to extend")

    def gap(length):
        return extend_any(face, edge, length, mode)[0].distToShape(target)[0]

    lo, hi, tries = 0.0, d0 * 1.5, 0
    while True:
        try:
            if gap(hi) <= 1e-5:
                break
        except SurfaceUtilityError as exc:
            raise SurfaceUtilityError(f"the extension cannot reach the {what}: it fails at {hi:.4g} mm ({exc})")                 from None
        lo, hi, tries = hi, hi * 2, tries + 1
        if tries > 6:
            raise SurfaceUtilityError(f"the extension does not reach the {what} (checked up to {lo:.4g} mm); "
                                      f"it may lie beside the extension or beyond the surface's end")
    for _ in range(24):
        mid = (lo + hi) / 2
        try:
            reached = gap(mid) <= 1e-5
        except SurfaceUtilityError:
            reached = False
        lo, hi = (lo, mid) if reached else (mid, hi)
    return hi


# ------------------------------------------------------------ trim (kernel side)


def trim(faces, tool, mode, points, direction, mutual=False, on_cut="refuse", prefer=None):
    """Pieces of `faces` cut by `tool`, kept or discarded by `points`, and the report.

    *mutual*: the tool's faces are cut by the target as well, and both bodies' pieces are candidates for
    keep / discard (B3, SF-5); needs a face or solid tool.
    *on_cut*: "refuse" (a point on a cut is an error) or "nearest" (a recompute whose anchored point landed on a
    cut: take the piece nearest *prefer*, the point as first picked, else the largest, and report it in `snapped`).
    """
    FoamApp, Part = _foamcad()
    from BOPTools import SplitAPI  # noqa: PLC0415 - kernel side only

    target = faces[0] if len(faces) == 1 else Part.Compound(faces)
    if mutual and not (tool.Faces and not tool.Solids):
        raise SurfaceUtilityError("a mutual trim needs a surface (faces) as the tool; a solid or a curve "
                                  "tool trims the target only")
    if tool.Faces or tool.Solids:
        cutter = "faces" if not tool.Solids else "solid"
        pieces = SplitAPI.slice(target, [tool], "Split")
        extra = []
        if mutual:
            other = SplitAPI.slice(tool, [target], "Split")
            extra = list(other.Faces)
            cutter = "mutual"
    else:
        if not tool.Edges:
            raise SurfaceUtilityError("the tool has no faces, solids or edges")
        if direction is None:
            off = max(target.distToShape(Part.Vertex(v.Point))[0] for v in tool.Vertexes)
            if off > 1e-6:
                raise SurfaceUtilityError(f"the tool curve is {off:.4g} mm off the target; give a "
                                          f"direction to project it along")
            curves = list(tool.Edges)
            cutter = "curve_on_surface"
        else:
            dirv = FoamApp.Vector(*direction)
            curves = []
            for f in faces:
                for e in tool.Edges:
                    proj = f.makeParallelProjection(e, dirv)
                    curves.extend(proj.Edges)
            if not curves:
                raise SurfaceUtilityError("the tool curve does not project onto the target along the direction")
            cutter = "projected_curve"
        pieces = target.generalFuse(curves, 1e-7)[0]
    found = list(pieces.Faces) + (extra if tool.Faces or tool.Solids else [])
    if len(found) < 2 or (not mutual and len(pieces.Faces) < 2):
        raise SurfaceUtilityError("the tool does not cut the target into pieces")
    picked, snapped = [], []
    for k, p in enumerate(points):
        vertex = Part.Vertex(FoamApp.Vector(*p))
        dists = sorted((f.distToShape(vertex)[0], i) for i, f in enumerate(found))
        if dists[0][0] > PICK_MM:
            raise SurfaceUtilityError(f"point {list(p)} is {dists[0][0]:.4g} mm from the target; pick "
                                      f"within {PICK_MM} mm")
        if len(dists) > 1 and dists[1][0] - dists[0][0] < 1e-6:
            if on_cut != "nearest":
                raise SurfaceUtilityError(f"point {list(p)} lies on a cut; pick inside one piece")
            tied = [i for d, i in dists if d - dists[0][0] < 1e-6]
            ref = Part.Vertex(FoamApp.Vector(*prefer[k])) if prefer and k < len(prefer) else None
            if ref is not None:
                choice = min(tied, key=lambda i: found[i].CenterOfMass.distanceToPoint(ref.Point))
            else:
                choice = max(tied, key=lambda i: found[i].Area)
            snapped.append({"point": list(p), "pieces": len(tied), "chose": choice})
            picked.append(choice)
            continue
        picked.append(dists[0][1])
    if mode == "keep":
        kept = sorted(set(picked))
    elif mode == "discard":
        kept = [i for i in range(len(found)) if i not in set(picked)]
        if not kept:
            raise SurfaceUtilityError("every piece would be discarded")
    else:
        kept = list(range(len(found)))
    chosen = [found[i] for i in kept]
    try:
        shape = Part.Shell(chosen) if len(chosen) > 1 else chosen[0]
        if not shape.isValid():
            raise ValueError
    except Exception:  # noqa: BLE001 - disjoint pieces stay a compound
        shape = Part.Compound(chosen)
    own = [found[i] for i in kept if i < len(pieces.Faces)]  # the target's own pieces come first in `found`
    deviation = max((target.distToShape(Part.Vertex(q))[0] for f in own for q in _samples(f, 4)), default=0.0)
    return shape, {"cutter": cutter, "mode": mode, "pieces": len(found), "kept": len(chosen),
                   "mutual": bool(mutual), "kept_from_target": len(own), "kept_from_tool": len(chosen) - len(own),
                   "area_ratio": sum(f.Area for f in pieces.Faces) / target.Area, "snapped": snapped,
                   "surface_deviation_mm": deviation, "area_mm2": shape.Area,
                   "cut_lines": cut_lines(pieces.Faces)}


def cut_lines(pieces, limit=64, per_edge=24) -> list:
    """BUG-3899: polylines [(x, y, z), ...] of the edges two pieces share -- where the tool cut the target.

    A Split piece looks the same as the face it came from, so the live preview draws these to show the cut.
    """
    lines, seen = [], []
    for i, face in enumerate(pieces):
        for edge in face.Edges:
            if any(edge.isSame(other) for other in seen):
                continue
            if any(edge.isSame(e) for other in pieces[i + 1:] for e in other.Edges):
                seen.append(edge)
                points = edge.discretize(Number=per_edge)
                lines.append([(p.x, p.y, p.z) for p in points])
                if len(lines) >= limit:
                    return lines
    return lines


# ------------------------------------------------------------------ features


def _faces_of(links, world=False):
    """The linked faces; `world`: each in world coordinates (BUG-2491 ``frame="world"``)."""
    faces = []
    for obj, subs in links:
        subs = [s for s in (subs or []) if s]
        shape = _in_world(obj) if world else obj.Shape
        faces.extend([shape.getElement(s) for s in subs] if subs else shape.Faces)
    return faces


def _in_world(obj):
    """`obj.Shape` in the world, taken over as one shape so its faces keep their shared edges."""
    from .partdesign import to_world  # noqa: PLC0415

    return to_world(obj, obj.Shape)


def _frame_property(obj, group):
    """BUG-2491: a ``frame="world"`` feature records it; one without the property is a target-frame one."""
    obj.addProperty("App::PropertyString", "Frame", group,
                    "world: the numbers are world coordinates and the inputs are taken to the world")
    obj.Frame = "world"


def _is_world(obj) -> bool:
    return "Frame" in obj.PropertiesList and obj.Frame == "world"


def _placed(obj, shape):
    """The built shape in `obj`'s own frame: a world-frame build goes back through `result_from_world`."""
    if not _is_world(obj):
        return shape
    from .partdesign import result_from_world  # noqa: PLC0415

    return result_from_world(obj, shape)


def _face_refs(links):
    """'Obj.FaceN' of every face `_faces_of(links)` yields, in the same order (T6 face_offsets keys)."""
    refs = []
    for obj, subs in links:
        subs = [s for s in (subs or []) if s]
        if subs:
            refs.extend(f"{obj.Name}.{s}" for s in subs)
        else:
            refs.extend(f"{obj.Name}.Face{k + 1}" for k in range(len(obj.Shape.Faces)))
    return refs


def _per_face(links, mapping, default):
    """The per-face (offset1, offset2) list for `links`, or None without a mapping."""
    if not mapping:
        return None
    return resolve_face_offsets(_face_refs(links), mapping, default)


class _Feature:
    def onDocumentRestored(self, obj):
        obj.Proxy = self
        remember(obj, *(prop for prop in ("FaceDistances", "FaceOffsets") if prop in obj.PropertiesList))

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        pass


class SurfaceExtendFeature(_Feature):
    """FeaturePython: a face naturally extended across one linked edge."""

    def __init__(self, obj):
        obj.Proxy = self

    @staticmethod
    def setup(obj, edge_link, face_link, length, mode="natural", whole=False):
        obj.addProperty("App::PropertyLinkSub", "Edge", "Extend", "Boundary edge to extend across")
        obj.addProperty("App::PropertyLinkSub", "Face", "Extend", "Face that owns the edge")
        obj.addProperty("App::PropertyLength", "Length", "Extend", "Extension measured across the edge")
        obj.addProperty("App::PropertyEnumeration", "Mode", "Extend", "natural, tangent, curvature or auto")
        obj.addProperty("App::PropertyBool", "WholeBoundary", "Extend", "Extend across every boundary edge")
        obj.Mode = list(EXTEND_MODES)
        obj.Edge, obj.Face, obj.Length, obj.Mode, obj.WholeBoundary = edge_link, face_link, length, mode, whole
        SurfaceExtendFeature(obj)

    @followed("Edge", "Face")
    def execute(self, obj):
        (fo, (fs,)) = obj.Face
        face = fo.Shape.getElement(fs)
        if getattr(obj, "WholeBoundary", False):
            out, _ = extend_whole_any(face, float(obj.Length), getattr(obj, "Mode", "natural"))
        else:
            eo, (es,) = obj.Edge
            out, _ = extend_any(face, eo.Shape.getElement(es), float(obj.Length), getattr(obj, "Mode", "natural"))
        obj.Shape = out


ANCHOR_VERSION = 3
#: The parameters of a surface that measure no length or angle: a pick keeps its share of the face's range there. On any
#: other kind of surface (a spline) both.
_SHARED = {"Plane": "", "Cylinder": "", "Cone": "", "Sphere": "", "Toroid": "", "SurfaceOfExtrusion": "u",
           "SurfaceOfRevolution": "v"}


def _anchor_at(face, u, v):
    """{"u", "v"} of an anchor v3 for the surface parameters (u, v) of `face`."""
    u0, u1, v0, v1 = face.ParameterRange
    shared = _SHARED.get(type(face.Surface).__name__, "uv")
    return {"u": (u - u0) / (u1 - u0) if "u" in shared else u, "v": (v - v0) / (v1 - v0) if "v" in shared else v}


def _anchor_point(face, anchor):
    """The point an anchor v3 marks on `face`; a pick the face no longer reaches goes to its nearest end."""
    shared = _SHARED.get(type(face.Surface).__name__, "uv")
    u0, u1, v0, v1 = face.ParameterRange

    def at(key, low, high, period):
        value = anchor[key]
        if key in shared:
            return low + value * (high - low)
        if period:  # the same place, counted in the turn this face uses
            value += math.ceil((low - value) / period - 1e-9) * period
            if value > high:
                value = high if value - high < low + period - value else low
        return min(max(value, low), high)

    surface = face.Surface
    return face.valueAt(at("u", u0, u1, surface.UPeriod() if surface.isUPeriodic() else 0.0),
                        at("v", v0, v1, surface.VPeriod() if surface.isVPeriodic() else 0.0))


def _anchors(faces, points, tool_faces=(), near=PICK_MM):
    """Anchors v3: per pick point {"s": "source"|"tool", "i": face index, "u", "v"} on the nearest of the source faces
    and, for a mutual trim, the tool faces (BUG-1840); None when no face is within `near` (the point is then used as
    given). u and v are the surface's own parameters, so a face made longer leaves the pick where it is; v2 kept them
    as a share of the face, and the pick crossed the cut (PLAN-038 F-5-4)."""
    FoamApp, Part = _foamcad()
    pool = [("source", i, f) for i, f in enumerate(faces)] + [("tool", i, f) for i, f in enumerate(tool_faces)]
    out = []
    for p in points:
        try:
            vertex = Part.Vertex(FoamApp.Vector(*p))
            side, i, face = min(pool, key=lambda e: e[2].distToShape(vertex)[0])
            gap, pairs, _infos = face.distToShape(vertex)
            if gap > near:
                out.append(None)
                continue
            at = vertex.Point if near == PICK_MM else pairs[0][0]
            out.append({"s": side, "i": i, **_anchor_at(face, *face.Surface.parameter(at))})
        except Exception:  # noqa: BLE001 - keep the fixed point
            out.append(None)
    return out


def _anchor_doc(entries, faces=(), tool_faces=(), at=()):
    """`at`: where the points were with these faces. The anchors name a face by its place in the list, which changes
    when a face is cut in several (PLAN-038 F-5-1)."""
    return json.dumps({"version": ANCHOR_VERSION, "points": entries, "counts": [len(faces), len(tool_faces)],
                       "at": [list(p) for p in at]})


def _anchor_entries(raw):
    """(version, entries) from the stored text: the object of v2 and v3, the v1 list ([face, u, v] on source faces) or empty."""
    try:
        data = json.loads(raw) if raw else []
    except ValueError:
        return 0, []
    if isinstance(data, dict):
        return int(data.get("version", 0)), list(data.get("points", []))
    return (1 if data else 0), [None if a is None else {"s": "source", "i": a[0], "u": a[1], "v": a[2]} for a in data]


def _anchored(faces, points, anchors, tool_faces=()):
    """The pick points re-evaluated on the (possibly moved) faces, so an upstream edit that shifts the source or
    tool surface by more than PICK_MM carries the keep/discard points with it (BUG-1840)."""
    _, entries = _anchor_entries(anchors)
    out = []
    for k, p in enumerate(points):
        a = entries[k] if k < len(entries) else None
        pool = tool_faces if a and a.get("s") == "tool" else faces
        if a and a["i"] < len(pool):
            try:
                q = _anchor_point(pool[a["i"]], a)
                out.append((q.x, q.y, q.z))
                continue
            except Exception:  # noqa: BLE001
                pass
        out.append(tuple(p))
    return out


class SurfaceTrimFeature(_Feature):
    """FeaturePython: linked faces split by a linked tool, pieces kept by points."""

    def __init__(self, obj):
        obj.Proxy = self

    @staticmethod
    def setup(obj, source, tool, mode, points, direction, mutual=False, world=False):
        if world:
            _frame_property(obj, "Trim")
        obj.addProperty("App::PropertyBool", "Mutual", "Trim", "Cut the tool faces by the target too")
        obj.Mutual = bool(mutual)
        obj.addProperty("App::PropertyLinkSubList", "Source", "Trim", "Faces to trim")
        obj.addProperty("App::PropertyLinkSubList", "Tool", "Trim", "Cutting faces, solid or curves")
        obj.addProperty("App::PropertyEnumeration", "Mode", "Trim", "keep, discard or split")
        obj.addProperty("App::PropertyVectorList", "Points", "Trim", "Points picking pieces")
        obj.addProperty("App::PropertyBool", "Project", "Trim", "Project tool curves along Direction")
        obj.addProperty("App::PropertyVector", "Direction", "Trim", "Projection direction")
        obj.Mode = ["keep", "discard", "split"]
        obj.Source, obj.Tool, obj.Mode = source, tool, mode
        obj.Points = [tuple(p) for p in points]
        obj.addProperty("App::PropertyString", "Anchors", "Trim",
                        "JSON: each keep/discard point as (source face, u, v) so it follows the surface (BUG-1840)")
        obj.addProperty("App::PropertyString", "AnchorNote", "Trim",
                        "What the last recompute did with the pick points (migration, a point that landed on a cut)")
        tool_faces = _faces_of(tool, world) if mutual and _tool_has_faces(tool) else ()
        faces = _faces_of(source, world)
        obj.Anchors = _anchor_doc(_anchors(faces, points, tool_faces), faces, tool_faces, points)
        obj.Project = direction is not None
        if direction is not None:
            obj.Direction = direction
        SurfaceTrimFeature(obj)

    @staticmethod
    def _tool_faces(obj):
        return (_faces_of(obj.Tool, _is_world(obj)) if getattr(obj, "Mutual", False) and _tool_has_faces(obj.Tool)
                else ())

    def _migrate(self, obj, faces, tool_faces):
        """A document saved before BUG-1840 has no Anchors (or v1 anchors without tool-side picks): derive them
        once from the stored points on the current faces and record that it happened. The shares of v1 and v2 become
        parameters of the surface (F-5-4), read on the face as it was saved: that is where the pick lay."""
        had = "Anchors" in obj.PropertiesList
        if not had:
            obj.addProperty("App::PropertyString", "Anchors", "Trim", "JSON: pick points as (face, u, v) (BUG-1840)")
        if "AnchorNote" not in obj.PropertiesList:
            obj.addProperty("App::PropertyString", "AnchorNote", "Trim", "What the last recompute did with the picks")
        version, entries = _anchor_entries(obj.Anchors)
        if version >= ANCHOR_VERSION and len(entries) == len(obj.Points):
            return
        fresh = _anchors(faces, [tuple(p) for p in obj.Points], tool_faces)
        if version:
            entries += [None] * (len(fresh) - len(entries))
            for k, e in enumerate(entries[:len(fresh)]):
                pool = tool_faces if e and e.get("s") == "tool" else faces
                if e and e["i"] < len(pool):
                    u0, u1, v0, v1 = pool[e["i"]].ParameterRange
                    fresh[k] = {**e, **_anchor_at(pool[e["i"]], u0 + e["u"] * (u1 - u0), v0 + e["v"] * (v1 - v0))}
                elif version == 2:
                    fresh[k] = e  # no face within reach at the pick: the fixed point stays
        obj.Anchors = _anchor_doc(fresh, faces, tool_faces, _anchored(faces, obj.Points, _anchor_doc(fresh), tool_faces))
        if version == 2 and len(entries) == len(fresh):
            return
        obj.AnchorNote = ("migrated: anchors derived on load from the stored pick points (document saved before "
                          "BUG-1840)" if not had else "migrated: anchors upgraded to v3 (tool-side picks anchored)")

    @followed()
    def execute(self, obj):
        _, Part = _foamcad()
        world = _is_world(obj)
        tool = (Part.Compound(_faces_of(obj.Tool, world)) if _tool_has_faces(obj.Tool)
                else _tool_shape(obj.Tool, world))
        faces = _faces_of(obj.Source, world)
        tool_faces = self._tool_faces(obj)
        self._migrate(obj, faces, tool_faces)
        stored = [tuple(p) for p in obj.Points]
        data = json.loads(obj.Anchors)
        if data.get("counts", [len(faces), len(tool_faces)]) != [len(faces), len(tool_faces)]:
            data["points"] = _anchors(faces, data["at"], tool_faces, near=math.inf)
        points = _anchored(faces, stored, json.dumps(data), tool_faces)
        now = _anchor_doc(data["points"], faces, tool_faces, points)
        if now != obj.Anchors:
            obj.Anchors = now
        out, report = trim(faces, tool, obj.Mode, points,
                           tuple(obj.Direction) if obj.Project else None, bool(getattr(obj, "Mutual", False)),
                           on_cut="nearest", prefer=stored)
        if report.get("snapped"):
            msg = (f"{obj.Name}: {len(report['snapped'])} pick point(s) landed on a cut after the edit; "
                   f"the nearest piece was kept")
            obj.AnchorNote = msg
            _foamcad()[0].Console.PrintWarning(msg + "\n")
        elif obj.AnchorNote.endswith("was kept"):
            obj.AnchorNote = ""
        obj.Shape = _placed(obj, out)

    def onDocumentRestored(self, obj):
        super().onDocumentRestored(obj)
        try:  # a pre-BUG-1840 document: derive the anchors now when the linked faces are readable, else on recompute
            self._migrate(obj, _faces_of(obj.Source, _is_world(obj)), self._tool_faces(obj))
        except Exception:  # noqa: BLE001 - execute() migrates
            pass


def _tool_has_faces(links):
    return all((not [s for s in (subs or []) if s] and o.Shape.Faces) or
               any(s.startswith("Face") for s in subs) for o, subs in links)


def _tool_shape(links, world=False):
    """The tool as one shape: whole objects (solids, faces or curves) or named sub-elements."""
    _, Part = _foamcad()
    shapes = []
    for obj, subs in links:
        subs = [s for s in (subs or []) if s]
        shape = _in_world(obj) if world else obj.Shape
        shapes.extend([shape.getElement(s) for s in subs] if subs else [shape])
    return shapes[0] if len(shapes) == 1 else Part.Compound(shapes)


class SurfaceOffsetFeature(_Feature):
    """FeaturePython: the verified offset skin of linked faces."""

    def __init__(self, obj):
        obj.Proxy = self

    @staticmethod
    def setup(obj, source, distance, tolerance, face_distances=None):
        obj.addProperty("App::PropertyString", "FaceDistances", "Offset", "JSON map of face -> own distance")
        obj.FaceDistances = json.dumps(face_distances) if face_distances else ""
        obj.addProperty("App::PropertyLinkSubList", "Source", "Offset", "Faces to offset")
        obj.addProperty("App::PropertyDistance", "Distance", "Offset", "Signed distance along the face normal")
        obj.addProperty("App::PropertyLength", "Tolerance", "Offset", "Largest allowed offset error")
        obj.addProperty("App::PropertyString", "Method", "Offset", "Route that verified (read-only)")
        obj.Source, obj.Distance, obj.Tolerance = source, distance, tolerance
        obj.setEditorMode("Method", 1)
        SurfaceOffsetFeature(obj)

    @followed()
    def execute(self, obj):
        mapping = keyed(obj, "FaceDistances")
        if mapping:
            dists = _per_face(obj.Source, {k: (v, v) for k, v in mapping.items()},
                              (float(obj.Distance), float(obj.Distance)))
            out, report = offset_per_face(_faces_of(obj.Source), [d[0] for d in dists], float(obj.Tolerance))
        else:
            out, report = offset(_faces_of(obj.Source), float(obj.Distance), float(obj.Tolerance))
        obj.Shape = out
        obj.Method = report["method"]


class SurfaceThickenFeature(_Feature):
    """FeaturePython: the verified thickened solid of linked faces.

    New features store Offset1 / Offset2 / Reverse; features saved before T2 carry Thickness /
    Side, which map to the same three values when they recompute.
    """

    def __init__(self, obj):
        obj.Proxy = self

    @staticmethod
    def setup(obj, source, offset1, offset2, reverse, tolerance, walls="normal", wall_direction=None,
              face_offsets=None):
        FoamApp, _ = _foamcad()
        obj.addProperty("App::PropertyLinkSubList", "Source", "Thicken", "Faces to thicken")
        obj.addProperty("App::PropertyDistance", "Offset1", "Thicken",
                        "First Offset: distance along the first face's normal (after Reverse)")
        obj.addProperty("App::PropertyDistance", "Offset2", "Thicken",
                        "Second Offset: distance on the opposite side")
        obj.addProperty("App::PropertyBool", "Reverse", "Thicken", "Flip the first face's normal")
        obj.addProperty("App::PropertyLength", "Tolerance", "Thicken", "Largest allowed far-skin error")
        obj.addProperty("App::PropertyEnumeration", "Walls", "Thicken",
                        "Boundary walls: normal, or flush in the plane perpendicular to WallDirection")
        obj.Walls = list(WALLS)
        obj.addProperty("App::PropertyVector", "WallDirection", "Thicken",
                        "Normal of the plane the boundary walls lie in (Walls = direction)")
        obj.Source, obj.Offset1, obj.Offset2, obj.Reverse, obj.Tolerance = (
            source, offset1, offset2, bool(reverse), tolerance)
        obj.Walls = walls
        obj.WallDirection = FoamApp.Vector(*(wall_direction or (0, 0, 1)))
        obj.addProperty("App::PropertyString", "FaceOffsets", "Thicken",
                        "Per-face offsets: JSON {'Obj.FaceN': [offset1, offset2]} in mm; empty = none")
        obj.FaceOffsets = json.dumps({k: list(v) for k, v in face_offsets.items()}) if face_offsets else ""
        return SurfaceThickenFeature(obj)

    @staticmethod
    def face_offsets_of(obj):
        """{'Obj.FaceN': (offset1, offset2)} in mm; features saved before T6 have none."""
        text = str(obj.FaceOffsets) if "FaceOffsets" in obj.PropertiesList else ""
        return {k: tuple(v) for k, v in json.loads(text).items()} if text.strip() else {}

    @staticmethod
    def walls_of(obj):
        """(walls, wall_direction); features saved before T4 have normal walls."""
        if "Walls" in obj.PropertiesList:
            v = obj.WallDirection
            return str(obj.Walls), ((v.x, v.y, v.z) if str(obj.Walls) == "direction" else None)
        return "normal", None

    @staticmethod
    def values(obj):
        """(offset1, offset2, reverse, tolerance) in mm, from the offset or the legacy properties."""
        if "Offset1" in obj.PropertiesList:
            return float(obj.Offset1), float(obj.Offset2), bool(obj.Reverse), float(obj.Tolerance)
        return (*legacy_offsets(float(obj.Thickness), str(obj.Side)), float(obj.Tolerance))

    @staticmethod
    def key(faces, values):
        return (tuple((f.hashCode(), f.Orientation) for f in faces), values)

    def seed(self, faces, values, solid):
        """Hand over the solid the handler already verified, so the first recompute need not repeat it."""
        self._seed = (self.key(faces, values), solid)

    @followed()
    def execute(self, obj):
        walls = self.walls_of(obj)
        faces, values = _faces_of(obj.Source), (*self.values(obj), *walls)
        keyed(obj, "FaceOffsets")
        mapping = self.face_offsets_of(obj)
        seed, self._seed = getattr(self, "_seed", None), None
        if seed is not None and seed[0] == self.key(faces, (*values, tuple(sorted(mapping.items())))):
            obj.Shape = seed[1]
            return
        out, _ = thicken_walled(faces, *values[:2], values[3], values[2], *walls,
                                face_offsets=_per_face(obj.Source, mapping, values[:2]))
        obj.Shape = out


# ------------------------------------------------------------------ handlers


def _links(ctx, key, op, kinds=("Face",), required=True):
    """[(obj, [subs])] for a `key` of 'Obj' / 'Obj.FaceN' references (one entry per object)."""
    raw = ctx.command.params.get(key)
    if raw is None and not required:
        return []
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, (list, tuple)) or not raw:
        raise GeometryError(f"{op}: {key} must list 'Obj' or 'Obj.FaceN' references")
    grouped, whole = {}, set()
    for ref in raw:
        name, _, sub = str(ref).partition(".")
        obj = _object(ctx, name)
        entry = grouped.setdefault(obj.Name, (obj, []))
        if not sub:
            whole.add(obj.Name)
            continue
        kind = next((k for k in kinds if sub.startswith(k) and sub[len(k):].isdigit()), None)
        count = len(getattr(obj.Shape, kind + "s")) if kind else 0
        if kind is None or not 1 <= int(sub[len(kind):]) <= count:
            allowed = " or ".join(k.lower() for k in kinds)
            raise GeometryError(f"{op}: {ref} is not a {allowed} of {name}")
        if sub not in entry[1]:  # a repeated reference counts once (BUG-285)
            entry[1].append(sub)
    both = [n for n, (_, subs) in grouped.items() if subs and n in whole]
    if both:
        raise GeometryError(f"{op}: {both[0]} is given both as a whole object and by some of its "
                            f"elements; pick either the body or its faces")
    links = list(grouped.values())
    if required and not _faces_of(links) and kinds == ("Face",):
        raise GeometryError(f"{op}: {key} has no faces")
    return [(o, subs or [""]) for o, subs in links]


#: Gui-side view providers by operation id; ``Gui/commands_surface`` registers them (foamcad/
#: never imports Gui/). A provider is called with the new ViewObject and attaches itself.
VIEW_PROVIDERS = {}


def _finish(ctx, obj, op, kind, report):
    if getattr(obj, "ViewObject", None) is not None:
        provider = VIEW_PROVIDERS.get(op)
        obj.ViewObject.Proxy = 0
        if provider is not None:
            try:
                provider(obj.ViewObject)
            except Exception:  # noqa: BLE001 - a view provider is cosmetic; the feature stands
                obj.ViewObject.Proxy = 0
    _recompute(ctx, obj)
    _record(ctx, obj)
    report["feature"] = obj.Name
    ctx.artifacts.append(OperationArtifact(kind=kind, payload=report))


def _fail(op, exc):
    """Re-raise a utility's refusal as the op's GeometryError, keeping a code the refusal carries."""
    error = GeometryError(f"{op}: {exc}")
    error.error_code = getattr(exc, "error_code", "")
    raise error from None


def _caller_input(parse, *args):
    """Run a parser of the caller's own values: whatever it refuses is INVALID_INPUT (NEW-W2-10)."""
    try:
        return parse(*args)
    except (GeometryError, SurfaceUtilityError, ValueError) as exc:
        if not getattr(exc, "error_code", ""):
            input_error(exc)
        raise


def _in_frame_of(owner, obj, shape):
    """BUG-2493: `shape` (in `obj`'s Shape frame) in `owner`'s Shape frame -- through the world, so a reference
    on an object in another container (a moved App::Part) is compared where it is seen."""
    from .partdesign import from_world, to_world  # noqa: PLC0415

    return from_world(owner, to_world(obj, shape))


def _point_of(ctx, value, op, owner=None):
    """A vertex reference 'Obj.VertexN' (in `owner`'s Shape frame when given) or an [x, y, z] point, as a Part
    vertex."""
    FoamApp, Part = _foamcad()
    if isinstance(value, str):
        name, _, sub = value.partition(".")
        obj = _object(ctx, name)
        if not sub.startswith("Vertex") or not sub[6:].isdigit() or not 1 <= int(sub[6:]) <= len(obj.Shape.Vertexes):
            raise GeometryError(f"{op}: to_point {value} is not a vertex of {name}; give 'Obj.VertexN' or [x, y, z]")
        vertex = obj.Shape.Vertexes[int(sub[6:]) - 1]  # a lone Part.Vertex has no `Vertices` alias
        return _in_frame_of(owner, obj, vertex) if owner is not None else vertex
    return Part.Vertex(FoamApp.Vector(*_points([value], "to_point", op)[0]))


def surface_extend(ctx: HandlerContext) -> None:
    """CAD.SURFACE.EXTEND (SM-25, B3 SF-5): extend a face across one boundary edge, or all of them.

    ``mode``: natural | tangent | curvature | auto. ``length`` or ``to_face`` (extend until the face is
    reached) or ``to_point`` (until the vertex is reached). ``whole_boundary`` extends every outer edge
    of ``face`` by ``length`` in ``mode`` (natural, or a G1 / G2 strip per edge with the corners closed).
    """
    op, params = OPS["extend"], ctx.command.params
    mode = str(params.get("mode", "natural"))
    if mode not in EXTEND_MODES:
        raise input_error(GeometryError(f"{op}: mode must be one of {', '.join(EXTEND_MODES)}; got {mode}"))
    whole = bool(params.get("whole_boundary", False))
    targets = [k for k in ("to_face", "to_point") if params.get(k) is not None]
    if len(targets) > 1 or (targets and "length" in params) or (whole and targets):
        raise GeometryError(f"{op}: give one of length, to_face or to_point (whole_boundary takes a length)")
    if whole:
        length = _length(params, "length", op)
        if "face" not in params:
            raise GeometryError(f"{op}: face is required with whole_boundary ('Obj.FaceN')")
        fname, _, fsub = str(params["face"]).partition(".")
        fobj = _object(ctx, fname)
        if not fsub.startswith("Face") or not fsub[4:].isdigit() or not 1 <= int(fsub[4:]) <= len(fobj.Shape.Faces):
            raise GeometryError(f"{op}: face {params['face']} is not a face of {fname}; give 'Obj.FaceN'")
        try:
            _, report = extend_whole_any(fobj.Shape.getElement(fsub), length, mode)
        except SurfaceUtilityError as exc:
            _fail(op, exc)
        obj = _doc(ctx).addObject("Part::FeaturePython", params.get("name", "Extend"))
        SurfaceExtendFeature.setup(obj, (fobj, ""), (fobj, fsub), length, mode, True)
        report["face"] = f"{fobj.Name}.{fsub}"
        _finish(ctx, obj, op, "extend_report", report)
        return
    if not targets:
        length = _length(params, "length", op)
    if "edge" not in params:
        raise GeometryError(f"{op}: edge is required ('Obj.EdgeN')")
    name, _, esub = str(params["edge"]).partition(".")
    eobj = _object(ctx, name)
    if not esub.startswith("Edge") or not esub[4:].isdigit() or not 1 <= int(esub[4:]) <= len(eobj.Shape.Edges):
        raise GeometryError(f"{op}: edge {params['edge']} is not an edge of {name}; give 'Obj.EdgeN'")
    edge = eobj.Shape.Edges[int(esub[4:]) - 1]
    if "face" in params:
        fname, _, fsub = str(params["face"]).partition(".")
        fobj = _object(ctx, fname)
        if fobj is not eobj or not fsub.startswith("Face") or not fsub[4:].isdigit() \
                or not 1 <= int(fsub[4:]) <= len(fobj.Shape.Faces) \
                or not any(edge.isSame(e) for e in fobj.Shape.Faces[int(fsub[4:]) - 1].Edges):
            raise GeometryError(f"{op}: face {params['face']} does not own {params['edge']}")
    else:
        owners = [i for i, f in enumerate(eobj.Shape.Faces, 1) if any(edge.isSame(e) for e in f.Edges)]
        if len(owners) != 1:
            raise GeometryError(f"{op}: {params['edge']} bounds {len(owners)} faces; name the face in face")
        fsub = f"Face{owners[0]}"
    face = eobj.Shape.getElement(fsub)
    try:
        if targets:
            if targets[0] == "to_face":
                tname, _, tsub = str(params["to_face"]).partition(".")
                tobj = _object(ctx, tname)
                if not tsub.startswith("Face") or not tsub[4:].isdigit() \
                        or not 1 <= int(tsub[4:]) <= len(tobj.Shape.Faces):
                    raise GeometryError(f"{op}: to_face {params['to_face']} is not a face; give 'Obj.FaceN'")
                target, what = _in_frame_of(eobj, tobj, tobj.Shape.getElement(tsub)), "target face"
            else:
                target, what = _point_of(ctx, params["to_point"], op, eobj), "target point"
            length = extend_length_to(face, edge, mode, target, what)
        _, report = extend_any(face, edge, length, mode)
        if targets:
            report["solved_length_mm"] = length
    except SurfaceUtilityError as exc:
        _fail(op, exc)
    obj = _doc(ctx).addObject("Part::FeaturePython", params.get("name", "Extend"))
    SurfaceExtendFeature.setup(obj, (eobj, esub), (eobj, fsub), length, mode)
    report.update({"edge": f"{eobj.Name}.{esub}", "face": f"{eobj.Name}.{fsub}"})
    _finish(ctx, obj, op, "extend_report", report)


def surface_trim(ctx: HandlerContext) -> None:
    """CAD.SURFACE.TRIM (SM-25): split faces by a tool and keep or discard pieces."""
    op, params = OPS["trim"], ctx.command.params
    opts = trim_options(params)
    source = _links(ctx, "target", op)
    tool = _links(ctx, "tool", op, kinds=("Face", "Edge"))
    if {o.Name for o, _ in source} & {o.Name for o, _ in tool}:
        raise GeometryError(f"{op}: the tool must be a different object from the target")
    _, Part = _foamcad()
    world = opts["world"]
    shape = Part.Compound(_faces_of(tool, world)) if _tool_has_faces(tool) else _tool_shape(tool, world)
    try:
        _, report = trim(_faces_of(source, world), shape, opts["mode"], opts["points"], opts["direction"],
                         opts["mutual"])
    except SurfaceUtilityError as exc:
        _fail(op, exc)
    obj = _doc(ctx).addObject("Part::FeaturePython", params.get("name", "Trim"))
    SurfaceTrimFeature.setup(obj, source, tool, opts["mode"], opts["points"], opts["direction"], opts["mutual"],
                             world)
    _finish(ctx, obj, op, "trim_report", report)
    # MD-A0063: the trimmed pieces lie on the source (and, mutual, on the tool); left shown, the two coincide
    # and draw as z-fighting fans. Hide a body the trim used whole, as Fair / Match / Edit Surface do.
    _hide_used_whole(source + (tool if opts["mutual"] else []))


def _hide_used_whole(links):
    """Hide each linked object whose faces were all used (whole object or every face named)."""
    for obj, subs in links:
        faces = getattr(getattr(obj, "Shape", None), "Faces", ())
        named = {s for s in subs if s}
        if faces and (not named or named >= {f"Face{i}" for i in range(1, len(faces) + 1)}):
            obj.Visibility = False


def surface_offset(ctx: HandlerContext) -> None:
    """CAD.SURFACE.OFFSET (SM-25): verified offset skin of faces at a signed distance."""
    op, params = OPS["offset"], ctx.command.params
    opts = offset_options(params)
    source = _links(ctx, "source", op)
    try:
        if opts.get("face_distances"):
            dists = _per_face(source, {k: (v, v) for k, v in opts["face_distances"].items()},
                              (opts["distance"], opts["distance"]))
            _, report = offset_per_face(_faces_of(source), [d[0] for d in dists], opts["tolerance"])
        else:
            _, report = offset(_faces_of(source), opts["distance"], opts["tolerance"])
    except SurfaceUtilityError as exc:
        _fail(op, exc)
    obj = _doc(ctx).addObject("Part::FeaturePython", params.get("name", "Offset"))
    SurfaceOffsetFeature.setup(obj, source, opts["distance"], opts["tolerance"], opts.get("face_distances"))
    _finish(ctx, obj, op, "offset_report", report)


def surface_thicken(ctx: HandlerContext) -> None:
    """CAD.SURFACE.THICKEN (SM-25, T2): verified solid between a first and a second offset of faces."""
    op, params = OPS["thicken"], ctx.command.params
    opts = _caller_input(thicken_options, params)
    result, target_name = _caller_input(result_options, params)  # T5: refuse a bad combination before any geometry
    source = _links(ctx, "source", op)
    for obj, subs in source:
        if subs == [""] and obj.Shape.Solids:
            raise GeometryError(f"{op}: {obj.Name} is a solid; thicken surfaces. For a solid use "
                                f"Solid > Thickness (CAD.SHELL)")
    target = _result_target(ctx, op, result, target_name, source) if result != "new" else None
    old = _replaced(ctx, op, params["replace"]) if params.get("replace") is not None else None
    faces = _faces_of(source)
    try:
        solid, report = thicken_walled(faces, opts["offset1"], opts["offset2"], opts["tolerance"], opts["reverse"],
                                       opts["walls"], opts["wall_direction"],
                                       _per_face(source, opts["face_offsets"], (opts["offset1"], opts["offset2"])))
    except SurfaceUtilityError as exc:
        if not getattr(exc, "error_code", ""):
            exc.error_code = "INVALID_GEOMETRY"  # the kernel could not build or verify it (input refusals carry INVALID_INPUT)
        _fail(op, exc)
    if opts["thickness"] is not None:
        report.update({"side": opts["side"], "thickness_mm": opts["thickness"]})
    name = params.get("name", "Thicken")
    if old is not None:  # replace: the feature rebuilt (its target shown again, then this one's own hide) under `name`
        from .assembly_operations import delete_resolved  # noqa: PLC0415 - assembly_operations imports handlers

        delete_resolved(ctx, old)
    # add / cut: the Thicken is the hidden tool, the boolean is the feature called `name` (CAD.POCKET pattern)
    obj = _doc(ctx).addObject("Part::FeaturePython", name if target is None else f"{name}_Thicken")
    proxy = SurfaceThickenFeature.setup(obj, source, opts["offset1"], opts["offset2"], opts["reverse"],
                                        opts["tolerance"], opts["walls"], opts["wall_direction"],
                                        opts["face_offsets"])
    # The recompute that builds the feature reuses this verified solid: one thicken per commit.
    proxy.seed(faces, (opts["offset1"], opts["offset2"], opts["reverse"], opts["tolerance"],
                       opts["walls"], opts["wall_direction"], tuple(sorted((opts["face_offsets"] or {}).items()))),
               solid)
    _finish(ctx, obj, op, "thicken_report", report)
    if target is not None:
        out = _combine_with_target(ctx, op, result, target, obj, name)
        report.update({"result": result, "target": target.Name, "feature": out.Name, "tool": obj.Name,
                       "result_volume_mm3": float(out.Shape.Volume)})


SURFACE_UTILITY_HANDLERS = {OPS["extend"]: surface_extend, OPS["trim"]: surface_trim,
                            OPS["offset"]: surface_offset, OPS["thicken"]: surface_thicken}
