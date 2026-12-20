"""Headless native check: CAD.CURVE.EDIT (SM-17), pole and knot editing of splines.

Through the Facade, on real FoamCAD geometry:

- move_poles: an interior pole moves by a typed delta with G1 kept at both
  ends; the end tangents and points are unchanged; moving the pole next to
  an end off its tangent under G1, or along it under G2, is refused with
  the curve unchanged; a free end ("none") lets the end pole move;
- insert_knot / remove_knot: an inserted knot keeps the shape and removes
  again exactly; an original knot is refused within 0.001 mm and removed
  within a looser bound that the measured deviation respects;
- raise_degree keeps the shape; a lower degree is refused;
- refusals: parameters of another action, a polyline, a helix, a spline
  through linked vertices, preserve on a closed curve;
- an interpolated spline is converted to poles with a note (M7 D-B041-4: not a warning);
- a blend on the curve's start follows a start-pole move;
- save, close, reopen: knots and multiplicities persist, the shape is the
  same, and the curve edits again.
"""

from __future__ import annotations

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


def artifact(result, kind):
    return next((a.payload for a in result.artifacts if a.kind == kind), None)


def curve(obj):
    return obj.Shape.Edges[0].Curve


def deviation(a, b, n=200):
    """Largest distance from curve a, sampled, to curve b."""
    worst = 0.0
    for i in range(n + 1):
        p = a.value(a.FirstParameter + (a.LastParameter - a.FirstParameter) * i / n)
        worst = max(worst, (b.value(b.parameter(p)) - p).Length)
    return worst


def ends(c):
    """(start point, start unit tangent, end point, end unit tangent)."""
    u0, u1 = c.FirstParameter, c.LastParameter
    return c.value(u0), c.tangent(u0)[0], c.value(u1), c.tangent(u1)[0]


def same_ends(a, b, tol=1e-7):
    return all((x - y).Length <= tol for x, y in zip(ends(a), ends(b)))


POLES = [(0, 0, 0), (10, 10, 0), (20, 0, 0), (30, -10, 0), (40, 0, 0), (50, 10, 0)]


def pole_checks(doc, run):
    ok(run("CAD.CURVE.CREATE", kind="spline", name="S", poles=pts(*POLES), degree=3), "pole spline S")
    s = doc.getObject("S")
    ok(run("CAD.CURVE.CREATE", kind="spline", name="Rail", points=pts((70, 20, 0), (90, 30, 5), (110, 20, 0))),
       "second rail")
    ok(run("CAD.CURVE.BLEND", name="Bridge", start="S", start_end="start", end="Rail", end_end="start",
           continuity="G1"), "a G1 blend from S's start")
    before = curve(s).copy()

    r = ok(run("CAD.CURVE.EDIT", target="S", action="move_poles", poles=[3], delta=pts((0, 0, 5))[0],
               preserve="G1"), "move pole 3 by +5 mm Z keeping G1 at both ends")
    after = curve(s)
    a = artifact(r, "curve_edit") or {}
    check(f"pole 3 moved by exactly the delta ({after.getPole(3)})", (after.getPole(3) - V(20, 0, 5)).Length < 1e-9)
    check("the other poles did not move",
          all((after.getPole(i) - V(*POLES[i - 1])).Length < 1e-9 for i in (1, 2, 4, 5, 6)))
    check("end points and end tangents are unchanged", same_ends(before, after))
    check(f"the edit is stored in the definition (Mode {s.Mode}, Points[2] {s.Points[2]})",
          s.Mode == "poles" and (s.Points[2] - V(20, 0, 5)).Length < 1e-9)
    check(f"the artifact reports the move ({a.get('moved_poles')}, {a.get('preserved')}, "
          f"deviation {a.get('deviation_mm')})",
          a.get("moved_poles") == [3] and a.get("preserved") == ["G1", "G1"] and a.get("deviation_mm", 0) > 1)
    check("S is reported modified, not created",
          [e.identifier for e in r.modified if e.identifier == "S"] and not r.created)

    before = curve(s).copy()
    points_before = list(s.Points)
    refused(run("CAD.CURVE.EDIT", target="S", action="move_poles", poles=[2], delta=pts((0, 0, 3))[0],
                preserve="G1"), "lifting pole 2 off the start tangent under G1", "G1 at the start is not preserved")
    check("... and the definition is unchanged", list(s.Points) == points_before)
    ok(run("CAD.CURVE.EDIT", target="S", action="move_poles", poles=[2], delta=pts((2, 2, 0))[0],
           preserve="G1"), "sliding pole 2 along the start tangent under G1")
    check("... keeps the start point and tangent", same_ends(before, curve(s)))
    refused(run("CAD.CURVE.EDIT", target="S", action="move_poles", poles=[2], delta=pts((2, 2, 0))[0],
                preserve=["G2", "G0"]), "the same slide under G2", "G2 at the start is not preserved")
    r = ok(run("CAD.CURVE.EDIT", target="S", action="move_poles", poles=[1], delta=pts((0, -4, 0))[0],
               preserve=["none", "G2"]), "moving the start pole with the start free and G2 at the end")
    check("... the start moved and the end kept its point and tangent",
          (curve(s).getPole(1) - V(0, -4, 0)).Length < 1e-9 and same_ends(before, curve(s)) is False
          and all((x - y).Length < 1e-7 for x, y in zip(ends(before)[2:], ends(curve(s))[2:])))
    bridge = doc.getObject("Bridge").Shape.Edges[0]
    check(f"the downstream blend recomputed from the edited definition (starts at {bridge.Vertexes[0].Point})",
          doc.getObject("Bridge").Shape.isValid()
          and min((v.Point - V(0, -4, 0)).Length for v in bridge.Vertexes) < 1e-6)
    refused(run("CAD.CURVE.EDIT", target="S", action="move_poles", poles=[7], delta=pts((1, 0, 0))[0]),
            "pole 7 of a 6-pole curve", "indices 1..6")
    refused(run("CAD.CURVE.EDIT", target="S", action="move_poles", poles=[2], delta=pts((1, 0, 0))[0],
                degree=4), "degree with move_poles", "not apply to move_poles")
    refused(run("CAD.CURVE.EDIT", target="S", action="smooth"), "an unknown action", "action must be one of")

    # SM-40: a canvas session commits its drags as one moves list, one revision
    before = curve(s).copy()
    r = ok(run("CAD.CURVE.EDIT", target="S", action="move_poles",
               moves=[{"poles": [3], "delta": pts((0, 0, 1))[0]}, {"poles": [3, 4], "delta": pts((1, 0, 0))[0]}]),
           "two move groups in one call")
    check("... a pole named twice gets the sum of its deltas",
          (curve(s).getPole(3) - before.getPole(3) - V(1, 0, 1)).Length < 1e-9
          and (curve(s).getPole(4) - before.getPole(4) - V(1, 0, 0)).Length < 1e-9
          and (artifact(r, "curve_edit") or {}).get("moved_poles") == [3, 4])
    refused(run("CAD.CURVE.EDIT", target="S", action="move_poles", moves=[{"poles": [3], "delta": pts((0, 0, 1))[0]}],
                poles=[2], delta=pts((1, 0, 0))[0]), "moves with poles and delta", "not both")


