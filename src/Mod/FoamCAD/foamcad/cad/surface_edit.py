# SPDX-License-Identifier: LGPL-2.1-or-later
"""SM-40: edit a B-spline face's poles, knots and degree (``CAD.SURFACE.EDIT``).

The surface counterpart of ``CAD.CURVE.EDIT`` (SM-17), and the MCP form of the
canvas pole editor.

Ownership. A generated patch (Loft, Network, Fill, Match...) recomputes from its
own inputs, so editing its Shape in place would be erased by the next
recompute. The edit is therefore a feature of its own, like Match: it links the
source face and stores the edits as an ordered list of steps (pole moves with
explicit per-pole deltas, knot insertions, degree raises). Every recompute
rebuilds the source surface and replays the steps, so the generator still
drives the patch and the edits survive. A later edit of the same patch appends
to the same feature (one feature per edited face). If the source's pole grid
or degrees change, the stored indices no longer name the same poles; the replay
then refuses with the old and new grids rather than moving the wrong poles.

Locks. ``locks`` names the boundaries whose continuity must not change, as
``{side: "G0" | "G1" | "G2"}``. On a clamped B-spline, position and the first
k cross derivatives at a boundary depend only on the k + 1 pole rows next to
it, so a lock is exact by construction: a move touching a locked row is refused
and the patch is unchanged.

Symmetry. ``symmetry`` ("XY" / "XZ" / "YZ", the global planes) moves each
moved pole's mirror partner by the mirrored delta; a pole on the plane keeps
only the in-plane part of its move.

The pure helpers at the top have no FoamCAD dependency and are unit-tested.
"""

from __future__ import annotations

import json

from ..facade.envelope import OperationArtifact
from ..facade.params import input_error
from .face_links import followed, remember
from .handlers import GeometryError, HandlerContext, _doc, _object, _recompute, _record
from .units import UnitError, to_mm, to_scalar

OP = "CAD.SURFACE.EDIT"
ACTIONS = ("move_poles", "insert_knot", "raise_degree", "remove_knot", "reduce_degree", "set_weights")
#: The parametric directions a knot is inserted in.
DIRECTIONS = ("u", "v")
#: The parameters each action reads besides target, action and name.
ACTION_PARAMS = {
    "move_poles": ("moves", "poles", "delta", "normal", "locks", "symmetry"),
    "insert_knot": ("direction", "parameter", "multiplicity"),
    "raise_degree": ("u_degree", "v_degree"),
    "remove_knot": ("direction", "knot", "tolerance", "locks"),
    "reduce_degree": ("u_degree", "v_degree", "tolerance", "locks"),
    "set_weights": ("poles", "weights"),
}
#: D5 (R2-m56): a pole weight stays within these bounds.
WEIGHT_RANGE = (1e-3, 1e3)
#: B3: the default bound (mm) on how far removing a knot or reducing the degree may move the surface.
REMOVE_TOLERANCE_MM = 0.01
SIDES = ("u0", "u1", "v0", "v1")
LEVELS = ("G0", "G1", "G2")
#: Mirror plane -> the coordinate it negates.
PLANES = {"XY": 2, "XZ": 1, "YZ": 0}
#: Two poles are mirror partners when they mirror within this distance (mm).
MIRROR_MM = 1e-4
#: Sampling grid for the reported deformation.
SAMPLES = 24
MAX_DEGREE = 25


class SurfaceEditError(ValueError):
    """The edit cannot be applied or replayed; the message says why."""


# ------------------------------------------------------------------ pure helpers


def parse_locks(value) -> dict:
    """{side: k} from {side: "G0" | "G1" | "G2"}; k + 1 pole rows at that side are fixed."""
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise GeometryError(f"{OP}: locks must be a mapping of side to continuity, e.g. "
                            f"{{\"u0\": \"G1\"}}; got {value!r}")
    out = {}
    for side, level in value.items():
        if side not in SIDES:
            raise GeometryError(f"{OP}: locks side {side!r} is not one of {', '.join(SIDES)}")
        level = str(level).upper()
        if level == "NONE":
            continue
        if level not in LEVELS:
            raise GeometryError(f"{OP}: locks {side} must be G0, G1 or G2; got {value[side]!r}")
        out[side] = LEVELS.index(level)
    return out


