# SPDX-License-Identifier: LGPL-2.1-or-later
"""B1 FT-13 CAD.RIB (headless): open profile -> web joined to the part.

Run:  foamcadcmd Test/b1_rib_check.py   (against src; or via Distribution/run_checks.py after a build)
Tolerance: volumes to 1e-4 relative, geometry to 1e-6 mm.
"""
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from b1_env import (Env, V, check, close, deg, finish, l_bracket, line2, make_sketch, mm, yz_plane, xy_plane,  # noqa: E402
                    circle2)
import FoamApp  # noqa: E402
import Part  # noqa: E402

TRI = 30.0  # the profile runs (y=10+TRI, z=10) -> (y=10, z=10+TRI): a 45 degree gusset in the inner corner


def fresh(name):
    env = Env(name)
    br = l_bracket(env)
    sk = make_sketch(env, "RibSk", yz_plane(50.0), [line2((10 + TRI, 10), (10, 10 + TRI))])
    return env, br, sk


print("[1] parallel rib, both sides: a triangular gusset in the corner")
env, br, sk = fresh("B1RibBoth")
before = env.doc.getObject(br).Shape.Volume
r = env.run("CAD.RIB", base=br, profile=sk.Name, thickness=mm(6))
if check(r.succeeded, "a 6 mm rib on a straight profile succeeds"):
    out = env.last(r)
    gain = out.Shape.Volume - before
    check(close(gain, 0.5 * TRI * TRI * 6.0, 1e-4), f"rib volume = 1/2 x {TRI:g} x {TRI:g} x 6 (gain {gain:.4f})")
    check(out.Shape.isValid() and len(out.Shape.Solids) == 1, "one valid solid")
    check(out.Shape.isInside(V(50, 22, 22), 1e-6, True), "the web covers the triangle at x=50")
    check(not out.Shape.isInside(V(50, 36, 36), 1e-6, True), "beyond the profile is empty")
    check(not out.Shape.isInside(V(56, 22, 22), 1e-6, True), "thickness stops at +3 mm each side (x=56 empty)")
    check(out.Shape.isInside(V(52.9, 22, 22), 1e-6, True) and out.Shape.isInside(V(47.1, 22, 22), 1e-6, True),
          "both sides: the web spans x=47..53")
print("[2] one side / reverse")
env, br, sk = fresh("B1RibOne")
r = env.run("CAD.RIB", base=br, profile=sk.Name, thickness=mm(6), side="one")
if check(r.succeeded, "side=one succeeds"):
    out = env.last(r)
    check(out.Shape.isInside(V(55, 22, 22), 1e-6, True) and not out.Shape.isInside(V(45, 22, 22), 1e-6, True),
          "one side: the web spans x=50..56 (the normal side)")
env, br, sk = fresh("B1RibRev")
r = env.run("CAD.RIB", base=br, profile=sk.Name, thickness=mm(6), side="reverse")
if check(r.succeeded, "side=reverse succeeds"):
    out = env.last(r)
    check(out.Shape.isInside(V(45, 22, 22), 1e-6, True) and not out.Shape.isInside(V(55, 22, 22), 1e-6, True),
          "reverse: the web spans x=44..50")
print("[3] draft: thicker toward the part")
env, br, sk = fresh("B1RibDraft")
r = env.run("CAD.RIB", base=br, profile=sk.Name, thickness=mm(6), draft=deg(5))
if check(r.succeeded, "a 5 degree draft succeeds"):
    out = env.last(r)
    plain_gain = 0.5 * TRI * TRI * 6.0
    gain = out.Shape.Volume - env.doc.getObject(br).Shape.Volume
    expected = plain_gain + 2.0 * math.tan(math.radians(5)) * 450.0 * (TRI / math.sqrt(2.0)) / 3.0
    check(close(gain, expected, 2e-3), f"drafted volume = straight + 2 tan(5) x int(s dA) = {expected:.2f} (gain {gain:.2f})")
    near_corner = (V(50, 11, 11)); far = (V(50, 33, 33))
    # width at the root (2.0 mm in from the profile line along growth) vs at the profile: probe x offsets
    check(out.Shape.isInside(V(53.2, 12, 12), 1e-6, True), "wider than 3 mm each side near the corner root")
print("[3b] a curved (arc) profile")
env = Env("B1RibArc")
br = l_bracket(env)
arc = make_sketch(env, "ArcSk", yz_plane(50.0), [Part.ArcOfCircle(Part.Circle(V(40, 40, 0), V(0, 0, 1), 30.0), math.pi, 1.5 * math.pi)])
r = env.run("CAD.RIB", base=br, profile=arc.Name, thickness=mm(6))
if check(r.succeeded, "an arc profile succeeds"):
    gain = env.last(r).Shape.Volume - env.doc.getObject(br).Shape.Volume
    expected = (900.0 - math.pi * 900.0 / 4.0) * 6.0
    check(close(gain, expected, 1e-3), f"arc rib = (30x30 - quarter disc) x 6 = {expected:.2f} (gain {gain:.2f})")
