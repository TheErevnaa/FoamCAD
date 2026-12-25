# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-037 lane C1, headless: sketch commands do what they were asked and say what they did.

Every step goes through the facade on a real sketch and is judged against numbers written out here.

- BUG-4827 Extend on an arc takes a length along the arc; a full turn is refused;
- BUG-4828 a sketch text edited after save, close and reopen is replaced, not drawn over; a text from an older
  version (which recorded only geometry tags) is refused with nothing changed;
- BUG-4830 the offset of a turned arc ends at the turned arc's own angles;
- BUG-4843 Rotate and Scale in place keep a dimension's name, formula, reference state and label place;
- BUG-4844 a second linked circular pattern in one sketch works, each with its own step angle;
- BUG-4845 Carbon Copy from a face looking the other way lands in place, as in the window;
- BUG-4857 Extend, Move and Corner Trim refuse what a constraint holds, name it and change nothing;
- BUG-4866 Lock reports both dimensions; Offset keeps construction; deletions report what went and what moved.

Run: python Distribution/run_checks.py --only bug4827_sketch_command_results_check.py --no-units --no-native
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


def arc(sk, centre, radius, first, last):
    circle = Part.Circle(V(centre[0], centre[1], 0), V(0, 0, 1), radius)
    index = sk.addGeometry(Part.ArcOfCircle(circle, math.radians(first), math.radians(last)), False)
    sk.Document.recompute()
    return index


def angle_of(point, centre):
    return math.degrees(math.atan2(point.y - centre.y, point.x - centre.x)) % 360.0


def ends(geometry):
    """The two end angles about the centre, sorted."""
    return sorted(round((angle_of(p, geometry.Center) + 1e-7) % 360.0, 5) for p in (geometry.StartPoint, geometry.EndPoint))


def same(a, b, tol=1e-5):
    return len(a) == len(b) and all(abs(x - y) <= tol for x, y in zip(a, b))


def shape_of(sk):
    return [(type(g).__name__, [round(c, 6) for p in (g.value(g.FirstParameter), g.value(g.LastParameter))
                                for c in (p.x, p.y)]) for g in sk.Geometry]


def constraints_of(sk):
    return [(c.Type, c.First, c.Second, round(c.Value, 9), c.Name, c.Driving) for c in sk.Constraints]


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


# ------------------------------------------------------------------ BUG-4827


@case("extend")
def _extend(d):
    sk = d.sketch("Arcs")
    a = arc(sk, (0, 0), 20, 0, 90)
    r = d.run("CAD.SKETCH.EXTEND", sketch=sk.Name, geometry=a, end=2, length=MM(5))
    want = 90 + math.degrees(5 / 20)
    check("4827: an R20 arc of 90 deg extended 5 mm at its end stops at %.4f deg" % want,
          r.succeeded and same(ends(sk.Geometry[a]), [0, want]), (r.message, ends(sk.Geometry[a])))
    r = d.run("CAD.SKETCH.EXTEND", sketch=sk.Name, geometry=a, end=1, length=MM(5))
    check("4827: 5 mm at its start", r.succeeded and same(ends(sk.Geometry[a]), [want, 360 - math.degrees(0.25)]),
          (r.message, ends(sk.Geometry[a])))
    r = d.run("CAD.SKETCH.EXTEND", sketch=sk.Name, geometry=a, end=1, length=MM(-10))
    check("4827: a negative length shortens", r.succeeded and same(ends(sk.Geometry[a]),
                                                                  [math.degrees(0.25), want]),
          (r.message, ends(sk.Geometry[a])))
    d.doc.undo()
    check("4827: one Undo takes the last length back", same(ends(sk.Geometry[a]), [want, 360 - math.degrees(0.25)]),
          ends(sk.Geometry[a]))
    d.doc.redo()
    before = shape_of(sk)
    r = d.run("CAD.SKETCH.EXTEND", sketch=sk.Name, geometry=a, end=2, length=MM(200))
    check("4827: a full turn or more is refused, the arc unchanged",
          not r.succeeded and "turn" in r.message and shape_of(sk) == before, r.message)
    r = d.run("CAD.SKETCH.EXTEND", sketch=sk.Name, geometry=a, end=2, length=MM(-100))
    check("4827: shortening by more than the arc is refused, the arc unchanged",
          not r.succeeded and shape_of(sk) == before, r.message)
    li = d.line(sk, (0, 50), (40, 50))
    r = d.run("CAD.SKETCH.EXTEND", sketch=sk.Name, geometry=li, end=2, length=MM(5))
    check("4827: a line still grows by the length", r.succeeded and abs(sk.Geometry[li].EndPoint.x - 45) < 1e-6,
          (r.message, sk.Geometry[li].EndPoint))


