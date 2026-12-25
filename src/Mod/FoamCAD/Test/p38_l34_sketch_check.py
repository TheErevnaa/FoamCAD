# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 lane 34, headless: sketch commands that said "done" and were not.

- F-4-2 a size a sketch cannot have (0, negative, far below the kernel's precision) is refused, nothing changed;
- F-4-3 a moved, turned or scaled text is edited where it stands now, also after a file was reopened;
- F-4-4 a mirrored sketch keeps dimensions, Symmetric, names and formulas; what it cannot keep is counted and said;
- F-4-5 a constraint can name linked external geometry (-3, -4, ...);
- F-4-7 Join refuses ends that do not meet.

Run: python Distribution/run_checks.py --only p38_l34_sketch_check.py --no-units --no-native
"""
from __future__ import annotations

import json
import math
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad.handlers import register_all  # noqa: E402
from foamcad.cad.units import Quantity  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

V = FoamApp.Vector
MM = lambda v: Quantity(float(v), "mm")  # noqa: E731
DEG = lambda v: Quantity(float(v), "deg")  # noqa: E731
P = lambda x, y: [MM(x), MM(y)]  # noqa: E731
failed = []
passed = 0


def check(label, condition, detail=""):
    global passed
    if condition:
        passed += 1
    else:
        failed.append(label)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, " -- %s" % (detail,) if detail != "" else ""),
          flush=True)


class Doc:
    def __init__(self, document):
        self.doc = document
        self.doc.UndoMode = 1
        self.facade = Facade(document=document, graph=RevisionGraph(), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv())
        register_all(self.facade)

    def run(self, operation, **params):
        return self.facade.execute(Command(operation, Actor.USER, Source.API, self.facade.head, uuid4().hex, params))

    def sketch(self, name, **kw):
        result = self.run("CAD.SKETCH.CREATE", name=name, **(kw or {"plane": "XY"}))
        assert result.succeeded, result.message
        return self.doc.getObject(name)

    def line(self, sk, a, b):
        result = self.run("CAD.SKETCH.GEOMETRY.CREATE", sketch=sk.Name, geometry="line", start=P(*a), end=P(*b))
        assert result.succeeded, result.message
        return sk.GeometryCount - 1

    def tie(self, sk, constraint, **params):
        result = self.run("CAD.SKETCH.CONSTRAINT.ADD", sketch=sk.Name, constraint=constraint, **params)
        assert result.succeeded, result.message
        return payload(result, "sketch_constraint")["constraint_index"]

    def rectangle(self, sk, w, h):
        """Four joined sides, bottom horizontal, square corners: nothing tied to the axes but the bottom."""
        corners = [(0, 0), (w, 0), (w, h), (0, h)]
        for a, b in zip(corners, corners[1:] + corners[:1]):
            self.line(sk, a, b)
        for i in range(4):
            self.tie(sk, "coincident", geometry=i, point=2, other_geometry=(i + 1) % 4, other_point=1)
        for i in range(3):
            self.tie(sk, "perpendicular", geometry=i, other_geometry=i + 1)


def payload(result, kind):
    found = [a.payload for a in result.artifacts if a.kind == kind]
    return found[-1] if found else {}


def case(name):
    def wrap(fn):
        document = FoamApp.newDocument("C1_" + name)
        try:
            fn(Doc(document))
        except Exception as exc:  # noqa: BLE001 - a crash in one case is that case's failure
            import traceback  # noqa: PLC0415
            traceback.print_exc()
            check("%s ran to the end" % name, False, "%s: %s" % (type(exc).__name__, exc))
        finally:
            for doc in list(FoamApp.listDocuments().values()):
                FoamApp.closeDocument(doc.Name)
        return fn
    return wrap


def bounds(sk):
    """x and y limits of the curves drawn."""
    box = Part.Compound([g.toShape() for g in sk.Geometry]).BoundBox
    return [box.XMin, box.XMax, box.YMin, box.YMax]


def near(a, b, tol=1e-4):
    return len(a) == len(b) and all(abs(x - y) <= tol for x, y in zip(a, b))


def state(sk):
    """All of a sketch a refusal must leave as it was."""
    return ([(type(g).__name__, [round(c, 9) for p in (g.value(g.FirstParameter), g.value(g.LastParameter))
                                 for c in (p.x, p.y)]) for g in sk.Geometry if hasattr(g, "FirstParameter")],
            [(c.Type, c.First, c.Second, round(c.Value, 9), c.Name, c.Driving) for c in sk.Constraints],
            [tuple(e) for e in sk.ExpressionEngine])


def refused(label, d, sk, words, operation, **params):
    before = state(sk)
    r = d.run(operation, sketch=sk.Name, **params)
    check(label, not r.succeeded and words in r.message and state(sk) == before, r.message)


# ------------------------------------------------------------------ F-4-2


def padded(d):
    sk = d.sketch("Plate")
    d.rectangle(sk, 40, 20)
    d.tie(sk, "distance", geometry=0, value=MM(40), name="wide")
    d.tie(sk, "distance", geometry=1, value=MM(20), name="high")
    solid = d.doc.addObject("Part::Extrusion", "Solid")
    solid.Base, solid.Dir, solid.Solid = sk, V(0, 0, 10), True
    d.doc.recompute()
    return sk, solid


@case("sizes")
def _sizes(d):
    sk = d.sketch("Loose")
    d.line(sk, (5, 0), (25, 0))
    sk.addGeometry(Part.Circle(V(0, 40, 0), V(0, 0, 1), 8), False)
    sk.addGeometry(Part.Ellipse(V(60, 0, 0), 10, 5), False)
    sk.exposeInternalGeometry(2)
    d.doc.recompute()
    for kind, geometry in (("distance", 0), ("radius", 1), ("diameter", 1), ("major_radius", 2)):
        for value in (0, -3, 1e-9):
            refused("4-2: ADD %s %g is refused" % (kind, value), d, sk, "too small", "CAD.SKETCH.CONSTRAINT.ADD",
                    constraint=kind, geometry=geometry, value=MM(value))
    refused("4-2: ADD distance_x 0 between the ends of a flat line is refused", d, sk, "too small",
            "CAD.SKETCH.CONSTRAINT.ADD", constraint="distance_x", geometry=0, point=1, other_geometry=0,
            other_point=2, value=MM(0))
    r = d.run("CAD.SKETCH.CONSTRAINT.ADD", sketch="Loose", constraint="distance_y", geometry=1, point=3, value=MM(0))
    check("4-2 control: distance_y 0 puts a centre on the axis", r.succeeded
          and abs(sk.Geometry[1].Center.y) < 1e-7, r.message)
    r = d.run("CAD.SKETCH.CONSTRAINT.ADD", sketch="Loose", constraint="radius", geometry=1, value=MM(0.001))
    check("4-2 control: a radius of 0.001 mm is a size", r.succeeded and near([sk.Geometry[1].Radius], [0.001], 1e-9),
          r.message)

    sk, solid = padded(d)
    check("4-2 control: the plate is a solid", near([solid.Shape.Volume], [8000], 1e-3))
    for value in (0, -4, 1e-9):
        refused("4-2: SET width %g is refused" % value, d, sk, "too small", "CAD.SKETCH.CONSTRAINT.SET",
                constraint="wide", value=MM(value))
    refused("4-2: SCALE by 1e-9 is refused", d, sk, "too small", "CAD.SKETCH.SCALE", geometry=[0, 1, 2, 3], factor=1e-9)
    check("4-2: the plate is as it was", near([solid.Shape.Volume], [8000], 1e-3))
    r = d.run("CAD.SKETCH.SCALE", sketch="Plate", geometry=[0, 1, 2, 3], factor=0.5)
    check("4-2 control: SCALE by 0.5", r.succeeded and near([solid.Shape.Volume], [2000], 1e-3), r.message)
    d.doc.undo()
    check("4-2 control: one Undo", near(bounds(sk), [0, 40, 0, 20]), bounds(sk))


# ------------------------------------------------------------------ F-4-3


@case("text")
def _text(d):
    def fresh(name, text):  # the same string written new, as the measure
        sk = d.sketch(name)
        r = d.run("CAD.SKETCH.TEXT", sketch=name, text=text, height=MM(10), position=P(3, 2))
        assert r.succeeded, r.message
        return sk

    def every(sk):
        return list(range(sk.GeometryCount))

    plain = {text: bounds(fresh("Plain" + text, text)) for text in ("AB", "ABC")}

    def turned(box):  # a quarter turn left about the origin
        return [-box[3], -box[2], box[0], box[1]]

    ways = (("MOVE", dict(delta=P(50, 20)), lambda b: [b[0] + 50, b[1] + 50, b[2] + 20, b[3] + 20]),
            ("ROTATE", dict(angle=DEG(90)), turned),
            ("SCALE", dict(factor=2), lambda b: [2 * v for v in b]))
    for tool, params, where in ways:
        sk = fresh("T" + tool, "AB")
        note = d.doc.getObject("T%s_Text1" % tool)
        r = d.run("CAD.SKETCH." + tool, sketch=sk.Name, geometry=every(sk), **params)
        check("4-3 control: %s takes the text along" % tool, r.succeeded and near(bounds(sk), where(plain["AB"])),
              (r.message, bounds(sk)))
        r = d.run("CAD.SKETCH.TEXT", sketch=sk.Name, edit=1, text="ABC")
        check("4-3: AB becomes ABC where %s put it" % tool, r.succeeded and near(bounds(sk), where(plain["ABC"])),
              (r.message, bounds(sk), where(plain["ABC"])))
        d.run("CAD.SKETCH.MOVE", sketch=sk.Name, geometry=every(sk), delta=P(7, 0))
        note.Text = "AB"
        want = where(plain["AB"])
        check("4-3: its Text property too, after %s and a move" % tool,
              near(bounds(sk), [want[0] + 7, want[1] + 7, want[2], want[3]]), bounds(sk))
        d.doc.recompute()

    # the window's own Move and Rotate write new curves without the text's mark and delete the old ones
    sk = fresh("TSTOCK", "AB")
    sk.addGeometry([Part.LineSegment(V(0, -5, 0), V(4, -9, 0))], False)
    old = list(range(sk.GeometryCount - 1))
    fresh_curves = []
    for index in old:
        g = sk.Geometry[index]
        points = [V(p.x + 50, p.y + 20, 0) for p in (g.getPoles() if hasattr(g, "getPoles") else (g.StartPoint, g.EndPoint))]
        if hasattr(g, "getPoles"):
            new = Part.BSplineCurve()
            new.buildFromPolesMultsKnots(points, g.getMultiplicities(), g.getKnots(), g.isPeriodic(), g.Degree, g.getWeights())
        else:
            new = Part.LineSegment(*points)
        fresh_curves.append(new)
    sk.addGeometry(fresh_curves, False)
    sk.delGeometries(old)
    d.doc.recompute()
    r = d.run("CAD.SKETCH.TEXT", sketch="TSTOCK", edit=1, text="ABC")
    line = [i for i, g in enumerate(sk.Geometry) if type(g).__name__ == "LineSegment" and near([g.StartPoint.y, g.EndPoint.y], [-5, -9])]
    check("4-3 control: the line beside the text stays", len(line) == 1, line)
    sk.delGeometries(line)
    d.doc.recompute()
    check("4-3: letters written new by the window's Move are found where they stand",
          r.succeeded and near(bounds(sk), [v + w for v, w in zip(plain["ABC"], (50, 50, 20, 20))]), (r.message, bounds(sk)))

    sk = d.doc.getObject("TMOVE")
    r = d.run("CAD.SKETCH.TEXT", sketch="TMOVE", edit=1, position=P(3, 2))
    check("4-3: a position that is given is the position", r.succeeded and near(bounds(sk), plain["AB"]),
          (r.message, bounds(sk)))
    before = json.loads(sk.FoamCADText)[0]
    r = d.run("CAD.SKETCH.TEXT", sketch="TMOVE", edit=1, text="ABC")
    after = json.loads(sk.FoamCADText)[0]
    check("4-3: a text that did not move keeps its exact numbers",
          all(before[k] == after[k] for k in ("position", "angle", "height", "tracking")), after)

    # undo of a move, then a reopened file
    d.run("CAD.SKETCH.MOVE", sketch="TMOVE", geometry=every(sk), delta=P(50, 20))
    d.doc.undo()
    r = d.run("CAD.SKETCH.TEXT", sketch="TMOVE", edit=1, text="AB")
    check("4-3: after Undo of the move the edit stays at the old place", r.succeeded and near(bounds(sk), plain["AB"]),
          bounds(sk))
    d.run("CAD.SKETCH.ROTATE", sketch="TMOVE", geometry=every(sk), angle=DEG(90))
    d.run("CAD.SKETCH.MOVE", sketch="TMOVE", geometry=every(sk), delta=P(50, 20))
    path = str(Path(tempfile.mkdtemp(prefix="l34_")) / "text.FCStd")
    d.doc.saveAs(path)
    FoamApp.closeDocument(d.doc.Name)
    d = Doc(FoamApp.openDocument(path))
    sk = d.doc.getObject("TMOVE")
    shifted = lambda b: [b[0] + 50, b[1] + 50, b[2] + 20, b[3] + 20]  # noqa: E731
    check("4-3 control: the reopened text stands where it was", near(bounds(sk), shifted(turned(plain["AB"]))),
          bounds(sk))
    r = d.run("CAD.SKETCH.TEXT", sketch="TMOVE", edit=1, text="ABC")
    check("4-3: turned and moved, saved and reopened, then edited",
          r.succeeded and near(bounds(sk), shifted(turned(plain["ABC"]))), (r.message, bounds(sk)))
    letters = sk.GeometryCount
    r = d.run("CAD.SKETCH.MOVE", sketch="TMOVE", geometry=[0], delta=P(0, 3))
    check("4-3 control: one curve of a letter can be moved", r.succeeded, r.message)
    r = d.run("CAD.SKETCH.TEXT", sketch="TMOVE", edit=1, text="ABC")
    check("4-3: letters pulled out of shape are written again, and that is said",
          r.succeeded and sk.GeometryCount == letters and any("shape" in w for w in r.warnings),
          (r.message, r.warnings))


# ------------------------------------------------------------------ F-4-4


ABOUT = {"x_axis": lambda p: (p[0], -p[1]), "y_axis": lambda p: (-p[0], p[1]), "origin": lambda p: (-p[0], -p[1])}


def places(sk, how=lambda p: p):
    """The end points and centres, each through *how*, sorted."""
    out = []
    for index, g in enumerate(sk.Geometry):
        for pos, name in ((1, "StartPoint"), (2, "EndPoint"), (3, "Center")):
            if hasattr(g, name):
                p = sk.getPoint(index, pos)
                out.append(tuple(round(v, 4) + 0.0 for v in how((p.x, p.y))))
    return sorted(out)


def flat(points):
    return [v for p in points for v in p]


def full(d, name):
    """Every kind of dimension, tied down: a plate with a slanted side, an arc, a hole and a centre line."""
    sk = d.sketch(name)
    Sk = __import__("Sketcher").Constraint
    seg = lambda a, b: Part.LineSegment(V(*a, 0), V(*b, 0))  # noqa: E731
    circle = Part.Circle(V(30, 15, 0), V(0, 0, 1), 5)
    sk.addGeometry([seg((10, 10), (30, 10)), Part.ArcOfCircle(circle, -math.pi / 2, math.pi / 2),
                    seg((30, 20), (15, 20)), seg((15, 20), (10, 10)), Part.Circle(V(20, 15, 0), V(0, 0, 1), 2)], False)
    sk.addGeometry([seg((20, 10), (20, 30)), Part.Point(V(20, 15, 0))], True)
    # from side 3 (downwards to the left) to side 0 (to the right)
    slant = math.atan2(10, 5)
    sk.addConstraint([
        Sk("Tangent", 0, 2, 1, 1), Sk("Tangent", 1, 2, 2, 1), Sk("Coincident", 2, 2, 3, 1),
        Sk("Coincident", 3, 2, 0, 1), Sk("Horizontal", 0), Sk("Radius", 1, 5.0),
        Sk("DistanceX", -1, 1, 0, 1, 10.0), Sk("DistanceY", 0, 1, 10.0), Sk("DistanceX", 0, 1, 0, 2, 20.0),
        Sk("Angle", 0, 1, 3, 2, slant),
        Sk("PointOnObject", 5, 1, 0), Sk("Vertical", 5), Sk("DistanceY", 5, 20.0),
        Sk("Symmetric", 0, 1, 0, 2, 5, 1), Sk("Coincident", 6, 1, 4, 3), Sk("PointOnObject", 6, 1, 5),
        Sk("Diameter", 4, 4.0), Sk("Distance", 6, 1, 0, 5.0), Sk("Horizontal", 2)])
    # the point on side 0 follows from Symmetric
    sk.delConstraint(10)
    names = {5: "round", 6: "left", 7: "low", 8: "wide", 9: "slant", 11: "mid", 15: "hole", 16: "up"}
    for index, said in names.items():
        sk.renameConstraint(index, said)
    d.doc.recompute()
    sk.setExpression("Constraints.up", "Constraints.wide / 4")
    sk.setExpression("Constraints.hole", "Constraints[5] * 0.8")
    d.doc.recompute()
    return sk


def told(sk):
    from foamcad.cad.sketch_edit import sketch_status  # noqa: PLC0415
    sk.solve()
    status = sketch_status(sk)
    return status.get("dof"), status.get("state")


@case("mirror")
def _mirror(d):
    base = told(full(d, "Full"))
    check("4-4 control: the source is held down", base[0] == 0, (base, state(d.doc.Full)))
    undo = d.doc.UndoCount
    r = d.run("CAD.SKETCH.MIRROR_SKETCH", sketch="Full", about="y_axis", name="Once")
    check("4-4 control: one undo step", r.succeeded and d.doc.UndoCount == undo + 1, (undo, d.doc.UndoCount))
    d.doc.undo()
    check("4-4 control: Undo takes the mirrored sketch away", d.doc.getObject("Once") is None)
    kinds = lambda s: sorted(c.Type for c in s.Constraints)  # noqa: E731
    for about, how in ABOUT.items():
        name, source = "M_" + about, "S_" + about
        sk = full(d, source)
        r = d.run("CAD.SKETCH.MIRROR_SKETCH", sketch=source, about=about, name=name)
        copy = d.doc.getObject(name)
        if copy is None:
            check("4-4: about %s" % about, False, r.message)
            continue
        said = payload(r, "sketch_mirror_sketch")
        check("4-4 control: about %s: the image of every point" % about, near(flat(places(copy)), flat(places(sk, how))),
              places(copy))
        check("4-4: about %s: every constraint is there and the count says so" % about,
              kinds(copy) == kinds(sk) and said.get("constraints_dropped") == 0,
              (kinds(copy), said.get("constraints_dropped"), r.warnings))
        check("4-4: about %s: as free as the source" % about, told(copy) == base, (told(copy), base))
        check("4-4: about %s: names and formulas" % about,
              sorted(c.Name for c in copy.Constraints) == sorted(c.Name for c in sk.Constraints)
              and sorted(e[1] for e in copy.ExpressionEngine) == sorted(e[1] for e in sk.ExpressionEngine),
              (copy.ExpressionEngine, sk.ExpressionEngine))
        for label, constraint, value in (("width", "wide", MM(28)), ("slant", "slant", DEG(55)), ("place", "left", MM(14)),
                                         ("height", "low", MM(6))):
            a = d.run("CAD.SKETCH.CONSTRAINT.SET", sketch=source, constraint=constraint, value=value)
            b = d.run("CAD.SKETCH.CONSTRAINT.SET", sketch=name, constraint=constraint, value=value)
            check("4-4: about %s: a new %s moves both alike" % (about, label),
                  a.succeeded and b.succeeded and near(flat(places(copy)), flat(places(sk, how))),
                  (a.message, b.message, places(copy), places(sk, how)))

    # a line's own angle, an ellipse with its axes, a reference dimension
    sk = d.sketch("Odd")
    d.line(sk, (5, 5), (25, 15))
    d.tie(sk, "angle", geometry=0, value=DEG(math.degrees(math.atan2(10, 20))), name="rise")
    sk.addGeometry(Part.Ellipse(V(60, 10, 0), 10, 5), False)
    sk.exposeInternalGeometry(1)
    d.tie(sk, "major_radius", geometry=1, value=MM(10), name="long")
    sk.setDriving(d.tie(sk, "distance", geometry=0, value=MM(math.hypot(20, 10)), name="told"), False)
    d.doc.recompute()
    for about, how in ABOUT.items():
        name = "O_" + about
        r = d.run("CAD.SKETCH.MIRROR_SKETCH", sketch="Odd", about=about, name=name)
        copy = d.doc.getObject(name)
        line = copy.Geometry[0]
        check("4-4: about %s: line at an angle and ellipse" % about,
              near(flat(places(copy)), flat(places(sk, how))) and told(copy) == told(sk)
              and len(copy.Constraints) == len(sk.Constraints)
              and [c.Driving for c in copy.Constraints if c.Name == "told"] == [False],
              (places(copy), places(sk, how), told(copy), told(sk), len(copy.Constraints), len(sk.Constraints)))
        r = d.run("CAD.SKETCH.CONSTRAINT.SET", sketch=name, constraint="rise", value=DEG(40))
        line = copy.Geometry[0]
        rise = math.degrees(math.atan2(abs(line.EndPoint.y - line.StartPoint.y), abs(line.EndPoint.x - line.StartPoint.x)))
        check("4-4: about %s: the angle still drives the line" % about, r.succeeded and near([rise], [40]),
              (r.message, rise))


@case("kinds")
def _kinds(d):
    """Each kind of constraint that has a side or a direction, alone: kept, and the mirrored curves do not move."""
    Sk = __import__("Sketcher").Constraint
    seg = lambda a, b: Part.LineSegment(V(*a, 0), V(*b, 0))  # noqa: E731
    arc = lambda c, r, a, b: Part.ArcOfCircle(Part.Circle(V(*c, 0), V(0, 0, 1), r), a, b)  # noqa: E731
    base = seg((5, 5), (25, 5))
    rise = seg((5, 5), (20, 15))
    oval = Part.ArcOfEllipse(Part.Ellipse(V(40, 10, 0), 8, 4), 0.3, 2.0)
    over = math.atan2(10, 15)
    rows = {
        "angle to the Y axis": ([rise], [Sk("Angle", 0, 1, -2, 1, math.pi / 2 - over)]),
        "angle to the X axis": ([rise], [Sk("Angle", -1, 1, 0, 1, over)]),
        "angle of two lines": ([base, rise], [Sk("Angle", 0, 1, 1, 1, over)]),
        "angle of two lines without ends": ([base, rise], [Sk("Angle", 0, 1, over)]),
        "angle of two lines at a point": ([base, rise, Part.Point(V(5, 5, 0))], [Sk("AngleViaPoint", 0, 1, 2, 1, over)]),
        "sweep of an arc": ([arc((20, 10), 6, 0.2, 1.7)], [Sk("Angle", 0, 1.5)]),
        "arc ends": ([arc((20, 10), 6, 0, math.pi / 2)], [Sk("DistanceX", 0, 1, 26.0), Sk("DistanceY", 0, 2, 16.0),
                                                         Sk("DistanceX", 0, 2, 0, 1, 6.0)]),
        "end of an elliptic arc": ([oval, seg((0, 0), (40 + 8 * math.cos(2.0), 10 + 4 * math.sin(2.0)))], [Sk("Coincident", 1, 2, 0, 2)]),
        "perpendicular at the ends": ([seg((5, 5), (25, 5)), seg((25, 5), (25, 20))], [Sk("Perpendicular", 0, 2, 1, 1)]),
        "end on a curve, tangent": ([arc((20, 10), 5, math.pi / 2, math.pi), seg((20, 15), (35, 15))],
                                    [Sk("Tangent", 1, 1, 0)]),
        "two arcs, tangent": ([arc((20, 10), 5, 0, math.pi / 2), arc((20, 20), 5, math.pi, 1.5 * math.pi)],
                              [Sk("Tangent", 0, 2, 1, 2)]),
        "parallel, equal, perpendicular": ([base, seg((5, 9), (25, 9)), seg((3, 3), (3, 23))],
                                           [Sk("Parallel", 0, 1), Sk("Equal", 0, 2), Sk("Perpendicular", 1, 2)]),
        "symmetric about the origin and an axis": ([seg((-6, -4), (6, 4)), seg((-9, 7), (9, 7))],
                                                   [Sk("Symmetric", 0, 1, 0, 2, -1, 1), Sk("Symmetric", 1, 1, 1, 2, -2)]),
        "an end on an axis, block": ([seg((0, 5), (9, 8)), base], [Sk("PointOnObject", 0, 1, -2), Sk("Block", 1)]),
    }
    for number, (label, (curves, ties)) in enumerate(rows.items()):
        sk = d.sketch("K%d" % number)
        sk.addGeometry(curves, False)
        before = places(sk)
        sk.addConstraint(ties)
        d.doc.recompute()
        free = told(sk)
        if not check("4-4 control: %s: the source stands" % label, near(flat(places(sk)), flat(before))
                     and sk.solve() == 0, (places(sk), before)):
            continue
        for about, how in ABOUT.items():
            name = "K%d_%s" % (number, about)
            r = d.run("CAD.SKETCH.MIRROR_SKETCH", sketch=sk.Name, about=about, name=name)
            copy = d.doc.getObject(name)
            check("4-4: %s, about %s" % (label, about), copy is not None and len(copy.Constraints) == len(ties)
                  and near(flat(places(copy)), flat(places(sk, how))) and told(copy) == free,
                  (r.message, r.warnings, copy and len(copy.Constraints), copy and places(copy), places(sk, how)))


# ------------------------------------------------------------------ F-4-5


@case("external")
def _external(d):
    box = d.doc.addObject("Part::Box", "Block")
    box.Length, box.Width, box.Height = 40, 20, 10
    d.doc.recompute()
    sk = d.sketch("On")
    r = d.run("CAD.SKETCH.CONVERT", sketch="On", source=["Block"], link=True)
    numbers = payload(r, "sketch_convert").get("external_geometry")
    count = len(sk.ExternalGeo) - 2
    check("4-5: the link answers with the numbers to use", r.succeeded and bool(numbers)
          and numbers == [-3 - i for i in range(count)], (r.message, numbers, count))
    lines = {}
    for i in range(count):
        g = sk.ExternalGeo[2 + i]
        if type(g).__name__ == "LineSegment":
            a, b = g.StartPoint, g.EndPoint
            if abs(a.y - 20) < 1e-6 and abs(b.y - 20) < 1e-6:
                lines["top"] = -3 - i
            if abs(a.x - 40) < 1e-6 and abs(b.x - 40) < 1e-6:
                lines["right"] = -3 - i
    check("4-5 control: two edges of the block are linked", len(lines) == 2, lines)
    li = d.line(sk, (5, 5), (30, 12))

    def tie(label, test, **params):
        r = d.run("CAD.SKETCH.CONSTRAINT.ADD", sketch="On", **params)
        check("4-5: %s" % label, r.succeeded and test(), (r.message, places(sk)))

    end = lambda: sk.getPoint(li, 2)  # noqa: E731
    start = lambda: sk.getPoint(li, 1)  # noqa: E731
    tie("point_on_object", lambda: abs(end().x - 40) < 1e-6, constraint="point_on_object", geometry=li, point=2,
        other_geometry=lines["right"])
    tie("parallel", lambda: abs(end().y - start().y) < 1e-6, constraint="parallel", geometry=li,
        other_geometry=lines["top"])
    corner = 1 if abs(sk.ExternalGeo[-lines["top"] - 1].StartPoint.x) < 1e-6 else 2
    tie("distance_y to a linked corner", lambda: abs(20 - start().y - 6) < 1e-6, constraint="distance_y", geometry=li,
        point=1, other_geometry=lines["top"], other_point=corner, value=MM(6))
    other = d.line(sk, (3, 3), (3, 8))
    tie("coincident", lambda: (sk.getPoint(other, 1) - V(0, 20, 0)).Length < 1e-6, constraint="coincident",
        geometry=other, point=1, other_geometry=lines["top"], other_point=corner)
    third = d.line(sk, (10, 2), (12, 9))
    fourth = d.line(sk, (60, 2), (61, 9))
    tie("symmetric about a linked edge", lambda: abs(sk.getPoint(third, 1).x + sk.getPoint(fourth, 1).x - 80) < 1e-6,
        constraint="symmetric", geometry=third, point=1, other_geometry=fourth, other_point=1,
        about_geometry=lines["right"])
    box.Width = 26
    d.doc.recompute()
    check("4-5: the sketch follows the block", abs(sk.getPoint(other, 1).y - 26) < 1e-6 and abs(start().y - 20) < 1e-6,
          places(sk))
    refused("4-5: a number that is linked to nothing is refused", d, sk, "external", "CAD.SKETCH.CONSTRAINT.ADD",
            constraint="parallel", geometry=li, other_geometry=-3 - count)
    refused("4-5 control: the axes keep their rules", d, sk, "outside", "CAD.SKETCH.CONSTRAINT.ADD",
            constraint="equal", geometry=li, other_geometry=-1)

    r = d.run("CAD.SKETCH.MIRROR_SKETCH", sketch="On", about="y_axis", name="OnM")
    copy = d.doc.getObject("OnM")
    lost = sum(1 for c in sk.Constraints if any(-2000 < i <= -3 for i in (c.First, c.Second, c.Third)))
    said = payload(r, "sketch_mirror_sketch").get("constraints_dropped")
    check("4-4: constraints on linked geometry are not mirrored, counted and said",
          r.succeeded and said == lost == len(sk.Constraints) - len(copy.Constraints)
          and (not lost or any(str(lost) in w for w in r.warnings)),
          (r.message, said, lost, len(copy.Constraints), r.warnings))


# ------------------------------------------------------------------ F-4-7


@case("join")
def _join(d):
    sk = d.sketch("Gap")
    d.line(sk, (0, 0), (10, 0))
    d.line(sk, (20, 0), (20, 10))
    d.line(sk, (10, 0), (20, 0))
    refused("4-7: ends 10 mm apart are not joined", d, sk, "10 mm apart", "CAD.SKETCH.JOIN", geometry=[0, 1])
    refused("4-7: the far ends of touching lines, when named", d, sk, "apart", "CAD.SKETCH.JOIN", geometry=[0, 2],
            points=[1, 2])
    r = d.run("CAD.SKETCH.JOIN", sketch="Gap", geometry=[0, 2])
    kinds = sorted(type(g).__name__ for i, g in enumerate(sk.Geometry) if not sk.getConstruction(i))
    check("4-7 control: ends that meet are joined", r.succeeded and kinds == ["BSplineCurve", "LineSegment"],
          (r.message, kinds))
    d.doc.undo()
    check("4-7 control: one Undo", sk.GeometryCount == 3)


print("p38_l34_sketch_check: %d pass / %d fail" % (passed, len(failed)), flush=True)
if failed:
    raise RuntimeError("; ".join(failed))
