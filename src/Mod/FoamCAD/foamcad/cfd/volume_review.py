# SPDX-License-Identifier: LGPL-2.1-or-later
"""Opening proposals and reviewed capping for internal volume extraction (G1, CF-4 / CR-12).

`extract()` never infers openings (RG4, ADR-RG4-001): caps are supplied. That
stays true here. What this module adds is the *offer*: it finds every opening
of the walls it is given, describes each one so a person can judge it, and
applies exactly the ones the person accepted.

Three rules, from Plan III.4(4) and CR-12:

  * **Proposals, never decisions.** A proposal says where an opening is, how big
    it is and which way is outward. It does not say inlet or outlet, does not
    pick a boundary type, and nothing is capped until its id is passed back in
    `caps_accepted`.
  * **Ambiguous ownership is a question, not a guess.** A loop that is not
    planar, is not closed, is shared by two bodies' rims (a joint, not an
    opening) or whose cap would sit inside another body's material is marked
    `needs_review` with the reason, cannot be accepted, and an attempt to accept
    it is refused with a message that says why and what to do.
  * **A leak is reported where it is.** A proposed opening that was not accepted
    and that the seed's fluid escapes through is named in the leak, with its
    loop outline, so the GUI can highlight it.

The first half is pure bookkeeping (plain CPython, `Test/test_volume_review.py`).
The second half finds and builds on real shapes and needs the kernel
(`Test/volume_extract_check.py`).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

SCHEMA = "foamcad.opening-proposals.v1"

#: A leak path point within this many equivalent radii of an unaccepted
#: opening's centre is taken to run through that opening.
REACH_FACTOR = 1.5


def port_role_choices() -> tuple:
    """The surface roles a named port can take (`port_roles`), inlet and outlet first."""
    from ..naming.handlers import SURFACE_ROLES  # noqa: PLC0415

    first = ("inlet", "outlet", "wall")
    rest = sorted(role.value for role in SURFACE_ROLES if role.value not in first + ("unclassified",))
    return first + tuple(rest)


class OpeningReviewError(ValueError):
    """An accepted cap id is unknown, duplicated or needs a human decision first."""


# --------------------------------------------------------------------------
# Pure half
# --------------------------------------------------------------------------


def recommended_sew_tolerance(proposals):
    """The sew tolerance (mm) that closes every unclosed loop that has one measurable gap (BUG-460), or None."""
    wanted = [p["close_with_sew_tol_mm"] for p in proposals if p.get("close_with_sew_tol_mm")]
    return max(wanted) if wanted else None


def _sort_key(loop: dict):
    return (tuple(round(float(c), 6) for c in loop["centre"]), round(float(loop["area_mm2"]), 6))


def number_proposals(loops) -> list[dict]:
    """Give each detected loop a stable id, `<object>:O<n>`.

    Numbered per object in position order (then area), so the id depends on the
    geometry and not on the order the kernel happened to list the edges in.
    """
    by_object: dict = {}
    for loop in loops:
        by_object.setdefault(loop["object"], []).append(dict(loop))
    numbered = []
    for name in sorted(by_object):
        for n, loop in enumerate(sorted(by_object[name], key=_sort_key), start=1):
            loop["id"] = f"{name}:O{n}"
            loop["centre"] = [float(c) for c in loop["centre"]]
            loop["status"] = "proposed"
            loop["reasons"] = []
            numbered.append(loop)
    return numbered


def classify_proposals(proposals, *, tol: float = 1e-3, overlaps=None) -> list[dict]:
    """Mark the proposals a flat cap cannot be offered for without review.

    `overlaps` maps a proposal id to the names of other walls whose material the
    cap would sit in (found on the kernel's solids by `detect`).
    """
    overlaps = overlaps or {}
    out = [dict(p, reasons=list(p.get("reasons", []))) for p in proposals]
    for p in out:
        if not p.get("closed", True):
            gap = p.get("gap_mm")
            if gap is not None and gap > 0.0:
                # BUG-460: say how wide the gap is and the sew tolerance that would close it.
                p["close_with_sew_tol_mm"] = float("%.3g" % (gap * 1.25 + 1e-9))
                p["reasons"].append(
                    f"the loop is not closed: its ends are {gap:.6g} mm apart, so no cap can bound it. "
                    f"Detect again with a sew tolerance of {p['close_with_sew_tol_mm']:.3g} mm "
                    f"or more (the tolerance option), or repair the gap, or cap it by hand")
            else:
                p["reasons"].append(
                    "the loop is not closed, so no cap can bound it; repair the gap or cap it by hand")
        p["cap_kind"] = "flat"
        if not p.get("planar", True):
            if p.get("fillable") and p.get("closed", True):
                # BUG-460: a closed non-planar loop is capped with a surface filled through it.
                p["cap_kind"] = "filled"
            else:
                p["reasons"].append(
                    "the loop is not planar and no surface could be filled through it, so a cap "
                    "would not match it; repair the loop or cap it by hand (PREP.CAP_OPENING)")
        for other in overlaps.get(p["id"], ()):
            p["reasons"].append(
                f"the cap would sit inside the material of {other}; decide which body owns "
                f"the region before capping")
    for i, p in enumerate(out):
        for q in out[i + 1:]:
            if p["object"] == q["object"]:
                continue
            gap = math.dist(p["centre"], q["centre"])
            scale = max(float(p["area_mm2"]), float(q["area_mm2"]), 1e-12)
            if gap <= tol and abs(float(p["area_mm2"]) - float(q["area_mm2"])) <= 0.01 * scale:
                p["reasons"].append(
                    f"coincides with the loop {q['id']} of {q['object']}: this is a joint "
                    f"between {p['object']} and {q['object']}, not an opening; sew or fuse "
                    f"the bodies, or confirm it really is open")
                q["reasons"].append(
                    f"coincides with the loop {p['id']} of {p['object']}: this is a joint "
                    f"between {q['object']} and {p['object']}, not an opening; sew or fuse "
                    f"the bodies, or confirm it really is open")
    for p in out:
        if p["reasons"]:
            p["status"] = "needs_review"
    return out


def accepted_proposals(proposals, ids) -> list[dict]:
    """The proposals named by `ids`, in proposal order; refuse what cannot be capped."""
    ids = list(ids or ())
    known = {p["id"]: p for p in proposals}
    if len(set(ids)) != len(ids):
        raise OpeningReviewError(f"caps_accepted lists an id twice: {ids}")
    unknown = [i for i in ids if i not in known]
    if unknown:
        raise OpeningReviewError(
            f"no proposed opening {unknown}; the detected openings are {sorted(known)}. "
            f"Run CFD.DETECT_OPENINGS again if the walls changed.")
    ambiguous = [known[i] for i in ids if known[i]["status"] != "proposed"]
    if ambiguous:
        detail = "; ".join(f"{p['id']}: {' '.join(p['reasons'])}" for p in ambiguous)
        raise OpeningReviewError(
            f"review requested before {sorted(p['id'] for p in ambiguous)} can be capped -- "
            f"{detail}")
    return [p for p in proposals if p["id"] in set(ids)]


def _reach(p: dict) -> float:
    radius = math.sqrt(max(float(p["area_mm2"]), 0.0) / math.pi)
    return max(REACH_FACTOR * radius, float(p.get("extent_mm", 0.0)))


def _in_polygon(point, polygon) -> bool:
    """Ray-casting test of 2-D `point` in `polygon` (a list of (u, v))."""
    inside = False
    j = len(polygon) - 1
    for i in range(len(polygon)):
        (ui, vi), (uj, vj) = polygon[i], polygon[j]
        if (vi > point[1]) != (vj > point[1]) and                 point[0] < (uj - ui) * (point[1] - vi) / (vj - vi) + ui:
            inside = not inside
        j = i
    return inside


def path_crosses_opening(p: dict, a, b) -> bool:
    """Does the segment a-b pass through the opening's loop (BUG-462)?

    Needs the proposal's outward normal and outline; a proposal without them (an
    unclosed or non-planar loop) cannot be crossed in a defined sense and is left
    to proximity.
    """
    normal, outline = p.get("normal"), p.get("outline") or []
    if normal is None or len(outline) < 3 or a is None or b is None:
        return False
    c = p["centre"]
    da = sum((x - y) * n for x, y, n in zip(a, c, normal))
    db = sum((x - y) * n for x, y, n in zip(b, c, normal))
    if da * db > 0.0 or da == db:
        return False
    t = da / (da - db)
    hit = [x + t * (y - x) for x, y in zip(a, b)]
    # In-plane basis (u, v) from the normal.
    ref = (1.0, 0.0, 0.0) if abs(normal[0]) < 0.9 else (0.0, 1.0, 0.0)
    u = [ref[1] * normal[2] - ref[2] * normal[1], ref[2] * normal[0] - ref[0] * normal[2],
         ref[0] * normal[1] - ref[1] * normal[0]]
    un = math.sqrt(sum(x * x for x in u)) or 1.0
    u = [x / un for x in u]
    v = [normal[1] * u[2] - normal[2] * u[1], normal[2] * u[0] - normal[0] * u[2],
         normal[0] * u[1] - normal[1] * u[0]]

    def flat(q):
        d = [x - y for x, y in zip(q, c)]
        return (sum(x * y for x, y in zip(d, u)), sum(x * y for x, y in zip(d, v)))

    return _in_polygon(flat(hit), [flat(q) for q in outline])


def unclosed_openings(proposals, *, accepted, points, path=None) -> list[dict]:
    """Proposed openings that were *not* accepted and that `points` run through.

    `points` is a leak's location and path. An opening the path actually crosses
    (a segment of the path passes through its loop) is named with `how: "crosses"`;
    when the path crosses none, the single nearest opening within reach is named
    with `how: "near"`. Naming every opening within reach confused close openings
    (BUG-462). Nearest first. `path`, when given, is the polyline whose segments are
    tested for crossing (`points` then only measures proximity).
    """
    accepted = set(accepted or ())
    pts = [q for q in points if q is not None]
    route = [q for q in (path if path is not None else pts) if q is not None]
    found = []
    for p in proposals:
        if p["id"] in accepted:
            continue
        d = min((math.dist(p["centre"], q) for q in pts), default=None)
        crosses = any(path_crosses_opening(p, a, b) for a, b in zip(route, route[1:]))
        if d is None or (d > _reach(p) and not crosses):
            continue
        found.append({"id": p["id"], "object": p["object"], "centre": list(p["centre"]),
                      "distance_mm": round(d, 6), "area_mm2": p["area_mm2"],
                      "outline": p.get("outline", []), "how": "crosses" if crosses else "near"})
    found.sort(key=lambda f: (f["distance_mm"], f["id"]))
    crossing = [f for f in found if f["how"] == "crosses"]
    return crossing if crossing else found[:1]


def adjacency(gaps, *, contact_tol: float, max_gap: float) -> list[dict]:
    """Which fluid volumes touch or nearly touch, from their pairwise distances."""
    out = []
    for (a, b), gap in sorted(gaps.items()):
        if gap <= contact_tol:
            out.append({"a": a, "b": b, "gap_mm": round(float(gap), 9), "kind": "shared_interface"})
        elif gap <= max_gap:
            out.append({"a": a, "b": b, "gap_mm": round(float(gap), 9), "kind": "thin_wall"})
    return out


def describe_proposal(p: dict) -> str:
    """One line for the review list: id, size, area, outward normal, status."""
    n = p.get("normal")
    normal = "n/a" if n is None else "(%.2f, %.2f, %.2f)" % tuple(n)
    line = "%s  D=%.4g mm  A=%.4g mm2  out %s" % (
        p["id"], p.get("equivalent_diameter_mm", 0.0), p["area_mm2"], normal)
    if p.get("cap_kind") == "filled":
        line += "  [filled cap]"
    if p["status"] != "proposed":
        line += "  [needs review]"
    return line


def describe_leak(index: int, leak: dict) -> str:
    """One line for the leak list: where, how wide, which opening or pair."""
    where = leak.get("location")
    at = "" if not where else " at (%.1f, %.1f, %.1f)" % tuple(where)
    gap = leak.get("gap_mm")
    what = "passage" if gap is None else "%.4g mm gap" % gap
    via = leak.get("openings") or []
    tail = ""
    if via:
        tail = " through opening " + ", ".join(o["id"] for o in via)
    elif leak.get("between"):
        tail = " between solids %s" % (list(leak["between"]),)
    face = leak.get("nearest_face")
    if face:
        tail += ", nearest face %s.%s" % (face["object"], face["face"])
    return "Leak %d: %s%s%s" % (index, what, at, tail)


#: Fractions of a bore's size tried, in order, for how far inside the seed goes (BUG-463).
SEED_DEPTH_FRACTIONS = (0.5, 0.25, 0.1, 0.05, 0.02)


def pick_seed(origin, direction, scale, clear, *, sides=(1,), fractions=SEED_DEPTH_FRACTIONS):
    """A seed `origin + side * direction * scale * fraction` that `clear(origin, point)` accepts.

    Tries the deepest first and shrinks, on each of `sides` (+1 along `direction`,
    -1 against it), so a thin wall that a fixed offset would step through is not.
    Returns (point, depth) or None: no clear point is reported, never guessed.
    """
    for side in sides:
        for fraction in fractions:
            depth = float(scale) * fraction
            point = tuple(float(o) + side * float(d) * depth for o, d in zip(origin, direction))
            if clear(tuple(origin), point):
                return point, depth
    return None


@dataclass
class ReviewState:
    """What the panel's accept boxes and seed field mean as operation parameters."""

    proposals: list
    accepted: set = field(default_factory=set)
    seed: tuple | None = None
    #: opening id -> the name the user gave that port (kept on the extracted fluid).
    port_names: dict = field(default_factory=dict)
    #: opening id -> the surface role the user gave that named port (PLAN-024 3-G); none = unclassified.
    port_roles: dict = field(default_factory=dict)

    def set_port_role(self, proposal_id: str, role: str) -> None:
        if proposal_id not in {p["id"] for p in self.proposals}:
            raise OpeningReviewError(
                f"no proposed opening {proposal_id!r}; the detected openings are "
                f"{sorted(p['id'] for p in self.proposals)}")
        text = str(role or "").strip().lower()
        if text and text not in port_role_choices():
            raise OpeningReviewError(f"{role!r} is not a surface role; the roles are {list(port_role_choices())}")
        if text:
            self.port_roles[proposal_id] = text
        else:
            self.port_roles.pop(proposal_id, None)

    def set_port_name(self, proposal_id: str, name: str) -> None:
        if proposal_id not in {p["id"] for p in self.proposals}:
            raise OpeningReviewError(
                f"no proposed opening {proposal_id!r}; the detected openings are "
                f"{sorted(p['id'] for p in self.proposals)}")
        if str(name).strip():
            self.port_names[proposal_id] = str(name).strip()
        else:
            self.port_names.pop(proposal_id, None)

    def set_accepted(self, proposal_id: str, on: bool) -> None:
        if on:
            accepted_proposals(self.proposals, [proposal_id])  # refuses unknown / ambiguous
            self.accepted.add(proposal_id)
        else:
            self.accepted.discard(proposal_id)

    def params(self) -> dict:
        out: dict = {}
        order = [p["id"] for p in self.proposals if p["id"] in self.accepted]
        if order:
            out["caps_accepted"] = order
        names = {i: self.port_names[i] for i in order if i in self.port_names}
        if names:
            out["port_names"] = names
        roles = {i: self.port_roles[i] for i in names if i in self.port_roles}
        if roles:
            out["port_roles"] = roles  # a role needs a name: the facade refuses a role on an unnamed port
        if self.seed is not None:
            out["seed"] = [float(c) for c in self.seed]
        return out