# ------------------------------------------------------------------ BUG-4830


@case("offset")
def _offset(d):
    sk = d.sketch("Turned")
    a = arc(sk, (5, 5), 20, 10, 80)
    r = d.run("CAD.SKETCH.ROTATE", sketch=sk.Name, geometry=[a], angle=DEG(30), centre=P(0, 0))
    turned = payload(r, "sketch_rotate")["created"][0]
    check("4830: the arc turned by 30 deg", r.succeeded and same(ends(sk.Geometry[turned]), [40, 110]),
          (r.message, ends(sk.Geometry[turned])))
    r = d.run("CAD.SKETCH.OFFSET", sketch=sk.Name, geometry=[turned], distance=MM(2))
    new = sk.Geometry[-1]
    check("4830: its offset has the same end angles", r.succeeded and abs(new.Radius - 22) < 1e-6
          and same(ends(new), [40, 110]), (r.message, ends(new)))
    mid = new.value((new.FirstParameter + new.LastParameter) / 2)
    check("4830: and is the same side of the circle", abs(angle_of(mid, new.Center) - 75) < 1e-5,
          angle_of(mid, new.Center))
    r = d.run("CAD.SKETCH.OFFSET", sketch=sk.Name, geometry=[turned], distance=MM(3), cap="round")
    made = [sk.Geometry[i] for i in payload(r, "sketch_offset").get("created", [])]
    radii = sorted(round(g.Radius, 6) for g in made)
    longs = {big: [a for g in made if abs(g.Radius - big) < 1e-6 for a in ends(g)] for big in (17, 23)}
    check("4830: the round-capped slot round it: R3 ends, R17 and R23 sides from 40 to 110 deg",  # the kernel may
          r.succeeded and set(radii) == {3, 17, 23}                                          # cut a side in two
          and all(same([min(a), max(a)], [40, 110]) for a in longs.values()), (r.message, radii, longs))

    chain = d.sketch("Chain")
    a = arc(chain, (0, 0), 20, 0, 90)
    li = d.line(chain, (20, 0), (20, -30))
    r = d.run("CAD.SKETCH.ROTATE", sketch=chain.Name, geometry=[a, li], angle=DEG(30), centre=P(0, 0))
    created = payload(r, "sketch_rotate")["created"]
    r = d.run("CAD.SKETCH.OFFSET", sketch=chain.Name, geometry=created, distance=MM(2))
    arcs = [chain.Geometry[i] for i in payload(r, "sketch_offset").get("created", [])
            if type(chain.Geometry[i]).__name__ == "ArcOfCircle"]
    check("4830: a turned arc in a chain with a line", r.succeeded and len(arcs) == 1 and same(ends(arcs[0]), [30, 120]),
          (r.message, [ends(g) for g in arcs]))

    # the suspected half: an arc brought in by Convert Entities (built through three points)
    box = d.doc.addObject("Part::Feature", "Rounded")
    block = Part.makeBox(40, 30, 10)
    box.Shape = block.makeFillet(8, [e for e in block.Edges if abs(e.tangentAt(e.FirstParameter).z) > 0.9])
    d.doc.recompute()
    con = d.sketch("Converted")
    edge = next(i for i, e in enumerate(box.Shape.Edges, 1) if type(e.Curve).__name__ == "Circle"
                and e.CenterOfMass.z < 1e-6 and e.CenterOfMass.x < 10 and e.CenterOfMass.y > 20)
    r = d.run("CAD.SKETCH.CONVERT", sketch=con.Name, source=["Rounded.Edge%d" % edge])
    check("4830: Convert Entities brings a corner arc in", r.succeeded and con.GeometryCount >= 1, r.message)
    index = con.GeometryCount - 1
    r = d.run("CAD.SKETCH.OFFSET", sketch=con.Name, geometry=[index], distance=MM(2))
    new = con.Geometry[-1]
    check("4830: the offset of a converted arc has its end angles", r.succeeded and same(ends(new), [90, 180])
          and same(ends(con.Geometry[index]), [90, 180]), (r.message, ends(new)))


