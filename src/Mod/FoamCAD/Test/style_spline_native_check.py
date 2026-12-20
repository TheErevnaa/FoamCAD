"""Headless native check: CAD.CURVE.STYLE (SF-1), the style-spline editor's kernel.

Through the Facade, on real FoamCAD geometry, with OCC as the independent measure of every claim:

- end_tangent turns / resizes the end tangent handle and nothing else moves;
- end_curvature sets the curvature OCC measures at the end (declared tolerance 1e-9 1/mm) while the end
  point and tangent stay; the report's end curvature equals OCC's;
- degree: raising is exact (<= 1e-9 mm), lowering is a fit that respects its tolerance and is refused,
  curve unchanged, when it cannot;
- match to an adjacent circular arc at G0 / G1 / G2, at the start and at the end, measured on the edited
  curve against OCC's own tangent and curvature (gap 1e-6 mm, angle 0.05 deg, curvature 1 %);
- move_poles (the canvas drag path) keeps G1 under preserve;
- the curvature comb: tooth length = scale * curvature at every sample, teeth point away from the centre;
- refusals are located and leave the curve unchanged; one undo step; save / reopen.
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


def artifact(result, kind="style_spline"):
    return next((a.payload for a in result.artifacts if a.kind == kind), None) or {}


def curve(obj):
    return obj.Shape.Edges[0].Curve


def end_u(c, end):
    return c.FirstParameter if end == "start" else c.LastParameter


def kappa(c, end):
    return c.curvature(end_u(c, end))


def deviation(a, b, n=200):
    worst = 0.0
    for i in range(n + 1):
        p = a.value(a.FirstParameter + (a.LastParameter - a.FirstParameter) * i / n)
        worst = max(worst, (b.value(b.parameter(p)) - p).Length)
    return worst


POLES = [(0, 0, 0), (10, 0, 0), (20, 10, 0), (30, 10, 0), (40, 0, 0), (50, 0, 0)]


def tangent_checks(doc, run):
    ok(run("CAD.CURVE.CREATE", kind="spline", name="S", poles=pts(*POLES), degree=3), "pole spline S")
    s = doc.getObject("S")
    before = curve(s).copy()
    r = ok(run("CAD.CURVE.STYLE", target="S", action="end_tangent", end="start", length=mm(5)),
           "set the start tangent handle length to 5 mm")
    c = curve(s)
    check(f"pole 2 is 5 mm from pole 1 and the others did not move ({(c.getPole(2) - c.getPole(1)).Length:.9g})",
          abs((c.getPole(2) - c.getPole(1)).Length - 5.0) < 1e-9
          and all((c.getPole(i) - before.getPole(i)).Length < 1e-12 for i in (1, 3, 4, 5, 6)))
    check("the start tangent direction is unchanged", c.tangent(c.FirstParameter)[0].getAngle(V(1, 0, 0)) < 1e-9)
    ok(run("CAD.CURVE.STYLE", target="S", action="end_tangent", end="start", direction=[0.0, 1.0, 0.0]),
       "turn the start tangent to +Y keeping its length")
    c = curve(s)
    check("the start tangent now points +Y and the handle is still 5 mm",
          c.tangent(c.FirstParameter)[0].getAngle(V(0, 1, 0)) < 1e-9
          and abs((c.getPole(2) - c.getPole(1)).Length - 5.0) < 1e-9)
    ok(run("CAD.CURVE.STYLE", target="S", action="end_tangent", end="end", direction=[0.0, -1.0, 0.0], length=mm(8)),
       "turn the end tangent and size it in one call")
    c = curve(s)
    check("the end handle is 8 mm and arrives heading +Y (inward is -Y)",
          abs((c.getPole(6) - c.getPole(5)).Length - 8.0) < 1e-9
          and c.tangent(c.LastParameter)[0].getAngle(V(0, 1, 0)) < 1e-9)
    refused(run("CAD.CURVE.STYLE", target="S", action="end_tangent", end="start"), "end_tangent with nothing to set",
            "direction, a length")
    refused(run("CAD.CURVE.STYLE", target="S", action="end_tangent", end="start", length=mm(0)),
            "a zero tangent length", "greater than zero")
    refused(run("CAD.CURVE.STYLE", target="S", action="end_tangent", end="middle", length=mm(3)), "end = middle",
            "must be one of")


def curvature_checks(doc, run):
    ok(run("CAD.CURVE.CREATE", kind="spline", name="K", poles=pts(*POLES), degree=3), "pole spline K")
    k = doc.getObject("K")
    before = curve(k).copy()
    for end in ("start", "end"):
        for target in (0.1, 0.02, 0.0):  # a straight end has no side left to curve to
            r = ok(run("CAD.CURVE.STYLE", target="K", action="end_curvature", end=end, curvature=target),
                   f"set the {end} curvature to {target}")
            c = curve(k)
            report = artifact(r)["ends"][end]["curvature"]
            check(f"OCC measures {kappa(c, end):.12f} at the {end} (asked {target}); the report says {report}",
                  abs(kappa(c, end) - target) < 1e-9 and abs(report - kappa(c, end)) < 1e-9)
    c = curve(k)
    check("the end points did not move",
          (c.value(c.FirstParameter) - before.value(before.FirstParameter)).Length < 1e-12
          and (c.value(c.LastParameter) - before.value(before.LastParameter)).Length < 1e-12)
    check("the end tangent directions did not turn",
          c.tangent(c.FirstParameter)[0].getAngle(before.tangent(before.FirstParameter)[0]) < 1e-9)
    ok(run("CAD.CURVE.CREATE", kind="spline", name="Flat", poles=pts((0, 0, 0), (10, 0, 0), (20, 0, 0), (30, 0, 0)),
           degree=3), "a straight pole spline")
    refused(run("CAD.CURVE.STYLE", target="Flat", action="end_curvature", end="start", curvature=0.05),
            "curving a straight end without a side", "give normal")
    ok(run("CAD.CURVE.STYLE", target="Flat", action="end_curvature", end="start", curvature=0.05,
           normal=[0.0, 0.0, 1.0]), "curving it towards +Z")
    flat = curve(doc.getObject("Flat"))
    check(f"... OCC measures {kappa(flat, 'start'):.9f} and the curve bends to +Z",
          abs(kappa(flat, "start") - 0.05) < 1e-9
          and flat.value(0.5 * (flat.FirstParameter + flat.LastParameter)).z > 0.1)
    refused(run("CAD.CURVE.STYLE", target="K", action="end_curvature", end="start", curvature=-1.0),
            "a negative curvature", "")
    ok(run("CAD.CURVE.STYLE", target="K", action="end_curvature", end="start", curvature=0.1, normal=[0.0, 1.0, 0.0]),
       "curve the straightened start towards +Y again")
    ok(run("CAD.CURVE.STYLE", target="K", action="end_curvature", end="start", curvature=0.03), "set 0.03 again")
    doc.undo()
    check(f"undo restores the previous curvature in one step ({kappa(curve(k), 'start'):.9f})",
          abs(kappa(curve(k), "start") - 0.1) < 1e-9)


def degree_checks(doc, run):
    ok(run("CAD.CURVE.CREATE", kind="spline", name="D", poles=pts(*POLES), degree=3), "pole spline D")
    d = doc.getObject("D")
    before = curve(d).copy()
    r = ok(run("CAD.CURVE.STYLE", target="D", action="degree", degree=5), "raise D to degree 5")
    check(f"raising is exact ({deviation(before, curve(d)):.2g} mm) and D is degree {curve(d).Degree}",
          curve(d).Degree == 5 and deviation(before, curve(d)) < 1e-9 and d.Degree == 5)
    raised = curve(d).copy()
    r = ok(run("CAD.CURVE.STYLE", target="D", action="degree", degree=3, tolerance=mm(0.05)),
           "lower it back to degree 3 within 0.05 mm")
    check(f"the lowered curve stays within 0.05 mm ({deviation(raised, curve(d)):.3g}) and the report agrees "
          f"({artifact(r).get('deviation_mm')})",
          curve(d).Degree == 3 and deviation(raised, curve(d)) <= 0.05
          and abs(artifact(r)["deviation_mm"] - deviation(raised, curve(d))) < 1e-3)
    check("the end points are kept by the fit",
          (curve(d).value(curve(d).FirstParameter) - raised.value(raised.FirstParameter)).Length < 1e-6
          and (curve(d).value(curve(d).LastParameter) - raised.value(raised.LastParameter)).Length < 1e-6)
    # BUG-951: lowering keeps the end tangent vectors exactly and gives the representable curve back exactly
    c0, c1 = curve(d), raised
    t_first = (c0.getD1(c0.FirstParameter)[1] - c1.getD1(c1.FirstParameter)[1]).Length
    t_last = (c0.getD1(c0.LastParameter)[1] - c1.getD1(c1.LastParameter)[1]).Length
    check(f"BUG-951: the lowered curve's end tangent vectors equal the original's ({t_first:.2g}, {t_last:.2g})",
          t_first < 1e-6 and t_last < 1e-6)
    ok(run("CAD.CURVE.STYLE", target="D", action="degree", degree=5), "raise D to degree 5 again")
    r = ok(run("CAD.CURVE.STYLE", target="D", action="degree", degree=3, tolerance=mm(1e-6)),
           "lower the exactly raised D to degree 3 within 1e-6 mm")
    fit = artifact(r).get("degree_fit", {})
    check(f"BUG-951: a curve representable at degree 3 is lowered exactly with no knots added ({fit})",
          fit.get("exact") is True and fit.get("knots_added") == 0 and curve(d).NbPoles == len(POLES))
    ok(run("CAD.CURVE.STYLE", target="D", action="degree", degree=5), "raise D to degree 5 for the hold test")
    r = ok(run("CAD.CURVE.STYLE", target="D", action="degree", degree=3, tolerance=mm(0.05), hold="G2"),
           "lower with hold=G2")
    check("BUG-951: hold=G2 is reported", artifact(r).get("degree_fit", {}).get("hold") == "G2")
    refused(run("CAD.CURVE.STYLE", target="D", action="degree", degree=2, hold="G9"), "hold G9", "hold")
    ok(run("CAD.CURVE.CREATE", kind="spline", name="Wavy", degree=3, poles=pts(
        (0, 0, 0), (5, 20, 0), (10, -20, 0), (15, 20, 0), (20, -20, 0), (25, 20, 0), (30, 0, 0))), "a wavy spline")
    wavy = doc.getObject("Wavy")
    ok(run("CAD.CURVE.STYLE", target="Wavy", action="degree", degree=6), "raised to 6")
    raised6 = curve(wavy).copy()
    # a 20 mm-amplitude wave in C1 quadratics needs ~900 spans for 1e-6 mm (error falls as spans^-3 and is
    # 5e-5 mm at the 400-pole cap), so ask for 1e-3 mm, which it reaches in ~100 poles
    refused(run("CAD.CURVE.STYLE", target="Wavy", action="degree", degree=2, tolerance=mm(1e-6)),
            "1e-6 mm is out of reach in 400 poles", "cannot hold the curve")
    r = ok(run("CAD.CURVE.STYLE", target="Wavy", action="degree", degree=2, tolerance=mm(1e-3)),
           "lowering the wavy degree-6 curve to degree 2 within 1e-3 mm")
    low = curve(wavy)
    check(f"... held by knots: degree {low.Degree}, {low.NbPoles} poles, deviation {deviation(raised6, low):.2g} mm",
          low.Degree == 2 and low.NbPoles > raised6.NbPoles and deviation(raised6, low) <= 1e-3)
    check("... and the result warns that the poles grew (%s)" % [w for w in r.warnings][:1],
          any("poles" in w for w in r.warnings))
    refused(run("CAD.CURVE.STYLE", target="Wavy", action="degree", degree=2), "the same degree", "already degree 2")
    refused(run("CAD.CURVE.STYLE", target="Wavy", action="degree", degree=40), "degree 40", "<= 25")


def circle_arc(doc):
    """An arc of radius 30 about the origin from (30, 0, 0) to (0, 30, 0)."""
    arc = doc.addObject("Part::Circle", "Arc")
    arc.Radius, arc.Angle1, arc.Angle2 = 30.0, 0.0, 90.0
    doc.recompute()
    return arc


def end_state(c, end):
    u = end_u(c, end)
    return c.value(u), c.tangent(u)[0], c.curvature(u)


def match_checks(doc, run):
    arc = circle_arc(doc)
    edge = arc.Shape.Edges[0]
    arc_end, arc_start = edge.valueAt(edge.LastParameter), edge.valueAt(edge.FirstParameter)
    check(f"fixture: an arc from {tuple(round(c, 6) for c in arc_start)} to {tuple(round(c, 6) for c in arc_end)}",
          (arc_end - V(0, 30, 0)).Length < 1e-9)
    for level in ("G0", "G1", "G2"):
        name = f"M{level}"
        ok(run("CAD.CURVE.CREATE", kind="spline", name=name, degree=3, poles=pts(
            (-2, 33, 0), (-12, 36, 0), (-22, 40, 0), (-32, 45, 0), (-42, 44, 0), (-52, 43, 0))), f"spline {name}")
        m = doc.getObject(name)
        r = ok(run("CAD.CURVE.STYLE", target=name, action="match", end="start", edge="Arc.Edge1", continuity=level),
               f"match the start of {name} to the arc at {level}")
        a = artifact(r).get("achieved", {})
        c = curve(m)
        p, t, k = end_state(c, "start")
        gap = (p - arc_end).Length
        # the arc ends heading -X; our curve leaves along its own start tangent, which must be -X for G1
        angle = math.degrees(t.getAngle(V(-1, 0, 0)))
        check(f"{level}: gap to the arc end {gap:.2g} mm (OCC), report {a.get('gap_mm')}", gap < 1e-6)
        if level in ("G1", "G2"):
            check(f"{level}: tangent angle {angle:.4f} deg < 0.05 (OCC)", angle < 0.05)
        else:
            check(f"{level}: the curve is only positional (angle {angle:.2f} deg)", angle > 1.0)
        if level == "G2":
            check(f"{level}: curvature {k:.6f} vs the arc's {1 / 30:.6f} within 1% (OCC)",
                  abs(k - 1 / 30.0) < 0.01 / 30.0)
            check("G2: the curve bends towards the arc's centre (-Y)", c.value(c.FirstParameter + 0.2 * (
                c.LastParameter - c.FirstParameter)).y < 30.0 + 1e-6)
        check(f"{level}: the report classifies the join as {a.get('class')}",
              a.get("class") == level)
        check(f"the report gives the end states ({sorted(artifact(r).get('ends', {}))})",
              sorted(artifact(r).get("ends", {})) == ["end", "start"])
    ok(run("CAD.CURVE.CREATE", kind="spline", name="MEnd", degree=3, poles=pts(
        (80, -40, 0), (60, -30, 0), (45, -20, 0), (40, -10, 0), (35, -4, 0), (32, -1, 0))), "spline MEnd")
    r = ok(run("CAD.CURVE.STYLE", target="MEnd", action="match", end="end", edge="Arc.Edge1", edge_end="start",
               continuity="G2", length=mm(6)), "match the END of MEnd to the arc's start at G2, handle 6 mm")
    c = curve(doc.getObject("MEnd"))
    p, t, k = end_state(c, "end")
    check(f"end/G2: gap {(p - arc_start).Length:.2g}, curvature {k:.6f}, handle "
          f"{(c.getPole(6) - c.getPole(5)).Length:.6f} mm",
          (p - arc_start).Length < 1e-6 and abs(k - 1 / 30.0) < 0.01 / 30.0
          and abs((c.getPole(6) - c.getPole(5)).Length - 6.0) < 1e-9)
    check("end/G2 tangent is the arc's (+/-Y)", abs(abs(t.dot(V(0, 1, 0))) - 1.0) < 1e-6)
    ok(run("CAD.CURVE.CREATE", kind="spline", name="Short", degree=3, poles=pts(
        (-2, 33, 0), (-12, 36, 0), (-22, 40, 0), (-32, 45, 0))), "a 4-pole spline")
    r = ok(run("CAD.CURVE.STYLE", target="Short", action="match", end="start", edge="Arc.Edge1", continuity="G2"),
           "G2 on a 4-pole spline")
    check(f"... warns that the poles are shared with the other end ({r.warnings})",
          any("shared" in w for w in r.warnings))
    keep = list(doc.getObject("MG1").Points)
    refused(run("CAD.CURVE.STYLE", target="MG1", action="match", end="start", edge="MG1.Edge1"),
            "matching a curve to itself", "own edge")
    refused(run("CAD.CURVE.STYLE", target="MG1", action="match", end="start", edge="Arc"), "an object as the edge",
            "Object.Edge")
    refused(run("CAD.CURVE.STYLE", target="MG1", action="match", end="start", edge="Arc.Edge1", continuity="G3"),
            "continuity G3", "one of")
    refused(run("CAD.CURVE.STYLE", target="MG1", action="match", end="start", edge="Arc.Edge1", degree=4),
            "degree on a match", "does not apply")
    refused(run("CAD.CURVE.STYLE", target="MG1", action="match", end="start", edge="Nope.Edge1"), "a missing object",
            "")
    check("every refusal left the definition unchanged", list(doc.getObject("MG1").Points) == keep)


def move_checks(doc, run):
    m = doc.getObject("MG2")
    before = curve(m).copy()
    ok(run("CAD.CURVE.STYLE", target="MG2", action="move_poles", moves=[{"poles": [4], "delta": pts((0, 0, 4))[0]}],
           preserve=["G2", "none"]), "drag pole 4 (a canvas move) keeping G2 at the start")
    c = curve(m)
    check("pole 4 moved by 4 mm in Z; end curvature at the start is still the arc's",
          abs(c.getPole(4).z - before.getPole(4).z - 4.0) < 1e-9 and abs(kappa(c, "start") - 1 / 30.0) < 1e-4)
    refused(run("CAD.CURVE.STYLE", target="MG2", action="move_poles", poles=[2], delta=pts((0, 0, 3))[0],
                preserve="G1"), "lifting pole 2 under G1", "not preserved")
    refused(run("CAD.CURVE.STYLE", target="MG2", action="move_poles", poles=[2], delta=pts((0, 0, 3))[0],
                degree=4), "degree on a pole move", "does not apply")


def comb_checks(doc, run):
    r = ok(run("CAD.CURVE.STYLE", target="K", action="end_curvature", end="start", curvature=0.04,
               comb_samples=11, comb_scale=25.0), "a style edit asking for an 11-tooth comb at scale 25")
    comb = artifact(r)["comb"]
    c = curve(doc.getObject("K"))
    u0, u1 = c.FirstParameter, c.LastParameter
    check(f"11 teeth (BUG-952: more only where curvature is not linear), scale {comb['scale']}, not auto",
          len(comb["samples"]) == 11 + comb["refined_samples"] and comb["refined_samples"] >= 0 and comb["scale"] == 25.0
          and not comb["auto_scale"])
    worst, outward = 0.0, True
    for sample in comb["samples"]:
        u = u0 + sample["t"] * (u1 - u0)
        k = c.curvature(u)
        tooth = (V(*sample["tip"]) - V(*sample["point"])).Length
        worst = max(worst, abs(tooth - 25.0 * k), abs(sample["curvature"] - k))
        if k > 1e-6:
            centre_dir = c.normal(u)  # towards the centre of curvature
            outward = outward and (V(*sample["tip"]) - V(*sample["point"])).dot(centre_dir) < 0
    check(f"tooth length = scale x OCC curvature at every sample (worst error {worst:.2g})", worst < 1e-6)
    check("teeth point away from the centre of curvature", outward)
    r = ok(run("CAD.CURVE.STYLE", target="K", action="end_curvature", end="start", curvature=0.04),
           "the default comb")
    comb = artifact(r)["comb"]
    longest = max(math.dist(s["tip"], s["point"]) for s in comb["samples"])
    check(f"40 teeth and the longest is a tenth of the curve length ({longest:.3f} vs {c.length() / 10:.3f})",
          len(comb["samples"]) == 40 + comb["refined_samples"] and comb["auto_scale"] and abs(longest - curve(doc.getObject("K")).length() / 10) < 1e-3)
    refused(run("CAD.CURVE.STYLE", target="K", action="end_curvature", end="start", curvature=0.04, comb_samples=1),
            "one comb tooth", ">= 2, <= 2000")
    refused(run("CAD.CURVE.STYLE", target="K", action="end_curvature", end="start", curvature=0.04, comb_scale=0.0),
            "comb scale zero", "")


def target_checks(doc, run):
    ok(run("CAD.CURVE.CREATE", kind="polyline", name="Poly", points=pts((0, 0, 0), (10, 0, 0), (10, 10, 0))), "a polyline")
    refused(run("CAD.CURVE.STYLE", target="Poly", action="end_tangent", end="start", length=mm(3)),
            "a Part polygon as target", "edits a spline made by CAD.CURVE.CREATE")
    ok(run("CAD.CURVE.CREATE", kind="spline", name="Through", points=pts((0, 0, 50), (10, 5, 50), (20, 0, 50))),
       "an interpolated spline")
    r = ok(run("CAD.CURVE.STYLE", target="Through", action="end_tangent", end="start", length=mm(4)),
           "style an interpolated spline")
    notes = [a.payload.get("note", "") for a in r.artifacts if isinstance(a.payload, dict)]  # M7 D-B041-4
    check(f"... it is converted to poles with a note ({notes})", any("interpolated" in n for n in notes)
          and doc.getObject("Through").Mode == "poles")
    ok(run("CAD.CURVE.CREATE", kind="spline", name="Loop", closed=True, degree=3, poles=pts(
        (0, 0, 60), (20, 0, 60), (20, 20, 60), (0, 20, 60), (-10, 10, 60))), "a closed spline")
    refused(run("CAD.CURVE.STYLE", target="Loop", action="end_curvature", end="start", curvature=0.1),
            "an end edit of a closed curve", "closed")
    refused(run("CAD.CURVE.STYLE", target="K", action="twirl"), "an unknown action", "must be one of")


def persistence_checks(doc, run):
    s = doc.getObject("MG2")
    before = curve(s).copy()
    path = os.path.join(tempfile.mkdtemp(), "style.FCStd")
    doc.saveAs(path)
    FoamApp.closeDocument(doc.Name)
    doc = FoamApp.openDocument(path)
    s = doc.getObject("MG2")
    s.touch()
    doc.recompute()
    check(f"after save/close/reopen the style spline recomputes unchanged ({deviation(before, curve(s)):.2g} mm)",
          s.Proxy is not None and deviation(before, curve(s)) < 1e-9)
    _, run = bind(doc)
    ok(run("CAD.CURVE.STYLE", target="MG2", action="end_curvature", end="end", curvature=0.01),
       "it styles again after reopen")
    check("... the end curvature is 0.01", abs(kappa(curve(doc.getObject("MG2")), "end") - 0.01) < 1e-9)
    return doc


def main():
    doc = FoamApp.newDocument("StyleSpline")
    _, run = bind(doc)
    try:
        tangent_checks(doc, run)
        curvature_checks(doc, run)
        degree_checks(doc, run)
        match_checks(doc, run)
        move_checks(doc, run)
        comb_checks(doc, run)
        target_checks(doc, run)
        doc = persistence_checks(doc, run)
    finally:
        FoamApp.closeDocument(doc.Name)
    print("STYLE SPLINE: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
