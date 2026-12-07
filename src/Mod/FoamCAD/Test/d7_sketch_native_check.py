# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check (D7): offset options, corner trim, convert / intersect and set-dimension on a sketch.

Every expectation is closed-form arithmetic written out here, not read back from the kernel. Run (FoamCADCmd
does not fire __main__ by itself):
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
for _name in [n for n in sys.modules if n == "foamcad" or n.startswith("foamcad.")]:
    del sys.modules[_name]  # develop against this tree, not the build copy FoamCAD preloaded

import FoamApp  # noqa: E402

from foamcad.cad.handlers import register_all  # noqa: E402
from foamcad.direct.handlers import register_all as register_direct  # noqa: E402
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


doc = FoamApp.newDocument("D7Sketch")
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


def total_length(sk, indices):
    return sum(sk.Geometry[i].length() for i in indices)


def created_of(result):
    for a in result.artifacts:
        if "created" in a.payload:
            return list(a.payload["created"])
    return []


def check_offset():
    sk = new_sketch("OffA")
    base = line(sk, (0, 0), (10, 0))
    r = run("CAD.SKETCH.OFFSET", sketch=sk.Name, geometry=base, distance=MM(2))
    check("offset default is unchanged: one line", r.succeeded and len(created_of(r)) == 1, r.message[:120])
    sk = new_sketch("OffBoth")
    base = line(sk, (0, 0), (10, 0))
    r = run("CAD.SKETCH.OFFSET", sketch=sk.Name, geometry=base, distance=MM(2), both=True)
    made = created_of(r)
    ys = sorted(round(sk.Geometry[i].StartPoint.y, 6) for i in made)
    check("both sides of a line: two copies at y = -2 and +2 (%s)" % ys, r.succeeded and ys == [-2.0, 2.0],
          r.message[:120])
    sk = new_sketch("OffCircle")
    c = circle(sk, (0, 0), 5)
    r = run("CAD.SKETCH.OFFSET", sketch=sk.Name, geometry=c, distance=MM(2), both=True)
    radii = sorted(round(sk.Geometry[i].Radius, 6) for i in created_of(r))
    check("both sides of a circle: radii 3 and 7 (%s)" % radii, r.succeeded and radii == [3.0, 7.0], r.message[:120])
    r = run("CAD.SKETCH.OFFSET", sketch=sk.Name, geometry=c, distance=MM(6), both=True)
    check("a both-sides offset that collapses the circle is refused and adds nothing",
          not r.succeeded and sk.GeometryCount == 3, r.message[:160])
    sk = new_sketch("OffSquare")
    sq = [line(sk, a, b) for a, b in (((0, 0), (10, 0)), ((10, 0), (10, 10)), ((10, 10), (0, 10)), ((0, 10), (0, 0)))]
    r = run("CAD.SKETCH.OFFSET", sketch=sk.Name, geometry=sq, distance=MM(1), both=True)
    made = created_of(r)
    total = total_length(sk, made)
    check("closed outline both ways: perimeters 48 + 32 = 80 (%.4f, %d curves)" % (total, len(made)),
          r.succeeded and near(total, 80.0, 1e-5), r.message[:120])
    sides = []
    for sign in (1, -1):
        probe = new_sketch("OffChain" + ("Out" if sign > 0 else "In"))
        ids = [line(probe, (0, 0), (10, 0)), line(probe, (10, 0), (10, 10))]
        rr = run("CAD.SKETCH.OFFSET", sketch=probe.Name, geometry=ids, distance=MM(sign))
        check("an open chain is offset on one side (was refused), sign %d: %s" % (sign, rr.message[:70]),
              rr.succeeded)
        sides.append(round(total_length(probe, created_of(rr)), 4))
    check("open chain: outer side 10 + 10 + pi/2, inner side 9 + 9 (%s)" % sides,
          sorted(sides) == [18.0, round(20 + math.pi / 2, 4)], str(sides))
    sk = new_sketch("OffChainBoth")
    chain = [line(sk, (0, 0), (10, 0)), line(sk, (10, 0), (10, 10))]
    r = run("CAD.SKETCH.OFFSET", sketch=sk.Name, geometry=chain, distance=MM(1), both=True)
    total = total_length(sk, created_of(r))
    check("open chain both sides: 18 + 21.5708 = %.4f" % total, r.succeeded and near(total, 38 + math.pi / 2, 1e-4),
          r.message[:120])
    sk = new_sketch("OffCap")
    one = line(sk, (0, 0), (10, 0))
    r = run("CAD.SKETCH.OFFSET", sketch=sk.Name, geometry=one, distance=MM(1), cap="round")
    total = total_length(sk, created_of(r))
    check("round caps close a line into a slot: 2 x 10 + 2 pi = %.4f" % total,
          r.succeeded and near(total, 20 + 2 * math.pi, 1e-4), r.message[:120])
    r = run("CAD.SKETCH.OFFSET", sketch=sk.Name, geometry=one, distance=MM(1), cap="square")
    check("an unknown cap is refused with the choices", not r.succeeded and "round" in r.message, r.message[:160])


