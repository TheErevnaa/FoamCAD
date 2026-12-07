# SPDX-License-Identifier: LGPL-2.1-or-later
"""B1 FT-5 CAD.BOUNDARY.BOSS (headless): a solid from sections (with guides checked) or from boundary loops.

Run:  foamcadcmd Test/b1_boundary_check.py
Tolerances: a ruled planar-section solid to 1e-6 relative volume; a loop-bounded box to 1e-9; guides are verified
to guide_tolerance (default 0.01 mm) and the largest deviation is reported; a loop filled with Surface::Filling is
bounded, not exact, so only its volume bracket and validity are asserted.
"""
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from b1_env import (Env, V, check, close, finish, line2, make_sketch, mm, rect2, xy_plane)  # noqa: E402
import FoamApp  # noqa: E402
import Part  # noqa: E402


def report(r):
    return [a for a in r.artifacts if a.kind == "boundary_report"][0].payload


def square(env, name, half, z):
    return make_sketch(env, name, xy_plane(z), rect2(-half, -half, half, half))


def loop_object(env, name, pts):
    obj = env.doc.addObject("Part::Feature", name)
    obj.Shape = Part.makePolygon([V(*p) for p in pts] + [V(*pts[0])])
    env.doc.recompute()
    return obj


print("[1] two sections: a frustum")
env = Env("B1BoundaryTwo")
a, b = square(env, "S0", 5, 0), square(env, "S1", 3, 10)
r = env.run("CAD.BOUNDARY.BOSS", sections=[a.Name, b.Name])
if check(r.succeeded, "two squares succeed: " + str(getattr(r, "message", ""))[:120]):
    out = env.last(r)
    expect = 10.0 / 3.0 * (100 + 36 + 60)
    check(out.Shape.isValid() and len(out.Shape.Solids) == 1, "one valid solid")
    check(close(out.Shape.Volume, expect, 1e-6), f"volume {out.Shape.Volume:.5f} = frustum {expect:.5f}")
    pl = report(r)
    check(pl["mode"] == "sections" and pl["sections"] == 2 and pl["result"] == "base", f"report: {pl['mode']}, {pl['sections']} sections")
print("[2] three sections: smooth through the middle one")
env = Env("B1BoundaryThree")
secs = [square(env, "S0", 5, 0), square(env, "S1", 3, 5), square(env, "S2", 5, 10)]
r = env.run("CAD.BOUNDARY.BOSS", sections=[s.Name for s in secs])
if check(r.succeeded, "three squares succeed: " + str(getattr(r, "message", ""))[:120]):
    out = env.last(r)
    check(out.Shape.isValid() and len(out.Shape.Solids) == 1, "one valid solid")
    check(abs(out.Shape.CenterOfMass.z - 5.0) < 1e-6, f"symmetric: centre of mass z = {out.Shape.CenterOfMass.z:.8f}")
    waist = out.Shape.slice(V(0, 0, 1), 5.0)
    check(len(waist) == 1 and abs(waist[0].BoundBox.XLength - 6.0) < 1e-6, "the waist section is 6 wide: it passes through the middle section")
r = env.run("CAD.BOUNDARY.BOSS", sections=[s.Name for s in secs], ruled=True, name="Ruled")
if check(r.succeeded, "ruled succeeds"):
    smooth = env.doc.getObject(env.run("CAD.BOUNDARY.BOSS", sections=[s.Name for s in secs], name="Smooth2").created[-1].identifier)
    check(close(env.last(r).Shape.Volume, 2 * 5.0 / 3.0 * (100 + 36 + 60), 1e-6), f"ruled: two frusta, volume {env.last(r).Shape.Volume:.5f} = 653.33333")
    check(smooth.Shape.Volume < env.last(r).Shape.Volume - 1.0, "the smooth loft pinches the waist more than straight segments (a parabola through three widths)")
