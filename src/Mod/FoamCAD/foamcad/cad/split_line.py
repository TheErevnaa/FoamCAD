# SPDX-License-Identifier: LGPL-2.1-or-later
"""Split Line / Parting Line (``CAD.SPLIT_LINE``): imprint curves on the faces of a solid so they split.

The volume never changes; only faces are divided, so a later Draft, Fillet or a mould/CFD patch can be put on
either side. Three ways to get the curves:

* ``project``: a sketch or curve (``tool``) projected along ``direction`` onto the faces. The default direction is
  the sketch normal, turned so it points at the part. Only faces turned towards the viewer are split unless
  ``through`` is true (the curve is then also imprinted on the far side).
* ``intersect``: where a plane (``plane`` XY/XZ/YZ at ``offset``), a face, or another body (``tool``) cuts the part.
* ``silhouette``: the parting line seen along ``direction`` (the curve where the face normal is perpendicular to
  it). Exact for cylinders, cones (their generator lines) and spheres, planar faces have none; any other face (torus,
  B-spline) is contoured on a 48 x 48 grid in its parameter space, each crossing refined to 1e-12 on the exact
  surface, and the grid is doubled (up to 384) until the curve is within 0.001 deg of the true outline (BUG-914).

A curve only splits a face when it crosses it from edge to edge or closes on itself; a curve that divides nothing
is refused (it would be an invisible edge). ``faces`` restricts the faces that are split. The report lists the
imprinted edges with their length and their distance to the part's original surface (the numerical deviation).
"""

from __future__ import annotations

import math

from ..facade.envelope import OperationArtifact
from .feature_common import (TOL_MM, base_object, diagonal_mm, face_of, plane_normal, profile_edges, publish, refuse,
                             sorted_wires, split_ref)
from .handlers import GeometryError, HandlerContext, _foamcad, _object
from .units import to_mm

OP = "CAD.SPLIT_LINE"
MODES = ("project", "intersect", "silhouette")
PLANES = ("XY", "XZ", "YZ")
GRID = 48
_AXES = {"X": (1.0, 0.0, 0.0), "Y": (0.0, 1.0, 0.0), "Z": (0.0, 0.0, 1.0)}
_PLANE_NORMAL = {"XY": (0.0, 0.0, 1.0), "XZ": (0.0, 1.0, 0.0), "YZ": (1.0, 0.0, 0.0)}


def _direction(raw):
    FoamApp = _foamcad()
    if isinstance(raw, str):
        text = raw.strip().upper()
        axis = text.lstrip("+-")
        if axis not in _AXES:
            raise refuse(OP, f"direction {raw!r} must be X, Y, Z (optionally signed) or a vector [x, y, z]")
        v = FoamApp.Vector(*_AXES[axis])
        return v * (-1.0 if text.startswith("-") else 1.0)
    if isinstance(raw, (list, tuple)) and len(raw) == 3:
        try:
            v = FoamApp.Vector(*(float(getattr(c, "value", c)) for c in raw))
        except (TypeError, ValueError) as exc:
            raise refuse(OP, f"direction {raw!r} must be numbers [x, y, z]") from exc
        if v.Length < 1e-12:
            raise refuse(OP, "direction is a zero vector")
        v.normalize()
        return v
    raise refuse(OP, f"direction {raw!r} must be X, Y, Z (optionally signed) or a vector [x, y, z]")


def _faces(ctx, obj):
    """[(1-based index, face)] to consider: the ``faces`` list when given, else every face of ``obj``.

    BUG-2742: an item is a 1-based face index of ``obj`` or an 'Obj.FaceN' reference (one alone or a list)."""
    raw = ctx.command.params.get("faces")
    if raw is None:
        return list(enumerate(obj.Shape.Faces, 1))
    out = []
    for ref in ([raw] if isinstance(raw, (str, int)) else list(raw)):
        if isinstance(ref, int) or (isinstance(ref, str) and ref.strip().isdigit()):
            ref = f"{obj.Name}.Face{int(ref)}"
        o, index, face = face_of(ctx, OP, ref)
        if o.Name != obj.Name:
            raise refuse(OP, f"{ref} belongs to {o.Name}, not to the target {obj.Name}")
        out.append((index, face))
    return out


def _on_face(face, point, tol=1e-6):
    import Part  # noqa: PLC0415

    return face.distToShape(Part.Vertex(point))[0] < tol


# ------------------------------------------------------------------ project