def locked_rows(locks: dict, nu: int, nv: int) -> dict:
    """{(i, j): side} for every 1-based pole a lock fixes."""
    out = {}
    for side, k in locks.items():
        rows = range(1, min(k + 1, nu if side[0] == "u" else nv) + 1)
        if side in ("u1", "v1"):
            rows = [(nu if side == "u1" else nv) + 1 - r for r in rows]
        for r in rows:
            for c in range(1, (nv if side[0] == "u" else nu) + 1):
                out.setdefault((r, c) if side[0] == "u" else (c, r), side)
    return out


def parse_pole(value, nu: int, nv: int):
    if (not isinstance(value, (list, tuple)) or len(value) != 2
            or not all(isinstance(i, int) and not isinstance(i, bool) for i in value)):
        raise GeometryError(f"{OP}: a pole is [u_index, v_index] (1-based); got {value!r}")
    i, j = value
    if not (1 <= i <= nu and 1 <= j <= nv):
        raise GeometryError(f"{OP}: pole {list(value)} is outside the {nu} x {nv} pole grid")
    return (i, j)


def mirror(point, plane: str):
    axis = PLANES[plane]
    return tuple(-c if k == axis else c for k, c in enumerate(point))


def mirror_partners(grid: dict, plane: str, tolerance: float = MIRROR_MM) -> dict:
    """{pole: partner} for every pole of *grid* ({(i, j): (x, y, z)}) with a mirror image.

    A pole on the plane is its own partner. Poles without a partner are left out.
    """
    out = {}
    for key, p in grid.items():
        q = mirror(p, plane)
        best, gap = None, tolerance
        for other, r in grid.items():
            d = sum((a - b) ** 2 for a, b in zip(q, r)) ** 0.5
            if d <= gap:
                best, gap = other, d
        if best is not None:
            out[key] = best
    return out


def symmetric_moves(moves: dict, grid: dict, plane: str) -> tuple:
    """Add each moved pole's mirror partner. Returns (moves, notes); refuses conflicts."""
    partners = mirror_partners(grid, plane)
    out, notes = dict(moves), []
    for pole, delta in moves.items():
        partner = partners.get(pole)
        if partner is None:
            raise GeometryError(f"{OP}: pole {list(pole)} has no mirror partner across {plane} within "
                                f"{MIRROR_MM} mm; the patch is not symmetric there")
        image = mirror(delta, plane)
        if partner == pole:
            kept = tuple(0.0 if k == PLANES[plane] else c for k, c in enumerate(delta))
            if kept != tuple(delta):
                notes.append(f"pole {list(pole)} lies on {plane}; it keeps only the in-plane part of the move")
            out[pole] = kept
            continue
        if partner in moves and any(abs(a - b) > 1e-9 for a, b in zip(moves[partner], image)):
            raise GeometryError(f"{OP}: poles {list(pole)} and {list(partner)} are mirror partners across "
                                f"{plane} but are given moves that are not mirror images")
        out[partner] = image
    return out, notes


def step_json(step: dict) -> str:
    return json.dumps(step, sort_keys=True)


# ------------------------------------------------------------------ kernel side


def _foamcad():
    import FoamApp  # noqa: PLC0415
    import Part  # noqa: PLC0415

    return FoamApp, Part


def surface_of(face):
    """The face's untrimmed B-spline surface (a copy), or SurfaceEditError."""
    s = face.Surface
    if s.TypeId != "Part::GeomBSplineSurface":
        try:
            s = face.toNurbs().Faces[0].Surface
        except Exception as exc:  # noqa: BLE001 - reported
            raise SurfaceEditError(f"the face cannot be converted to a B-spline surface ({exc})") from None
    s = s.copy()
    if abs(s.toShape().Area - face.Area) > 1e-6 * max(face.Area, 1.0):
        raise SurfaceEditError("the face is trimmed; pole editing needs an untrimmed patch (its "
                               "boundary is the surface's own boundary)")
    return s