# ------------------------------------------------------------------ BUG-4843


@case("rotate_scale")
def _rotate_scale(d):
    def fixture(name):
        sk = d.sketch(name)
        d.rectangle(sk, 40, 20)
        width = d.tie(sk, "distance", geometry=0, value=MM(40), name="width")
        ref = d.tie(sk, "distance", geometry=2, value=MM(40))
        return sk, width, ref

    sk = d.sketch("Named")
    d.rectangle(sk, 40, 20)
    width = d.tie(sk, "distance", geometry=0, value=MM(40), name="width")
    high = d.tie(sk, "distance", geometry=1, value=MM(20), name="height")
    sk.setExpression("Constraints.height", "Constraints.width / 2")
    ref = sk.addConstraint(__import__("Sketcher").Constraint("Distance", 0, 1, 2, 1, 44.72135955))
    sk.setDriving(ref, False)
    sk.setLabelDistance(width, 7.5)
    sk.setLabelPosition(width, 3.25)
    box = d.doc.addObject("Part::Box", "Follower")
    box.setExpression("Length", "Named.Constraints.width")
    d.doc.recompute()
    check("4843: the fixture holds", abs(box.Length.Value - 40) < 1e-6 and not sk.Constraints[ref].Driving
          and high != width, sk.Constraints[ref].Value)

    def by_name():
        return {c.Name: c for c in sk.Constraints if c.Name}

    r = d.run("CAD.SKETCH.ROTATE", sketch=sk.Name, geometry=[0, 1, 2, 3], angle=DEG(30))
    said = payload(r, "sketch_rotate")
    check("4843: Rotate 30 deg: width and height keep their names", r.succeeded and set(by_name()) == {"width", "height"},
          (r.message, sorted(by_name())))
    check("4843: Rotate: the reference dimension is still a reference",
          sum(not c.Driving for c in sk.Constraints if c.Type == "Distance") == 1,
          [(c.Type, c.Name, c.Driving) for c in sk.Constraints])
    kept = by_name().get("width")
    check("4843: Rotate: the label stays where it was", kept is not None and abs(kept.LabelDistance - 7.5) < 1e-6
          and abs(kept.LabelPosition - 3.25) < 1e-6, kept and (kept.LabelDistance, kept.LabelPosition))
    check("4843: Rotate: the height still follows its formula",
          any("height" in path and "width" in text for path, text in sk.ExpressionEngine), sk.ExpressionEngine)
    check("4843: Rotate: created names the turned curves", r.succeeded and said["created"] == [0, 1, 2, 3]
          and same([angle_of(sk.Geometry[0].EndPoint, sk.Geometry[0].StartPoint)], [30]), said.get("created"))
    r = d.run("CAD.SKETCH.CONSTRAINT.SET", sketch=sk.Name, constraint="width", value=MM(60))
    d.doc.recompute()
    check("4843: Rotate: the box and the height follow width = 60", r.succeeded and abs(box.Length.Value - 60) < 1e-6
          and abs(sk.Geometry[1].length() - 30) < 1e-6, (r.message, box.Length.Value, sk.Geometry[1].length()))
    r = d.run("CAD.SKETCH.SCALE", sketch=sk.Name, geometry=[0, 1, 2, 3], factor=2.0)
    d.doc.recompute()
    names = by_name()
    check("4843: Scale 2: width is 120 by the same name, height 60 by its formula",
          r.succeeded and set(names) == {"width", "height"} and abs(names["width"].Value - 120) < 1e-6
          and abs(sk.Geometry[1].length() - 60) < 1e-6 and any("height" in p for p, _t in sk.ExpressionEngine),
          (r.message, {n: c.Value for n, c in names.items()}, sk.ExpressionEngine))
    check("4843: Scale: the reference is still a reference and reads the scaled size",
          [round(c.Value, 4) for c in sk.Constraints if not c.Driving] == [round(math.hypot(120, 60), 4)],
          [(c.Type, c.Value) for c in sk.Constraints if not c.Driving])
    undo = d.doc.UndoCount
    d.doc.undo()
    d.doc.recompute()
    check("4843: one Undo takes the scale back", undo and abs(by_name()["width"].Value - 60) < 1e-6
          and abs(sk.Geometry[0].length() - 60) < 1e-6, by_name()["width"].Value)
    r = d.run("CAD.SKETCH.ROTATE", sketch=sk.Name, geometry=[0, 1, 2, 3], angle=DEG(90), centre=P(200, 0), copy=True)
    check("4843: a turned copy adds no second width", r.succeeded
          and [c.Name for c in sk.Constraints if c.Name] == ["width", "height"],
          (r.message, [c.Name for c in sk.Constraints if c.Name]))

    ell = d.sketch("Ellipse")
    d.run("CAD.SKETCH.GEOMETRY.CREATE", sketch=ell.Name, geometry="ellipse", center=P(0, 0), major_radius=MM(10),
          minor_radius=MM(5))
    li = d.line(ell, (30, 0), (40, 0))
    r = d.run("CAD.SKETCH.ROTATE", sketch=ell.Name, geometry=[0, li], angle=DEG(90))
    kinds = [type(ell.Geometry[i]).__name__ for i in payload(r, "sketch_rotate").get("created", ()) if
             i < ell.GeometryCount]
    check("4843: created is right for an ellipse whose axes go with it", r.succeeded
          and kinds == ["Ellipse", "LineSegment"], (r.message, payload(r, "sketch_rotate").get("created"), kinds))


