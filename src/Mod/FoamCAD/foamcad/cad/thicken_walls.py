# SPDX-License-Identifier: LGPL-2.1-or-later
"""CAD.SURFACE.THICKEN walls=direction (T4, Plan/artifacts/thicken-w2-20261013/t4-walls/DESIGN.md).

A free boundary edge that lies in a plane perpendicular to `direction` gets a FLUSH planar wall in
that plane: the skins are carried past the edge (surface extension) and cut by the plane. Every
other free edge keeps today's normal-ruled wall. See DESIGN.md.
"""
from __future__ import annotations

import math

from ..facade.params import input_error
from .thicken_robust import check_skin

MIN_ANGLE_DEG = 15.0  # smallest angle between the surface and the cutting plane
FLAT_MM = 1e-6        # an edge whose normal wall already lies in the plane within this needs no cut
MARGIN = 1.25         # extension length = MARGIN * needed + tolerance
GROW = 1.6            # a skin that is still short of the plane after an extension: extend this much further
TRIES = 6             # ... at most this many times (a total of GROW**(TRIES-1) = 10x the first estimate)
ANALYTIC = ("Part::GeomPlane", "Part::GeomCylinder", "Part::GeomCone", "Part::GeomSphere", "Part::GeomToroid")
FREEFORM = ("Part::GeomBSplineSurface", "Part::GeomBezierSurface")  # continued by their own patch (whole bounds)


def _su():
    from . import surface_utils as su  # noqa: PLC0415 - surface_utils imports this module lazily
    return su


def _free_edges(su, faces):
    """[(face index, edge)] boundary edges: owned by one face, once (not a seam, not a pole)."""
    out = []
    for items in su._edge_owners(faces).values():
        if len({i for i, _ in items}) != 1:
            continue
        i, e = items[0]
        if sum(1 for w in faces[i].Wires for oe in w.OrderedEdges if oe.isSame(e)) == 1:
            out.append((i, e))
    return out


def _edge_points(e, n=9):
    return [e.valueAt(e.FirstParameter + (e.LastParameter - e.FirstParameter) * k / (n - 1)) for k in range(n)]


def _describe_free(faces, free, limit=6):
    """'selected face 1 edge 3 (Line (0, 0, 0) to (100, 0, 0)); ...' for the boundary edges `free` [(face index, edge)]."""
    def pt(p):
        return "(" + ", ".join(f"{x:.4g}" for x in (p.x, p.y, p.z)) + ")"
    out = []
    for i, e in free[:limit]:
        index = next((k for k, x in enumerate(faces[i].Edges) if x.isSame(e)), None)
        kind = e.Curve.__class__.__name__.replace("Geom", "")
        out.append(f"selected face {i + 1} edge {'?' if index is None else index + 1} "
                   f"({kind} {pt(e.valueAt(e.FirstParameter))} to {pt(e.valueAt(e.LastParameter))})")
    more = f"; and {len(free) - limit} more" if len(free) > limit else ""
    return "; ".join(out) + more if out else "none (the selection has no free boundary edge)"


