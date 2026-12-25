# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-44: a half model mirrored and sewn with a solved centreline (``CAD.SURFACE.SYMMETRIC``).

Mirroring alone is not assumed smooth: a half whose surfaces do not meet the
mirror plane square-on gets a crease at the centreline. So every face of the
half that meets the plane along a boundary is constrained first, on its pole
grid, then checked with SM-30, then mirrored and sewn in one feature:

- G0: the boundary row of poles is projected onto the plane, so the seam curve
  lies in it exactly (a clamped B-spline boundary is its pole row's curve).
- G1 (and G2): the next row of poles takes the in-plane coordinates of the
  boundary row and keeps its distance from the plane. The cross derivative at
  the seam is then normal to the plane, so the surface meets it square-on and
  the mirror image shares its tangent plane (exact for non-rational patches).
- G2 needs no further pole: a surface meeting the plane square-on along the
  whole seam has the seam as a line of curvature, and the mirror image has the
  same normal curvatures by symmetry. It is still measured, not assumed.
- Each constrained face is judged against its own mirror image with the SM-27
  seam check (SM-30 sampling at section 12.1 tolerances); an unmet class is
  refused with the measured worst value.
- `locks` fix pole rows at the sides of each centreline face (as in
  CAD.SURFACE.EDIT). If the constraint has to move a locked pole the operation
  is refused naming the poles, and nothing is created: the half is never
  modified, the feature links to it.

The feature is parametric: editing the half re-solves the centreline, re-checks
it and re-sews. The pure helpers at the top have no FoamCAD dependency and are
unit-tested.
"""

from __future__ import annotations

from .face_links import followed
from .handlers import GeometryError, HandlerContext, _doc
from .match import CONTINUITIES, MatchError, SEARCH_MM, judge, met, order_of, seam_samples, surface_of
from . import surface_edit
from .sew import SewError, _refs, sew
from .surface_edit import LEVELS, PLANES, SIDES, displacement, locked_rows
from .surface_utils import _Feature, _faces_of, _finish, _foamcad, _length, _links

OP = "CAD.SURFACE.SYMMETRIC"
DEFAULT_TOLERANCE_MM = 1e-3
#: A pole this close to where it was has not moved (locks), and a cross row this
#: close to the plane is degenerate.
POLE_MM = 1e-6
EDGE_SAMPLES = 9


class SymmetricError(ValueError):
    """The half cannot be made symmetric as asked; the message says why."""


# ------------------------------------------------------------------ pure helpers


def seam_rows(side: str, nu: int, nv: int) -> tuple:
    """1-based pole indices of the boundary row at `side` and of the row next to it, aligned."""
    if side == "u0":
        return [(1, j) for j in range(1, nv + 1)], [(2, j) for j in range(1, nv + 1)]
    if side == "u1":
        return [(nu, j) for j in range(1, nv + 1)], [(nu - 1, j) for j in range(1, nv + 1)]
    if side == "v0":
        return [(i, 1) for i in range(1, nu + 1)], [(i, 2) for i in range(1, nu + 1)]
    return [(i, nv) for i in range(1, nu + 1)], [(i, nv - 1) for i in range(1, nu + 1)]


def constrain(grid: dict, side: str, nu: int, nv: int, plane: str, order: int, sign: float) -> dict:
    """The pole grid ({(i, j): (x, y, z)}) with its `side` constrained to the plane at `order`.

    `sign` is the side of the plane the half lies on (+1 or -1).
    """
    axis = PLANES[plane]
    out = dict(grid)
    edge, cross = seam_rows(side, nu, nv)
    for key in edge:
        out[key] = tuple(0.0 if k == axis else c for k, c in enumerate(grid[key]))
    if order == 0:
        return out
    for e, c in zip(edge, cross):
        height = grid[c][axis]
        if height * sign <= POLE_MM:
            where = "on the plane" if abs(height) <= POLE_MM else "across the plane"
            raise SymmetricError(f"pole {list(c)} next to the {side} seam lies {where} ({height:.6g} mm); "
                                 f"the surface cannot meet {plane} square-on there")
        out[c] = tuple(height if k == axis else v for k, v in enumerate(out[e]))
    return out


def moved(before: dict, after: dict) -> dict:
    """{pole: distance} for every pole that moved more than POLE_MM."""
    out = {}
    for key, p in before.items():
        d = sum((a - b) ** 2 for a, b in zip(p, after[key])) ** 0.5
        if d > POLE_MM:
            out[key] = d
    return out


def lock_conflicts(moves: dict, locks: dict, nu: int, nv: int) -> dict:
    """{pole: (side, distance)} for every moved pole a lock fixes."""
    fixed = locked_rows(locks, nu, nv)
    return {key: (fixed[key], d) for key, d in moves.items() if key in fixed}


def parse_locks(value) -> dict:
    """{side: k} from {side: "G0" | "G1" | "G2"}, as CAD.SURFACE.EDIT reads its locks."""
    try:
        return surface_edit.parse_locks(value)
    except GeometryError as exc:
        raise GeometryError(str(exc).replace(surface_edit.OP, OP)) from None


def options(params) -> dict:
    """Validate plane, continuity, locks, tolerance, solid and max_deformation (no FoamCAD needed)."""
    plane = str(params.get("plane", "")).upper()
    if plane not in PLANES:
        raise GeometryError(f"{OP}: plane must be XY, XZ or YZ (the mirror plane through the origin); "
                            f"got {params.get('plane')!r}")
    continuity = str(params.get("continuity", "G2")).upper()
    if continuity not in CONTINUITIES:
        raise GeometryError(f"{OP}: continuity must be G0, G1 or G2; got {params.get('continuity')!r}")
    solid = params.get("solid", False)
    if not isinstance(solid, bool):
        raise GeometryError(f"{OP}: solid must be true or false; got {solid!r}")
    plane2 = ""
    if params.get("plane2") is not None:
        plane2 = str(params["plane2"]).upper()
        if plane2 not in PLANES or plane2 == plane:
            raise GeometryError(f"{OP}: plane2 must be a second, different mirror plane (XY, XZ or YZ); "
                                f"got {params['plane2']!r} after {plane}")
    return {"plane": plane, "plane2": plane2, "continuity": continuity, "locks": parse_locks(params.get("locks")),
            "tolerance": _length(params, "tolerance", OP, default=DEFAULT_TOLERANCE_MM),
            "solid": solid,
            "max_deformation": (_length(params, "max_deformation", OP)
                                if "max_deformation" in params else None)}


def locks_text(locks: dict) -> list:
    return [f"{side}:{LEVELS[k]}" for side, k in sorted(locks.items())]


def locks_from_text(items) -> dict:
    return {side: LEVELS.index(level) for side, _, level in (str(t).partition(":") for t in items)}


# ------------------------------------------------------------------ kernel side


def _height(point, axis):
    return (point.x, point.y, point.z)[axis]


def _on_plane(edge, axis):
    lo, hi = edge.FirstParameter, edge.LastParameter
    return all(abs(_height(edge.valueAt(lo + (hi - lo) * k / (EDGE_SAMPLES - 1)), axis)) <= SEARCH_MM
               for k in range(EDGE_SAMPLES))


def half_sign(faces, plane):
    """+1 or -1: the side of the plane the half lies on; refuses a half across the plane."""
    axis = PLANES[plane]
    lo = min((f.BoundBox.XMin, f.BoundBox.YMin, f.BoundBox.ZMin)[axis] for f in faces)
    hi = max((f.BoundBox.XMax, f.BoundBox.YMax, f.BoundBox.ZMax)[axis] for f in faces)
    if lo < -SEARCH_MM and hi > SEARCH_MM:
        raise SymmetricError(f"the half spans {plane} ({lo:.4g} to {hi:.4g} mm across it); "
                             f"model one side only")
    if max(abs(lo), abs(hi)) <= SEARCH_MM:
        raise SymmetricError(f"the half lies on {plane}; there is nothing to mirror")
    return 1.0 if hi > SEARCH_MM else -1.0


def _grid(s):
    return {(i + 1, j + 1): (p.x, p.y, p.z) for i, row in enumerate(s.getPoles()) for j, p in enumerate(row)}


def _checked(face, ref, plane, order):
    """SM-30 on the seam of `face` against its own mirror image; refuses an unmet class."""
    FoamApp, _ = _foamcad()
    axis = PLANES[plane]
    image = face.mirror(FoamApp.Vector(0, 0, 0), FoamApp.Vector(*(1.0 if k == axis else 0.0 for k in range(3))))
    seam = judge(face, image)
    if not met(seam, order):
        key = next(k for k in ("g0", "g1", "g2")[:order + 1] if seam[k] != "pass")
        worst = seam["worst"][key]
        where = f" worst {worst['value']:.4g} at {worst['point']}" if worst else ""
        why = f" ({'; '.join(seam['inconclusive_reasons'])})" if seam["inconclusive_reasons"] else ""
        raise SymmetricError(f"the centreline of {ref} does not reach {CONTINUITIES[order]} against its "
                             f"mirror image: {key} {seam[key]},{where}{why}")
    return seam


def _as_is(face, ref, plane, order, why):
    """A face that is kept as it is (poles not moved): a rational or trimmed skin, or a face of a solid half. Its
    seam against its mirror image is measured (SM-30) and must already meet `order`; otherwise the refusal says
    why the face stays and what was measured."""
    try:
        seam = _checked(face, ref, plane, order)
    except SymmetricError as exc:
        raise SymmetricError(f"{why}, so its centreline stays as it is, and that does not reach "
                             f"{CONTINUITIES[order]}: {exc}") from None
    except Exception as exc:  # noqa: BLE001 - OCCT cannot measure every surface; say so rather than leak it
        raise SymmetricError(f"{why}, so its centreline stays as it is, and the seam could not be measured "
                             f"({type(exc).__name__}: {exc})") from None
    return face, {"face": ref, "sides": [], "poles_moved": 0, "deformation_mm": 0.0, "seam": seam,
                  "kept_as_is": why}


def centreline(face, ref, plane, order, sign, locks):
    """Constrain one face that meets the plane along an edge. Returns (face, report).

    A planar face is kept as it is (a floor or bulkhead square to the plane
    already matches its mirror; an oblique one fails the check).
    """
    FoamApp, _ = _foamcad()
    if face.Surface.TypeId == "Part::GeomPlane":
        return face, {"face": ref, "sides": [], "poles_moved": 0, "deformation_mm": 0.0,
                      "seam": _checked(face, ref, plane, order)}
    axis = PLANES[plane]
    try:
        s = surface_of(face, ref)
    except MatchError as exc:
        return _as_is(face, ref, plane, order, f"{ref} meets {plane} along an edge but {exc}")
    gaps = {side: max(abs(_height(p, axis)) for p in seam_samples(s, side)) for side in SIDES}
    sides = [side for side in SIDES if gaps[side] <= SEARCH_MM]
    if not sides:
        nearest = min(gaps, key=gaps.get)
        raise SymmetricError(f"{ref} meets {plane} along an edge that is not a boundary of its "
                             f"surface (nearest side {nearest} is {gaps[nearest]:.4g} mm off); split it there")
    nu, nv = s.NbUPoles, s.NbVPoles
    before = after = _grid(s)
    for side in sides:
        if (nu if side[0] == "u" else nv) < order + 1:
            raise SymmetricError(f"{ref} has too few pole rows across {side} for {CONTINUITIES[order]}; "
                                 f"Rebuild it (Surface > Rebuild) with more poles first")  # M7 D-B043-7
        after = constrain(after, side, nu, nv, plane, order, sign)
    moves = moved(before, after)
    conflicts = lock_conflicts(moves, locks, nu, nv)
    if conflicts:
        worst = max(d for _, d in conflicts.values())
        listed = ", ".join(f"{list(k)} ({v[0]})" for k, v in sorted(conflicts.items())[:6])
        raise SymmetricError(f"the {CONTINUITIES[order]} centreline of {ref} must move locked poles "
                             f"{listed} by up to {worst:.4g} mm; the locks are incompatible with the "
                             f"constraint. Unlock those sides or lower the continuity")
    c = s.copy()
    for key in moves:
        c.setPole(*key, FoamApp.Vector(*after[key]))
    out = c.toShape().Faces[0]
    if face.Orientation == "Reversed":
        out.reverse()
    return out, {"face": ref, "sides": sides, "seam_gap_before_mm": max(gaps[k] for k in sides),
                 "poles_moved": len(moves), "deformation_mm": displacement(s, c),
                 "seam": _checked(out, ref, plane, order)}


def solid_half_volume(links):
    """Volume of the half when every link is a whole solid (a Thicken half model), else None."""
    if not links or any([s for s in (subs or []) if s] or not obj.Shape.Solids for obj, subs in links):
        return None
    return sum(abs(sol.Volume) for obj, _ in links for sol in obj.Shape.Solids)


def symmetrize(faces, refs, plane, continuity, locks=None, tolerance=DEFAULT_TOLERANCE_MM, solid=False,
               max_deformation=None, half_volume=None, plane2=""):
    """The half constrained at the centreline, mirrored and sewn. Returns (shape, report).

    `half_volume` marks a solid half model (a Thicken with walls=direction): its faces on the mirror plane are
    the cut wall, dropped (the mirror image closes the solid there), the result is a solid, and its volume must
    be twice `half_volume`.
    """
    FoamApp, _ = _foamcad()
    if plane2:
        # D5 (R2-B16): a quarter model, mirrored about two planes. The first plane is solved and sewn as a
        # half; that shell, one side of the second plane, is then the half of the second solve.
        if half_volume is not None:
            raise SymmetricError("a solid half model cannot be mirrored about two planes; mirror the shell")
        first, report = symmetrize(faces, refs, plane, continuity, locks, tolerance, False, max_deformation)
        second_refs = [f"face {i} of the {plane} mirror" for i in range(1, len(first.Faces) + 1)]
        whole, report2 = symmetrize(first.Faces, second_refs, plane2, continuity, {}, tolerance, solid,
                                    max_deformation)
        classes = [r["achieved"] for r in (report, report2)]
        report2["first_plane"] = report
        report2["planes"] = [plane, plane2]
        report2["achieved"] = min(classes, key=lambda a: CONTINUITIES.index(a) if a in CONTINUITIES else -1)
        return whole, report2
    if half_volume is not None:
        solid = True  # BUG-1210: a solid half closes as a solid (wave D dropped this line with the plane2 branch)
    order, locks, axis = order_of(continuity), locks or {}, PLANES[plane]
    if not faces:
        raise SymmetricError("the half has no faces")
    sign = half_sign(faces, plane)
    normal = FoamApp.Vector(*(1.0 if k == axis else 0.0 for k in range(3)))
    half, seams, walls = [], [], []
    for face, ref in zip(faces, refs):
        box = face.BoundBox
        if max(abs((box.XMin, box.YMin, box.ZMin)[axis]), abs((box.XMax, box.YMax, box.ZMax)[axis])) <= SEARCH_MM:
            if half_volume is not None:
                walls.append(ref)
                continue
            raise SymmetricError(f"{ref} lies on {plane}; a face on the mirror plane would be doubled")
        if any(_on_plane(e, axis) for e in face.Edges if not e.Degenerated):
            if half_volume is not None:  # a verified solid: its skins are mirrored exactly as they are
                face, report = _as_is(face, ref, plane, order, f"{ref} is a face of a solid half (a Thicken result)")
            else:
                face, report = centreline(face, ref, plane, order, sign, locks)
            seams.append(report)
        half.append(face)
    if not seams:
        raise SymmetricError(f"no face of the half meets {plane} along an edge (within {SEARCH_MM} mm); "
                             f"the mirror would not join it")
    deformation = max(r["deformation_mm"] for r in seams)
    if max_deformation is not None and deformation > max_deformation:
        worst = max(seams, key=lambda r: r["deformation_mm"])["face"]
        raise SymmetricError(f"the centreline constraint moves {worst} {deformation:.4g} mm, above "
                             f"max_deformation {max_deformation:.4g} mm")
    mirrored = [f.mirror(FoamApp.Vector(0, 0, 0), normal) for f in half]
    try:
        shape, sewn = sew(half + mirrored, list(refs) + [f"mirror of {r}" for r in refs], tolerance, solid)
    except SewError as exc:
        raise SymmetricError(f"sewing the half to its mirror: {exc}") from None
    achieved = min((r["seam"]["achieved"] for r in seams), key=lambda a: CONTINUITIES.index(a)
                   if a in CONTINUITIES else -1)
    extra = {}
    if half_volume is not None:
        volume = abs(shape.Volume)
        if len(shape.Solids) != 1 or not shape.isValid() or abs(volume - 2 * half_volume) > 1e-4 * 2 * half_volume:
            raise SymmetricError(f"the sewn halves are not one valid solid of twice the half's volume "
                                 f"({len(shape.Solids)} solid(s), valid {shape.isValid()}, volume {volume:.6g} mm3 "
                                 f"against 2 x {half_volume:.6g})")
        extra = {"half_volume_mm3": half_volume, "volume_mm3": volume, "wall_faces_dropped": walls}
    return shape, {**extra, "plane": plane, "continuity": continuity, "achieved": achieved,
                   "half_side": "+" if sign > 0 else "-", "locks": locks_text(locks),
                   "centreline_faces": seams, "max_deformation_mm": deformation, "sew": sewn,
                   "method": "pole_row_constraint",
                   "evidence": "SM-30 sampled seam check against the mirror image; not a formal proof"}


class SymmetricFeature(_Feature):
    """FeaturePython: the half, its centreline solved, mirrored and sewn; the half is untouched."""

    def __init__(self, obj):
        obj.Proxy = self

    @staticmethod
    def setup(obj, half, plane, continuity, locks, tolerance, solid, max_deformation, plane2=""):
        group = "Symmetric"
        obj.addProperty("App::PropertyLinkSubList", "Half", group, "Faces of the half model")
        obj.addProperty("App::PropertyEnumeration", "Plane", group, "Mirror plane through the origin")
        obj.addProperty("App::PropertyEnumeration", "Continuity", group, "G0, G1 or G2 at the centreline")
        obj.addProperty("App::PropertyStringList", "Locks", group, "Locked sides, 'side:level'")
        obj.addProperty("App::PropertyLength", "Tolerance", group, "Sewing tolerance")
        obj.addProperty("App::PropertyBool", "Solid", group, "Make the closed shell a solid")
        obj.addProperty("App::PropertyLength", "MaxDeformation", group, "Largest allowed movement (0: no limit)")
        obj.addProperty("App::PropertyString", "Plane2", group, "Second mirror plane (a quarter model), or empty")
        obj.addProperty("App::PropertyString", "Achieved", group, "Measured centreline class (read-only)")
        obj.addProperty("App::PropertyFloat", "Deformation", group, "Largest movement in mm (read-only)")
        obj.Plane, obj.Continuity = list(PLANES), list(CONTINUITIES)
        obj.Half, obj.Plane, obj.Continuity = half, plane, continuity
        obj.Locks, obj.Tolerance, obj.Solid = locks_text(locks), tolerance, solid
        obj.MaxDeformation = max_deformation or 0.0
        obj.Plane2 = plane2 or ""
        for prop in ("Achieved", "Deformation"):
            obj.setEditorMode(prop, 1)
        SymmetricFeature(obj)

    @followed()
    def execute(self, obj):
        shape, report = symmetrize(_faces_of(obj.Half), _refs(obj.Half), obj.Plane, obj.Continuity,
                                   locks_from_text(obj.Locks), float(obj.Tolerance), bool(obj.Solid),
                                   float(obj.MaxDeformation) or None, solid_half_volume(obj.Half),
                                   getattr(obj, "Plane2", "") or "")
        obj.Shape = shape
        obj.Achieved = report["achieved"]
        obj.Deformation = report["max_deformation_mm"]


def surface_symmetric(ctx: HandlerContext) -> None:
    """CAD.SURFACE.SYMMETRIC (SM-44): solve the centreline of a half model, mirror and sew it."""
    params = ctx.command.params
    opts = options(params)
    half = _links(ctx, "half", OP)
    try:
        _, report = symmetrize(_faces_of(half), _refs(half), opts["plane"], opts["continuity"], opts["locks"],
                               opts["tolerance"], opts["solid"], opts["max_deformation"], solid_half_volume(half),
                               opts["plane2"])
    except SymmetricError as exc:
        raise GeometryError(f"{OP}: {exc}") from None
    obj = _doc(ctx).addObject("Part::FeaturePython", params.get("name", "Symmetric"))
    SymmetricFeature.setup(obj, half, opts["plane"], opts["continuity"], opts["locks"], opts["tolerance"],
                           opts["solid"], opts["max_deformation"], opts["plane2"])
    for source, _ in half:  # BUG-2237: the App property, so a scheduled (headless worker) run hides it too
        source.Visibility = False
    if not report["sew"]["closed"] and opts["solid"] is False:  # M7 D-B043-7: information, not a warning
        report["note"] = (f"{obj.Label} is an open shell (a surface body): {report['sew']['free_edge_count']} "
                          f"free edge(s) after sewing at {opts['tolerance']:g} mm")
    _finish(ctx, obj, OP, "symmetric_report", report)


SYMMETRIC_HANDLERS = {OP: surface_symmetric}
