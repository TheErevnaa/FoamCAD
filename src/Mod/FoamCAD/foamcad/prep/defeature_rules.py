"""Feature matching for PREP.DEFEATURE.RULE (CF-3).

One matcher per rule type; each returns the 1-based face indices of the features it
finds, so the handler can plan (count them) before it removes anything.  Pure
geometry: nothing here mutates a shape.

Rule types and what they match
  rounds      constant-radius blend chains (cylinder/torus/sphere tangent to two supports)
  holes       full-turn concave cylinders
  chamfers    narrow planar faces bevelling an edge between two non-parallel planar faces
  steps       narrow planar walls between two parallel, same-facing planar terraces
  bosses      flat-topped raised islands whose walls are one full-turn cylinder
  protrusions raised islands (flat top over one base plane, any outline: ribs, pads, logos)
  emboss      recessed islands (engraved text and logos, shallow pockets), by depth
  aspect      long thin faces (length / width), only when thin against the model
  area        faces below an area

`sense` limits rounds and chamfers to convex (material removed to round an outside edge)
or concave (material added in an inside corner) features.  Anything the matchers cannot
classify is left out, never guessed.
"""
from __future__ import annotations

import math

SENSES = ("any", "convex", "concave")

# Rule keys in the order they are planned, applied and reported.
RULE_ORDER = (
    "holes", "bosses", "protrusions", "emboss", "rounds", "chamfers", "steps", "aspect", "area",
)

# A thin face for the aspect rule must also be thin against the model.
ASPECT_WIDTH_FRACTION = 0.01
_PLANE_TOL = 1e-6


def _name(face) -> str:
    return type(face.Surface).__name__


def _normal(face):
    """Outward unit normal of a planar face (None when it has none)."""
    try:
        u, v = face.Surface.parameter(face.CenterOfMass)
        n = face.normalAt(u, v)
        return n if n.Length > 1e-12 else None
    except Exception:  # noqa: BLE001 - no normal, no classification
        return None


def _adjacency(shape) -> dict[int, set[int]]:
    """Face index -> indices of the faces that share an edge with it."""
    import Part  # noqa: PLC0415

    faces = list(shape.Faces)
    index_of = {f.hashCode(): i for i, f in enumerate(faces, start=1)}
    adjacent: dict[int, set[int]] = {i: set() for i in range(1, len(faces) + 1)}
    for i, face in enumerate(faces, start=1):
        for edge in face.Edges:
            if getattr(edge, "Degenerated", False):
                continue
            for other in shape.ancestorsOfType(edge, Part.Face):
                j = index_of.get(other.hashCode())
                if j is not None and j != i:
                    adjacent[i].add(j)
    return adjacent


def _longest_edge(face) -> float:
    return max((e.Length for e in face.Edges if not getattr(e, "Degenerated", False)), default=0.0)


def _width(face) -> float:
    """Mean width of a face across its longest edge: area / longest edge."""
    long = _longest_edge(face)
    return face.Area / long if long > 1e-12 else 0.0


def _vertex_side(face, plane_face, plane_normal) -> tuple[float, float]:
    """(min, max) signed distance of `face`'s vertices from `plane_face`'s plane."""
    origin = plane_face.CenterOfMass
    ds = [(v.Point - origin).dot(plane_normal) for v in face.Vertexes] or [0.0]
    return min(ds), max(ds)


def _blend_convex(face) -> bool | None:
    """Whether a round bulges outward (an outside edge) -- None when it cannot be told."""
    try:
        s = face.Surface
        kind = _name(face)
        u0, u1, v0, v1 = face.ParameterRange
        u, v = (u0 + u1) / 2.0, (v0 + v1) / 2.0
        p = face.valueAt(u, v)
        n = face.normalAt(u, v)
        if kind == "Cylinder":
            rel = p - s.Center
            foot = s.Center + s.Axis * rel.dot(s.Axis)
        elif kind == "Sphere":
            foot = s.Center
        elif kind == "Toroid":
            rel = p - s.Center
            radial = rel - s.Axis * rel.dot(s.Axis)
            if radial.Length < 1e-12:
                return None
            radial.normalize()
            foot = s.Center + radial * s.MajorRadius
        else:
            return None
        return (p - foot).dot(n) > 0.0
    except Exception:  # noqa: BLE001
        return None


def _sense_ok(convex: bool | None, sense: str) -> bool:
    if sense == "any":
        return True
    if convex is None:
        return False
    return convex if sense == "convex" else not convex


# ------------------------------------------------------------------ the matchers


def match_holes(shape, max_diameter_mm, keep_through: bool = False, hole_type: str = "any") -> list[int]:
    from . import handlers  # noqa: PLC0415

    return handlers._cylindrical_holes(shape, max_diameter_mm, keep_through=keep_through,
                                       hole_type=hole_type)