# --------------------------------------------------------------------------
# Kernel half
# --------------------------------------------------------------------------


@dataclass
class Detection:
    """Proposals plus the geometry needed to build the accepted caps."""

    proposals: list = field(default_factory=list)
    #: id -> geometry record (wire / face, sewn shape) for `apply_accepted`.
    geometry: dict = field(default_factory=dict, repr=False)
    #: object name -> the sewn copy the free loops were found on.
    sewn: dict = field(default_factory=dict, repr=False)

    def to_dict(self) -> dict:
        return {
            "schema": SCHEMA,
            "proposals": self.proposals,
            "proposed": sum(1 for p in self.proposals if p["status"] == "proposed"),
            "needs_review": sum(1 for p in self.proposals if p["status"] != "proposed"),
            "note": ("proposals only: nothing is capped until its id is passed as caps_accepted, "
                     "and no opening is classified as inlet, outlet or wall"),
        }


def _vec(v) -> list[float]:
    return [round(float(v.x), 9), round(float(v.y), 9), round(float(v.z), 9)]


def _outline(wire, points: int = 48) -> list:
    try:
        return [_vec(v) for v in wire.discretize(Number=points)]
    except Exception:  # noqa: BLE001 - highlight is an aid; the proposal stands without it
        return []


def _wire_geometry(wire):
    """(planar, plane normal, area, disc) of a closed wire; planar False when no plane fits."""
    import Part  # noqa: PLC0415

    try:
        plane = wire.findPlane()
    except Exception:  # noqa: BLE001
        plane = None
    if plane is None:
        try:
            return False, None, float(Part.Face(wire).Area), None
        except Exception:  # noqa: BLE001
            return False, None, 0.0, None
    disc = Part.Face(wire)
    n = disc.normalAt(*[(a + b) / 2.0 for a, b in zip(disc.ParameterRange[::2], disc.ParameterRange[1::2])])
    return True, n, float(disc.Area), disc