def knot_checks(doc, run):
    s = doc.getObject("S")
    before = curve(s).copy()
    knots = before.NbKnots
    r = ok(run("CAD.CURVE.EDIT", target="S", action="insert_knot", parameter=0.3), "insert a knot at 0.3")
    check(f"one knot and one pole more ({curve(s).NbKnots} knots, {curve(s).NbPoles} poles), shape unchanged "
          f"({deviation(before, curve(s)):.2g} mm)",
          curve(s).NbKnots == knots + 1 and curve(s).NbPoles == before.NbPoles + 1
          and deviation(before, curve(s)) < 1e-6)
    check(f"the knots are stored in the definition ({len(s.Knots)} knots, mults {list(s.Mults)})",
          len(s.Knots) == knots + 1 and sum(s.Mults) == curve(s).NbPoles + curve(s).Degree + 1)
    inserted = curve(s).getKnots().index(min(curve(s).getKnots(), key=lambda k: abs(k - (artifact(r, "curve_edit")
                                                                                         or {}).get("knot_value", -1)))) + 1
    ok(run("CAD.CURVE.EDIT", target="S", action="remove_knot", knot=inserted),
       f"removing the inserted knot {inserted} within the default 0.01 mm")
    check(f"... back to {knots} knots with the same shape", curve(s).NbKnots == knots and deviation(before, curve(s)) < 1e-6)
    points_before = list(s.Points)
    refused(run("CAD.CURVE.EDIT", target="S", action="remove_knot", knot=2, tolerance=mm(0.001)),
            "removing an original knot within 0.001 mm", "cannot be removed within 0.001 mm")
    check("... and the definition is unchanged", list(s.Points) == points_before)
    r = ok(run("CAD.CURVE.EDIT", target="S", action="remove_knot", knot=2, tolerance=mm(50)),
           "removing it within 50 mm")
    a = artifact(r, "curve_edit") or {}
    check(f"the measured deviation is reported and within the bound ({a.get('deviation_mm')} mm, "
          f"measured {deviation(before, curve(s)):.4g})",
          0 < a.get("deviation_mm", -1) <= 50 and abs(a["deviation_mm"] - deviation(before, curve(s))) < 1e-6)
    refused(run("CAD.CURVE.EDIT", target="S", action="remove_knot", knot=1), "removing an end knot", "interior knot")
    refused(run("CAD.CURVE.EDIT", target="S", action="insert_knot", parameter=1.0), "a knot at the end",
            "parameter must be a number (> 0, < 1)")
    refused(run("CAD.CURVE.EDIT", target="S", action="insert_knot", parameter=0.5, multiplicity=4),
            "multiplicity above the degree", "multiplicity must be 1..3")
    before = curve(s).copy()
    ok(run("CAD.CURVE.EDIT", target="S", action="raise_degree", degree=5), "raise the degree to 5")
    check(f"degree 5, shape unchanged ({deviation(before, curve(s)):.2g} mm)",
          curve(s).Degree == 5 and s.Degree == 5 and deviation(before, curve(s)) < 1e-6)
    refused(run("CAD.CURVE.EDIT", target="S", action="raise_degree", degree=4), "lowering the degree",
            "above the current 5")


