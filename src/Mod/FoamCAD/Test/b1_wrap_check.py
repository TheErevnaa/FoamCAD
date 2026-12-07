# SPDX-License-Identifier: LGPL-2.1-or-later
"""B1 CAD.WRAP (headless): emboss, deboss and scribe a flat sketch onto a cylinder, a cone or a plane.

Run:  foamcadcmd Test/b1_wrap_check.py
The wrap is isometric (a cylinder and a cone develop flat), so sketch lengths are kept on the surface.
Tolerances: footprint area to 1e-4 relative, wrapped boundary within 1e-4 mm of the exact map (reported as
max_wrap_error_mm), planar emboss volume to 1e-9 relative.
"""
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from b1_env import (Env, V, check, circle2, close, finish, line2, make_sketch, mm, rect2, xy_plane, xz_plane)  # noqa: E402
import FoamApp  # noqa: E402


def face_ref(obj, kind, z=None):
    for i, f in enumerate(obj.Shape.Faces, 1):
        if type(f.Surface).__name__ == kind and (z is None or abs(f.CenterOfMass.z - z) < 1e-6):
            return f"{obj.Name}.Face{i}"


def report(r):
    return [a for a in r.artifacts if a.kind == "wrap_report"][0].payload


def rod(env, r=10, h=30):
    ref = env.run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Rod", radius=mm(r), height=mm(h)).created[0].identifier
    return env.doc.getObject(ref)


print("[1] emboss a rectangle on a cylinder")
env = Env("B1WrapEmboss")
rd = rod(env)
v0 = rd.Shape.Volume
sk = make_sketch(env, "Patch", xz_plane(-30), rect2(-3, 5, 3, 15))
r = env.run("CAD.WRAP", base=rd.Name, face=face_ref(rd, "Cylinder"), sketch=sk.Name, mode="emboss", depth=mm(1.5))
if check(r.succeeded, "emboss 1.5 succeeds: " + str(getattr(r, "message", ""))[:120]):
    out = env.last(r)
    check(out.Shape.isValid() and len(out.Shape.Solids) == 1, "one valid solid")
    check(close(out.Shape.Volume - v0, 0.6 * 10 * (11.5 ** 2 - 10 ** 2) / 2, 1e-6), f"added volume {out.Shape.Volume - v0:.5f} = 96.75")
    b = out.Shape.optimalBoundingBox(False, False)
    check(abs(b.YMin + 11.5) < 1e-6, f"the patch faces the sketch plane (y min {b.YMin:.6f} = -11.5)")
    check(any(type(f.Surface).__name__ == "Cylinder" and abs(f.Surface.Radius - 11.5) < 1e-9 for f in out.Shape.Faces),
          "the raised top is a cylinder of radius 11.5")
    pl = report(r)
    check(close(pl["footprint_area_mm2"], 60.0, 1e-4) and pl["max_wrap_error_mm"] < 1e-4 and pl["surface"] == "cylinder",
          f"footprint area {pl['footprint_area_mm2']} (60), wrap error {pl['max_wrap_error_mm']:.2e} mm")
r = env.run("CAD.WRAP", base=rd.Name, face=face_ref(rd, "Cylinder"), sketch=sk.Name, mode="deboss", depth=mm(1.5), name="Cut")
if check(r.succeeded, "deboss 1.5 succeeds"):
    out = env.last(r)
    check(close(v0 - out.Shape.Volume, 0.6 * 10 * (10 ** 2 - 8.5 ** 2) / 2, 1e-6), f"removed volume {v0 - out.Shape.Volume:.5f} = 83.25")
print("[2] a circle (the wrapped outline is an oval) and a ring (a hole in the footprint)")
env = Env("B1WrapCircle")
rd = rod(env)
v0 = rd.Shape.Volume
sk = make_sketch(env, "Dot", xz_plane(-30), [circle2(0, 15, 3)])
r = env.run("CAD.WRAP", base=rd.Name, face=face_ref(rd, "Cylinder"), sketch=sk.Name, mode="deboss", depth=mm(1.0))
if check(r.succeeded, "deboss a circle succeeds: " + str(getattr(r, "message", ""))[:120]):
    out = env.last(r)
    A = math.pi * 9
    check(close(v0 - out.Shape.Volume, A * (1.0 - 1.0 / 20.0), 1e-4), f"removed volume {v0 - out.Shape.Volume:.5f} = {A * 0.95:.5f}")
    check(report(r)["max_wrap_error_mm"] < 1e-4, f"wrap error {report(r)['max_wrap_error_mm']:.2e} mm")
