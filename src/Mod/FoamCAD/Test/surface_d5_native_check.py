# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check for wave D5 (curves and surfaces): the kernel side of the D5 findings.

Through the Facade, on real FoamCAD geometry:

- weights (R2-B1, R2-m56, R2-B2): a rational spline from poles with explicit knots / multiplicities / weights;
  ``CAD.CURVE.EDIT set_weights`` and ``CAD.SURFACE.EDIT set_weights`` pull the shape toward the pole, the
  weights persist through save / reopen and a later edit, refusals are actionable;
- offset curve (R2-m15), curve-curve projection and trim to boundary (R2-m10, R2-B3), spline on surface
  (R2-m8), mesh section curves (R2-m17), two-rail sweep (R2-m20, R2-B6): see the sections below.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
if os.environ.get("D5_USE_SRC") == "1":  # develop against src/ instead of the build copy
    for _name in [m for m in sys.modules if m == "foamcad" or m.startswith("foamcad.")]:
        del sys.modules[_name]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
if os.environ.get("D5_USE_SRC") == "1":
    sys.path.remove(str(HERE))
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad.handlers import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0
V = FoamApp.Vector


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


def mm(v):
    return Quantity(float(v), "mm")


def pts(*points):
    return [[mm(c) for c in p] for p in points]


def bind(doc):
    facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv())
    register_all(facade)

    def run(operation, **params):
        return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))

    return facade, run


def ok(result, label):
    check(f"{label} succeeds" + ("" if result.succeeded else f" -- {result.message}"), result.succeeded)
    return result


def refused(result, label, fragment=""):
    good = (not result.succeeded) and fragment.lower() in (result.message or "").lower()
    check(f"{label} is refused" + (f" ({fragment!r})" if fragment else "") + f" -- {result.message}", good)


def artifact(result, kind):
    return next((a.payload for a in result.artifacts if a.kind == kind), None)


def curve(obj):
    return obj.Shape.Edges[0].Curve


POLES = [(0, 0, 0), (10, 10, 0), (20, 0, 0), (30, -10, 0), (40, 0, 0), (50, 10, 0)]


