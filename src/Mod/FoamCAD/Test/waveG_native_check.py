# SPDX-License-Identifier: LGPL-2.1-or-later
"""Wave G native check (headless): BUG-800 text annotation, 803 parametric polar array, 871 outward shell,
914 exact cone silhouette. Run:  foamcadcmd Test/waveG_native_check.py   (needs the rebuilt Part for nothing here).
"""
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import FoamApp  # noqa: E402
import Part  # noqa: E402
import Sketcher  # noqa: E402
from a7_env import Env, V, check, close, deg, finish, mm  # noqa: E402

print("[803] parametric polar array")
env = Env("WaveGPolar")
sk = env.doc.addObject("Sketcher::SketchObject", "Sk")
sk.addGeometry(Part.LineSegment(V(10, 0, 0), V(20, 0, 0)), False)
env.doc.recompute()
r = env.run("CAD.SKETCH.PATTERN.CIRCULAR", sketch="Sk", geometry=[0], count=4, centre=[mm(0), mm(0)], parametric=True)
if check(r.succeeded, "parametric circular pattern commits: " + (r.message or "")[:100]):
    check(sk.solve() == 0, "the sketch solves")
    lines = [g for g in sk.Geometry if g.TypeId == "Part::GeomLineSegment"]
    seeds = [g for i, g in enumerate(sk.Geometry) if not sk.getConstruction(i) and g.TypeId == "Part::GeomLineSegment"]
    check(len(seeds) == 4, f"4 instances ({len(seeds)})")
    ends = sorted(round(math.degrees(math.atan2(g.EndPoint.y, g.EndPoint.x)) % 360, 3) for g in seeds)
    check(ends == [0.0, 90.0, 180.0, 270.0], f"instances 90 deg apart: {ends}")
    names = [c.Name for c in sk.Constraints]
    check("PolarStep" in names, "the step constraint PolarStep exists")
    sk.setDatum("PolarStep", math.radians(60.0))
    env.doc.recompute()  # the other steps follow PolarStep by expression, which only a recompute evaluates
    check(sk.solve() == 0, "editing PolarStep solves")
    seeds = [g for i, g in enumerate(sk.Geometry) if not sk.getConstruction(i) and g.TypeId == "Part::GeomLineSegment"]
    ends = sorted(round(math.degrees(math.atan2(g.EndPoint.y, g.EndPoint.x)) % 360, 3) for g in seeds)
    check(ends == [0.0, 60.0, 120.0, 180.0], f"PolarStep=60 re-spaces every copy: {ends}")

print("[800] text annotation")
env = Env("WaveGText")
sk = env.doc.addObject("Sketcher::SketchObject", "Tx")
env.doc.recompute()
r = env.run("CAD.SKETCH.TEXT", sketch="Tx", text="HI", height=mm(10), position=[mm(0), mm(0)])
if check(r.succeeded, "text added: " + (r.message or "")[:100]):
    note = [o for o in env.doc.Objects if o.Name.startswith("Tx_Text")]
    if check(len(note) == 1, "a SketchText annotation object exists"):
        n = sk.GeometryCount
        note[0].Text = "HIH"
        check(sk.GeometryCount > n, f"editing the Text property rewrites the glyphs ({n} -> {sk.GeometryCount})")
        note[0].Height = 20
        ys = [v for g in sk.Geometry for v in (g.StartPoint.y, g.EndPoint.y)]
        check(17 <= max(ys) - min(ys) <= 23, f"editing Height scales them ({max(ys) - min(ys):.2f})")

print("[871] outward shell")
env = Env("WaveGShell")
env.box("B", 20, 20, 20)
r = env.run("CAD.SHELL", base="B", thickness=mm(2), inward=False, face_thickness=[{"face": 1, "thickness": mm(3)}])
if check(r.succeeded, "outward per-face shell commits: " + (r.message or "")[:120]):
    out = env.last(r)
    check(out.Shape.isValid() and len(out.Shape.Solids) == 1, "one valid solid")
    bb = out.Shape.BoundBox
    check(bb.XLength > 23.9 and bb.XLength < 26.1, f"box grew outward ({bb.XLength:.2f} x {bb.YLength:.2f} x {bb.ZLength:.2f})")
    check(out.Shape.Volume > 0 and not out.Shape.common(Part.makeBox(20, 20, 20)).Volume > 1e-6,
          "the cavity is the original box (no wall inside it)")
env = Env("WaveGShellU")
cyl = env.doc.addObject("Part::Cylinder", "C")
cyl.Radius, cyl.Height = 10, 20
env.doc.recompute()
r = env.run("CAD.SHELL", base="C", thickness=mm(2), inward=False, face_thickness=[{"face": 2, "thickness": mm(2)}])
check(r.succeeded, "uniform outward shell of a curved body: " + (r.message or "")[:120])

print("[914] cone silhouette")
env = Env("WaveGCone")
cone = env.doc.addObject("Part::Cone", "Co")
cone.Radius1, cone.Radius2, cone.Height = 10, 4, 20
env.doc.recompute()
r = env.run("CAD.SPLIT_LINE", target="Co", mode="silhouette", direction="X")
if check(r.succeeded, "cone silhouette along X commits: " + (r.message or "")[:120]):
    rep = [a for a in r.artifacts if a.kind == "split_line_report"]
    if rep:
        p = rep[0].payload
        dev = p.get("max_normal_deviation_deg")
        check(dev is not None and dev < 1e-6, f"generator lines are exact (normal deviation {dev} deg)")
finish("waveG")