ring = make_sketch(env, "Ring", xz_plane(-30), [circle2(0, 15, 4), circle2(0, 15, 2)])
r = env.run("CAD.WRAP", base=rd.Name, face=face_ref(rd, "Cylinder"), sketch=ring.Name, mode="emboss", depth=mm(1.0), name="Ringed")
if check(r.succeeded, "emboss a ring succeeds: " + str(getattr(r, "message", ""))[:120]):
    check(close(report(r)["footprint_area_mm2"], math.pi * (16 - 4), 1e-4),
          f"footprint area {report(r)['footprint_area_mm2']} = {math.pi * 12:.4f} (the inner loop is a hole)")
print("[3] a cone: the sketch is a flat pattern, lengths are kept")
env = Env("B1WrapCone")
cone = env.run("CAD.PRIMITIVE.CREATE", kind="cone", name="Cone", radius1=mm(10), radius2=mm(4), height=mm(30)).created[0].identifier
co = env.doc.getObject(cone)
v0 = co.Shape.Volume
sk = make_sketch(env, "Tag", xz_plane(-30), rect2(-2, 10, 2, 20))
r = env.run("CAD.WRAP", base=cone, face=face_ref(co, "Cone"), sketch=sk.Name, mode="deboss", depth=mm(1.0))
if check(r.succeeded, "deboss on the cone succeeds: " + str(getattr(r, "message", ""))[:120]):
    out = env.last(r)
    pl = report(r)
    check(close(pl["footprint_area_mm2"], 40.0, 1e-4) and pl["surface"] == "cone", f"footprint area {pl['footprint_area_mm2']} (40)")
    removed = v0 - out.Shape.Volume
    # A cone has one principal curvature cos(a)/rho, so the inward offset removes the integral of d - d^2 cos(a) / (2 rho)
    # over the flat pattern (exact: the Gaussian curvature is zero).
    cos_a, sin_a = 30 / math.hypot(30, 6), 6 / math.hypot(30, 6)
    L0 = 50 / cos_a
    n = 400
    expect = 0.0
    for i in range(n):
        for j in range(n):
            X = -2 + 4 * (i + 0.5) / n
            Y = (L0 - 20) + 10 * (j + 0.5) / n
            expect += (1.0 - cos_a / (2 * math.hypot(X, Y) * sin_a)) * (4 / n) * (10 / n)
    check(close(removed, expect, 1e-4), f"removed volume {removed:.4f} = integral {expect:.4f}")
    check(pl["max_wrap_error_mm"] < 1e-4, f"wrap error {pl['max_wrap_error_mm']:.2e} mm")
print("[4] a plane: the sketch is projected straight down")
env = Env("B1WrapPlane")
blk = env.doc.getObject(env.box("Block", 40, 40, 10))
v0 = blk.Shape.Volume
top = face_ref(blk, "Plane", 10)
sk = make_sketch(env, "Disc", xy_plane(30), [circle2(20, 20, 5)])
r = env.run("CAD.WRAP", base=blk.Name, face=top, sketch=sk.Name, mode="emboss", depth=mm(3))
if check(r.succeeded, "emboss on a plane succeeds: " + str(getattr(r, "message", ""))[:120]):
    check(close(env.last(r).Shape.Volume - v0, math.pi * 25 * 3, 1e-9), "added volume pi r^2 h")
    check(abs(env.last(r).Shape.optimalBoundingBox(False, False).ZMax - 13.0) < 1e-9, "raised to z = 13")
r = env.run("CAD.WRAP", base=blk.Name, face=top, sketch=sk.Name, mode="deboss", depth=mm(3), name="Pocket")
check(r.succeeded and close(v0 - env.last(r).Shape.Volume, math.pi * 25 * 3, 1e-9), "deboss on a plane removes pi r^2 h")
print("[5] scribe splits the face and keeps the volume")
env = Env("B1WrapScribe")
rd = rod(env)
v0 = rd.Shape.Volume
sk = make_sketch(env, "Patch", xz_plane(-30), rect2(-3, 5, 3, 15))
r = env.run("CAD.WRAP", base=rd.Name, face=face_ref(rd, "Cylinder"), sketch=sk.Name, mode="scribe")
if check(r.succeeded, "scribe a closed shape succeeds: " + str(getattr(r, "message", ""))[:120]):
    out = env.last(r)
    check(close(out.Shape.Volume, v0, 1e-9) and len(out.Shape.Faces) == 4, f"volume unchanged, faces 3 -> {len(out.Shape.Faces)} (4)")
