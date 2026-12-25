# SPDX-License-Identifier: LGPL-2.1-or-later
"""Writing a sketch dimension: the value the caller means, and an honest reason when the solver refuses it.

No FreeCAD import (plain-CPython testable); the sketch is any object with the Sketcher API.

BUG-2280: CAD.SKETCH.CONSTRAINT.ADD takes an ellipse's ``major_radius`` / ``minor_radius`` as a radius, but the
Sketcher stores the dimension on the axis line, i.e. the full axis (2r). A named axis dimension driven by
PARAM.BIND.SKETCH or CAD.SKETCH.CONSTRAINT.SET now takes the same radius, so ``30`` means a 60 mm axis there
too, not a 30 mm axis (a 15 mm radius).

BUG-2292 / BUG-2293: ``Sketch.setDatum`` reports a solver that did not converge as "Invalid constraint index: N",
although N is valid. A large jump is retried in smaller steps from the current geometry; if the solver still
fails the sketch is put back and the message names the constraint, the value and the likely cause.
"""

from __future__ import annotations

_ELLIPTIC = ("Part::GeomEllipse", "Part::GeomArcOfEllipse")
#: Sub-steps tried, in order, for one dimension change; the first that solves wins.
STEPS = (1, 2, 4, 8, 16, 32, 64, 128)


#: The smallest size (mm) of a sketch. Measured: a circle or a rectangle extrudes to the right volume down to 1e-6 and
#: to none, or to an invalid solid, from 1e-7 on.
MIN_SIZE = 1e-6


def size_problem(what: str, value: float) -> str:
    """Why *value* (mm) is no size for a curve of a sketch, or ''."""
    if value >= MIN_SIZE * (1 - 1e-9):
        return ""
    return f"{what} {value:g} mm is too small: a sketch size must be at least {MIN_SIZE:g} mm"


def datum_problem(sketch, constraint, what: str, value: float) -> str:
    """Why dimension *constraint* cannot take *value* (mm), or ''. A distance_x / distance_y may be 0 or negative,
    but not 0 between the ends of a line that has no other extent."""
    kind = getattr(constraint, "Type", "")
    if kind in ("Distance", "Radius", "Diameter"):
        return size_problem(what, value)
    if kind not in ("DistanceX", "DistanceY") or abs(value) >= MIN_SIZE:
        return ""
    line, second = constraint.First, constraint.Second
    whole = second == -2000 and int(constraint.FirstPos) == 0
    ends = second == line and {int(constraint.FirstPos), int(constraint.SecondPos)} == {1, 2}
    if line < 0 or not (whole or ends) or sketch.Geometry[line].TypeId != "Part::GeomLineSegment":
        return ""
    across = sketch.getPoint(line, 2) - sketch.getPoint(line, 1)
    other = across.y if kind == "DistanceX" else across.x
    return size_problem(what, abs(value)) if abs(other) < MIN_SIZE else ""


class DatumError(RuntimeError):
    """The solver cannot reach the requested value."""


def _ellipse_of_axis(sketch, constraint):
    """Index of the ellipse whose axis line this single-line Distance constraint dimensions, or None."""
    if getattr(constraint, "Type", "") != "Distance":
        return None
    first, second = getattr(constraint, "First", -2000), getattr(constraint, "Second", -2000)
    if second not in (-2000, None):
        return None
    for other in sketch.Constraints:
        if getattr(other, "Type", "") == "InternalAlignment" and other.First == first:
            try:
                if sketch.Geometry[other.Second].TypeId in _ELLIPTIC:
                    return other.Second
            except (IndexError, TypeError):
                return None
    return None


def datum_scale(sketch, index: int) -> float:
    """2.0 for an ellipse axis dimension (the caller's value is a radius), else 1.0."""
    return 2.0 if _ellipse_of_axis(sketch, sketch.Constraints[index]) is not None else 1.0