# ------------------------------------------------------------------ BUG-4844


@case("polar")
def _polar(d):
    sk = d.sketch("Polar")
    for x in (20, 60):
        r = d.run("CAD.SKETCH.GEOMETRY.CREATE", sketch=sk.Name, geometry="circle", center=P(x, 0), radius=MM(3))
        assert r.succeeded, r.message
    first = d.run("CAD.SKETCH.PATTERN.CIRCULAR", sketch=sk.Name, geometry=[0], count=4, angle=DEG(90), parametric=True)
    second = d.run("CAD.SKETCH.PATTERN.CIRCULAR", sketch=sk.Name, geometry=[1], count=3, angle=DEG(60), parametric=True)
    names = [payload(r, "sketch_pattern_circular").get("step_constraint") for r in (first, second)]
    check("4844: two linked circular patterns in one sketch", first.succeeded and second.succeeded
          and names[0] == "PolarStep" and names[1] and names[1] != names[0], (second.message, names))
    if not second.succeeded:
        return

    def far():
        """The largest angle of a pattern circle, inner ring and outer ring."""
        rings = {20: [], 60: []}
        for g in sk.Geometry:
            if type(g).__name__ == "Circle":
                rings[min(rings, key=lambda r: abs(r - g.Center.Length))].append((angle_of(g.Center, V(0, 0, 0)) + 1e-7) % 360)
        return [round(max(v), 4) for v in rings.values()]

    before = far()
    r = d.run("CAD.SKETCH.CONSTRAINT.SET", sketch=sk.Name, constraint=names[1], value=DEG(20))
    check("4844: the second step angle moves only its own ring", r.succeeded and same(before, [90, 60], 1e-3)
          and same(far(), [90, 40], 1e-3), (r.message, before, far()))
    r = d.run("CAD.SKETCH.CONSTRAINT.SET", sketch=sk.Name, constraint=names[0], value=DEG(25))
    check("4844: the first step angle moves only its own ring", r.succeeded and same(far(), [75, 40], 1e-3),
          (r.message, far()))
    li = d.sketch("Plain")
    d.line(li, (10, 0), (20, 0))
    d.tie(li, "horizontal", geometry=0)
    r = d.run("CAD.SKETCH.PATTERN.CIRCULAR", sketch=li.Name, geometry=[0], count=4)
    check("4844: an unlinked pattern says how many constraints it left out (Horizontal, 3 copies)",
          r.succeeded and payload(r, "sketch_pattern_circular").get("constraints_dropped") == 3,
          payload(r, "sketch_pattern_circular"))


# ------------------------------------------------------------------ BUG-4845