print("[3] boss and cut against a target")
env = Env("B1BoundaryBoss")
blk = env.box("Block", 20, 20, 10, at=(-10, -10, 0))
a, b = square(env, "S0", 5, 10), square(env, "S1", 3, 20)
r = env.run("CAD.BOUNDARY.BOSS", sections=[a.Name, b.Name], result="boss", target=blk)
if check(r.succeeded, "boss succeeds: " + str(getattr(r, "message", ""))[:120]):
    out = env.last(r)
    check(len(out.Shape.Solids) == 1 and close(out.Shape.Volume, 4000 + 10.0 / 3.0 * (100 + 36 + 60), 1e-6), f"block + frustum: {out.Shape.Volume:.4f}")
c, d = square(env, "C0", 4, 10), square(env, "C1", 2, 4)
r = env.run("CAD.BOUNDARY.BOSS", sections=[c.Name, d.Name], result="cut", target=blk, name="Pocketed")
if check(r.succeeded, "cut succeeds: " + str(getattr(r, "message", ""))[:120]):
    check(close(env.last(r).Shape.Volume, 4000 - 6.0 / 3.0 * (64 + 16 + 32), 1e-6), f"block - pocket: {env.last(r).Shape.Volume:.4f}")
print("[4] guides are verified, with the deviation reported")
env = Env("B1BoundaryGuides")
a, b = square(env, "S0", 5, 0), square(env, "S1", 3, 10)
gobj = env.doc.addObject("Part::Feature", "GuideOK")
gobj.Shape = Part.makeLine(V(5, 5, 0), V(3, 3, 10))
bad = env.doc.addObject("Part::Feature", "GuideBad")
bad.Shape = Part.makeLine(V(0, 0, 0), V(0, 0, 10))
env.doc.recompute()
r = env.run("CAD.BOUNDARY.BOSS", sections=[a.Name, b.Name], guides=[gobj.Name])
if check(r.succeeded, "a guide along the corner edge is accepted: " + str(getattr(r, "message", ""))[:120]):
    pl = report(r)
    check(pl["guides"][0]["deviation_mm"] < 1e-6, f"guide deviation {pl['guides'][0]['deviation_mm']:.2e} mm")
r = env.run("CAD.BOUNDARY.BOSS", sections=[a.Name, b.Name], guides=[bad.Name], name="Bad", quiet=True)
check(not r.succeeded and "GuideBad" in r.message and "deviat" in r.message, "a guide through the middle is refused with its deviation: " + str(r.message)[:150])
r = env.run("CAD.BOUNDARY.BOSS", sections=[a.Name, b.Name], guides=[bad.Name], guide_tolerance=mm(10), name="Loose", quiet=True)
check(r.succeeded, "a looser guide_tolerance accepts it (the guide is only verified)")
print("[5] boundary loops close to a solid")
env = Env("B1BoundaryLoops")
P = [(0, 0, 0), (10, 0, 0), (10, 8, 0), (0, 8, 0), (0, 0, 6), (10, 0, 6), (10, 8, 6), (0, 8, 6)]
quads = [(0, 1, 2, 3), (4, 5, 6, 7), (0, 1, 5, 4), (2, 3, 7, 6), (1, 2, 6, 5), (0, 3, 7, 4)]
loops = [loop_object(env, f"L{i}", [P[k] for k in q]) for i, q in enumerate(quads)]
r = env.run("CAD.BOUNDARY.BOSS", mode="boundaries", boundaries=[o.Name for o in loops])
if check(r.succeeded, "six loops close a box: " + str(getattr(r, "message", ""))[:120]):
    out = env.last(r)
    check(out.Shape.isValid() and len(out.Shape.Solids) == 1 and close(out.Shape.Volume, 480.0, 1e-9), f"volume {out.Shape.Volume:.9f} = 480")
    check(report(r)["faces"] == 6 and report(r)["filled"] == 0, "six planar faces, none filled")
