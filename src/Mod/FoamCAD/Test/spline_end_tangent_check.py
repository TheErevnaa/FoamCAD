# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check: start / end tangents on an interpolating spline (BUG-2499).

CAD.CURVE.CREATE kind spline through `points` (or `vertices`) takes optional `start_tangent` / `end_tangent`
direction vectors. The built edge leaves its first point along `start_tangent` and arrives at its last point along
`end_tangent` (unit tangents equal within 1e-6) and still passes through every point. The tangents are kept on the
feature (StartTangent / EndTangent), so a recompute keeps them and a parameter bound to `EndTangent.x` turns the end
direction on PARAM.SET + PARAM.REGENERATE. Without tangents the spline is the plain interpolation it always was and
carries no tangent property. A zero vector, and tangents on a pole spline, a polyline, a fit or a closed curve, are
refused in plain words.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.param.handlers import register_all as register_param  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0
mm = lambda v: Quantity(float(v), "mm")  # noqa: E731
ratio = lambda v: Quantity(float(v), "ratio")  # noqa: E731
PTS = [(0.0, 0.0, 0.0), (20.0, 5.0, 3.0), (40.0, -4.0, 8.0), (60.0, 0.0, 10.0)]
TOL = 1e-6


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


class Model:
    def __init__(self, tag):
        self.doc = FoamApp.newDocument(tag)
        self.graph = RevisionGraph(root_actor="user")
        self.facade = Facade(graph=self.graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                             journal=OperationJournal(), document=self.doc)
        register_all(self.facade)
        register_param(self.facade)
        self.tag, self.count = tag, 0

    def run(self, operation, **params):
        self.count += 1
        return self.facade.execute(Command(command_id=operation, actor=Actor.USER, source=Source.API,
                                           expected_revision=self.graph.head,
                                           idempotency_key=f"{self.tag}-{self.count}", params=params))


def points(pts=PTS):
    return [[mm(c) for c in p] for p in pts]


def unit(v):
    v = FoamApp.Vector(*v)
    return v * (1.0 / v.Length)


def ends(edge):
    """(unit start tangent, unit end tangent) of the built edge."""
    return (unit(edge.tangentAt(edge.FirstParameter)), unit(edge.tangentAt(edge.LastParameter)))


def through(edge, pts=PTS):
    """Largest distance (mm) from the edge to the listed points."""
    return max(edge.distToShape(Part.Vertex(FoamApp.Vector(*p)))[0] for p in pts)


def edge_of(doc, name):
    obj = doc.getObject(name)
    return obj, (obj.Shape.Edges[0] if obj is not None and obj.Shape.Edges else None)


def defaults(m):
    res = m.run("CAD.CURVE.CREATE", kind="spline", name="Plain", points=points())
    obj, edge = edge_of(m.doc, "Plain")
    ref = Part.BSplineCurve()
    ref.interpolate(Points=[FoamApp.Vector(*p) for p in PTS], PeriodicFlag=False)
    same = edge is not None and len(edge.Curve.getPoles()) == len(ref.getPoles()) and max(
        (a - b).Length for a, b in zip(edge.Curve.getPoles(), ref.getPoles())) < 1e-9
    check(f"defaults: a spline through points without tangents succeeds ({res.status.value}: {res.message}) and is "
          f"the plain interpolation it always was (poles equal {same})", res.succeeded and same)
    check("defaults: the plain spline carries no StartTangent / EndTangent property",
          obj is not None and not hasattr(obj, "StartTangent") and not hasattr(obj, "EndTangent"))


def both_ends(m):
    start, end = (0.0, 0.0, 1.0), (1.0, 0.0, -1.0)
    res = m.run("CAD.CURVE.CREATE", kind="spline", name="Tan", points=points(), start_tangent=list(start),
                end_tangent=list(end))
    check(f"both tangents: CAD.CURVE.CREATE succeeds ({res.status.value}: {res.message})", res.succeeded)
    obj, edge = edge_of(m.doc, "Tan")
    if edge is None:
        check("both tangents: the feature has an edge", False)
        return
    t0, t1 = ends(edge)
    d0, d1 = (t0 - unit(start)).Length, (t1 - unit(end)).Length
    check(f"both tangents: the edge leaves its first point along start_tangent (deviation {d0:.2e})", d0 < TOL)
    check(f"both tangents: the edge reaches its last point along end_tangent (deviation {d1:.2e})", d1 < TOL)
    gap = through(edge)
    check(f"both tangents: the edge still passes through every point (max {gap:.2e} mm)", gap < TOL)
    obj.touch()
    m.doc.recompute()
    t0, t1 = ends(obj.Shape.Edges[0])
    check("both tangents: a recompute keeps both end directions (kept on the feature)",
          (t0 - unit(start)).Length < TOL and (t1 - unit(end)).Length < TOL)


def end_only(m):
    end = (0.0, 1.0, 0.0)
    res = m.run("CAD.CURVE.CREATE", kind="spline", name="EndOnly", points=points(), end_tangent=list(end))
    obj, edge = edge_of(m.doc, "EndOnly")
    ok = edge is not None
    d1 = (ends(edge)[1] - unit(end)).Length if ok else math.inf
    gap = through(edge) if ok else math.inf
    check(f"end tangent only: succeeds ({res.status.value}: {res.message}), end deviation {d1:.2e}, "
          f"through points {gap:.2e} mm", res.succeeded and d1 < TOL and gap < TOL)