def check_corner_trim():
    sk = new_sketch("CornerGap")
    a = line(sk, (0, 0), (8, 0))
    b = line(sk, (10, 2), (10, 10))
    r = run("CAD.SKETCH.CORNER_TRIM", sketch=sk.Name, geometry=[a, b], points=[[MM(4), MM(0)], [MM(10), MM(6)]])
    ga, gb = sk.Geometry[a], sk.Geometry[b]
    check("two lines short of the corner are extended to it: (%s) (%s)" % (ga.EndPoint, gb.StartPoint),
          r.succeeded and pt(ga.StartPoint, 0, 0) and pt(ga.EndPoint, 10, 0) and pt(gb.StartPoint, 10, 0)
          and pt(gb.EndPoint, 10, 10), r.message[:140])
    joined = any(c.Type == "Coincident" for c in sk.Constraints)
    check("the new corner is joined with a Coincident constraint", joined)
    sk = new_sketch("CornerCross")
    a = line(sk, (0, 0), (14, 0))
    b = line(sk, (10, -4), (10, 6))
    r = run("CAD.SKETCH.CORNER_TRIM", sketch=sk.Name, geometry=[a, b], points=[[MM(2), MM(0)], [MM(10), MM(4)]])
    ga, gb = sk.Geometry[a], sk.Geometry[b]
    check("two crossing lines are trimmed to the corner on the picked sides: (%s -> %s) (%s -> %s)" % (
        ga.StartPoint, ga.EndPoint, gb.StartPoint, gb.EndPoint),
          r.succeeded and pt(ga.StartPoint, 0, 0) and pt(ga.EndPoint, 10, 0) and pt(gb.StartPoint, 10, 0)
          and pt(gb.EndPoint, 10, 6), r.message[:140])
    sk = new_sketch("CornerParallel")
    a = line(sk, (0, 0), (8, 0))
    b = line(sk, (0, 2), (8, 2))
    before = (sk.GeometryCount, sk.ConstraintCount)
    r = run("CAD.SKETCH.CORNER_TRIM", sketch=sk.Name, geometry=[a, b], points=[[MM(4), MM(0)], [MM(4), MM(2)]])
    check("parallel lines are refused and nothing changes", not r.succeeded and "parallel" in r.message.lower()
          and before == (sk.GeometryCount, sk.ConstraintCount), r.message[:160])
    sk = new_sketch("CornerCircle")
    a = line(sk, (0, 0), (8, 0))
    c = circle(sk, (20, 20), 3)
    r = run("CAD.SKETCH.CORNER_TRIM", sketch=sk.Name, geometry=[a, c], points=[[MM(4), MM(0)], [MM(23), MM(20)]])
    check("a circle is refused with the way out", not r.succeeded and "line" in r.message.lower(), r.message[:160])