@case("carbon")
def _carbon(d):
    ell = [(0, 0), (30, 0), (30, 10), (10, 10), (10, 25), (0, 25)]
    top = d.doc.addObject("Sketcher::SketchObject", "Top")
    top.Placement = FoamApp.Placement(V(0, 0, 10), FoamApp.Rotation())
    top.addGeometry([Part.LineSegment(V(*a, 0), V(*b, 0)) for a, b in zip(ell, ell[1:] + ell[:1])], False)

    def target(name, base, rotation):
        sk = d.doc.addObject("Sketcher::SketchObject", name)
        sk.Placement = FoamApp.Placement(V(*base), rotation)
        d.doc.recompute()
        return sk

    def world(sk):
        return sorted((round(p.x, 5) + 0.0, round(p.y, 5) + 0.0) for g in sk.Geometry
                      for p in [sk.Placement.multVec(g.StartPoint)])

    down = FoamApp.Rotation(V(1, 0, 0), 180)
    window = target("Window", (0, 0, 0), down)   # what the window's tool does, by the same Sketcher call
    window.setAllowUnaligned(False)
    window.carbonCopy("Top", False)
    bottom = target("Bottom", (0, 0, 0), down)
    r = d.run("CAD.SKETCH.CARBON_COPY", sketch=bottom.Name, source="Top")
    check("4845: the L on the top face lands in place on the bottom sketch, as in the window",
          r.succeeded and world(bottom) == world(top) == world(window), (r.message, world(bottom), world(window)))
    turned = target("TurnedAxes", (0, 0, 0), FoamApp.Rotation(V(0, 0, 1), 30))
    r = d.run("CAD.SKETCH.CARBON_COPY", sketch=turned.Name, source="Top")
    check("4845: turned axes are refused with the reason and the way round it",
          not r.succeeded and "turned" in r.message and "unaligned" in r.message and turned.GeometryCount == 0, r.message)
    r = d.run("CAD.SKETCH.CARBON_COPY", sketch=turned.Name, source="Top", unaligned=True)
    check("4845: unaligned: true copies there", r.succeeded and turned.GeometryCount == 6, r.message)
    shifted = target("Shifted", (50, 0, 0), FoamApp.Rotation())
    r = d.run("CAD.SKETCH.CARBON_COPY", sketch=shifted.Name, source="Top")
    check("4845: a shifted origin is refused with the reason", not r.succeeded and "origin" in r.message
          and shifted.GeometryCount == 0, r.message)
    window.deleteAllGeometry()
    r = d.run("CAD.SKETCH.CARBON_COPY", sketch=window.Name, source="Top", unaligned=True)
    check("4845: unaligned: true works after the window's tool was used on the sketch",
          r.succeeded and window.GeometryCount == 6, r.message)


# ------------------------------------------------------------------ BUG-4857