def two_points(m):
    pts = [(0.0, 0.0, 0.0), (30.0, 0.0, 0.0)]
    start, end = (0.0, 1.0, 0.0), (0.0, -1.0, 0.0)
    res = m.run("CAD.CURVE.CREATE", kind="spline", name="Two", points=points(pts), start_tangent=list(start),
                end_tangent=list(end))
    obj, edge = edge_of(m.doc, "Two")
    ok = edge is not None
    t0, t1 = ends(edge) if ok else (None, None)
    check(f"2 points: succeeds ({res.status.value}: {res.message}) with both ends along the given directions and "
          f"through both points",
          res.succeeded and ok and (t0 - unit(start)).Length < TOL and (t1 - unit(end)).Length < TOL
          and through(edge, pts) < TOL)


def through_vertices(m):
    m.run("CAD.CURVE.CREATE", kind="polyline", name="Corners", points=points())
    end = (0.0, 0.0, -1.0)
    res = m.run("CAD.CURVE.CREATE", kind="spline", name="ViaVertices", end_tangent=list(end),
                vertices=[f"Corners.Vertex{i}" for i in range(1, len(PTS) + 1)])
    obj, edge = edge_of(m.doc, "ViaVertices")
    ok = edge is not None
    d1 = (ends(edge)[1] - unit(end)).Length if ok else math.inf
    gap = through(edge) if ok else math.inf
    check(f"through vertices: succeeds ({res.status.value}: {res.message}), end deviation {d1:.2e}, "
          f"through the vertices {gap:.2e} mm", res.succeeded and d1 < TOL and gap < TOL)


def parameter_driven(m):
    m.run("PARAM.REGISTER", name="tx", dimension="scalar", value=ratio(0))
    m.run("PARAM.REGISTER", name="tz", dimension="scalar", value=ratio(1))
    res = m.run("CAD.CURVE.CREATE", kind="spline", name="Driven", points=points(), end_tangent=[0, 0, 1])
    check(f"parameter: the spline with end_tangent [0, 0, 1] is created ({res.status.value}: {res.message})",
          res.succeeded)
    b1 = m.run("PARAM.BIND.PROPERTY", parameter="tx", object="Driven", property="EndTangent.x")
    b2 = m.run("PARAM.BIND.PROPERTY", parameter="tz", object="Driven", property="EndTangent.z")
    check(f"parameter: EndTangent.x and EndTangent.z bind ({b1.status.value}: {b1.message}; "
          f"{b2.status.value}: {b2.message})", b1.succeeded and b2.succeeded)
    s1 = m.run("PARAM.SET", parameter="tx", value=ratio(1))
    s2 = m.run("PARAM.SET", parameter="tz", value=ratio(-1))
    regen = m.run("PARAM.REGENERATE")
    obj, edge = edge_of(m.doc, "Driven")
    want = unit((1.0, 0.0, -1.0))
    d1 = (ends(edge)[1] - want).Length if edge is not None else math.inf
    gap = through(edge) if edge is not None else math.inf
    check(f"parameter: after PARAM.SET tx=1, tz=-1 and PARAM.REGENERATE ({s1.status.value}, {s2.status.value}, "
          f"{regen.status.value}: {regen.message}) the end direction follows (deviation {d1:.2e}) and the curve "
          f"still passes through every point ({gap:.2e} mm)",
          s1.succeeded and s2.succeeded and regen.succeeded and d1 < TOL and gap < TOL)


def refusals(m):
    m.run("CAD.CURVE.CREATE", kind="polyline", name="Src", points=points())
    cases = (
        ("a zero start_tangent", dict(kind="spline", points=points(), start_tangent=[0, 0, 0]), "zero"),
        ("a zero end_tangent", dict(kind="spline", points=points(), end_tangent=[0.0, 0.0, 0.0]), "zero"),
        ("tangents on a pole spline", dict(kind="spline", poles=points(), end_tangent=[1, 0, 0]), "points"),
        ("tangents on a polyline", dict(kind="polyline", points=points(), start_tangent=[1, 0, 0]), "spline"),
        ("tangents on a fit", dict(kind="spline", fit="Src", pole_count=8, start_tangent=[1, 0, 0]), "tangent"),
        ("tangents on a closed spline", dict(kind="spline", points=points(), closed=True, end_tangent=[1, 0, 0]),
         "closed"),
        ("tangents with fewer than 2 points", dict(kind="spline", points=points(PTS[:1]), start_tangent=[1, 0, 0]),
         ""),
        ("a tangent that is not [x, y, z]", dict(kind="spline", points=points(), start_tangent=[1, 0]), ""),
    )
    for label, params, word in cases:
        before = len(m.doc.Objects)
        res = m.run("CAD.CURVE.CREATE", name="Bad", **params)
        msg = res.message or ""
        check(f"refused: {label} ({res.status.value}: {msg})",
              not res.succeeded and len(m.doc.Objects) == before and word.lower() in msg.lower())


def main():
    m = Model("Bug2499SplineTangent")
    try:
        defaults(m)
        both_ends(m)
        end_only(m)
        two_points(m)
        through_vertices(m)
        parameter_driven(m)
        refusals(m)
    finally:
        FoamApp.closeDocument(m.doc.Name)
    print(f"spline_end_tangent_check: {passed} passed, {failed} failed", flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