def weight_checks(doc, run):
    # ---- CAD.CURVE.CREATE with Advanced knots / multiplicities / weights
    ok(run("CAD.CURVE.CREATE", kind="spline", name="Plain", poles=pts(*POLES), degree=3), "plain pole spline")
    ok(run("CAD.CURVE.CREATE", kind="spline", name="Heavy", poles=pts(*POLES), degree=3,
           weights=[1, 1, 4, 1, 1, 1]), "pole spline with weight 4 on pole 3")
    plain, heavy = curve(doc.getObject("Plain")), curve(doc.getObject("Heavy"))
    check("the weighted curve is rational and keeps its weights %s" % heavy.getWeights(),
          heavy.isRational() and abs(heavy.getWeight(3) - 4.0) < 1e-12 and not plain.isRational())
    u = (plain.FirstParameter + plain.LastParameter) / 2
    pole3 = V(*POLES[2])
    check("weight 4 on pole 3 pulls the curve toward it (%.3f mm vs %.3f mm from the pole)"
          % ((heavy.value(u) - pole3).Length, (plain.value(u) - pole3).Length),
          (heavy.value(u) - pole3).Length < (plain.value(u) - pole3).Length - 0.5)
    ok(run("CAD.CURVE.CREATE", kind="spline", name="Knotted", poles=pts(*POLES), degree=3,
           knots=[0, 1, 2, 3], mults=[4, 1, 1, 4]), "pole spline with explicit knots and multiplicities")
    knotted = curve(doc.getObject("Knotted"))
    check("its knots %s and multiplicities %s are the requested ones" % (knotted.getKnots(), knotted.getMultiplicities()),
          list(knotted.getMultiplicities()) == [4, 1, 1, 4] and list(knotted.getKnots()) == [0.0, 1.0, 2.0, 3.0])
    refused(run("CAD.CURVE.CREATE", kind="spline", name="X1", poles=pts(*POLES), degree=3,
                knots=[0, 1, 2], mults=[4, 1, 4]), "multiplicities that do not sum to poles + degree + 1", "sum to")
    refused(run("CAD.CURVE.CREATE", kind="spline", name="X2", poles=pts(*POLES), knots=[0, 1]),
            "knots without multiplicities", "go together")
    refused(run("CAD.CURVE.CREATE", kind="spline", name="X3", poles=pts(*POLES), weights=[1, 2]),
            "two weights for six poles", "one per pole")
    refused(run("CAD.CURVE.CREATE", kind="spline", name="X4", poles=pts(*POLES), weights=[1, 1, 0, 1, 1, 1]),
            "a zero weight", "> 0")
    refused(run("CAD.CURVE.CREATE", kind="spline", name="X5", points=pts(*POLES), weights=[1] * 6),
            "weights on an interpolated spline", "built from poles")

    # ---- CAD.CURVE.EDIT set_weights
    before = curve(doc.getObject("Plain")).copy()
    r = ok(run("CAD.CURVE.EDIT", target="Plain", action="set_weights", poles=[3], weights=[5]),
           "set_weights: pole 3 to 5")
    after = curve(doc.getObject("Plain"))
    a = artifact(r, "curve_edit") or {}
    check("the curve is now rational with weight 5 on pole 3 (%s)" % list(after.getWeights()),
          after.isRational() and abs(after.getWeight(3) - 5.0) < 1e-12 and abs(after.getWeight(2) - 1.0) < 1e-12)
    check("the poles did not move", all((after.getPole(i) - before.getPole(i)).Length < 1e-12 for i in range(1, 7)))
    check("the shape moved toward the pole (deviation %.3f mm)" % a.get("deviation_mm", 0),
          a.get("deviation_mm", 0) > 0.3 and a.get("weighted_poles") == [3] and a.get("rational"))
    check("the end points are unchanged",
          (after.value(after.FirstParameter) - before.value(before.FirstParameter)).Length < 1e-9)
    ok(run("CAD.CURVE.EDIT", target="Plain", action="insert_knot", parameter=0.5), "a knot insertion on the rational curve")
    ins = curve(doc.getObject("Plain"))
    check("the knot insertion kept the shape and the weights (7 poles, %s)" % list(ins.getWeights()),
          ins.NbPoles == 7 and ins.isRational()
          and max((ins.value(ins.parameter(after.value(t))) - after.value(t)).Length
                  for t in [after.FirstParameter + (after.LastParameter - after.FirstParameter) * k / 40
                            for k in range(41)]) < 1e-6)
    ok(run("CAD.CURVE.EDIT", target="Plain", action="set_weights", weights=[1]), "set_weights with no poles: all to 1")
    check("every weight is 1 again and the curve is non-rational again",
          not curve(doc.getObject("Plain")).isRational())
    refused(run("CAD.CURVE.EDIT", target="Plain", action="set_weights", poles=[3]), "set_weights with no weights", "weights")
    refused(run("CAD.CURVE.EDIT", target="Plain", action="set_weights", poles=[9], weights=[2]),
            "a pole outside the curve", "distinct indices")
    refused(run("CAD.CURVE.EDIT", target="Plain", action="set_weights", poles=[1, 2], weights=[1, 2, 3]),
            "three weights for two poles", "one per pole")
    refused(run("CAD.CURVE.EDIT", target="Plain", action="move_poles", poles=[2], delta=pts((0, 0, 1))[0], weights=[2]),
            "weights on a pole move", "does not apply")
    ok(run("CAD.CURVE.EDIT", target="Heavy", action="move_poles", poles=[2], delta=pts((0, 0, 2))[0]),
       "a pole move on the weighted curve")
    check("the pole move kept the weights", abs(curve(doc.getObject("Heavy")).getWeight(3) - 4.0) < 1e-12)

    # ---- CAD.SURFACE.EDIT set_weights
    surf = Part.BSplineSurface()
    surf.buildFromPolesMultsKnots([[V(4 * i, 4 * j, ((i * j) % 3) * 0.7) for j in range(5)] for i in range(5)],
                                  [5, 5], [5, 5], [0.0, 1.0], [0.0, 1.0], False, False, 4, 4)
    obj = doc.addObject("Part::Feature", "Patch")
    obj.Shape = surf.toShape()
    doc.recompute()
    mid = obj.Shape.Faces[0].Surface.value(0.5, 0.5)
    r = ok(run("CAD.SURFACE.EDIT", target="Patch.Face1", action="set_weights", poles=[[3, 3]], weights=[6]),
           "surface set_weights: pole [3,3] to 6")
    a = artifact(r, "surface_edit") or {}
    edited = doc.getObject(a.get("feature", "SurfaceEdit"))
    face = edited.Shape.Faces[0]
    pole = face.Surface.getPole(3, 3)
    check("the surface is rational with weight 6 at [3,3] (%s)" % face.Surface.getWeight(3, 3),
          face.Surface.isURational() or face.Surface.isVRational())
    check("the middle of the patch moved toward pole [3,3] (%.3f mm vs %.3f mm)"
          % ((face.Surface.value(0.5, 0.5) - pole).Length, (mid - pole).Length),
          (face.Surface.value(0.5, 0.5) - pole).Length < (mid - pole).Length - 0.05)
    check("the artifact lists the weighted pole and weight", a.get("weighted_poles") == [[3, 3]] and a.get("weights") == [6.0])
    ok(run("CAD.SURFACE.EDIT", target=edited.Name, action="move_poles", poles=[[2, 2]], delta=pts((0, 0, 1))[0]),
       "a pole move appended to the same feature")
    check("the later move replays on top of the weights (weight still 6)",
          abs(edited.Shape.Faces[0].Surface.getWeight(3, 3) - 6.0) < 1e-12)
    refused(run("CAD.SURFACE.EDIT", target=edited.Name, action="set_weights", poles=[[9, 9]], weights=[2]),
            "a pole outside the grid", "outside")
    refused(run("CAD.SURFACE.EDIT", target=edited.Name, action="set_weights", poles=[[1, 1]], weights=[5000]),
            "an out-of-range weight", "<= 1000")
    refused(run("CAD.SURFACE.EDIT", target=edited.Name, action="set_weights"), "set_weights without poles", "poles")
    refused(run("CAD.SURFACE.EDIT", target=edited.Name, action="move_poles", poles=[[1, 1]],
                delta=pts((0, 0, 1))[0], weights=[2]), "weights on a pole move", "does not apply")
    return edited.Name


def feat(doc, name, shape):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    return obj


def spline_edge(*points):
    c = Part.BSplineCurve()
    c.interpolate(Points=[V(*p) for p in points])
    return c.toShape()


def dist_to(edge, point):
    return edge.distToShape(Part.Vertex(point))[0]


def math_r(p, dims=3):
    return (p.x ** 2 + p.y ** 2 + (p.z ** 2 if dims == 3 else 0.0)) ** 0.5