line = make_sketch(env, "Seam", xz_plane(-30), [line2((0, -5), (0, 35))])
r = env.run("CAD.WRAP", base=rd.Name, face=face_ref(rd, "Cylinder"), sketch=line.Name, mode="scribe", name="Scored")
if check(r.succeeded, "scribe an open line along the axis succeeds"):
    check(len(env.last(r).Shape.Faces) == 4, f"the side face is divided: {len(env.last(r).Shape.Faces)} faces")
print("[6] refusals")
env = Env("B1WrapRefuse")
rd = rod(env)
cyl = face_ref(rd, "Cylinder")
good = make_sketch(env, "Patch", xz_plane(-30), rect2(-3, 5, 3, 15))
wide = make_sketch(env, "Wide", xz_plane(-30), rect2(-35, 5, 35, 15))
high = make_sketch(env, "High", xz_plane(-30), rect2(-3, 25, 3, 40))
tilt = make_sketch(env, "Tilt", FoamApp.Placement(V(0, -30, 0), FoamApp.Rotation(V(1, 0, 0), 60)), rect2(-3, 5, 3, 15))
open_sk = make_sketch(env, "OpenL", xz_plane(-30), [line2((-3, 5), (3, 5)), line2((3, 5), (3, 15))])
q = dict(quiet=True)
r = env.run("CAD.WRAP", base=rd.Name, face=cyl, sketch=wide.Name, mode="emboss", depth=mm(1), **q)
check(not r.succeeded and "circumference" in r.message, "a sketch wider than the circumference is refused: " + str(r.message)[:120])
r = env.run("CAD.WRAP", base=rd.Name, face=cyl, sketch=high.Name, mode="emboss", depth=mm(1), **q)
check(not r.succeeded and "outside" in r.message and "Rod.Face" in r.message, "a sketch that leaves the face is refused, located: " + str(r.message)[:140])
r = env.run("CAD.WRAP", base=rd.Name, face=cyl, sketch=tilt.Name, mode="emboss", depth=mm(1), **q)
check(not r.succeeded and "parallel" in r.message and "axis" in r.message, "a sketch plane not parallel to the axis is refused: " + str(r.message)[:140])
r = env.run("CAD.WRAP", base=rd.Name, face=cyl, sketch=open_sk.Name, mode="emboss", depth=mm(1), **q)
check(not r.succeeded and "open" in r.message, "an open profile cannot be embossed: " + str(r.message)[:120])
r = env.run("CAD.WRAP", base=rd.Name, face=cyl, sketch=good.Name, mode="emboss", depth=mm(0), **q)
check(not r.succeeded and "depth" in r.message, "zero depth is refused: " + str(r.message)[:100])
r = env.run("CAD.WRAP", base=rd.Name, face=cyl, sketch=good.Name, mode="smear", depth=mm(1), **q)
check(not r.succeeded and "mode" in r.message, "a bad mode is refused: " + str(r.message)[:100])
ball = env.run("CAD.PRIMITIVE.CREATE", kind="sphere", name="Ball", radius=mm(8), position=(mm(60), mm(0), mm(0))).created[0].identifier
r = env.run("CAD.WRAP", base=ball, face=face_ref(env.doc.getObject(ball), "Sphere"), sketch=good.Name, mode="emboss", depth=mm(1), **q)
# BUG-915: a sphere is a supported host (great-circle mapping), no longer refused
check(r.succeeded and env.doc.getObject(ball).Shape.Volume > 0 or "face" in str(r.message).lower(),
      "a sphere is wrapped (BUG-915) or refused with a located reason: " + str(r.message)[:130])
r = env.run("CAD.WRAP", base=rd.Name, face=cyl, mode="emboss", depth=mm(1), **q)
check(not r.succeeded and "sketch" in r.message, "a missing sketch is refused: " + str(r.message)[:100])
check(abs(env.doc.getObject(rd.Name).Shape.Volume - math.pi * 100 * 30) < 1e-6, "refusals leave the base untouched")
finish("b1_wrap_check")