def _filled_face(wire):
    """A surface filled through a closed non-planar `wire` (BUG-460), or None.

    Only offered when the kernel returns a valid face that spans the loop: its
    area is positive and its boundary is the loop (same edge count).
    """
    import Part  # noqa: PLC0415

    try:
        face = Part.makeFilledFace(wire.OrderedEdges)
    except Exception:  # noqa: BLE001 - a loop the kernel cannot fill stays a review item
        return None
    if face is None or face.isNull() or not face.isValid() or face.Area <= 0.0:
        return None
    if len(face.OuterWire.Edges) != len(wire.Edges):
        return None
    return face


def _extent(wire, centre) -> float:
    return max((v.Point.distanceToPoint(centre) for v in wire.Vertexes), default=0.0)


def _free_ends(edges) -> list:
    """The end points of an edge chain that meet no other end within 1e-7 mm."""
    ends: list = []
    for edge in edges:
        for vertex in edge.Vertexes[:2] if len(edge.Vertexes) >= 2 else edge.Vertexes:
            point = vertex.Point
            for k, (other, count) in enumerate(ends):
                if point.distanceToPoint(other) <= 1e-7:
                    ends[k] = (other, count + 1)
                    break
            else:
                ends.append((point, 1))
    return [point for point, count in ends if count == 1]