@case("held")
def _held(d):
    def held(name):
        sk = d.sketch(name)
        d.line(sk, (0, 0), (40, 0))
        d.tie(sk, "distance", geometry=0, value=MM(40), name="len")
        return sk

    sk = held("ExtendHeld")
    before = shape_of(sk)
    r = d.run("CAD.SKETCH.EXTEND", sketch=sk.Name, geometry=0, end=2, length=MM(5))
    check("4857: Extend of a line with a 40 mm dimension is refused, names it, changes nothing",
          not r.succeeded and "len" in r.message and shape_of(sk) == before, (r.message, shape_of(sk)))
    a = d.sketch("ArcHeld")
    arc(a, (0, 0), 20, 0, 90)
    d.line(a, (0, 20), (0, 40))
    d.tie(a, "coincident", geometry=0, point=2, other_geometry=1, other_point=1)
    d.tie(a, "block", geometry=1)
    before = shape_of(a)
    r = d.run("CAD.SKETCH.EXTEND", sketch=a.Name, geometry=0, end=2, length=MM(5))
    check("4857: Extend of an arc joined to a locked line is refused, names the joint, changes nothing",
          not r.succeeded and "Coincident" in r.message and shape_of(a) == before, (r.message, before, shape_of(a)))
    a = d.sketch("ArcJoined")
    arc(a, (0, 0), 20, 0, 90)
    d.line(a, (0, 20), (0, 40))
    d.tie(a, "coincident", geometry=0, point=2, other_geometry=1, other_point=1)
    r = d.run("CAD.SKETCH.EXTEND", sketch=a.Name, geometry=0, end=2, length=MM(5))
    want = 90 + math.degrees(0.25)
    check("4857: an arc joined to a free line extends and the line's end goes with it", r.succeeded
          and same(ends(a.Geometry[0]), [0, want]) and abs(a.Geometry[0].Radius - 20) < 1e-5
          and same([angle_of(a.Geometry[1].StartPoint, V(0, 0, 0))], [want]), (r.message, shape_of(a)))
    sk = d.sketch("ExtendFree")
    d.line(sk, (0, 0), (40, 0))
    d.tie(sk, "horizontal", geometry=0)
    r = d.run("CAD.SKETCH.EXTEND", sketch=sk.Name, geometry=0, end=2, length=MM(5))
    check("4857: a horizontal line still extends", r.succeeded and abs(sk.Geometry[0].length() - 45) < 1e-6, r.message)

    sk = d.sketch("MoveHeld")
    d.line(sk, (10, 0), (40, 0))
    d.tie(sk, "lock", geometry=0, point=1)
    before = shape_of(sk)
    r = d.run("CAD.SKETCH.MOVE", sketch=sk.Name, geometry=[0], delta=P(0, 10))
    check("4857: Move of a line with a locked end is refused, names what holds it, changes nothing",
          not r.succeeded and "Distance" in r.message and shape_of(sk) == before, (r.message, shape_of(sk)))
    d.line(sk, (0, 50), (40, 50))
    d.tie(sk, "block", geometry=1)
    before = shape_of(sk)
    r = d.run("CAD.SKETCH.MOVE", sketch=sk.Name, geometry=[1], delta=P(0, 10))
    check("4857: Move of a blocked line is refused, names the Block, changes nothing",
          not r.succeeded and "Block" in r.message and shape_of(sk) == before, (r.message, shape_of(sk)))
    sk = d.sketch("MoveWhole")
    d.rectangle(sk, 40, 20)
    d.tie(sk, "distance", geometry=0, value=MM(40))
    r = d.run("CAD.SKETCH.MOVE", sketch=sk.Name, geometry=[0, 1, 2, 3], delta=P(7, 10))
    low = sk.Shape.BoundBox
    check("4857: a whole sized rectangle still moves", r.succeeded and same([low.XMin, low.YMin], [7, 10]),
          (r.message, low))
    d.doc.undo()
    d.doc.recompute()
    low = sk.Shape.BoundBox
    check("4857: one Undo takes the move back", same([low.XMin, low.YMin], [0, 0]), low)

    sk = d.sketch("MoveJoined")
    for ends_ in (((0, 0), (8, 0)), ((10, 2), (10, 10)), ((8, 0), (10, 2))):
        d.line(sk, *ends_)
    d.tie(sk, "coincident", geometry=0, point=2, other_geometry=2, other_point=1)
    d.tie(sk, "coincident", geometry=1, point=1, other_geometry=2, other_point=2)
    r = d.run("CAD.SKETCH.MOVE", sketch=sk.Name, geometry=[0], delta=P(1, 5))
    check("4857: a line joined to a free one moves whole and the free one follows", r.succeeded
          and shape_of(sk)[0] == ("LineSegment", [1, 5, 9, 5]) and shape_of(sk)[2][1][:2] == [9, 5],
          (r.message, shape_of(sk)))

    sk = d.sketch("TrimHeld")
    d.line(sk, (0, 0), (40, 0))
    d.line(sk, (30, -10), (30, 20))
    d.tie(sk, "distance", geometry=0, value=MM(40), name="keep")
    before = shape_of(sk)
    r = d.run("CAD.SKETCH.CORNER_TRIM", sketch=sk.Name, geometry=[0, 1], points=[P(5, 0), P(30, 15)])
    check("4857: Corner Trim of a sized line is refused, names it, changes nothing",
          not r.succeeded and "keep" in r.message and shape_of(sk) == before, (r.message, shape_of(sk)))
    sk = d.sketch("TrimFree")
    d.line(sk, (0, 0), (40, 0))
    d.line(sk, (30, -10), (30, 20))
    r = d.run("CAD.SKETCH.CORNER_TRIM", sketch=sk.Name, geometry=[0, 1], points=[P(5, 0), P(30, 15)])
    check("4857: a free corner is still trimmed", r.succeeded and shape_of(sk) == [
        ("LineSegment", [0, 0, 30, 0]), ("LineSegment", [30, 0, 30, 20])], (r.message, shape_of(sk)))


