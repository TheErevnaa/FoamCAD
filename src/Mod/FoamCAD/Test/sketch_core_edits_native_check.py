# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4855, BUG-4846, BUG-4856, BUG-4904: extend, copy and mirror through the facade, on constrained sketches.

- 4855: Extend on an arc is undone by one undo (the core changed the stored arc in place).
- 4846: Move with a copy leaves one dimension with the name of the original.
- 4904: the sketch's own move (addMove) is undone by Undo and by a cancelled transaction, for every curve kind.
- 4856: Mirror of a constrained rectangle ties every curve, is not over-constrained, and the width drives both halves.
Expected values are written out here. Run under FoamCADCmd (``Distribution/run_checks.py --filter sketch_core_edits``).
"""
import sys
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402

from foamcad.cad.handlers import register_all  # noqa: E402
from foamcad.cad.sketch_edit import sketch_status  # noqa: E402
from foamcad.cad.units import Quantity  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

MM = lambda v: Quantity(v, "mm")  # noqa: E731
passed = failed = 0


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- %s" % (detail,)) if detail else ""), flush=True)


doc = FoamApp.newDocument("SketchCoreEdits")
doc.UndoMode = 1
facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
register_all(facade)


def run(operation, **params):
    return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))


def done(operation, **params):
    result = run(operation, **params)
    assert result.succeeded, "%s: %s" % (operation, result.message)
    return result


def payload(result, kind):
    return next(a.payload for a in result.artifacts if a.kind == kind)


def arc_numbers(sk, index=0):
    g = sk.Geometry[index]
    return tuple(round(v, 6) for v in (g.StartPoint.x, g.StartPoint.y, g.EndPoint.x, g.EndPoint.y))


def shape_numbers(sk):
    """The points of the sketch's own shape, which follows Geometry on a recompute."""
    return sorted((round(v.X, 6), round(v.Y, 6)) for v in sk.Shape.Vertexes)


def names(sk):
    return [c.Name for c in sk.Constraints if c.Name]


def width_of(sk, first):
    xs = [p.x for g in sk.Geometry[first:first + 4] for p in (g.StartPoint, g.EndPoint)]
    return max(xs) - min(xs)


def extend_arc():
    done("CAD.SKETCH.CREATE", name="Arc", plane="XY")
    sk = doc.getObject("Arc")
    done("CAD.SKETCH.GEOMETRY.CREATE", sketch="Arc", geometry="arc", center=[MM(0), MM(0)], radius=MM(10),
         start_angle=Quantity(0, "deg"), end_angle=Quantity(90, "deg"))
    before, shape = arc_numbers(sk), shape_numbers(sk)
    check("4855: the arc runs from (10, 0) to (0, 10)", before == (10, 0, 0, 10), before)
    undo0 = doc.UndoCount
    result = run("CAD.SKETCH.EXTEND", sketch="Arc", geometry=0, end=2, length=MM(0.5))
    after = arc_numbers(sk)
    check("4855: Extend moves the end and is one undo step",
          result.succeeded and after[:2] == before[:2] and after != before and doc.UndoCount == undo0 + 1,
          "%s %s, undo %d -> %d" % (after, result.message, undo0, doc.UndoCount))
    doc.undo()
    check("4855: one undo brings the old end back", arc_numbers(sk) == before, arc_numbers(sk))
    doc.recompute()
    check("4855: the shape has the old end too", shape_numbers(sk) == shape, "%s want %s" % (shape_numbers(sk), shape))
    doc.redo()
    check("4855: redo extends it again", arc_numbers(sk) == after, arc_numbers(sk))




