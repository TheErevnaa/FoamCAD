# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check: minimum sketch edits (SK-1) and sketch status / DOF (SK-3).

Every expectation is closed-form arithmetic written out here, not read back
from the kernel. Run (FoamCADCmd does not fire __main__ by itself):
  FoamCADCmd -c "import runpy,sys; sys.argv=['x']; runpy.run_path(r'<this file>', run_name='__main__')"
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

from foamcad.cad.handlers import register_all  # noqa: E402
from foamcad.direct.handlers import register_all as register_direct  # noqa: E402
from foamcad.cad.sketch_edit import sketch_status  # noqa: E402
from foamcad.cad.units import Quantity  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

V = FoamApp.Vector
MM = lambda v: Quantity(v, "mm")  # noqa: E731
passed = failed = 0


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- %s" % detail) if detail else ""),
          flush=True)


doc = FoamApp.newDocument("SketchEdit")
doc.UndoMode = 1
facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                capabilities=CapabilityRegistry.from_csv())
register_all(facade)
register_direct(facade)


def run(operation, **params):
    return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))


def new_sketch(name):
    result = run("CAD.SKETCH.CREATE", name=name, plane="XY")
    assert result.succeeded, result.message
    return doc.getObject(name)


def line(sk, a, b):
    r = run("CAD.SKETCH.GEOMETRY.CREATE", sketch=sk.Name, geometry="line", start=[MM(a[0]), MM(a[1])],
            end=[MM(b[0]), MM(b[1])])
    assert r.succeeded, r.message
    return sk.GeometryCount - 1


def circle(sk, c, radius):
    r = run("CAD.SKETCH.GEOMETRY.CREATE", sketch=sk.Name, geometry="circle", center=[MM(c[0]), MM(c[1])],
            radius=MM(radius))
    assert r.succeeded, r.message
    return sk.GeometryCount - 1


def constrain(sk, kind, **kw):
    return run("CAD.SKETCH.CONSTRAINT.ADD", sketch=sk.Name, constraint=kind, **kw)


def near(a, b, tol=1e-6):
    return abs(a - b) <= tol


def pt(p, x, y, tol=1e-6):
    return abs(p.x - x) <= tol and abs(p.y - y) <= tol


def status_of(result):
    for a in result.artifacts:
        if "status" in a.payload:
            return a.payload["status"]
    return None


def snapshot(sk):
    return (sk.GeometryCount, sk.ConstraintCount,
            tuple((round(g.StartPoint.x, 9), round(g.StartPoint.y, 9), round(g.EndPoint.x, 9),
                   round(g.EndPoint.y, 9)) if hasattr(g, "StartPoint")
                  else (round(g.Center.x, 9), round(g.Center.y, 9), round(g.Radius, 9)) for g in sk.Geometry))


def one_undo(label, sk, fn):
    """The command is one undo step: a single doc.undo() restores the exact prior sketch."""
    before = snapshot(sk)
    result = fn()
    after = snapshot(sk)
    doc.undo()
    restored = snapshot(sk)
    doc.redo()
    check("%s: one undo step restores the sketch, redo reapplies it" % label,
          result.succeeded and after != before and restored == before and snapshot(sk) == after,
          "%s before=%s restored=%s" % (result.message[:100], before[:2], restored[:2]))
    return result


