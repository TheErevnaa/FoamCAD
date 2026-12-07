# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 6-E headless check: BUG-2731 (knot addressing), BUG-2734 (parameter group) and BUG-3230 (a tiny
rolling-ball radius is refused at once, not traced for minutes), all through the facade.

Run: gui_slot.py --cmd --runtime f <this file>
"""
import math
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _bugfix_env import Env, check, finish, mm  # noqa: E402

from foamcad.cad import rolling_fillet  # noqa: E402
from foamcad.facade import Quantity  # noqa: E402


def xy(x, y):
    return [mm(x), mm(y)]


print("[BUG-2731] CONSTRAINT.ADD addresses a knot (through point) of an interpolated B-spline")
env = Env("P24W6E2731")
sk = env.run("CAD.SKETCH.CREATE", plane="XY", name="SkI").created[0].identifier
r = env.run("CAD.SKETCH.GEOMETRY.CREATE", sketch=sk, geometry="bspline",
            points=[xy(0, 0), xy(10, 5), xy(20, 0), xy(30, 5)])
gi = r.artifacts[-1].payload.get("geometry_index") if r.succeeded and r.artifacts else 0
r1 = env.run("CAD.SKETCH.CONSTRAINT.ADD", sketch=sk, constraint="distance_x", geometry=gi, knot=1, value=mm(10))
check(r1.succeeded, f"knot=1 distance_x 10 mm is accepted ({str(r1.message)[:120]})")
r2 = env.run("CAD.SKETCH.CONSTRAINT.ADD", sketch=sk, constraint="distance_x", geometry=gi, knot=2, value=mm(24))
check(r2.succeeded, f"knot=2 distance_x 24 mm is accepted ({str(r2.message)[:120]})")
env.doc.recompute()
curve = env.obj(sk).Geometry[gi]
knots = curve.getKnots()
at = [curve.value(k) for k in knots]
print(f"    knots {[round(k, 4) for k in knots]} -> x {[round(p.x, 4) for p in at]}")
check(len(at) == 4 and abs(at[1].x - 10.0) < 1e-6 and abs(at[2].x - 24.0) < 1e-6,
      "the curve now passes x 10 at knot 1 and x 24 at knot 2 (the through points moved)")
r3 = env.run("CAD.SKETCH.CONSTRAINT.ADD", quiet=True, sketch=sk, constraint="distance_x", geometry=gi, knot=9,
             value=mm(1))
check(not r3.succeeded and "knots" in str(r3.message), f"knot=9 is refused with a reason ({str(r3.message)[:140]})")
r4 = env.run("CAD.SKETCH.CONSTRAINT.ADD", quiet=True, sketch=sk, constraint="distance_x", geometry=gi, knot=1,
             pole=1, value=mm(1))
check(not r4.succeeded, f"knot and pole together are refused ({str(r4.message)[:140]})")

print("[BUG-2734] PARAM.REGISTER / PARAM.REPLACE carry a group")
env = Env("P24W6E2734")
r = env.run("PARAM.REGISTER", name="grouped_p", value=mm(2), dimension="length", group="front_wheels")
check(r.succeeded, f"PARAM.REGISTER accepts group='front_wheels' ({str(r.message)[:120]})")
rows = {row["display_name"]: row for row in env.facade.parameters()}
check(rows.get("grouped_p", {}).get("group") == "front_wheels", "the parameter row reports group 'front_wheels'")
r = env.run("PARAM.REPLACE", parameter="grouped_p", group="rear wheels")
rows = {row["display_name"]: row for row in env.facade.parameters()}
check(r.succeeded and rows["grouped_p"].get("group") == "rear wheels",
      f"PARAM.REPLACE moves it to 'rear wheels' ({rows['grouped_p'].get('group')!r})")
r = env.run("PARAM.REGISTER", quiet=True, name="long_group", value=mm(1), dimension="length", group="g" * 81)
check(not r.succeeded and "80" in str(r.message), f"an 81-character group is refused ({str(r.message)[:140]})")
r = env.run("PARAM.REGISTER", name="plain_p", value=mm(1), dimension="length")
rows = {row["display_name"]: row for row in env.facade.parameters()}
check(r.succeeded and rows["plain_p"].get("group") == "", "a parameter without a group has group ''")

print("[BUG-3230] CAD.FILLET r 0.02 on the prop-root junction is refused quickly, with the radius that works")
src = (Path(__file__).resolve().parent / "prop_root_fillet_gui_check.py").read_text(encoding="utf8")
ns = {}
exec(src.split("def main():")[0].replace("from job_wait import resolve as _settled", "_settled = None"), ns)
env = Env("P24W6E3230")


def run(op, **p):
    result = env.run(op, **p)
    assert result.succeeded, (op, result.message)
    return result


secs = []
for i, (radius, chord, thick, beta) in enumerate(ns["STATIONS"]):
    name = run("CAD.SKETCH.CREATE", name=f"S{i}", plane="YZ",
               position=[mm(radius), mm(0), mm(40.5)]).created[0].identifier
    pts = ns["section_points"](chord, thick, beta)
    run("CAD.SKETCH.GEOMETRY.CREATE", sketch=name, geometry="bspline", points=[xy(x, y) for x, y in pts])
    run("CAD.SKETCH.GEOMETRY.CREATE", sketch=name, geometry="line", start=xy(*pts[-1]), end=xy(*pts[0]))
    secs.append(name)
run("CAD.LOFT", sections=secs, solid=True, ruled=False, name="Blade1")
run("CAD.PATTERN.CIRCULAR", base="Blade1", count=3, angle=Quantity(360.0, "deg"), axis="Z", name="Blades")
run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Hub", radius=mm(8), height=mm(5),
    position=[mm(0), mm(0), mm(38)], rotation=Quantity(60.0, "deg"), axis="Z")
run("CAD.BOOLEAN.FUSE", base="Hub", tools=["Blades"], name="Fused", refine=True)
shape = env.obj("Fused").Shape
junction = [i for i, e in enumerate(shape.Edges, 1) if rolling_fillet.concave(shape, e)]
check(len(junction) == 12, f"the junction is 12 concave edges ({len(junction)})")
start = time.time()
r = env.run("CAD.FILLET", quiet=True, base="Fused", edges=junction, radius=mm(0.02), name="Tiny")
took = time.time() - start
message = str(r.message)
print(f"    r0.02: {r.status.value} in {took:.1f} s: {message[:400]}")
check(not r.succeeded, "r 0.02 does not commit a fillet")
check("too small" in message and "at least 0.148 mm" in message,
      "the refusal says the ball is too small and names the smallest radius that is traced (0.148 mm)")
check(took < 60.0, f"the refusal comes in under 60 s ({took:.1f} s; the trace alone would be over 300 s)")
check(env.obj("Tiny") is None and env.obj("Fused") is not None and math.isclose(
      env.obj("Fused").Shape.Volume, shape.Volume, rel_tol=1e-9), "the model is unchanged after the refusal")
finish("p24_w6e_rows_check")