def check_convert():
    import Part
    box = doc.addObject("Part::Feature", "ConvBox")
    box.Shape = Part.makeBox(10, 20, 30)
    cyl = doc.addObject("Part::Feature", "ConvCyl")
    cyl.Shape = Part.makeCylinder(5, 12, V(40, 0, 0))
    doc.recompute()
    top = next("Face%d" % i for i, f in enumerate(box.Shape.Faces, 1) if abs(f.CenterOfMass.z - 30) < 1e-9)
    sk = new_sketch("ConvProject")
    r = run("CAD.SKETCH.CONVERT", sketch=sk.Name, source=["ConvBox." + top], mode="project")
    made = created_of(r)
    check("a face projected onto the sketch plane: 4 lines, perimeter 60 (%d, %.4f)" % (
        len(made), total_length(sk, made) if made else -1),
          r.succeeded and len(made) == 4 and near(total_length(sk, made), 60.0, 1e-6), r.message[:140])
    check("converted geometry is plain sketch geometry (no external geometry)", len(sk.ExternalGeometry) == 0)
    run("CAD.SKETCH.CREATE", name="ConvMid", plane="XY", offset=MM(15))
    mid = doc.getObject("ConvMid")
    r = run("CAD.SKETCH.CONVERT", sketch=mid.Name, source=["ConvBox"], mode="intersect")
    made = created_of(r)
    check("a section of the solid at z = 15: 4 lines of the 10 x 20 rectangle (%d, %.4f)" % (
        len(made), total_length(mid, made) if made else -1),
          r.succeeded and len(made) == 4 and near(total_length(mid, made), 60.0, 1e-6), r.message[:140])
    sk = new_sketch("ConvCircle")
    rim = next("Edge%d" % i for i, e in enumerate(cyl.Shape.Edges, 1)
               if type(e.Curve).__name__ == "Circle" and abs(e.Curve.Center.z - 12) < 1e-9)
    r = run("CAD.SKETCH.CONVERT", sketch=sk.Name, source=["ConvCyl." + rim], mode="project")
    made = created_of(r)
    g = sk.Geometry[made[0]] if made else None
    check("a circle edge converts to an exact circle R5 at (40, 0)",
          r.succeeded and g is not None and type(g).__name__ == "Circle" and near(g.Radius, 5.0)
          and near(g.Center.x, 40.0) and near(g.Center.y, 0.0), r.message[:140])
    sk = new_sketch("ConvLink")
    r = run("CAD.SKETCH.CONVERT", sketch=sk.Name, source=["ConvBox." + top], mode="project", link=True)
    check("link keeps it associative: 4 external edges, no new sketch curves (%d ext, %d geo)" % (
        sum(len(n) for _, n in sk.ExternalGeometry), sk.GeometryCount),
          r.succeeded and sum(len(n) for _, n in sk.ExternalGeometry) == 4 and sk.GeometryCount == 0, r.message[:140])
    sk = new_sketch("ConvNone")
    r = run("CAD.SKETCH.CONVERT", sketch=sk.Name, source=["ConvBox.Face99"], mode="project")
    check("a missing face is refused naming it", not r.succeeded and "Face99" in r.message, r.message[:160])
    r = run("CAD.SKETCH.CONVERT", sketch=sk.Name, source=["ConvBox"], mode="silhouette")
    check("an unknown mode is refused with the choices", not r.succeeded and "project" in r.message, r.message[:160])


def check_constraint_set():
    sk = new_sketch("SetDim")
    a = line(sk, (0, 0), (10, 0))
    constrain(sk, "horizontal", geometry=a)
    constrain(sk, "lock", geometry=a, point=1)
    constrain(sk, "distance", geometry=a, value=MM(10), name="Width")
    index = sk.ConstraintCount - 1
    r = run("CAD.SKETCH.CONSTRAINT.SET", sketch=sk.Name, constraint=index, value=MM(14))
    check("a dimension is set to 14 and the line follows (%.4f)" % sk.Geometry[a].length(),
          r.succeeded and near(sk.Geometry[a].length(), 14.0, 1e-6), r.message[:140])
    r = run("CAD.SKETCH.CONSTRAINT.SET", sketch=sk.Name, constraint="Width", value=MM(9))
    check("a named dimension is addressed by name: 9 mm", r.succeeded and near(sk.Geometry[a].length(), 9.0, 1e-6),
          r.message[:140])
    doc.undo()
    check("one undo step restores the previous value", near(sk.Geometry[a].length(), 14.0, 1e-6))
    r = run("CAD.SKETCH.CONSTRAINT.SET", sketch=sk.Name, constraint=0, value=MM(3))
    check("a geometric constraint has no value: refused", not r.succeeded and "dimension" in r.message.lower(),
          r.message[:160])
    r = run("CAD.SKETCH.CONSTRAINT.SET", sketch=sk.Name, constraint=99, value=MM(3))
    check("an unknown constraint is refused", not r.succeeded, r.message[:160])


def main():
    for step in (check_offset, check_corner_trim, check_convert, check_constraint_set):
        try:
            step()
        except Exception as exc:  # noqa: BLE001
            import traceback  # noqa: PLC0415
            traceback.print_exc()
            check("%s raised" % step.__name__, False, repr(exc))
    print("\nD7 SKETCH NATIVE: %d passed, %d failed" % (passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
