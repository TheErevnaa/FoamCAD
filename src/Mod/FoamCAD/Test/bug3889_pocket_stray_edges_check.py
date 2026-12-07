# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-3889 native check (FoamCADCmd): a Body Pocket (or Pad) of a sketch whose closed loops sit beside open edges
cuts the closed loops instead of failing with "Wire is not closed".

The M11 sketch SkHoles has four hole circles plus four flange edges projected as defining external geometry; those
edges are part of the sketch shape, as open wires, so PartDesign refused the whole profile.  Cases: defining external
edges, a stray open line drawn in the sketch, and a sketch of closed loops only (unchanged).
Run:  FoamCADCmd Test/bug3889_pocket_stray_edges_check.py
"""
import math

import FoamApp
from _bugfix_env import Env, check, finish, mm  # noqa: E402,I001

R = 4.5
CENTRES = ((-45, -25), (45, 25), (-45, 25), (45, -25))
HOLE = math.pi * R * R


def block(env, name):
    """A 120 x 80 x 10 Body block on XY, z 0..10."""
    import Part
    V = FoamApp.Vector
    sk = env.doc.addObject("Sketcher::SketchObject", f"{name}Sk")
    pts = [V(-60, -40, 0), V(60, -40, 0), V(60, 40, 0), V(-60, 40, 0)]
    for i in range(4):
        sk.addGeometry(Part.LineSegment(pts[i], pts[(i + 1) % 4]), False)
    env.doc.recompute()
    r = env.run("CAD.PAD", profile=sk.Name, length=mm(10), body=True, name=f"{name}Pad")
    check(r.succeeded, f"{name}: block pad: {r.message}")
    return env.obj(f"{name}Pad").getParentGeoFeatureGroup()


def holes(env, name, stray=None, body=None):
    """Four circles on z=10, outside any Body; `stray` adds open edges: "line" (a drawn line) or "external"
    (defining external geometry of the block's top edges, as M11's SkHoles)."""
    import Part
    V = FoamApp.Vector
    sk = env.doc.addObject("Sketcher::SketchObject", name)
    sk.Placement = FoamApp.Placement(V(0, 0, 10), FoamApp.Rotation())
    for x, y in CENTRES:
        sk.addGeometry(Part.Circle(V(x, y, 0), V(0, 0, 1), R), False)
    if stray == "line":
        sk.addGeometry(Part.LineSegment(V(-60, 0, 0), V(-20, 0, 0)), False)
    env.doc.recompute()
    if stray == "external":
        tip = body.Tip
        # three of the four top edges (x=-60, y=-40, x=60): an open chain, as M11's four flange edges with gaps
        top = [i + 1 for i, e in enumerate(tip.Shape.Edges)
               if abs(e.BoundBox.ZMin - 10) < 1e-6 and abs(e.BoundBox.ZMax - 10) < 1e-6
               and not (abs(e.BoundBox.YMin - 40) < 1e-6 and abs(e.BoundBox.YMax - 40) < 1e-6)]
        for index in top:
            sk.addExternal(tip.Name, f"Edge{index}", True)  # defining: the edge enters the sketch shape
        env.doc.recompute()
    opened = [w for w in sk.Shape.Wires if not w.isClosed()]
    print(f"    {name}: {len(sk.Shape.Wires)} wires, {len(opened)} open", flush=True)
    return sk, len(opened)


def run_case(env, label, stray, command="CAD.POCKET"):
    body = block(env, label)
    sk, opened = holes(env, f"{label}Holes", stray, body)
    if stray:
        check(opened > 0, f"{label}: the fixture sketch has open edges beside its circles")
    before = body.Shape.Volume
    params = dict(profile=sk.Name, base=body.Name, depth=mm(5), name=f"{label}Cut") if command == "CAD.POCKET" \
        else dict(profile=sk.Name, base=body.Name, length=mm(5), name=f"{label}Cut")
    r = env.run(command, **params)
    check(r.succeeded, f"{label}: {command} of the circles succeeds ({r.message})")
    if not r.succeeded:
        return
    change = body.Shape.Volume - before
    want = (-1 if command == "CAD.POCKET" else 1) * 4 * HOLE * 5
    print(f"    {label}: volume change {change:.3f}, expected {want:.3f}", flush=True)
    check(abs(change - want) <= 1e-3 * abs(want), f"{label}: the four circles {'cut' if want < 0 else 'add'} "
                                                   f"{abs(want):.3f} mm3")
    check(body.Shape.isValid() and len(body.Shape.Solids) == 1, f"{label}: one valid solid")
    if stray:
        check(any("open" in str(w) for w in r.warnings), f"{label}: the left-out open edges are said: {r.warnings}")
    feature = env.obj(f"{label}Cut")
    env.doc.recompute()
    check(feature is not None and feature.isValid(), f"{label}: the feature stays valid after a recompute")


def main():
    env = Env("bug3889")
    run_case(env, "Ext", "external")
    run_case(env, "Line", "line")
    run_case(env, "Plain", None)
    run_case(env, "PadExt", "external", command="CAD.PAD")
    finish("bug3889")


main()