def core_move():
    """BUG-4904: addMove itself, as other callers than the facade use it."""
    import Part
    V = FoamApp.Vector
    sk = doc.addObject("Sketcher::SketchObject", "CoreMove")
    circle, ellipse = Part.Circle(V(5, 5, 0), V(0, 0, 1), 3), Part.Ellipse(V(20, 0, 0), 6, 3)
    sk.addGeometry([Part.LineSegment(V(0, 0, 0), V(10, 2, 0)), circle, Part.ArcOfCircle(circle, 0.2, 1.4), ellipse,
                    Part.ArcOfEllipse(ellipse, 0.3, 2.0), Part.Point(V(7, 7, 0)),
                    Part.BSplineCurve([V(0, 0, 0), V(3, 6, 0), V(9, 1, 0)], None, None, False, 2, None, False)], False)
    doc.recompute()

    def places():
        return [tuple(round(v, 6) for v in ((g.X, g.Y) if g.TypeId == "Part::GeomPoint" else tuple(g.value(0.5))[:2]))
                for g in sk.Geometry]

    before, ids = places(), [g.Id for g in sk.GeometryFacadeList]
    wanted = [(round(x + 4, 6), round(y - 3, 6)) for x, y in before]
    for end in ("undo", "abort"):
        doc.openTransaction("Move")
        sk.addMove(list(range(len(before))), V(4, -3, 0))
        moved = places()
        if end == "undo":
            doc.commitTransaction()
            doc.recompute()
            doc.undo()
        else:
            doc.abortTransaction()
        near = all(abs(a - b) < 1e-5 for p, q in zip(moved, wanted) for a, b in zip(p, q))
        check("4904: addMove moves every curve", near, moved)
        check("4904: %s brings every curve back" % end, places() == before, places())
        check("4904: %s: the curves are the same ones" % end, [g.Id for g in sk.GeometryFacadeList] == ids,
              ids)
    doc.recompute()


def named_copy():
    done("CAD.SKETCH.CREATE", name="Named", plane="XY")
    sk = doc.getObject("Named")
    done("CAD.SKETCH.GEOMETRY.CREATE", sketch="Named", geometry="line", start=[MM(0), MM(0)], end=[MM(20), MM(5)])
    done("CAD.SKETCH.GEOMETRY.CREATE", sketch="Named", geometry="circle", center=[MM(5), MM(20)], radius=MM(3))
    done("CAD.SKETCH.CONSTRAINT.ADD", sketch="Named", constraint="distance", geometry=0, value=MM(25), name="width")
    done("CAD.SKETCH.CONSTRAINT.ADD", sketch="Named", constraint="radius", geometry=1, value=MM(3), name="hole")
    result = run("CAD.SKETCH.MOVE", sketch="Named", geometry=[0, 1], delta=[MM(40), MM(0)], copy=True, copies=2)
    check("4846: Move with 2 copies", result.succeeded and sk.GeometryCount == 6, result.message)
    check("4846: each name is there once", sorted(names(sk)) == ["hole", "width"], names(sk))
    values = sorted(round(c.Value, 6) for c in sk.Constraints if c.Type in ("Distance", "Radius"))
    check("4846: the copies keep their own dimensions", values == [3, 3, 3, 25, 25, 25], values)
    done("CAD.SKETCH.CONSTRAINT.SET", sketch="Named", constraint="width", value=MM(30))
    lengths = [round((sk.Geometry[i].EndPoint - sk.Geometry[i].StartPoint).Length, 6) for i in (0, 2, 4)]
    check("4846: the name reaches the original only", lengths == [30, 25, 25], lengths)


def mirrored(name, about):
    """A fully dimensioned 20 x 10 rectangle whose lower left corner is at (5, 3), mirrored about an axis."""
    done("CAD.SKETCH.CREATE", name=name, plane="XY")
    sk = doc.getObject(name)
    corners = [(5, 3), (25, 3), (25, 13), (5, 13)]
    for i in range(4):
        a, b = corners[i], corners[(i + 1) % 4]
        done("CAD.SKETCH.GEOMETRY.CREATE", sketch=name, geometry="line", start=[MM(a[0]), MM(a[1])],
             end=[MM(b[0]), MM(b[1])])

    def add(kind, **kw):
        done("CAD.SKETCH.CONSTRAINT.ADD", sketch=name, constraint=kind, **kw)
    for i in range(4):
        add("coincident", geometry=i, point=2, other_geometry=(i + 1) % 4, other_point=1)
    for i in range(4):
        add("horizontal" if i % 2 == 0 else "vertical", geometry=i)
    add("distance", geometry=0, value=MM(20), name="width")
    add("distance", geometry=1, value=MM(10), name="height")
    dof = sketch_status(sk)["dof"]
    result = run("CAD.SKETCH.MIRROR", sketch=name, geometry=[0, 1, 2, 3], about=about)
    check("4856 %s: the mirror is made" % name, result.succeeded, result.message)
    if not result.succeeded:
        return
    made = payload(result, "sketch_mirror")
    status = sketch_status(sk)
    check("4856 %s: four curves tied, none free" % name,
          made["tied"] == [4, 5, 6, 7] and not made["untied"] and not made["partly_tied"], made)
    check("4856 %s: not over-constrained, no freedom added" % name,
          status["state"] != "over" and status["dof"] == dof, "%s, dof before %s" % (status, dof))
    check("4856 %s: one width" % name, names(sk).count("width") == 1, names(sk))
    done("CAD.SKETCH.CONSTRAINT.SET", sketch=name, constraint="width", value=MM(30))
    widths = [round(width_of(sk, 0), 6), round(width_of(sk, 4), 6)]
    check("4856 %s: the width drives both halves" % name, widths == [30, 30], widths)
    doc.undo()
    doc.undo()
    check("4856 %s: one undo removes the mirrored half" % name, sk.GeometryCount == 4, sk.GeometryCount)


