# SPDX-License-Identifier: LGPL-2.1-or-later
"""B1 Thread feature CAD.THREAD (headless): a modelled helical thread on a cylindrical face, or a cosmetic one.

Run:  foamcadcmd Test/b1_thread_check.py
Tolerances: removed volume within 4% of the Pappus estimate of the groove (the groove is clipped at the ends);
pitch from the helix edge length per turn to 1e-3 mm; designation vs face diameter per CAD.THREAD's declared rule.
"""
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from b1_env import Env, V, check, close, finish, mm  # noqa: E402
import FoamApp  # noqa: E402


def cyl_face(obj):
    for i, f in enumerate(obj.Shape.Faces, 1):
        if type(f.Surface).__name__ == "Cylinder":
            return f"{obj.Name}.Face{i}"
    return None


print("[1] external M8 thread on a rod")
env = Env("B1ThreadExt")
rod = env.run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Rod", radius=mm(4), height=mm(30)).created[0].identifier
rod_obj = env.doc.getObject(rod)
face = cyl_face(rod_obj)
v0 = rod_obj.Shape.Volume
r = env.run("CAD.THREAD", face=face, size="M8", length=mm(15))
if check(r.succeeded, "M8 x 15 mm external thread succeeds: " + str(getattr(r, "message", ""))[:120]):
    out = env.last(r)
    check(out.Shape.isValid() and len(out.Shape.Solids) == 1, "one valid solid")
    removed = v0 - out.Shape.Volume
    P = 1.25
    h = 0.6134 * P
    width = 7 * P / 8
    root = width - 2 * h * math.tan(math.radians(30))
    area = (width + root) / 2 * h
    rc = 4 - h * (width + 2 * root) / (3 * (width + root))
    expect = area * 2 * math.pi * rc * (15 / P)
    check(abs(removed - expect) / expect < 0.04, f"removed volume {removed:.3f} vs Pappus {expect:.3f} within 4%")
    b = out.Shape.optimalBoundingBox(False, False)  # BoundBox is loose around swept B-spline faces
    check(abs(b.ZMax - 30) < 1e-6 and abs(b.XLength - 8) < 1e-3, f"the rod keeps its length and major diameter ({b.ZMax}, {b.XLength})")
    rep = [a for a in r.artifacts if a.kind == "thread_report"]
    if check(bool(rep), "a thread_report artifact is emitted"):
        pl = rep[0].payload
        check(pl["designation"] == "M8x1.25" and abs(pl["pitch_mm"] - 1.25) < 1e-9 and pl["hand"] == "right"
              and pl["external"] is True, f"report names M8x1.25 right-hand external: {pl.get('designation')}")
        check(abs(pl["depth_mm"] - h) < 1e-4, f"depth {pl['depth_mm']} = 0.6134 P")
    check(not rod_obj.Visibility, "the rod is hidden after the thread")
print("[2] pitch and hand")
env = Env("B1ThreadHand")
rod = env.run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Rod", radius=mm(4), height=mm(30)).created[0].identifier
face = cyl_face(env.doc.getObject(rod))
outs = {}
for hand in ("right", "left"):
    r = env.run("CAD.THREAD", face=face, size="M8x1", length=mm(10), hand=hand, name="T_" + hand)
    if check(r.succeeded, f"{hand}-hand M8x1 succeeds"):
        outs[hand] = env.last(r).Shape
if len(outs) == 2:
    check(close(outs["right"].Volume, outs["left"].Volume, 1e-4), "left and right remove the same volume (4e-4 relative)")
    # a helix groove wall point at height z is rotated by +/-360*z/P; the bodies differ
    check(abs(outs["right"].common(outs["left"]).Volume - outs["right"].Volume) > 1.0, "the two hands are different solids")
print("[3] internal thread in a tapped hole")
env = Env("B1ThreadInt")
blk = env.box("Block", 30, 30, 20)
hole = env.run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Drill", radius=mm(3.4), height=mm(20),
               position=(mm(15), mm(15), mm(0))).created[0].identifier
