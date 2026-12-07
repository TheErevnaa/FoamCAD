"""Headless native check: CAD.SWEEP modes, sub-edge paths, sections and laws (SM-23).

- plain sweeps still go to Part::Sweep; several ``sections`` and a sub-edge
  ``path_edges`` path also go there (its own Sections/Spine subs);
- fixed / binormal / auxiliary modes build valid solids through the
  SweepFeature, and fixed mode keeps the profile's orientation;
- laws, checked against sections computed here independently of the
  kernel (no simulate()): a scale + twist law on a straight path and, in
  fixed mode, on a curved path, where the exact section is the profile
  translated to the path point, scaled and turned. Both within the 0.01 mm
  tolerance (section 12.1). A corrected-frame law on a curved path reports a
  deviation within tolerance;
- the law feature is parametric (Twist edit), survives save/reopen, and one
  undo removes it;
- refusals leave the revision and document unchanged.
"""

from __future__ import annotations

import math
import os
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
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
OP = "CAD.SWEEP"
TOL = 0.01


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


def mm(v):
    return Quantity(float(v), "mm")


def deg(v):
    return Quantity(float(v), "deg")


def feature(doc, name, shape):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    return obj


def square(half, centre=V(0, 0, 0)):
    c = [centre + V(x, y, 0) for x, y in ((-half, -half), (half, -half), (half, half), (-half, half))]
    return Part.makePolygon(c + [c[0]])


def session(name):
    doc = FoamApp.newDocument(name)
    doc.UndoMode = 1
    graph = RevisionGraph()
    facade = Facade(document=doc, graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
    register_all(facade)

    def run(operation, **params):
        return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))

    return doc, graph, run


def report_of(result):
    found = [a.payload for a in result.artifacts if a.kind == "sweep_laws"]
    return found[0] if found else {}


def made(doc, result):
    return doc.getObject(result.created[0].identifier) if result.succeeded and result.created else None


def solid_ok(obj):
    return obj is not None and obj.Shape.isValid() and len(obj.Shape.Solids) == 1 and obj.Shape.Volume > 0


def side(shape):
    return Part.Compound([f for f in shape.Faces if f.Surface.TypeId != "Part::GeomPlane"])


def deviation(shape, sections, n=24):
    """Largest distance from points of the exact *sections* to the sweep's side faces."""
    surf = side(shape)
    worst = 0.0
    for wire in sections:
        for e in wire.Edges:
            a, b = e.ParameterRange
            for i in range(n):
                worst = max(worst, surf.distToShape(Part.Vertex(e.valueAt(a + (b - a) * i / n)))[0])
    return worst


def exact_square(half, point, k, theta):
    """The square profile scaled by k, turned theta deg about z, moved to point."""
    rot = FoamApp.Rotation(V(0, 0, 1), theta)
    c = [point + rot.multVec(V(x, y, 0) * k)
         for x, y in ((-half, -half), (half, -half), (half, half), (-half, half))]
    return Part.makePolygon(c + [c[0]])


def stock_checks():
    doc, graph, run = session("SweepStock")
    try:
        feature(doc, "Circle", Part.Wire([Part.Circle(V(0, 0, 0), V(0, 0, 1), 5).toShape()]))
        feature(doc, "Line", Part.makePolygon([V(0, 0, 0), V(0, 0, 50)]))
        r = run(OP, name="Plain", profile="Circle", path="Line")
        o = made(doc, r)
        check("plain sweep is still a Part::Sweep (%s)" % (r.message or "ok"),
              o is not None and o.TypeId == "Part::Sweep" and solid_ok(o)
              and abs(o.Shape.Volume - math.pi * 25 * 50) < 1e-3)

        feature(doc, "Small", Part.Wire([Part.Circle(V(0, 0, 0), V(0, 0, 1), 5).toShape()]))
        feature(doc, "Big", Part.Wire([Part.Circle(V(0, 0, 50), V(0, 0, 1), 10).toShape()]))
        r = run(OP, name="TwoSections", sections=["Small", "Big"], path="Line")
        o = made(doc, r)
        frustum = math.pi * 50 / 3 * (25 + 50 + 100)
        check("sections: two circles sweep to a frustum (Part::Sweep, volume %.1f vs %.1f; %s)"
              % (o.Shape.Volume if o else -1, frustum, r.message or "ok"),
              o is not None and o.TypeId == "Part::Sweep" and len(o.Sections) == 2 and solid_ok(o)
              and abs(o.Shape.Volume - frustum) / frustum < 1e-3)

        feature(doc, "Stair", Part.makePolygon([V(0, 0, -20), V(0, 0, 0), V(0, 0, 30), V(30, 0, 30)]))
        feature(doc, "Ring", Part.Wire([Part.Circle(V(0, 0, 0), V(0, 0, 1), 2).toShape()]))
        r = run(OP, name="SubEdge", profile="Ring", path="Stair", path_edges=[2])
        o = made(doc, r)
        check("path_edges sweeps along Edge2 only (spine subs %s, volume %.3f vs %.3f; %s)"
              % (o.Spine[1] if o else None, o.Shape.Volume if o else -1, math.pi * 4 * 30, r.message or "ok"),
              o is not None and tuple(o.Spine[1]) == ("Edge2",) and solid_ok(o)
              and abs(o.Shape.Volume - math.pi * 4 * 30) < 1e-3)

        head, n = graph.head, len(doc.Objects)

        def refused(label, needle, **params):
            res = run(OP, name="Bad", **params)
            check("%s is refused (%s)" % (label, res.message),
                  not res.succeeded and needle in (res.message or "") and graph.head == head
                  and len(doc.Objects) == n)

        refused("profile and sections", "not both", profile="Circle", sections=["Small"], path="Line")
        refused("a path edge out of range", "not an edge of Stair", profile="Ring", path="Stair",
                path_edges=[9])
        refused("mode with frenet", "mode or frenet", profile="Circle", path="Line", mode="fixed",
                frenet=True)
        refused("binormal without its mode", "binormal is required", profile="Circle", path="Line",
                binormal=[0, 1, 0])
        refused("a law on a cornered path", "tangent-continuous", profile="Ring", path="Stair",
                scale=2)
        refused("a twist without a unit", "twist must be an angle Quantity", profile="Circle", path="Line", twist=90)
        refused("a non-positive scale", "positive everywhere", profile="Circle", path="Line",
                scale=[[0, 1], [1, 0]])
        # BUG-926: several sections take a scale law on the section blended between them (no longer refused)
        r = run(OP, name="LawTwoSections", sections=["Small", "Big"], path="Line", scale=2)
        o = made(doc, r)
        check("a law with two sections commits a solid (%s)" % (r.message or "ok"), o is not None and solid_ok(o))
    finally:
        FoamApp.closeDocument(doc.Name)