def _project(ctx, target, direction):
    import Part  # noqa: PLC0415

    tool_name = ctx.command.params.get("tool")
    if tool_name is None:
        raise refuse(OP, "project needs tool: the sketch or curve to project")
    tool_obj, edges = profile_edges(ctx, OP, tool_name, "tool")
    if direction is None:
        wires = sorted_wires(OP, edges, "tool")
        direction = plane_normal(tool_obj, wires)
        direction.normalize()
        toward = target.Shape.BoundBox.Center - tool_obj.Shape.BoundBox.Center
        if toward.dot(direction) < 0:
            direction = direction * -1.0
    through = bool(ctx.command.params.get("through", False))
    out = []
    # P24-W0E-002: a closed curve that lies inside a face never touches its boundary, and the kernel's splitter
    # does not divide a face by a loose inner loop. Each closed loop also cuts out its patch of the face (the face
    # inside the loop's prism along the direction): that patch, on the face's own surface, divides it. The loop's
    # own projected edges are then left out: imprinting both gave two coincident boundaries (an invalid solid).
    prisms, looped = [], []
    reach = 4.0 * (diagonal_mm(target.Shape) + diagonal_mm(tool_obj.Shape))
    for wire in sorted_wires(OP, edges, "tool"):
        if wire.isClosed():
            try:
                loop = Part.Face(wire)
                loop.translate(direction * -reach)
                prisms.append(loop.extrude(direction * (2.0 * reach)))
                looped.extend(wire.Edges)
            except Exception:  # noqa: BLE001 - a non-planar loop has no prism; its projected edges still imprint
                pass
    loose = [e for e in edges if not any(e.isSame(w) or _same_curve(e, w) for w in looped)]
    for index, face in _faces(ctx, target):
        for edge in loose:
            try:
                projected = face.makeParallelProjection(edge, direction)
            except Exception:  # noqa: BLE001 - an edge that does not reach this face simply has no projection
                continue
            for piece in projected.Edges:
                if piece.Length < TOL_MM:
                    continue
                p = piece.valueAt(0.5 * (piece.FirstParameter + piece.LastParameter))
                u, v = face.Surface.parameter(p)
                facing = face.normalAt(u, v).dot(direction)
                # A face seen edge-on (|facing| ~ 0) only gets the grazing shadow of the curve: never split it.
                if abs(facing) < 1e-6 or (facing > 0 and not through):
                    continue
                out.append(piece)
        for prism in prisms:
            try:
                patches = face.common(prism).Faces
            except Exception:  # noqa: BLE001 - a face the prism misses has no patch
                continue
            for patch in patches:
                if patch.Area < TOL_MM ** 2 or patch.Area > face.Area - TOL_MM ** 2:
                    continue  # nothing, or the whole face: no new boundary on it
                u, v = face.Surface.parameter(patch.CenterOfMass)
                facing = face.normalAt(u, v).dot(direction)
                if abs(facing) < 1e-6 or (facing > 0 and not through):
                    continue
                out.append(patch)
    return out, f"projected along [{direction.x:.4g}, {direction.y:.4g}, {direction.z:.4g}]"


def _same_curve(a, b) -> bool:
    """Is edge `b` (from a wire built of the tool's edges) the tool edge `a`: same ends and the same midpoint."""
    pa, pb = a.valueAt(0.5 * (a.FirstParameter + a.LastParameter)), b.valueAt(0.5 * (b.FirstParameter + b.LastParameter))
    return abs(a.Length - b.Length) < TOL_MM and (pa - pb).Length < TOL_MM


# ---------------------------------------------------------------- intersect

def _plane_tool(ctx, target):
    import Part  # noqa: PLC0415

    FoamApp = _foamcad()
    keyword = str(ctx.command.params["plane"]).upper()
    if keyword not in PLANES:
        raise refuse(OP, f"plane {keyword!r} must be one of: {', '.join(PLANES)}")
    normal = FoamApp.Vector(*_PLANE_NORMAL[keyword])
    offset = to_mm(ctx.command.params["offset"]) if ctx.command.params.get("offset") is not None else 0.0
    centre = target.Shape.BoundBox.Center
    point = centre + normal * (offset - centre.dot(normal))
    size = 2.0 * diagonal_mm(target.Shape)
    return Part.Plane(point, normal).toShape(-size, size, -size, size), f"plane {keyword} at {offset:g} mm"