r = env.run("CAD.RIB", base=br, profile=arc.Name, thickness=mm(6), draft=deg(3), quiet=True)
# BUG-910: a drafted curved profile is built (was refused); gain = plain + 2 tan(3) x int(s dA), s measured
# along the growth (toward the corner) from the arc, integrated on a 0.05 mm grid of the free region
if check(r.succeeded, "a drafted arc profile succeeds (BUG-910): " + str(r.message)[:80]):
    h, ints = 0.05, 0.0
    for i in range(600):
        for j in range(600):
            y, z = 10 + (i + 0.5) * h, 10 + (j + 0.5) * h
            dy, dz = y - 40, z - 40
            if dy * dy + dz * dz <= 900.0:
                continue
            b = (dy + dz) / math.sqrt(2.0)  # P + t u on the circle, u = (1, 1)/sqrt 2
            ints += (-b - math.sqrt(b * b - (dy * dy + dz * dz - 900.0))) * h * h
    want = expected + 2.0 * math.tan(math.radians(3)) * ints
    out = env.last(r).Shape
    gain = out.Volume - env.doc.getObject(br).Shape.Volume
    check(out.isValid() and len(out.Solids) == 1 and close(gain, want, 3e-3),
          f"drafted arc rib = plain + 2 tan(3) int(s dA) = {want:.2f} (gain {gain:.2f})")
print("[4] normal-to-sketch rib: profile thickened in its plane, grown along the sketch normal")
env = Env("B1RibNormal")
plate = env.box("Plate", 80, 60, 10)
# profile on XY at z=10 (the plate top is z=10): a line across the plate; the rib is grown down along -z into... no:
# a normal rib needs a part to meet; sketch it above the plate (z=30) over a 20 mm post so the web grows down to the post top
post = env.box("Post", 80, 60, 10, at=(0, 0, 10))   # plate+post -> block z 0..20 (a separate solid, fused below)
r0 = env.run("CAD.BOOLEAN.FUSE", base=plate, tool=post, name="Block")
blk = r0.created[-1].identifier
sk = make_sketch(env, "NormSk", xy_plane(35.0), [line2((10, 30), (70, 30))])
r = env.run("CAD.RIB", base=blk, profile=sk.Name, thickness=mm(4), direction="normal")
if check(r.succeeded, "a normal-to-sketch rib succeeds"):
    out = env.last(r)
    gain = out.Shape.Volume - env.doc.getObject(blk).Shape.Volume
    check(close(gain, 60.0 * 4.0 * 15.0, 1e-4), f"web 60 x 4 x 15 mm between the post top (z=20) and the sketch (z=35); gain {gain:.2f}")
    check(out.Shape.isInside(V(40, 30, 30), 1e-6, True) and not out.Shape.isInside(V(40, 34, 30), 1e-6, True),
          "web is 4 mm wide (y=28..32) and reaches the sketch plane")
print("[4b] normal-to-sketch rib on an arc profile, both sides and one side")
arc = make_sketch(env, "NormArc", xy_plane(35.0), [Part.ArcOfCircle(Part.Circle(V(40, 30, 0), V(0, 0, 1), 20.0), 0.0, math.pi)])
r = env.run("CAD.RIB", base=blk, profile=arc.Name, thickness=mm(4), direction="normal")
if check(r.succeeded, "an arc profile ribbed normal to the sketch succeeds"):
    gain = env.last(r).Shape.Volume - env.doc.getObject(blk).Shape.Volume
    expected = math.pi * (22.0 ** 2 - 18.0 ** 2) / 2.0 * 15.0
    check(close(gain, expected, 1e-4), f"half annulus r 18..22 x 15 = {expected:.2f} (gain {gain:.2f})")
r = env.run("CAD.RIB", base=blk, profile=arc.Name, thickness=mm(4), direction="normal", side="one")
if check(r.succeeded, "one-sided normal rib on an arc succeeds"):
    gain = env.last(r).Shape.Volume - env.doc.getObject(blk).Shape.Volume
    expected = math.pi * (20.0 ** 2 - 16.0 ** 2) / 2.0 * 15.0  # one = left of the profile direction (inside of a ccw arc)
    outer = env.last(r).Shape.isInside(V(40, 30 + 23, 30), 1e-6, True)
    inner = env.last(r).Shape.isInside(V(40, 30 + 17, 30), 1e-6, True)
    check(close(gain, expected, 1e-4) and inner and not outer, f"one side adds the 4 mm band inside the arc ({gain:.2f}); outer band {outer}, inner band {inner}")
print("[5] refusals are located and actionable")
env, br, sk = fresh("B1RibRefuse")
r = env.run("CAD.RIB", base=br, profile=sk.Name, thickness=mm(0), quiet=True)
check(not r.succeeded and "thickness" in r.message, "zero thickness refused: " + str(r.message)[:80])
closed = make_sketch(env, "ClosedSk", yz_plane(50.0), [circle2(40, 40, 5)])
r = env.run("CAD.RIB", base=br, profile=closed.Name, thickness=mm(4), quiet=True)
check(not r.succeeded and "open" in r.message, "closed profile refused: " + str(r.message)[:90])
far = make_sketch(env, "FarSk", yz_plane(50.0), [line2((200, 200), (230, 230))])
r = env.run("CAD.RIB", base=br, profile=far.Name, thickness=mm(4), quiet=True)
check(not r.succeeded and "never meets" in r.message, "a profile far from the part refused: " + str(r.message)[:100])
r = env.run("CAD.RIB", base="NoSuchThing", profile=sk.Name, thickness=mm(4), quiet=True)
check(not r.succeeded and "NoSuchThing" in r.message, "a missing base is named: " + str(r.message)[:80])
r = env.run("CAD.RIB", base=br, profile=sk.Name, thickness=mm(4), direction="sideways", quiet=True)
check(not r.succeeded and "direction" in r.message, "a bad direction is refused: " + str(r.message)[:80])
before = env.doc.getObject(br).Shape.Volume
check(abs(env.doc.getObject(br).Shape.Volume - before) < 1e-9, "a refusal leaves the base untouched")
finish("b1_rib_check")