def match_rounds(shape, max_radius_mm: float, sense: str = "any") -> tuple[list[int], list[dict]]:
    """Whole blend chains up to `max_radius_mm`; (faces, kept-chain reports)."""
    from . import handlers  # noqa: PLC0415

    faces: list[int] = []
    kept: list[dict] = []
    for chain in handlers._blend_chains(shape):
        radii = [handlers._blend_radius(shape.Faces[i - 1]) for i in chain]
        if not all(r is not None and r <= max_radius_mm + 1e-9 for r in radii):
            if any(r is not None and r <= max_radius_mm + 1e-9 for r in radii):
                kept.append({"chain": chain, "radii_mm": radii, "reason": "chain has a larger member"})
            continue
        senses = {_blend_convex(shape.Faces[i - 1]) for i in chain}
        if sense != "any" and not all(_sense_ok(s, sense) for s in senses):
            continue
        faces.extend(chain)
    return faces, kept


def match_chamfers(shape, adjacent, max_width_mm: float, sense: str = "any") -> list[int]:
    """Planar bevels no wider than `max_width_mm` between two non-parallel planar faces.

    A chamfer's normal lies between its two long-side neighbours' normals (all three are
    coplanar and the chamfer is a positive blend of the two), which excludes a plate edge,
    a step wall and an ordinary end face.
    """
    found = []
    faces = list(shape.Faces)
    for i, face in enumerate(faces, start=1):
        if _name(face) != "Plane" or _width(face) > max_width_mm + 1e-9 or _width(face) <= 1e-12:
            continue
        bevel = _bevel(face, [faces[j - 1] for j in adjacent[i]])
        if bevel is not None and _sense_ok(bevel[0], sense):
            found.append(i)
    return found


def _bevel(face, neighbours):
    """(sense, support, support) when planar *face* bevels an edge between two of its *neighbours* (sense True
    cuts an outside edge, False fills an inside corner), else None: `match_chamfers`' test for one face."""
    n = _normal(face)
    if n is None:
        return None
    planar = [(f, _normal(f)) for f in neighbours if _name(f) == "Plane"]
    planar = [(f, nf) for f, nf in planar if nf is not None]
    for a in range(len(planar)):
        for b in range(a + 1, len(planar)):
            (fa, n1), (fb, n2) = planar[a], planar[b]
            cross = n1.cross(n2)
            if cross.Length < 1e-3:
                continue  # parallel neighbours: a step or a plate edge, not a bevel
            if abs(n.dot(cross)) > 1e-3 * cross.Length:
                continue  # not coplanar normals
            # solve n = x n1 + y n2 (least squares in the plane of n1, n2)
            a11, a12, a22 = n1.dot(n1), n1.dot(n2), n2.dot(n2)
            b1, b2 = n.dot(n1), n.dot(n2)
            det = a11 * a22 - a12 * a12
            if abs(det) < 1e-9:
                continue
            x, y = (b1 * a22 - b2 * a12) / det, (a11 * b2 - a12 * b1) / det
            if x <= 1e-3 or y <= 1e-3:
                continue
            lo1, hi1 = _vertex_side(fa, face, n)
            lo2, hi2 = _vertex_side(fb, face, n)
            if hi1 <= 1e-6 and hi2 <= 1e-6:
                return True, fa, fb  # neighbours sit behind the bevel: it cuts an outside edge
            if lo1 >= -1e-6 and lo2 >= -1e-6:
                return False, fa, fb  # neighbours stand in front: it fills an inside corner
    return None


def _bevel_width(face) -> float | None:
    """A planar chamfer face's width: the distance between its two longest edges when both are parallel lines."""
    lines = sorted((e for e in face.Edges if type(e.Curve).__name__ == "Line" and e.Length > 1e-9),
                   key=lambda e: e.Length, reverse=True)
    if len(lines) < 2:
        return None
    first, second = lines[0], lines[1]
    d1 = first.Vertexes[-1].Point - first.Vertexes[0].Point
    d2 = second.Vertexes[-1].Point - second.Vertexes[0].Point
    if d1.cross(d2).Length > 1e-6 * d1.Length * d2.Length:
        return None
    d1.normalize()
    rel = second.Vertexes[0].Point - first.Vertexes[0].Point
    return (rel - d1 * rel.dot(d1)).Length


