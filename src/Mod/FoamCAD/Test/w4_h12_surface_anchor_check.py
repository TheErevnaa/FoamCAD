# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W4 round 2, H-12: BUG-1840 trim pick anchors (tool side, migration, cut landing) and BUG-1841
bounded refine ladder.  Route: "headless facade" (FoamCADCmd), oracles are plane arithmetic and the analytic
Z(x, y) of the N9-24 oracle, never the object under test.

Run: FoamCADCmd -c "import runpy,sys; sys.argv=['x']; runpy.run_path(r'<this file>', run_name='__main__')"
"""

from __future__ import annotations

import math
import os
import sys
import tempfile
import time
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
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

V = FoamApp.Vector
passed = failed = 0


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- %s" % detail) if detail else ""), flush=True)


def mm(v):
    return Quantity(float(v), "mm")


def session(name):
    doc = FoamApp.newDocument(name)
    doc.UndoMode = 1
    facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
    register_all(facade)

    def run(operation, **params):
        return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))

    return doc, run


def rect(x0, x1, y0, y1, z0, z1, fixed):
    """A planar quad: fixed='x'/'y'/'z' names the constant axis (value x0/y0/z0)."""
    if fixed == "z":
        pts = [V(x0, y0, z0), V(x1, y0, z0), V(x1, y1, z0), V(x0, y1, z0)]
    elif fixed == "x":
        pts = [V(x0, y0, z0), V(x0, y1, z0), V(x0, y1, z1), V(x0, y0, z1)]
    else:
        pts = [V(x0, y0, z0), V(x1, y0, z0), V(x1, y0, z1), V(x0, y0, z1)]
    return Part.Face(Part.makePolygon(pts + [pts[0]]))


def shape_holder(doc, name, face):
    o = doc.addObject("Part::Feature", name)
    o.Shape = face
    doc.recompute()
    return o


def mutual_case():
    """Mutual trim of a horizontal target (z = 0, 100 x 100) by a vertical tool (x = 50): keep the target's
    x > 50 piece and the tool's upper (z > 0) piece.  Then move the tool 5 mm in x."""
    doc, run = session("H12Mutual")
    try:
        shape_holder(doc, "Target", rect(0, 100, 0, 100, 0, 0, "z"))
        tool = shape_holder(doc, "Tool", rect(50, 50, 0, 100, -30, 30, "x"))
        r = run("CAD.SURFACE.TRIM", name="MT", target="Target.Face1", tool="Tool.Face1", mutual=True,
                keep=[[mm(75), mm(50), mm(0)], [mm(50), mm(50), mm(20)]])
        check("mutual trim made", r.succeeded, r.message[:160])
        trim = doc.getObject("MT")
        if trim is None:
            return
        a0 = trim.Shape.Area
        check("before the move: area 5000 (target x>50) + 3000 (tool z>0) = 8000", abs(a0 - 8000) < 1, "%.3f" % a0)
        raw = trim.Anchors
        check("anchors v2 record the tool-side pick as a tool face", '"tool"' in raw and '"version": 2' in raw, raw[:200])
        # old documents (saved before BUG-1840, picks still on the faces): no Anchors property at all
        trim.removeProperty("Anchors")
        trim.removeProperty("AnchorNote")
        path = os.path.join(tempfile.mkdtemp(prefix="h12_"), "old.FCStd")
        doc.saveAs(path)
        FoamApp.closeDocument(doc.Name)
        doc = FoamApp.openDocument(path)
        trim = doc.getObject("MT")
        tool = doc.getObject("Tool")
        check("old document: Anchors derived on load, source and tool pick",
              "Anchors" in trim.PropertiesList and '"version": 2' in trim.Anchors and '"tool"' in trim.Anchors,
              trim.Anchors[:160] if "Anchors" in trim.PropertiesList else "no property")
        check("old document: the migration is recorded (%s)" % trim.AnchorNote[:60], trim.AnchorNote.startswith("migrated"))
        tool.Shape = rect(55, 55, 0, 100, -30, 30, "x")
        doc.recompute()
        check("BUG-1840 tool side: tool moved 5 mm after reopening the old document, the trim follows (%s)" % trim.State,
              "Invalid" not in trim.State and "Touched" not in trim.State)
        check("after the move: area 4500 + 3000 = 7500", abs(trim.Shape.Area - 7500) < 1, "%.3f" % trim.Shape.Area)
        check("the kept tool piece is at x = 55 (it carried its pick with it)",
              any(abs(v.X - 55) < 1e-6 for v in trim.Shape.Vertexes))
        tool.Shape = rect(60, 60, 0, 100, -30, 30, "x")
        doc.recompute()
        check("a second move (to x = 60) follows too: area 4000 + 3000", abs(trim.Shape.Area - 7000) < 1, "%.3f" % trim.Shape.Area)

        # a v1 anchor list (source picks only, tool pick None) is upgraded while the picks are still on the faces
        tool.Shape = rect(50, 50, 0, 100, -30, 30, "x")
        doc.recompute()
        trim.Anchors = "[[0, 0.75, 0.5], null]"
        trim.touch()
        doc.recompute()
        check("v1 anchors upgraded to v2 with the tool pick anchored", '"version": 2' in trim.Anchors and '"tool"' in trim.Anchors,
              trim.Anchors[:160])
        tool.Shape = rect(52, 52, 0, 100, -30, 30, "x")
        doc.recompute()
        check("v1 upgrade: after a 2 mm tool move the area is 4800 + 3000 = 7800", abs(trim.Shape.Area - 7800) < 1,
              "%s %.3f" % (trim.State, trim.Shape.Area))
        FoamApp.closeDocument(doc.Name)
    except Exception:  # noqa: BLE001
        import traceback
        check("mutual case ran without an exception", False, traceback.format_exc()[-400:])
        try:
            FoamApp.closeDocument(doc.Name)
        except Exception:  # noqa: BLE001
            pass