def check_dof():
    sk = new_sketch("Dof")
    check("empty sketch: state empty", sketch_status(sk)["state"] == "empty")
    for a, b in (((0, 0), (40, 0)), ((40, 0), (40, 20)), ((40, 20), (0, 20)), ((0, 20), (0, 0))):
        line(sk, a, b)
    check("4 free lines: DoF 16 (4 x 4), under", sketch_status(sk)["dof"] == 16
          and sketch_status(sk)["state"] == "under", str(sketch_status(sk)))
    for i in range(4):
        constrain(sk, "coincident", geometry=i, point=2, other_geometry=(i + 1) % 4, other_point=1)
    check("4 coincident joints: DoF 16 - 8 = 8", sketch_status(sk)["dof"] == 8, str(sketch_status(sk)))
    for i in (0, 2):
        constrain(sk, "horizontal", geometry=i)
    for i in (1, 3):
        constrain(sk, "vertical", geometry=i)
    check("horizontal x2, vertical x2: DoF 8 - 4 = 4", sketch_status(sk)["dof"] == 4, str(sketch_status(sk)))
    r = constrain(sk, "lock", geometry=0, point=1)
    st = status_of(r)
    check("lock a corner (2 distances): DoF 2, one command", r.succeeded and st and st["dof"] == 2, str(st))
    constrain(sk, "distance", geometry=0, value=MM(40))
    r = constrain(sk, "distance", geometry=1, value=MM(20))
    st = status_of(r)
    check("width 40 and height 20: DoF 0, fully constrained", st and st["dof"] == 0 and st["state"] == "fully",
          str(st))
    r = constrain(sk, "distance", geometry=0, value=MM(30))
    check("the facade refuses a conflicting width and says which constraints conflict",
          not r.succeeded and "conflicting" in r.message.lower() and sk.ConstraintCount == 12, r.message[:200])
    # An over-constrained sketch made natively (as the GUI Sketcher can): the status names the blame.
    import Sketcher  # noqa: PLC0415
    sk.addConstraint(Sketcher.Constraint("Distance", 0, 30.0))
    sk.solve()
    st = sketch_status(sk)
    check("a native conflicting width: state over, the solver blames constraints",
          st["state"] == "over" and (st["conflicting"] or st["redundant"]), str(st))
    blamed = (st["conflicting"] or st["redundant"])[-1] - 1
    r = run("CAD.SKETCH.CONSTRAINT.REMOVE", sketch=sk.Name, constraint_index=blamed)
    st = sketch_status(sk)
    check("removing one blamed constraint through the facade clears it: fully constrained again",
          r.succeeded and st["state"] == "fully" and not st["conflicting"], "%s %s" % (r.message[:100], st))
    # sketch -> region -> pull: the whole flow on a profile
    sk2 = new_sketch("Flow")
    for a, b in (((0, 0), (40, 0)), ((40, 0), (40, 20)), ((40, 20), (0, 20)), ((0, 20), (0, 0))):
        line(sk2, a, b)
    for i in range(4):
        constrain(sk2, "coincident", geometry=i, point=2, other_geometry=(i + 1) % 4, other_point=1)
    sync = run("CAD.SKETCH.REGION.SYNC", source=sk2.Name)
    region = next((a.payload.get("result") for a in sync.artifacts if a.kind == "sketch_region_sync"), None)
    names = {o.Name for o in doc.Objects}
    pull = run("DIRECT.PULL.SKETCH_REGION", base=region or sk2.Name, distance=MM(10))
    made = [o for o in doc.Objects if o.Name not in names]
    solids = [o for o in made if o.isDerivedFrom("Part::Feature") and abs(o.Shape.Volume - 8000) < 1e-3]
    check("sketch region pulled 10 mm: a solid of volume 40 x 20 x 10 = 8000",
          pull.succeeded and bool(solids), "%s vol=%s" % (pull.message[:100], [o.Shape.Volume for o in solids]))
    doc.undo()
    check("one undo removes everything the pull made", {o.Name for o in doc.Objects} == names,
          str(sorted({o.Name for o in doc.Objects} ^ names)))
    doc.redo()


