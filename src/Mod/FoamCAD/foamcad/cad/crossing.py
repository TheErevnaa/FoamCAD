# SPDX-License-Identifier: LGPL-2.1-or-later
"""Face-crossing (self-intersection) verdicts: local per edit, whole body on request (D22, BUG-3666 / BUG-3983).

OCCT's boolean check of a whole body takes about 40 s on the drone airframe. An edit checks only the faces it
touched and their neighbours (`local_crossing`); the whole-body check is the Check Geometry command
(CAD.CHECK.GEOMETRY), run as a background job. Each verdict is stored on its object (`store`) with a fingerprint of
the shape it was made on, so it survives save and reopen and goes stale when the shape changes.
"""

from __future__ import annotations

PROPERTY = "FoamCADCrossing"
CROSSING, CLEAN = "crossing", "clean"


def fingerprint(shape) -> str:
    """Face count, area and volume: changes when a recompute changes the shape, survives save and reopen."""
    try:
        return "%d:%.9g:%.9g" % (len(shape.Faces), shape.Area, shape.Volume)
    except Exception:  # noqa: BLE001 - an unreadable shape matches nothing stored
        return ""


def stored(obj):
    """The verdict stored on ``obj`` for its current shape (CROSSING / CLEAN), else None."""
    text = str(getattr(obj, PROPERTY, "") or "")
    state, _, mark = text.partition("|")
    if state not in (CROSSING, CLEAN) or not mark or mark != fingerprint(obj.Shape):
        return None
    return state


def store(obj, state: str) -> None:
    """Keep ``state`` (CROSSING / CLEAN) on ``obj`` for its current shape, in a hidden property saved with it."""
    if not hasattr(obj, PROPERTY):
        obj.addProperty("App::PropertyString", PROPERTY, "FoamCAD", "Face-crossing check verdict (D22)")
    try:
        # BUG-3666 (R116): an Output property, set on every store (files saved before carry a plain one): a
        # verdict that touched its object made the next edit's recompute rebuild every checked step (about a
        # minute on the M8 walk) and, the touch being saved, again after reopening.
        obj.setPropertyStatus(PROPERTY, ["Hidden", "Output"])
    except Exception:  # noqa: BLE001 - a visible property is harmless
        pass
    setattr(obj, PROPERTY, "%s|%s" % (state, fingerprint(obj.Shape)))


def _same(a, b, tol) -> bool:
    return abs(a.Area - b.Area) <= tol * max(1.0, a.Area) and (a.CenterOfMass - b.CenterOfMass).Length <= tol * 10


def touched(before, after, tol: float = 1e-6) -> list[int]:
    """1-based faces of ``after`` with no unchanged face (same area and centre) in ``before``: what an edit made."""
    old = list(before.Faces)
    return [i for i, face in enumerate(after.Faces, 1) if not any(_same(face, o, tol) for o in old)]


def region(shape, indices) -> list:
    """The faces ``indices`` of ``shape`` and every face sharing an edge with one of them."""
    picked = [shape.Faces[i - 1] for i in indices]
    edges = [e for f in picked for e in f.Edges]
    out = list(picked)
    for face in shape.Faces:
        if any(face.isSame(p) for p in out):
            continue
        if any(e.isSame(x) for e in face.Edges for x in edges):
            out.append(face)
    return out


def local_crossing(shape, indices, check) -> bool:
    """Whether the faces ``indices`` of ``shape`` and their neighbours cross each other, by ``check`` (a whole-shape
    self-intersection test) run on their compound only. No faces: False."""
    if not indices:
        return False
    import Part  # noqa: PLC0415

    return check(Part.Compound(region(shape, indices)))


def check_geometry(ctx) -> None:
    """CAD.CHECK.GEOMETRY (D22): the whole-body face-crossing check of ``target`` and the step the crossing starts
    at. Each checked step keeps its verdict, so later edits and reopened files need no second pass."""
    import time  # noqa: PLC0415

    from ..facade.envelope import OperationArtifact  # noqa: PLC0415
    from .handlers import _object, _record, _require, crossing_step  # noqa: PLC0415 - handlers imports this module

    obj = _object(ctx, str(_require(ctx, "target")))
    started = time.monotonic()
    where = crossing_step(obj, then="check", full=True)
    _record(ctx, obj, created=False)  # the verdicts are saved with the document: one Undo step
    ctx.artifacts.append(OperationArtifact(kind="geometry_check", payload={
        "target": obj.Name, "crossing": where is not None,
        "summary": (f"{obj.Label}'s faces cross each other. {where}" if where is not None
                    else f"{obj.Label}: no faces cross each other."),
        "elapsed_s": round(time.monotonic() - started, 3)}))


#: Merged into the CAD handlers by ``features.FEATURE_HANDLERS``.
CROSSING_HANDLERS = {"CAD.CHECK.GEOMETRY": check_geometry}