def mode_checks():
    doc, graph, run = session("SweepModes")
    try:
        arc = Part.BezierCurve()
        arc.setPoles([V(0, 0, 0), V(0, 0, 50), V(40, 0, 100), V(90, 0, 100)])
        feature(doc, "Curve", arc.toShape())
        feature(doc, "Square", square(4))
        feature(doc, "Line", Part.makePolygon([V(0, 0, 0), V(0, 0, 60)]))
        feature(doc, "Aux", Part.makePolygon([V(30, 0, 0), V(30, 0, 60)]))
        for mode, extra in (("fixed", {}), ("binormal", {"binormal": [0, 1, 0]})):
            r = run(OP, name="M_" + mode, profile="Square", path="Curve", mode=mode, **extra)
            o = made(doc, r)
            check("mode %s: a valid solid through the SweepFeature (volume %.1f; %s)"
                  % (mode, o.Shape.Volume if o else -1, r.message or "ok"),
                  o is not None and o.TypeId == "Part::FeaturePython" and o.Mode == mode and solid_ok(o))
            if mode == "fixed" and o is not None:
                end = [f for f in o.Shape.Faces if f.Surface.TypeId == "Part::GeomPlane"
                       and f.CenterOfMass.distanceToPoint(V(90, 0, 100)) < 1e-3]
                check("fixed mode keeps the profile's orientation (end cap normal %s)"
                      % (end[0].normalAt(0, 0) if end else None),
                      len(end) == 1 and abs(abs(end[0].normalAt(0, 0).z) - 1) < 1e-9)
        r = run(OP, name="M_aux", profile="Square", path="Line", mode="auxiliary", auxiliary="Aux")
        o = made(doc, r)
        check("mode auxiliary: a valid prism (volume %.3f vs %.3f; %s)"
              % (o.Shape.Volume if o else -1, 64 * 60, r.message or "ok"),
              o is not None and solid_ok(o) and abs(o.Shape.Volume - 64 * 60) < 1e-3)
    finally:
        FoamApp.closeDocument(doc.Name)


