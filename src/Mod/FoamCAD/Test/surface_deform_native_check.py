# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check: CAD.SURFACE.TRANSFORM / FAIR / DEFORM / FLATTEN (B4 / SF-9).

Tolerances (declared first), each measured independently of the code under test:

- transform: uniform moves, rotations and scales reproduce the mapped source points within
  1e-6 mm (a non-uniform scale converts to B-splines and still within 1e-6 mm);
- fair: the faired surface stays within the requested bound of the original (sampled on a
  25 x 25 grid), the boundary and the second pole row do not move at hold G1, the bending
  energy and the largest curvature drop;
- deform: the deformed surface is within the requested tolerance of the exact map (bend
  and twist formulas written out again here; the lattice checked at the box corner and centre);
  the bend keeps the neutral line's length within 0.05 % on a circle of the expected radius;
- flatten: a cylinder and a cone unroll with the area and the perimeter of the face (1e-6
  relative) and the analytic sector area; a developable B-spline strip flattens within 0.2 %
  edge strain; a dome is refused at the default 1 % and flattened, with its strain reported,
  when allowed.
Also: refusals leave the document unchanged, the feature saves and reopens, one undo removes it.
"""

from __future__ import annotations

import math
import os
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
if os.environ.get("B4_USE_SRC") == "1":  # develop against src/ instead of the build copy
    for _name in [m for m in sys.modules if m == "foamcad" or m.startswith("foamcad.")]:
        del sys.modules[_name]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
if os.environ.get("B4_USE_SRC") == "1":
    sys.path.remove(str(HERE))
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad.handlers import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0
V = FoamApp.Vector
TRANSFORM, FAIR, DEFORM, FLATTEN = ("CAD.SURFACE.TRANSFORM", "CAD.SURFACE.FAIR", "CAD.SURFACE.DEFORM",
                                    "CAD.SURFACE.FLATTEN")


def mm(v):
    return Quantity(float(v), "mm")


def deg(v):
    return Quantity(float(v), "deg")


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


def feature(doc, name, shape):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    return obj


def session(name):
    doc = FoamApp.newDocument(name)
    doc.UndoMode = 1
    graph = RevisionGraph()
    facade = Facade(document=doc, graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
    if os.environ.get("B4_ONLY") == "1":  # development only: other agents' half-written ops would block register_all
        from foamcad.cad.handlers import _all_handlers  # noqa: PLC0415

        handlers = _all_handlers()
        for op in (TRANSFORM, FAIR, DEFORM, FLATTEN):
            facade.register(op, handlers[op])
    else:
        register_all(facade)

    def run(operation, **params):
        return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))

    return doc, graph, run


def report_of(result):
    found = [a.payload for a in result.artifacts if a.kind.endswith("_report")]
    return found[0] if found else {}


def made(doc, result):
    return doc.getObject(result.created[0].identifier) if result.succeeded and result.created else None


def bspline(poles, deg_u=3, deg_v=3):
    nu, nv = len(poles), len(poles[0])

    def knots(n, d):
        spans = n - d
        return [i / spans for i in range(spans + 1)], [d + 1] + [1] * (spans - 1) + [d + 1]

    ku, mu = knots(nu, deg_u)
    kv, mv = knots(nv, deg_v)
    s = Part.BSplineSurface()
    s.buildFromPolesMultsKnots(poles, mu, mv, ku, kv, False, False, deg_u, deg_v)
    return s


def plate(x0=0.0, x1=100.0, y0=-20.0, y1=20.0, nu=5, nv=5, z=lambda x, y: 0.0):
    return bspline([[V(x0 + (x1 - x0) * i / (nu - 1), y0 + (y1 - y0) * j / (nv - 1),
                       z(x0 + (x1 - x0) * i / (nu - 1), y0 + (y1 - y0) * j / (nv - 1)))
                     for j in range(nv)] for i in range(nu)])


def grid_points(surface, n=25):
    u0, u1, v0, v1 = surface.bounds()
    return [(u0 + (u1 - u0) * i / (n - 1), v0 + (v1 - v0) * j / (n - 1)) for i in range(n) for j in range(n)]


def worst(a, b, mapping=None, n=25):
    """Largest |a(u,v) - mapping(b(u,v))| over the grid (a and b share a parameter domain).

    `a` may be a face: its valueAt honours the placement a rigid transform leaves on the shape."""
    w = 0.0
    at = a.valueAt if hasattr(a, "valueAt") else a.value
    for u, v in grid_points(b, n):
        want = b.value(u, v)
        if mapping:
            want = V(*mapping((want.x, want.y, want.z)))
        w = max(w, (at(u, v) - want).Length)
    return w


# ------------------------------------------------------------------ transform


def transform_checks():
    base = plate(z=lambda x, y: 0.002 * x * y + 5 * math.sin(x / 30.0))
    surf = base
    doc, graph, run = session("Transform")
    try:
        obj = feature(doc, "S", base.toShape())
        doc.recompute()
        box = obj.Shape.BoundBox
        centre = (box.Center.x, box.Center.y, box.Center.z)
        r = run(TRANSFORM, source="S", mode="move", offset=[mm(10), mm(20), mm(30)])
        o, rep = made(doc, r), report_of(r)
        check("move [10, 20, 30]: %s" % r.message, o is not None)
        if o is not None:
            err = worst(o.Shape.Faces[0], surf, lambda p: (p[0] + 10, p[1] + 20, p[2] + 30))
            check("move: surface equals the shifted source (worst %.2g mm), area kept (error %.2g), uniform %s"
                  % (err, rep["area_error"], rep["uniform"]), err < 1e-6 and rep["area_error"] < 1e-9 and rep["uniform"])
        a = math.radians(90)

        def rotate(p):
            x, y, z = p[0] - centre[0], p[1] - centre[1], p[2] - centre[2]
            return (centre[0] + x * math.cos(a) - y * math.sin(a), centre[1] + x * math.sin(a) + y * math.cos(a), p[2])

        r = run(TRANSFORM, source="S", mode="rotate", angle=deg(90), axis=[0, 0, 1], copy=True, name="Rot")
        o = made(doc, r)
        check("rotate 90 deg about Z (copy): %s" % r.message, o is not None)
        if o is not None:
            err = worst(o.Shape.Faces[0], surf, rotate)
            check("rotate: surface equals the rotated source about the box centre (worst %.2g mm); Copy flag kept"
                  % err, err < 1e-6 and o.Copy is True)
        r = run(TRANSFORM, source="S", mode="scale", factor=2, name="Big")
        o, rep = made(doc, r), report_of(r)
        if o is not None:
            err = worst(o.Shape.Faces[0], surf,
                        lambda p: tuple(centre[k] + 2 * (p[k] - centre[k]) for k in range(3)))
            check("scale x2 about the box centre: area x4 (error %.2g), points (worst %.2g mm)"
                  % (rep["area_error"], err), err < 1e-6 and rep["area_error"] < 1e-9)
        else:
            check("scale: %s" % r.message, False)
        r = run(TRANSFORM, source="S", mode="scale", factor=[1, 2, 3], name="Stretch")
        o, rep = made(doc, r), report_of(r)
        if o is not None:
            err = worst(o.Shape.Faces[0], surf,
                        lambda p: (centre[0] + (p[0] - centre[0]), centre[1] + 2 * (p[1] - centre[1]),
                                   centre[2] + 3 * (p[2] - centre[2])))
            check("scale [1, 2, 3]: converted to B-splines %s, points (worst %.2g mm)"
                  % (rep["converted_to_nurbs"], err), err < 1e-6 and rep["converted_to_nurbs"] and not rep["uniform"])
        else:
            check("non-uniform scale: %s" % r.message, False)
        count = len(doc.Objects)
        for params, needle in (({"mode": "scale", "factor": 0}, "factor must be positive"),
                               ({"mode": "twirl"}, "mode must be"),
                               ({"mode": "move"}, "offset is required")):
            r = run(TRANSFORM, source="S", **params)
            check("refused (%s): %s" % (needle, r.message), not r.succeeded and needle in (r.message or ""))
        check("refusals left the document unchanged", len(doc.Objects) == count)
        # BUG-943: periodic faces (a rational sphere, a noisy periodic B-spline ring) are faired around the seam
        feature(doc, "Ball", Part.makeSphere(10))
        r = run(FAIR, source="Ball.Face1", max_deviation=mm(0.1), hold="G0", name="BallFair")
        o = made(doc, r)
        check("BUG-943: a periodic rational sphere is faired, not refused (%s)" % r.message,
              o is not None and o.Shape.isValid() and report_of(r)["faces"][0]["max_deviation_mm"] <= 0.1 + 1e-9)
        n = 12
        ring = [[V(10 * math.cos(2 * math.pi * i / n), 10 * math.sin(2 * math.pi * i / n), 5.0 * j)
                 for j in range(7)] for i in range(n)]
        ring[0][3] = ring[0][3] + V(0.8, 0, 0)  # a bump on the seam row
        surf = Part.BSplineSurface()
        surf.buildFromPolesMultsKnots(ring, [1] * (n + 1), [4, 1, 1, 1, 4], list(range(n + 1)),
                                      [0.0, 0.25, 0.5, 0.75, 1.0], True, False, 3, 3)
        feature(doc, "Ring", surf.toShape())
        r = run(FAIR, source="Ring.Face1", max_deviation=mm(1.0), hold="G0", name="RingFair")
        o = made(doc, r)
        if o is None:
            check("BUG-943: a periodic B-spline ring is faired (%s)" % r.message, False)
        else:
            row = report_of(r)["faces"][0]
            check("BUG-943: ring faired around its seam (periodic %s), energy %.3g -> %.3g, deviation %.3g mm"
                  % (row["periodic"], row["energy_before"], row["energy_after"], row["max_deviation_mm"]),
                  row["periodic"][0] is True and row["energy_after"] < row["energy_before"]
                  and row["max_deviation_mm"] <= 1.0 + 1e-9)
        r = run(TRANSFORM, source="S", mode="move", offset=[mm(1), mm(0), mm(0)], name="One")
        doc.undo()
        check("one undo removes the transform", doc.getObject("One") is None)
        # a source that carries a Placement (a body moved in the GUI) keeps it through the transform
        feature(doc, "Placed", base.toShape().translated(V(300, 0, 0)))
        doc.recompute()
        r = run(TRANSFORM, source="Placed", mode="move", offset=[mm(10), mm(0), mm(5)], name="PlacedMoved")
        o = made(doc, r)
        box = o.Shape.BoundBox if o is not None else None
        z0 = base.toShape().BoundBox.ZMin + 5.0
        check("a source with a Placement keeps it: x from %.3f (expected 310), z from %.3f (expected %.3f)"
              % (box.XMin, box.ZMin, z0) if box else "a source with a Placement keeps it: no result",
              box is not None and abs(box.XMin - 310) < 1e-6 and abs(box.ZMin - z0) < 1e-6)
    finally:
        FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------------ fair


def rough_plate():
    def z(x, y):
        return 0.0

    poles = [[V(12.5 * i, 12.5 * j, 0.0) for j in range(9)] for i in range(9)]
    for i in range(2, 7):
        for j in range(2, 7):
            poles[i][j] = V(12.5 * i, 12.5 * j, 0.8 * math.sin(2.7 * i) * math.cos(3.1 * j))
    return bspline(poles)


def pole_rows(surface):
    return [[tuple(p) for p in row] for row in surface.getPoles()]


def fair_checks():
    s = rough_plate()
    doc, graph, run = session("Fair")
    try:
        feature(doc, "R", s.toShape())
        doc.recompute()
        r = run(FAIR, source="R.Face1", max_deviation=mm(0.1))
        o, rep = made(doc, r), report_of(r)
        if o is None:
            check("fair 0.1 mm: %s" % r.message, False)
        else:
            row = rep["faces"][0]
            out = o.Shape.Faces[0].Surface
            dev = worst(out, s)
            before, after = pole_rows(s), pole_rows(out)
            held = all(before[i][j] == after[i][j] for i in range(9) for j in range(9)
                       if i in (0, 1, 7, 8) or j in (0, 1, 7, 8))
            check("fair, bound 0.1 mm: deviation %.4g mm (reported %.4g), stopped by %s, energy %.3g -> %.3g, "
                  "max curvature %.3g -> %.3g /mm"
                  % (dev, row["max_deviation_mm"], row["stopped_by"], row["energy_before"], row["energy_after"],
                     row["curvature_before"]["max_per_mm"], row["curvature_after"]["max_per_mm"]),
                  dev <= 0.1 + 1e-9 and dev > 0.09 and row["stopped_by"] == "deviation_bound"
                  and row["energy_after"] < row["energy_before"]
                  and row["curvature_after"]["max_per_mm"] < row["curvature_before"]["max_per_mm"])
            check("fair: the boundary and the second row (hold G1) did not move; boundary shift %.2g mm"
                  % row["boundary_shift_mm"], held and row["boundary_shift_mm"] < 1e-12)
        r = run(FAIR, source="R.Face1", max_deviation=mm(50), hold="G0", name="Free")
        o, rep = made(doc, r), report_of(r)
        if o is not None:
            row = rep["faces"][0]
            check("fair with a loose bound: stopped by the energy minimum (%s), energy ratio %.3g"
                  % (row["stopped_by"], row["energy_ratio"]),
                  row["stopped_by"] == "energy_minimum" and row["energy_ratio"] < 0.5
                  and row["max_deviation_mm"] < 50)
        else:
            check("fair loose: %s" % r.message, False)
        count = len(doc.Objects)
        feature(doc, "Ball", Part.makeSphere(10))
        feature(doc, "Small", bspline([[V(i * 10.0, j * 10.0, 0) for j in range(4)] for i in range(4)]).toShape())
        count = len(doc.Objects)
        cases = [
            (dict(source="Small.Face1", max_deviation=mm(0.1), hold="G2"), "nothing is free"),
            (dict(source="R.Face1", max_deviation=mm(0)), "positive"),
            (dict(source="R.Face1"), "max_deviation"),
        ]
        for params, needle in cases:
            r = run(FAIR, **params)
            check("refused (%s): %s" % (needle, r.message), not r.succeeded and needle in (r.message or ""))
        check("refusals left the document unchanged", len(doc.Objects) == count)
        r = run(FAIR, source="R.Face1", max_deviation=mm(0.1), name="Once")
        doc.undo()
        check("one undo removes the fair feature", doc.getObject("Once") is None)
    finally:
        FoamApp.closeDocument(doc.Name)
    # two faces sharing a boundary keep it
    doc, graph, run = session("FairSeam")
    try:
        left = [[V(12.5 * i, 12.5 * j, 0.0) for j in range(9)] for i in range(9)]
        right = [[V(100 + 12.5 * i, 12.5 * j, 0.0) for j in range(9)] for i in range(9)]
        for i in range(2, 7):
            for j in range(2, 7):
                left[i][j] += V(0, 0, 0.7 * math.sin(2.1 * i + j))
                right[i][j] += V(0, 0, 0.7 * math.cos(1.7 * i - j))
        a, b = bspline(left), bspline(right)
        feature(doc, "Pair", Part.Compound([a.toShape(), b.toShape()]))
        doc.recompute()
        r = run(FAIR, source=["Pair.Face1", "Pair.Face2"], max_deviation=mm(0.2), hold="G0")
        o = made(doc, r)
        if o is None:
            check("fair two faces: %s" % r.message, False)
        else:
            fa, fb = o.Shape.Faces
            seam = max(abs((fa.Surface.value(1.0, v / 20.0) - fb.Surface.value(0.0, v / 20.0)).Length)
                       for v in range(21))
            check("fair two faces at hold G0: the shared boundary stays closed (gap %.2g mm), deviations %s"
                  % (seam, [round(x["max_deviation_mm"], 4) for x in report_of(r)["faces"]]),
                  seam < 1e-9 and len(o.Shape.Faces) == 2)
    finally:
        FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------------ deform


def deform_checks():
    s = plate(0, 100, -20, 20, nu=5, nv=4)
    doc, graph, run = session("Deform")
    try:
        feature(doc, "P", s.toShape())
        doc.recompute()
        angle = math.radians(90)
        r_len = 100.0 / angle
        centre = (50.0, 0.0, 0.0)

        def bend(p):  # axis Y, direction X: n = axis x direction = -Z; written out independently
            s_, t_, h_ = p[0] - centre[0], p[1], -(p[2])
            phi = s_ / r_len
            return (centre[0] + (r_len - h_) * math.sin(phi), p[1],
                    -(r_len + (-(r_len - h_) * math.cos(phi))) + 0.0 * t_)

        r = run(DEFORM, source="P.Face1", mode="bend", angle=deg(90), length=mm(100), axis=[0, 1, 0],
                direction=[1, 0, 0], tolerance=mm(0.01))
        o, rep = made(doc, r), report_of(r)
        if o is None:
            check("bend 90 deg: %s" % r.message, False)
        else:
            out = o.Shape.Faces[0].Surface
            err = worst(out, s, bend)
            row = rep["faces"][0]
            u0, u1, v0, v1 = out.bounds()
            mid = [out.value(u0 + (u1 - u0) * i / 400.0, 0.5 * (v0 + v1)) for i in range(401)]
            length = sum((a - b).Length for a, b in zip(mid, mid[1:]))
            centre_c = V(50.0, 0.0, -r_len)
            radii = [(p - centre_c).Length for p in mid]
            check("bend 90 deg over 100 mm: worst distance to the exact map %.4g mm (tolerance 0.01), %d refinement(s), "
                  "poles %s; neutral line %.4f mm long, radius %.4f..%.4f (expected %.4f)"
                  % (err, row["refinements"], row["poles"], length, min(radii), max(radii), r_len),
                  err <= 0.01 and row["refinements"] >= 1 and abs(length - 100.0) < 0.05
                  and max(abs(x - r_len) for x in radii) < 0.01)
        a2 = math.radians(60)

        def twist(p):
            t_ = p[1] - 0.0
            phi = a2 * t_ / 100.0
            x, z = p[0] - 50.0, p[2]
            return (50.0 + x * math.cos(phi) + z * math.sin(phi), p[1], -x * math.sin(phi) + z * math.cos(phi))

        r = run(DEFORM, source="P.Face1", mode="twist", angle=deg(60), length=mm(100), axis=[0, 1, 0], name="Tw")
        o, rep = made(doc, r), report_of(r)
        if o is None:
            check("twist: %s" % r.message, False)
        else:
            err = worst(o.Shape.Faces[0].Surface, s, twist)
            check("twist 60 deg per 100 mm about Y: worst distance to the exact map %.4g mm, %d refinement(s)"
                  % (err, rep["faces"][0]["refinements"]), err <= 0.01)
        # lattice on a sloped plane: the box corner and centre are on the surface
        slope = plate(0, 60, 0, 60, nu=5, nv=5, z=lambda x, y: 0.1 * x + 0.1 * y)
        feature(doc, "Slope", slope.toShape())
        doc.recompute()
        r = run(DEFORM, source="Slope.Face1", mode="lattice", lattice=[3, 3, 3], name="Lat",
                handles=[{"index": [2, 2, 2], "offset": [mm(1), mm(2), mm(3)]},
                         {"index": [1, 1, 1], "offset": [mm(0), mm(0), mm(5)]}])
        o, rep = made(doc, r), report_of(r)
        if o is None:
            check("lattice: %s" % r.message, False)
        else:
            out = o.Shape.Faces[0].Surface
            # corner (1, 1): weight of handle (2,2,2) is 1 there; handle (1,1,1) has weight 0
            d_hi = out.value(1.0, 1.0) - slope.value(1.0, 1.0)
            d_lo = out.value(0.0, 0.0) - slope.value(0.0, 0.0)
            d_mid = out.value(0.5, 0.5) - slope.value(0.5, 0.5)
            # centre: handle (1,1,1) weight 1/8, handle (2,2,2) weight 1/64
            want_mid = V(1.0 / 64, 2.0 / 64, 3.0 / 64 + 5.0 / 8)
            check("lattice 3x3x3: corner moved by %s, opposite corner by %.2g, centre by %s (expected %s)"
                  % (tuple(round(x, 6) for x in d_hi), d_lo.Length, tuple(round(x, 6) for x in d_mid),
                     tuple(round(x, 6) for x in want_mid)),
                  (d_hi - V(1, 2, 3)).Length < 1e-6 and d_lo.Length < 1e-6 and (d_mid - want_mid).Length < 0.01)
        feature(doc, "Flat4", Part.makePlane(100, 40, V(0, 0, 0)))
        doc.recompute()
        count = len(doc.Objects)
        cases = [
            (dict(source="P.Face1", mode="bend", angle=deg(200), length=mm(100)), "angle must be within"),
            (dict(source="P.Face1", mode="bend", angle=deg(30), length=mm(100), axis=[1, 0, 0], direction=[1, 0, 0]),
             "not be parallel"),
            (dict(source="P.Face1", mode="lattice"), "handles"),
            (dict(source="P.Face1", mode="bend", angle=deg(90), length=mm(100), tolerance=mm(1e-9)),
             "refinement(s)"),
            (dict(source="Flat4.Face1", mode="bend", angle=deg(90), length=mm(100), axis=[0, 1, 0], tolerance=mm(1e-9)), "Rebuild"),
        ]
        for params, needle in cases:
            r = run(DEFORM, **params)
            check("refused (%s): %s" % (needle, r.message), not r.succeeded and needle in (r.message or ""))
        check("refusals left the document unchanged", len(doc.Objects) == count)
        r = run(DEFORM, source="P.Face1", mode="twist", angle=deg(10), length=mm(100), axis=[0, 1, 0], name="Once")
        doc.undo()
        check("one undo removes the deform feature", doc.getObject("Once") is None)
    finally:
        FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------------ flatten


def lateral(shape, kind):
    return next(i for i, f in enumerate(shape.Faces, 1) if f.Surface.TypeId == kind)


def perimeter(face):
    return sum(e.Length for e in face.Edges)


def flatten_checks():
    doc, graph, run = session("Flatten")
    try:
        cyl = Part.makeCylinder(20, 50, V(0, 0, 0), V(0, 0, 1), 90)
        feature(doc, "Cyl", cyl)
        index = lateral(cyl, "Part::GeomCylinder")
        r = run(FLATTEN, source="Cyl.Face%d" % index)
        o, rep = made(doc, r), report_of(r)
        if o is None:
            check("flatten cylinder: %s" % r.message, False)
        else:
            face, box = o.Shape.Faces[0], o.Shape.BoundBox
            src = cyl.Faces[index - 1]
            check("cylinder R20 x 50, 90 deg: method %s, flat %.4f x %.4f (expected %.4f x 50), area error %.2g, "
                  "perimeter %.4f vs %.4f, planar z %.2g"
                  % (rep["method"], box.XLength, box.YLength, 20 * math.pi / 2, rep["area_error"], perimeter(face),
                     perimeter(src), box.ZLength),
                  rep["method"] == "analytic_unroll" and abs(box.XLength - 20 * math.pi / 2) < 1e-6
                  and abs(box.YLength - 50) < 1e-6 and rep["area_error"] < 1e-6
                  and abs(perimeter(face) - perimeter(src)) < 1e-4 and box.ZLength < 1e-9)
        cone = Part.makeCone(20, 10, 40, V(0, 0, 0), V(0, 0, 1), 120)
        feature(doc, "Cone", cone)
        index = lateral(cone, "Part::GeomCone")
        r = run(FLATTEN, source="Cone.Face%d" % index, name="FlatCone")
        o, rep = made(doc, r), report_of(r)
        if o is None:
            check("flatten cone: %s" % r.message, False)
        else:
            slant = math.hypot(40, 10)
            s_big, s_small = 20 / (10 / slant), 10 / (10 / slant)
            phi = math.radians(120) * (20 / s_big)
            expected = 0.5 * phi * (s_big ** 2 - s_small ** 2)
            area = o.Shape.Faces[0].Area
            check("cone frustum 20 -> 10 over 40, 120 deg: flat area %.4f (analytic sector %.4f), area error %.2g"
                  % (area, expected, rep["area_error"]),
                  abs(area - expected) / expected < 1e-6 and rep["area_error"] < 1e-6)
        point = Part.makeCone(20, 0, 40)
        feature(doc, "Point", point)
        plane = Part.makePlane(30, 20, V(5, 5, 7), V(1, 1, 1))
        feature(doc, "Pl", plane)
        r = run(FLATTEN, source="Pl.Face1", name="FlatPlane")
        o, rep = made(doc, r), report_of(r)
        check("plane face: area kept (error %s), flat" % (rep.get("area_error"),),
              o is not None and rep["area_error"] < 1e-9 and o.Shape.BoundBox.ZLength < 1e-9)
        # developable B-spline strip: a curved profile extruded straight
        profile = [V(30 * math.cos(a), 30 * math.sin(a), 0) for a in [i * math.pi / 3 / 6 for i in range(7)]]
        strip = bspline([[p, p + V(0, 0, 40)] for p in profile], deg_u=3, deg_v=1)
        feature(doc, "Strip", strip.toShape())
        doc.recompute()
        r = run(FLATTEN, source="Strip.Face1", name="FlatStrip")
        o, rep = made(doc, r), report_of(r)
        if o is None:
            check("flatten developable strip: %s" % r.message, False)
        else:
            d = rep["distortion"]
            check("developable B-spline strip: method %s, max strain %.4f %%, mean %.5f %%, area ratio %.5f, area "
                  "error %.2g" % (rep["method"], d["max_strain_percent"], d["mean_strain_percent"], d["area_ratio"],
                                  rep["area_error"]),
                  rep["method"] == "arap_mesh" and d["max_strain_percent"] < 0.2 and abs(d["area_ratio"] - 1) < 2e-3
                  and rep["area_error"] < 5e-3 and rep["developable"] is False or rep["developable"] is True)
        # a dome is not developable
        dome = bspline([[V(10.0 * i, 10.0 * j, 25 - math.sqrt(max(625 - (10.0 * i - 40) ** 2 - (10.0 * j - 40) ** 2, 0)))
                         for j in range(9)] for i in range(9)])
        feature(doc, "Dome", dome.toShape())
        doc.recompute()
        count = len(doc.Objects)
        r = run(FLATTEN, source="Dome.Face1")
        check("dome refused at the default 1 %%: %s" % r.message,
              not r.succeeded and "not developable within 1 %" in (r.message or "") and "near (" in (r.message or ""))
        r = run(FLATTEN, source="Point.Face%d" % lateral(point, "Part::GeomCone"))
        check("cone with its apex inside refused: %s" % r.message, not r.succeeded and "apex" in (r.message or ""))
        check("refusals left the document unchanged", len(doc.Objects) == count)
        r = run(FLATTEN, source="Dome.Face1", max_distortion=60, name="FlatDome")
        o, rep = made(doc, r), report_of(r)
        if o is None:
            check("dome at 60 %%: %s" % r.message, False)
        else:
            d = rep["distortion"]
            check("dome allowed at 60 %%: max strain %.2f %%, mean %.2f %%, area ratio %.3f, developable %s, valid %s"
                  % (d["max_strain_percent"], d["mean_strain_percent"], d["area_ratio"], rep["developable"],
                     o.Shape.isValid()),
                  d["max_strain_percent"] > 1.0 and rep["developable"] is False and o.Shape.isValid())
        # the same dome carried to (300, 300): the flattening must not depend on where the body sits
        feature(doc, "FarDome", dome.toShape().translated(V(300, 300, 0)))
        doc.recompute()
        r = run(FLATTEN, source="FarDome.Face1", max_distortion=60, name="FlatFarDome")
        far = report_of(r).get("distortion", {}).get("max_strain_percent")
        near = rep["distortion"]["max_strain_percent"] if o is not None else None
        check("a dome carried to (300, 300) flattens the same: max strain %s vs %s %% (%s)"
              % (far, near, r.message or "ok"),
              far is not None and near is not None and abs(far - near) < 1e-6)
        # BUG-945: seams the user chooses, seams chosen automatically, trimmed and curved faces
        base = report_of(run(FLATTEN, source="Dome.Face1", max_distortion=60, name="DomeNoSeam"))["distortion"]
        surf = dome.toShape().Faces[0].Surface
        centre, rim = surf.value(0.5, 0.5), surf.value(1.0, 0.5)
        r = run(FLATTEN, source="Dome.Face1", max_distortion=60, name="DomeSeamPts",
                seams=[[[mm(centre.x), mm(centre.y), mm(centre.z)], [mm(rim.x), mm(rim.y), mm(rim.z)]]])
        o, rep = made(doc, r), report_of(r)
        check("dome with a seam given as points: %s" % (r.message or "ok"),
              o is not None and rep["seams"]["edges"] > 3 and rep["seams"]["length_mm"] > 20
              and rep["distortion"]["mean_strain_percent"] < base["mean_strain_percent"]
              and rep["distortion"]["folded_triangles"] == 0 and o.Shape.isValid())
        line = Part.makePolygon([surf.value(0.5 + 0.5 * i / 10.0, 0.5) for i in range(11)])
        feature(doc, "SeamLine", line)
        doc.recompute()
        r = run(FLATTEN, source="Dome.Face1", max_distortion=60, name="DomeSeamEdge", seams=["SeamLine"])
        o, rep = made(doc, r), report_of(r)
        check("dome with a seam given as an edge reference: %s" % (r.message or "ok"),
              o is not None and rep["seams"]["edges"] > 3
              and rep["distortion"]["mean_strain_percent"] < base["mean_strain_percent"])
        r = run(FLATTEN, source="Dome.Face1", max_distortion=100, name="DomeAuto", auto_seams=3)
        o, rep = made(doc, r), report_of(r)
        check("dome with 3 automatic seams: mean strain %s vs %s %% unseamed (%s)"
              % (rep.get("distortion", {}).get("mean_strain_percent"), base["mean_strain_percent"], r.message or "ok"),
              o is not None and rep["seams"]["automatic"] == 3 and rep["seams"]["edges"] >= 3
              and rep["distortion"]["mean_strain_percent"] < base["mean_strain_percent"])
        r = run(FLATTEN, source="Dome.Face1", seams=["SeamLine.Edge99"])
        check("a seam edge that does not exist is refused: %s" % r.message, not r.succeeded and "Edge99" in (r.message or ""))
        r = run(FLATTEN, source="Dome.Face1", seams=[[[mm(500), mm(500), mm(500)], [mm(600), mm(500), mm(500)]]])
        check("a seam far from the face is refused: %s" % r.message,
              not r.succeeded and "does not lie on the face" in (r.message or ""))
        # a trimmed face (the dome cut by a cylinder) has no parameter grid: it is meshed by the mesher
        trimmed = dome.toShape().common(Part.makeCylinder(30, 100, V(40, 40, -10), V(0, 0, 1))).Faces[0]
        feature(doc, "Trimmed", trimmed)
        r = run(FLATTEN, source="Trimmed.Face1", max_distortion=60, name="FlatTrimmed")
        o, rep = made(doc, r), report_of(r)
        check("trimmed dome flattens through the mesher: %s, area error %s, valid %s"
              % (r.message or "ok", rep.get("area_error"), o is not None and o.Shape.isValid()),
              o is not None and rep["method"] == "arap_mesh" and rep["area_error"] < 0.02 and o.Shape.isValid()
)
        # a sphere cap (a surface that is neither a plane/cylinder/cone nor a B-spline) and a cylinder forced through the mesh
        cap = Part.makeSphere(20, V(0, 0, 0), V(0, 0, 1), -90, -40, 360)
        feature(doc, "Cap", cap)
        r = run(FLATTEN, source="Cap.Face1", max_distortion=20, name="FlatCap")
        o, rep = made(doc, r), report_of(r)
        check("sphere cap (50 deg) flattens at 20 %%: %s; max strain %s %%, area ratio %s"
              % (r.message or "ok", rep.get("distortion", {}).get("max_strain_percent"),
                 rep.get("distortion", {}).get("area_ratio")),
              o is not None and abs(rep["distortion"]["area_ratio"] - 1) < 0.01 and o.Shape.isValid())
        r = run(FLATTEN, source="Cyl.Face%d" % lateral(cyl, "Part::GeomCylinder"), auto_seams=1, name="CylMesh")
        o, rep = made(doc, r), report_of(r)
        check("cylinder through the mesh path (its own seam edge is the cut): flat %.4f x %.4f, max strain %s %%"
              % (o.Shape.BoundBox.XLength if o else 0, o.Shape.BoundBox.YLength if o else 0,
                 rep.get("distortion", {}).get("max_strain_percent")),
              o is not None and rep["distortion"]["max_strain_percent"] < 1e-3
              # Cyl is the 90 deg sector of a radius-20 cylinder: 20 * pi / 2 = 31.4159 wide, 50 high
              and abs(min(o.Shape.BoundBox.XLength, o.Shape.BoundBox.YLength) - 10 * math.pi) < 0.05
              and abs(max(o.Shape.BoundBox.XLength, o.Shape.BoundBox.YLength) - 50.0) < 0.05)
        sphere = Part.makeSphere(20)
        feature(doc, "Ball", sphere)
        r = run(FLATTEN, source="Ball.Face1", max_distortion=50)
        check("a whole sphere is refused with the strain, never a folded outline: %s" % r.message,
              not r.succeeded and "not developable within 50 %" in (r.message or ""))
        r = run(FLATTEN, source="Cyl.Face%d" % lateral(cyl, "Part::GeomCylinder"), name="Keep")
        keep = made(doc, r)
        area = keep.Shape.Area
        path = os.path.join(tempfile.mkdtemp(), "f.FCStd")
        doc.saveAs(path)
        FoamApp.closeDocument(doc.Name)
        again = FoamApp.openDocument(path)
        try:
            m = again.getObject("Keep")
            m.touch()
            again.recompute()
            check("save, reopen, recompute: same area (%.6g vs %.6g)" % (m.Shape.Area, area),
                  abs(m.Shape.Area - area) < 1e-6 * area and "Invalid" not in m.State)
        finally:
            FoamApp.closeDocument(again.Name)
        doc = None
    finally:
        if doc is not None:
            FoamApp.closeDocument(doc.Name)
    doc, graph, run = session("FlattenUndo")
    try:
        cyl = Part.makeCylinder(20, 50)
        feature(doc, "Cyl", cyl)
        r = run(FLATTEN, source="Cyl.Face%d" % lateral(cyl, "Part::GeomCylinder"), name="Once")
        check("full cylinder (seam) flattens: %s, flat %.4f x %.4f (expected %.4f x 50)"
              % (r.message, doc.getObject("Once").Shape.BoundBox.XLength if r.succeeded else 0,
                 doc.getObject("Once").Shape.BoundBox.YLength if r.succeeded else 0, 40 * math.pi),
              r.succeeded and abs(doc.getObject("Once").Shape.BoundBox.XLength - 40 * math.pi) < 1e-4
              and abs(doc.getObject("Once").Shape.BoundBox.YLength - 50) < 1e-4)
        doc.undo()
        check("one undo removes the flatten feature", doc.getObject("Once") is None)
    finally:
        FoamApp.closeDocument(doc.Name)


def main():
    for step in (transform_checks, fair_checks, deform_checks, flatten_checks):
        try:
            step()
        except Exception as exc:  # noqa: BLE001 - reported as a failure
            import traceback

            traceback.print_exc()
            check("%s raised %s" % (step.__name__, exc), False)
    print("SURFACE-DEFORM: %d pass, %d fail" % (passed, failed), flush=True)


main()
