# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W1-C: the cases around BUG-2736, BUG-2747 and BUG-2748 that the W0-E checks do not cover.

- Fill of a lone face with a hole: one face on the outer loop (the hole filled), never a solid; a body missing a
  face still closes into a solid (the free-loop path is unchanged).
- Boundary with edges of two objects interleaved: each edge keeps its own continuity entry after a recompute.
- Offset Curve of chains: a tilted rectangle (-1 outward -> 58, +1 inward -> 42, as a counter-clockwise circle goes
  inside for +), the explicit-normal sign rule, a line + arc chain, a collapsing offset refused; recompute after a
  source edit.

Run: python Distribution/run_checks.py --filter p24_w1c_surface_create_check
"""
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from a7_env import Env, V, check, close, finish, mm  # noqa: E402
import FoamApp  # noqa: E402
import Part  # noqa: E402


def feature(env, name, shape):
    obj = env.doc.addObject("Part::Feature", name)
    obj.Shape = shape
    env.doc.recompute()
    return obj


def shape_of(env, r):
    return env.last(r).Shape


print("[1] Fill: a 10x10 face with a 4x4 hole gives one face, area 100")
env = Env("P24W1CFillHole")
outer = Part.makePolygon([V(0, 0, 0), V(10, 0, 0), V(10, 10, 0), V(0, 10, 0), V(0, 0, 0)])
inner = Part.makePolygon([V(3, 3, 0), V(7, 3, 0), V(7, 7, 0), V(3, 7, 0), V(3, 3, 0)])
holed = Part.Face(outer).cut(Part.Face(inner))
check(close(holed.Area, 84.0, 1e-9), f"fixture: holed face area 84 (got {holed.Area:.4f})")
feature(env, "Holed", holed)
r = env.run("CAD.SURFACE.FILL", boundary="Holed", name="FillHoled")
if check(r.succeeded, "Fill of a holed face commits"):
    s = shape_of(env, r)
    check(len(s.Faces) == 1 and len(s.Solids) == 0 and close(s.Area, 100.0, 1e-6),
          f"one face, no solid, area 100 (faces={len(s.Faces)} solids={len(s.Solids)} area={s.Area:.4f})")
    check(not any("still open" in w for w in r.warnings), f"no 'still open' warning for a lone face: {r.warnings}")

print("[2] Fill: a non-planar lone face gives one face, never a solid")
env = Env("P24W1CFillCurved")
feature(env, "Cyl", Part.makeCylinder(5, 10).Faces[0])
r = env.run("CAD.SURFACE.FILL", quiet=True, boundary="Cyl", name="FillCyl")
if r.succeeded:
    s = shape_of(env, r)
    check(len(s.Solids) == 0 and len(s.Faces) == 1, f"one face, no solid (faces={len(s.Faces)} solids={len(s.Solids)})")
else:
    check("Traceback" not in str(r.message), "a refusal is a plain message: " + str(r.message)[:200])

print("[3] Fill: a box missing its top face still closes into a solid of volume 1000")
env = Env("P24W1CFillBox")
box = Part.makeBox(10, 10, 10)
feature(env, "Open", Part.Shell(box.Faces[:5]))
r = env.run("CAD.SURFACE.FILL", boundary="Open", name="FillBox")
if check(r.succeeded, "Fill of an open box commits"):
    s = shape_of(env, r)
    check(len(s.Solids) == 1 and close(s.Volume, 1000.0, 1e-6), f"one solid, volume 1000 (got {s.Volume:.4f})")

print("[4] Fill: the lone-face result follows an edit of its source")
env = Env("P24W1CFillEdit")
src = feature(env, "P1", Part.makePlane(10, 10))
r = env.run("CAD.SURFACE.FILL", boundary="P1", name="FillP")
if check(r.succeeded, "Fill of a face commits"):
    src.Shape = Part.makePlane(20, 10)
    env.doc.recompute()
    check(close(env.last(r).Shape.Area, 200.0, 1e-6), f"area follows the edit: 200 (got {env.last(r).Shape.Area:.4f})")

print("[5] Boundary: 4 edges from two objects, interleaved, each with its own level")
env = Env("P24W1CBnd")
a = feature(env, "A", Part.makePlane(10, 10))
b = feature(env, "B", Part.makePolygon([V(10, 0, 0), V(10, 10, 0)]))
# a's Edge1..Edge4 run around the square; take the side x=10 from B instead of A
sides = {}
for i, e in enumerate(a.Shape.Edges, 1):
    mid = e.valueAt(0.5 * (e.FirstParameter + e.LastParameter))
    sides[(round(mid.x, 6), round(mid.y, 6))] = f"A.Edge{i}"
order = [sides[(5.0, 0.0)], "B.Edge1", sides[(5.0, 10.0)], sides[(0.0, 5.0)]]
r = env.run("CAD.SURFACE.BOUNDARY", quiet=True, boundary=order, name="BndMix")
print("    ->", "committed" if r.succeeded else str(r.message)[:300])
if check(r.succeeded, "4 edges from two objects commit"):
    o = env.last(r)
    check(close(o.Shape.Area, 100.0, 1e-4), f"area 100 (got {o.Shape.Area:.4f})")
    o.touch()
    env.doc.recompute()
    check("Invalid" not in o.State and close(o.Shape.Area, 100.0, 1e-4), f"recomputes clean (state {o.State})")

print("[6] Offset Curve: tilted 20x5 rectangle, Auto normal: -1 -> 58 (outside), +1 -> 42 (inside)")
rect = Part.makePolygon([V(0, 0, 0), V(20, 0, 0), V(20, 5, 0), V(0, 5, 0), V(0, 0, 0)])
tilt = rect.copy()
tilt.Placement = FoamApp.Placement(V(3, -2, 7), FoamApp.Rotation(V(1, 1, 0.3), 37))
for dist, want in ((-1.0, 58.0), (1.0, 42.0)):
    env = Env(f"P24W1COffT{int(want)}")
    feature(env, "Tilt", tilt)
    r = env.run("CAD.CURVE.OFFSET", quiet=True, source="Tilt", distance=mm(dist), mode="planar", name="OffT")
    print("    ->", "committed" if r.succeeded else str(r.message)[:300])
    if check(r.succeeded, f"tilted rectangle offsets by {dist:+g}"):
        s = shape_of(env, r)
        check(close(s.Length, want, 1e-6), f"length {want:g} (got {s.Length:.6f})")
        check(s.isClosed(), "closed")
        d = min(tilt.distToShape(Part.Vertex(e.valueAt(0.5 * (e.FirstParameter + e.LastParameter))))[0]
                for e in s.Edges)
        check(close(d, 1.0, 1e-9), f"every side sits exactly 1 mm off (nearest middle {d:.12f})")
        plane = tilt.Placement.Rotation.multVec(V(0, 0, 1))
        dev = max(abs((v.Point - tilt.Placement.Base).dot(plane)) for v in s.Vertexes)
        check(dev < 1e-9, f"in the rectangle's plane (deviation {dev:.2e})")

print("[7] Offset Curve: explicit normal +Z on a CCW rectangle: +1 is the left side (inward, 42); -Z gives 58")
for normal, want in (((0, 0, 1), 42.0), ((0, 0, -1), 58.0)):
    env = Env(f"P24W1COffN{int(want)}")
    feature(env, "Rect", rect)
    r = env.run("CAD.CURVE.OFFSET", source="Rect", distance=mm(1), mode="planar", normal=normal, name="OffN")
    if check(r.succeeded, f"normal {normal} commits"):
        check(close(shape_of(env, r).Length, want, 1e-6), f"length {want:g} (got {shape_of(env, r).Length:.6f})")

print("[8] Offset Curve: a line + arc chain keeps 1 mm")
env = Env("P24W1COffArc")
chain = Part.Wire([Part.makeLine(V(0, 0, 0), V(10, 0, 0)), Part.Arc(V(10, 0, 0), V(13, 3, 0), V(10, 6, 0)).toShape()])
feature(env, "Ch", chain)
r = env.run("CAD.CURVE.OFFSET", quiet=True, source="Ch", distance=mm(1), mode="planar", normal=(0, 0, 1), name="OffCh")
print("    ->", "committed" if r.succeeded else str(r.message)[:300])
if check(r.succeeded, "line + arc chain offsets"):
    s = shape_of(env, r)
    want = 10.0 + math.pi * 2.0  # left of the direction is inside the arc: radius 3 -> 2, a half turn
    check(close(s.Length, want, 1e-6), f"length 10 + 2 pi (got {s.Length:.6f}, want {want:.6f})")

print("[9] Offset Curve: the same rectangle drawn clockwise also goes inside for +1 (Auto normal)")
env = Env("P24W1COffCW")
feature(env, "RectCW", Part.makePolygon([V(0, 0, 0), V(0, 5, 0), V(20, 5, 0), V(20, 0, 0), V(0, 0, 0)]))
r = env.run("CAD.CURVE.OFFSET", source="RectCW", distance=mm(1), mode="planar", name="OffCW")
if check(r.succeeded, "clockwise rectangle offsets"):
    check(close(shape_of(env, r).Length, 42.0, 1e-6), f"length 42 (got {shape_of(env, r).Length:.6f})")

print("[10] Offset Curve: an inward offset that collapses the rectangle is refused plainly")
env = Env("P24W1COffBig")
feature(env, "Rect", rect)
r = env.run("CAD.CURVE.OFFSET", quiet=True, source="Rect", distance=mm(3), mode="planar", name="OffBig")
print("    ->", "committed" if r.succeeded else str(r.message)[:300])
check(not r.succeeded and "Traceback" not in str(r.message), "refused with a message")

print("[11] Offset Curve: the chain offset follows an edit of its source")
env = Env("P24W1COffEdit")
src = feature(env, "Rect", rect)
r = env.run("CAD.CURVE.OFFSET", source="Rect", distance=mm(1), mode="planar", name="OffE")
if check(r.succeeded, "commits"):
    src.Shape = Part.makePolygon([V(0, 0, 0), V(30, 0, 0), V(30, 5, 0), V(0, 5, 0), V(0, 0, 0)])
    env.doc.recompute()
    check(close(env.last(r).Shape.Length, 62.0, 1e-6), f"length follows: 28 x 3 inside, 62 (got {env.last(r).Shape.Length:.6f})")
finish("p24_w1c_surface_create_check")