def cut_case():
    """A recompute whose anchored point lands exactly on a cut keeps the nearest piece with a warning."""
    doc, run = session("H12Cut")
    try:
        shape_holder(doc, "Target", rect(0, 100, 0, 80, 0, 0, "z"))
        tool = shape_holder(doc, "Tool", rect(60, 60, -10, 90, -10, 10, "x"))
        r = run("CAD.SURFACE.TRIM", name="CT", target="Target.Face1", tool="Tool.Face1", keep=[[mm(80), mm(40), mm(0)]])
        check("single trim made", r.succeeded, r.message[:160])
        trim = doc.getObject("CT")
        if trim is None:
            return
        check("before: kept piece x 60..100 = 3200", abs(trim.Shape.Area - 3200) < 1, "%.3f" % trim.Shape.Area)
        tool.Shape = rect(80, 80, -10, 90, -10, 10, "x")  # the cut now passes through the picked point
        doc.recompute()
        check("BUG-1840 cut landing: the recompute does not fail (%s)" % trim.State, "Invalid" not in trim.State)
        check("... it keeps the side nearest the original pick (x 80..100 = 1600)", abs(trim.Shape.Area - 1600) < 1,
              "%.3f" % trim.Shape.Area)
        check("... and says so (AnchorNote: %s)" % trim.AnchorNote[:90], "landed on a cut" in trim.AnchorNote)
        tool.Shape = rect(70, 70, -10, 90, -10, 10, "x")
        doc.recompute()
        check("moving off the cut clears the note and keeps x 70..100 = 2400",
              trim.AnchorNote == "" and abs(trim.Shape.Area - 2400) < 1, "%r %.3f" % (trim.AnchorNote, trim.Shape.Area))
        # the creation path still refuses a point on a cut: the user must choose
        r2 = run("CAD.SURFACE.TRIM", name="CT2", target="Target.Face1", tool="Tool.Face1", keep=[[mm(70), mm(40), mm(0)]])
        check("creating a trim with the pick on the cut is still refused", not r2.succeeded and "cut" in (r2.message or ""),
              (r2.message or "")[:120])
        FoamApp.closeDocument(doc.Name)
    except Exception:  # noqa: BLE001
        import traceback
        check("cut case ran without an exception", False, traceback.format_exc()[-400:])
        try:
            FoamApp.closeDocument(doc.Name)
        except Exception:  # noqa: BLE001
            pass


def zf(x, y):
    return 20.0 * math.sin(x / 50.0) * math.cos(y / 40.0)


def ladder_case():
    """BUG-1841: the refine ladder is time-boxed, stops on a plateau, and reports the best fit + samples tried."""
    from foamcad.cad import network  # noqa: PLC0415

    doc = FoamApp.newDocument("H12Ladder")
    try:
        def spline(pts):
            c = Part.BSplineCurve()
            c.interpolate(Points=pts)
            return c.toShape()

        profiles = [("P%d" % y, spline([V(100.0 * k / 20, y, zf(100.0 * k / 20, y)) for k in range(21)])) for y in (0, 20, 40, 60, 80)]
        guides = [("G%d" % x, spline([V(x, 80.0 * k / 20, zf(x, 80.0 * k / 20)) for k in range(21)])) for x in (0, 50, 100)]
        # reachable: a 0.01 mm tolerance from 12 samples
        t0 = time.monotonic()
        _, rep = network.gordon_refined(profiles, guides, 12, 0.01)
        check("reachable tolerance: ladder ends within 0.01 mm and reports its rungs %s" % rep["samples_tried"],
              network.worst_fit(rep) <= 0.01 and rep["samples_tried"] and rep["samples_tried"][0]["samples"] == 12)
        # unreachable: 1e-9 mm
        t0 = time.monotonic()
        try:
            network.gordon_refined(profiles, guides, 12, 1e-9)
            check("unreachable tolerance is refused", False, "no error")
        except network.NetworkError as exc:
            took = time.monotonic() - t0
            msg = str(exc)
            check("unreachable tolerance reports quickly (took %.1f s, well inside the %g s budget)" % (took, network.REFINE_BUDGET_S),
                  took < network.REFINE_BUDGET_S / 2)
            check("... the message names the best fit and every samples value tried: %s" % msg[:230],
                  "at best" in msg and "tried 12:" in msg and "cannot reach the tolerance" in msg and "mm)" in msg)
        # time box: a zero budget stops after the first rung
        t0 = time.monotonic()
        try:
            network.gordon_refined(profiles, guides, 12, 1e-9, budget_s=0.0)
            check("zero budget with an unreachable tolerance is refused", False, "no error")
        except network.NetworkError as exc:
            msg = str(exc)
            check("zero budget: only the first rung is tried and the budget is named: %s" % msg[-160:],
                  "tried 12:" in msg and "16:" not in msg and "budget" in msg)
        # with an allowance (the fit the feature was created with) the best result is kept
        _, rep = network.gordon_refined(profiles, guides, 12, 1e-9, allowed=1.0)
        check("allowed fit keeps the best result and still lists the rungs", len(rep["samples_tried"]) >= 1)
    except Exception:  # noqa: BLE001
        import traceback
        check("ladder case ran without an exception", False, traceback.format_exc()[-400:])
    finally:
        FoamApp.closeDocument(doc.Name)


def main():
    mutual_case()
    cut_case()
    ladder_case()
    print("H-12 ANCHOR/LADDER: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