class _Degenerate(RuntimeError):
    """BUG-2354: a write would make an ellipse's two axes equal; counted as a solver failure (the span is halved)."""


def _is_solver_failure(exc: Exception) -> bool:
    return isinstance(exc, _Degenerate) or "Invalid constraint index" in str(exc)


def _axis_pairs(sketch, indices):
    """{ellipse: [axis datum index, ...]} for the ellipse axis dimensions among *indices*, with the other axis
    dimension of each such ellipse added (it may not be moving)."""
    pairs: dict = {}
    for index, constraint in enumerate(sketch.Constraints):
        ellipse = _ellipse_of_axis(sketch, constraint)
        if ellipse is not None:
            pairs.setdefault(ellipse, []).append(index)
    return {e: found for e, found in pairs.items() if len(found) == 2 and set(found) & set(indices)}


def _ellipse_safe(sketch, plan, t1, order):
    """*order* with each ellipse's two axis datums written so the major stays longer than the minor (BUG-2354).

    With both shrinking, the major written first can pass through major == minor: setDatum "succeeds" on that
    degenerate ellipse and leaves the sketch conflicting for good. So when one of the two orders would make the
    axes equal or crossed after its first write, the other is used (the minor first when the major shrinks onto
    the old minor, the major first when the minor grows onto the old major). A step whose
    axes would end equal or crossed raises `_Degenerate`, which `_walk` treats as a solver failure.
    """
    order = list(order)
    for first, second in _axis_pairs(sketch, plan).values():
        now = {i: float(sketch.Constraints[i].Value) for i in (first, second)}
        new = {i: (plan[i][0] + (plan[i][1] - plan[i][0]) * t1) if i in plan else now[i] for i in (first, second)}
        major, minor = (first, second) if now[first] >= now[second] else (second, first)
        if new[major] <= new[minor]:
            raise _Degenerate("an ellipse's major axis would become equal to or shorter than its minor")
        if major in plan and minor in plan:
            major_first, minor_first = new[major] > now[minor], new[minor] < now[major]
            if not (major_first or minor_first):
                raise _Degenerate("no order of the two axis writes keeps the ellipse's major axis the longer")
            i, j = order.index(major), order.index(minor)
            if (i < j and not major_first) or (j < i and not minor_first):
                order[i], order[j] = order[j], order[i]
    return order


#: BUG-2295: most solves one joint move may take (each halving of a failed span costs at most two).
MAX_SOLVES = 600
#: BUG-2295: a failed span is halved at most this many times (1/2**N of the whole move per step).
MAX_DEPTH = 7


def _loosening_first(sketch, plan):
    """The datums of *plan* in the order a joint move must write them (BUG-2294).

    The datums go to the solver one at a time, and a corner radius that grows before the edges it sits on do
    (or edges that shrink before the radius does) pass through a sketch whose arcs overlap: setDatum can
    "succeed" on the exactly degenerate one and leave the sketch conflicting, where every later setDatum
    refuses ("Cannot set the datum because the sketch contains conflicting constraints") and the study's way
    back to the starting values is gone. So a move that makes room goes first (a distance that grows, a radius
    that shrinks) and one that takes room goes last.
    """
    def loosens(index):
        old, target = plan[index]
        radius = getattr(sketch.Constraints[index], "Type", "") in ("Radius", "Diameter")
        return (target < old) if radius else (target > old)

    return sorted(plan, key=lambda index: 0 if loosens(index) else 1)  # stable: ties keep the plan's order


def _stage(sketch, plan, t0: float, t1: float) -> None:
    """Write every datum of *plan* at fraction *t1* of its move (all together)."""
    for index in _ellipse_safe(sketch, plan, t1, _loosening_first(sketch, plan)):
        old, target = plan[index]
        sketch.setDatum(index, old + (target - old) * t1)