def check_constraints():
    # midpoint: a line's start (3, 1) forced to the middle of (0,0)-(10,0) -> (5, 0)
    sk = new_sketch("Rel")
    seg = line(sk, (0, 0), (10, 0))
    constrain(sk, "block", geometry=seg)
    p = line(sk, (3, 1), (3, 4))
    r = constrain(sk, "midpoint", geometry=p, point=1, other_geometry=seg)
    check("midpoint: point 1 of the second line solves to (5, 0)",
          r.succeeded and pt(sk.getPoint(p, 1), 5, 0), "%s %s" % (r.message[:120], sk.getPoint(p, 1)))
    sk = new_sketch("Poo")
    c = circle(sk, (20, 0), 5)
    constrain(sk, "block", geometry=c)
    q = line(sk, (24, 4), (30, 10))
    r = constrain(sk, "point_on_object", geometry=q, point=1, other_geometry=c)
    d = (sk.getPoint(q, 1) - V(20, 0, 0)).Length
    check("point_on_object: the line start is 5 mm from the circle centre", r.succeeded and near(d, 5, 1e-5),
          "%s d=%s" % (r.message[:100], d))
    sk = new_sketch("Conc")
    a = circle(sk, (0, 0), 4)
    constrain(sk, "block", geometry=a)
    b = circle(sk, (3, 3), 9)
    r = constrain(sk, "concentric", geometry=a, other_geometry=b)
    check("concentric: second circle centre moves to (0, 0)", r.succeeded and pt(sk.getPoint(b, 3), 0, 0),
          "%s %s" % (r.message[:100], sk.getPoint(b, 3)))
    sk = new_sketch("Col")
    a = line(sk, (0, 0), (10, 0))
    constrain(sk, "block", geometry=a)
    b = line(sk, (12, 1), (20, 3))
    r = constrain(sk, "collinear", geometry=a, other_geometry=b)
    check("collinear: both ends of the second line land on y = 0",
          r.succeeded and near(sk.getPoint(b, 1).y, 0, 1e-6) and near(sk.getPoint(b, 2).y, 0, 1e-6),
          "%s %s %s" % (r.message[:100], sk.getPoint(b, 1), sk.getPoint(b, 2)))
    sk = new_sketch("Sym")
    axis = line(sk, (0, -10), (0, 10))
    constrain(sk, "block", geometry=axis)
    a = line(sk, (4, 1), (6, 3))
    b = line(sk, (-3, 2), (-9, 9))
    constrain(sk, "block", geometry=a)
    r = constrain(sk, "symmetric", geometry=a, point=1, other_geometry=b, other_point=1, about_geometry=axis)
    check("symmetric about a vertical line: (4, 1) mirrors to (-4, 1)",
          r.succeeded and pt(sk.getPoint(b, 1), -4, 1, 1e-5), "%s %s" % (r.message[:100], sk.getPoint(b, 1)))
    sk = new_sketch("Tan")
    l1 = line(sk, (0, 0), (10, 0))
    constrain(sk, "block", geometry=l1)
    r0 = run("CAD.SKETCH.GEOMETRY.CREATE", sketch=sk.Name, geometry="arc", center=[MM(10), MM(5)], radius=MM(5),
             start_angle=Quantity(-90, "deg"), end_angle=Quantity(0, "deg"))
    arc = sk.GeometryCount - 1
    r = constrain(sk, "tangent", geometry=l1, point=2, other_geometry=arc, other_point=1)
    gap = (sk.getPoint(l1, 2) - sk.getPoint(arc, 1)).Length
    check("tangent at endpoints is accepted and the joint closes", r0.succeeded and r.succeeded and gap < 1e-5,
          "%s gap %s" % (r.message[:120], gap))
    sk = new_sketch("Blk")
    a = line(sk, (0, 0), (5, 0))
    r = constrain(sk, "block", geometry=a)
    st = status_of(r)
    check("block a free line: DoF 4 -> 0, fully constrained", r.succeeded and st["dof"] == 0
          and st["state"] == "fully", str(st))
    r = constrain(sk, "midpoint", geometry=a, point=1, other_geometry=a)
    check("midpoint of a line on itself is refused with a message or leaves it conflicting",
          (not r.succeeded and bool(r.message)) or (status_of(r) or {}).get("state") == "over", r.message[:140])
    r = constrain(sk, "collinear", geometry=a)
    check("collinear without other_geometry is refused", not r.succeeded, r.message[:140])


