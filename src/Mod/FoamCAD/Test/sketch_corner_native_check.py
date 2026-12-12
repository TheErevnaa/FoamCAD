# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check: Sketch Fillet and Sketch Chamfer trim both lines and join them, whatever the corner.

BUG-4676..4681: a chamfer on lines with sizes pushed the shape out of place or was refused; lines that cross, run past
or stop short were refused; a corner pick took only two lines joined by a constraint; a fillet deleted the sizes
measured to its corner, left a locked line untrimmed, and reversed an arc it used up. Expected points are closed-form
and written out here. Run under FoamCADCmd.
"""
from __future__ import annotations

import math
import sys
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402
from Sketcher import Constraint as C  # noqa: E402

from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.cad.units import Quantity  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

V = FoamApp.Vector
MM = lambda v: Quantity(float(v), "mm")  # noqa: E731
BOX = [(0, 0), (50, 0), (50, 30), (0, 30)]
passed = failed = 0


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- %s" % detail) if detail else ""), flush=True)


def line(sk, a, b):
    return sk.addGeometry(Part.LineSegment(V(*a, 0), V(*b, 0)))


def pair(a, b, joined=False):
    def make(sk):
        line(sk, *a)
        line(sk, *b)
        if joined:
            sk.addConstraint(C("Coincident", 0, 2, 1, 1))
    return make


def box(*sizes):
    def make(sk):
        for i in range(4):
            line(sk, BOX[i], BOX[(i + 1) % 4])
        for i in range(4):
            sk.addConstraint(C("Coincident", i, 2, (i + 1) % 4, 1))
        for i, kind in enumerate(("Horizontal", "Vertical", "Horizontal", "Vertical")):
            sk.addConstraint(C(kind, i))
        for size in sizes:
            sk.addConstraint(C(*size))
    return make


XY = (("DistanceX", 0, 1, 0, 2, 50.0), ("DistanceY", 1, 1, 1, 2, 30.0))
LENGTHS = (("Distance", 0, 50.0), ("Distance", 1, 30.0))
ORIGIN = ("Coincident", 0, 1, -1, 1)
L_PICKS, BOX_PICKS = ((30, 0), (40, 10)), ((40, 0), (50, 10))
# (label, make, picks, corner pick or None, cut points of the two lines for 5 mm, degrees of freedom left)
CORNERS = (
    ("two joined lines", pair(((0, 0), (40, 0)), ((40, 0), (40, 30)), True), L_PICKS, (0, 2), ((35, 0), (40, 5)), None),
    ("ends that touch, not joined", pair(((0, 0), (40, 0)), ((40, 0), (40, 30))), L_PICKS, (0, 2),
     ((35, 0), (40, 5)), None),
    ("rectangle without sizes", box(), BOX_PICKS, (0, 2), ((45, 0), (50, 5)), None),
    ("rectangle with X and Y sizes", box(*XY), BOX_PICKS, (0, 2), ((45, 0), (50, 5)), 2),
    ("rectangle with line lengths", box(*LENGTHS), BOX_PICKS, (0, 2), ((45, 0), (50, 5)), 2),
    ("fully fixed rectangle", box(*XY, ORIGIN), BOX_PICKS, (0, 2), ((45, 0), (50, 5)), 0),
    ("lines that cross", pair(((0, 0), (45, 0)), ((40, -5), (40, 30))), ((20, 0), (40, 20)), None,
     ((35, 0), (40, 5)), None),
    ("lines that cross, short part picked", pair(((0, 0), (60, 0)), ((40, -30), (40, 20))), ((55, 0), (40, 15)), None,
     ((45, 0), (40, 5)), None),
    ("one line running past the other", pair(((0, 0), (60, 0)), ((40, 0), (40, 30))), ((20, 0), (40, 20)), None,
     ((35, 0), (40, 5)), None),
    ("lines that stop short", pair(((0, 0), (33, 0)), ((40, 8), (40, 30))), ((20, 0), (40, 20)), None,
     ((35, 0), (40, 5)), None),
)


def session(make):
    doc = FoamApp.newDocument("Corner" + uuid4().hex[:6])
    doc.UndoMode = 1
    facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv())
    register_families(facade)

    def run(operation, **params):
        return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))

    created = run("CAD.SKETCH.CREATE", name="S", plane="XY")
    assert created.succeeded, created.message
    sk = doc.getObject("S")
    make(sk)
    doc.recompute()
    return doc, sk, run


def has_end(sk, index, at, tol=1e-6):
    curve = sk.Geometry[index]
    return min((curve.StartPoint - V(*at, 0)).Length, (curve.EndPoint - V(*at, 0)).Length) < tol


def joined(sk, cuts, kind, size):
    """Both lines end at their cut and one new curve of `kind` runs between the cuts."""
    new = [i for i, g in enumerate(sk.Geometry) if i > 1 and type(g).__name__ == kind and not sk.getConstruction(i)
           and has_end(sk, i, cuts[0]) and has_end(sk, i, cuts[1])]
    return (has_end(sk, 0, cuts[0]) and has_end(sk, 1, cuts[1]) and len(new) == 1
            and (kind == "LineSegment" or abs(sk.Geometry[new[0]].Radius - size) < 1e-9))


def sizes(sk):
    return [round(c.Value, 6) for c in sk.Constraints if c.Type in ("Distance", "DistanceX", "DistanceY")]


def picks(points):
    return [[MM(x), MM(y)] for x, y in points]


def check_corners():
    for label, make, points, corner, cuts, dof in CORNERS:
        ways = [("chamfer", "LineSegment", dict(edges=[0, 1], points=picks(points), distance=MM(5))),
                ("fillet by two lines", "ArcOfCircle", dict(edges=[0, 1], points=picks(points), radius=MM(5)))]
        if corner is not None:
            ways.append(("fillet by the corner", "ArcOfCircle", dict(corners=[list(corner)], radius=MM(5))))
        for way, kind, params in ways:
            doc, sk, run = session(make)
            before = sizes(sk)
            r = run("CAD.SKETCH." + way.split()[0].upper(), sketch="S", **params)
            solved = sk.solve()
            check("%s, %s: both lines cut at %s and joined" % (label, way, cuts),
                  r.succeeded and solved == 0 and joined(sk, cuts, kind, 5.0), r.message[:160] or sk.Geometry)
            if dof is not None:
                check("%s, %s: the sizes %s stay and %d degrees of freedom are left" % (label, way, before, dof),
                      before == sizes(sk)[:len(before)] and sk.DoF == dof, "%s dof %s" % (sizes(sk), sk.DoF))
            FoamApp.closeDocument(doc.Name)


def check_chamfer_keeps_a_fixed_sketch_fixed():
    """Every corner of a fixed rectangle, both ways round: those without sizes were left free to turn."""
    for i in range(4):
        for a, b in ((i, (i + 1) % 4), ((i + 1) % 4, i)):
            doc, sk, run = session(box(*XY, ORIGIN))
            r = run("CAD.SKETCH.CHAMFER", sketch="S", edges=[a, b], distance=MM(5), distance2=MM(8))
            new = sk.Geometry[sk.GeometryCount - 1]
            check("chamfer on lines %d and %d of a fixed rectangle leaves nothing loose" % (a + 1, b + 1),
                  r.succeeded and sk.solve() == 0 and sk.DoF == 0 and abs(new.length() - math.hypot(5, 8)) < 1e-6
                  and abs(Part.Face(Part.Wire(Part.sortEdges(sk.Shape.Edges)[0])).Area - 1480.0) < 1e-6,
                  "%s dof %s" % (r.message[:120], sk.DoF))
            FoamApp.closeDocument(doc.Name)


def check_unequal_and_all_four():
    doc, sk, run = session(box(*XY, ORIGIN))
    r = run("CAD.SKETCH.CHAMFER", sketch="S", edges=[0, 1], distance=MM(5), distance2=MM(8))
    check("5 x 8 chamfer on a fixed rectangle: cut from (45,0) to (50,8), nothing else moved",
          r.succeeded and joined(sk, ((45, 0), (50, 8)), "LineSegment", 0) and sk.DoF == 0
          and has_end(sk, 2, (0, 30)) and has_end(sk, 3, (0, 0)), r.message[:160])
    FoamApp.closeDocument(doc.Name)

    doc, sk, run = session(box(*XY, ORIGIN))
    undo = doc.UndoCount
    r = run("CAD.SKETCH.FILLET", sketch="S", corners=[[0, 1], [1, 1], [2, 1], [3, 1]], radius=MM(4))
    area = Part.Face(Part.Wire(Part.sortEdges(sk.Shape.Edges)[0])).Area if r.succeeded else 0.0
    check("four corners at once on a fixed rectangle: area 1500 - (4 - pi) 16, still fixed, one undo step",
          r.succeeded and abs(area - (1500 - (4 - math.pi) * 16)) < 1e-6 and sk.DoF == 0 and doc.UndoCount == undo + 1,
          "%s area %s dof %s" % (r.message[:120], area, sk.DoF))
    doc.undo()
    check("undo brings the sharp corners back", sk.GeometryCount == 4 and has_end(sk, 0, (50, 0)))
    FoamApp.closeDocument(doc.Name)


def check_line_and_arc():
    def make(sk):
        line(sk, (0, 0), (20, 0))
        sk.addGeometry(Part.ArcOfCircle(Part.Circle(V(10, 0, 0), V(0, 0, 1), 10), 0, math.pi / 2))
        sk.addConstraint(C("Coincident", 0, 2, 1, 1))

    doc, sk, run = session(make)
    r = run("CAD.SKETCH.FILLET", sketch="S", corners=[[0, 2]], radius=MM(2))
    x = 10 + math.sqrt(8 ** 2 - 2 ** 2)   # centre 2 above the line and 8 from the arc's centre
    cut = (10 + (x - 10) * 10 / 8, 2.5)
    check("a corner between a line and an arc is rounded by its corner",
          r.succeeded and joined(sk, ((x, 0), cut), "ArcOfCircle", 2.0), r.message[:160])
    FoamApp.closeDocument(doc.Name)
    doc, sk, run = session(make)
    r = run("CAD.SKETCH.FILLET", sketch="S", edges=[0, 1], points=picks(((15, 0), (19, 4.3589))), radius=MM(5))
    check("a radius that uses up the arc is refused and nothing changes",
          not r.succeeded and "arc 2" in r.message and sk.GeometryCount == 2 and has_end(sk, 1, (20, 0)), r.message[:160])
    FoamApp.closeDocument(doc.Name)


def check_locked():
    def make(sk):
        pair(((0, 0), (40, 0)), ((40, 0), (40, 30)), True)(sk)
        sk.addConstraint(C("Block", 0))

    for op, params in (("FILLET", dict(corners=[[0, 2]], radius=MM(5))),
                       ("CHAMFER", dict(edges=[0, 1], distance=MM(5)))):
        doc, sk, run = session(make)
        r = run("CAD.SKETCH." + op, sketch="S", **params)
        check("%s with a locked line is refused with the reason, and leaves no loose curve" % op.lower(),
              not r.succeeded and "Block" in r.message and sk.GeometryCount == 2, r.message[:160])
        FoamApp.closeDocument(doc.Name)


for step in (check_corners, check_chamfer_keeps_a_fixed_sketch_fixed, check_unequal_and_all_four,
             check_line_and_arc, check_locked):
    try:
        step()
    except Exception as exc:  # noqa: BLE001 - one broken step must not hide the others
        check(step.__name__ + " ran", False, "%s: %s" % (type(exc).__name__, exc))
print("%d passed, %d failed" % (passed, failed), flush=True)
