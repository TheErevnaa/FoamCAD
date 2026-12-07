# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check: complete control-point B-splines (SM-10).

Through CAD.SKETCH.GEOMETRY.CREATE / REPLACE on a real sketch:

- rational quarter and full circles from exact weights have ~0 radius error;
- a clamped knot vector with an interior double knot keeps its knots,
  multiplicities and end-point interpolation;
- a periodic spline (with and without explicit knots) is periodic and closed;
- interpolation with end tangents leaves along the requested directions and
  still passes through every point; parameterization changes the knots;
- legacy calls (no SM-10 keys) produce the same curves as the old native calls;
- every contradictory input is refused without touching the sketch;
- weights and knots survive save and reopen.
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


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


def mm(x, y):
    return [Quantity(float(x), "mm"), Quantity(float(y), "mm")]


def session(name):
    doc = FoamApp.newDocument(name)
    facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv())
    register_all(facade)

    def run(operation, **params):
        return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))

    return doc, run


def samples(curve, n=200):
    a, b = curve.FirstParameter, curve.LastParameter
    return [curve.value(a + (b - a) * i / n) for i in range(n + 1)]


def same_curve(a, b, tol=1e-9):
    return (a.Degree == b.Degree and a.isPeriodic() == b.isPeriodic() and a.isRational() == b.isRational()
            and a.getMultiplicities() == b.getMultiplicities()
            and all(abs(x - y) < tol for x, y in zip(a.getKnots(), b.getKnots()))
            and len(a.getPoles()) == len(b.getPoles())
            and all((p - q).Length < tol for p, q in zip(a.getPoles(), b.getPoles()))
            and all(abs(x - y) < tol for x, y in zip(a.getWeights(), b.getWeights())))