def check_edits():
    sk = new_sketch("Trim")
    a = line(sk, (0, 0), (10, 0))
    line(sk, (5, -5), (5, 5))
    one_undo("trim", sk, lambda: run("CAD.SKETCH.TRIM", sketch=sk.Name, geometry=a, point=[MM(8), MM(0)]))
    g = sk.Geometry[a]
    xs = sorted([g.StartPoint.x, g.EndPoint.x])
    check("trim the right of a line at the crossing x = 5: remaining 0..5", near(xs[0], 0) and near(xs[1], 5),
          str(xs))
    far = line(sk, (0, 30), (10, 30))
    count = sk.GeometryCount
    r = run("CAD.SKETCH.TRIM", sketch=sk.Name, geometry=far, point=[MM(8), MM(30)])
    check("trim of a curve nothing crosses removes the whole curve (Sketcher semantics), one geometry fewer",
          r.succeeded and sk.GeometryCount == count - 1, r.message[:140])
    r = run("CAD.SKETCH.TRIM", sketch=sk.Name, geometry=99, point=[MM(8), MM(30)])
    check("trim of a geometry index that does not exist is refused", not r.succeeded, r.message[:140])

    sk = new_sketch("Ext")
    a = line(sk, (0, 20), (10, 20))
    one_undo("extend", sk, lambda: run("CAD.SKETCH.EXTEND", sketch=sk.Name, geometry=a, end=2, length=MM(5)))
    check("extend the end by 5: x 10 -> 15", near(sk.Geometry[a].EndPoint.x, 15), str(sk.Geometry[a].EndPoint))
    run("CAD.SKETCH.EXTEND", sketch=sk.Name, geometry=a, end=1, length=MM(-2))
    check("negative length shortens the start: x 0 -> 2", near(sk.Geometry[a].StartPoint.x, 2),
          str(sk.Geometry[a].StartPoint))
    r = run("CAD.SKETCH.EXTEND", sketch=sk.Name, geometry=a, end=2, length=MM(0))
    check("zero length is refused", not r.succeeded, r.message[:120])

    sk = new_sketch("Mir")
    a = line(sk, (2, 1), (6, 3))
    r = one_undo("mirror about y", sk, lambda: run("CAD.SKETCH.MIRROR", sketch=sk.Name, geometry=a, about="y"))
    n = sk.GeometryCount - 1
    check("mirror about the Y axis: (2,1)-(6,3) -> (-2,1)-(-6,3)",
          sk.GeometryCount == 2 and pt(sk.Geometry[n].StartPoint, -2, 1) and pt(sk.Geometry[n].EndPoint, -6, 3),
          "%s %s" % (sk.Geometry[n].StartPoint, sk.Geometry[n].EndPoint))
    st = status_of(r)
    check("the mirrored copy is tied by symmetric constraints (DoF 4 for the free original)",
          st and st["dof"] == 4 and sk.ConstraintCount >= 1, str(st))
    run("CAD.SKETCH.MIRROR", sketch=sk.Name, geometry=a, about="x")
    n = sk.GeometryCount - 1
    check("mirror about the X axis: (2,1)-(6,3) -> (2,-1)-(6,-3)",
          pt(sk.Geometry[n].StartPoint, 2, -1) and pt(sk.Geometry[n].EndPoint, 6, -3))
    m = line(sk, (10, -5), (10, 5))
    run("CAD.SKETCH.MIRROR", sketch=sk.Name, geometry=a, about=m)
    n = sk.GeometryCount - 1
    check("mirror about the vertical line x = 10: (2,1) -> (18,1), (6,3) -> (14,3)",
          pt(sk.Geometry[n].StartPoint, 18, 1) and pt(sk.Geometry[n].EndPoint, 14, 3),
          "%s %s" % (sk.Geometry[n].StartPoint, sk.Geometry[n].EndPoint))
    r = run("CAD.SKETCH.MIRROR", sketch=sk.Name, geometry=a, about=a)
    check("mirroring a line about itself is refused", not r.succeeded, r.message[:120])

    sk = new_sketch("Off")
    a = line(sk, (0, 0), (10, 0))
    one_undo("offset line", sk, lambda: run("CAD.SKETCH.OFFSET", sketch=sk.Name, geometry=a, distance=MM(2)))
    n = sk.GeometryCount - 1
    check("offset a line 2 mm to its left: (0,2)-(10,2)",
          pt(sk.Geometry[n].StartPoint, 0, 2) and pt(sk.Geometry[n].EndPoint, 10, 2),
          "%s %s" % (sk.Geometry[n].StartPoint, sk.Geometry[n].EndPoint))
    c = circle(sk, (20, 0), 5)
    run("CAD.SKETCH.OFFSET", sketch=sk.Name, geometry=c, distance=MM(2))
    last = sk.Geometry[sk.GeometryCount - 1]
    check("offset a circle by 2: radius 5 -> 7, same centre", near(last.Radius, 7) and pt(last.Center, 20, 0))
    r = run("CAD.SKETCH.OFFSET", sketch=sk.Name, geometry=c, distance=MM(-5))
    check("offset that collapses a circle is refused", not r.succeeded, r.message[:120])
    sk = new_sketch("OffBox")
    ids = [line(sk, a, b) for a, b in (((0, 0), (10, 0)), ((10, 0), (10, 5)), ((10, 5), (0, 5)), ((0, 5), (0, 0)))]
    r = run("CAD.SKETCH.OFFSET", sketch=sk.Name, geometry=ids, distance=MM(1))
    new = list(range(4, sk.GeometryCount))
    xs = [v for i in new for v in (sk.Geometry[i].StartPoint.x, sk.Geometry[i].EndPoint.x)]
    ys = [v for i in new for v in (sk.Geometry[i].StartPoint.y, sk.Geometry[i].EndPoint.y)]
    check("offset a 10 x 5 outline outward by 1: a 12 x 7 outline of 4 lines",
          r.succeeded and len(new) == 4 and near(min(xs), -1) and near(max(xs), 11)
          and near(min(ys), -1) and near(max(ys), 6),
          "%s %s %s" % (r.message[:100], (min(xs), max(xs)), (min(ys), max(ys))))

    sk = new_sketch("Cham")
    a = line(sk, (0, 0), (10, 0))
    b = line(sk, (0, 0), (0, 10))
    constrain(sk, "coincident", geometry=a, point=1, other_geometry=b, other_point=1)
    one_undo("chamfer", sk, lambda: run("CAD.SKETCH.CHAMFER", sketch=sk.Name, edges=[a, b], distance=MM(2)))
    n = sk.GeometryCount - 1
    ends = sorted([(round(sk.Geometry[n].StartPoint.x, 6), round(sk.Geometry[n].StartPoint.y, 6)),
                   (round(sk.Geometry[n].EndPoint.x, 6), round(sk.Geometry[n].EndPoint.y, 6))])
    check("chamfer 2 at a right-angle corner: new line (0,2)-(2,0), length 2 sqrt 2",
          ends == [(0.0, 2.0), (2.0, 0.0)] and near(sk.Geometry[n].length(), 2 * math.sqrt(2)), str(ends))
    check("the two lines are shortened to start at (2,0) and (0,2)",
          pt(sk.getPoint(a, 1), 2, 0) and pt(sk.getPoint(b, 1), 0, 2),
          "%s %s" % (sk.getPoint(a, 1), sk.getPoint(b, 1)))
    before = (sk.GeometryCount, sk.ConstraintCount)
    r = run("CAD.SKETCH.CHAMFER", sketch=sk.Name, edges=[a, b], distance=MM(50))
    check("a chamfer longer than the line is refused and leaves the sketch alone",
          not r.succeeded and (sk.GeometryCount, sk.ConstraintCount) == before, r.message[:140])


