# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-1611: find the edges of a fillet or chamfer again on a rebuilt shape, and say why when that is not possible.

A PartDesign fillet or chamfer keeps its edges as element names.  FoamCAD follows them through most edits; where it
cannot (an edit that adds or removes edges), the regenerate and the repair commands re-find each edge by the geometry
it had.  The C3 identity API (``semantic.identity.classify_edge_reference``) decides, edge by edge, one of

* resolved   one edge is the old one: unchanged, translated, lengthened or shortened along its line, or the old edge
             split into pieces on the same curve (a hole broke out through it): all the pieces are taken;
* ambiguous  several edges fit and nothing tells them apart: nothing is guessed, the candidates are named;
* lost       no edge of the new shape is compatible.

What this module adds to the classifier, so that the realistic edits resolve and only a truly ambiguous one refuses:

* **neighbouring faces**: an edge is also remembered by the kinds and orientations of the faces on either side
  (a plane with its normal, a cylinder with its radius).  The two long edges of a plate have the same length and
  direction, but not the same neighbours, so an edge that moved and changed length with a dimension (no longer on its
  old line) is found again by its neighbours;
* **siblings**: equal edges (the corners of a plate, the rims of two equal holes) are told apart by where the edge was,
  measured two ways -- from its old absolute position (an edge that stayed) and in the shape's bounding box (an edge
  that moved with the part).  A winner needs to be clearly ahead in one measure and not contradicted by the other;
* **lengthened or shortened** along its own line (it had no collinear neighbour to merge with) is the same edge.

``describe`` makes the rows to store; ``resolve`` returns one outcome per row; ``explain`` is the refusal text, which
names the candidates and the way out.  Plain data in, plain data out (the rows are JSON).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

#: A sibling winner must lead the runner-up by this fraction of the bounding box (0..1 per axis).
FRACTION_TOL = 0.02
#: ... or this fraction of the bounding-box diagonal, measured as absolute distance.
DISTANCE_TOL = 0.01


@dataclass
class RowOutcome:
    """The identity outcome (resolved / ambiguous / lost) for one remembered edge."""

    sub: str
    outcome: str
    change: str
    targets: list = field(default_factory=list)
    candidates: list = field(default_factory=list)  # [{"edge", "geom", "length", "mid"}]
    reason: str = ""
    way: str = ""

    @property
    def resolved(self) -> bool:
        return self.outcome == "resolved" and bool(self.targets)


@dataclass
class Refind:
    outcomes: list

    @property
    def chosen(self):
        """Edge names in the order of the rows (a split edge contributes all its pieces), or None unless all resolved."""
        if not all(o.resolved for o in self.outcomes):
            return None
        out = []
        for outcome in self.outcomes:
            out.extend(t for t in outcome.targets if t not in out)
        return out

    @property
    def resolved(self) -> bool:
        return self.chosen is not None


def _vec(v):
    return (float(v.x), float(v.y), float(v.z))


def _live(shape) -> dict:
    """{ "EdgeN": EdgeSig } for the edges of *shape* that can be measured."""
    from . import history  # noqa: PLC0415

    live = {}
    for index, edge in enumerate(shape.Edges, start=1):
        try:
            live[f"Edge{index}"] = history._edge_signature(edge)
        except Exception:  # noqa: BLE001 - a degenerated edge has no curve to measure; it can match nothing
            continue
    return live


def _fraction(box, point) -> list:
    out = []
    for value, low, high in ((point[0], box.XMin, box.XMax), (point[1], box.YMin, box.YMax),
                             (point[2], box.ZMin, box.ZMax)):
        out.append(0.5 if high - low < 1e-9 else (value - low) / (high - low))
    return out


def _unit_sign(v):
    """A direction with a canonical sign, rounded: parallel lines compare equal whichever way they run."""
    length = math.sqrt(sum(c * c for c in v)) or 1.0
    u = [c / length for c in v]
    for c in u:
        if abs(c) > 1e-9:
            if c < 0:
                u = [-x for x in u]
            break
    return tuple(round(c, 3) + 0.0 for c in u)


def _face_word(face) -> str:
    """What a face is, as text: plane with its outward normal, cylinder with its radius and axis, otherwise its kind."""
    surface = face.Surface
    kind = type(surface).__name__
    try:
        if kind == "Plane":
            n = surface.Axis
            if face.Orientation == "Reversed":
                n = n * -1
            return "Plane(%s)" % ",".join("%.3f" % (c + 0.0) for c in (round(n.x, 3), round(n.y, 3), round(n.z, 3)))
        if kind == "Cylinder":
            return "Cylinder(%.4f;%s)" % (surface.Radius, ",".join("%.3f" % c for c in _unit_sign(_vec(surface.Axis))))
        if kind == "Sphere":
            return "Sphere(%.4f)" % surface.Radius
        if kind == "Cone":
            return "Cone(%.4f)" % surface.SemiAngle
    except Exception:  # noqa: BLE001 - a face that cannot be measured is only its kind
        pass
    return kind


