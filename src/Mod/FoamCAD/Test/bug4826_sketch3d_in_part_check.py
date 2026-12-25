# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4826, headless: a 3D sketch lands where its points are in the model, also with parts moved and turned.

``Asm`` sits at (100, 50, 20), turned 35 deg about (1, 1, 0), and holds a 40 x 30 x 20 box and a datum plane; a
second box is at the top level. Every position given to CAD.SKETCH3D.* is a place in the model and every result is
judged in the model (the sketch's shape through its own container): vertex, edge, face and plane snaps and free
points, a sketch between the moved part and a top-level body, Move point, Add, Fix, and the part moved afterwards.

Run: python Distribution/run_checks.py --only bug4826_sketch3d_in_part_check.py --no-units --no-native
"""
from __future__ import annotations

import sys
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402

from foamcad.cad.handlers import register_all  # noqa: E402
from foamcad.cad.partdesign import container_frame  # noqa: E402
from foamcad.cad.sketch3d import solved_points  # noqa: E402
from foamcad.cad.units import Quantity  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

V = FoamApp.Vector
FRAME = FoamApp.Placement(V(100, 50, 20), FoamApp.Rotation(V(1, 1, 0), 35))
failed = []
passed = 0


def check(label, condition, detail=""):
    global passed
    if condition:
        passed += 1
    else:
        failed.append(label)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, " -- %s" % (detail,) if detail != "" else ""),
          flush=True)


doc = FoamApp.newDocument("Bug4826")
doc.UndoMode = 1
asm = doc.addObject("App::Part", "Asm")
asm.Placement = FRAME
inner = doc.addObject("Part::Box", "Inner")
asm.addObject(inner)
inner.Length, inner.Width, inner.Height = 40, 30, 20
datum = doc.addObject("PartDesign::Plane", "Datum")
asm.addObject(datum)
datum.Placement = FoamApp.Placement(V(0, 0, 60), FoamApp.Rotation())
top = doc.addObject("Part::Box", "Top")
top.Length, top.Width, top.Height = 10, 10, 10
top.Placement.Base = V(-60, 0, 0)
doc.recompute()
facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
register_all(facade)


def run(operation, **params):
    return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))


def xyz(p):
    return [Quantity(c, "mm") for c in p]


def world(obj):
    frame = container_frame(obj)
    return [frame.multVec(v.Point) for v in obj.Shape.Vertexes]


def same(points, wanted, tol=1e-6):
    return len(points) == len(wanted) and all((V(*p) - V(*w)).Length < tol for p, w in zip(points, wanted))


def text(points):
    return [tuple(round(c, 3) for c in p) for p in points]


def corner(obj, x, y, z):
    """(reference, world position) of the vertex of `obj` at this place in its own frame."""
    n = next(i for i, v in enumerate(obj.Shape.Vertexes, 1) if (v.Point - V(x, y, z)).Length < 1e-6)
    return "%s.Vertex%d" % (obj.Name, n), container_frame(obj).multVec(V(x, y, z))


def judge(label, name, result, wanted):
    obj = doc.getObject(name)
    got = world(obj) if result.succeeded and obj is not None else []
    check(label, result.succeeded and same(got, wanted), (result.message[:200], text(got), text(wanted)))
    if result.succeeded and obj is not None:
        try:
            said = [V(*p) for _k, _c, pts in solved_points(doc, obj) for p in pts]
        except Exception as exc:  # noqa: BLE001 - a reader that fails names no place
            print("  [INFO] solved_points: %s" % exc, flush=True)
            said = []
        check("%s: and the pick reader names the same places" % label, same(said, wanted), text(said))


a, at_a = corner(inner, 0, 0, 0)
b, at_b = corner(inner, 40, 30, 20)
t, at_t = corner(top, -50, 10, 10)
free = V(10, -20, 5)

r = run("CAD.SKETCH3D.CREATE", name="Both", elements=[{"kind": "line", "points": [{"vertex": a}, {"vertex": b}]}])
judge("two corners of the moved part's box", "Both", r, [at_a, at_b])
r = run("CAD.SKETCH3D.CREATE", name="Free", elements=[{"kind": "line", "points": [{"vertex": a}, xyz(free)]}])
judge("a corner in the moved part and a free point", "Free", r, [at_a, free])
r = run("CAD.SKETCH3D.CREATE", name="Mixed", elements=[{"kind": "line", "points": [{"vertex": a}, {"vertex": t}]}])
judge("a corner in the moved part and one of a top-level box", "Mixed", r, [at_a, at_t])

edge = next(i for i, e in enumerate(inner.Shape.Edges, 1) if (e.CenterOfMass - V(20, 0, 0)).Length < 1e-6)
face = next(i for i, f in enumerate(inner.Shape.Faces, 1) if (f.CenterOfMass - V(20, 15, 20)).Length < 1e-6)
on_edge, on_face = FRAME.multVec(V(10, 0, 0)), FRAME.multVec(V(12, 7, 20))
r = run("CAD.SKETCH3D.CREATE", name="Near", elements=[{"kind": "line", "points": [
    {"edge": "Inner.Edge%d" % edge, "near": xyz(on_edge)}, {"face": "Inner.Face%d" % face, "near": xyz(on_face)}]}])
judge("a point near an edge and one near a face of the moved part", "Near", r, [on_edge, on_face])
on_datum, over = FRAME.multVec(V(5, 6, 60)), FRAME.multVec(V(5, 6, 75))
r = run("CAD.SKETCH3D.CREATE", name="Plane", elements=[{"kind": "line", "points": [
    {"plane": "Datum", "point": xyz(over)}, {"plane": "Inner.Face%d" % face, "point": xyz(over)}]}])
judge("a point projected on a datum plane and one on a planar face of the moved part", "Plane", r,
      [on_datum, FRAME.multVec(V(5, 6, 20))])

to = V(33, 44, 55)
r = run("CAD.SKETCH3D.EDIT", target="Free", action="move_point", element=1, point=2, to=xyz(to))
judge("Move point to a typed place", "Free", r, [at_a, to])
r = run("CAD.SKETCH3D.EDIT", target="Free", action="add", element={"kind": "line", "points": [xyz(free), {"vertex": b}]})
judge("Add a line", "Free", r, [at_a, to, free, at_b])
fix = V(0, 0, 90)
r = run("CAD.SKETCH3D.EDIT", target="Free", action="constrain", constraint={"kind": "fix", "a": [1, 2], "at": xyz(fix)})
judge("Fix a point at a place", "Free", r, [at_a, fix, free, at_b])
doc.undo()
doc.recompute()
check("one Undo takes the fix back", same(world(doc.getObject("Free")), [at_a, to, free, at_b]),
      text(world(doc.getObject("Free"))))

moved = FoamApp.Placement(V(0, 0, 200), FoamApp.Rotation(V(0, 0, 1), 90)).multiply(FRAME)
asm.Placement = moved
doc.recompute()
step = moved.multiply(FRAME.inverse())
check("the part moved: the sketch between it and the top-level box follows at both ends",
      same(world(doc.getObject("Mixed")), [step.multVec(at_a), at_t]), text(world(doc.getObject("Mixed"))))
check("the part moved: a sketch on its box follows whole",
      same(world(doc.getObject("Both")), [step.multVec(at_a), step.multVec(at_b)]), text(world(doc.getObject("Both"))))

FoamApp.closeDocument(doc.Name)
print("bug4826_sketch3d_in_part_check: %d pass / %d fail" % (passed, len(failed)), flush=True)
if failed:
    raise RuntimeError("; ".join(failed))
