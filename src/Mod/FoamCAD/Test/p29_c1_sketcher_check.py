# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-029 lane C1: the Sketcher ports, run in FoamCADCmd.

  ellipse_trim_keeps_internals  trimming an ellipse with exposed axes/foci keeps them aligned to the
                                remaining arc (474f704e6c, P29-157); on the lane base the
                                InternalAlignment list came back empty
  perpendicular_point_point_line Perpendicular(g1, p1, g2, p2, line) solves the segment p1-p2
                                square to the line (be1ec84709, P29-153)

Prints [PASS]/[FAIL] lines. Run with FoamCADCmd (run_checks.py); like every FoamCADCmd script it
runs as a module named after the file, so the code is at top level.
"""
import sys

import FoamApp
import Part
import Sketcher

V = FoamApp.Vector
_failures = []
_passes = 0


def report(name, ok, detail):
    global _passes
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}: {detail}", flush=True)
    if ok:
        _passes += 1
    else:
        _failures.append(name)


def alignments(sketch):
    return sorted((c.Second, c.First) for c in sketch.Constraints if c.Type == "InternalAlignment")


# ------------------------------------------------------------------ P29-157 trim keeps internals

doc = FoamApp.newDocument("p29c1")
sk = doc.addObject("Sketcher::SketchObject", "S")
ellipse = sk.addGeometry(Part.Ellipse(V(20, 0, 0), V(0, 10, 0), V(0, 0, 0)))
sk.exposeInternalGeometry(ellipse)
internals = len(sk.Geometry) - 1
sk.addGeometry(Part.LineSegment(V(-30, -3, 0), V(30, -3, 0)))
doc.recompute()
sk.trim(ellipse, V(0, 10, 0))
doc.recompute()
arcs = [i for i, g in enumerate(sk.Geometry) if g.TypeId == "Part::GeomArcOfEllipse"]
ia = alignments(sk)
report("ellipse_trim_keeps_internals",
       len(arcs) == 1 and len(ia) == internals and all(second == arcs[0] for second, _ in ia),
       f"arcs {arcs}, InternalAlignment {ia}, expected {internals} on the arc")

FoamApp.closeDocument(doc.Name)


# ------------------------------------------------------------------ P29-153 point-point-line

# The line is created first, then last: the solver numbers lines separately from geometry, so
# only a line that is not geometry 0 shows an index mix-up (BUG-4148).
for name, line_last in (("perpendicular_point_point_line", False),
                        ("perpendicular_point_point_line_added_last", True)):
    doc = FoamApp.newDocument("p29c1b")
    sk = doc.addObject("Sketcher::SketchObject", "S")
    shapes = [("line", Part.LineSegment(V(0, 0, 0), V(10, 4, 0))),
              ("a", Part.Point(V(2, 1, 0))), ("b", Part.Point(V(3, 6, 0)))]
    if line_last:
        shapes = shapes[1:] + shapes[:1]
    ids = {key: sk.addGeometry(geo) for key, geo in shapes}
    line, a, b = ids["line"], ids["a"], ids["b"]
    try:
        sk.addConstraint(Sketcher.Constraint("Block", line))  # the line must not turn to fit
        sk.addConstraint(Sketcher.Constraint("Perpendicular", a, 1, b, 1, line))
        sk.addConstraint(Sketcher.Constraint("Block", a))
        doc.recompute()
        pa, pb = sk.Geometry[a], sk.Geometry[b]
        seg = V(pb.X - pa.X, pb.Y - pa.Y, 0)
        ln = sk.Geometry[line]  # the line is free until it is blocked, so measure where it is
        dot = abs(seg.dot((ln.EndPoint - ln.StartPoint).normalize()))
        report(name, dot < 1e-7 and seg.Length > 1 and sk.solve() == 0 and not sk.MalformedConstraints,
               f"segment . line = {dot:.3g}, segment length {seg.Length:.3g}, solve {sk.solve()}")
    except Exception as exc:
        report(name, False, f"{type(exc).__name__}: {exc}")
    FoamApp.closeDocument(doc.Name)

print(f"p29_c1_sketcher: {_passes} passed, {len(_failures)} failed", flush=True)
if _failures:
    sys.exit(1)