def plan_cuts(su, faces, direction, offsets, tolerance, per_face=None):
    """Plan the flush walls: [{face, edge, plane, side, extend_mm, label}] and the refusals.

    `faces` are oriented (unify_orientation done). `per_face` is each face's own (hi, lo) skin pair (face_offsets);
    the carry and the rise of a face's edge are those of its own skins. Raises SurfaceUtilityError with the reason.
    """
    FoamApp, _ = su._foamcad()
    d = FoamApp.Vector(*direction)
    if d.Length < 1e-12 or not all(math.isfinite(x) for x in direction):
        raise su.SurfaceUtilityError("wall_direction must be a non-zero vector")
    d.normalize()
    free = _free_edges(su, faces)
    cuts, grazing = [], []
    for i, e in free:
        smax = max(abs(o) for o in (per_face[i] if per_face else offsets))
        pts = _edge_points(e)
        heights = [d.dot(p) for p in pts]
        c = sum(heights) / len(heights)
        if max(abs(h - c) for h in heights) > tolerance:
            continue  # not in a plane perpendicular to d: keeps its normal wall
        need, worst_in = 0.0, 1.0
        for p in pts:
            n = su._normal(faces[i], p)
            t = su._into(faces[i], e, p)
            in_plane = abs(t.dot(d))  # sine of the angle between the surface and the cutting plane
            worst_in = min(worst_in, in_plane)
            need = max(need, smax * abs(n.dot(d)) / max(in_plane, 1e-12))
        if worst_in < math.sin(math.radians(MIN_ANGLE_DEG)):
            grazing.append((i, math.degrees(math.asin(worst_in))))
            continue
        # Which side of the plane the face lies on (the kept side).
        side = 0.0
        for q in su._samples(faces[i], 5):
            h = d.dot(q) - c
            if abs(h) > tolerance:
                side += math.copysign(1.0, h)
        if side == 0.0:
            raise su.SurfaceUtilityError("a boundary edge lies in the plane through the face's samples; "
                                         "cannot tell which side to keep")
        sigma = math.copysign(1.0, side)
        if any(sigma * (d.dot(q) - c) < -tolerance for q in su._samples(faces[i], 5)):
            raise su.SurfaceUtilityError("the face crosses its own boundary plane (the free edge curves "
                                         "back across it); use walls=normal or split the face")
        rise = smax * max(abs(su._normal(faces[i], p).dot(d)) for p in pts)  # height the skins stand off the plane
        cuts.append({"face": i, "edge": e, "c": c, "sigma": sigma, "needs_cut": rise > FLAT_MM,
                     "extend_mm": need, "rise_mm": rise})
    if grazing and not cuts:
        i, ang = min(grazing, key=lambda x: x[1])
        raise su.SurfaceUtilityError(
            f"wall_direction is too close to the surface normal: face {i + 1} meets the cutting plane "
            f"at {ang:.1f} deg (minimum {MIN_ANGLE_DEG:g} deg), so the skin would have to be carried "
            f"{1 / max(math.sin(math.radians(ang)), 1e-3):.0f}x the thickness past the edge; choose a direction "
            f"that lies closer to the surface, or use walls=normal")
    if not cuts:
        raise input_error(su.SurfaceUtilityError(
            f"walls=direction: no free boundary edge lies in a plane perpendicular to wall_direction "
            f"({d.x:.4g}, {d.y:.4g}, {d.z:.4g}) within {tolerance:g} mm, so no wall would be flush and the "
            f"result would be the same as walls=normal. Free edges: {_describe_free(faces, free)}. Pick the normal "
            f"of the plane the boundary lies in (for a half model, the symmetry plane's normal), or use "
            f"walls=normal"))
    if grazing:
        i, ang = min(grazing, key=lambda x: x[1])
        raise su.SurfaceUtilityError(
            f"wall_direction meets a boundary edge of face {i + 1} at {ang:.1f} deg to the surface "
            f"(minimum {MIN_ANGLE_DEG:g} deg); choose a direction that lies closer to the surface")
    return cuts, d


def _half_space(Part, d, c, sigma, size):
    """Solid of everything on the sigma side of the plane d.x = c, within `size`."""
    base = d * c
    return Part.makeCylinder(size, size, base, d * sigma)


def _forward_kept(su, result, faces, source, skins, cuts, d, per_face=None):
    """su._forward_error, except that an offset point the wall cut removed is not expected on the result.

    Face i's skin is cut away beyond its own wall planes (the extension past the old edge exists only to
    be cut), so a sample q = p + s*n of face i with sigma*(d.q - c) < 0 for one of its planes is skipped.
    """
    _, Part = su._foamcad()
    boundary = Part.Compound(result.Faces)
    worst = 0.0
    for i, f in enumerate(faces):
        planes = [(c["c"], c["sigma"]) for c in cuts if c["needs_cut"] and c["face"] == i]
        for p in su._samples(f, 3):
            n = su._normal(f, p)
            for s in (per_face[i] if per_face else skins):
                q = p + n * s
                if any(sg * (d.dot(q) - c) < 0 for c, sg in planes):
                    continue
                if source.distToShape(Part.Vertex(q))[0] < abs(s) * (1 - 1e-9) - 1e-9:
                    continue
                worst = max(worst, boundary.distToShape(Part.Vertex(q))[0])
    return worst