def main():
    doc, run = session("SM10")
    path = os.path.join(tempfile.mkdtemp(), "sm10_bspline.FCStd")
    try:
        sketch_name = run("CAD.SKETCH.CREATE", name="Splines", plane="XY").created[0].identifier
        sketch = doc.getObject(sketch_name)

        def create(**item):
            result = run("CAD.SKETCH.GEOMETRY.CREATE", sketch=sketch_name, geometry="bspline", **item)
            if not result.succeeded:
                print("  refused: %s" % result.message, flush=True)
                return None, result
            index = [a.payload for a in result.artifacts if a.kind == "sketch_geometry"][0]["geometry_index"]
            return index, result

        # 1. Rational circles from exact weights.
        r, w = 25.0, math.sqrt(0.5)
        quarter, res = create(mode="poles", poles=[mm(r, 0), mm(r, r), mm(0, r)], degree=2, weights=[1, w, 1])
        curve = sketch.Geometry[quarter] if quarter is not None else None
        err = max(abs(p.Length - r) for p in samples(curve)) if curve else float("inf")
        check("rational quarter circle: rational degree 2, radius error %.2e mm" % err,
              curve is not None and curve.isRational() and curve.Degree == 2 and err < 1e-9)
        ring = [(r, 0), (r, r), (0, r), (-r, r), (-r, 0), (-r, -r), (0, -r), (r, -r), (r, 0)]
        full, res = create(poles=[mm(x + 100, y) for x, y in ring], degree=2,
                           weights=[1, w, 1, w, 1, w, 1, w, 1],
                           knots=[0, 0.25, 0.5, 0.75, 1], multiplicities=[3, 2, 2, 2, 3])
        curve = sketch.Geometry[full] if full is not None else None
        centre = FoamApp.Vector(100, 0, 0)
        err = max(abs((p - centre).Length - r) for p in samples(curve, 400)) if curve else float("inf")
        check("rational full circle (9 poles, knots 0/.25/.5/.75/1, mults 3,2,2,2,3): radius error %.2e mm" % err,
              curve is not None and err < 1e-9 and curve.getMultiplicities() == [3, 2, 2, 2, 3])
        check("full circle closes", curve is not None and (curve.value(curve.FirstParameter)
                                                            - curve.value(curve.LastParameter)).Length < 1e-9)

        # 2. Clamped knot vector with an interior double knot.
        poles = [(0, 50), (10, 70), (20, 40), (30, 70), (40, 40), (50, 60)]
        clamped, res = create(poles=[mm(*p) for p in poles], degree=3, knots=[0, 0.3, 1], multiplicities=[4, 2, 4])
        curve = sketch.Geometry[clamped] if clamped is not None else None
        check("clamped knot vector kept (knots %s, mults %s)" % (
              curve and curve.getKnots(), curve and curve.getMultiplicities()),
              curve is not None and curve.Degree == 3 and curve.getMultiplicities() == [4, 2, 4]
              and all(abs(a - b) < 1e-12 for a, b in zip(curve.getKnots(), [0, 0.3, 1])))
        check("clamped spline starts and ends on its end poles",
              curve is not None and (curve.StartPoint - FoamApp.Vector(0, 50, 0)).Length < 1e-9
              and (curve.EndPoint - FoamApp.Vector(50, 60, 0)).Length < 1e-9)

        # 3. Periodic splines.
        hexagon = [mm(200 + 20 * math.cos(k * math.pi / 3), 20 * math.sin(k * math.pi / 3)) for k in range(6)]
        periodic, res = create(poles=hexagon, periodic=True, degree=3)
        curve = sketch.Geometry[periodic] if periodic is not None else None
        check("periodic spline is periodic and closed",
              curve is not None and curve.isPeriodic() and curve.isClosed())
        periodic_knots, res = create(poles=hexagon, periodic=True, degree=3, knots=[0, 1, 2, 3, 4, 5, 6],
                                     multiplicities=[1] * 7, weights=[1, 2, 1, 2, 1, 2])
        curve = sketch.Geometry[periodic_knots] if periodic_knots is not None else None
        check("periodic rational spline with explicit knots (weights %s)" % (curve and curve.getWeights()),
              curve is not None and curve.isPeriodic() and curve.isRational()
              and curve.getWeights() == [1, 2, 1, 2, 1, 2])

        # 4. Interpolation with end tangents and parameterization.
        points = [(0, -50), (15, -40), (30, -55), (45, -45)]
        tangent, res = create(mode="interpolate", points=[mm(*p) for p in points],
                              tangents={"start": [0, 1], "end": [1, -1]})
        curve = sketch.Geometry[tangent] if tangent is not None else None
        if curve is not None:
            t0 = curve.tangent(curve.FirstParameter)[0]
            t1 = curve.tangent(curve.LastParameter)[0]
            d0 = (t0 - FoamApp.Vector(0, 1, 0)).Length
            d1 = (t1 - FoamApp.Vector(1, -1, 0).normalize()).Length
            through = max((curve.value(curve.parameter(FoamApp.Vector(x, y, 0)))
                           - FoamApp.Vector(x, y, 0)).Length for x, y in points)
        else:
            d0 = d1 = through = float("inf")
        check("interpolated start tangent is (0,1) (deviation %.2e)" % d0, d0 < 1e-9)
        check("interpolated end tangent is (1,-1)/sqrt2 (deviation %.2e)" % d1, d1 < 1e-9)
        check("tangent spline passes through every point (%.2e mm)" % through, through < 1e-6)
        spread = [(0, -100), (1, -99), (40, -100), (41, -101)]  # uneven gaps separate the schemes
        knots = {}
        for scheme in ("uniform", "chord_length", "centripetal"):
            index, res = create(points=[mm(*p) for p in spread], parameterization=scheme)
            knots[scheme] = sketch.Geometry[index].getKnots() if index is not None else None
        normal = lambda ks: [round((k - ks[0]) / (ks[-1] - ks[0]), 6) for k in ks] if ks else None  # noqa: E731
        print("  normalized knots: %s" % {k: normal(v) for k, v in knots.items()}, flush=True)
        check("uniform/chord_length/centripetal give three different knot spacings",
              None not in knots.values() and len({tuple(normal(v)) for v in knots.values()}) == 3)
        check("uniform parameterization spaces knots evenly",
              knots["uniform"] is not None and normal(knots["uniform"]) == [0, 0.333333, 0.666667, 1])
        closed_param, res = create(points=hexagon, closed=True, parameterization="centripetal")
        curve = sketch.Geometry[closed_param] if closed_param is not None else None
        check("periodic interpolation with parameterization", curve is not None and curve.isPeriodic())

        # 5. Legacy calls produce the old native results.
        legacy = [
            (dict(poles=[mm(0, 150), mm(10, 160), mm(20, 140), mm(30, 150)], degree=3),
             lambda c: c.buildFromPoles([FoamApp.Vector(0, 150, 0), FoamApp.Vector(10, 160, 0),
                                         FoamApp.Vector(20, 140, 0), FoamApp.Vector(30, 150, 0)], False, 3)),
            (dict(poles=[mm(0, 150), mm(10, 160), mm(20, 140)]),  # degree 3 clipped to 2
             lambda c: c.buildFromPoles([FoamApp.Vector(0, 150, 0), FoamApp.Vector(10, 160, 0),
                                         FoamApp.Vector(20, 140, 0)], False, 2)),
            (dict(poles=[mm(50, 150), mm(60, 160), mm(70, 150), mm(60, 140)], closed=True, degree=2),
             lambda c: c.buildFromPoles([FoamApp.Vector(50, 150, 0), FoamApp.Vector(60, 160, 0),
                                         FoamApp.Vector(70, 150, 0), FoamApp.Vector(60, 140, 0)], True, 2)),
            (dict(points=[mm(0, 200), mm(5, 204), mm(10, 200)]),
             lambda c: c.interpolate(Points=[FoamApp.Vector(0, 200, 0), FoamApp.Vector(5, 204, 0),
                                             FoamApp.Vector(10, 200, 0)], PeriodicFlag=False)),
            (dict(points=[mm(50, 200), mm(60, 210), mm(70, 200)], closed=True),
             lambda c: c.interpolate(Points=[FoamApp.Vector(50, 200, 0), FoamApp.Vector(60, 210, 0),
                                             FoamApp.Vector(70, 200, 0)], PeriodicFlag=True)),
        ]
        for number, (item, old) in enumerate(legacy):
            index, res = create(**item)
            reference = Part.BSplineCurve()
            old(reference)
            check("legacy call %d gives the old native curve" % number,
                  index is not None and same_curve(sketch.Geometry[index], reference))
        # chord_length given explicitly matches the OCCT default (legacy) curve shape.
        a, res = create(points=[mm(*p) for p in spread])
        b, res = create(points=[mm(*p) for p in spread], parameterization="chord_length")
        dev = max((sketch.Geometry[a].value(sketch.Geometry[a].parameter(p)) - p).Length
                  for p in samples(sketch.Geometry[b])) if None not in (a, b) else float("inf")
        check("explicit chord_length matches the default interpolation (%.2e mm)" % dev, dev < 1e-6)

        # 6. Rejections leave the sketch untouched.
        six = [mm(*p) for p in poles]
        bad = [
            ("points and poles", dict(points=six, poles=six), "not both"),
            ("mode vs key", dict(mode="poles", points=six), "contradicts"),
            ("mode without key", dict(mode="interpolate"), "needs points"),
            ("unknown mode", dict(mode="nurbs", poles=six), "mode must be one of 'poles', 'interpolate'"),
            ("closed vs periodic", dict(poles=six, closed=True, periodic=False), "disagree"),
            ("periodic but not closed", dict(points=six, closed=False, periodic=True), "disagree"),
            ("weights length", dict(poles=six, weights=[1, 1]), "2 entries for 6 poles"),
            ("zero weight", dict(poles=six, weights=[1, 1, 0, 1, 1, 1]), "item [2] is int 0, not a number (> 0)"),
            ("negative weight", dict(poles=six, weights=[1, 1, -1, 1, 1, 1]), "item [2] is int -1, not a number (> 0)"),
            ("knot sum (open)", dict(poles=six, degree=3, knots=[0, 1], multiplicities=[4, 4]), "summing to 10"),
            ("knot sum (periodic)", dict(poles=six, periodic=True, knots=[0, 1, 2], multiplicities=[1, 1, 1]),
             "sum to 2"),
            ("periodic end mults", dict(poles=six, periodic=True, knots=[0, 1, 2, 3, 4, 5],
                                        multiplicities=[2, 1, 1, 1, 1, 1]), "equal first and last"),
            ("interior multiplicity", dict(poles=six, degree=2, knots=[0, 0.5, 1], multiplicities=[3, 3, 3]),
             "interior multiplicities up to 2"),
            ("knots without multiplicities", dict(poles=six, knots=[0, 1]), "given together"),
            ("decreasing knots", dict(poles=six, knots=[0, 1, 0.5], multiplicities=[4, 2, 4]),
             "strictly increasing"),
            ("knot/mult lengths", dict(poles=six, knots=[0, 1], multiplicities=[4, 2, 4]), "same length"),
            ("degree 0", dict(poles=six, degree=0), "degree must be an integer (>= 1, <= 25)"),
            ("degree 26", dict(poles=six, degree=26), "degree must be an integer (>= 1, <= 25)"),
            ("degree above poles with knots", dict(poles=six, degree=6, knots=[0, 1], multiplicities=[7, 7]),
             "at least 7 poles"),
            ("degree on interpolation", dict(points=six, degree=3), "cubic"),
            ("tangents with poles", dict(poles=six, tangents={"start": [1, 0]}), "interpolated bspline"),
            ("parameterization with poles", dict(poles=six, parameterization="uniform"), "interpolated bspline"),
            ("weights with points", dict(points=six, weights=[1] * 6), "from poles"),
            ("tangents on periodic", dict(points=six, closed=True, tangents={"start": [1, 0]}), "no ends"),
            ("zero tangent", dict(points=six, tangents={"end": [0, 0]}), "zero vector"),
            ("unknown parameterization", dict(points=six, parameterization="arc"), "must be one of"),
            ("unitless point", dict(poles=[[0.0, 0.0], [1.0, 1.0]]), '"$type": "quantity"'),  # BUG-3636 wire form
        ]
        count = sketch.GeometryCount
        for label, item, fragment in bad:
            result = run("CAD.SKETCH.GEOMETRY.CREATE", sketch=sketch_name, geometry="bspline", **item)
            check("refused: %s (%s)" % (label, result.message),
                  not result.succeeded and fragment in (result.message or ""))
        check("refusals left the sketch untouched (%d geometries)" % sketch.GeometryCount,
              sketch.GeometryCount == count)

        # REPLACE uses the same builder.
        result = run("CAD.SKETCH.GEOMETRY.REPLACE", sketch=sketch_name, geometry=[quarter],
                     items=[dict(geometry="bspline", mode="poles", poles=[mm(r, 0), mm(r, r), mm(0, r)], degree=2,
                                 weights=[2, 2 * w, 2])])
        check("REPLACE with a rational item (%s)" % (result.message or "ok"), result.succeeded)
        result = run("CAD.SKETCH.GEOMETRY.REPLACE", sketch=sketch_name, geometry=[0],
                     items=[dict(geometry="bspline", poles=six, weights=[1, 1])])
        check("REPLACE refuses a bad weights item (%s)" % result.message,
              not result.succeeded and "2 entries for 6 poles" in (result.message or ""))
        rational = [i for i, g in enumerate(sketch.Geometry)
                    if isinstance(g, Part.BSplineCurve) and g.isRational() and len(g.getPoles()) == 3]
        curve = sketch.Geometry[rational[0]] if rational else None
        err = max(abs(p.Length - r) for p in samples(curve)) if curve else float("inf")
        check("replaced quarter is still an exact circle (%.2e mm)" % err, err < 1e-9)

        # 7. Persistence of weights and knots.
        doc.recompute()
        check("sketch recomputes valid", "Invalid" not in sketch.State and sketch.Shape.isValid())
        before = {i: (g.getWeights(), g.getKnots(), g.getMultiplicities(), g.isPeriodic())
                  for i, g in enumerate(sketch.Geometry) if isinstance(g, Part.BSplineCurve)}
        doc.saveAs(path)
        FoamApp.closeDocument(doc.Name)
        doc = FoamApp.openDocument(path)
        sketch = doc.getObject(sketch_name)
        doc.recompute()
        after = {i: (g.getWeights(), g.getKnots(), g.getMultiplicities(), g.isPeriodic())
                 for i, g in enumerate(sketch.Geometry) if isinstance(g, Part.BSplineCurve)}
        # The file stores reals with 16 significant digits, so a knot may move by one ulp.
        def kept(a, b):
            return (a[2:] == b[2:] and len(a[0]) == len(b[0]) and len(a[1]) == len(b[1])
                    and all(abs(x - y) < 1e-12 for x, y in zip(a[0] + a[1], b[0] + b[1])))
        drift = max((abs(x - y) for i in before if i in after
                     for x, y in zip(before[i][0] + before[i][1], after[i][0] + after[i][1])), default=0.0)
        check("reopened: %d B-splines keep weights, knots, multiplicities, periodicity (max drift %.1e)"
              % (len(after), drift),
              set(before) == set(after) and len(after) > 0 and all(kept(before[i], after[i]) for i in before))
        nine = [g for g in sketch.Geometry if isinstance(g, Part.BSplineCurve) and len(g.getPoles()) == 9]
        reopened = nine[0] if nine else None
        err = max(abs((p - centre).Length - r) for p in samples(reopened, 400)) if reopened else float("inf")
        check("reopened: full circle radius error %.2e mm" % err, err < 1e-9)
    finally:
        FoamApp.closeDocument(doc.Name)

    print("SM-10 BSPLINE: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