def chamfer_chain(shape, seed: int) -> list[int]:
    """BUG-4275: the chamfer chain through Face`seed`: planar bevels of the same width and sense joined end to end
    (as a fillet's tangent chain, for chamfers, which meet at an angle). [seed] when the seed is no chamfer."""
    import Part  # noqa: PLC0415

    faces = list(shape.Faces)
    index_of = {f.hashCode(): i for i, f in enumerate(faces, start=1)}

    def neighbours(i):
        found = set()
        for edge in faces[i - 1].Edges:
            if getattr(edge, "Degenerated", False):
                continue
            for other in shape.ancestorsOfType(edge, Part.Face):
                j = index_of.get(other.hashCode())
                if j is not None and j != i:
                    found.add(j)
        return found

    def kind(i):
        face = faces[i - 1]
        if _name(face) != "Plane":
            return None
        width = _bevel_width(face)
        if width is None or width <= 1e-9:
            return None
        bevel = _bevel(face, [faces[j - 1] for j in neighbours(i)])
        if bevel is None or min(_width(bevel[1]), _width(bevel[2])) <= width:
            return None  # a wall between a chamfer and the floor is no chamfer: a chamfer is the narrow face
        return bevel[0], width

    first = kind(seed)
    if first is None:
        return [seed]
    chain, frontier = {seed}, [seed]
    while frontier:
        for j in neighbours(frontier.pop()):
            if j in chain:
                continue
            other = kind(j)
            if other is not None and other[0] == first[0] and abs(other[1] - first[1]) <= 1e-4 * max(1.0, first[1]):
                chain.add(j)
                frontier.append(j)
    return sorted(chain)


def match_steps(shape, adjacent, max_height_mm: float) -> list[int]:
    """Planar walls no taller than `max_height_mm` between two parallel same-facing terraces."""
    found = []
    faces = list(shape.Faces)
    for i, face in enumerate(faces, start=1):
        if _name(face) != "Plane" or not 1e-12 < _width(face) <= max_height_mm + 1e-9:
            continue
        n = _normal(face)
        if n is None:
            continue
        terraces = []
        for j in adjacent[i]:
            other = faces[j - 1]
            nj = _normal(other) if _name(other) == "Plane" else None
            if nj is not None and abs(nj.dot(n)) < 1e-6:
                terraces.append((j, nj))
        for a in range(len(terraces)):
            for b in range(a + 1, len(terraces)):
                if terraces[a][1].dot(terraces[b][1]) > 1.0 - 1e-6:
                    found.append(i)
                    break
            else:
                continue
            break
    return found


def _islands(shape, adjacent) -> list[dict]:
    """Flat-topped islands: a planar top, a ring of walls, one planar base they all reach.

    `sense` is "raised" when the top stands above the base along the base's outward normal
    (a boss, pad, rib, logo) and "recessed" when it lies below (a pocket floor, engraving).
    """
    faces = list(shape.Faces)
    out = []
    for t, top in enumerate(faces, start=1):
        if _name(top) != "Plane":
            continue
        nt = _normal(top)
        if nt is None:
            continue
        walls = set(adjacent[t])
        if len(walls) < 1:
            continue
        ok = True
        for w in walls:
            wall = faces[w - 1]
            kind = _name(wall)
            if kind == "Plane":
                nw = _normal(wall)
                ok = nw is not None and abs(nw.dot(nt)) < 1e-6
            elif kind == "Cylinder":
                ok = abs(abs(wall.Surface.Axis.dot(nt)) - 1.0) < 1e-6
            else:
                ok = False
            if not ok:
                break
        if not ok:
            continue
        bases = None
        for w in walls:
            others = adjacent[w] - {t} - walls
            bases = others if bases is None else bases & others
            if not bases:
                break
        if not bases or len(bases) != 1:
            continue
        b = next(iter(bases))
        base = faces[b - 1]
        nb = _normal(base) if _name(base) == "Plane" else None
        if nb is None or abs(abs(nb.dot(nt)) - 1.0) > 1e-6:
            continue
        rise = (top.CenterOfMass - base.CenterOfMass).dot(nb)
        height = abs(rise)
        if height < 1e-9:
            continue
        cyl = [faces[w - 1] for w in walls if _name(faces[w - 1]) == "Cylinder"]
        boss_diameter = None
        if len(cyl) == len(walls):
            radii = {round(c.Surface.Radius, 6) for c in cyl}
            centres = {tuple(round(x, 5) for x in (c.Surface.Center - c.Surface.Axis * c.Surface.Center.dot(c.Surface.Axis)))
                       for c in cyl}
            if len(radii) == 1 and len(centres) == 1:
                boss_diameter = 2.0 * cyl[0].Surface.Radius
        out.append({
            "faces": sorted({t} | walls), "top": t, "base": b, "height_mm": height,
            "sense": "raised" if rise > 0 else "recessed", "boss_diameter_mm": boss_diameter,
            "convex": rise > 0,
        })
    return out