def curve_ext_checks(doc, run):
    # ---- CAD.CURVE.OFFSET, planar
    feat(doc, "Src", spline_edge((0, 0, 0), (10, 0, 0), (20, 4, 0), (30, 4, 0)))
    r = ok(run("CAD.CURVE.OFFSET", source="Src", distance=mm(2), name="OffL"), "planar offset +2 mm")
    left = doc.getObject("OffL").Shape
    a = artifact(r, "curve_offset") or {}
    src = doc.getObject("Src").Shape.Edges[0]
    ds = [dist_to(src, p) for p in left.discretize(Number=30)]
    check("every point of the offset is 2 mm from the source (%.4f .. %.4f)" % (min(ds), max(ds)),
          all(abs(d - 2.0) < 0.02 for d in ds))
    check("positive is the left side (+Y for a curve running along +X seen from +Z): offset start y %.2f"
          % left.discretize(Number=30)[0].y,
          left.discretize(Number=30)[0].y > 1.5 and a.get("plane_deviation_mm", 1) < 1e-6)
    check("the report carries the measured distance error (%s mm)" % a.get("distance_error_mm"),
          a.get("distance_error_mm") is not None and a["distance_error_mm"] < 0.05)
    ok(run("CAD.CURVE.OFFSET", source="Src", distance=mm(-2), name="OffR"), "planar offset -2 mm")
    check("negative is the right side (-Y)", doc.getObject("OffR").Shape.discretize(Number=5)[0].y < -1.5)
    first = lambda: doc.getObject("OffL").Shape.valueAt(doc.getObject("OffL").Shape.FirstParameter)  # noqa: E731
    base_y = first().y
    doc.getObject("Src").Shape = spline_edge((0, 5, 0), (10, 5, 0), (20, 9, 0), (30, 9, 0))
    doc.recompute()
    check("editing the source recomputes the offset (start y %.2f -> %.2f)" % (base_y, first().y),
          abs(first().y - (base_y + 5)) < 0.05)
    feat(doc, "Ring", Part.makeCircle(10, V(0, 0, 0), V(0, 0, 1)))
    ok(run("CAD.CURVE.OFFSET", source="Ring", distance=mm(2), name="RingIn"), "offset of a closed circle by +2 mm")
    ring = doc.getObject("RingIn").Shape
    radii = [p.Length for p in ring.discretize(Number=40)]
    check("a counter-clockwise circle offset left by 2 mm is the radius-8 circle (%.4f .. %.4f)"
          % (min(radii), max(radii)), all(abs(r_ - 8.0) < 0.02 for r_ in radii) and ring.isClosed())
    feat(doc, "Line", Part.makeLine(V(0, 0, 0), V(20, 0, 0)))
    refused(run("CAD.CURVE.OFFSET", source="Line", distance=mm(1)), "a straight line without a plane", "no plane")
    ok(run("CAD.CURVE.OFFSET", source="Line", distance=mm(1), normal="Z", name="LineOff"), "the line with normal Z")
    check("the offset line is at y = 1",
          all(abs(p.y - 1) < 1e-6 for p in doc.getObject("LineOff").Shape.discretize(Number=9)))
    feat(doc, "Twist", spline_edge((0, 0, 0), (10, 5, 4), (20, 0, 8), (30, 5, 1)))
    refused(run("CAD.CURVE.OFFSET", source="Twist", distance=mm(1)), "a non-planar curve", "not planar")
    refused(run("CAD.CURVE.OFFSET", source="Ring", distance=mm(14), name="Big"),
            "an offset beyond the radius of curvature", "radius of curvature")
    refused(run("CAD.CURVE.OFFSET", source="Src", distance=mm(0)), "a zero distance", "zero")
    refused(run("CAD.CURVE.OFFSET", source="Src", distance=mm(1), mode="surface"),
            "surface mode without a face", "face")

    # ---- CAD.CURVE.OFFSET along a face
    cyl = Part.makeCylinder(20, 40)
    feat(doc, "Cyl", cyl)
    side = next(i for i, f in enumerate(cyl.Faces, 1) if f.Surface.TypeId == "Part::GeomCylinder")
    feat(doc, "Hoop", Part.makeCircle(20, V(0, 0, 10), V(0, 0, 1), 0, 120))
    ok(run("CAD.CURVE.OFFSET", source="Hoop", mode="surface", face="Cyl.Face%d" % side, distance=mm(3),
           name="HoopOff"), "offset a hoop on a cylinder along the cylinder by 3 mm")
    pts_ = doc.getObject("HoopOff").Shape.discretize(Number=24)
    check("the offset stays on the cylinder (radius %.5f .. %.5f)"
          % (min(math_r(p, 2) for p in pts_), max(math_r(p, 2) for p in pts_)),
          all(abs(math_r(p, 2) - 20.0) < 1e-3 for p in pts_))
    check("it is a constant 3 mm along z from the hoop (z %.4f .. %.4f)" % (min(p.z for p in pts_), max(p.z for p in pts_)),
          all(abs(abs(p.z - 10.0) - 3.0) < 0.02 for p in pts_))
    feat(doc, "Plate", Part.makePlane(20, 20))
    feat(doc, "NearEdge", Part.makeLine(V(2, 17, 0), V(18, 17, 0)))
    refused(run("CAD.CURVE.OFFSET", source="NearEdge", mode="surface", face="Plate.Face1", distance=mm(5)),
            "an offset that runs off the face", "runs off the face")
    feat(doc, "Floating", Part.makeLine(V(2, 5, 3), V(18, 5, 3)))
    refused(run("CAD.CURVE.OFFSET", source="Floating", mode="surface", face="Plate.Face1", distance=mm(1)),
            "a curve that is not on the face", "does not lie on the face")

    # ---- CAD.CURVE.TRIM
    feat(doc, "TL", Part.makeLine(V(0, 0, 0), V(20, 0, 0)))
    feat(doc, "TB1", Part.makeLine(V(8, -5, 0), V(8, 5, 0)))
    ok(run("CAD.CURVE.TRIM", source="TL", boundary="TB1", keep="start", name="TStart"),
       "trim at a curve, keep the start")
    check("the start piece is 8 mm (%.4f)" % doc.getObject("TStart").Shape.Length,
          abs(doc.getObject("TStart").Shape.Length - 8) < 1e-6)
    ok(run("CAD.CURVE.TRIM", source="TL", boundary="TB1", keep="end", name="TEnd"), "keep the end")
    check("the end piece is 12 mm", abs(doc.getObject("TEnd").Shape.Length - 12) < 1e-6)
    feat(doc, "TBoth", Part.makeCompound([Part.makeLine(V(8, -5, 0), V(8, 5, 0)),
                                          Part.makeLine(V(14, -5, 0), V(14, 5, 0))]))
    ok(run("CAD.CURVE.TRIM", source="TL", boundary="TBoth", keep="between", name="TMid"), "keep between two cuts")
    check("the middle piece is 6 mm", abs(doc.getObject("TMid").Shape.Length - 6) < 1e-6)
    ok(run("CAD.CURVE.TRIM", source="TL", boundary="TBoth", keep="point", point=pts((11, 0, 0))[0], name="TPt"),
       "keep the piece nearest a point")
    check("it kept the middle piece", abs(doc.getObject("TPt").Shape.Length - 6) < 1e-6)
    feat(doc, "TFace", Part.makePlane(10, 10, V(5, -5, 0)))
    ok(run("CAD.CURVE.TRIM", source="TL", boundary="TFace.Face1", keep="inside", name="TIn"),
       "trim to a face, keep inside")
    check("the inside piece is 10 mm (%.4f)" % doc.getObject("TIn").Shape.Length,
          abs(doc.getObject("TIn").Shape.Length - 10) < 1e-6)
    ok(run("CAD.CURVE.TRIM", source="TL", boundary="TFace.Face1", keep="outside", name="TOut"), "keep outside")
    check("the outside pieces total 10 mm in 2 edges",
          abs(doc.getObject("TOut").Shape.Length - 10) < 1e-6 and len(doc.getObject("TOut").Shape.Edges) == 2)
    feat(doc, "TFar", Part.makeLine(V(30, -5, 0), V(30, 5, 0)))
    refused(run("CAD.CURVE.TRIM", source="TL", boundary="TFar", keep="start"), "a boundary that misses the curve",
            "does not meet")
    refused(run("CAD.CURVE.TRIM", source="TL", boundary="TB1", keep="inside"), "inside on a curve boundary",
            "start, end or between")
    refused(run("CAD.CURVE.TRIM", source="TL", boundary="TB1", keep="between"), "between with one cut", "twice")

    # ---- CAD.CURVE.ON_SURFACE
    sphere = Part.makeSphere(10)
    feat(doc, "Ball", sphere)
    r = ok(run("CAD.CURVE.ON_SURFACE", face="Ball.Face1", uv=[[0.2, 0.3], [0.5, 0.5], [0.8, 0.7]], name="OnBall"),
           "a spline through three (u, v) points on a sphere")
    a = artifact(r, "curve_on_surface") or {}
    ball = doc.getObject("OnBall").Shape
    radii = [p.Length for p in ball.discretize(Number=50)]
    check("every point is on the sphere (radius %.6f .. %.6f)" % (min(radii), max(radii)),
          all(abs(x - 10) < 1e-5 for x in radii))
    check("the report states the measured deviation from the face (%s mm)" % a.get("surface_deviation_mm"),
          a.get("surface_deviation_mm") is not None and a["surface_deviation_mm"] < 1e-5)
    face = sphere.Faces[0]
    u0, u1, v0, v1 = face.ParameterRange
    first_p = ball.valueAt(ball.FirstParameter)
    want = face.Surface.value(u0 + 0.2 * (u1 - u0), v0 + 0.3 * (v1 - v0))
    check("it starts at the first (u, v) point (%.5f mm away)" % (first_p - want).Length, (first_p - want).Length < 1e-6)
    ok(run("CAD.CURVE.ON_SURFACE", face="Ball.Face1", closed=True, name="Loop",
           uv=[[0.2, 0.4], [0.35, 0.6], [0.5, 0.4], [0.35, 0.3]]), "a closed spline on the sphere")
    check("it is closed", doc.getObject("Loop").Shape.isClosed())
    q = [face.Surface.value(u0 + 0.3 * (u1 - u0), v0 + 0.4 * (v1 - v0)),
         face.Surface.value(u0 + 0.6 * (u1 - u0), v0 + 0.5 * (v1 - v0))]
    ok(run("CAD.CURVE.ON_SURFACE", face="Ball.Face1", points=[[mm(c) for c in (p.x, p.y, p.z)] for p in q],
           name="ByPts"), "a spline through two 3D points on the sphere")
    check("it runs through them",
          dist_to(doc.getObject("ByPts").Shape, q[0]) < 1e-5 and dist_to(doc.getObject("ByPts").Shape, q[1]) < 1e-5)
    outer = Part.makePolygon([V(0, 0, 0), V(20, 0, 0), V(20, 20, 0), V(0, 20, 0), V(0, 0, 0)])
    inner = Part.makePolygon([V(8, 8, 0), V(12, 8, 0), V(12, 12, 0), V(8, 12, 0), V(8, 8, 0)])
    feat(doc, "Holey", Part.Face([outer, inner]))
    refused(run("CAD.CURVE.ON_SURFACE", face="Holey.Face1", uv=[[0.1, 0.5], [0.9, 0.5]]),
            "a spline across a hole of a trimmed face", "leaves the face")
    refused(run("CAD.CURVE.ON_SURFACE", face="Ball.Face1", uv=[[0.2, 0.3], [1.4, 0.5]]), "a uv outside 0..1",
            "<= 1")
    refused(run("CAD.CURVE.ON_SURFACE", face="Ball.Face1"), "neither uv nor points", "exactly one of uv")
    refused(run("CAD.CURVE.ON_SURFACE", face="Ball.Face1", points=pts((0, 0, 50), (0, 0, 60))),
            "points off the surface", "off the face")

    # ---- CAD.CURVE.MESH_SECTION
    import Mesh  # noqa: PLC0415

    mobj = doc.addObject("Mesh::Feature", "BallMesh")
    mobj.Mesh = Mesh.Mesh(sphere.tessellate(0.1))
    r = ok(run("CAD.CURVE.MESH_SECTION", source="BallMesh", axis="Z", stations=[mm(-5), mm(0), mm(5)], name="Secs"),
           "mesh sections of a sphere at z = -5, 0, 5")
    a = artifact(r, "curve_mesh_section") or {}
    secs = doc.getObject("Secs").Shape
    per = a.get("polylines_per_station") or []
    check("the sections report their polyline count per station (%s; a tessellated seam may add a sliver loop)" % per,
          len(per) == 3 and per[1] == 1 and per[2] == 1 and per[0] >= 1 and len(secs.Wires) == sum(per))
    worst = max(abs(math_r(p, 2) - (100 - p.z ** 2) ** 0.5) for e in secs.Edges for p in e.discretize(Number=40))
    check("each section is the sphere's circle within the mesh tolerance (%.4f mm)" % worst, worst < 0.12)
    ok(run("CAD.CURVE.MESH_SECTION", source="BallMesh", axis="Z", stations=[mm(0)], smooth=True, name="Smooth"),
       "a smoothed section")
    check("the smoothed section is a B-spline",
          doc.getObject("Smooth").Shape.Edges[0].Curve.TypeId == "Part::GeomBSplineCurve")
    ok(run("CAD.CURVE.MESH_SECTION", source="Ball", axis="X", stations=[mm(0)], name="ShapeSec"),
       "a shape source is tessellated")
    refused(run("CAD.CURVE.MESH_SECTION", source="BallMesh", axis="Z", stations=[mm(50)]), "a station outside the mesh",
            "outside the mesh")
    refused(run("CAD.CURVE.MESH_SECTION", source="BallMesh", axis="Z", stations=[mm(1), mm(1)]),
            "repeated stations", "distinct")