def grid_of(s) -> dict:
    return {(i + 1, j + 1): (p.x, p.y, p.z) for i, row in enumerate(s.getPoles()) for j, p in enumerate(row)}


def signature(s) -> list:
    """What the stored pole indices depend on: [NbUPoles, NbVPoles, UDegree, VDegree]."""
    return [s.NbUPoles, s.NbVPoles, s.UDegree, s.VDegree]


def apply_step(s, step: dict) -> None:
    """Apply one stored step to *s* in place."""
    FoamApp, _ = _foamcad()
    action = step["action"]
    if action == "move_poles":
        for i, j, dx, dy, dz in step["moves"]:
            if not (1 <= i <= s.NbUPoles and 1 <= j <= s.NbVPoles):
                raise SurfaceEditError(f"pole [{i}, {j}] is outside the {s.NbUPoles} x {s.NbVPoles} grid")
            s.setPole(i, j, s.getPole(i, j) + FoamApp.Vector(dx, dy, dz))
    elif action == "insert_knot":
        lo, hi = (s.bounds()[0:2] if step["direction"] == "u" else s.bounds()[2:4])
        if not lo < step["value"] < hi:
            raise SurfaceEditError(f"knot {step['value']:g} is outside the {step['direction']} range")
        (s.insertUKnot if step["direction"] == "u" else s.insertVKnot)(step["value"], step["multiplicity"], 1e-9)
    elif action == "raise_degree":
        s.increaseDegree(max(step["u"], s.UDegree), max(step["v"], s.VDegree))
    elif action == "remove_knot":
        before = s.copy()
        removed = (s.removeUKnot if step["direction"] == "u" else s.removeVKnot)(step["index"], 0, step["tolerance"])
        if not removed:
            raise SurfaceEditError(f"knot {step['index']} of the {step['direction']} direction cannot be "
                                   f"removed within {step['tolerance']:g} mm")
        holds = _holds(step)
        if holds:
            _hold(before, s, holds, f"removing knot {step['index']}")
        gap = displacement(before, s)
        if gap > step["tolerance"]:
            raise SurfaceEditError(f"removing knot {step['index']} moves the surface {gap:.3g} mm "
                                   f"(tolerance {step['tolerance']:g} mm)")
    elif action == "reduce_degree":
        reduce_degree(s, step["u"], step["v"], step["tolerance"], _holds(step))
    elif action == "set_weights":
        for i, j, w in step["weights"]:
            if not (1 <= i <= s.NbUPoles and 1 <= j <= s.NbVPoles):
                raise SurfaceEditError(f"pole [{i}, {j}] is outside the {s.NbUPoles} x {s.NbVPoles} grid")
            s.setWeight(i, j, float(w))
    else:
        raise SurfaceEditError(f"unknown stored step {action!r}")


def _holds(step) -> dict:
    """{side: k} of a stored step's locks (BUG-932)."""
    return {side: LEVELS.index(level) for side, level in (step.get("locks") or {}).items()}


def _hold(before, s, holds, what) -> None:
    """BUG-932: make *s* (already edited) keep *before*'s G0..Gk along each held side, re-fitting its poles on
    its own knots with those boundary rows solved first when the edit alone did not; refuses when it cannot."""
    from . import surface_fit as fit  # noqa: PLC0415
    from .surface_rework import _rational, _surface, held_poles, hold_report  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415

    def failed(report):
        return [f"{side} {r['requested']} (gap {r['g0_mm']:.3g} mm, angle {r['g1_deg']:.3g} deg)"
                for side, r in report.items() if not r["held"]]

    if not failed(hold_report(before, s, holds)):
        return
    if _rational(before) or _rational(s):
        raise SurfaceEditError(f"{what} changes the locked boundary and the surface is rational; the locks are "
                               f"re-fitted on polynomial surfaces only. Clear the locks or convert the surface")
    u0, u1, v0, v1 = s.bounds()

    def normalised(knots, mults, lo, hi):
        return np.array([(k - lo) / (hi - lo) for k, m in zip(knots, mults) for _ in range(m)])

    ku = normalised(s.getUKnots(), s.getUMultiplicities(), u0, u1)
    kv = normalised(s.getVKnots(), s.getVMultiplicities(), v0, v1)
    try:
        out = _surface(held_poles(before, ku, s.UDegree, kv, s.VDegree, holds), ku, kv, s.UDegree, s.VDegree,
                       (u0, u1, v0, v1))
    except fit.FitError as exc:
        raise SurfaceEditError(f"{what}: {exc}") from None
    bad = failed(hold_report(before, out, holds))
    if bad:
        raise SurfaceEditError(f"{what} cannot keep the locked boundary continuity: {'; '.join(bad)}; clear "
                               f"or relax the locks")
    _assign(s, out)


