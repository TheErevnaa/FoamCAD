# SPDX-License-Identifier: LGPL-2.1-or-later
"""F-8-2, F-8-3: a section's plane or path, a break, a detail's place and an auxiliary view's direction belong to the part.

They are stored as model numbers. ``mark`` keeps beside them where the drawn parts stood (``FcPlace``: the placement and a
few points of each source); ``follow`` carries them along when the parts moved or turned since, and says when a place no
longer fits the part. A part that only changes its size keeps the place. A view made before this has no mark: its place is
not moved, only a place that misses the part is reported.
"""

from __future__ import annotations

import json
import math

from . import handlers as HD

PLACE = "FcPlace"
FLAG = "  [REVIEW]"  # after the view's caption, as a dimension to be reviewed prints REVIEW
MAX_FACES = 40
_SEEN = {}  # (document, view) -> (its place, the shapes it was measured on, reason): nothing is measured twice


# ------------------------------------------------------------------ where the parts stand


def _placement(obj):
    """Where TechDraw draws ``obj``: its place in the model for a feature, its own for a link."""
    return obj.getGlobalPlacement() if obj.isDerivedFrom("Part::Feature") else obj.Placement


def _shape(obj):
    shape = obj.Shape
    if not obj.isDerivedFrom("Part::Feature"):
        return shape
    outer = obj.getGlobalPlacement() * obj.Placement.inverse()
    return shape if outer.isIdentity(1e-12) else shape.transformed(outer.Matrix)