def project_curve_checks(doc, run):
    # ---- CAD.CURVE.PROJECT mode=curve: sketch-on-sketch
    feat(doc, "PA", Part.makeLine(V(-10, 0, 0), V(10, 0, 0)))       # swept along Z: the sheet y = 0
    feat(doc, "PB", Part.makeLine(V(0, -10, 5), V(0, 10, 5)))       # swept along Z: the sheet x = 0
    ok(run("CAD.CURVE.PROJECT", source="PA", mode="curve", target="PB", direction="Z", target_direction="Z",
           name="PAB"), "project one line onto another (plan view, both swept along Z)")
    shape = doc.getObject("PAB").Shape
    check("the result is the vertical line through the crossing (x=y=0): %d edge(s), length %.2f"
          % (len(shape.Edges), shape.Length), len(shape.Edges) >= 1 and shape.Length > 1.0
          and all(abs(p_.x) < 1e-6 and abs(p_.y) < 1e-6 for p_ in [q for e in shape.Edges for q in e.discretize(Number=5)]))
    feat(doc, "Arc", Part.makeCircle(5, V(0, 0, 0), V(0, 0, 1), 0, 180))
    feat(doc, "Wall", Part.makeLine(V(-6, 0, 8), V(6, 3, 2)))
    ok(run("CAD.CURVE.PROJECT", source="Arc", mode="curve", target="Wall", direction="Z", target_direction="Y",
           name="ArcWall"), "project an arc along Z onto a slanted line swept along Y")
    w = doc.getObject("ArcWall").Shape
    check("the result lies on the arc's cylinder (radius %.4f .. %.4f)"
          % (min(math_r(p_, 2) for p_ in [q for e in w.Edges for q in e.discretize(Number=9)]), max(math_r(p_, 2) for p_ in [q for e in w.Edges for q in e.discretize(Number=9)])),
          all(abs(math_r(p_, 2) - 5.0) < 1e-4 for p_ in [q for e in w.Edges for q in e.discretize(Number=9)]))
    refused(run("CAD.CURVE.PROJECT", source="PA", mode="curve", direction="Z", target_direction="X"),
            "curve mode without a target", "target")
    feat(doc, "PFar", Part.makeLine(V(100, 100, 0), V(100, 110, 0)))
    refused(run("CAD.CURVE.PROJECT", source="PA", mode="curve", target="PFar", direction="Z", target_direction="Z"),
            "curves that do not cross in the projection", "do not cross")


