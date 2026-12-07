# SPDX-License-Identifier: LGPL-2.1-or-later
"""A7 FT-6 CAD.HOLE: multi-point, slot, pipe tap, up-to surface/vertex/offset, stepped series (headless).

Run:  foamcadcmd Test/a7_hole_check.py
"""
import math
import sys

import FoamApp
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from a7_env import Env, V, check, close, deg, finish, mm, vec  # noqa: E402

PI = math.pi


def removed(env, base, result):
    cut = env.last(result)
    return env.doc.getObject(base).Shape.Volume - cut.Shape.Volume


def fresh(name):
    env = Env(name)
    env.box("Block", 60, 40, 20)
    return env, env.top("Block")


print("[1] multi-point placement")
env, top = fresh("A7HoleMulti")
r = env.run("CAD.HOLE", base="Block", face=top, diameter=mm(6), positions=[vec(15, 10, 20), vec(45, 10, 20), vec(30, 30, 20)])
check(r.succeeded, "three positions in one CAD.HOLE succeed")
if r.succeeded:
    check(close(removed(env, "Block", r), 3 * PI * 9 * 20, 1e-4), "three through holes remove 3 x pi r^2 h")
    tool = [o for o in env.doc.Objects if o.Name.startswith("HoleTool")][0]
    check(len(tool.Shape.Solids) == 3, "the tool is three bores")
    tool.ExtraPoints = [V(45, 10, 0)]  # live: drop one position, the cut follows
    env.doc.recompute()
    cut = env.last(r)
    check(close(env.doc.Block.Shape.Volume - cut.Shape.Volume, 2 * PI * 9 * 20, 1e-4), "editing the point list is live")
r = env.run("CAD.HOLE", base="Block", face=env.top("Block"), diameter=mm(6), positions=[vec(15, 10, 20), vec(500, 10, 20)], quiet=True)
check(not r.succeeded and "face" in r.message.lower(), "a position off the face is refused: " + r.message[:90])

print("[2] slot hole")
env, top = fresh("A7HoleSlot")
r = env.run("CAD.HOLE", base="Block", face=top, hole_type="slot", diameter=mm(6), slot_length=mm(20), slot_angle=deg(0),
            end_condition="blind", depth=mm(10), position=vec(30, 20, 20))
check(r.succeeded, "a blind slot succeeds")
if r.succeeded:
    check(close(removed(env, "Block", r), (PI * 9 + 20 * 6) * 10, 1e-3), "slot volume = (pi r^2 + L*2r) * depth")
    shape = env.last(r).Shape
    check(not shape.isInside(V(39.5, 20, 15), 1e-6, True) and shape.isInside(V(30, 26, 15), 1e-6, True),
          "slot ends are open along X at angle 0")
env, top = fresh("A7HoleSlot90")
r = env.run("CAD.HOLE", base="Block", face=top, hole_type="slot", diameter=mm(6), slot_length=mm(20), slot_angle=deg(90),
            end_condition="blind", depth=mm(10), position=vec(30, 20, 20))
if r.succeeded:
    shape = env.last(r).Shape
    check(not shape.isInside(V(30, 28, 15), 1e-6, True) and shape.isInside(V(38, 20, 15), 1e-6, True),
          "slot_angle 90 turns the slot along Y")
r = env.run("CAD.HOLE", base="Block", face=top, hole_type="slot", diameter=mm(6), end_condition="blind", depth=mm(5), quiet=True)
check(not r.succeeded and "slot_length" in r.message, "a slot without slot_length is refused: " + r.message[:90])

print("[3] pipe tap")
env, top = fresh("A7HolePipe")
r = env.run("CAD.HOLE", base="Block", face=top, hole_type="pipe_tap", thread="G1/4", end_condition="blind", depth=mm(12),
            position=vec(30, 20, 20))
check(r.succeeded, "G1/4 pipe tap succeeds (diameter from the thread table)")
if r.succeeded:
    check(close(removed(env, "Block", r), PI * 5.9 ** 2 * 12, 1e-3), "G1/4 cuts its 11.8 mm tap drill")
env, top = fresh("A7HoleNpt")
r = env.run("CAD.HOLE", base="Block", face=top, hole_type="pipe_tap", thread="NPT1/4", end_condition="blind", depth=mm(12),
            position=vec(30, 20, 20))
if check(r.succeeded, "NPT1/4 succeeds"):
    r1 = 11.11 / 2
    r2 = r1 - 12 * (1 / 16) / 2
    check(close(removed(env, "Block", r), PI * 12 / 3 * (r1 * r1 + r1 * r2 + r2 * r2), 2e-3), "NPT is tapered 1:16 on diameter")
r = env.run("CAD.HOLE", base="Block", face=top, hole_type="pipe_tap", thread="G9/9", diameter=mm(5), end_condition="blind", depth=mm(5), quiet=True)
check(not r.succeeded and "pipe thread" in r.message, "an unknown pipe thread is refused: " + r.message[:90])
r = env.run("CAD.HOLE", base="Block", face=top, hole_type="pipe_tap", thread="NPT1/4", quiet=True)
check(not r.succeeded and "depth" in r.message, "a tapered thread through-all is refused: " + r.message[:90])