def chain_gap(edges):
    """The distance between the two free ends of an open edge chain, or None when it has none.

    The free ends are the edge end points that appear once (an end that meets another edge within
    1e-7 mm appears twice). A chain with exactly two free ends is bridgeable; its gap is their
    distance. More than two ends (a branching or broken chain) has no single gap.
    """
    free = _free_ends(edges)
    if len(free) != 2:
        return None
    return float(free[0].distanceToPoint(free[1]))


def pair_ends(points, tol: float):
    """Each free end of a broken loop paired with its nearest free end, or None (BUG-460 r2).

    Sewing at a tolerance joins the walls but can leave a loop's corners up to that tolerance
    apart; the loop is closed at that tolerance when every end has a partner within `tol`.
    """
    left = [tuple(float(c) for c in p) for p in points]
    if not left or len(left) % 2:
        return None
    pairs = []
    while left:
        a = left.pop(0)
        b = left.pop(min(range(len(left)), key=lambda i: math.dist(a, left[i])))
        if math.dist(a, b) > tol:
            return None
        pairs.append((a, b))
    return pairs


def _bridged_wire(cluster, tol: float):
    """`cluster` closed with a short line across each end pair within `tol`, or None (BUG-460 r2)."""
    import FoamApp  # noqa: PLC0415
    import Part  # noqa: PLC0415

    pairs = pair_ends(_free_ends(cluster), tol)
    if not pairs:
        return None
    try:
        bridges = [Part.makeLine(FoamApp.Vector(*a), FoamApp.Vector(*b)) for a, b in pairs]
        wire = Part.Wire(list(cluster) + bridges)
    except Exception:  # noqa: BLE001 - an unbridgeable loop stays unclosed
        return None
    return wire if wire.isClosed() else None


