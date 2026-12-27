# SPDX-License-Identifier: LGPL-2.1-or-later
"""B1 CAD.DOME (headless): spherical, elliptical and continuous domes on planar faces, and a dent (reverse).

Run:  foamcadcmd Test/b1_dome_check.py
Tolerances: circular faces are analytic (volumes to 1e-6 relative, apex height to 1e-6 mm); a dome on another
outline is a loft through 24 scaled outlines ending at the apex vertex (volume to 1e-4 relative).
"""
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from b1_env import Env, V, check, close, finish, mm  # noqa: E402
import FoamApp  # noqa: E402


def top_face(obj, z):
    for i, f in enumerate(obj.Shape.Faces, 1):
        if type(f.Surface).__name__ == "Plane" and abs(f.CenterOfMass.z - z) < 1e-6 and f.normalAt(0, 0).z > 0.5:
            return f"{obj.Name}.Face{i}"


def make_rod(env, name="Rod", r=10, h=20):
    ref = env.run("CAD.PRIMITIVE.CREATE", kind="cylinder", name=name, radius=mm(r), height=mm(h)).created[0].identifier
    return env.doc.getObject(ref)


print("[1] spherical cap on a round boss")
env = Env("B1DomeSphere")
rod = make_rod(env)
v0 = rod.Shape.Volume
r = env.run("CAD.DOME", face=top_face(rod, 20), height=mm(5))
if check(r.succeeded, "height 5 succeeds: " + str(getattr(r, "message", ""))[:100]):
    out = env.last(r)
    cap = math.pi * 5 * (3 * 100 + 25) / 6
    check(out.Shape.isValid() and len(out.Shape.Solids) == 1, "one valid solid")
    check(close(out.Shape.Volume - v0, cap, 1e-6), f"added volume {out.Shape.Volume - v0:.6f} = cap {cap:.6f}")
    check(abs(out.Shape.optimalBoundingBox(False, False).ZMax - 25.0) < 1e-6, "apex at z = 25")
    check("Sphere" in {type(f.Surface).__name__ for f in out.Shape.Faces}, "the dome face is a sphere")
    pl = [a for a in r.artifacts if a.kind == "dome_report"][0].payload
    check(abs(pl["apex_height_mm"] - 5.0) < 1e-6 and pl["form"] == "spherical", f"report: {pl['form']}, apex {pl['apex_height_mm']}")
print("[2] elliptical dome")
env = Env("B1DomeEllipse")
rod = make_rod(env)
v0 = rod.Shape.Volume
r = env.run("CAD.DOME", face=top_face(rod, 20), height=mm(5), elliptical=True)
if check(r.succeeded, "elliptical succeeds"):
    out = env.last(r)
    check(close(out.Shape.Volume - v0, 2.0 / 3.0 * math.pi * 100 * 5, 1e-6), "added volume (2/3) pi a^2 h")
    check(abs(out.Shape.optimalBoundingBox(False, False).ZMax - 25.0) < 1e-6, "apex at z = 25")
r = env.run("CAD.DOME", face=top_face(rod, 20), height=mm(15), elliptical=True, name="Tall")
check(r.succeeded and close(env.last(r).Shape.Volume - v0, 2.0 / 3.0 * math.pi * 100 * 15, 1e-6),
      "an elliptical dome taller than its radius works")
print("[3] reverse cuts a dent")
env = Env("B1DomeDent")
rod = make_rod(env)
v0 = rod.Shape.Volume
r = env.run("CAD.DOME", face=top_face(rod, 20), height=mm(4), reverse=True)
if check(r.succeeded, "reverse succeeds"):
    out = env.last(r)
    cap = math.pi * 4 * (3 * 100 + 16) / 6
    check(close(v0 - out.Shape.Volume, cap, 1e-6), f"removed volume {v0 - out.Shape.Volume:.6f} = cap {cap:.6f}")
    check(abs(out.Shape.optimalBoundingBox(False, False).ZMax - 20.0) < 1e-6, "the top stays at z = 20")