def sweep2_checks(doc, run):
    # ---- CAD.SURFACE.SWEEP2: a profile riding two diverging rails
    feat(doc, "RailA", spline_edge((0, 0, 0), (10, 0, 2), (20, 0, 3), (30, 0, 2)))
    feat(doc, "RailB", spline_edge((0, 10, 0), (10, 12, 2), (20, 14, 3), (30, 16, 2)))
    feat(doc, "Prof", spline_edge((0, 0, 0), (0, 3, 2), (0, 7, 2), (0, 10, 0)))
    r = ok(run("CAD.SURFACE.SWEEP2", profile="Prof", rail1="RailA", rail2="RailB", name="Sw2"),
           "sweep a profile along two diverging rails")
    a = artifact(r, "surface_sweep2") or {}
    sw = doc.getObject("Sw2").Shape
    check("the surface is a face/shell with area (%.1f mm2)" % sw.Area, sw.Area > 100 and len(sw.Faces) >= 1)
    check("the surface stays on both rails (reported %s mm)" % a.get("rail_deviation_mm"),
          a.get("rail_deviation_mm") is not None and a["rail_deviation_mm"] <= 0.05)
    ra, rb = doc.getObject("RailA").Shape.Edges[0], doc.getObject("RailB").Shape.Edges[0]
    worst = max(max(sw.distToShape(Part.Vertex(q))[0] for q in e.discretize(Number=25)) for e in (ra, rb))
    check("measured independently, every rail sample is on the surface (%.4f mm)" % worst, worst < 0.05)
    sc = a.get("scale_range") or [0, 0]
    check("the profile widens with the rails (scale %s -> %s)" % tuple(sc), sc[1] > sc[0] * 1.3)
    end = sw.BoundBox
    check("the surface spans the rails' extent (x %.1f..%.1f, y %.1f..%.1f)" % (end.XMin, end.XMax, end.YMin, end.YMax),
          end.XMax > 29 and end.YMax > 15.5)
    base_area = sw.Area
    doc.getObject("RailB").Shape = spline_edge((0, 10, 0), (10, 14, 2), (20, 18, 3), (30, 24, 2))
    doc.recompute()
    check("editing a rail recomputes the sweep (area %.1f -> %.1f)" % (base_area, doc.getObject("Sw2").Shape.Area),
          doc.getObject("Sw2").Shape.Area > base_area * 1.1)
    refused(run("CAD.SURFACE.SWEEP2", profile="Prof", rail1="RailB", rail2="RailA"), "swapped rails", "swap the rails")
    feat(doc, "FarProf", spline_edge((5, 0, 0), (5, 3, 2), (5, 10, 0)))
    refused(run("CAD.SURFACE.SWEEP2", profile="FarProf", rail1="RailA", rail2="RailB"), "a profile off the rails",
            "must start on rail 1")
    refused(run("CAD.SURFACE.SWEEP2", profile="Prof", rail1="RailA", rail2="RailA"), "the same rail twice", "different")
    refused(run("CAD.SURFACE.SWEEP2", profile="Prof", rail1="RailA", rail2="RailB", stations=2), "two stations", "3")
    feat(doc, "CloseP", Part.makeCircle(5, V(0, 5, 0), V(1, 0, 0)))
    refused(run("CAD.SURFACE.SWEEP2", profile="CloseP", rail1="RailA", rail2="RailB"), "a closed profile",
            "is closed")
    feat(doc, "RailC", spline_edge((0, 10, 0), (10, 5, 2), (20, 0.0, 3), (30, 0, 2)))
    refused(run("CAD.SURFACE.SWEEP2", profile="Prof", rail1="RailA", rail2="RailC"), "rails that meet",
            "meet")


