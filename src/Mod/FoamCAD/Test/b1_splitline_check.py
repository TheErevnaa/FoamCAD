# SPDX-License-Identifier: LGPL-2.1-or-later
"""B1 CAD.SPLIT_LINE (headless): project, intersect and silhouette split lines on the faces of a solid.

Run:  foamcadcmd Test/b1_splitline_check.py
Tolerances: the split never changes the volume (1e-9 relative); imprinted edges lie within 1e-4 mm of the
curve that made them; an analytic silhouette (cylinder, sphere) is exact, a sampled one (cone, B-spline) is
reported as its largest angle between the face normal and the view direction (< 0.05 deg here).
"""
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from b1_env import (Env, V, check, circle2, close, finish, line2, make_sketch, mm, xy_plane, xz_plane)  # noqa: E402
import FoamApp  # noqa: E402


def report(r):
    return [a for a in r.artifacts if a.kind == "split_line_report"][0].payload


def split_ok(env, r, base, faces_expected, label):
    ok = check(r.succeeded, f"{label} succeeds: " + str(getattr(r, "message", ""))[:120])
    if not ok:
        return None
    out = env.last(r)
    before = env.doc.getObject(base).Shape
    check(out.Shape.isValid() and len(out.Shape.Solids) == 1, f"{label}: one valid solid")
    check(close(out.Shape.Volume, before.Volume, 1e-9), f"{label}: volume unchanged")
    check(len(out.Shape.Faces) == faces_expected, f"{label}: {len(before.Faces)} -> {len(out.Shape.Faces)} faces (expected {faces_expected})")
    return out


print("[1] project a line onto a flat face")
env = Env("B1SplitProject")
box = env.box("Block", 20, 20, 10)
sk = make_sketch(env, "Cut", xy_plane(20), [line2((10, -5), (10, 25))])
r = env.run("CAD.SPLIT_LINE", target=box, mode="project", tool=sk.Name)
out = split_ok(env, r, box, 7, "a crossing line")
if out:
    pl = report(r)
    check(abs(pl["total_length_mm"] - 20.0) < 1e-4 and pl["faces_split"] == 1, f"one 20 mm edge on one face: {pl['total_length_mm']}, {pl['faces_split']}")
    check(pl["mode"] == "project" and all(abs(e["deviation_mm"]) < 1e-4 for e in pl["edges"]), "edge deviation reported and < 1e-4")
print("[2] a closed loop projected onto a face")
env = Env("B1SplitLoop")
box = env.box("Block", 20, 20, 10)
sk = make_sketch(env, "Ring", xy_plane(20), [circle2(10, 10, 4)])
r = env.run("CAD.SPLIT_LINE", target=box, mode="project", tool=sk.Name)
split_ok(env, r, box, 7, "a circle inside the top face")
print("[3] project onto a curved face, front-facing only unless through")
env = Env("B1SplitCurved")
rod = env.run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Rod", radius=mm(10), height=mm(20)).created[0].identifier
sk = make_sketch(env, "Gen", xz_plane(-30), [line2((3, -5), (3, 25))])
r = env.run("CAD.SPLIT_LINE", target=rod, mode="project", tool=sk.Name)
out = split_ok(env, r, rod, 4, "a generator line on the cylinder")
if out:
    d = max(abs(math.hypot(v.Point.x, v.Point.y) - 10.0) for e in report(r)["edges"] for v in [out.Shape.getElement(e["ref"].split(".")[1]).Vertexes[0]])
    check(d < 1e-4, f"the new edge lies on the cylinder (radius error {d:.2e})")