def _neighbours(shape, edge) -> list:
    """The sorted words of the faces that meet at *edge* ([] when unknown)."""
    import Part  # noqa: PLC0415

    try:
        return sorted(_face_word(f) for f in shape.ancestorsOfType(edge, Part.Face))
    except Exception:  # noqa: BLE001
        return []


def _line_mates(shape, edge) -> int:
    """How many OTHER straight edges of *shape* lie on the same line as *edge* (pieces of one edge cut by holes)."""
    try:
        if type(edge.Curve).__name__ != "Line":
            return 0
        p0 = edge.Vertexes[0].Point
        axis = edge.Vertexes[-1].Point.sub(p0)
        if axis.Length < 1e-9:
            return 0
        axis.normalize()
        tol = 1e-6 * max(1.0, shape.BoundBox.DiagonalLength)
        count = 0
        for other in shape.Edges:
            if other.isSame(edge) or type(other.Curve).__name__ != "Line":
                continue
            q0, q1 = other.Vertexes[0].Point, other.Vertexes[-1].Point
            d = q1.sub(q0)
            if d.Length < 1e-9 or abs(abs(d.normalize().dot(axis)) - 1.0) > 1e-9:
                continue
            off = q0.sub(p0)
            across = off.sub(axis * off.dot(axis))
            if across.Length <= tol:
                count += 1
        return count
    except Exception:  # noqa: BLE001
        return 0


def describe(shape, subs) -> list:
    """The rows to remember for the edges *subs* ("Edge3", ...) of *shape* (JSON-able)."""
    from . import history  # noqa: PLC0415

    box = shape.BoundBox
    rows = []
    for sub in subs:
        edge = shape.Edges[int(str(sub)[4:]) - 1]
        sig = history._edge_signature(edge, shape)
        rows.append({"sub": str(sub), "geom": sig.geom, "mid": list(sig.mid), "length": sig.length,
                     "radius": sig.radius, "p0": sig.p0 and list(sig.p0), "p1": sig.p1 and list(sig.p1),
                     "center": sig.center and list(sig.center), "frac": _fraction(box, sig.mid),
                     "cn": sig.collinear_neighbours, "adj": _neighbours(shape, edge),
                     "mates": _line_mates(shape, edge)})
    return rows


def _old_sig(row):
    from ..semantic.identity import EdgeSig  # noqa: PLC0415

    def tup(v):
        return None if v is None else tuple(v)

    return EdgeSig(row["geom"], tuple(row["mid"]), row["length"], row["radius"], tup(row["p0"]), tup(row["p1"]),
                   tup(row["center"]), row.get("cn"))


def _dist(a, b) -> float:
    return math.dist(a, b)


def _candidate(name, sig) -> dict:
    return {"edge": name, "geom": sig.geom, "length": round(float(sig.length), 6),
            "mid": [round(float(c), 6) for c in sig.mid]}


def _clear_winner(scores: dict, scale: float, tol: float):
    """The key whose score is clearly the smallest (second at least twice as far plus a tolerance), else None."""
    ranked = sorted(scores.items(), key=lambda kv: kv[1])
    if len(ranked) == 1:
        return ranked[0][0]
    best, second = ranked[0][1], ranked[1][1]
    return ranked[0][0] if second >= 2.0 * best + tol * scale else None


def _tell_apart(row, names, live, shape_box, shape):
    """(winner name or None, why) among equal-looking candidate edges *names*."""
    adjacent = row.get("adj") or []
    if adjacent:
        same_sides = [n for n in names if _neighbours_of(shape, live, n) == adjacent]
        if same_sides:
            names = same_sides
    if len(names) == 1:
        return names[0], "the only one with the same neighbouring faces"
    diag = shape_box.DiagonalLength or 1.0
    by_place = {n: _dist(live[n].mid, tuple(row["mid"])) for n in names}
    by_fraction = {n: max(abs(a - b) for a, b in zip(_fraction(shape_box, live[n].mid), row["frac"])) for n in names}
    near = _clear_winner(by_place, diag, DISTANCE_TOL)
    moved = _clear_winner(by_fraction, 1.0, FRACTION_TOL)
    if near and moved and near != moved:
        return None, ("one edge stayed where it was (%s) and another sits where it was in the part's bounding box (%s)"
                      % (near, moved))
    winner = near or moved
    if winner is None:
        return None, "%d edges fit equally well (same kind, length, direction and neighbours)" % len(names)
    return winner, ("the one that stayed in place" if winner == near else "the one in the same place of the part")