P2 = list(P)
P2[6] = (10, 8, 8)
twisted = [loop_object(env, f"T{i}", [P2[k] for k in q]) for i, q in enumerate(quads)]
r = env.run("CAD.BOUNDARY.BOSS", mode="boundaries", boundaries=[o.Name for o in twisted], name="Twisted")
if check(r.succeeded, "a twisted top is filled: " + str(getattr(r, "message", ""))[:140]):
    out = env.last(r)
    check(out.Shape.isValid() and len(out.Shape.Solids) == 1 and 515.0 < out.Shape.Volume < 525.0,
          f"filled solid is valid, volume {out.Shape.Volume:.3f} in (515, 525)")
    # BUG-916: a 3-4 edge loop is an exact Coons patch, only other loops are filled with Surface::Filling
    check(report(r).get("coons", 0) >= 1 and report(r)["filled"] == 0,
          f"{report(r).get('coons')} loop(s) made exact Coons patches, {report(r)['filled']} filled")
# BUG-916: a non-planar loop of 5 edges is filled (bounded, not exact) and the result says so
M = (5, 0, 6)
five = [loop_object(env, "F0", [P[k] for k in quads[0]]),
        loop_object(env, "F1", [P2[4], M, P2[5], P2[6], P2[7]]),
        loop_object(env, "F2", [P2[0], P2[1], P2[5], M, P2[4]])] + \
       [loop_object(env, f"F{i}", [P2[k] for k in q]) for i, q in enumerate(quads[3:], start=3)]
r = env.run("CAD.BOUNDARY.BOSS", mode="boundaries", boundaries=[o.Name for o in five], name="FiveEdgeTop")
if check(r.succeeded, "a twisted 5-edge top closes: " + str(getattr(r, "message", ""))[:140]):
    check(report(r)["filled"] == 1, f"the 5-edge loop is filled: {report(r)}")
    check(any("not exactly" in w for w in r.warnings), f"the result warns that the filled face is not exact: {r.warnings}")
print("[6] refusals")
env = Env("B1BoundaryRefuse")
a, b = square(env, "S0", 5, 0), square(env, "S1", 3, 10)
openl = make_sketch(env, "Open", xy_plane(10), [line2((0, 0), (5, 0)), line2((5, 0), (5, 5))])
two = make_sketch(env, "Two", xy_plane(10), rect2(-4, -4, 4, 4) + rect2(-1, -1, 1, 1))
q = dict(quiet=True)
r = env.run("CAD.BOUNDARY.BOSS", sections=[a.Name], **q)
check(not r.succeeded and "two" in r.message.lower(), "one section is refused: " + str(r.message)[:100])
r = env.run("CAD.BOUNDARY.BOSS", sections=[a.Name, openl.Name], **q)
check(not r.succeeded and "closed" in r.message and "Open" in r.message, "an open section is refused, named: " + str(r.message)[:120])
r = env.run("CAD.BOUNDARY.BOSS", sections=[a.Name, two.Name], **q)
check(not r.succeeded and "Two" in r.message and "loop" in r.message, "a section with two loops is refused, named: " + str(r.message)[:120])
r = env.run("CAD.BOUNDARY.BOSS", sections=[a.Name, b.Name], result="boss", **q)
check(not r.succeeded and "target" in r.message, "boss needs a target: " + str(r.message)[:100])
r = env.run("CAD.BOUNDARY.BOSS", sections=[a.Name, b.Name], result="melt", **q)
check(not r.succeeded and "result" in r.message, "a bad result is refused: " + str(r.message)[:100])
r = env.run("CAD.BOUNDARY.BOSS", mode="boundaries", boundaries=["S0", "S1"], **q)
check(not r.succeeded and ("closed" in r.message or "free" in r.message), "loops that do not enclose a volume are refused: " + str(r.message)[:140])
r = env.run("CAD.BOUNDARY.BOSS", mode="blend", **q)
check(not r.succeeded and "mode" in r.message, "a bad mode is refused: " + str(r.message)[:100])
finish("b1_boundary_check")