def check_delete():
    sk = new_sketch("Del")
    for a, b in (((0, 0), (10, 0)), ((10, 0), (10, 10)), ((10, 10), (0, 10)), ((0, 10), (0, 0))):
        line(sk, a, b)
    for i in range(4):
        constrain(sk, "coincident", geometry=i, point=2, other_geometry=(i + 1) % 4, other_point=1)
    constrain(sk, "horizontal", geometry=0)
    constrain(sk, "distance", geometry=0, value=MM(10))
    before_constraints = sk.ConstraintCount
    r = one_undo("delete geometry", sk, lambda: run("CAD.SKETCH.GEOMETRY.DELETE", sketch=sk.Name, geometry=1))
    live = sk.GeometryCount
    refs = [(c.First, c.Second) for c in sk.Constraints]
    dangling = [x for pair in refs for x in pair if x >= live]
    st = status_of(r)
    check("delete geometry 1: 3 lines left, constraints on it gone (%d -> 4), none dangling" % before_constraints,
          live == 3 and not dangling and sk.ConstraintCount == 4,
          "geo %d constraints %d refs %s" % (live, sk.ConstraintCount, refs))
    check("delete reports the new status", st and st["geometry"] == 3, str(st))
    doc.undo()
    check("undo restores the 4 lines and all %d constraints" % before_constraints,
          sk.GeometryCount == 4 and sk.ConstraintCount == before_constraints,
          "%d %d" % (sk.GeometryCount, sk.ConstraintCount))


def main():
    for step in (check_dof, check_constraints, check_edits, check_delete):
        try:
            step()
        except Exception as exc:  # noqa: BLE001
            import traceback  # noqa: PLC0415
            traceback.print_exc()
            check("%s raised" % step.__name__, False, repr(exc))
    print("\n%d passed, %d failed" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