def _intersect(ctx, target):
    p = ctx.command.params
    if p.get("tool") is not None:
        name, kind, index = split_ref(OP, p["tool"])
        tool_obj = _object(ctx, name)
        shape = tool_obj.Shape
        if kind == "Face":
            if not 1 <= index <= len(shape.Faces):
                raise refuse(OP, f"{name}.Face{index} does not exist; {name} has {len(shape.Faces)} faces",
                             "MISSING_REFERENCE")
            shape = shape.Faces[index - 1]
        elif kind is not None:
            raise refuse(OP, f"tool must be a face, a body or a surface; got {p['tool']!r}")
        label = f"{p['tool']}"
    elif p.get("plane") is not None:
        shape, label = _plane_tool(ctx, target)
    else:
        raise refuse(OP, "intersect needs tool (a face, surface or body) or plane (XY, XZ, YZ with offset)")
    section = target.Shape.section(shape)
    edges = [e for e in section.Edges if e.Length > TOL_MM]
    allowed = ctx.command.params.get("faces")
    if allowed is not None:
        faces = [face for _, face in _faces(ctx, target)]
        edges = [e for e in edges if any(_on_face(f, e.valueAt(0.5 * (e.FirstParameter + e.LastParameter))) for f in faces)]
    if not edges:
        raise refuse(OP, f"{label} does not cut {target.Name}; move it so it passes through the part")
    return edges, f"intersection with {label}"


# --------------------------------------------------------------- silhouette

def _extent(face, axis, centre):
    ts = [(v.Point - centre).dot(axis) for v in face.Vertexes]
    return min(ts), max(ts)


def _cylinder_lines(face, direction):
    import Part  # noqa: PLC0415

    surface = face.Surface
    axis = surface.Axis
    axis.normalize()
    side = axis.cross(direction)
    if side.Length < 1e-9:
        return []
    side.normalize()
    lo, hi = _extent(face, axis, surface.Center)
    out = []
    for sign in (1.0, -1.0):
        a = surface.Center + side * (sign * surface.Radius) + axis * lo
        b = surface.Center + side * (sign * surface.Radius) + axis * hi
        mid = (a + b) * 0.5
        if _on_face(face, mid):
            out.append(Part.makeLine(a, b))
    return out


def _sphere_circle(face, direction):
    import Part  # noqa: PLC0415

    surface = face.Surface
    return [Part.makeCircle(surface.Radius, surface.Center, direction)]


def _contour(face, direction, n=GRID):
    """Edges where the normal of ``face`` is perpendicular to ``direction``, contoured in (u, v)."""
    import Part  # noqa: PLC0415

    surface = face.Surface
    u0, u1, v0, v1 = face.ParameterRange
    us = [u0 + (u1 - u0) * i / n for i in range(n + 1)]
    vs = [v0 + (v1 - v0) * j / n for j in range(n + 1)]

    def f(u, v):
        return surface.normal(u, v).dot(direction)

    grid = [[f(u, v) for v in vs] for u in us]

    def crossing(ua, va, ub, vb, fa, fb):
        lo, hi, flo = (ua, va), (ub, vb), fa
        for _ in range(60):
            mid = (0.5 * (lo[0] + hi[0]), 0.5 * (lo[1] + hi[1]))
            fm = f(*mid)
            if (fm > 0) == (flo > 0):
                lo, flo = mid, fm
            else:
                hi = mid
        return (0.5 * (lo[0] + hi[0]), 0.5 * (lo[1] + hi[1]))

    nodes = {}

    def node(key, ua, va, ub, vb, fa, fb):
        if key not in nodes:
            nodes[key] = crossing(ua, va, ub, vb, fa, fb)
        return key

    links = {}
    for i in range(n):
        for j in range(n):
            f00, f10, f11, f01 = grid[i][j], grid[i + 1][j], grid[i + 1][j + 1], grid[i][j + 1]
            found = []
            if (f00 > 0) != (f10 > 0):
                found.append(node(("h", i, j), us[i], vs[j], us[i + 1], vs[j], f00, f10))
            if (f10 > 0) != (f11 > 0):
                found.append(node(("v", i + 1, j), us[i + 1], vs[j], us[i + 1], vs[j + 1], f10, f11))
            if (f01 > 0) != (f11 > 0):
                found.append(node(("h", i, j + 1), us[i], vs[j + 1], us[i + 1], vs[j + 1], f01, f11))
            if (f00 > 0) != (f01 > 0):
                found.append(node(("v", i, j), us[i], vs[j], us[i], vs[j + 1], f00, f01))
            if len(found) == 2:
                pairs = [(found[0], found[1])]
            elif len(found) == 4:
                pairs = [(found[0], found[1]), (found[2], found[3])]
            else:
                continue
            for a, b in pairs:
                links.setdefault(a, []).append(b)
                links.setdefault(b, []).append(a)
    seen, chains = set(), []
    starts = [k for k, v in links.items() if len(v) == 1] + [k for k, v in links.items() if len(v) == 2]
    for start in starts:
        if start in seen:
            continue
        chain, current, previous = [start], start, None
        seen.add(start)
        while True:
            nxt = [k for k in links[current] if k != previous and k not in seen]
            if not nxt:
                break
            previous, current = current, nxt[0]
            seen.add(current)
            chain.append(current)
        chains.append((chain, current in links[start] and len(chain) > 2))
    edges = []
    for chain, closed in chains:
        if len(chain) < 3:
            continue
        points = [surface.value(*nodes[k]) for k in chain]
        curve = Part.BSplineCurve()
        curve.interpolate(Points=points, PeriodicFlag=bool(closed))
        edges.append(curve.toShape())
    return edges