def _resew(su, faces):
    """`faces` with shared edges restored after extension rebuilt some of them; orientation preserved."""
    _, Part = su._foamcad()
    first = faces[0]
    p = su._samples(first, 3)[0]
    n0 = su._normal(first, p)
    comp = Part.Compound(faces)
    comp.sewShape(1e-6)
    out = list(comp.Faces)
    if len(out) != len(faces):
        raise su.SurfaceUtilityError("the extended faces could not be sewn back together")
    out, _ = su.unify_orientation(out)
    # sewing may flip the whole set: keep the first face's normal where it was
    q = min(su._samples(out[0], 3), key=lambda x: (x - p).Length)
    if su._normal(out[0], q).dot(n0) < 0:
        out = [f.reversed() for f in out]
    return out


def _in_order(su, sewn, faces):
    """`sewn` (the extended faces after _resew) in the order of `faces`: each takes the face a point of it lies on."""
    _, Part = su._foamcad()
    out, used = [], set()
    for f in faces:
        p = su._samples(f, 3)[0]
        best = min((j for j in range(len(sewn)) if j not in used),
                   key=lambda j: sewn[j].distToShape(Part.Vertex(p))[0])
        if sewn[best].distToShape(Part.Vertex(p))[0] > 1e-5:
            raise su.SurfaceUtilityError("the extended faces could not be matched back to their offsets")
        used.add(best)
        out.append(sewn[best])
    return out


def _reaches(su, face, d, c, sigma, skins, tolerance):
    """True when, along the end of `face` that lies furthest beyond the plane (d.x = c, kept side sigma), the face
    and every skin point p + s n already lie beyond it: the cut then trims all of them and leaves no skin end."""
    ends = []
    for e in face.OuterWire.Edges:
        if e.Degenerated:
            continue
        pts = _edge_points(e, 7)
        ends.append((sum(sigma * (d.dot(p) - c) for p in pts) / len(pts), pts))
    if not ends:
        return False
    for p in min(ends, key=lambda x: x[0])[1]:
        n = su._normal(face, p)
        if any(sigma * (d.dot(p + n * s) - c) > -tolerance for s in skins):
            return False
    return True


def _plane_of(points, tolerance=1e-6):
    """(point, unit normal) of the plane all `points` lie in, or None (collinear, or not coplanar)."""
    best, o = None, points[0]
    for a in points[1:]:
        for b in points[2:]:
            n = (a - o).cross(b - o)
            if best is None or n.Length > best.Length:
                best = n
    if best is None or best.Length < 1e-9:
        return None
    best.normalize()
    if any(abs(best.dot(p - o)) > tolerance * max(1.0, (p - o).Length) for p in points):
        return None
    return o, best


def _other_planes(su, face, d, c, tolerance):
    """[(point, normal, side)]: the planes the face's other planar outer edges lie in (side = where the face is).

    Edges in the wall plane (d.x = c) are the ones being carried past; an edge that is not planar, or is a
    straight line (it lies in many planes), gives no plane and is left to the area check of `_extend_trimmed`.
    """
    out = []
    for e in face.OuterWire.Edges:
        if e.Degenerated:
            continue
        pts = _edge_points(e, 9)
        if all(abs(d.dot(p) - c) <= tolerance for p in pts):
            continue
        plane = _plane_of(pts)
        if plane is None:
            continue
        o, n = plane
        heights = [n.dot(q - o) for q in su._samples(face, 7)]
        if all(h >= -tolerance for h in heights) and any(h > tolerance for h in heights):
            out.append((o, n, 1.0))
        elif all(h <= tolerance for h in heights) and any(h < -tolerance for h in heights):
            out.append((o, n, -1.0))  # an edge with the face on both sides (a seam) bounds nothing
    return out