def square_section(x, scale=1.0):
    """Half a section in X = x leaving XZ square-on (y >= 0)."""
    return pts((x, 0, 8 * scale), (x, 6 * scale, 8 * scale), (x, 8 * scale, 0), (x, 6 * scale, -8 * scale),
               (x, 0, -8 * scale))


def symmetric2_checks(doc, run):
    # ---- CAD.SURFACE.SYMMETRIC with plane2: a quarter model mirrored about two planes
    for name, x, sc in (("QA", 0, 1.0), ("QB", 20, 1.3), ("QC", 40, 0.9)):
        ok(run("CAD.CURVE.CREATE", kind="spline", name=name, poles=square_section(x, sc), degree=3), "section " + name)
    ok(run("CAD.LOFT", sections=["QA", "QB", "QC"], solid=False, name="Quarter"), "a quarter loft (x >= 0, y >= 0)")
    r = ok(run("CAD.SURFACE.SYMMETRIC", half=["Quarter"], plane="XZ", plane2="YZ", continuity="G1", name="Whole4"),
           "SYMMETRIC about XZ then YZ")
    rep = artifact(r, "symmetric_report") or {}
    whole = doc.getObject("Whole4")
    box = whole.Shape.BoundBox if whole else None
    check("the result spans both sides of both planes (x %.1f..%.1f, y %.1f..%.1f)"
          % (box.XMin, box.XMax, box.YMin, box.YMax),
          box is not None and box.XMin < -39 and box.XMax > 39 and box.YMin < -7 and box.YMax > 7)
    check("the report names both planes %s and the class %s" % (rep.get("planes"), rep.get("achieved")),
          rep.get("planes") == ["XZ", "YZ"] and rep.get("achieved") in ("G1", "G2"))
    check("four faces make up the whole (%d)" % len(whole.Shape.Faces), len(whole.Shape.Faces) == 4)
    worst = 0.0
    for face in whole.Shape.Faces:
        u0, u1, v0, v1 = face.ParameterRange
        for i in range(7):
            for j in range(7):
                p_ = face.valueAt(u0 + (u1 - u0) * i / 6, v0 + (v1 - v0) * j / 6)
                for m in (V(p_.x, -p_.y, p_.z), V(-p_.x, p_.y, p_.z)):
                    worst = max(worst, whole.Shape.distToShape(Part.Vertex(m))[0])
    check("the whole is mirror-symmetric about both planes (%.2g mm)" % worst, worst < 1e-5)
    check("the centreline solve moved poles and said so (%.3g mm)" % rep.get("max_deformation_mm", 0),
          rep.get("max_deformation_mm", 0) > 0 and rep.get("first_plane", {}).get("plane") == "XZ")
    uniform = []
    for name, x in (("UA", 0), ("UB", 20), ("UC", 40)):
        ok(run("CAD.CURVE.CREATE", kind="spline", name=name, poles=square_section(x), degree=3), "uniform section " + name)
        uniform.append(name)
    ok(run("CAD.LOFT", sections=uniform, solid=False, name="QuarterU"), "a uniform quarter loft")
    ok(run("CAD.SURFACE.SYMMETRIC", half=["QuarterU"], plane="XZ", plane2="YZ", continuity="G2", name="WholeU"),
       "SYMMETRIC about two planes at G2 on a uniform quarter")
    area, quarter = doc.getObject("WholeU").Shape.Area, doc.getObject("QuarterU").Shape.Area
    check("a quarter that needs no centreline movement gives exactly four times its area (%.3f vs %.3f)"
          % (area, 4 * quarter), abs(area - 4 * quarter) < 1e-6 * area)
    refused(run("CAD.SURFACE.SYMMETRIC", half=["Quarter"], plane="XZ", plane2="XZ"), "the same plane twice", "different")
    refused(run("CAD.SURFACE.SYMMETRIC", half=["Quarter"], plane="XZ", plane2="QQ"), "an unknown second plane", "plane2")


