# SPDX-License-Identifier: LGPL-2.1-or-later
"""B1 FT-13 CAD.SCALE (headless): uniform and non-uniform scaling of solids about a point.

Run:  foamcadcmd Test/b1_scale_check.py
Tolerance: volume ratios to 1e-9 relative, positions to 1e-6 mm.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from b1_env import Env, V, check, close, finish, mm  # noqa: E402
import FoamApp  # noqa: E402

print("[1] uniform scale about the origin keeps analytic faces")
env = Env("B1ScaleUniform")
cyl = env.run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Cyl", radius=mm(5), height=mm(20),
              position=(mm(10), mm(0), mm(0))).created[0].identifier
before = env.doc.getObject(cyl).Shape
r = env.run("CAD.SCALE", target=cyl, factor=2.0)
if check(r.succeeded, "factor 2 about the origin succeeds"):
    out = env.last(r)
    check(close(out.Shape.Volume, before.Volume * 8.0, 1e-9), "volume x 8")
    b = out.Shape.BoundBox
    check(abs(b.XMin - 10.0) < 1e-6 and abs(b.XMax - 30.0) < 1e-6 and abs(b.ZMax - 40.0) < 1e-6,
          f"x range 10..30 (position scaled about the origin), z to 40: {b.XMin:.4f}..{b.XMax:.4f}, {b.ZMax:.4f}")
    surfaces = {type(f.Surface).__name__ for f in out.Shape.Faces}
    check("Cylinder" in surfaces and "BSplineSurface" not in surfaces, f"faces stay analytic: {sorted(surfaces)}")
    check(not env.doc.getObject(cyl).Visibility, "the original is hidden by default")
print("[2] about the centre of mass and about a point")
env = Env("B1ScaleAbout")
box = env.box("Block", 20, 10, 6, at=(10, 20, 30))
r = env.run("CAD.SCALE", target=box, factor=0.5, about="centre_of_mass")
if check(r.succeeded, "scale 0.5 about the centre of mass succeeds"):
    out = env.last(r)
    c0 = env.doc.getObject(box).Shape.CenterOfMass
    c1 = out.Shape.CenterOfMass
    check((c0 - c1).Length < 1e-6, f"the centre of mass does not move ({c0} -> {c1})")
    check(close(out.Shape.Volume, 1200.0 * 0.125, 1e-9), "volume x 1/8")
r = env.run("CAD.SCALE", target=box, factor=3.0, about=[mm(10), mm(20), mm(30)])
if check(r.succeeded, "scale 3 about the block's own corner point succeeds"):
    b = env.last(r).Shape.BoundBox
    check(abs(b.XMin - 10) < 1e-6 and abs(b.YMin - 20) < 1e-6 and abs(b.ZMin - 30) < 1e-6 and abs(b.XMax - 70) < 1e-6,
          "the corner stays put and the far corner is at x=70")
r = env.run("CAD.SCALE", target=box, factor=2.0, about="bounding_box_centre")
if check(r.succeeded, "scale about the bounding-box centre succeeds"):
    b0 = env.doc.getObject(box).Shape.BoundBox
    b = env.last(r).Shape.BoundBox
    check(abs(b.Center.x - b0.Center.x) < 1e-6 and abs(b.XLength - 2 * b0.XLength) < 1e-6, "box centre fixed, size doubled")
r = env.run("CAD.SCALE", target=box, factor=2.0, about="Block.Vertex1")
if check(r.succeeded, "scale about a picked vertex succeeds"):
    v = env.doc.getObject(box).Shape.Vertexes[0].Point
    out = env.last(r).Shape
    check(any((p.Point - v).Length < 1e-6 for p in out.Vertexes), "the picked vertex is a fixed point")
print("[3] non-uniform scale")
env = Env("B1ScaleNonUniform")
box = env.box("Block", 10, 10, 10)
r = env.run("CAD.SCALE", target=box, factors=[2.0, 1.0, 0.5], about="origin")
if check(r.succeeded, "factors 2, 1, 0.5 succeed"):
    out = env.last(r)
    check(close(out.Shape.Volume, 1000.0, 1e-9), "volume x 1.0 (2 x 1 x 0.5)")
    b = out.Shape.BoundBox
    check(abs(b.XLength - 20) < 1e-6 and abs(b.YLength - 10) < 1e-6 and abs(b.ZLength - 5) < 1e-6, "box 20 x 10 x 5")
    check(out.Shape.isValid() and len(out.Shape.Solids) == 1, "one valid solid")
cyl = env.run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Cyl", radius=mm(5), height=mm(10)).created[0].identifier
r = env.run("CAD.SCALE", target=cyl, factors=[2.0, 1.0, 1.0])
if check(r.succeeded, "a cylinder stretched along X succeeds"):
    out = env.last(r)
    from foamcad.cad.volume import volume as precise
    check(close(precise(out.Shape), env.doc.getObject(cyl).Shape.Volume * 2.0, 1e-5), "volume x 2 (adaptive integration, 1e-5)")
    check(r.warnings and any("B-spline" in w for w in r.warnings), "the result is converted to B-spline faces and says so: " + str(list(r.warnings))[:100])
print("[4] several targets, one centre; copy keeps the originals")
env = Env("B1ScaleMany")
a = env.box("A", 10, 10, 10)
b = env.box("B", 10, 10, 10, at=(30, 0, 0))
r = env.run("CAD.SCALE", target=[a, b], factor=2.0, about="origin", copy=True)
if check(r.succeeded and len(r.created) == 2, "two targets give two scaled bodies"):
    bb = [env.obj(c).Shape.BoundBox for c in r.created]
    check(any(abs(x.XMin - 60) < 1e-6 for x in bb) and any(abs(x.XMin) < 1e-6 for x in bb), "both scaled about the one origin")
    check(env.doc.getObject(a).Visibility and env.doc.getObject(b).Visibility, "copy=True leaves the originals visible")
print("[5] refusals")
r = env.run("CAD.SCALE", target=a, factor=-1.0, quiet=True)
check(not r.succeeded and "> 0" in r.message, "a negative factor is refused: " + str(r.message)[:90])
r = env.run("CAD.SCALE", target=a, factor=0.0, quiet=True)
check(not r.succeeded and "> 0" in r.message, "zero refused: " + str(r.message)[:80])
r = env.run("CAD.SCALE", target=a, quiet=True)
check(not r.succeeded and ("factor" in r.message), "neither factor nor factors refused: " + str(r.message)[:90])
r = env.run("CAD.SCALE", target=a, factor=2.0, factors=[1.0, 1.0, 1.0], quiet=True)
check(not r.succeeded, "both factor and factors refused: " + str(r.message)[:90])
r = env.run("CAD.SCALE", target="Nope", factor=2.0, quiet=True)
check(not r.succeeded and "Nope" in r.message, "an unknown target is named: " + str(r.message)[:80])
r = env.run("CAD.SCALE", target=a, factor=2.0, about="sideways", quiet=True)
check(not r.succeeded and "about" in r.message, "a bad about is refused: " + str(r.message)[:90])
r = env.run("CAD.SCALE", target=a, factor=1e9, quiet=True)
check(not r.succeeded, "an absurd factor is refused: " + str(r.message)[:90])
finish("b1_scale_check")