print("[4] a square face: sections follow the outline")
env = Env("B1DomeSquare")
blk = env.doc.getObject(env.box("Blk", 20, 20, 10))
v0 = blk.Shape.Volume
face = top_face(blk, 10)
r = env.run("CAD.DOME", face=face, height=mm(6), continuous=True, name="DomeC")
if check(r.succeeded, "continuous succeeds: " + str(getattr(r, "message", ""))[:100]):
    out = env.last(r)
    check(out.Shape.isValid() and len(out.Shape.Solids) == 1, "one valid solid")
    check(close(out.Shape.Volume - v0, 2.0 / 3.0 * 400 * 6, 1e-4), f"added volume {out.Shape.Volume - v0:.4f} = (2/3) A h = 1600")
    check(abs(out.Shape.optimalBoundingBox(False, False).ZMax - 16.0) < 1e-4, "apex at z = 16")
r = env.run("CAD.DOME", face=face, height=mm(6), name="DomeS")
if check(r.succeeded, "default (spherical-profile) succeeds"):
    out = env.last(r)
    expect = 4.0 / 9.0 * 400 * 6  # BUG-5204: four straight edges take one smooth patch
    check(close(out.Shape.Volume - v0, expect, 1e-4), f"added volume {out.Shape.Volume - v0:.4f} = {expect:.4f}")
print("[5] refusals")
env = Env("B1DomeRefuse")
rod = make_rod(env)
side = next(f"Rod.Face{i}" for i, f in enumerate(rod.Shape.Faces, 1) if type(f.Surface).__name__ == "Cylinder")
r = env.run("CAD.DOME", face=side, height=mm(3), quiet=True)
check(not r.succeeded and "planar" in r.message and "Rod.Face" in r.message, "a curved face is refused, located: " + str(r.message)[:110])
r = env.run("CAD.DOME", face=top_face(rod, 20), height=mm(0), quiet=True)
check(not r.succeeded and "height" in r.message, "zero height is refused: " + str(r.message)[:90])
r = env.run("CAD.DOME", face="Rod", height=mm(3), quiet=True)
check(not r.succeeded and "face" in r.message.lower(), "a whole object instead of a face is refused: " + str(r.message)[:100])
r = env.run("CAD.DOME", face="Rod.Face99", height=mm(3), quiet=True)
check(not r.succeeded and "99" in r.message, "a missing face is refused: " + str(r.message)[:90])
r = env.run("CAD.DOME", face=top_face(rod, 20), height=mm(30), reverse=True, quiet=True)
check(not r.succeeded, "a dent deeper than the part is refused or fails cleanly: " + str(r.message)[:100])
print("[6] a face with a hole: the dome carries the hole through (BUG-913, was refused)")
env = Env("B1DomeHole")
blk = env.box("Plate", 40, 40, 10)
hole = env.run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Pin", radius=mm(3), height=mm(10),
               position=(mm(20), mm(20), mm(0))).created[0].identifier
cut = env.doc.getObject(env.run("CAD.BOOLEAN.CUT", base=blk, tool=hole, name="Holed").created[-1].identifier)
r = env.run("CAD.DOME", face=top_face(cut, 10), height=mm(3), name="HoleDome")
if check(r.succeeded, "a face with an inner loop domes: " + str(r.message)[:100]):
    out = env.doc.getObject("HoleDome").Shape
    plain = env.box("Plain", 40, 40, 10, at=(60, 0, 0))
    env.run("CAD.DOME", face=top_face(env.doc.getObject(plain), 10), height=mm(3), name="PlainDome")
    full = env.doc.getObject("PlainDome").Shape.Volume - 16000.0
    gain = out.Volume - cut.Shape.Volume
    # the dome over the 40 x 40 outline is ~3 mm high across the r=3 hole, so the hole column holds ~27 pi
    check(out.isValid() and len(out.Solids) == 1 and close(full - gain, 27 * math.pi, 0.03),
          f"one valid solid; the hole column removed from the dome {full - gain:.3f} ~ 27 pi = {27 * math.pi:.3f}")
    check(not out.isInside(V(20, 20, 12), 1e-6, True) and not out.isInside(V(20, 20, 5), 1e-6, True)
          and out.isInside(V(24, 20, 12), 1e-6, True), "the hole stays open through the plate and the dome")
finish("b1_dome_check")