def reduce_degree(s, du: int, dv: int, tolerance: float, holds=None) -> float:
    """Reduce *s* in place to degrees du, dv by a least-squares re-fit on the lower-degree knot vectors.

    Each step down keeps the continuity of every interior knot (a simple knot disappears). *holds*
    ({side: k}) keep G0..Gk with the source along those sides (BUG-932). Refuses a rational surface, and a
    result that moves the surface more than *tolerance*. Returns the largest movement in mm.
    """
    from . import surface_fit as fit  # noqa: PLC0415
    from .surface_rework import _rational, _surface, held_poles, hold_report  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415

    if _rational(s):
        raise SurfaceEditError("the surface is rational; reduce_degree fits polynomial patches. Convert "
                               "it with Rebuild Surface, or keep the degree")
    before = s.copy()
    u0, u1, v0, v1 = s.bounds()

    def knots(distinct, mults, lo, hi, degree, target):
        norm = [(k - lo) / (hi - lo) for k in distinct]
        while degree > target:
            full, degree = fit.reduced_knots(norm, mults, degree)
            norm, mults = fit.mults_and_knots(full)
        return np.array([k for k, m in zip(norm, mults) for _ in range(m)]), degree

    ku, new_du = knots(s.getUKnots(), s.getUMultiplicities(), u0, u1, s.UDegree, du)
    kv, new_dv = knots(s.getVKnots(), s.getVMultiplicities(), v0, v1, s.VDegree, dv)
    try:
        poles = held_poles(s, ku, new_du, kv, new_dv, holds or {})
    except fit.FitError as exc:
        raise SurfaceEditError(str(exc)) from None
    out = _surface(poles, ku, kv, new_du, new_dv, (u0, u1, v0, v1))
    if holds:
        report = hold_report(before, out, holds)
        bad = [f"{side} {r['requested']} (gap {r['g0_mm']:.3g} mm, angle {r['g1_deg']:.3g} deg)"
               for side, r in report.items() if not r["held"]]
        if bad:
            raise SurfaceEditError(f"reducing the degree to {new_du}/{new_dv} cannot keep the locked boundary "
                                   f"continuity: {'; '.join(bad)}; clear or relax the locks")
    gap = displacement(before, out)
    if gap > tolerance:
        raise SurfaceEditError(f"reducing the degree to {new_du}/{new_dv} moves the surface {gap:.3g} mm "
                               f"(tolerance {tolerance:g} mm); raise the tolerance or keep the degree")
    _assign(s, out)
    return gap


def _assign(s, new) -> None:
    """Make *s* equal to *new* in place (poles, knots, degrees)."""
    s.buildFromPolesMultsKnots(new.getPoles(), new.getUMultiplicities(), new.getVMultiplicities(),
                               new.getUKnots(), new.getVKnots(), False, False, new.UDegree, new.VDegree)


def replay(s, steps) -> None:
    for step in steps:
        apply_step(s, step)


def displacement(before, after, n=SAMPLES) -> float:
    """Largest |after(u,v) - before(u,v)| over a grid; the edits keep the domain."""
    u0, u1, v0, v1 = before.bounds()
    worst = 0.0
    for a in range(n + 1):
        for b in range(n + 1):
            u, v = u0 + (u1 - u0) * a / n, v0 + (v1 - v0) * b / n
            worst = max(worst, (after.value(u, v) - before.value(u, v)).Length)
    return worst