r = env.run("CAD.SPLIT_LINE", target=rod, mode="project", tool=sk.Name, through=True, name="Both")
split_ok(env, r, rod, 5, "through=True also splits the back")
print("[4] intersect with a plane and with a solid")
env = Env("B1SplitIntersect")
box = env.box("Block", 20, 20, 10)
r = env.run("CAD.SPLIT_LINE", target=box, mode="intersect", plane="XY", offset=mm(5))
split_ok(env, r, box, 10, "the plane z = 5")
slab = env.box("Slab", 100, 100, 1, at=(-40, -40, 3))
r = env.run("CAD.SPLIT_LINE", target=box, mode="intersect", tool=slab, name="TwoLines")
split_ok(env, r, box, 14, "a slab 3..4 mm")
print("[5] silhouette")
env = Env("B1SplitSilhouette")
rod = env.run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Rod", radius=mm(5), height=mm(30)).created[0].identifier
r = env.run("CAD.SPLIT_LINE", target=rod, mode="silhouette", direction=[1, 0, 0])
out = split_ok(env, r, rod, 5, "cylinder seen along X")
if out:
    pl = report(r)
    check(len(pl["edges"]) == 2 and abs(pl["total_length_mm"] - 60.0) < 1e-4, f"two 30 mm lines at y = +/-5: {pl['total_length_mm']}")
    ys = sorted(round(out.Shape.getElement(e["ref"].split(".")[1]).CenterOfMass.y, 6) for e in pl["edges"])
    check(ys == [-5.0, 5.0], f"the lines are at y = {ys}")
ball = env.run("CAD.PRIMITIVE.CREATE", kind="sphere", name="Ball", radius=mm(8)).created[0].identifier
r = env.run("CAD.SPLIT_LINE", target=ball, mode="silhouette", direction=[0, 0, 1], name="BallSplit")
out = split_ok(env, r, ball, 2, "sphere seen along Z (the equator)")
cone = env.run("CAD.PRIMITIVE.CREATE", kind="cone", name="Cone", radius1=mm(10), radius2=mm(3), height=mm(20)).created[0].identifier
r = env.run("CAD.SPLIT_LINE", target=cone, mode="silhouette", direction=[1, 0, 0], name="ConeSplit")
out = split_ok(env, r, cone, 5, "cone seen along X (sampled)")
if out:
    pl = report(r)
    check(pl["max_normal_deviation_deg"] < 0.05, f"sampled silhouette: normal deviation {pl['max_normal_deviation_deg']:.4f} deg")
    check(all(abs(e["deviation_mm"]) < 1e-4 for e in pl["edges"]), "edges within 1e-4 mm of the face")
box2 = env.box("Cube", 10, 10, 10, at=(50, 0, 0))
r = env.run("CAD.SPLIT_LINE", target=box2, mode="silhouette", direction=[0, 0, 1], quiet=True)
check(not r.succeeded and "silhouette" in r.message.lower() and "planar" in r.message.lower(), "a box has no silhouette: " + str(r.message)[:120])
print("[6] refusals")
env = Env("B1SplitRefuse")
box = env.box("Block", 20, 20, 10)
short = make_sketch(env, "Short", xy_plane(20), [line2((5, 5), (15, 5))])
r = env.run("CAD.SPLIT_LINE", target=box, mode="project", tool=short.Name, quiet=True)
check(not r.succeeded and "divide" in r.message and "Block" in r.message, "a curve that does not cross the face is refused: " + str(r.message)[:150])
r = env.run("CAD.SPLIT_LINE", target=box, mode="project", quiet=True)
check(not r.succeeded and "tool" in r.message, "project needs a tool: " + str(r.message)[:100])
r = env.run("CAD.SPLIT_LINE", target=box, mode="twist", tool=short.Name, quiet=True)
check(not r.succeeded and "mode" in r.message, "a bad mode is refused: " + str(r.message)[:100])
r = env.run("CAD.SPLIT_LINE", target=box, mode="intersect", quiet=True)
check(not r.succeeded and ("tool" in r.message or "plane" in r.message), "intersect needs a tool or plane: " + str(r.message)[:100])
r = env.run("CAD.SPLIT_LINE", target=box, mode="intersect", plane="XY", offset=mm(50), quiet=True)
check(not r.succeeded and "does not" in r.message, "a plane that misses the part is refused: " + str(r.message)[:100])
r = env.run("CAD.SPLIT_LINE", target=box, mode="project", tool=short.Name, direction=[1, 0, 0], quiet=True)
check(not r.succeeded, "a direction along the sketch plane refuses or fails cleanly: " + str(r.message)[:100])
check(abs(env.doc.getObject(box).Shape.Volume - 4000.0) < 1e-9 and len(env.doc.getObject(box).Shape.Faces) == 6, "refusals leave the target untouched")
finish("b1_splitline_check")