def _seam_gap(shape, cluster, sew_tol: float):
    """The widest hairline gap a closed loop runs along, or None (BUG-460 r2).

    Walls a hairline apart are not sewn at `sew_tol`, so the free edges along the gap join the rim
    into one closed, non-planar loop. An edge whose midpoint lies more than `sew_tol` but at most
    2 % of the shape's size from a face runs along such a gap; the gap is that distance.
    """
    import Part  # noqa: PLC0415

    hair = 0.02 * shape.BoundBox.DiagonalLength
    widest = None
    for edge in cluster:
        mid = edge.valueAt((edge.FirstParameter + edge.LastParameter) / 2.0)
        probe = Part.Vertex(mid)
        nearest = None
        for face in shape.Faces:
            box = face.BoundBox
            box.enlarge(hair)
            if not box.isInside(mid):
                continue
            d = float(face.distToShape(probe)[0])
            if sew_tol < d <= hair and (nearest is None or d < nearest):
                nearest = d
        if nearest is not None and (widest is None or nearest > widest):
            widest = nearest
    return widest


def _free_loops(shape, sew_tol: float):
    """Closed/open loops of free edges of `shape`'s shells, on a sewn copy."""
    import Part  # noqa: PLC0415

    sewn = shape.copy()
    try:
        sewn.sewShape(sew_tol)
    except Exception:  # noqa: BLE001 - detect on the shape as given
        sewn = shape.copy()
    if sewn.ShapeType == "Face":
        sewn = Part.Shell([sewn])
    if hasattr(sewn, "getFreeEdges"):
        edges = list(sewn.getFreeEdges().Edges)
    else:
        edges = [e for sh in getattr(sewn, "Shells", ()) if hasattr(sh, "getFreeEdges")
                 for e in sh.getFreeEdges().Edges]
    loops = []
    for cluster in Part.sortEdges(edges) if edges else []:
        try:
            wire = Part.Wire(cluster)
            closed = bool(wire.isClosed())
        except Exception:  # noqa: BLE001 - an unorderable loop is still an opening
            wire, closed = None, False
        if not closed:
            bridged = _bridged_wire(cluster, sew_tol)
            if bridged is not None:
                wire, closed = bridged, True
        loops.append((cluster, wire, closed))
    return sewn, loops


def _outward_sign(sewn, wire, normal) -> float:
    """+1 if `normal` points away from the surface the loop bounds, else -1.

    The faces behind a free loop lie on the surface side: the loop's edge
    midpoints sit further along the outward direction than the centres of the
    faces they bound.
    """
    total = 0.0
    for edge in wire.Edges:
        mid = edge.valueAt((edge.FirstParameter + edge.LastParameter) / 2.0)
        for face in sewn.Faces:
            if any(e.isSame(edge) for e in face.Edges):
                total += (mid - face.CenterOfMass).dot(normal)
    return 1.0 if total >= 0.0 else -1.0