def as_face(s, reversed_):
    face = s.toShape().Faces[0]
    if reversed_:
        face.reverse()
    return face


class SurfaceEditFeature:
    """FeaturePython: the source face with stored pole/knot/degree edits replayed on top."""

    def __init__(self, obj):
        obj.Proxy = self

    @staticmethod
    def setup(obj, source, grid):
        group = "SurfaceEdit"
        obj.addProperty("App::PropertyLinkSub", "Source", group, "Face whose surface is edited")
        obj.addProperty("App::PropertyStringList", "Steps", group, "Edits replayed in order (JSON)")
        obj.addProperty("App::PropertyIntegerList", "Grid", group,
                        "Source poles U, V and degrees U, V the steps were written for")
        obj.addProperty("App::PropertyFloat", "Deformation", group,
                        "Largest movement from the source surface in mm (read-only)")
        obj.Source, obj.Grid = source, list(grid)
        obj.setEditorMode("Deformation", 1)
        SurfaceEditFeature(obj)

    @staticmethod
    def base(obj):
        """The source surface and whether the source face is reversed."""
        src, (sub,) = obj.Source
        face = src.Shape.getElement(sub)
        s = surface_of(face)
        if signature(s) != list(obj.Grid):
            nu, nv, du, dv = obj.Grid
            raise SurfaceEditError(f"{src.Name}.{sub} changed from {nu} x {nv} poles (degree {du}/{dv}) to "
                                   f"{s.NbUPoles} x {s.NbVPoles} (degree {s.UDegree}/{s.VDegree}); its "
                                   f"{len(obj.Steps)} stored edit(s) name poles by index and no longer "
                                   f"apply. Undo the source change, or delete {obj.Name} and edit again")
        return s, face.Orientation == "Reversed"

    @staticmethod
    def surface(obj):
        s, reversed_ = SurfaceEditFeature.base(obj)
        source = s.copy()
        replay(s, [json.loads(t) for t in obj.Steps])
        return source, s, reversed_

    @followed("Source")
    def execute(self, obj):
        source, s, reversed_ = self.surface(obj)
        obj.Shape = as_face(s, reversed_)
        obj.Deformation = displacement(source, s)

    def onDocumentRestored(self, obj):
        obj.Proxy = self
        remember(obj)

    def __getstate__(self):
        return None

    def __setstate__(self, state):
        pass


# ------------------------------------------------------------------ handler


def _target(ctx):
    """(existing edit feature or None, source link, source face)."""
    params = ctx.command.params
    if "target" not in params:
        raise GeometryError(f"{OP}: target is required ('Obj.FaceN', or a patch made by {OP})")
    name, _, sub = str(params["target"]).partition(".")
    obj = _object(ctx, name)
    if isinstance(getattr(obj, "Proxy", None), SurfaceEditFeature):
        if sub not in ("", "Face1"):
            raise GeometryError(f"{OP}: {name} is one face; give {name} or {name}.Face1")
        return obj, obj.Source, None
    faces = getattr(getattr(obj, "Shape", None), "Faces", ())
    if not sub:
        if len(faces) != 1:
            raise GeometryError(f"{OP}: {name} has {len(faces)} faces; give 'Obj.FaceN'")
        sub = "Face1"
    if not sub.startswith("Face") or not sub[4:].isdigit() or not 1 <= int(sub[4:]) <= len(faces):
        raise GeometryError(f"{OP}: {params['target']} is not a face of {name} ({len(faces)} faces)")
    return None, (obj, (sub,)), faces[int(sub[4:]) - 1]


def _vector(value, key):
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise GeometryError(f"{OP}: {key} must be [x, y, z] lengths; got {value!r}")
    try:
        return tuple(to_mm(c) for c in value)
    except UnitError as exc:
        raise GeometryError(f"{OP}: {key}: {exc}") from None


