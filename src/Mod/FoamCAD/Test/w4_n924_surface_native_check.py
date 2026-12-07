# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-015 W4 N9-24: surface to solid, headless facade chain (route: "headless facade").

Curves -> guided skin (Gordon) -> numeric continuity + deviation -> trim -> sew -> thicken -> upstream change
-> export (STEP re-read in a separate process).  Oracles are declared in
Plan/artifacts/plan015-W4-20261024/N9-24/ORACLE.md and come from the analytic function Z(x, y), never from
the object under test.

Run (FoamCADCmd does not fire __main__ by itself):
  FoamCADCmd -c "import runpy,sys; sys.argv=['x']; runpy.run_path(r'<this file>', run_name='__main__')"
"""

from __future__ import annotations

import math
import os
import subprocess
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
from foamcad.publish.handlers import register_all as register_publish  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

V = FoamApp.Vector
passed = failed = 0
THICKNESS = 2.0
LIFT = 1.2
BIG_LIFT = 3.0
EVIDENCE = Path(os.path.join((os.environ.get("P24_CHECK_EVIDENCE") or tempfile.gettempdir()), "foamcad-w4_n924_surface_native_check"))


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- %s" % detail) if detail else ""), flush=True)


def mm(v):
    return Quantity(float(v), "mm")


def pts(*points):
    return [[mm(c) for c in p] for p in points]


# ------------------------------------------------------------------ analytic oracle
def zf(x, y):
    return 20.0 * math.sin(x / 50.0) * math.cos(y / 40.0)


def zx(x, y):
    return 20.0 / 50.0 * math.cos(x / 50.0) * math.cos(y / 40.0)


def zy(x, y):
    return -20.0 / 40.0 * math.sin(x / 50.0) * math.sin(y / 40.0)


def area_oracle(x0, x1, y0, y1, n=200):
    """Simpson integral of sqrt(1+zx^2+zy^2) over the rectangle."""
    def w(i):
        return 1 if i in (0, n) else (4 if i % 2 else 2)
    hx, hy = (x1 - x0) / n, (y1 - y0) / n
    total = 0.0
    for i in range(n + 1):
        x = x0 + i * hx
        for j in range(n + 1):
            y = y0 + j * hy
            total += w(i) * w(j) * math.sqrt(1 + zx(x, y) ** 2 + zy(x, y) ** 2)
    return total * hx * hy / 9.0


def analytic_points(x0, x1, y0, y1, n=15):
    return [(x0 + (x1 - x0) * i / (n - 1), y0 + (y1 - y0) * j / (n - 1)) for i in range(n) for j in range(n)]


def dist_to(shape, x, y):
    return Part.Vertex(V(x, y, zf(x, y))).distToShape(shape)[0]


# ------------------------------------------------------------------ session
def session(name):
    doc = FoamApp.newDocument(name)
    doc.UndoMode = 1
    graph = RevisionGraph()
    facade = Facade(document=doc, graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
    register_all(facade)
    register_publish(facade)

    def run(operation, **params):
        return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))

    return doc, graph, run


def artifact(result, kind):
    return next((a.payload for a in result.artifacts if a.kind == kind), None) or {}


def made(doc, result, label):
    ok = result.succeeded and bool(result.created)
    check("%s succeeds" % label, ok, "" if ok else (result.message or "no object created"))
    return doc.getObject(result.created[0].identifier) if ok else None


def build_curves(run, x0, tag):
    """Five sections along x (y = 0, 20, 40, 60, 80) and three guides along y, all interpolated on Z(x, y)."""
    xs = [x0, x0 + 50, x0 + 100]
    ys = (0, 20, 40, 60, 80)
    names_s, names_g = [], []
    for y in ys:
        n = "%s_y%d" % (tag, y)
        r = run("CAD.CURVE.CREATE", kind="spline", name=n,
                points=pts(*[(x0 + 100.0 * k / 20, y, zf(x0 + 100.0 * k / 20, y)) for k in range(21)]))
        check("section %s" % n, r.succeeded, r.message if not r.succeeded else "")
        names_s.append(r.created[0].identifier if r.succeeded else n)
    for x in xs:
        n = "G%s_x%d" % (tag, x)
        r = run("CAD.CURVE.CREATE", kind="spline", name=n,
                points=pts(*[(x, 80.0 * k / 20, zf(x, 80.0 * k / 20)) for k in range(21)]))
        check("guide %s" % n, r.succeeded, r.message if not r.succeeded else "")
        names_g.append(r.created[0].identifier if r.succeeded else n)
    return names_s, names_g


def main():
    doc, graph, run = session("W4N924")
    out = {}
    try:
        # ---- 1 curves + guided skins
        sa, ga = build_curves(run, 0, "A")
        sb, gb = build_curves(run, 100, "B")
        ra = run("CAD.LOFT", name="SkinA", sections=sa, guides=ga)
        skin_a = made(doc, ra, "guided skin A")
        rb = run("CAD.LOFT", name="SkinB", sections=sb, guides=gb)
        skin_b = made(doc, rb, "guided skin B")
        if skin_a is None or skin_b is None:
            return 1
        rep = artifact(ra, "network_report")
        worst = max([i["max_distance_mm"] for i in rep.get("profiles", []) + rep.get("guides", [])] or [-1])
        check("skin A method gordon, 8 curves within 0.01 mm", rep.get("method") == "gordon" and 0 <= worst <= 0.01,
              "method %s worst %s" % (rep.get("method"), worst))
        check("skin A one valid face", skin_a.Shape.isValid() and len(skin_a.Shape.Faces) == 1)
        print("  skin A report keys: %s" % sorted(rep), flush=True)

        # ---- analytic deviation of the skins (independent distances)
        for obj, rect in ((skin_a, (0, 100, 0, 80)), (skin_b, (100, 200, 0, 80))):
            worst = max(dist_to(obj.Shape, x, y) for x, y in analytic_points(*rect))
            check("%s lies on Z(x,y): worst of 225 analytic points %.4g mm <= 0.05" % (obj.Name, worst), worst <= 0.05)
            want = area_oracle(*rect)
            check("%s area %.2f vs analytic %.2f (0.2 pct)" % (obj.Name, obj.Shape.Area, want),
                  abs(obj.Shape.Area - want) / want <= 0.002)

        # ---- 2 numeric continuity at the A/B seam + deviation tool
        r = run("CAD.SURFACE.CONTINUITY", first="SkinA.Face1", second="SkinB.Face1")
        c = artifact(r, "surface_continuity_report")
        check("CONTINUITY A/B reports numbers", r.succeeded and "g0" in c and "g1" in c, r.message[:120])
        print("  CONT g0 %s g1 %s g2 %s orient %s" % (c.get("g0"), c.get("g1"), c.get("g2"), c.get("orientation")), flush=True)
        g0 = c.get("g0", {})
        g1 = c.get("g1", {})
        check("seam G0 gap <= 0.01 mm (analytic seam is continuous)", g0.get("max_gap_mm", 9) <= 0.01, str(g0))
        check("seam G1 angle <= 0.5 deg (analytic seam is smooth)", g1.get("max_angle_deg", 9) <= 0.5, str(g1))
        out["seam_before"] = {"g0": g0.get("max_gap_mm"), "g1": g1.get("max_angle_deg"),
                              "g2": c.get("g2", {}).get("max_difference_per_mm")}
        # seam repair: MATCH B to A (G1), then re-measure the seam numerically
        rm = run("CAD.SURFACE.MATCH", name="MatchB", target="SkinB.Face1", reference="SkinA.Face1", continuity="G1")
        match_b = made(doc, rm, "MATCH B to A at G1")
        use_b = "SkinB"
        if match_b is not None:
            r2 = run("CAD.SURFACE.CONTINUITY", first="SkinA.Face1", second="MatchB.Face1")
            c2 = artifact(r2, "surface_continuity_report")
            g0b, g1b = c2.get("g0", {}), c2.get("g1", {})
            print("  after MATCH: g0 %s g1 %s g2 %s" % (g0b.get("max_gap_mm"), g1b.get("max_angle_deg"),
                                                         c2.get("g2", {}).get("max_difference_per_mm")), flush=True)
            check("after MATCH the seam G1 is measured <= 0.5 deg and no worse than before (%.4f -> %.4f)"
                  % (g1.get("max_angle_deg", 0), g1b.get("max_angle_deg", 9)),
                  g1b.get("max_angle_deg", 9) <= 0.5 and g1b.get("max_angle_deg", 9) <= g1.get("max_angle_deg", 0) + 1e-9)
            check("after MATCH the seam G0 gap <= 0.01 mm", g0b.get("max_gap_mm", 9) <= 0.01)
            out["seam_after"] = {"g0": g0b.get("max_gap_mm"), "g1": g1b.get("max_angle_deg"),
                                 "g2": c2.get("g2", {}).get("max_difference_per_mm")}
            use_b = "MatchB"
        points = [[mm(p[0]), mm(p[1]), mm(zf(p[0], p[1]))] for p in analytic_points(1, 99, 1, 79, 10)]
        r = run("CAD.SURFACE.DEVIATION", target="SkinA", points=points, tolerance=mm(0.05))
        d = artifact(r, "surface_deviation_report")
        mx = d.get("max_mm")
        check("DEVIATION skin A vs 100 analytic points <= 0.05 mm", r.succeeded and mx is not None and mx <= 0.05,
              "max %s status %s" % (mx, d.get("status")))
        # known-offset control: the same skin offset 0.5 mm must read 0.5
        ro = run("CAD.SURFACE.OFFSET", name="SkinAOff", source="SkinA", distance=mm(0.5))
        if made(doc, ro, "control offset 0.5 mm"):
            r = run("CAD.SURFACE.DEVIATION", target="SkinA", reference="SkinAOff")
            d2 = artifact(r, "surface_deviation_report")
            check("DEVIATION control: A vs A+0.5 mm reads 0.5 +/- 0.02", abs((d2.get("max_mm") or 0) - 0.5) <= 0.02,
                  "max %s" % d2.get("max_mm"))
            doc.removeObject("SkinAOff")
            doc.recompute()

        # ---- 3 trim: cut skin A with the plane x = 60, keep x > 60
        plane = doc.addObject("Part::Feature", "CutPlane")
        plane.Shape = Part.makePlane(200, 200, V(60, -40, -60), V(1, 0, 0), V(0, 1, 0))  # normal X? fixed below
        plane.Shape = Part.Face(Part.makePolygon([V(60, -20, -40), V(60, 120, -40), V(60, 120, 40), V(60, -20, 40),
                                                  V(60, -20, -40)]))
        doc.recompute()
        r = run("CAD.SURFACE.TRIM", name="TrimA", target="SkinA.Face1", tool="CutPlane.Face1",
                keep=[[mm(80), mm(40), mm(zf(80, 40))]])
        trim_a = made(doc, r, "trim skin A at x=60 (keep x>60)")
        if trim_a is not None:
            want = area_oracle(60, 100, 0, 80)
            check("trimmed A area %.2f vs analytic %.2f (0.5 pct)" % (trim_a.Shape.Area, want),
                  abs(trim_a.Shape.Area - want) / want <= 0.005)
            check("trimmed A: one valid face", trim_a.Shape.isValid() and len(trim_a.Shape.Faces) == 1,
                  "faces %d" % len(trim_a.Shape.Faces))
            print("  trim report: %s" % artifact(r, "trim_report"), flush=True)

        # ---- 4 sew trimmed A + B, loosen G0 first via MATCH? measure first
        if trim_a is not None:
            r = run("CAD.SURFACE.SEW", name="SewAB", sources=["TrimA", use_b], tolerance=mm(0.05))
            sew = made(doc, r, "sew trimmed A + skin B")
            if sew is not None:
                want = area_oracle(60, 200, 0, 80)
                rep = artifact(r, "sew_report")
                print("  sew report: %s" % {k: rep.get(k) for k in ("free_edges", "closed", "faces", "max_gap_mm")}, flush=True)
                check("sewn area %.2f vs analytic %.2f (0.5 pct)" % (sew.Shape.Area, want),
                      abs(sew.Shape.Area - want) / want <= 0.005)
                check("sewn shape is one valid shell of 2 faces", sew.Shape.isValid() and len(sew.Shape.Faces) == 2
                      and len(sew.Shape.Shells) == 1, "faces %d shells %d" % (len(sew.Shape.Faces), len(sew.Shape.Shells)))
                # ---- 5 thicken
                r = run("CAD.SURFACE.THICKEN", name="Thick", source="SewAB", thickness=mm(THICKNESS), side="normal")
                thick = made(doc, r, "thicken the sewn shell 2 mm")
                if thick is not None:
                    vol = thick.Shape.Volume
                    want_v = THICKNESS * want
                    check("thicken: valid closed solid", thick.Shape.isValid() and len(thick.Shape.Solids) == 1,
                          "solids %d" % len(thick.Shape.Solids))
                    check("thicken volume %.1f vs t*area %.1f (1.5 pct)" % (vol, want_v), abs(abs(vol) - want_v) / want_v <= 0.015)
                    out["vol_before"] = abs(vol)
                    # ---- 6 upstream change: lift pole 11 of the middle section
                    # 6a an edit that moves a section off a guide crossing is refused and rolled back
                    def signature():
                        return {n: (round(doc.getObject(n).Shape.Area, 6), round(doc.getObject(n).Shape.Volume, 6),
                                    tuple(round(c, 6) for c in doc.getObject(n).Shape.CenterOfMass))
                                for n in ("A_y40", "SkinA", "TrimA", "SewAB", "Thick")}
                    snap = signature()
                    head = graph.head
                    bad = run("CAD.CURVE.EDIT", target="A_y40", action="move_poles", poles=[11], delta=[mm(0), mm(0), mm(LIFT)])
                    doc.recompute()
                    check("edit of the pole at a guide crossing is refused with a reason (%s)" % (bad.message or "")[:110],
                          (not bad.succeeded) and "misses guide" in (bad.message or ""))
                    check("... and nothing changed (revision head and every shape)",
                          graph.head == head and snap == signature(), "head %s" % (graph.head == head))
                    # 6b a valid upstream edit: pole 18 (x = 80), inside the trimmed region, away from every guide crossing
                    big = run("CAD.CURVE.EDIT", target="A_y40", action="move_poles", poles=[18], delta=[mm(0), mm(0), mm(BIG_LIFT)])
                    doc.recompute()
                    check("BUG-1840: a 3 mm upstream lift of a section keeps the downstream Trim (keep point is a fixed XYZ, "
                          "must stay within 1 mm of the face) -- %s" % (big.message or "")[:150], big.succeeded)
                    check("... a refused big edit leaves every shape and the revision as they were",
                          big.succeeded or (graph.head == head and snap == signature()))
                    ed = run("CAD.CURVE.EDIT", target="A_y40", action="move_poles", poles=[18], delta=[mm(0), mm(0), mm(LIFT)])
                    check("upstream edit of A_y40 pole 18 (x = 80, inside the kept region) succeeds", ed.succeeded, ed.message[:160])
                    doc.recompute()
                    print("  states: " + ", ".join("%s=%s" % (n, doc.getObject(n).State) for n in ("SkinA", "TrimA", "SewAB", "Thick")),
                          flush=True)
                    new_a = doc.getObject("SkinA").Shape
                    mid = V(25, 40, 0)
                    moved = Part.Vertex(V(80, 40, zf(80, 40) + LIFT)).distToShape(new_a)[0]
                    old_dev = dist_to(new_a, 80, 40)
                    check("skin A follows the edited section: the old surface point is now %.2f mm from the skin (lift 3, spline "
                          "support spreads it)" % old_dev, old_dev > 0.3 and moved < old_dev)
                    ysec = doc.getObject("A_y40").Shape.Edges[0]
                    sec_gap = max(Part.Vertex(ysec.valueAt(ysec.FirstParameter + (ysec.LastParameter - ysec.FirstParameter) * k / 40)).distToShape(new_a)[0] for k in range(41))
                    check("BUG-1841: edited section still lies on the recomputed skin (%.4g mm <= 0.02)" % sec_gap, sec_gap <= 0.02)
                    new_vol = abs(doc.getObject("Thick").Shape.Volume)
                    new_area = doc.getObject("SewAB").Shape.Area
                    check("downstream thicken recomputed: volume %.1f -> %.1f, = t * new sewn area %.1f (1.5 pct)"
                          % (out["vol_before"], new_vol, new_area * THICKNESS),
                          abs(new_vol - out["vol_before"]) > 1e-3 and abs(new_vol - THICKNESS * new_area) / (THICKNESS * new_area) <= 0.015)
                    check("downstream feature states clean after the edit",
                          all("Invalid" not in doc.getObject(n).State for n in ("SkinA", "TrimA", "SewAB", "Thick")))
                    out["vol_after"] = new_vol
                    ratio0, ratio1 = out["vol_before"] / (THICKNESS * want), new_vol / (THICKNESS * new_area)
                    check("thickness stays 2 mm: volume/(t*area) %.5f -> %.5f differ < 0.2 pct" % (ratio0, ratio1),
                          abs(ratio1 - ratio0) < 0.002)
                    new_skin = doc.getObject("TrimA").Shape
                    probe = [new_skin.Faces[0].valueAt(0.5 * (new_skin.Faces[0].ParameterRange[0] + new_skin.Faces[0].ParameterRange[1]),
                                                        0.5 * (new_skin.Faces[0].ParameterRange[2] + new_skin.Faces[0].ParameterRange[3]))]
                    gap = Part.Vertex(probe[0]).distToShape(doc.getObject("Thick").Shape)[0]
                    check("a point on the NEW trimmed skin lies on the thickened solid's boundary (%.4g mm <= 0.05)" % gap, gap <= 0.05)
                    # ---- 7 export STEP + independent reopen
                    step = os.path.join(tempfile.mkdtemp(prefix="w4n924_"), "surface_to_solid.step")
                    r = run("DOC.EXPORT.STEP", path=step, objects=["Thick"], overwrite=True)
                    check("DOC.EXPORT.STEP succeeds", r.succeeded and os.path.exists(step), r.message[:200])
                    if os.path.exists(step):
                        text = open(step, encoding="utf8", errors="replace").read()
                        faces_in = len(doc.getObject("Thick").Shape.Faces)
                        out["step"] = step
                        out["advanced_faces"] = text.count("ADVANCED_FACE(")
                        print("  step %s: %d bytes, ADVANCED_FACE %d, in-session faces %d" % (step, len(text), out["advanced_faces"], faces_in), flush=True)
                        check("STEP text: ADVANCED_FACE count == in-session faces", out["advanced_faces"] == faces_in)
                        reader = "import Part,sys; s=Part.read(sys.argv[-1]); print('RB', len(s.Solids), s.Volume, s.isValid())"
                        exe = sys.executable if False else None  # FoamCADCmd subprocess below
                        cmd = [os.environ.get("FOAMCAD_CMD", str(Path(FoamApp.getHomePath()) / "bin" / "FoamCADCmd.exe")),
                               "-c", "import Part; s=Part.read(r'%s'); print('RB', len(s.Solids), s.Volume, s.isValid())" % step]
                        p = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
                        line = next((l for l in p.stdout.splitlines() if "RB " in l), "")
                        print("  separate process: %s" % (line or p.stdout[-300:] + p.stderr[-300:]), flush=True)
                        if line:
                            _, n, v, ok = line.split()[-4:]
                            check("separate-process reread: 1 solid", int(n) == 1)
                            check("separate-process volume %.1f vs in-session %.1f (0.5 pct)" % (float(v), new_vol),
                                  abs(abs(float(v)) - new_vol) / new_vol <= 0.005)
                        else:
                            check("separate-process reader ran", False, p.stderr[-200:])
    finally:
        print("OUT %s" % out, flush=True)
        FoamApp.closeDocument(doc.Name)
    print("N9-24 NATIVE: %d pass, %d fail" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