# ------------------------------------------------------------------ BUG-4866


@case("reports")
def _reports(d):
    sk = d.sketch("Lock")
    d.line(sk, (5, 6), (40, 0))
    r = d.run("CAD.SKETCH.CONSTRAINT.ADD", sketch=sk.Name, constraint="lock", geometry=0, point=1)
    said = payload(r, "sketch_constraint")
    check("4866: Lock reports both dimensions", r.succeeded and said.get("constraint_indices") == [0, 1]
          and said.get("constraint_index") == 1, said)
    r = d.run("CAD.SKETCH.CONSTRUCTION", sketch=sk.Name, geometry=[0], construction=True)
    r = d.run("CAD.SKETCH.OFFSET", sketch=sk.Name, geometry=[0], distance=MM(4))
    new = payload(r, "sketch_offset").get("created", [0])
    check("4866: the offset of a construction line is construction", r.succeeded and new != [0]
          and all(sk.getConstruction(i) for i in new), r.message)
    d.run("CAD.SKETCH.CONSTRUCTION", sketch=sk.Name, geometry=[0], construction=False)
    r = d.run("CAD.SKETCH.OFFSET", sketch=sk.Name, geometry=[0], distance=MM(8))
    check("4866: the offset of a normal line is normal", r.succeeded and not sk.getConstruction(sk.GeometryCount - 1),
          r.message)

    def cross(name):
        one = d.sketch(name)
        d.line(one, (0, 0), (40, 0))
        d.line(one, (10, -10), (10, 10))
        d.line(one, (30, -10), (30, 10))
        d.tie(one, "distance", geometry=0, value=MM(40), name="gone")
        d.tie(one, "vertical", geometry=2)
        return one

    sk = cross("Delete")
    r = d.run("CAD.SKETCH.GEOMETRY.DELETE", sketch=sk.Name, geometry=[0])
    said = payload(r, "sketch_geometry_deleted")
    check("4866: Delete says which constraint went and the new numbers",
          [c.get("name") for c in said.get("removed_constraints", ())] == ["gone"]
          and said.get("geometry_map") == {"0": None, "1": 0, "2": 1}, said)
    sk = cross("Trim")
    r = d.run("CAD.SKETCH.TRIM", sketch=sk.Name, geometry=0, point=P(35, 0))
    said = payload(r, "sketch_trim")
    check("4866: Trim says the length dimension went", r.succeeded
          and "gone" in [c.get("name") for c in said.get("removed_constraints", ())]
          and said.get("geometry_map") == {}, (r.message, said))
    sk = d.sketch("TrimWhole")
    d.line(sk, (0, 0), (5, 0))
    d.line(sk, (0, 20), (5, 20))
    r = d.run("CAD.SKETCH.TRIM", sketch=sk.Name, geometry=0, point=P(2, 0))
    said = payload(r, "sketch_trim")
    check("4866: Trim of a loose curve says it went and what moved up", r.succeeded
          and said.get("geometry_map") == {"0": None, "1": 0}, (r.message, said))
    sk = cross("Split")
    r = d.run("CAD.SKETCH.SPLIT", sketch=sk.Name, geometry=0, point=P(20, 0))
    said = payload(r, "sketch_split")
    check("4866: Split says the length dimension went", r.succeeded
          and "gone" in [c.get("name") for c in said.get("removed_constraints", ())], (r.message, said))
    sk = d.sketch("Fillet")
    d.line(sk, (0, 0), (40, 0))
    d.line(sk, (0, 0), (0, 40))
    d.tie(sk, "coincident", geometry=0, point=1, other_geometry=1, other_point=1)
    r = d.run("CAD.SKETCH.FILLET", sketch=sk.Name, corners=[[0, 1]], radius=MM(5))
    said = payload(r, "sketch_fillet")
    check("4866: Fillet says the corner's joint went", r.succeeded
          and [c.get("type") for c in said.get("removed_constraints", ())] == ["Coincident"]
          and said.get("geometry_map") == {}, (r.message, said))
    sk = cross("Replace")
    r = d.run("CAD.SKETCH.GEOMETRY.REPLACE", sketch=sk.Name, geometry=[0],
              items=[{"geometry": "line", "start": P(0, 1), "end": P(40, 1)}])
    said = payload(r, "sketch_geometry_replaced")
    check("4866: Replace says which constraint went and the new numbers", r.succeeded
          and [c.get("name") for c in said.get("removed_constraints", ())] == ["gone"]
          and said.get("geometry_map") == {"0": None, "1": 0, "2": 1}, (r.message, said))