def _move_list(params, s) -> dict:
    """{pole: delta} from `moves`, or `poles` with `delta` or `normal`."""
    nu, nv = s.NbUPoles, s.NbVPoles
    given = [k for k in ("moves", "poles") if params.get(k) is not None]
    if len(given) != 1:
        raise GeometryError(f"{OP}: move_poles takes either moves=[{{poles, delta}}...] or poles with "
                            f"delta or normal")
    if params.get("moves") is not None:
        if params.get("delta") is not None or params.get("normal") is not None:
            raise GeometryError(f"{OP}: delta and normal go inside each entry of moves")
        groups = params["moves"]
        if not isinstance(groups, (list, tuple)) or not groups:
            raise GeometryError(f"{OP}: moves must be a non-empty list of {{poles, delta | normal}}")
    else:
        groups = [{k: params.get(k) for k in ("poles", "delta", "normal")}]
    out = {}
    for group in groups:
        if not isinstance(group, dict):
            raise GeometryError(f"{OP}: every entry of moves is {{poles, delta | normal}}; got {group!r}")
        poles = group.get("poles")
        if not isinstance(poles, (list, tuple)) or not poles:
            raise GeometryError(f"{OP}: poles must be a non-empty list of [u_index, v_index]")
        keys = [parse_pole(p, nu, nv) for p in poles]
        if (group.get("delta") is None) == (group.get("normal") is None):
            raise GeometryError(f"{OP}: give exactly one of delta [x, y, z] or normal (a signed length)")
        for key in keys:
            if group.get("delta") is not None:
                delta = _vector(group["delta"], "delta")
            else:
                try:
                    distance = to_mm(group["normal"])
                except UnitError as exc:
                    raise GeometryError(f"{OP}: normal: {exc}") from None
                p = s.getPole(*key)
                n = s.normal(*s.parameter(p))
                delta = (n.x * distance, n.y * distance, n.z * distance)
            if key in out:
                delta = tuple(a + b for a, b in zip(out[key], delta))
            out[key] = delta
    return out


def _move_poles(ctx, s, report) -> dict:
    params = ctx.command.params
    moves = _move_list(params, s)
    locks = parse_locks(params.get("locks"))
    periodic = [side for side in locks if (s.isUPeriodic() if side[0] == "u" else s.isVPeriodic())]
    if periodic:
        raise GeometryError(f"{OP}: locks {periodic} name a periodic direction, which has no boundary")
    if params.get("symmetry") is not None:
        plane = str(params["symmetry"]).upper()
        if plane not in PLANES:
            raise GeometryError(f"{OP}: symmetry must be XY, XZ or YZ; got {params['symmetry']!r}")
        moves, notes = symmetric_moves(moves, grid_of(s), plane)
        report["symmetry"] = plane
        report["notes"] = notes
    fixed = locked_rows(locks, s.NbUPoles, s.NbVPoles)
    hit = sorted(p for p, d in moves.items() if p in fixed and any(abs(c) > 0 for c in d))
    if hit:
        sides = sorted({fixed[p] for p in hit})
        detail = ", ".join(f"{side} {LEVELS[locks[side]]} fixes {locks[side] + 1} row(s)" for side in sides)
        raise GeometryError(f"{OP}: poles {[list(p) for p in hit]} are locked ({detail}); the patch is "
                            f"unchanged. Unlock the side or move other poles")
    report["locks"] = {side: LEVELS[k] for side, k in locks.items()}
    report["moved_poles"] = sorted([list(p) for p in moves])
    return {"action": "move_poles",
            "moves": [[i, j, *[float(c) for c in d]] for (i, j), d in sorted(moves.items())]}


def _insert_knot(ctx, s, report) -> dict:
    params = ctx.command.params
    direction = str(params.get("direction", "u")).lower()
    if direction not in DIRECTIONS:
        raise GeometryError(f"{OP}: direction must be u or v; got {params.get('direction')!r}")
    try:
        fraction = to_scalar(params.get("parameter", 0.5), bare_ok=True)
    except UnitError as exc:
        raise GeometryError(f"{OP}: parameter: {exc}") from None
    if not 0.0 < fraction < 1.0:
        raise GeometryError(f"{OP}: parameter {fraction} must be strictly between 0 and 1")
    degree = s.UDegree if direction == "u" else s.VDegree
    mult = params.get("multiplicity", 1)
    if not isinstance(mult, int) or isinstance(mult, bool) or not 1 <= mult <= degree:
        raise GeometryError(f"{OP}: multiplicity must be 1..{degree} (the {direction} degree); got {mult!r}")
    lo, hi = s.bounds()[0:2] if direction == "u" else s.bounds()[2:4]
    report.update(direction=direction, parameter=fraction, multiplicity=mult)
    return {"action": "insert_knot", "direction": direction, "value": lo + fraction * (hi - lo),
            "multiplicity": mult}