def mirrored_kinds():
    """Other kinds, about the Y axis: circle and arc with a radius are tied, a B-spline by its ends."""
    done("CAD.SKETCH.CREATE", name="Kinds", plane="XY")
    sk = doc.getObject("Kinds")
    done("CAD.SKETCH.GEOMETRY.CREATE", sketch="Kinds", geometry="circle", center=[MM(20), MM(5)], radius=MM(4))
    done("CAD.SKETCH.GEOMETRY.CREATE", sketch="Kinds", geometry="arc", center=[MM(20), MM(30)], radius=MM(6),
         start_angle=Quantity(10, "deg"), end_angle=Quantity(120, "deg"))
    done("CAD.SKETCH.GEOMETRY.CREATE", sketch="Kinds", geometry="ellipse", center=[MM(40), MM(5)], major_radius=MM(8),
         minor_radius=MM(3))
    done("CAD.SKETCH.CONSTRAINT.ADD", sketch="Kinds", constraint="radius", geometry=0, value=MM(4), name="r1")
    done("CAD.SKETCH.CONSTRAINT.ADD", sketch="Kinds", constraint="radius", geometry=1, value=MM(6), name="r2")
    result = run("CAD.SKETCH.MIRROR", sketch="Kinds", geometry=[0, 1], about="y")
    check("4856 kinds: circle and arc mirrored", result.succeeded, result.message)
    if result.succeeded:
        made = payload(result, "sketch_mirror")
        check("4856 kinds: circle and arc tied", made["tied"] == made["created"] and len(made["tied"]) == 2, made)
        check("4856 kinds: not over-constrained", made["status"]["state"] != "over", made["status"])
        done("CAD.SKETCH.CONSTRAINT.SET", sketch="Kinds", constraint="r2", value=MM(7))
        arc = sk.Geometry[made["created"][1]]
        check("4856 kinds: the radius drives the mirrored arc", abs(arc.Radius - 7) < 1e-6
              and abs(arc.Center.x + sk.Geometry[1].Center.x) < 1e-6, (arc.Radius, arc.Center))
    result = run("CAD.SKETCH.MIRROR", sketch="Kinds", geometry=[2], about="y")
    check("4856 kinds: ellipse mirrored, tied in part", result.succeeded
          and len(payload(result, "sketch_mirror")["partly_tied"]) == 1
          and payload(result, "sketch_mirror")["status"]["state"] != "over",
          payload(result, "sketch_mirror") if result.succeeded else result.message)


for case in (extend_arc, core_move, named_copy, lambda: mirrored("AboutY", "y"), lambda: mirrored("AboutX", "x"),
             mirrored_kinds):
    try:
        case()
    except Exception as exc:  # noqa: BLE001 - a case that cannot run is a failed check
        check("the case ran to its end", False, "%s: %s" % (type(exc).__name__, exc))
print("SUMMARY sketch_core_edits_native_check: %d passed, %d failed" % (passed, failed), flush=True)
FoamApp.closeDocument(doc.Name)
if failed:
    raise SystemExit(1)
