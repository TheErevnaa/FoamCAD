# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 W0-E, BUG-2747 (High): CAD.SURFACE.BOUNDARY with edges picked from one object.

Baseline fault (PLAN-023 L3-002, confirmed by V1, broader): 4 edges of one face object forming a closed loop are
refused at recompute ("a fitted boundary patch has 2 edges ... or 4 edges (a loop); got 1"); 2 opposite edges of one
object fail too. Cause traced by V1: PropertyLinkSubList reads back as one entry per object.
Acceptance (PLAN-024 wave 1, lane 1-C): Boundary accepts 2 and 4 edges picked from one object.
Control: 4 separate line objects already commit area 100.

Run: python Distribution/run_checks.py --filter bug2747_boundary_edges_p24_check
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from a7_env import Env, V, check, close, finish  # noqa: E402
import Part  # noqa: E402


def feature(env, name, shape):
    obj = env.doc.addObject("Part::Feature", name)
    obj.Shape = shape
    env.doc.recompute()
    return obj


print("[1] 4 edges of one 10x10 face object (a closed loop)")
env = Env("P24Bnd2747a")
feature(env, "P1", Part.makePlane(10, 10))
r = env.run("CAD.SURFACE.BOUNDARY", quiet=True, boundary=["P1.Edge1", "P1.Edge2", "P1.Edge3", "P1.Edge4"],
            name="Bnd4")
print("    ->", "committed" if r.succeeded else str(r.message)[:300])
if check(r.succeeded, "4 edges of one object commit a boundary patch"):
    s = env.last(r).Shape
    check(len(s.Faces) == 1 and close(s.Area, 100.0, 1e-4), f"one face, area 100 (faces={len(s.Faces)} area={s.Area:.4f})")

print("[2] 2 opposite edges of one 10x10 face object")
env = Env("P24Bnd2747b")
feature(env, "P1", Part.makePlane(10, 10))
r = env.run("CAD.SURFACE.BOUNDARY", quiet=True, boundary=["P1.Edge1", "P1.Edge3"], name="Bnd2")
print("    ->", "committed" if r.succeeded else str(r.message)[:300])
if check(r.succeeded, "2 opposite edges of one object commit a boundary patch"):
    s = env.last(r).Shape
    check(len(s.Faces) == 1 and close(s.Area, 100.0, 1e-4), f"one face, area 100 (faces={len(s.Faces)} area={s.Area:.4f})")

print("[3] control: 4 separate line objects")
env = Env("P24Bnd2747c")
pts = [V(0, 0, 0), V(10, 0, 0), V(10, 10, 0), V(0, 10, 0)]
for i in range(4):
    feature(env, f"L{i}", Part.makeLine(pts[i], pts[(i + 1) % 4]))
r = env.run("CAD.SURFACE.BOUNDARY", boundary=["L0.Edge1", "L1.Edge1", "L2.Edge1", "L3.Edge1"], name="BndSep")
if check(r.succeeded, "4 separate line objects commit"):
    check(close(env.last(r).Shape.Area, 100.0, 1e-4), "area 100")
finish("bug2747_boundary_edges_p24_check")