def other_target_checks(doc, run):
    ok(run("CAD.CURVE.CREATE", kind="spline", name="Interp", points=pts((0, 0, 20), (10, 5, 20), (20, 0, 20),
                                                                      (30, 5, 20))), "interpolated spline")
    obj = doc.getObject("Interp")
    before = curve(obj).copy()
    r = ok(run("CAD.CURVE.EDIT", target="Interp", action="raise_degree", degree=4), "editing an interpolated spline")
    notes = [a.payload.get("note", "") for a in r.artifacts if isinstance(a.payload, dict)]
    check(f"... converts it to poles with a note, not a warning ({notes}, {r.warnings})",
          obj.Mode == "poles" and any("now defined by its" in n for n in notes)
          and not any("now defined by its" in w for w in r.warnings)
          and deviation(before, curve(obj)) < 1e-6)
    ok(run("CAD.CURVE.CREATE", kind="polyline", name="Poly", points=pts((0, 0, 40), (10, 0, 40), (10, 10, 40))),
       "polyline")
    refused(run("CAD.CURVE.EDIT", target="Poly", action="raise_degree", degree=4), "a polyline", "edits a spline")
    ok(run("CAD.CURVE.CREATE", kind="helix", name="Hx", radius=mm(5), pitch=mm(2), height=mm(6)), "helix")
    refused(run("CAD.CURVE.EDIT", target="Hx", action="raise_degree", degree=4), "a helix", "edits a spline")
    ok(run("CAD.PRIMITIVE.CREATE", kind="box", name="Box", length=mm(10), width=mm(10), height=mm(10)), "box")
    ok(run("CAD.CURVE.CREATE", kind="spline", name="ByVertex",
           vertices=["Box.Vertex1", "Box.Vertex3", "Box.Vertex7"]), "spline through box vertices")
    refused(run("CAD.CURVE.EDIT", target="ByVertex", action="raise_degree", degree=4), "a vertex-linked spline",
            "linked vertices")
    ok(run("CAD.CURVE.CREATE", kind="spline", name="Loop", closed=True, degree=3,
           poles=pts((0, 0, 60), (20, 0, 60), (20, 20, 60), (0, 20, 60), (-10, 10, 60))), "closed pole spline")
    refused(run("CAD.CURVE.EDIT", target="Loop", action="move_poles", poles=[2], delta=pts((0, 0, 1))[0],
                preserve="G0"), "preserve on a closed curve", "this curve is closed")
    loop = doc.getObject("Loop")
    before = curve(loop).copy()
    ok(run("CAD.CURVE.EDIT", target="Loop", action="insert_knot", parameter=0.5), "insert a knot in the closed curve")
    check("... it stays closed and periodic with the same shape",
          curve(loop).isPeriodic() and loop.Shape.Edges[0].isClosed() and deviation(before, curve(loop)) < 1e-6)


def persistence_checks(doc, run):
    s = doc.getObject("S")
    before, knots, mults = curve(s).copy(), list(s.Knots), list(s.Mults)
    path = os.path.join(tempfile.mkdtemp(), "curve_edit.FCStd")
    doc.saveAs(path)
    FoamApp.closeDocument(doc.Name)
    doc = FoamApp.openDocument(path)
    s = doc.getObject("S")
    s.touch()
    doc.recompute()
    check(f"after save/close/reopen S recomputes with the same knots and shape "
          f"({deviation(before, curve(s)):.2g} mm)",
          s.Proxy is not None and list(s.Knots) == knots and list(s.Mults) == mults
          and deviation(before, curve(s)) < 1e-9)
    _, run = bind(doc)
    ok(run("CAD.CURVE.EDIT", target="S", action="move_poles", poles=[4], delta=pts((0, 0, -2))[0],
           preserve="G2"), "a G2-preserving pole move after reopen")
    check("... keeps the end points and tangents", same_ends(before, curve(doc.getObject("S"))))
    return doc


def main():
    doc = FoamApp.newDocument("CurveEdit")
    _, run = bind(doc)
    try:
        pole_checks(doc, run)
        knot_checks(doc, run)
        other_target_checks(doc, run)
        doc = persistence_checks(doc, run)
    finally:
        FoamApp.closeDocument(doc.Name)
    print("CURVE EDIT: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