print("[4] up to surface / vertex / offset")
env, top = fresh("A7HoleUpTo")
env.box("Stop", 10, 10, 5, at=(100, 0, 6))  # beside the block; top face at z=11
stop_top = env.top("Stop")
r = env.run("CAD.HOLE", base="Block", face=top, diameter=mm(6), end_condition="up_to_surface", up_to="Stop." + stop_top,
            position=vec(30, 20, 20))
if check(r.succeeded, "up_to_surface succeeds"):
    check(close(removed(env, "Block", r), PI * 9 * 9, 1e-3), "ends on the plane of the picked face (9 mm deep)")
    env.doc.Stop.Placement = FoamApp.Placement(V(100, 0, 3), FoamApp.Rotation())  # top face now at z=8
    env.doc.recompute()
    cut = env.last(r)
    check(close(env.doc.Block.Shape.Volume - cut.Shape.Volume, PI * 9 * 12, 1e-3), "moving the limit face moves the hole end (live)")
env, top = fresh("A7HoleVertex")
env.box("Stop", 10, 10, 5, at=(100, 0, 6))
r = env.run("CAD.HOLE", base="Block", face=top, diameter=mm(6), end_condition="up_to_vertex", up_to="Stop.Vertex%d" % next(
    i for i, v in enumerate(env.doc.Stop.Shape.Vertexes, 1) if abs(v.Point.z - 11) < 1e-6), position=vec(30, 20, 20))
if check(r.succeeded, "up_to_vertex succeeds"):
    check(close(removed(env, "Block", r), PI * 9 * 9, 1e-3), "ends at the vertex height (9 mm deep)")
env, top = fresh("A7HoleOffset")
env.box("Stop", 10, 10, 5, at=(100, 0, 6))
r = env.run("CAD.HOLE", base="Block", face=top, diameter=mm(6), end_condition="offset", up_to="Stop." + env.top("Stop"),
            end_offset=mm(2), position=vec(30, 20, 20))
if check(r.succeeded, "offset succeeds"):
    check(close(removed(env, "Block", r), PI * 9 * 11, 1e-3), "ends 2 mm past the picked face (11 mm deep)")
r = env.run("CAD.HOLE", base="Block", face=top, diameter=mm(6), end_condition="up_to_surface", quiet=True)
check(not r.succeeded and "up_to" in r.message, "up_to_surface without up_to is refused: " + r.message[:90])
r = env.run("CAD.HOLE", base="Block", face=top, diameter=mm(6), end_condition="up_to_vertex", up_to="Stop." + env.top("Stop"), quiet=True)
check(not r.succeeded and "vertex" in r.message, "up_to_vertex given a face is refused: " + r.message[:90])
r = env.run("CAD.HOLE", base="Block", face=top, diameter=mm(6), end_condition="blind", depth=mm(3), up_to="Stop.Face1", quiet=True)
check(not r.succeeded and "up_to" in r.message, "up_to with a blind hole is refused: " + r.message[:90])

print("[5] stepped series")
env, top = fresh("A7HoleSeries")
r = env.run("CAD.HOLE", base="Block", face=top, series=[{"diameter": mm(10), "depth": mm(5)}, {"diameter": mm(6)}],
            position=vec(30, 20, 20))
if check(r.succeeded, "a two-stage series succeeds"):
    check(close(removed(env, "Block", r), PI * 25 * 5 + PI * 9 * 15, 1e-3), "10 mm x 5 deep then 6 mm through")
r = env.run("CAD.HOLE", base="Block", face=top, series=[{"diameter": mm(10)}, {"diameter": mm(6)}], quiet=True)
check(not r.succeeded and "last stage" in r.message, "a non-final stage without depth is refused: " + r.message[:90])

print("[6] the PartDesign Hole must not silently drop extra centres (GUI default body=True)")
env, top = fresh("A7HoleBodyMulti")
r = env.run("CAD.HOLE", base="Block", face=top, diameter=mm(6), body=True,
            positions=[vec(10, 10, 20), vec(30, 30, 20)], quiet=True)
check(not r.succeeded and "several centres" in r.message, "body=True with several centres is refused: " + r.message[:90])

print("[7] BUG-2836: a simple PartDesign Hole carries the state it reloads with (GUI commit = transferred copy)")
env, top = fresh("A7HoleFitState")
r = env.run("CAD.HOLE", base="Block", face=top, diameter=mm(6), body=True, position=vec(30, 20, 20))
if check(r.succeeded, "a simple body=True hole succeeds"):
    import os
    import tempfile
    hole = next(o for o in env.doc.Objects if o.TypeId == "PartDesign::Hole")
    name, live = hole.Name, (hole.ThreadType, hole.ThreadFit)
    path = os.path.join(tempfile.mkdtemp(prefix="a7hole_"), "fit.FCStd")
    env.doc.saveAs(path)
    FoamApp.closeDocument(env.doc.Name)
    reopened = FoamApp.openDocument(path)
    again = reopened.getObject(name)
    check(live == (again.ThreadType, again.ThreadFit),
          "ThreadType/ThreadFit %s equal the reloaded %s" % (live, (again.ThreadType, again.ThreadFit)))
    FoamApp.closeDocument(reopened.Name)

finish("A7 HOLE CHECK")