# ------------------------------------------------------------------ BUG-4828


@case("text")
def _text(d):
    folder = tempfile.mkdtemp(prefix="c1_text_")

    def reopened(document, name):
        path = str(Path(folder) / (name + ".FCStd"))
        document.saveAs(path)
        FoamApp.closeDocument(document.Name)
        return Doc(FoamApp.openDocument(path))

    fresh = d.sketch("Fresh")
    r = d.run("CAD.SKETCH.TEXT", sketch="Fresh", text="CD", height=MM(10))
    assert r.succeeded, r.message
    d.line(fresh, (0, -20), (30, -20))
    want = fresh.GeometryCount
    sk = d.sketch("Words")
    d.line(sk, (0, -20), (30, -20))
    r = d.run("CAD.SKETCH.TEXT", sketch="Words", text="AB", height=MM(10))
    assert r.succeeded, r.message
    print("letters:", [[type(e).__name__ for e in g.getExtensions()] for g in sk.Geometry[1:3]], flush=True)
    d = reopened(d.doc, "words")
    sk = d.doc.getObject("Words")
    r = d.run("CAD.SKETCH.TEXT", sketch="Words", edit=1, text="CD")
    check("4828: AB saved, reopened, changed to CD: only CD and the line", r.succeeded and sk.GeometryCount == want
          and any(abs(g.StartPoint.y + 20) < 1e-6 for g in sk.Geometry), (r.message, sk.GeometryCount, want))
    note = d.doc.getObject("Words_Text1")
    note.Text = "E"
    d.doc.recompute()
    count = sk.GeometryCount
    check("4828: the SketchText property replaces the letters after reopening too", count < want, count)
    d = reopened(d.doc, "words2")
    sk = d.doc.getObject("Words")
    copied = d.doc.copyObject(sk, False)
    d.doc.recompute()
    r = d.run("CAD.SKETCH.TEXT", sketch=copied.Name, edit=1, text="CD")
    check("4828: a copied sketch's text is replaced, the first sketch's stays", r.succeeded
          and copied.GeometryCount == want and sk.GeometryCount == count,
          (r.message, copied.GeometryCount, sk.GeometryCount, want))
    # curves drawn after the letters were deleted and the file reopened may get the letters' old numbers
    letters = [i for i, g in enumerate(sk.Geometry) if not abs(g.StartPoint.y + 20) < 1e-6]
    sk.delGeometries(letters)
    d = reopened(d.doc, "words3")
    sk = d.doc.getObject("Words")
    for y in range(20):
        sk.addGeometry(Part.LineSegment(V(100, y, 0), V(120, y, 0)), False)
    d.doc.recompute()
    before = shape_of(sk)
    r = d.run("CAD.SKETCH.TEXT", sketch="Words", edit=1, text="CD")
    check("4828: a text whose letters were deleted is refused, other curves untouched",
          not r.succeeded and shape_of(sk) == before, (r.message, len(before), sk.GeometryCount))
    # a file of an older version: the record holds geometry tags only
    fresh = d.doc.getObject("Fresh")
    records = json.loads(fresh.FoamCADText)
    for record in records:
        record.pop("ids", None)
        record["tags"] = [str(uuid4()) for _ in range(20)]
    fresh.FoamCADText = json.dumps(records)
    before = shape_of(fresh)
    r = d.run("CAD.SKETCH.TEXT", sketch="Fresh", edit=1, text="AB")
    check("4828: a text of an older version is refused with the reason and the way out, nothing drawn",
          not r.succeeded and "older" in r.message and "delete" in r.message and shape_of(fresh) == before, r.message)
    note = d.doc.getObject("Fresh_Text1")
    note.Text = "AB"
    check("4828: its SketchText property goes back to what is drawn", shape_of(fresh) == before and note.Text == "CD",
          note.Text)


print("bug4827_sketch_command_results_check: %d pass / %d fail" % (passed, len(failed)), flush=True)
if failed:
    raise RuntimeError("; ".join(failed))