_NEIGHBOUR_CACHE: dict = {}


def _neighbours_of(shape, live, name):
    key = (id(shape), name)
    if key not in _NEIGHBOUR_CACHE:
        if len(_NEIGHBOUR_CACHE) > 256:
            _NEIGHBOUR_CACHE.clear()
        _NEIGHBOUR_CACHE[key] = _neighbours(shape, shape.Edges[int(name[4:]) - 1])
    return _NEIGHBOUR_CACHE[key]


def _same_curve_kind(old, new) -> bool:
    if new.geom != old.geom:
        return False
    if old.geom == "Line":
        if old.p0 is None or new.p0 is None:
            return False
        a = _unit_sign(tuple(b - a for a, b in zip(old.p0, old.p1)))
        b = _unit_sign(tuple(q - p for p, q in zip(new.p0, new.p1)))
        return a == b
    return (old.radius is not None and new.radius is not None
            and abs(old.radius - new.radius) <= 1e-6 * max(1.0, old.length))


def _moved_pieces(row, old, live, shape):
    """Names of the pieces of a straight edge that moved AND was cut (by a hole, a slot) -- [] when not that case.

    The pieces are shorter edges of the same direction between the same neighbouring faces, all on one line, whose
    lengths together do not exceed the old edge. No edge of the old length with those neighbours may exist (that
    would be a plain move)."""
    adjacent = row.get("adj")
    if old.geom != "Line" or not adjacent or old.p0 is None or old.p1 is None:
        return []
    tol = 1e-6 * max(1.0, old.length)
    unit = _unit_sign(tuple(b - a for a, b in zip(old.p0, old.p1)))
    like = [n for n, s in live.items() if _same_curve_kind(old, s) and _neighbours_of(shape, live, n) == adjacent]
    if any(abs(live[n].length - old.length) <= tol for n in like):
        return []
    groups: dict = {}
    for n in like:
        if live[n].length >= old.length - tol:
            continue
        off = [a - b for a, b in zip(live[n].mid, old.p0)]
        along = sum(o * u for o, u in zip(off, unit))
        across = tuple(round((o - along * u) / max(1e-9, old.length) * 1000.0) for o, u in zip(off, unit))
        groups.setdefault(across, []).append(n)
    fits = [g for g in groups.values() if len(g) >= 2 and sum(live[n].length for n in g) <= old.length + tol]
    return sorted(fits[0]) if len(fits) == 1 else []


def _row_outcome(row, live, shape, box) -> RowOutcome:
    from ..semantic.identity import RefStatus, classify_edge_reference  # noqa: PLC0415

    old = _old_sig(row)
    sub = row["sub"]
    found = classify_edge_reference(old, live)
    status = found.status
    named = [_candidate(c.key, live[c.key]) for c in found.candidates if c.key in live]
    if status in (RefStatus.SAME, RefStatus.MOVED):
        return RowOutcome(sub, "resolved", status.value, [found.candidates[0].key], named, "; ".join(found.reasons))
    if status is RefStatus.SPLIT:
        pieces = [c.key for c in found.candidates]
        return RowOutcome(sub, "resolved", "split", pieces, named,
                          "the edge was split into %d pieces on its own curve; all are taken (%s)"
                          % (len(pieces), "; ".join(found.reasons)))
    pool = [c.key for c in found.candidates if c.key in live]
    if status is not RefStatus.SPLIT:
        pieces = _moved_pieces(row, old, live, shape)
        if pieces:
            return RowOutcome(sub, "resolved", "split", pieces, [_candidate(n, live[n]) for n in pieces],
                              "the edge moved and was cut into %d pieces between the same faces; all are taken" % len(pieces))
    if status is RefStatus.AMBIGUOUS and pool:
        tol = 1e-6 * max(1.0, old.length)
        if any(abs(live[n].length - old.length) > tol for n in pool):  # overlapping pieces / several containers
            return RowOutcome(sub, "ambiguous", "ambiguous", [], named, "; ".join(found.reasons))
        winner, why = _tell_apart(row, pool, live, box, shape)
        if winner is not None:
            return RowOutcome(sub, "resolved", "moved", [winner], named, why)
        return RowOutcome(sub, "ambiguous", "ambiguous", [], named, why)
    if status is RefStatus.MERGED:
        return RowOutcome(sub, "ambiguous", "merged", [], named,
                          "the edge is now part of a longer edge together with its collinear neighbour; the fillet "
                          "would then round more than it did")
    if status is RefStatus.RESHAPED and pool and row.get("adj") and _neighbours_of(shape, live, pool[0]) == row["adj"]:
        return RowOutcome(sub, "resolved", "reshaped", [pool[0]], named,
                          "one shorter piece of the old edge remains, between the same faces")
    if status is RefStatus.RESHAPED:
        return RowOutcome(sub, "ambiguous", "reshaped", [], named,
                          "only a shorter piece of the old edge remains and its neighbouring faces are not known "
                          "to be the same")
    # LOST (or a reshaped edge without neighbours): the edge may have moved and changed length with a dimension.
    adjacent = row.get("adj")
    if adjacent:
        like = [n for n, s in live.items() if _same_curve_kind(old, s) and _neighbours_of(shape, live, n) == adjacent]
        if len(like) == 1:
            return RowOutcome(sub, "resolved", "moved", like, [_candidate(n, live[n]) for n in like],
                              "the only edge of the same kind and direction between the same neighbouring faces")
        if like:
            winner, why = _tell_apart(row, like, live, box, shape)
            cands = [_candidate(n, live[n]) for n in like]
            if winner is not None:
                return RowOutcome(sub, "resolved", "moved", [winner], cands, why)
            return RowOutcome(sub, "ambiguous", "ambiguous", [], cands, why)
    return RowOutcome(sub, "lost", "lost", [], named, "no edge of the rebuilt shape is compatible with it"
                      + ("" if adjacent else " (its neighbouring faces were not recorded)"))