def _cone_lines(face, direction):
    """Exact silhouette of a cone: its generators where the surface normal is perpendicular to ``direction``.

    The normal depends only on the angle round the axis, so the roots are found on that one parameter (a sign
    change scan, then bisection to 1e-13 on the exact surface) and each root is the straight generator.
    """
    import Part  # noqa: PLC0415

    surface = face.Surface
    u0, u1, v0, v1 = face.ParameterRange
    vmid = 0.5 * (v0 + v1)
    count = 720

    def g(u):
        return surface.normal(u, vmid).dot(direction)

    span = 2.0 * math.pi
    us = [i * span / count for i in range(count + 1)]
    values = [g(u) for u in us]
    roots = []
    for i in range(count):
        a, b, fa, fb = us[i], us[i + 1], values[i], values[i + 1]
        if fa == 0.0:
            roots.append(a)
        elif (fa > 0) != (fb > 0) and fb != 0.0:
            for _ in range(60):
                m = 0.5 * (a + b)
                fm = g(m)
                if (fm > 0) == (fa > 0):
                    a, fa = m, fm
                else:
                    b = m
            roots.append(0.5 * (a + b))
    out = []
    for u in roots:
        line = Part.makeLine(surface.value(u, v0), surface.value(u, v1))
        if line.Length > 1e-9 and _on_face(face, line.valueAt(0.5 * (line.FirstParameter + line.LastParameter))):
            out.append(line)
    return out


def _normal_deviation_deg(face, edges, direction):
    """Largest angle (degrees) between the face normal and 90 deg to ``direction`` along ``edges``."""
    worst = 0.0
    for edge in edges:
        for k in range(21):
            t = edge.FirstParameter + (edge.LastParameter - edge.FirstParameter) * k / 20.0
            p = edge.valueAt(t)
            u, v = face.Surface.parameter(p)
            c = max(-1.0, min(1.0, face.Surface.normal(u, v).dot(direction)))
            worst = max(worst, abs(math.degrees(math.asin(c))))
    return worst


def _contour_refined(face, direction, tolerance_deg=1e-3, limit=384):
    """``_contour`` on a grid that is doubled until the curve stays within ``tolerance_deg`` of the true outline."""
    n = GRID
    while True:
        edges = _contour(face, direction, n)
        if not edges or n >= limit:
            return edges
        if _normal_deviation_deg(face, edges, direction) <= tolerance_deg:
            return edges
        n *= 2


def _silhouette(ctx, target, direction):
    if direction is None:
        direction = _foamcad().Vector(0, 0, 1)
    out, kinds = [], set()
    for index, face in _faces(ctx, target):
        kind = type(face.Surface).__name__
        if kind == "Plane":
            continue
        if kind == "Cylinder":
            found = _cylinder_lines(face, direction)
        elif kind == "Sphere":
            found = _sphere_circle(face, direction)
        elif kind == "Cone":
            found = _cone_lines(face, direction)
        else:
            found = _contour_refined(face, direction)
        if found:
            kinds.add(kind)
        out += found
    if not out:
        raise refuse(OP, f"{target.Name} has no silhouette along [{direction.x:.4g}, {direction.y:.4g}, "
                         f"{direction.z:.4g}]: its faces are planar, or the curved ones show no outline from there")
    return out, f"silhouette along [{direction.x:.4g}, {direction.y:.4g}, {direction.z:.4g}] ({', '.join(sorted(kinds))})", direction


# ------------------------------------------------------------------- handler

