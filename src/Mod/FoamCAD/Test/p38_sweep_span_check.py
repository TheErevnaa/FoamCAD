# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-2-17: a centreline loft, or a sweep through several sections, begins and ends at its outermost sections.

Expected values: squares of 10 x 10 on a straight path are boxes; on an arc of radius R they take 100 * R * angle.
"""
import math
import os
import sys
import tempfile
from pathlib import Path

import FoamApp
import Part

sys.path.insert(0, str(Path(__file__).resolve().parent))
from a7_env import Env, V, check, close, finish, mm  # noqa: E402

UP = FoamApp.Rotation()


def square(env, name, at, rotation=UP, half=5.0):
    pts = [V(-half, -half, 0), V(half, -half, 0), V(half, half, 0), V(-half, half, 0)]
    obj = env.doc.addObject("Part::Feature", name)
    obj.Shape = Part.makePolygon(pts + pts[:1])
    obj.Placement = FoamApp.Placement(V(*at), rotation)
    return obj.Name


def path(env, shape):
    obj = env.doc.addObject("Part::Feature", "Path")
    obj.Shape = Part.Wire(shape) if not isinstance(shape, Part.Wire) else shape
    env.doc.recompute()
    return obj.Name


def straight(z0, z1):
    return Part.makeLine(V(0, 0, z0), V(0, 0, z1))


def make(env, how, sections, line, **params):
    if how == "loft":
        return env.run("CAD.LOFT", quiet=True, sections=sections, centerline=line, **params)
    return env.run("CAD.SWEEP", quiet=True, sections=sections, path=line, **params)


def body(label, env, result, volume, low=None, high=None, tol=1e-4):
    if not result.succeeded:
        return check(False, f"{label}: refused: {result.message[:150]}")
    if any("Span" in ref.identifier for ref in result.created):
        return check(False, f"{label}: the cut path is no result of the command: {result.created}")
    shape = env.last(result).Shape
    box = shape.BoundBox
    ends = low is None or (abs(box.ZMin - low) < 1e-3 and abs(box.ZMax - high) < 1e-3)
    return check(shape.isValid() and len(shape.Solids) == 1 and close(shape.Volume, volume, tol) and ends,
                 f"{label}: {volume:.1f} mm3, got {shape.Volume:.1f} from z {box.ZMin:.3f} to {box.ZMax:.3f}")


print("[1] straight centreline, sections at z 10 and 25")
for how in ("loft", "sweep"):
    for z0, z1 in ((10, 25), (0, 40), (-20, 40), (10, 40), (0, 25), (40, 0)):
        env = Env("Span")
        parts = [square(env, "A", (0, 0, 10)), square(env, "B", (0, 0, 25))]
        r = make(env, how, parts, path(env, straight(z0, z1)))
        body(f"{'control: ' if (z0, z1) == (10, 25) else ''}{how}, path z {z0} to {z1}", env, r, 1500, 10, 25)
    for z0, z1 in ((0, 15), (20, 35), (12, 20)):
        env = Env("Span")
        parts = [square(env, "A", (0, 0, 10)), square(env, "B", (0, 0, 25))]
        line, before = path(env, straight(z0, z1)), len(env.doc.Objects)
        r = make(env, how, parts, line)
        check(not r.succeeded and "does not reach" in r.message and len(env.doc.Objects) == before,
              f"{how}, path z {z0} to {z1}: refused, it does not reach both sections: {r.message[:150]}")
env = Env("Span")
r = make(env, "loft", [square(env, "B", (0, 0, 25)), square(env, "A", (0, 0, 10))], path(env, straight(0, 40)))
body("loft with the sections given against the path", env, r, 1500, 10, 25)
env = Env("Span")
r = env.run("CAD.SWEEP", quiet=True, profile=square(env, "A", (0, 0, 0)), path=path(env, straight(0, 40)))
body("control: one profile still runs along the whole path", env, r, 4000, 0, 40)

print("[2] several edges, three sections, other sizes and options")
env = Env("Span")
line = path(env, Part.Wire([straight(0, 12), straight(12, 18), straight(18, 40)]))
body("path of three edges", env, make(env, "loft", [square(env, "A", (0, 0, 10)), square(env, "B", (0, 0, 25))], line),
     1500, 10, 25)
env = Env("Span")
three = [square(env, f"S{z}", (0, 0, z)) for z in (5, 20, 30)]
body("three sections", env, make(env, "loft", three, path(env, straight(0, 40))), 2500, 5, 30)
env = Env("Span")
r = make(env, "sweep", [square(env, "A", (0, 0, 10)), square(env, "B", (0, 0, 25))], path(env, straight(0, 40)), mode="fixed")
body("sweep in fixed mode", env, r, 1500, 10, 25)
env = Env("Span")
r = make(env, "sweep", [square(env, "A", (0, 0, 10)), square(env, "B", (0, 0, 25))], path(env, straight(0, 40)),
         profile_orientation="normal_to_path")
body("sweep with its sections turned to the path", env, r, 1500, 10, 25)
env = Env("Span")
tilt = FoamApp.Rotation(V(0, 1, 0), 20)
r = make(env, "loft", [square(env, "A", (0, 0, 10), tilt), square(env, "B", (0, 0, 25), tilt)], path(env, straight(-5, 45)))
body("sections tilted by 20 degrees", env, r, 1500 * math.cos(math.radians(20)))

print("[3] arcs: radius 50 about the Y axis")


def on_arc(env, name, angle):
    """A square across the arc x = 50 cos a, z = 50 sin a."""
    a = math.radians(angle)
    return square(env, name, (50 * math.cos(a), 0, 50 * math.sin(a)), FoamApp.Rotation(V(0, 1, 0), -angle))


def arc(a0, a1):
    circle = Part.Circle(V(0, 0, 0), V(0, -1, 0), 50)
    start = circle.parameter(V(50 * math.cos(math.radians(a0)), 0, 50 * math.sin(math.radians(a0))))
    return circle.toShape(start, start + math.radians(a1 - a0))


for how in ("loft", "sweep"):
    for a0, a1 in ((20, 70), (0, 90), (-30, 120)):
        env = Env("Span")
        r = make(env, how, [on_arc(env, "A", 20), on_arc(env, "B", 70)], path(env, arc(a0, a1)))
        body(f"{'control: ' if a0 == 20 else ''}{how} on an arc from {a0} to {a1} degrees", env, r,
             5000 * math.radians(50), tol=1e-3)
    env = Env("Span")
    r = make(env, how, [on_arc(env, "A", 20), on_arc(env, "B", 70)], path(env, arc(0, 360)))
    body(f"{how} on a full circle, two sections: the shorter way", env, r, 5000 * math.radians(50), tol=1e-3)
    env = Env("Span")
    r = make(env, how, [on_arc(env, "A", 20), on_arc(env, "M", 200), on_arc(env, "B", 70)], path(env, arc(0, 360)))
    body(f"{how} on a full circle past a section at 200 degrees", env, r, 5000 * math.radians(310), tol=5e-3)
env = Env("Span")
r = make(env, "loft", [on_arc(env, "A", -20), on_arc(env, "B", 30)], path(env, arc(0, 360)))
body("loft across the start of a full circle", env, r, 5000 * math.radians(50), tol=1e-3)

print("[4] the result stays live: edits, undo, a moved part, save and reopen")
env = Env("Span")
line = path(env, straight(0, 40))
a, b = square(env, "A", (0, 0, 10)), square(env, "B", (0, 0, 25))
env.doc.UndoMode = 1
r = make(env, "loft", [a, b], line)
made = env.last(r).Name
env.doc.getObject(b).Placement.Base = V(0, 0, 30)
env.doc.recompute()
shape = env.doc.getObject(made).Shape
again = make(env, "loft", [a, b], line, name="Second")
env.doc.undo()
check(again.succeeded and env.doc.getObject("Second") is None and len([o for o in env.doc.Objects if "Span" in o.Name]) == 1,
      f"undo takes the loft and its cut path away, got {[o.Name for o in env.doc.Objects]}")
check(close(shape.Volume, 2000, 1e-4), f"a section moved to z 30: 2000 mm3, got {shape.Volume:.1f}")
env.doc.getObject(line).Shape = Part.Wire(straight(-10, 60))
env.doc.recompute()
check(close(env.doc.getObject(made).Shape.Volume, 2000, 1e-4), "a longer path leaves it alone")
target = os.path.join(tempfile.mkdtemp(), "span.foamcad")
env.doc.saveAs(target)
FoamApp.closeDocument(env.doc.Name)
doc = FoamApp.openDocument(target)
check(close(doc.getObject(made).Shape.Volume, 2000, 1e-4), "it opens as it was saved")
doc.getObject(a).Placement.Base = V(0, 0, 15)
doc.recompute()
check(close(doc.getObject(made).Shape.Volume, 1500, 1e-4),
      f"after opening it still follows its sections: 1500 mm3, got {doc.getObject(made).Shape.Volume:.1f}")
FoamApp.closeDocument(doc.Name)

env = Env("Span")
line = path(env, straight(0, 40))
a, b = square(env, "A", (0, 0, 10)), square(env, "B", (0, 0, 25))
holder = env.doc.addObject("App::Part", "Holder")
holder.addObjects([env.doc.getObject(n) for n in (a, b, line)])
holder.Placement = FoamApp.Placement(V(100, 0, 0), FoamApp.Rotation(V(1, 0, 0), 90))
env.doc.recompute()
r = make(env, "loft", [a, b], line)
body("inputs in a moved part", env, r, 1500)
if r.succeeded:
    obj = env.last(r)
    centre = obj.getGlobalPlacement().multiply(obj.Placement.inverse()).multVec(obj.Shape.CenterOfMass)
    want = holder.Placement.multVec(V(0, 0, 17.5))
    check((centre - want).Length < 1e-3, f"it stands between its sections: centre {want}, got {centre}")

print("[5] a sweep an earlier version made too long keeps its shape, and a rebuild says so")
env = Env("Span")
line = path(env, straight(0, 40))
a, b = square(env, "A", (0, 0, 10)), square(env, "B", (0, 0, 25))
old = env.doc.addObject("Part::Sweep", "Old")
old.Sections, old.Spine, old.Solid = [env.doc.getObject(a), env.doc.getObject(b)], (env.doc.getObject(line), []), True
env.doc.recompute()
volume = old.Shape.Volume
box = env.box("Other", 10, 10, 10, at=(50, 0, 0))
r = env.run("CAD.FEATURE.SET", object=box, property="Length", value=mm(20))
check(r.succeeded and not any("Old" in str(w) for w in r.warnings), "control: an edit elsewhere says nothing about it")
r = env.run("CAD.FEATURE.SET", object="Old", property="Frenet", value=True)
check(r.succeeded and close(old.Shape.Volume, volume, 1e-6) and any("Old" in str(w) for w in r.warnings),
      f"an edit of it keeps {volume:.0f} mm3 and names it: {list(r.warnings)} {r.message[:120]}")

print("[6] a closed path with two sections: the shorter way, said; neither shorter: refused")


def ring_section(env, name, degrees):
    turn = FoamApp.Rotation(V(0, 0, 1), degrees).multiply(FoamApp.Rotation(V(1, 0, 0), 90))
    return square(env, name, FoamApp.Rotation(V(0, 0, 1), degrees).multVec(V(50, 0, 0)), turn)


CIRCLE = Part.makeCircle(50)
for how in ("loft", "sweep"):
    for degrees, share in ((90, 0.25), (270, 0.25), (170, 170 / 360), (180, None), (180.8, None)):
        env = Env("Ring")
        parts = [ring_section(env, "A", 0), ring_section(env, "B", degrees)]
        line, before = path(env, CIRCLE), len(env.doc.Objects)
        r = make(env, how, parts, line)
        if share is None:
            check(not r.succeeded and "equally long" in r.message and len(env.doc.Objects) == before,
                  f"{how}, {degrees} degrees apart: refused, both ways are equally long: {r.message[:200]}")
            continue
        body(f"{how}, {degrees} degrees apart", env, r, 100 * 2 * math.pi * 50 * share, tol=2e-3)
        check(any("shorter way" in str(w) for w in r.warnings), f"and it says that it goes the shorter way: {list(r.warnings)}")
    env = Env("Ring")
    r = make(env, how, [ring_section(env, n, d) for n, d in (("A", 0), ("C", 90), ("B", 180))], path(env, CIRCLE))
    body(f"{how}, a third section chooses the way", env, r, 100 * math.pi * 50, tol=2e-3)
    check(r.succeeded and not any("shorter way" in str(w) for w in r.warnings), "control: nothing to say about three sections")

print("[7] the hidden helpers go with the loft or the sweep, in one undo step")
for how, params in (("loft", {}), ("sweep", {}), ("sweep", {"profile_orientation": "normal_to_path"})):
    env = Env("Gone")
    env.doc.UndoMode = 1
    parts = [square(env, "A", (0, 0, 10)), square(env, "B", (0, 0, 25))]
    line = path(env, straight(0, 40))
    shown = {o.Name: o.Visibility for o in env.doc.Objects}
    r = make(env, how, parts, line, **params)
    made = env.last(r).Name
    full, label = sorted(o.Name for o in env.doc.Objects), f"{how} {params.get('profile_orientation', '')}".strip()
    check(any(n.endswith("Span") for n in full), f"control: {label}: the hidden path is there: {full}")
    steps = env.doc.UndoCount
    r = env.run("CAD.DELETE", objects=[made])
    check(r.succeeded and {o.Name: o.Visibility for o in env.doc.Objects} == shown and env.doc.UndoCount == steps + 1,
          f"{label}: deleted: only what was there before it is left, shown as before, one undo step: "
          f"{ {o.Name: o.Visibility for o in env.doc.Objects} } {r.message[:200]}")
    env.doc.undo()
    env.doc.recompute()
    check(sorted(o.Name for o in env.doc.Objects) == full and close(env.doc.getObject(made).Shape.Volume, 1500, 1e-4),
          f"{label}: Undo brings all of them back: {sorted(o.Name for o in env.doc.Objects)}")
    env.doc.getObject("A").Placement.Base = V(0, 0, 5)
    env.doc.recompute()
    check(close(env.doc.getObject(made).Shape.Volume, 2000, 1e-4), f"{label}: and it is live: 2000 mm3, got "
          f"{env.doc.getObject(made).Shape.Volume:.1f}")
env = Env("Kept")
parts = [square(env, "A", (0, 0, 10)), square(env, "B", (0, 0, 25))]
made = env.last(make(env, "loft", parts, path(env, straight(0, 40)))).Name
span = next(o.Name for o in env.doc.Objects if o.Name.endswith("Span"))
env.doc.addObject("Part::Extrusion", "Own").Base = env.doc.getObject(span)
r = env.run("CAD.DELETE", objects=[made])
check(r.succeeded and env.doc.getObject(span) is not None, f"control: a hidden path something else uses stays: {r.message[:200]}")
FoamApp.closeDocument(env.doc.Name)

finish("P38 SWEEP SPAN CHECK")