def _join_merged(rows, outcomes) -> None:
    """Pieces of one edge that are one edge again (a hole closed up): when the remembered rows are ALL the pieces
    that were on that line (each row counted its mates) and they now meet in one longer edge, the whole edge is taken."""
    groups: dict = {}
    for index, outcome in enumerate(outcomes):
        if outcome.resolved and outcome.change in ("moved", "merged") and len(outcome.targets) == 1:
            groups.setdefault(outcome.targets[0], []).append(index)
    for edge, owners in groups.items():
        if len(owners) > 1 and all(rows[i].get("mates") is not None and len(owners) == rows[i]["mates"] + 1 for i in owners):
            for i in owners:
                o = outcomes[i]
                outcomes[i] = RowOutcome(o.sub, "resolved", "merged", [edge], o.candidates,
                                         "the %d pieces that were remembered are one edge again; the whole edge is taken"
                                         % len(owners))


def resolve(rows, shape) -> Refind:
    """Resolve every remembered edge row against *shape*."""
    _NEIGHBOUR_CACHE.clear()
    live = _live(shape)
    box = shape.BoundBox
    outcomes = [_row_outcome(row, live, shape, box) for row in rows]
    _join_merged(rows, outcomes)
    claimed: dict = {}
    for index, outcome in enumerate(outcomes):
        for target in outcome.targets:
            claimed.setdefault(target, []).append(index)
    for target, owners in claimed.items():
        if len(owners) > 1 and not all(outcomes[i].change == "merged" for i in owners):
            for index in owners:
                o = outcomes[index]
                outcomes[index] = RowOutcome(o.sub, "ambiguous", "collision", [], o.candidates,
                                             "%s would be the new edge of %d remembered edges" % (target, len(owners)))
    _NEIGHBOUR_CACHE.clear()
    return Refind(outcomes)


def found_text(refind: Refind) -> str:
    """What was special about edges that were found again by taking pieces or by their neighbouring faces ('' if plain)."""
    parts = ["%s -> %s (%s)" % (o.sub, ", ".join(o.targets), o.reason) for o in refind.outcomes
             if o.resolved and o.change not in ("same", "moved") or (o.resolved and len(o.targets) > 1)]
    return "; ".join(parts)


def way_out(feature: str, base: str) -> str:
    return (f"Re-pick its edges: CAD.FEATURE.EDIT object={feature} property=Edges value=[1-based edge numbers of "
            f"{base}, from document_inspect] unsuppress=true")


def explain(refind: Refind, feature: str, base: str) -> str:
    """The sentence for the edges that did not resolve: what each was, the candidates, the way out ('' when all resolved)."""
    bad = [o for o in refind.outcomes if not o.resolved]
    if not bad:
        return ""
    parts = []
    for o in bad:
        names = ", ".join("%s (%s %.4g mm near %s)" % (c["edge"], c["geom"], c["length"],
                                                       tuple(round(x, 2) for x in c["mid"])) for c in o.candidates)
        parts.append("%s is %s after the edit: %s%s" % (o.sub, o.outcome, o.reason,
                                                        ("; candidates: " + names) if names else "; no candidate"))
    return "; ".join(parts) + ". " + way_out(feature, base)