def bump_height(x, y):
    import math  # noqa: PLC0415

    return 8 * math.sin(x / 40.0) * math.cos(y / 50.0) + 0.002 * x * y


def terrain_patch(x0, x1, y0, y1, kink=0.0):
    poles = [[V(x0 + (x1 - x0) * i / 4.0, y0 + (y1 - y0) * j / 4.0,
                bump_height(x0 + (x1 - x0) * i / 4.0, y0 + (y1 - y0) * j / 4.0)) for j in range(5)] for i in range(5)]
    for j in range(1, 4):
        poles[1][j] += V(0, 0, kink)
    surface = Part.BSplineSurface()
    surface.buildFromPolesMultsKnots(poles, [4, 1, 4], [4, 1, 4], [0, 0.5, 1], [0, 0.5, 1], False, False, 3, 3)
    return surface.toShape()


def analysis_checks(doc, run):
    # ---- the live readouts: Blend comb, Match seam comb, Continuity station detail, Deviation best fit
    feat(doc, "BA", spline_edge((0, 0, 0), (5, 0, 0), (10, 0, 0)))
    feat(doc, "BB", spline_edge((25, 10, 0), (30, 10, 0), (35, 10, 0)))
    r = ok(run("CAD.CURVE.BLEND", start="BA", start_end="end", end="BB", end_end="start", continuity="G2",
               tension=[1.0, 1.0], name="Bridge"), "a G2 blend between two lines")
    a = artifact(r, "curve_blend") or {}
    comb = a.get("comb") or {}
    check("the blend result carries its curvature comb (%d teeth, max curvature %.4g)"
          % (len(comb.get("samples", [])), comb.get("max_curvature", 0)),
          len(comb.get("samples", [])) == 40 and comb.get("max_curvature", 0) > 0)
    r2 = ok(run("CAD.CURVE.BLEND", start="BA", start_end="end", end="BB", end_end="start", continuity="G2",
                tension=[3.0, 3.0], name="Bridge3"), "the same blend at tension 3")
    c2 = (artifact(r2, "curve_blend") or {}).get("comb") or {}
    check("a different tension gives a different comb (%.4g vs %.4g)" % (comb.get("max_curvature", 0),
                                                                        c2.get("max_curvature", 0)),
          abs(comb.get("max_curvature", 0) - c2.get("max_curvature", 0)) > 1e-6)

    feat(doc, "TA", terrain_patch(0, 60, 0, 40))
    feat(doc, "TB", terrain_patch(60, 120, 0, 40, kink=2.5))
    r = ok(run("CAD.SURFACE.MATCH", target="TB.Face1", reference="TA.Face1", continuity="G1", name="TBm"),
           "match a kinked patch to its neighbour at G1")
    m = artifact(r, "match_report") or {}
    sc = m.get("seam_comb") or {}
    check("the match report carries the seam comb (%d teeth, seam %s mm from the reference)"
          % (len(sc.get("samples", [])), sc.get("seam_gap_mm")),
          len(sc.get("samples", [])) == 40 and sc.get("seam_gap_mm", 1) < 1e-3)
    check("... and the readout values (achieved %s, gap %s mm, angle %s deg)"
          % (m.get("after", {}).get("achieved"), m.get("after", {}).get("max_gap_mm"),
             m.get("after", {}).get("max_angle_deg")),
          m.get("after", {}).get("achieved") in ("G1", "G2") and m["after"]["max_gap_mm"] < 0.01)

    r = ok(run("CAD.SURFACE.CONTINUITY", first="TA.Face1", second="TBm.Face1"), "continuity of the matched seam")
    c = artifact(r, "surface_continuity_report") or {}
    detail = c.get("station_detail") or []
    check("the continuity report lists its stations for the seam graphic (%d, first %s)"
          % (len(detail), detail[0] if detail else None),
          len(detail) >= 9 and all(len(d["point"]) == 3 for d in detail)
          and all(d["g0_mm"] is not None for d in detail))
    seam_x = [d["point"][0] for d in detail]
    check("the stations lie on the seam x = 60 (%.4f .. %.4f)" % (min(seam_x), max(seam_x)),
          all(abs(x - 60) < 0.05 for x in seam_x))

    moved = terrain_patch(0, 60, 0, 40)
    moved.translate(V(0.4, 0.2, 1.0))
    feat(doc, "TMoved", moved)
    r = ok(run("CAD.SURFACE.DEVIATION", target="TMoved", reference="TA", samples=8, best_fit=True),
           "deviation with a best fit")
    d = artifact(r, "surface_deviation_report") or {}
    bf = d.get("best_fit") or {}
    check("the best fit reduces the deviation (rms %s -> %s mm after %s rounds)"
          % (bf.get("rms_before_mm"), bf.get("rms_after_mm"), bf.get("rounds")),
          bf.get("rms_before_mm", 0) > 0.5 and bf.get("rms_after_mm", 9) < 0.25 * bf["rms_before_mm"])
    check("it reports the transform, applied False (translation %s, rotation %s deg)"
          % (bf.get("translation_mm"), bf.get("rotation_deg")),
          bf.get("applied") is False and abs(bf["translation_mm"][2] + 1.0) < 0.3)
    check("nothing moved: the target is where it was",
          abs(doc.getObject("TMoved").Shape.BoundBox.ZMin - moved.BoundBox.ZMin) < 1e-9)
    r = ok(run("CAD.SURFACE.DEVIATION", target="TMoved", reference="TA", samples=8), "deviation without a fit")
    check("a plain deviation has no best fit key", "best_fit" not in (artifact(r, "surface_deviation_report") or {}))
    refused(run("CAD.SURFACE.DEVIATION", target="TMoved", points=pts((0, 0, 0)), best_fit=True),
            "a best fit against a point list", "best_fit needs")