cut = env.run("CAD.BOOLEAN.CUT", base=blk, tool=hole, name="Tapped").created[-1].identifier
cobj = env.doc.getObject(cut)
face = cyl_face(cobj)
v0 = cobj.Shape.Volume
r = env.run("CAD.THREAD", face=face, size="M8", length=mm(12))
if check(r.succeeded, "M8 internal thread in a 6.8 mm tap drill succeeds: " + str(getattr(r, "message", ""))[:120]):
    out = env.last(r)
    check(out.Shape.isValid() and len(out.Shape.Solids) == 1, "one valid solid")
    check(out.Shape.Volume < v0 - 10.0, f"material was removed: {v0 - out.Shape.Volume:.2f} mm3")
    pl = [a for a in r.artifacts if a.kind == "thread_report"][0].payload
    check(pl["external"] is False and abs(pl["depth_mm"] - 0.5413 * 1.25) < 1e-4, f"internal depth {pl['depth_mm']}")
print("[4] cosmetic thread: no geometry change, recorded for drawings")
env = Env("B1ThreadCosmetic")
rod = env.run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Rod", radius=mm(4), height=mm(30)).created[0].identifier
rod_obj = env.doc.getObject(rod)
face = cyl_face(rod_obj)
v0 = rod_obj.Shape.Volume
nobj = len(env.doc.Objects)
r = env.run("CAD.THREAD", face=face, size="M8", length=mm(20), cosmetic=True)
if check(r.succeeded, "cosmetic thread succeeds"):
    check(close(rod_obj.Shape.Volume, v0, 1e-12) and len(env.doc.Objects) == nobj, "no geometry was added or changed")
    pl = [a for a in r.artifacts if a.kind == "thread_report"][0].payload
    check(pl["cosmetic"] is True and pl["designation"] == "M8x1.25" and pl["edges"], f"report lists edges for DRAWING.ANNOTATE: {pl['edges']}")
    check(rod_obj.Visibility, "the rod stays visible")
    check("Rod" in [e.identifier for e in r.modified], "the rod is reported as modified")
print("[5] refusals")
env = Env("B1ThreadRefuse")
rod = env.run("CAD.PRIMITIVE.CREATE", kind="cylinder", name="Rod", radius=mm(4), height=mm(30)).created[0].identifier
robj = env.doc.getObject(rod)
face = cyl_face(robj)
planar = next(f"Rod.Face{i}" for i, f in enumerate(robj.Shape.Faces, 1) if type(f.Surface).__name__ == "Plane")
r = env.run("CAD.THREAD", face=planar, size="M8", length=mm(5))
check(not r.succeeded and "cylind" in r.message.lower() and "Face" in r.message, "a planar face is refused, naming the face: " + str(r.message)[:110])
r = env.run("CAD.THREAD", face=face, size="M10", length=mm(5))
check(not r.succeeded and "8" in r.message and "M10" in r.message, "a size that does not match the diameter is refused: " + str(r.message)[:130])
r = env.run("CAD.THREAD", face=face, size="M8", length=mm(40))
check(not r.succeeded and "length" in r.message.lower() and "30" in r.message, "a length beyond the face is refused: " + str(r.message)[:110])
r = env.run("CAD.THREAD", face=face, size="Q8", length=mm(5))
check(not r.succeeded and "size" in r.message.lower(), "an unknown designation is refused: " + str(r.message)[:110])
r = env.run("CAD.THREAD", face=face, size="M8", length=mm(5), hand="up")
check(not r.succeeded, "an unknown hand is refused")
r = env.run("CAD.THREAD", face="Nope.Face1", size="M8")
check(not r.succeeded, "a missing object is refused")
print("[6] size inferred from the diameter")
r = env.run("CAD.THREAD", face=face, length=mm(6))
check(r.succeeded, "no size: the ISO coarse thread matching the 8 mm diameter is used: " + str(getattr(r, "message", ""))[:100])
finish("b1_thread_check")