def match_islands(islands, kind: str, limit_mm: float) -> list[list[int]]:
    """Face groups of one island kind: bosses (by diameter), protrusions / emboss (by height)."""
    groups = []
    for isl in islands:
        if kind == "bosses":
            ok = (isl["sense"] == "raised" and isl["boss_diameter_mm"] is not None
                  and isl["boss_diameter_mm"] <= limit_mm + 1e-9)
        elif kind == "protrusions":
            ok = isl["sense"] == "raised" and isl["height_mm"] <= limit_mm + 1e-9
        else:  # emboss
            ok = isl["sense"] == "recessed" and isl["height_mm"] <= limit_mm + 1e-9
        if ok:
            groups.append(isl["faces"])
    return groups


def match_aspect(shape, min_ratio: float) -> list[int]:
    """Long thin faces: length / width >= min_ratio and thin against the model."""
    try:
        diagonal = float(shape.BoundBox.DiagonalLength)
    except Exception:  # noqa: BLE001
        diagonal = 0.0
    found = []
    for i, face in enumerate(shape.Faces, start=1):
        long = _longest_edge(face)
        width = _width(face)
        if long <= 1e-12 or width <= 1e-12:
            continue
        if long / width >= min_ratio and width <= ASPECT_WIDTH_FRACTION * diagonal:
            found.append(i)
    return found


def match_area(shape, limit_mm2: float) -> list[int]:
    return [i for i, f in enumerate(shape.Faces, start=1) if f.Area < limit_mm2]


# ------------------------------------------------------------------ the planner


def plan(shape, rules: dict) -> list[dict]:
    """The match list for `rules` -- one row per rule that was asked for, in RULE_ORDER.

    `rules` keys: hole_mm, keep_through, boss_mm, protrusion_mm, emboss_mm, round_mm,
    chamfer_mm, step_mm, aspect, area_mm2, sense.  Row: rule, matched (features), faces,
    groups (face lists to remove together), threshold, plus kept-chain notes for rounds.
    """
    sense = rules.get("sense") or "any"
    if sense not in SENSES:
        raise ValueError(f"feature sense must be one of {SENSES}, not {sense!r}")
    rows: list[dict] = []
    adjacent = None
    islands = None

    def need_adjacent():
        nonlocal adjacent
        if adjacent is None:
            adjacent = _adjacency(shape)
        return adjacent

    def need_islands():
        nonlocal islands
        if islands is None:
            islands = _islands(shape, need_adjacent())
        return islands

    def row(rule, groups, **extra):
        faces = sorted({f for g in groups for f in g})
        rows.append({"rule": rule, "matched": len(groups), "faces": faces, "groups": groups, **extra})

    for key in RULE_ORDER:
        if key == "holes" and rules.get("hole_mm") is not None:
            found = match_holes(shape, rules["hole_mm"], bool(rules.get("keep_through")),
                                str(rules.get("hole_type") or "any"))
            row("hole_diameter_below_threshold", [[i] for i in found], threshold_mm=rules["hole_mm"])
        elif key == "bosses" and rules.get("boss_mm") is not None:
            row("boss_diameter_below_threshold", match_islands(need_islands(), "bosses", rules["boss_mm"]),
                threshold_mm=rules["boss_mm"])
        elif key == "protrusions" and rules.get("protrusion_mm") is not None:
            row("protrusion_height_below_threshold",
                match_islands(need_islands(), "protrusions", rules["protrusion_mm"]),
                threshold_mm=rules["protrusion_mm"])
        elif key == "emboss" and rules.get("emboss_mm") is not None:
            row("emboss_depth_below_threshold",
                match_islands(need_islands(), "emboss", rules["emboss_mm"]),
                threshold_mm=rules["emboss_mm"])
        elif key == "rounds" and rules.get("round_mm") is not None:
            faces, kept = match_rounds(shape, rules["round_mm"], sense)
            from . import handlers  # noqa: PLC0415

            groups = [c for c in handlers._blend_chains(shape) if set(c) <= set(faces)]
            row("round_radius_below_threshold", groups, threshold_mm=rules["round_mm"],
                sense=sense, kept_chains=kept)
        elif key == "chamfers" and rules.get("chamfer_mm") is not None:
            found = match_chamfers(shape, need_adjacent(), rules["chamfer_mm"], sense)
            row("chamfer_width_below_threshold", [[i] for i in found],
                threshold_mm=rules["chamfer_mm"], sense=sense)
        elif key == "steps" and rules.get("step_mm") is not None:
            found = match_steps(shape, need_adjacent(), rules["step_mm"])
            row("step_height_below_threshold", [[i] for i in found], threshold_mm=rules["step_mm"])
        elif key == "aspect" and rules.get("aspect") is not None:
            found = match_aspect(shape, float(rules["aspect"]))
            row("face_aspect_above_threshold", [[i] for i in found], threshold=float(rules["aspect"]))
        elif key == "area" and rules.get("area_mm2") is not None:
            found = match_area(shape, rules["area_mm2"])
            row("face_area_below_threshold", [[i] for i in found], threshold_mm2=rules["area_mm2"])
    return rows