def detect(named_shapes, *, sew_tol: float = 1e-3, tol: float = 1e-3) -> Detection:
    """Every opening of `named_shapes` ([(name, shape)]) as a classified proposal.

    Two kinds, because ducts reach this operation in two forms:

      * `free_loop`: a surface or open shell; the opening is a loop of free edges.
      * `bore_end`: a closed solid duct; the opening is the inner loop of a planar
        face whose inside is void (a bore), as opposed to a boss (inside is
        material), which is skipped.

    Nothing is changed and nothing is accepted.
    """
    import FoamApp  # noqa: PLC0415,F401
    import Part  # noqa: PLC0415,F401

    from ..cad.inside import contains  # noqa: PLC0415  (BUG-300: OCCT's isInside misses freeform insides)

    det = Detection()
    raw: list[dict] = []
    for name, shape in named_shapes:
        if shape is None or shape.isNull():
            continue
        solids = list(shape.Solids)
        if not solids:
            sewn, loops = _free_loops(shape, sew_tol)
            det.sewn[name] = sewn
            for cluster, wire, closed in loops:
                planar, normal, area, disc = (False, None, 0.0, None)
                centre = None
                fillable = False
                if closed and wire is not None:
                    planar, normal, area, disc = _wire_geometry(wire)
                    if not planar:
                        disc = _filled_face(wire)
                        if disc is not None:
                            fillable, area = True, float(disc.Area)
                            u0, u1, v0, v1 = disc.ParameterRange
                            normal = disc.normalAt((u0 + u1) / 2.0, (v0 + v1) / 2.0)
                    centre = disc.CenterOfMass if disc is not None else wire.BoundBox.Center
                else:
                    box = FoamApp.BoundBox()
                    for e in cluster:
                        box.add(e.BoundBox)
                    centre = box.Center
                seam = None
                if closed and not planar and not fillable:
                    seam = _seam_gap(shape, cluster, sew_tol)
                    closed = seam is None
                if normal is not None:
                    normal = normal * _outward_sign(sewn, wire, normal)
                perimeter = sum(e.Length for e in cluster)
                loop = {
                    "object": name, "kind": "free_loop", "closed": closed, "planar": planar,
                    "centre": _vec(centre), "area_mm2": round(area, 9),
                    "perimeter_mm": round(perimeter, 9),
                    "normal": _vec(normal) if normal is not None else None,
                    "orientation": "outward" if normal is not None else "undetermined",
                    "outline": _outline(wire) if wire is not None else [],
                    "extent_mm": round(_extent(wire, centre), 9) if wire is not None else 0.0,
                    "fillable": fillable,
                    "gap_mm": (round(seam, 9) if seam is not None else
                               round(chain_gap(cluster), 9)
                               if not closed and chain_gap(cluster) is not None else None),
                    "_wire": wire, "_cluster": cluster, "_normal": normal, "_centre": centre,
                    "_disc": disc,
                }
                loop["_probes"] = [] if normal is None else [
                    centre + normal * max(1e-4, 1e-3 * (area ** 0.5 if area else 1.0)), centre]
                raw.append(loop)
            continue
        for s_index, solid in enumerate(solids, start=1):
            face_ids = {f.hashCode(): i for i, f in enumerate(shape.Faces, start=1)}
            for face in solid.Faces:
                if type(face.Surface).__name__ != "Plane" or len(face.Wires) < 2:
                    continue
                u0, u1, v0, v1 = face.ParameterRange
                face_normal = face.normalAt((u0 + u1) / 2.0, (v0 + v1) / 2.0)
                outer = face.OuterWire
                for wire in face.Wires:
                    if wire.isSame(outer):
                        continue
                    planar, _n, area, disc = _wire_geometry(wire)
                    if disc is None:
                        continue
                    centre = disc.CenterOfMass
                    eps = max(1e-4, 1e-3 * face.BoundBox.DiagonalLength)
                    if contains(solid, centre - face_normal * eps, 1e-7, False):  # BUG-300
                        continue  # a boss: material inside the loop, not a bore
                    face_no = face_ids.get(face.hashCode(), 0)
                    loop = {
                        "object": name, "kind": "bore_end", "closed": True, "planar": True,
                        "centre": _vec(centre), "area_mm2": round(area, 9),
                        "perimeter_mm": round(wire.Length, 9),
                        "normal": _vec(face_normal), "orientation": "outward",
                        "outline": _outline(wire), "extent_mm": round(_extent(wire, centre), 9),
                        "face_ref": f"{name}.Face{face_no}" if face_no else "",
                        "_wire": wire, "_face": face, "_solid": solid, "_normal": face_normal,
                        "_centre": centre,
                    }
                    loop["_probes"] = [centre + face_normal * eps]
                    raw.append(loop)

    for loop in raw:
        loop["equivalent_diameter_mm"] = round(2.0 * math.sqrt(max(loop["area_mm2"], 0.0) / math.pi), 9)
    numbered = number_proposals(raw)

    # Ownership: would the cap sit in another wall's material?
    overlaps: dict = {}
    for loop in numbered:
        for other_name, other in named_shapes:
            if other_name == loop["object"] or other is None or other.isNull():
                continue
            for solid in other.Solids:
                if any(contains(solid, pt, 1e-7, True) for pt in loop.get("_probes", ())):  # BUG-300
                    overlaps.setdefault(loop["id"], []).append(other_name)
                    break
    classified = classify_proposals(numbered, tol=tol, overlaps=overlaps)

    for p in classified:
        det.geometry[p["id"]] = {k: p.pop(k) for k in list(p) if k.startswith("_")}
        det.geometry[p["id"]]["kind"] = p["kind"]
        det.geometry[p["id"]]["object"] = p["object"]
    det.proposals = classified
    return det


