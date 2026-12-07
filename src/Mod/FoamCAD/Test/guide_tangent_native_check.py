"""Headless native check: a guided loft / Gordon network tangent to a face along a guide (BUG-1050).

Run: FoamCADCmd Test/guide_tangent_native_check.py (rebuild first; reads foamcad from build/release).

Network: z = (x/100)^2 * (5 + 3 sin(pi y / 20)) on x 0..100, profiles at y = 0, 40, 80, 120 (a
multiple of 20, where the sine is 0, so the profiles are plain parabolas that leave x = 0 in the
plane z = 0), guides at x = 0, 50, 100. Between the profile stations the guides at x = 50 and
100 swing by up to 3 mm, so a Gordon surface without a cross-derivative condition tilts at x = 0
there. A planar face F (x -100..0, y -10..130, z = 0) is the face to leave tangent to.

- CAD.SURFACE.NETWORK and CAD.LOFT (guides) with guide_tangents on the guide at x = 0: the
  surface normal along that guide stays within 1 deg of F's normal (the report agrees), better
  than the same network without the condition; every profile and guide still lies on the
  surface within 0.01 mm;
- the feature is parametric: a recompute keeps the tangency, and the stored properties exist;
- refusals leave the revision unchanged: an interior guide, a missing face, a weight of 0,
  guide_tangents on a plain loft and on a boundary fill.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad.handlers import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0
V = FoamApp.Vector
YS = (0, 40, 80, 120)
XS = (0, 50, 100)
ANGLE_LIMIT_DEG = 1.0


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


def zf(x, y):
    return (x / 100.0) ** 2 * (5.0 + 3.0 * math.sin(math.pi * y / 20.0))


def spline(points):
    c = Part.BSplineCurve()
    c.interpolate(points)
    return c.toShape()


def session(name):
    doc = FoamApp.newDocument(name)
    doc.UndoMode = 1
    graph = RevisionGraph()
    facade = Facade(document=doc, graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
    register_all(facade)

    def run(operation, **params):
        return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))

    return doc, graph, run


def feature(doc, name, shape):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    return obj


def build_scene(doc):
    for y in YS:
        feature(doc, "P%d" % y, spline([V(x, y, zf(x, y)) for x in [100 * k / 16 for k in range(17)]]))
    for x in XS:
        feature(doc, "G%d" % x, spline([V(x, y, zf(x, y)) for y in [120 * k / 48 for k in range(49)]]))
    feature(doc, "F", Part.makePlane(100, 140, V(-100, -10, 0)))
    doc.recompute()


def worst_angle(face, edge, n=61):
    """Largest angle (deg) between the face normal and +z along *edge*."""
    worst = 0.0
    a, b = edge.ParameterRange
    for i in range(n):
        p = edge.valueAt(a + (b - a) * i / (n - 1))
        u, v = face.Surface.parameter(p)
        nrm = face.Surface.normal(u, v)
        angle = math.degrees(nrm.getAngle(V(0, 0, 1)))
        worst = max(worst, min(angle, 180.0 - angle))
    return worst


def far(shape, edges, n=65):
    worst = 0.0
    for e in edges:
        a, b = e.ParameterRange
        for i in range(n):
            worst = max(worst, shape.distToShape(Part.Vertex(e.valueAt(a + (b - a) * i / (n - 1))))[0])
    return worst


def made(doc, result):
    return doc.getObject(result.created[0].identifier) if result.succeeded and result.created else None


def main():
    doc, graph, run = session("GuideTangent")
    try:
        build_scene(doc)
        profiles = ["P%d.Edge1" % y for y in YS]
        guides = ["G%d.Edge1" % x for x in XS]
        guide0 = doc.getObject("G0").Shape.Edges[0]
        sources = [doc.getObject(n.split(".")[0]).Shape.Edges[0] for n in profiles + guides]

        plain = run("CAD.SURFACE.NETWORK", name="Plain", profiles=profiles, guides=guides)
        check("the plain network commits (%s)" % (plain.message or "ok"), plain.succeeded)
        plain_obj = made(doc, plain)
        plain_angle = worst_angle(plain_obj.Shape.Faces[0], guide0) if plain_obj else 99.0
        print("  without guide_tangents: %.3f deg off F along G0" % plain_angle, flush=True)

        tangent = [{"guide": "G0.Edge1", "face": "F.Face1", "weight": 1.0}]
        head = graph.head
        net = run("CAD.SURFACE.NETWORK", name="Tangent", profiles=profiles, guides=guides, guide_tangents=tangent)
        check("the tangent network commits (%s)" % (net.message or "ok"), net.succeeded)
        obj = made(doc, net)
        face = obj.Shape.Faces[0] if obj else None
        check("one valid face and a revision", face is not None and face.isValid() and graph.head != head)
        angle = worst_angle(face, guide0) if face else 99.0
        check("normal along G0 within %.1f deg of F (%.3f deg; plain %.3f deg)" % (ANGLE_LIMIT_DEG, angle, plain_angle),
              angle <= ANGLE_LIMIT_DEG and angle < plain_angle)
        rep = [a.payload for a in net.artifacts if a.kind == "network_report"]
        items = (rep[0] if rep else {}).get("guide_tangents", [])
        check("the report lists the tangent guide (%s)" % items,
              len(items) == 1 and items[0]["guide"] == "G0.Edge1"
              and abs(items[0]["max_normal_angle_deg"] - angle) < 0.5)
        dist = far(obj.Shape, sources) if obj else 99.0
        check("every profile and guide still lies on the surface within 0.01 mm (%.3g)" % dist, dist <= 0.01)
        props = obj.PropertiesList if obj else []
        check("the feature stores its tangency (TangentGuides / TangentFaces / TangentWeights)",
              all(p in props for p in ("TangentGuides", "TangentFaces", "TangentWeights")))
        doc.recompute()
        again = worst_angle(obj.Shape.Faces[0], guide0) if obj else 99.0
        check("a recompute keeps the tangency (%.3f deg)" % again, again <= ANGLE_LIMIT_DEG)

        loft = run("CAD.LOFT", name="TangentLoft", sections=profiles, guides=guides, guide_tangents=tangent)
        check("CAD.LOFT with guides + guide_tangents commits (%s)" % (loft.message or "ok"), loft.succeeded)
        lobj = made(doc, loft)
        langle = worst_angle(lobj.Shape.Faces[0], guide0) if lobj else 99.0
        check("the loft's normal along G0 is within %.1f deg (%.3f)" % (ANGLE_LIMIT_DEG, langle),
              langle <= ANGLE_LIMIT_DEG)

        # The other outer guide.
        end = run("CAD.SURFACE.NETWORK", name="EndTangent", profiles=profiles, guides=guides,
                  guide_tangents=[{"guide": "G100.Edge1", "face": "F.Face1", "weight": 0.5}])
        check("a tangent request on the last guide commits (%s)" % (end.message or "ok"), end.succeeded)

        def refused(label, needle, op="CAD.SURFACE.NETWORK", **params):
            h = graph.head
            r = run(op, name="Bad", **params)
            check("%s is refused (%s)" % (label, r.message), not r.succeeded and needle in (r.message or "")
                  and graph.head == h)

        base = dict(profiles=profiles, guides=guides)
        refused("an interior guide", "interior guide", **base,
                guide_tangents=[{"guide": "G50.Edge1", "face": "F.Face1"}])
        refused("a face that does not exist", "is not a face", **base,
                guide_tangents=[{"guide": "G0.Edge1", "face": "F.Face9"}])
        refused("weight 0", "weight", **base, guide_tangents=[{"guide": "G0.Edge1", "face": "F.Face1", "weight": 0}])
        refused("guide_tangents on a plain loft", "guided loft", op="CAD.LOFT", sections=["P0", "P40"],
                guide_tangents=tangent)
        refused("guide_tangents on a boundary fill", "applies to profiles", boundaries=profiles[:2],
                guide_tangents=tangent)
    finally:
        FoamApp.closeDocument(doc.Name)
    print("GUIDE TANGENT: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