def _points(shape):
    """[number of faces, points]: the centres of up to MAX_FACES faces spread over the shape. Not points of edges: where
    a circle starts, and a cylinder's seam, can jump when a boolean is made again."""
    faces = shape.Faces or shape.Edges
    step = max(1, -(-len(faces) // MAX_FACES))
    return [len(faces), [list(HD._vec(face.CenterOfMass)) for face in faces[::step]]]


def _stand(view):
    out = {}
    for obj in view.Source:
        place = _placement(obj)
        out[obj.Name] = {"at": [*place.Base, *place.Rotation.Q], "points": _points(_shape(obj))}
    return out


def mark(view):
    """Remember where the parts of ``view`` stand now."""
    HD._set_prop(view, PLACE, json.dumps(_stand(view)), "Where the drawn parts stood when this view was placed")
    view.setEditorMode(PLACE, 2)


def _maps(move, old, new):
    return all(move.multVec(a).distanceToPoint(b) <= 1e-4 + 1e-7 * b.Length for a, b in zip(old, new))


def _frame(points, picks):
    import FoamApp  # noqa: PLC0415

    a, b, c = (points[i] for i in picks)
    along = b - a
    return FoamApp.Placement(a, FoamApp.Rotation(along, FoamApp.Vector(), along.cross(c - a), "XZY"))


def _fit(old, new):
    """The rigid move that carries the points ``old`` to ``new``, or None."""
    import FoamApp  # noqa: PLC0415

    shift = FoamApp.Placement(new[0] - old[0], FoamApp.Rotation())
    if _maps(shift, old, new):
        return shift
    one = max(range(len(old)), key=lambda i: old[i].distanceToPoint(old[0]))
    two = max(range(len(old)), key=lambda i: (old[one] - old[0]).cross(old[i] - old[0]).Length)
    before, after = old[one] - old[0], new[one] - new[0]
    if before.Length < 1e-6 or after.Length < 1e-6:
        return None
    if before.cross(old[two] - old[0]).Length < 1e-6 * before.Length:  # round about one line: a turn about it shows nothing
        turn = FoamApp.Rotation(before, after)
        turn = FoamApp.Placement(new[0] - turn.multVec(old[0]), turn)
    elif after.cross(new[two] - new[0]).Length < 1e-6 * after.Length:
        return None
    else:
        turn = _frame(new, (0, one, two)) * _frame(old, (0, one, two)).inverse()
    return turn if _maps(turn, old, new) else None


def _moved(stored, now):
    """How a part went from ``stored`` to ``now``: by its placement; by its points when what it is made of was moved."""
    import FoamApp  # noqa: PLC0415

    at = [FoamApp.Placement(FoamApp.Vector(*s["at"][:3]), FoamApp.Rotation(*s["at"][3:])) for s in (stored, now)]
    placed = at[1] * at[0].inverse()
    (n_old, old), (n_new, new) = stored["points"], now["points"]
    if n_old != n_new or not old or len(old) != len(new):
        return placed
    old, new = ([FoamApp.Vector(*p) for p in points] for points in (old, new))
    return placed if _maps(placed, old, new) else _fit(old, new) or placed


def _move(stored, now):
    """The one move all parts of a view made, or None: nothing moved, or the parts moved apart."""
    import FoamApp  # noqa: PLC0415

    names = [name for name in now if name in stored]
    if not names:
        return None
    moves = [_moved(stored[name], now[name]) for name in names]
    for move, name in zip(moves[1:], names[1:]):
        points = [FoamApp.Vector(*p) for p in now[name]["points"][1]]
        back = [move.inverse().multVec(p) for p in points]
        if not _maps(moves[0], back, points):
            return None
    return None if moves[0].isIdentity(1e-9) else moves[0]


# ------------------------------------------------------------------ the place


def _own(view):
    """The objects that hold the view's cutting line or breaks, made with the view."""
    if getattr(view, "FcPath", ""):
        return [view.CuttingToolWireObject] if view.CuttingToolWireObject is not None else []
    return list(getattr(view, "Breaks", None) or ())


def _carry(view, move):
    turn, role = move.Rotation, view.FcRole
    if role in ("section", "auxiliary") and not turn.isIdentity(1e-12):
        turned = {name: turn.multVec(getattr(view, name)) for name in ("SectionNormal", "Direction", "XDirection")
                  if name in view.PropertiesList}  # all read first: TechDraw sets one from another
        for name, value in turned.items():
            setattr(view, name, value)
    if role == "section":
        view.SectionOrigin = move.multVec(view.SectionOrigin)
    if role == "detail" and "FcAnchorModel" in view.PropertiesList:
        import FoamApp  # noqa: PLC0415

        at = move.multVec(FoamApp.Vector(*json.loads(view.FcAnchorModel)))
        HD._set_prop(view, "FcAnchorModel", json.dumps(HD._vec(at)))
    for obj in _own(view):
        obj.Placement = move * obj.Placement
        obj.recompute()


def _extent(shapes, directions):
    """[(low, high), ...] of the shapes along ``directions``, three axes at right angles."""
    import FoamApp  # noqa: PLC0415

    x, y, z = directions
    level = FoamApp.Placement(FoamApp.Vector(), FoamApp.Rotation(FoamApp.Matrix(
        x.x, x.y, x.z, 0, y.x, y.y, y.z, 0, z.x, z.y, z.z, 0, 0, 0, 0, 1)))
    boxes = [s.transformed(level.Matrix).BoundBox for s in shapes]
    return [(min(getattr(b, a + "Min") for b in boxes), max(getattr(b, a + "Max") for b in boxes)) for a in "XYZ"]


def _crosses(a, b, spans):
    """Whether the line from ``a`` to ``b`` runs through the inside of the rectangle ``spans``."""
    low, high = 0.0, 1.0
    for p, q, (lo, hi) in zip(a, b, spans):
        lo, hi = lo + 1e-7, hi - 1e-7
        if abs(q - p) < 1e-9:
            if not lo < p < hi:
                return False
            continue
        ends = sorted(((lo - p) / (q - p), (hi - p) / (q - p)))
        low, high = max(low, ends[0]), min(high, ends[1])
    return low < high


def _misfit(view):
    """The reason why the view's place does not fit its parts, "" when it does."""
    import FoamApp  # noqa: PLC0415

    reason = ""
    role = getattr(view, "FcRole", "")
    shapes = [s for s in map(_shape, view.Source) if not s.isNull()]
    if role not in ("section", "broken", "detail") or not shapes:
        return reason
    if role == "section":
        z = FoamApp.Vector(view.SectionNormal).normalize()
        path = getattr(view, "FcPath", "") and view.CuttingToolWireObject
        if not path:
            x = z.cross(FoamApp.Vector(0, 0, 1) if abs(z.z) < 0.9 else FoamApp.Vector(1, 0, 0)).normalize()
            low, high = _extent(shapes, (x, z.cross(x), z))[2]
            fits = low - 1e-7 <= z.dot(view.SectionOrigin) <= high + 1e-7
        else:
            look = FoamApp.Vector(view.BaseView.Direction).normalize()
            fits = abs(look.dot(z)) < 1e-6
            if fits:
                x = z.cross(look).normalize()  # x, z, look right-handed: _extent turns by them
                spans = _extent(shapes, (x, z, look))
                points = [(x.dot(v.Point), z.dot(v.Point)) for v in path.Shape.OrderedVertexes]
                fits = any(abs(b[0] - a[0]) > 1e-9 and _crosses(a, b, spans) for a, b in zip(points, points[1:]))
        if not fits:
            reason = "the cutting plane no longer meets the part; edit the section or delete it"
        return reason
    look = FoamApp.Vector(view.Direction).normalize()
    if role == "broken":
        for item in _own(view):
            along = item.Placement.Rotation.multVec(FoamApp.Vector(1, 0, 0))
            low, high = _extent(shapes, (along, look.cross(along), look))[0] if abs(along.dot(look)) < 1e-6 else (0.0, 0.0)
            cuts = [along.dot(v.Point) for v in item.Shape.Vertexes]
            if not (cuts and low < min(cuts) and max(cuts) < high):
                reason = "the break no longer lies inside the part; set its start and end again"
        return reason
    try:
        at = FoamApp.Vector(*json.loads(view.FcAnchorModel))
    except (AttributeError, TypeError, ValueError):
        return reason  # an older detail: its place in the model is not known
    x = FoamApp.Vector(view.XDirection)
    x = (x - look * x.dot(look)).normalize()
    y = look.cross(x)
    spans = _extent(shapes, (x, y, look))
    off = [max(lo - axis.dot(at), axis.dot(at) - hi, 0.0) for axis, (lo, hi) in zip((x, y), spans)]
    if math.hypot(*off) >= HD._num(view.Radius):
        reason = "the detail shows nothing of the part any more; place it again"
    return reason


def _flag(view, reason):
    """The caption on the sheet says that the place is to be looked at; True when it changed."""
    caption = view.Caption.removesuffix(FLAG) + (FLAG if reason else "")
    if caption == view.Caption:
        return False
    view.Caption = caption
    return True


def _state(view):
    own = _own(view)
    key = ([tuple(_placement(o).Matrix.A) for o in view.Source], [tuple(o.Placement.Matrix.A) for o in own], view.Caption,
           [str(getattr(view, name, "")) for name in (PLACE, "SectionNormal", "SectionOrigin", "Direction", "XDirection",
                                                      "FcAnchorModel", "Radius")])
    return key, [o.Shape for o in [*view.Source, *own]]


def _seen(view):
    """The reason found last time when nothing the place depends on changed since, else None."""
    if (view.Document.Name, view.Name) not in _SEEN:
        return None
    old_key, old_shapes, reason = _SEEN[view.Document.Name, view.Name]
    key, shapes = _state(view)
    same = key == old_key and len(shapes) == len(old_shapes) and all(a.isSame(b) for a, b in zip(shapes, old_shapes))
    return reason if same else None


def is_placed(view) -> bool:
    """Whether ``view`` has a place in the model that ``follow`` looks after."""
    return getattr(view, "FcRole", "") in ("section", "detail", "broken", "auxiliary") and bool(view.Source)


def follow_reason(view) -> str:
    """Why the place of ``view`` does not fit its parts, "" when it does; changes nothing."""
    return _misfit(view) if is_placed(view) else ""


def older_text(views) -> str:
    """What to say of ``views`` that fit their parts but have no stored place yet; "" when there are none."""
    if any(is_placed(view) and not hasattr(view, PLACE) and not follow_reason(view) for view in views):
        return "the sections, breaks and details of this older drawing follow their part after one Refresh Drawing"
    return ""


def follow(view):
    """Carry the place of ``view`` along with its parts: (whether the view changed, why its place does not fit or "").

    Sources that are other objects than before are marked anew and move nothing.
    """
    if not is_placed(view):
        return False, ""
    known = _seen(view)
    if known is not None:
        return False, known
    changed = False
    try:
        stored = json.loads(getattr(view, PLACE, "") or "null")
    except ValueError:
        stored = None
    if stored:
        now = _stand(view)
        move = _move(stored, now)
        if move is not None:
            _carry(view, move)
            changed = True
        HD._set_prop(view, PLACE, json.dumps(now))
    if changed and view.FcRole == "detail":
        from .assembly_handlers import refresh_detail_anchor  # noqa: PLC0415 - it imports this package's handlers

        refresh_detail_anchor(view)
    reason = _misfit(view)
    if stored and _flag(view, reason) or changed:
        HD.recompute_view(view)
        changed = True
    _SEEN[view.Document.Name, view.Name] = (*_state(view), reason)
    return changed, reason