def _raise_degree(ctx, s, report) -> dict:
    params = ctx.command.params
    out = {}
    for key, now in (("u_degree", s.UDegree), ("v_degree", s.VDegree)):
        value = params.get(key, now)
        if not isinstance(value, int) or isinstance(value, bool) or not now <= value <= MAX_DEGREE:
            raise GeometryError(f"{OP}: {key} must be {now}..{MAX_DEGREE} (degrees only go up); got {value!r}")
        out[key[0]] = value
    if (out["u"], out["v"]) == (s.UDegree, s.VDegree):
        raise GeometryError(f"{OP}: raise_degree needs u_degree or v_degree above the current "
                            f"{s.UDegree}/{s.VDegree}")
    return {"action": "raise_degree", **out}


def _tolerance(params) -> float:
    try:
        tolerance = to_mm(params["tolerance"]) if params.get("tolerance") is not None else REMOVE_TOLERANCE_MM
    except UnitError as exc:
        raise GeometryError(f"{OP}: tolerance: {exc}") from None
    if tolerance <= 0:
        raise GeometryError(f"{OP}: tolerance must be greater than zero")
    return tolerance


def _remove_knot(ctx, s, report) -> dict:
    params = ctx.command.params
    direction = str(params.get("direction", "u")).lower()
    if direction not in DIRECTIONS:
        raise GeometryError(f"{OP}: direction must be u or v; got {params.get('direction')!r}")
    count = len(s.getUKnots() if direction == "u" else s.getVKnots())
    index = params.get("knot")
    interior = list(range(2, count))
    if not isinstance(index, int) or isinstance(index, bool) or index not in interior:
        raise GeometryError(f"{OP}: knot must be an interior knot index of the {direction} direction "
                            f"({interior or 'it has none'}); got {index!r}")
    tolerance = _tolerance(params)
    step = {"action": "remove_knot", "direction": direction, "index": index, "tolerance": tolerance}
    report.update(direction=direction, knot=index, tolerance_mm=tolerance)
    return _with_locks(params, step, report)


def _with_locks(params, step, report) -> dict:
    """BUG-932: remove_knot / reduce_degree keep the locked sides' continuity with the source."""
    locks = parse_locks(params.get("locks"))
    if locks:
        step["locks"] = {side: LEVELS[k] for side, k in sorted(locks.items())}
        report["locks"] = dict(step["locks"])
    return step


def _reduce_degree(ctx, s, report) -> dict:
    params = ctx.command.params
    out = {}
    for key, now in (("u_degree", s.UDegree), ("v_degree", s.VDegree)):
        value = params.get(key, now)
        if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= now:
            raise GeometryError(f"{OP}: {key} must be 1..{now} (reduce_degree only goes down); got {value!r}")
        out[key[0]] = value
    if (out["u"], out["v"]) == (s.UDegree, s.VDegree):
        raise GeometryError(f"{OP}: reduce_degree needs u_degree or v_degree below the current "
                            f"{s.UDegree}/{s.VDegree}")
    tolerance = _tolerance(params)
    report["tolerance_mm"] = tolerance
    return _with_locks(params, {"action": "reduce_degree", **out, "tolerance": tolerance}, report)


