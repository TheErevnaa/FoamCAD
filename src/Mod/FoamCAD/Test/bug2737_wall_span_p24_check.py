# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W0-E, BUG-2737 (Critical): CAD.BIM.WALL spans start to end.

Baseline fault (PLAN-023 L6-001, confirmed by V2): a wall (0,0,0)->(4000,0,0) is centred on its start point, bbox
x -2000..2000; a second wall (4000,0,0)->(4000,3000,0) spans y -1500..1500, so walls drawn end to end do not meet.
Acceptance (PLAN-024 wave 1, lane 1-E): wall spans start to end exactly; two walls drawn end to end share the corner.

Run: python Distribution/run_checks.py --filter bug2737_wall_span_p24_check
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from a7_env import Env, V, check, finish, mm  # noqa: E402

T = 200.0  # thickness, centred on the axis (align Center)
env = Env("P24Wall2737")
r1 = env.run("CAD.BIM.WALL", start=(mm(0), mm(0), mm(0)), end=(mm(4000), mm(0), mm(0)), thickness=mm(T),
             height=mm(3000), align="Center")
r2 = env.run("CAD.BIM.WALL", start=(mm(4000), mm(0), mm(0)), end=(mm(4000), mm(3000), mm(0)), thickness=mm(T),
             height=mm(3000), align="Center")
if check(r1.succeeded and r2.succeeded, "both walls commit"):
    w1, w2 = env.last(r1), env.last(r2)
    env.doc.recompute()
    b1, b2 = w1.Shape.BoundBox, w2.Shape.BoundBox
    print(f"    W1 bbox x {b1.XMin:.1f}..{b1.XMax:.1f} y {b1.YMin:.1f}..{b1.YMax:.1f}")
    print(f"    W2 bbox x {b2.XMin:.1f}..{b2.XMax:.1f} y {b2.YMin:.1f}..{b2.YMax:.1f}")
    # the axis must run start -> end; the corner join may add up to half a thickness at either end
    check(-T / 2 - 1e-6 <= b1.XMin <= 1e-6 and 4000 - 1e-6 <= b1.XMax <= 4000 + T / 2 + 1e-6,
          f"W1 spans x 0..4000 (allowing a T/2 corner extension), got {b1.XMin:.1f}..{b1.XMax:.1f}")
    check(-T / 2 - 1e-6 <= b2.YMin <= 1e-6 and 3000 - 1e-6 <= b2.YMax <= 3000 + T / 2 + 1e-6,
          f"W2 spans y 0..3000 (allowing a T/2 corner extension), got {b2.YMin:.1f}..{b2.YMax:.1f}")
    check(w1.Shape.isInside(V(2000, 0, 1500), 1e-6, True) and not w1.Shape.isInside(V(-1000, 0, 1500), 1e-6, True),
          "W1 is solid at x=2000 and empty at x=-1000")
    check(w2.Shape.isInside(V(4000, 1500, 1500), 1e-6, True) and not w2.Shape.isInside(V(4000, -1000, 1500), 1e-6, True),
          "W2 is solid at y=1500 and empty at y=-1000")
    corner = V(4000, 0, 1500)
    check(w1.Shape.isInside(corner, 1e-6, True) and w2.Shape.isInside(corner, 1e-6, True),
          "the two walls share the corner point (4000, 0)")
    gap = w1.Shape.distToShape(w2.Shape)[0]
    check(gap <= 1e-6, f"walls drawn end to end touch (distance {gap:.3f} mm)")
finish("bug2737_wall_span_p24_check")