def _walk(sketch, plan, t0, t1, depth, budget):
    """Move all datums from fraction t0 to t1, halving the span when the solver refuses it.

    Returns None when done, else the (t0, t1) of the span that could not be crossed. The sketch stays at the
    last solved fraction on failure (the caller restores).
    """
    budget[0] += 1
    try:
        if budget[0] > MAX_SOLVES:
            return (t0, t1)
        _stage(sketch, plan, t0, t1)
        return None
    except Exception as exc:  # noqa: BLE001 - only the solver's refusal is retried
        if not _is_solver_failure(exc):
            raise
    for index in reversed(_loosening_first(sketch, plan)):  # back to the start of this span, last-written first
        old, target = plan[index]
        try:
            sketch.setDatum(index, old + (target - old) * t0)
        except Exception:  # noqa: BLE001 - nothing more to restore
            pass
    if depth >= MAX_DEPTH:
        return (t0, t1)
    mid = (t0 + t1) / 2.0
    return _walk(sketch, plan, t0, mid, depth + 1, budget) or _walk(sketch, plan, mid, t1, depth + 1, budget)


def set_datums(sketch, changes: dict) -> dict:
    """Set several dimensions *together* (``{index: value}``, an ellipse axis takes a radius); returns the datums written.

    BUG-2295: a rounded rectangle whose four edge distances and corner radius change at once cannot be solved
    one dimension at a time (the first edge crosses the old radius). All dimensions are moved in common
    fractions of their change, a span the solver refuses is halved, and the whole move is abandoned (sketch
    restored) only when no halving down to 1/128 reaches it. Raises `DatumError` then.
    """
    plan, names = {}, {}
    for index, value in changes.items():
        constraint = sketch.Constraints[index]
        old = float(constraint.Value)
        plan[index] = (old, float(value) * datum_scale(sketch, index))
        names[index] = getattr(constraint, "Name", "") or f"#{index}"
    plan = {i: (o, t) for i, (o, t) in plan.items() if o != t}
    if not plan:
        return {i: float(v) * datum_scale(sketch, i) for i, v in changes.items()}
    for index in plan:
        problem = datum_problem(sketch, sketch.Constraints[index], repr(names[index]), float(changes[index]))
        if problem:
            raise DatumError(problem)
    failed = _walk(sketch, plan, 0.0, 1.0, 0, [0])
    if failed is None:
        return {i: float(v) * datum_scale(sketch, i) for i, v in changes.items()}
    for index, (old, _target) in plan.items():
        try:
            sketch.setDatum(index, old)
        except Exception:  # noqa: BLE001 - nothing more to restore
            pass
    steps = 2 ** MAX_DEPTH
    if len(plan) == 1:
        (index, (old, target)), = plan.items()
        hint = ""
        if datum_scale(sketch, index) == 2.0:
            hint = (" An ellipse's major axis cannot become shorter than its minor axis (the axes cross); "
                    "change the other axis first.")
        raise DatumError(
            f"the sketch solver cannot reach {changes[index]:g} for constraint {names[index]!r} "
            f"(datum {target:g}, now {old:g}) from the current geometry, even in {steps} steps; "
            f"the sketch is unchanged.{hint} "
            f"Another constraint may have to move with it, or the value conflicts with the sketch.")
    listing = ", ".join(f"{names[i]!r} {o:g} -> {t:g}" for i, (o, t) in plan.items())
    raise DatumError(
        f"the sketch solver cannot move the dimensions together ({listing}) from the current geometry, even "
        f"in {steps} steps; the sketch is unchanged. The target values probably conflict with the sketch's "
        f"other constraints (for example a corner radius larger than half the width).")


def set_datum(sketch, index: int, value: float) -> float:
    """Set dimension *index* to *value* (a radius for an ellipse axis); returns the datum written.

    Raises `DatumError` with the cause when no step size lets the solver reach it; the sketch is unchanged then.
    """
    return set_datums(sketch, {index: value})[index]