def _extend_trimmed(su, face, d, c, sigma, depth):
    """`face` continued on its own surface until it reaches `depth` mm beyond the plane (d.x = c).

    For a face the plane itself trimmed (a sphere cut at y = 0, a B-spline patch cut by a plane): there is no iso
    edge to extend, but the face is the part of its surface on the kept side, so the part on the kept side of the
    plane moved `depth` outwards is the extension. The face's other planar boundary edges (a second trimming plane)
    bound the extension too. Refuses a face that is not exactly that part of its surface.
    """
    FoamApp, Part = su._foamcad()
    surf = face.Surface
    if surf.TypeId not in ANALYTIC + FREEFORM:
        raise su.SurfaceUtilityError(f"a trimmed {surf.TypeId.replace('Part::Geom', '')} face cannot be "
                                     f"continued past its trimming curve")
    bb = face.BoundBox
    reach = 1.0 + depth * 40  # parameter length added on a non-periodic length-like direction
    rng, params = [], list(face.ParameterRange)
    bounds = surf.bounds()
    for axis in (0, 1):
        lo, hi = params[2 * axis], params[2 * axis + 1]
        blo, bhi = bounds[2 * axis], bounds[2 * axis + 1]
        is_periodic = surf.isUPeriodic() if axis == 0 else surf.isVPeriodic()
        periodic = (surf.UPeriod() if axis == 0 else surf.VPeriod()) if is_periodic else 0.0
        if surf.TypeId in FREEFORM:
            rng += [blo, bhi]
        elif surf.TypeId == "Part::GeomSphere" and axis == 1:
            rng += [blo, bhi]
        elif periodic:
            # a partial face: the seam goes opposite it, so the extension cannot straddle it
            mid = (lo + hi) / 2
            rng += [mid - periodic / 2, mid + periodic / 2] if hi - lo < periodic * (1 - 1e-9) else [lo, hi]
        else:
            rng += [max(blo, lo - reach), min(bhi, hi + reach)]
    full = surf.toShape(*rng)
    centre = bb.Center
    size = 4 * (bb.DiagonalLength + depth + centre.Length + abs(c)) + 1.0
    region = _half_space(Part, d, c - sigma * depth, sigma, size)
    for o, n, side in _other_planes(su, face, d, c, 1e-5):
        region = region.common(_half_space(Part, n, n.dot(o), side, size))
    ext = full.common(region)
    if len(ext.Faces) != 1 or not ext.isValid():
        raise su.SurfaceUtilityError("the face is not a single piece of its surface on one side of the plane")
    ext = ext.Faces[0]
    kept = ext.common(_half_space(Part, d, c, sigma, size))
    if abs(kept.Area - face.Area) > 1e-6 * max(face.Area, 1.0):
        raise su.SurfaceUtilityError("the face is not the whole of its surface on one side of the plane")
    q = su._samples(face, 3)[0]
    if su._normal(ext, q).dot(su._normal(face, q)) < 0:
        ext = ext.reversed()
    return ext


def _carry(su, face, owner, cut, d, skins, tolerance):
    """(face continued past `owner` until the skins reach beyond the wall plane, mm carried).

    The first guess is the flat-surface estimate; a curved face (an inward skin on a sphere) needs more, so the
    carry grows until `_reaches` holds. An iso edge extends the surface itself (`su.extend`); an edge the plane
    trimmed continues on its analytic surface (`_extend_trimmed`).
    """
    skins = tuple(sorted({0.0, *skins}))
    length = cut["extend_mm"] * MARGIN + tolerance
    why = ""
    for _ in range(TRIES):
        ext = None
        try:
            ext, _ = su.extend(face, owner, length)
            # extend() rebuilds the face from its surface and drops a Reversed orientation: restore the side
            q = su._samples(face, 3)[0]
            if su._normal(ext, q).dot(su._normal(face, q)) < 0:
                ext = ext.reversed()
        except su.SurfaceUtilityError as exc:
            why = str(exc)
            try:
                ext = _extend_trimmed(su, face, d, cut["c"], cut["sigma"], MARGIN * cut["rise_mm"] * (length / (
                    cut["extend_mm"] * MARGIN + tolerance)) + tolerance)
            except su.SurfaceUtilityError as exc2:
                raise su.SurfaceUtilityError(
                    f"walls=direction needs the skin carried {length:.4g} mm past a boundary edge, and the "
                    f"face cannot extend ({why}; as a trimmed face: {exc2}); extend it first "
                    f"(CAD.SURFACE.EXTEND) or use walls=normal") from None
        if _reaches(su, ext, d, cut["c"], cut["sigma"], skins, tolerance):
            return ext, length
        length *= GROW
    raise su.SurfaceUtilityError(f"walls=direction: the skin is still short of the wall plane after carrying it "
                                 f"{length / GROW:.4g} mm past the boundary edge; extend it first "
                                 f"(CAD.SURFACE.EXTEND) or use walls=normal")