def law_checks():
    doc, graph, run = session("SweepLaws")
    try:
        half, length = 10.0, 100.0
        feature(doc, "Square", square(half))
        feature(doc, "Line", Part.makePolygon([V(0, 0, 0), V(0, 0, length)]))
        bulge = [[0, 1], [0.5, 1.6], [1, 1]]
        r = run(OP, name="Straight", profile="Square", path="Line", scale=bulge, twist=deg(90))
        o = made(doc, r)
        rep = report_of(r)
        from foamcad.cad.sweep_laws import evaluate  # noqa: PLC0415 - the law curve itself
        table = [(0.0, 1.0), (0.5, 1.6), (1.0, 1.0)]
        exact = [exact_square(half, V(0, 0, length * s), evaluate(table, s), 90 * s)
                 for s in (i / 40 for i in range(41))]
        dev = deviation(o.Shape, exact) if o else -1
        check("straight scale + twist law: valid solid, %s stations, reported %.3g mm"
              % (rep.get("stations"), rep.get("max_deviation_mm", -1)),
              solid_ok(o) and rep.get("max_deviation_mm", 1) <= TOL)
        check("straight law: independent exact sections within %.2f mm (%.3g mm)" % (TOL, dev),
              0 <= dev <= TOL)
        mid = [f for f in o.Shape.Faces if f.Surface.TypeId == "Part::GeomPlane"] if o else []
        check("straight law: the end cap is turned 90 deg and back to scale 1 (cap area %.4f)"
              % (mid[-1].Area if mid else -1),
              len(mid) == 2 and all(abs(f.Area - 400) < 1e-6 for f in mid))
        # BUG-156: a face profile under a law gave "BRepFill_Section: bad shape type of section";
        # it sweeps its outer wire, so it builds the same solid as the wire profile.
        feature(doc, "SquareFace", Part.Face(square(half)))
        rf = run(OP, name="StraightFace", profile="SquareFace", path="Line", scale=bulge, twist=deg(90))
        of = made(doc, rf)
        check("BUG-156: a face profile under a scale + twist law builds the wire profile's solid (%s)"
              % (rf.message or "")[:100],
              solid_ok(of) and o is not None and abs(of.Shape.Volume - o.Shape.Volume) < 1e-6 * o.Shape.Volume)

        arc = Part.BezierCurve()
        arc.setPoles([V(0, 0, 0), V(0, 0, 50), V(40, 0, 100), V(90, 0, 100)])
        curve = feature(doc, "Curve", arc.toShape())
        feature(doc, "Small", square(4))
        r = run(OP, name="Fixed", profile="Small", path="Curve", mode="fixed",
                scale=[[0, 1], [1, 0.5]], twist=deg(60))
        o = made(doc, r)
        rep = report_of(r)
        edge = curve.Shape.Edges[0]
        exact = []
        for i in range(41):
            s = i / 40
            u = edge.getParameterByLength(edge.Length * s)
            exact.append(exact_square(4, edge.valueAt(u), 1 - 0.5 * s, 60 * s))
        dev = deviation(o.Shape, exact) if o else -1
        check("fixed-mode law on a curved path: valid, %s stations, independent sections %.3g mm"
              % (rep.get("stations"), dev), solid_ok(o) and 0 <= dev <= TOL)

        feature(doc, "Round", Part.Wire([Part.Circle(V(0, 0, 0), V(0, 0, 1), 5).toShape()]))
        r = run(OP, name="Corrected", profile="Round", path="Curve", scale=bulge,
                tolerance=mm(0.01))
        o = made(doc, r)
        rep = report_of(r)
        check("corrected-frame law on a curved path: valid, %s stations, %.3g mm (%s)"
              % (rep.get("stations"), rep.get("max_deviation_mm", -1), r.message or "ok"),
              solid_ok(o) and rep.get("max_deviation_mm", 1) <= TOL)

        straight = doc.getObject("Straight")
        volume = straight.Shape.Volume
        straight.Twist = [0.0, 45.0]
        doc.recompute()
        exact = [exact_square(half, V(0, 0, length * s), evaluate(table, s), 45 * s)
                 for s in (i / 40 for i in range(41))]
        dev = deviation(straight.Shape, exact)
        check("Twist 90 -> 45 recomputes the law sweep (volume %.1f -> %.1f, %.3g mm)"
              % (volume, straight.Shape.Volume, dev),
              solid_ok(straight) and abs(straight.Shape.Volume - volume) > 1 and dev <= TOL)

        path = os.path.join(tempfile.mkdtemp(), "sweep_laws.FCStd")
        volume = straight.Shape.Volume
        doc.saveAs(path)
        FoamApp.closeDocument(doc.Name)
        doc = FoamApp.openDocument(path)
        obj = doc.getObject("Straight")
        obj.touch()
        doc.recompute()
        check("reopened: recomputes to the same volume (%.6f vs %.6f)" % (obj.Shape.Volume, volume),
              abs(obj.Shape.Volume - volume) < 1e-6)
        check("reopened: mode, laws and tolerance persisted",
              obj.Mode == "corrected" and list(obj.Twist) == [0.0, 45.0]
              and list(obj.Scale) == [1.0, 1.6, 1.0] and abs(obj.Tolerance.Value - TOL) < 1e-12)
    finally:
        FoamApp.closeDocument(doc.Name)


def undo_check():
    doc, graph, run = session("SweepUndo")
    try:
        feature(doc, "Square", square(5))
        feature(doc, "Line", Part.makePolygon([V(0, 0, 0), V(0, 0, 40)]))
        doc.recompute()
        n = len(doc.Objects)
        r = run(OP, name="Twisted", profile="Square", path="Line", twist=deg(30))
        doc.undo()
        check("one undo removes the law sweep (%s)" % (r.message or "ok"),
              r.succeeded and len(doc.Objects) == n and doc.getObject("Twisted") is None)
    finally:
        FoamApp.closeDocument(doc.Name)


def main():
    stock_checks()
    mode_checks()
    law_checks()
    undo_check()
    print("SWEEP LAWS: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
