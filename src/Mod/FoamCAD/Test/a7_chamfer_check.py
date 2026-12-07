# SPDX-License-Identifier: LGPL-2.1-or-later
"""A7 FT-8 CAD.CHAMFER: vertex chamfer and offset-face chamfer (headless).

Run:  foamcadcmd Test/a7_chamfer_check.py
"""
import math
import sys
from pathlib import Path

import FoamApp

sys.path.insert(0, str(Path(__file__).resolve().parent))
from a7_env import Env, V, check, close, finish, mm  # noqa: E402


def vertex_at(obj, x, y, z):
    return next(i for i, v in enumerate(obj.Shape.Vertexes, 1)
                if (v.Point - V(x, y, z)).Length < 1e-6)


def edge_at(obj, mid):
    return next(i for i, e in enumerate(obj.Shape.Edges, 1)
                if (e.CenterOfMass - V(*mid)).Length < 1e-6)


print("[1] vertex chamfer")
env = Env("A7ChamferVertex")
env.box("Cube", 20, 20, 20)
cube = env.doc.Cube
r = env.run("CAD.CHAMFER", base="Cube", mode="vertex", vertices=[vertex_at(cube, 20, 20, 20)], distance=mm(5))
if check(r.succeeded, "equal vertex chamfer succeeds"):
    out = env.last(r)
    check(close(8000 - out.Shape.Volume, 5 ** 3 / 6.0, 1e-4), "removes the corner tetrahedron d^3/6")
    check(out.Shape.isValid() and len(out.Shape.Solids) == 1 and len(out.Shape.Faces) == 7, "one valid solid with a seventh (cut) face")
    out.Distance = 6
    env.doc.recompute()
    check(close(8000 - out.Shape.Volume, 6 ** 3 / 6.0, 1e-4), "Distance is a live property")
env = Env("A7ChamferVertex3")
env.box("Cube", 20, 20, 20)
r = env.run("CAD.CHAMFER", base="Cube", mode="vertex", vertices=[vertex_at(env.doc.Cube, 0, 0, 0)],
            distance=mm(4), distance2=mm(5), distance3=mm(6))
if check(r.succeeded, "unequal vertex chamfer succeeds"):
    check(close(8000 - env.last(r).Shape.Volume, 4 * 5 * 6 / 6.0, 1e-4), "unequal corner removes d1*d2*d3/6")
r = env.run("CAD.CHAMFER", base="Cube", mode="vertex", vertices=[vertex_at(env.doc.Cube, 20, 0, 0), vertex_at(env.doc.Cube, 0, 20, 20)],
            distance=mm(3))
if check(r.succeeded, "two corners at once succeed"):
    check(close(8000 - env.last(r).Shape.Volume, 2 * 27 / 6.0, 1e-4), "both corners are cut")
for label, kw, fragment in (
        ("a distance past the edge", dict(vertices=[1], distance=mm(25)), "far end"),
        ("a vertex that does not exist", dict(vertices=[99], distance=mm(2)), "does not exist"),
        ("no vertices", dict(distance=mm(2)), "vertices="),
):
    r = env.run("CAD.CHAMFER", base="Cube", mode="vertex", quiet=True, **kw)
    check(not r.succeeded and fragment in r.message, f"{label} is refused: {r.message[:90]}")
cyl = env.run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Cyl", radius=mm(5), height=mm(10), position=(mm(100), mm(0), mm(0)))
if cyl.succeeded:
    r = env.run("CAD.CHAMFER", base="Cyl", mode="vertex", vertices=[1], distance=mm(1), quiet=True)
    check(not r.succeeded and "three or more edges" in r.message, "a cylinder's two-edge vertex is refused: " + r.message[:90])

print("[2] offset-face chamfer")
env = Env("A7ChamferOffset")
env.box("Cube", 20, 20, 20)
cube = env.doc.Cube
r = env.run("CAD.CHAMFER", base="Cube", mode="offset_face", edges=[edge_at(cube, (20, 20, 10))], distance=mm(2))
if check(r.succeeded, "offset-face chamfer on a square edge succeeds"):
    out = env.last(r)
    check(close(8000 - out.Shape.Volume, 0.5 * 4 * 4 * 20, 1e-4), "square edge: legs are 2 x the offset (removes 160)")
    check(out.TypeId == "Part::Chamfer" and abs(out.OffsetFaceDistance.Value - 2) < 1e-9, "stock Part::Chamfer records the offset")
r = env.run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Hex", radius=mm(10), height=mm(20), position=(mm(100), mm(0), mm(0)))
hexa = env.doc.addObject("Part::Prism", "HexPrism")
hexa.Polygon, hexa.Circumradius, hexa.Height = 6, 10, 20
env.doc.recompute()
vertical = next(i for i, e in enumerate(hexa.Shape.Edges, 1) if abs(e.Vertexes[0].Point.z - e.Vertexes[-1].Point.z) > 19)
r = env.run("CAD.CHAMFER", base="HexPrism", mode="offset_face", edges=[vertical], distance=mm(2))
if check(r.succeeded, "offset-face chamfer on a 120 degree edge succeeds"):
    leg = 2 * 2 / math.sin(math.radians(120))
    check(close(hexa.Shape.Volume - env.last(r).Shape.Volume, 0.5 * leg * leg * math.sin(math.radians(120)) * 20, 2e-3),
          "120 degree edge: legs are 2*offset/sin(theta)")
r = env.run("CAD.CHAMFER", base="Cube", mode="offset_face", edges=[1], distance=mm(0), quiet=True)
check(not r.succeeded, "a zero offset is refused: " + r.message[:80])

finish("A7 CHAMFER CHECK")