def _samples(edge, n=9):
    try:
        return edge.discretize(Number=n)
    except Exception:  # noqa: BLE001 - a degenerate edge (a sphere pole) has no points to sample
        return []


def split_line(ctx: HandlerContext) -> None:
    """CAD.SPLIT_LINE: split faces with projected, intersected or silhouette curves."""
    import BOPTools.SplitAPI as SplitAPI  # noqa: PLC0415
    import Part  # noqa: PLC0415

    p = ctx.command.params
    target = base_object(ctx, OP, "target")
    mode = str(p.get("mode", "project")).lower()
    if mode not in MODES:
        raise refuse(OP, f"mode {mode!r} must be one of: {', '.join(MODES)}")
    direction = _direction(p["direction"]) if p.get("direction") is not None else None
    sil_direction = None
    if mode == "project":
        edges, how = _project(ctx, target, direction)
    elif mode == "intersect":
        edges, how = _intersect(ctx, target)
    else:
        edges, how, sil_direction = _silhouette(ctx, target, direction)
    if not edges:
        raise refuse(OP, f"nothing to imprint on {target.Name}: the {mode} gave no curve on the chosen faces "
                         f"(check the direction and that the curve is in front of the part)")
    base_shape = target.Shape
    tools = Part.makeCompound(edges)
    try:
        result = SplitAPI.slice(base_shape, [tools], "Standard")
    except Exception as exc:  # noqa: BLE001 - the kernel's text is the located detail
        raise GeometryError(f"{OP}: the kernel could not imprint the curves on {target.Name} ({exc})") from exc
    if len(result.Faces) <= len(base_shape.Faces):
        raise refuse(OP, f"the {mode} curve does not divide any face of {target.Name} ({len(edges)} curve(s), "
                         f"{len(base_shape.Faces)} faces before and after): a split line must cross a face from edge "
                         f"to edge or close on itself")
    if not result.isValid() or len(result.Solids) != len(base_shape.Solids):
        raise GeometryError(f"{OP}: imprinting on {target.Name} left an invalid or divided solid")
    if abs(result.Volume - base_shape.Volume) > 1e-9 * max(1.0, base_shape.Volume):
        raise GeometryError(f"{OP}: imprinting changed the volume of {target.Name} "
                            f"({base_shape.Volume:.9g} -> {result.Volume:.9g}); the result was rejected")
    name = str(p["name"]) if p.get("name") else f"{target.Name}_Split"
    made = publish(ctx, OP, result, "Split", consumed=(target,), name=name)
    rows, normal_dev = [], 0.0
    for index, edge in enumerate(made.Shape.Edges, 1):
        pts = _samples(edge, 5)
        if not pts or not all(tools.distToShape(Part.Vertex(pt))[0] < TOL_MM for pt in pts):
            continue
        dev = max(base_shape.distToShape(Part.Vertex(pt))[0] for pt in _samples(edge, 9))
        rows.append({"ref": f"{made.Name}.Edge{index}", "length_mm": round(edge.Length, 6), "deviation_mm": round(dev, 9)})
    if sil_direction is not None:
        curved = [face for _, face in _faces(ctx, target) if type(face.Surface).__name__ != "Plane"]
        for row in rows:
            edge = made.Shape.Edges[int(row["ref"].rsplit("Edge", 1)[1]) - 1]
            for pt in _samples(edge, 9):
                for face in curved:
                    if _on_face(face, pt, 1e-4):
                        u, v = face.Surface.parameter(pt)
                        cosine = abs(face.Surface.normal(u, v).dot(sil_direction))
                        normal_dev = max(normal_dev, math.degrees(math.asin(min(1.0, cosine))))
                        break
    def _kept(f):
        return any(abs(f.Area - g.Area) < 1e-9 * max(1.0, f.Area) and (f.CenterOfMass - g.CenterOfMass).Length < 1e-6
                   for g in made.Shape.Faces)

    replaced = sum(1 for f in base_shape.Faces if not _kept(f))
    ctx.artifacts.append(OperationArtifact(kind="split_line_report", payload={
        "mode": mode, "how": how, "edges": rows, "total_length_mm": round(sum(r["length_mm"] for r in rows), 6),
        "faces_before": len(base_shape.Faces), "faces_after": len(made.Shape.Faces), "faces_split": replaced,
        "max_normal_deviation_deg": round(normal_dev, 6) if sil_direction is not None else None,
        "result": made.Name, "tolerance": {"edge_on_curve_mm": TOL_MM, "volume_relative": 1e-9}}))


SPLIT_LINE_HANDLERS = {OP: split_line}