def thicken_direction(faces, offset1, offset2, tolerance, direction, reverse=False, face_offsets=None):
    """(solid, report): thicken with flush walls at the free edges lying in planes perpendicular to direction.

    `face_offsets` is one (offset1, offset2) per face (relative to the common normal, as in su.thicken): each face is
    carried, trimmed and verified at its own skins."""
    su = _su()
    FoamApp, Part = su._foamcad()
    from .thicken_faces import _boundary_error, _skin_error, varies  # noqa: PLC0415
    faces = su._copies(faces)
    su.check_faces(faces)
    faces, flipped = su.unify_orientation(faces)
    if reverse:
        faces = [f.reversed() for f in faces]
    hi, lo = su.skin_positions(offset1, offset2)
    if face_offsets is not None and not varies(face_offsets, offset1, offset2):
        face_offsets = None
    per = [su.skin_positions(a, b) for a, b in face_offsets] if face_offsets is not None else None
    try:
        cuts, d = plan_cuts(su, faces, direction, (hi, lo), tolerance, per)
    except su.SurfaceUtilityError as exc:  # the direction does not suit the surface: the caller's choice (NEW-W2-10)
        if not getattr(exc, "error_code", ""):
            input_error(exc)
        raise
    working = list(faces)
    extended, carried = 0.0, {}
    for cut in cuts:
        if not cut["needs_cut"]:
            continue
        i = cut["face"]
        # Locate the edge on the (possibly already extended) face: it still contains the original midpoint.
        mid = cut["edge"].valueAt((cut["edge"].FirstParameter + cut["edge"].LastParameter) / 2)
        owner = min(working[i].OuterWire.Edges, key=lambda x: x.distToShape(Part.Vertex(mid))[0])
        if owner.distToShape(Part.Vertex(mid))[0] > 1e-6:
            if i in carried and any(abs(cut["c"] - c) <= tolerance and cut["sigma"] == sg for c, sg in carried[i])                     and _reaches(su, working[i], d, cut["c"], cut["sigma"], tuple(sorted({0.0, *(per[i] if per else (hi, lo))})), tolerance):
                continue  # a trimmed face carries all its edges in this plane at once: this one is already past it
            raise su.SurfaceUtilityError("a boundary edge bounds a hole; only outer boundary edges extend")
        working[i], length = _carry(su, working[i], owner, cut, d, per[i] if per else (hi, lo), tolerance)
        carried.setdefault(i, []).append((cut["c"], cut["sigma"]))
        extended = max(extended, length)
    if any(c["needs_cut"] for c in cuts) and len(working) > 1:
        working = _resew(su, working)
        if per:
            working = _in_order(su, working, faces)
    try:
        solid, report = su._thicken(working, offset1, offset2, tolerance, False, face_offsets=face_offsets)
    except su.SurfaceUtilityError as exc:
        poles = [i + 1 for i, f in enumerate(faces) if any(e.Degenerated for e in f.Edges)]
        if not poles:
            raise
        raise su.SurfaceUtilityError(
            f"{exc} (selected face {', '.join(map(str, poles))} has a degenerate edge, a pole, where the "
            f"surface cannot be offset; trim the pole away so the face ends on a boundary curve, or split "
            f"the face)") from None
    result = solid
    for cut in cuts:
        if not cut["needs_cut"]:
            continue
        # Only face i's own slab may be trimmed at its plane: another face's material can lie beyond it.
        o1, o2 = face_offsets[cut["face"]] if per else (offset1, offset2)
        own, _ = su._thicken([working[cut["face"]]], o1, o2, tolerance, False)
        bb = own.BoundBox
        pad = 1e-3
        box = Part.makeBox(bb.XLength + 2 * pad, bb.YLength + 2 * pad, bb.ZLength + 2 * pad,
                           FoamApp.Vector(bb.XMin - pad, bb.YMin - pad, bb.ZMin - pad))
        # the cutter is a disc round the foot of the origin's perpendicular to the plane: it must reach the slab
        outside = _half_space(Part, d, cut["c"], -cut["sigma"],
                              4 * (bb.DiagonalLength + bb.Center.Length + abs(cut["c"])) + 1.0)
        trimmed = result.cut(box.common(outside)).removeSplitter()
        if trimmed.isNull() or not trimmed.isValid() or len(trimmed.Solids) != 1:
            raise su.SurfaceUtilityError(f"cutting the walls at the boundary plane left "
                                         f"{len(trimmed.Solids)} solids (valid: {trimmed.isValid()})")
        result = trimmed.Solids[0]
    # Verification as `thicken` verifies a band, with two differences: the skins are measured from the
    # EXTENDED faces (a skin corner beyond the old edge is still exactly an offset from the extension), and
    # the flush walls are left out of the skin test (they are checked against their plane below).
    err, far = report.get("far_skin_error_mm", 0.0), report.get("far_faces", 0)
    if any(c["needs_cut"] for c in cuts):
        source = Part.Compound(working)
        skins = [x for x in (hi, lo) if x != 0]
        planes = [(c["c"], c["needs_cut"]) for c in cuts]
        rest = [f for f in result.Faces
                if not (f.Surface.TypeId == "Part::GeomPlane" and any(
                    on and all(abs(d.dot(v.Point) - c) <= 10 * tolerance for v in f.Vertexes) for c, on in planes))]
        if per:
            own_skins = [[x for x in pair if x != 0] for pair in per]
            floor = min(abs(x) for pair in own_skins for x in pair)
            far, err_back = _skin_error(Part.Compound(rest), working, face_offsets, source, floor, tolerance)
            err = max(err_back, _forward_kept(su, result, working, source, skins, cuts, d, own_skins))
        else:
            far, err_back = check_skin(Part.Compound(rest), source, skins, tolerance)
            err = max(err_back, _forward_kept(su, result, working, source, skins, cuts, d))
        if err > tolerance:
            raise su.SurfaceUtilityError(f"the far skin is {err:.4g} mm off the offset after the wall cut")
    flush = 0.0
    for cut in cuts:
        dev = 0.0
        for f in result.Faces:
            pts = su._samples(f, 4) or [v.Point for v in f.Vertexes]
            if pts and all(abs(d.dot(p) - cut["c"]) <= 10 * tolerance for p in pts):
                dev = max(dev, max(abs(d.dot(p) - cut["c"]) for p in pts + [v.Point for v in f.Vertexes]))
                cut["wall_found"] = True
        cut.setdefault("wall_found", False)
        flush = max(flush, dev)
        if cut["needs_cut"] and not cut["wall_found"]:
            raise su.SurfaceUtilityError("no wall face lies in the boundary plane after the cut")
    if flush > tolerance:
        raise su.SurfaceUtilityError(f"the wall is {flush:.4g} mm off the boundary plane")
    solid = result
    report.update({"walls": "direction", "wall_direction": [d.x, d.y, d.z],
                   "flush_planes": [round(c["c"], 9) for c in cuts], "flush_edges": len(cuts),
                   "flush_cuts": sum(1 for c in cuts if c["needs_cut"]),
                   "wall_flush_error_mm": flush, "extended_mm": extended,
                   "reverse": reverse, "flipped_faces": flipped, "far_skin_error_mm": err, "far_faces": far,
                   "volume_mm3": solid.Volume,
                   "sides": "flush planar walls at the edges in planes perpendicular to wall_direction; "
                            "other free edges ruled along the surface normals"})
    return solid, report