def _bore_plug(rec, all_bore_records):
    """A plug that seals one bore end, covering the end face but no other opening."""
    import Part  # noqa: PLC0415

    face = rec["_face"]
    normal = rec["_normal"]
    thickness = max(face.BoundBox.DiagonalLength * 0.1, 1.0)
    base = Part.Face(face.OuterWire)
    for other in all_bore_records:
        if other is rec or not other["_face"].isSame(face):
            continue
        base = base.cut(Part.Face(other["_wire"]))
    return base.extrude(normal * thickness)


def cap_face(detection: Detection, proposal: dict):
    """The face that caps an accepted free-loop opening: flat, or filled through the loop."""
    import Part  # noqa: PLC0415

    rec = detection.geometry[proposal["id"]]
    filled = rec.get("_disc") if proposal.get("cap_kind") == "filled" else None
    return filled if filled is not None else Part.Face(rec["_wire"])


def apply_accepted(named_shapes, detection: Detection, accepted: list[dict]):
    """Build what the accepted caps change: (replacements, plugs).

    `replacements` maps an object name to ("wall"|"enclosure", [shapes]) for each
    surface/shell wall that got cap faces; `plugs` are sealing solids for bore
    ends, to be fused with the walls. Raises `OpeningReviewError` when the
    accepted free loops do not close their body.
    """
    import Part  # noqa: PLC0415

    from .internal import ExtractionError  # noqa: PLC0415
    from ..cad.safe_solid import solid_from_shell  # noqa: PLC0415
    from ..prep.repair_extra import caps_clash  # noqa: PLC0415

    replacements: dict = {}
    plugs = []
    by_object: dict = {}
    for p in accepted:
        by_object.setdefault(p["object"], []).append(p)
    shapes = dict(named_shapes)
    for name, items in by_object.items():
        free = [p for p in items if p["kind"] == "free_loop"]
        bores = [p for p in items if p["kind"] == "bore_end"]
        if bores:
            records = [detection.geometry[p["id"]] for p in detection.proposals
                       if p["object"] == name and p["kind"] == "bore_end"]
            for p in bores:
                plugs.append(_bore_plug(detection.geometry[p["id"]], records))
        if free:
            sewn = detection.sewn[name]
            faces = list(sewn.Faces)
            caps = [cap_face(detection, p) for p in free]
            shell = Part.Shell(faces + caps)
            shell.sewShape(1e-3)
            if not shell.isClosed():
                left = [q["id"] for q in detection.proposals
                        if q["object"] == name and q["id"] not in {x["id"] for x in free}]
                raise ExtractionError(
                    f"{name} is still open after capping {[p['id'] for p in free]}"
                    + (f"; the openings not accepted are {left}" if left else
                       "; no other opening was detected, so the leftover gap is a defect "
                       "(run PREP.ANALYZE)")
                    + ". Accept every opening the fluid must be closed at, or repair the gap.")
            capped = solid_from_shell(shell)
            if caps_clash(capped, caps, 1e-3):
                raise ExtractionError(f"{name}: the caps would cut through each other or the walls, so no fluid was "
                                      f"made. Cap the openings one by one.")
            kind = "wall" if shapes[name].Solids else "enclosure"
            replacements[name] = (kind, [capped])
    return replacements, plugs


def seed_near(shapes, origin, direction, scale, *, sides=(1,)):
    """A seed point near `origin` that is in the open space, or None (BUG-463).

    `direction` is where the fluid should be (the opening's inward direction, a
    picked face's outward normal); `scale` is the bore size the depth is a
    fraction of. A candidate is rejected when it lies in a wall's material or the
    straight segment from `origin` to it crosses a wall face, so a thin wall is
    never stepped through. Depth shrinks (`SEED_DEPTH_FRACTIONS`) until one clears.
    """
    import FoamApp  # noqa: PLC0415
    import Part  # noqa: PLC0415

    from ..cad.inside import contains  # noqa: PLC0415

    V = FoamApp.Vector
    walls = [s for s in shapes if s is not None and not s.isNull()]

    def clear(start, point):
        p, o = V(*point), V(*start)
        if any(contains(solid, p, 1e-7, True) for s in walls for solid in s.Solids):
            return False
        line = Part.makeLine(o, p)
        for s in walls:
            try:
                hits = s.section(line).Vertexes
            except Exception:  # noqa: BLE001 - an unsectionable wall cannot vouch for the segment
                return False
            if any(v.Point.distanceToPoint(o) > 1e-6 for v in hits):
                return False
        return True

    return pick_seed(origin, direction, scale, clear, sides=sides)