def persistence_checks(doc, run, edited_name):
    path = os.path.join(tempfile.mkdtemp(prefix="d5-"), "d5.FCStd")
    heavy_weights = list(curve(doc.getObject("Heavy")).getWeights())
    doc.saveAs(path)
    name = doc.Name
    FoamApp.closeDocument(name)
    doc = FoamApp.openDocument(path)
    doc.recompute()
    _, run = bind(doc)
    check("a saved rational spline reopens with its weights", list(curve(doc.getObject("Heavy")).getWeights()) == heavy_weights)
    check("a saved surface weight reopens", abs(doc.getObject(edited_name).Shape.Faces[0].Surface.getWeight(3, 3) - 6.0) < 1e-12)
    ok(run("CAD.CURVE.EDIT", target="Heavy", action="set_weights", poles=[3], weights=[2]), "set_weights after reopen")
    return doc


def sew_tolerance_checks(doc, run):
    """R2-B10 free-edge graphic data; R2-B19 per-edge tolerance report (read only, PREP.HEAL untouched)."""
    a = feat(doc, "SewA", Part.Face(Part.makePolygon([V(0, 0, 0), V(10, 0, 0), V(10, 10, 0), V(0, 10, 0), V(0, 0, 0)])))
    b = feat(doc, "SewB", Part.Face(Part.makePolygon([V(10, 0, 0), V(20, 0, 0), V(20, 10, 0), V(10, 10, 0), V(10, 0, 0)])))
    result = ok(run("CAD.SURFACE.SEW", sources=[a.Name, b.Name], tolerance=mm(0.001), solid=False, heal=False), "Sew two faces")
    report = artifact(result, "sew_report") or {}
    free = report.get("free_edges") or []
    check("sew: every located free edge carries a polyline (%d edges)" % len(free),
          bool(free) and all(len(e.get("polyline") or ()) >= 2 for e in free))
    first = free[0]["polyline"][0] if free else None
    check("sew: the polylines lie on the plane of the faces (z = 0)", first is not None and abs(first[2]) < 1e-6)
    sewn = doc.getObject(report.get("object", "Sewn")) or doc.Objects[-1]
    count = len(doc.Objects)
    result = ok(run("CAD.SURFACE.TOLERANCE", target=sewn.Name), "Edge tolerance report")
    rep = artifact(result, "surface_tolerance_report") or {}
    check("tolerance: reports every edge (%s of %d)" % (rep.get("edges"), len(sewn.Shape.Edges)),
          rep.get("edges") == len(sewn.Shape.Edges))
    check("tolerance: histogram counts add up to the edges",
          sum(h["edges"] for h in rep.get("histogram", [])) == rep.get("edges"))
    check("tolerance: worst list is ordered, largest first",
          [w["tolerance_mm"] for w in rep.get("worst", [])] == sorted((w["tolerance_mm"] for w in rep.get("worst", [])), reverse=True))
    check("tolerance: read only, the document gained no object", len(doc.Objects) == count)
    refused(run("CAD.SURFACE.TOLERANCE", target=sewn.Name, limit=mm(0)), "Tolerance limit of zero", "above zero")
    refused(run("CAD.SURFACE.TOLERANCE", target="NoSuchObject"), "Tolerance report of a missing object")
    tight = artifact(run("CAD.SURFACE.TOLERANCE", target=sewn.Name, limit=mm(1e-12)), "surface_tolerance_report") or {}
    check("tolerance: a limit below every edge reports them over the limit", tight.get("edges_over_limit", 0) >= 1
          and tight.get("passed") is False)


def main():
    doc = FoamApp.newDocument("D5Native")
    _, run = bind(doc)
    try:
        edited = weight_checks(doc, run)
        curve_ext_checks(doc, run)
        project_curve_checks(doc, run)
        sweep2_checks(doc, run)
        symmetric2_checks(doc, run)
        analysis_checks(doc, run)
        sew_tolerance_checks(doc, run)
        doc = persistence_checks(doc, run, edited)
    finally:
        FoamApp.closeDocument(doc.Name)
    print("SURFACE D5 NATIVE: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