def _set_weights(ctx, s, report) -> dict:
    """Set the weight of the listed poles: above 1 pulls the surface toward the pole, below 1 pushes it away."""
    params = ctx.command.params
    poles = params.get("poles")
    if not isinstance(poles, (list, tuple)) or not poles:
        raise GeometryError(f"{OP}: set_weights needs poles, a non-empty list of [u_index, v_index]")
    keys = [parse_pole(p, s.NbUPoles, s.NbVPoles) for p in poles]
    values = params.get("weights")
    if not isinstance(values, (list, tuple)) or not values:
        raise GeometryError(f"{OP}: set_weights needs weights: one number, or one per listed pole")
    try:
        weights = [float(to_scalar(w, bare_ok=True)) for w in values]
    except UnitError as exc:
        raise GeometryError(f"{OP}: weights: {exc}") from None
    if len(weights) == 1:
        weights = weights * len(keys)
    if len(weights) != len(keys):
        raise GeometryError(f"{OP}: {len(weights)} weights for {len(keys)} poles; give one per pole or one for all")
    low, high = WEIGHT_RANGE
    if any(not low <= w <= high for w in weights):
        raise GeometryError(f"{OP}: weights must be within {low:g}..{high:g}; got {weights}")
    report["weighted_poles"] = [list(k) for k in keys]
    report["weights"] = weights
    return {"action": "set_weights", "weights": [[i, j, w] for (i, j), w in zip(keys, weights)]}


def surface_edit(ctx: HandlerContext) -> None:
    """CAD.SURFACE.EDIT (SM-40): move poles, insert a knot or raise the degree of a face."""
    params = ctx.command.params
    action = str(params.get("action", "")).lower()
    if action not in ACTIONS:
        raise input_error(GeometryError(
            f"{OP}: action must be one of {', '.join(ACTIONS)}; got {params.get('action')!r}"))
    stray = sorted({k for a, keys in ACTION_PARAMS.items() if a != action for k in keys
                    if k not in ACTION_PARAMS[action] and params.get(k) is not None})
    if stray:
        raise GeometryError(f"{OP}: {', '.join(stray)} {'does' if len(stray) == 1 else 'do'} not apply "
                            f"to {action}")
    feature, source, face = _target(ctx)
    try:
        if feature is None:
            base = surface_of(face)
            steps, before = [], base.copy()
        else:
            steps = [json.loads(t) for t in feature.Steps]
            base, before, _ = SurfaceEditFeature.surface(feature)
    except SurfaceEditError as exc:
        raise GeometryError(f"{OP}: {exc}") from None
    report = {"action": action, "source": f"{source[0].Name}.{source[1][0]}",
              "poles_before": [before.NbUPoles, before.NbVPoles],
              "degree_before": [before.UDegree, before.VDegree]}
    step = {"move_poles": _move_poles, "insert_knot": _insert_knot, "raise_degree": _raise_degree,
            "remove_knot": _remove_knot, "reduce_degree": _reduce_degree,
            "set_weights": _set_weights}[action](ctx, before, report)
    after = before.copy()
    try:
        apply_step(after, step)
    except SurfaceEditError as exc:
        raise GeometryError(f"{OP}: {exc}") from None
    if not after.toShape().Faces[0].isValid():
        raise GeometryError(f"{OP}: the edited face is invalid; the patch is unchanged")
    if feature is None:
        feature = _doc(ctx).addObject("Part::FeaturePython", params.get("name", "SurfaceEdit"))
        SurfaceEditFeature.setup(feature, source, signature(base))
        created = True
        if getattr(feature, "ViewObject", None) is not None:
            feature.ViewObject.Proxy = 0
        if len(source[0].Shape.Faces) == 1:  # BUG-2237: the App property, so a scheduled (headless worker) run hides it too
            source[0].Visibility = False
    else:
        created = False
    feature.Steps = list(feature.Steps) + [step_json(step)]
    _recompute(ctx, feature)
    _record(ctx, feature, created=created)
    report.update(feature=feature.Name, steps=len(feature.Steps),
                  poles=[after.NbUPoles, after.NbVPoles], degree=[after.UDegree, after.VDegree],
                  edit_deformation_mm=round(displacement(before, after), 9),
                  total_deformation_mm=round(feature.Deformation, 9))
    ctx.artifacts.append(OperationArtifact(kind="surface_edit", payload=report))


SURFACE_EDIT_HANDLERS = {OP: surface_edit}