# --------------------------------------------------------------------------
# After extraction: ports, components
# --------------------------------------------------------------------------


def _in_outline(point, outline, normal) -> bool:
    """`point` lies inside the closed polygon `outline` seen along `normal` (even-odd rule)."""
    n = normal
    helper = (1.0, 0.0, 0.0) if abs(n[0]) < 0.9 else (0.0, 1.0, 0.0)
    u = (n[1] * helper[2] - n[2] * helper[1], n[2] * helper[0] - n[0] * helper[2],
         n[0] * helper[1] - n[1] * helper[0])
    lu = math.sqrt(sum(c * c for c in u))
    u = tuple(c / lu for c in u)
    v = (n[1] * u[2] - n[2] * u[1], n[2] * u[0] - n[0] * u[2], n[0] * u[1] - n[1] * u[0])

    def flat(q):
        return (sum(a * b for a, b in zip(q, u)), sum(a * b for a, b in zip(q, v)))

    x, y = flat(point)
    poly = [flat(q) for q in outline]
    inside = False
    for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1]):
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside


def _split_port(shape, p: dict, tol: float) -> list[int]:
    """Fluid faces (1-based) that together fill an accepted cap whose footprint was split (BUG-553).

    Planar faces in the cap's plane whose centres lie inside the cap's outline; kept when their
    area adds up to at least half the cap's and no more than all of it (walls standing on the
    opening take the rest), else none.
    """
    raw = p.get("normal")
    outline = p.get("outline") or []
    if not raw or len(outline) < 3:
        return []
    length = math.sqrt(sum(float(c) ** 2 for c in raw))
    if length <= 0.0:
        return []
    n = tuple(float(c) / length for c in raw)
    centre = p["centre"]
    reach = max(tol, 1e-3) * 10.0
    picked, total = [], 0.0
    for number, face in enumerate(shape.Faces, start=1):
        if type(face.Surface).__name__ != "Plane":
            continue
        u0, u1, v0, v1 = face.ParameterRange
        fn = face.normalAt((u0 + u1) / 2.0, (v0 + v1) / 2.0)
        if abs(fn.x * n[0] + fn.y * n[1] + fn.z * n[2]) < 1.0 - 1e-6:
            continue
        c = face.CenterOfMass
        c = (c.x, c.y, c.z)
        if abs(sum((a - b) * k for a, b, k in zip(c, centre, n))) > reach:
            continue
        if not _in_outline(c, outline, n):
            continue
        picked.append(number)
        total += face.Area
    area = float(p["area_mm2"])
    if picked and 0.5 * area <= total <= area * (1.0 + tol) + 1e-6:
        return picked
    return []


def ports_for(accepted: list[dict], cavities, *, tol: float = 1e-3) -> list[dict]:
    """Where each accepted cap's id lands on the extracted fluid.

    A port is retained when some fluid face lies in the cap's plane, with the
    cap's centre inside it and the cap's area (within `tol` relative). When no
    one face does -- the footprint was split, e.g. by a wall standing on the
    opening -- the coplanar fluid faces inside the cap's outline are the port
    (`_split_port`, BUG-553); `fluid_faces` lists every face the port names.
    """
    ports = []
    for p in accepted:
        entry = {"id": p["id"], "object": p["object"], "centre": p["centre"],
                 "area_mm2": p["area_mm2"], "retained": False, "fluid_face": None,
                 "fluid_faces": []}
        for index, cavity in enumerate(cavities, start=1):
            shape = getattr(cavity, "shape", None)
            if shape is None:
                continue
            for number, face in enumerate(shape.Faces, start=1):
                if type(face.Surface).__name__ != "Plane":
                    continue
                if abs(face.Area - p["area_mm2"]) > tol * max(p["area_mm2"], 1.0) + 1e-6:
                    continue
                c = face.CenterOfMass
                if math.dist((c.x, c.y, c.z), p["centre"]) <= max(tol, 1e-3) * 10.0:
                    entry.update(retained=True, cavity=index, fluid_face=f"Face{number}",
                                 fluid_faces=[f"Face{number}"])
                    break
            if entry["retained"]:
                break
        if not entry["retained"]:
            for index, cavity in enumerate(cavities, start=1):
                shape = getattr(cavity, "shape", None)
                faces = _split_port(shape, p, tol) if shape is not None else []
                if faces:
                    entry.update(retained=True, cavity=index, fluid_face=f"Face{faces[0]}",
                                 fluid_faces=[f"Face{k}" for k in faces],
                                 port_area_mm2=round(sum(shape.Faces[k - 1].Area for k in faces), 9))
                    break
        ports.append(entry)
    return ports
