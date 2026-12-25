# SPDX-License-Identifier: LGPL-2.1-or-later
"""A name whose face is not in the model now is out of date and on no other face; when the face comes back it has its
name again, right and current, and the faces around it keep theirs all the time (F-11-28).

A Hole, Pocket or Pad below a Fillet, Chamfer, Shell or pattern, or alone; suppressed, rolled back, deleted, moved in the
order, switched off by a configuration; and a face that is really cut in two.
Run: Distribution/run_checks.py --filter p38_names_suppressed_check
"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from p38_l25_env import Model, V, check, finish, handoff, is_main, mm, register_families, watchdog  # noqa: E402

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.facade.dispatch import top_level_objects  # noqa: E402
from foamcad.agent import persistence as history  # noqa: E402
from foamcad.revision import persistence  # noqa: E402

NEAR = 1e-3


def feature(doc, body, kind, name, z=0.0, shape=None):
    """A PartDesign feature on a sketch of `shape` (edges) at height `z`."""
    made = body.newObject("PartDesign::" + kind, name)
    if shape:
        sketch = body.newObject("Sketcher::SketchObject", "S" + name)
        body.removeObject(sketch)
        body.insertObject(sketch, made, False)
        sketch.Placement.Base = V(0, 0, z)
        for edge in shape:
            sketch.addGeometry(edge)
        made.Profile = sketch
    body.Tip = made
    return made


def rectangle(x0, y0, x1, y1):
    points = [V(x0, y0, 0), V(x1, y0, 0), V(x1, y1, 0), V(x0, y1, 0)]
    return [Part.LineSegment(points[i], points[(i + 1) % 4]) for i in range(4)]


def below(doc, body, what):
    if what == "Hole":
        made = feature(doc, body, "Pocket", "F", 100, [Part.Circle(V(60, 50, 0), V(0, 0, 1), 10)])
        made.Type = 1
    elif what == "Pocket":
        made = feature(doc, body, "Pocket", "F", 100, rectangle(40, 30, 80, 70))
        made.Length = 30
    else:
        made = feature(doc, body, "Pad", "F", 100, rectangle(40, 30, 80, 70))
        made.Length = 30
    doc.recompute()
    return made


def its_face(what):
    """The face of the feature below that gets the name `named`."""
    if what == "Hole":  # a Shell puts a tube of radius 14 around it
        return lambda f: type(f.Surface).__name__ == "Cylinder" and abs(f.Surface.Radius - 10) < NEAR
    return lambda f: abs(f.normalAt(0, 0).z) > 0.9 and abs(f.CenterOfMass.z - (70 if what == "Pocket" else 130)) < NEAR


def above(doc, body, what, last):
    if what in ("Fillet", "Chamfer"):
        made = feature(doc, body, what, "T")
        edge = next(i for i, e in enumerate(last.Shape.Edges, 1)
                    if e.Length > 199 and abs(e.CenterOfMass.y) < NEAR and abs(e.CenterOfMass.z - 100) < NEAR)
        made.Base = (last, ["Edge%d" % edge])
        setattr(made, "Radius" if what == "Fillet" else "Size", 15)
    elif what == "Shell":
        made = feature(doc, body, "Thickness", "T")
        low = next(i for i, f in enumerate(last.Shape.Faces, 1) if abs(f.CenterOfMass.z) < NEAR)
        made.Base, made.Value, made.Reversed = (last, ["Face%d" % low]), 4, True
    elif what == "Pattern":
        small = feature(doc, body, "Pocket", "Small", 100, rectangle(120, 20, 130, 40))
        small.Length = 10
        made = feature(doc, body, "LinearPattern", "T")
        made.Originals, made.Direction = [small], (small.Profile[0], ["V_Axis"])
        made.Length, made.Occurrences = 40, 2
    else:
        return last
    doc.recompute()
    return made


class Case:
    def __init__(self, low, top, model=None):
        self.low, self.top = low, top
        self.model = model or Model("Names")
        doc = self.doc = self.model.doc
        body = doc.addObject("PartDesign::Body", "Body")
        feature(doc, body, "Pad", "Block", 0, rectangle(0, 0, 200, 100)).Length = 100
        doc.recompute()
        above(doc, body, top, below(doc, body, low))
        if any("Invalid" in o.State for o in doc.Objects):
            raise RuntimeError("%s below %s cannot be built" % (low, top))
        self.name("inlet", "inlet", lambda f: self.end(f) == "inlet")
        self.name("outlet", "outlet", lambda f: self.end(f) == "outlet")
        self.name("named", "wall", its_face(low))
        self.model.must("SEM.SURFACE.CREATE", name="rest", role="wall", remainder_of=["Body"])
        self.first = self.held()

    def shape(self):
        return self.doc.Body.Shape

    def name(self, name, role, wanted):
        members = self.model.faces("Body", lambda _c, f: wanted(f))
        if len(members) != 1:
            raise RuntimeError("%d faces for %s" % (len(members), name))
        self.model.must("SEM.SURFACE.CREATE", name=name, role=role, members=members)

    @staticmethod
    def end(face):
        if type(face.Surface).__name__ != "Plane" or abs(face.normalAt(0, 0).x) < 0.9:
            return ""
        x = face.CenterOfMass.x
        return "inlet" if abs(x) < NEAR else "outlet" if abs(x - 200) < NEAR else ""

    def rows(self):
        facade = self.model.facade
        return {r.export_name: (r, facade._regions.membership(r.sem_id, facade.head)) for r in facade._regions.regions.values()}

    def held(self):
        """{name: the middle and area of each of its faces}"""
        shape = self.shape()
        out = {}
        for name, (_region, membership) in self.rows().items():
            faces = [shape.getElement(m.subelement) for m in membership.members]
            out[name] = sorted((*(round(c, 2) + 0.0 for c in f.CenterOfMass), round(f.Area, 1)) for f in faces)
        return out

    def state(self):
        return {name: (m.status.value, r.review_state.value, len(m.members)) for name, (r, m) in self.rows().items()}

    def away(self, label):
        """While the face is not there. "unmapped" is what F-11-24 calls a region that lost all its faces."""
        state, shape = self.state(), self.shape()
        check(label + ": the name is out of date and on no face", state["named"] == ("unmapped", "invalidated", 0), state["named"])
        for name in ("inlet", "outlet"):
            faces = [shape.getElement(m.subelement) for m in self.rows()[name][1].members]
            check("%s: %s keeps its face" % (label, name), [self.end(f) for f in faces] == [name] and state[name][0] == "current"
                  and state[name][1] == "unreviewed", (state[name], [tuple(f.CenterOfMass) for f in faces]))
        rest = [shape.getElement(m.subelement) for m in self.rows()["rest"][1].members]
        check(label + ": rest holds its own faces only", rest and not any(self.end(f) or its_face(self.low)(f) for f in rest),
              [tuple(f.CenterOfMass) for f in rest])

    def back(self, label):
        now = self.held()
        check(label + ": every name is on its faces", now == self.first,
              {n: (self.first[n], now[n]) for n in now if now[n] != self.first[n]})
        state = self.state()
        check(label + ": and current without work", all(s[:2] == ("current", "unreviewed") for s in state.values()), state)

    def undone(self):
        self.doc.undo()
        self.doc.recompute()
        self.model.facade.sync_semantics_from_document()

    def close(self):
        self.model.close()


def reopened(case):
    """The same model from its file."""
    path = os.path.join(tempfile.mkdtemp(), "names.foamcad")
    history.save_to_document(case.model.facade)
    case.doc.saveAs(path)
    FoamApp.closeDocument(case.doc.Name)
    doc = FoamApp.openDocument(path)
    graph, journal = history.load_from_document(doc)
    model = Model(document=doc)
    model.graph, model.table = graph, persistence.load_from_document(doc)
    from foamcad.capability import CapabilityRegistry
    from foamcad.facade import Facade
    model.facade = Facade(graph=graph, regions=model.table, capabilities=CapabilityRegistry.from_csv(), journal=journal, document=doc)
    register_families(model.facade)
    case.model, case.doc = model, doc


def suppressed():
    """suppress and unsuppress, for every pair of features"""
    for low in ("Hole", "Pocket", "Pad"):
        for top in ("nothing", "Fillet", "Chamfer", "Shell", "Pattern"):
            label = "%s below %s" % (low, top)
            try:
                case = Case(low, top)
            except RuntimeError as exc:
                check("control: %s is built" % label, False, exc)
                continue
            case.back("control: %s, before" % label)
            result = case.model.run("CAD.FEATURE.SUPPRESS", object="F", suppressed=True)
            if not check("control: %s: the feature is suppressed" % label, bool(case.doc.F.Suppressed), result.message):
                case.close()
                continue
            case.away(label + " suppressed")
            if top == "Fillet":
                result, data = handoff(case.model)
                told = str(result.message) + str(result.findings) + str(data.get("validation", {}).get("findings"))
                check(label + " suppressed: the hand-over names the name", "named" in told and (
                    not result.succeeded or "blocking" in told.lower() or "error" in told.lower()), told[:400])
                case.model.run("SEM.VOLUME.CREATE", name="air", role="fluid_volume", members=["Body"])
                case.away(label + " suppressed, after another command")
                reopened(case)
                case.away(label + " suppressed, saved and opened")
            case.model.run("CAD.FEATURE.SUPPRESS", object="F", suppressed=False)
            if top == "Fillet":
                case.first["air"] = case.held()["air"]
            case.back(label + " unsuppressed")
            case.model.run("CAD.FEATURE.SUPPRESS", object="F", suppressed=True)
            case.undone()
            case.back(label + " suppressed and undone")
            case.close()


def others():
    """delete, order, rollback bar, configuration"""
    for low in ("Hole", "Pocket", "Pad"):
        label = low + " below Fillet"
        case = Case(low, "Fillet")
        case.model.run("CAD.HISTORY.ROLLBACK", to="Block")
        case.away(label + ", rolled back")
        case.model.run("CAD.HISTORY.ROLLBACK", to="T")
        case.back(label + ", rolled forward")
        result = case.model.run("CAD.FEATURE.REORDER", feature="F", direction="later")
        check("control: %s: it is later" % label, case.doc.Body.Group.index(case.doc.F) > case.doc.Body.Group.index(case.doc.T), result.message)
        case.back(label + ", moved later")
        case.close()

        case = Case(low, "Fillet")
        for name, off in (("With", []), ("Without", ["F"])):
            case.model.must("PARAM.CONFIG.ADD", name=name, suppressed=off)
        case.model.run("PARAM.CONFIG.ACTIVATE", name="Without")
        case.away(label + ", off in the configuration")
        case.model.run("PARAM.CONFIG.ACTIVATE", name="With")
        case.back(label + ", on again")
        case.close()

        case = Case(low, "Fillet")
        result = case.model.run("CAD.DELETE", objects=["F"], replace_with="Block")
        if check("control: %s: it is deleted" % label, case.doc.getObject("F") is None, result.message):
            case.away(label + ", deleted")
            case.undone()
            case.back(label + ", deleted and undone")
        case.close()


def split():
    """a face cut in two asks"""
    for top in ("nothing", "Fillet"):
        model = Model("Split")
        doc = model.doc
        body = doc.addObject("PartDesign::Body", "Body")
        feature(doc, body, "Pad", "Block", 0, rectangle(0, 0, 200, 100)).Length = 100
        slot = feature(doc, body, "Pocket", "F", 100, rectangle(90, -10, 110, 110))
        slot.Length, slot.Suppressed = 30, True
        doc.recompute()
        if top == "Fillet":
            made = feature(doc, body, "Fillet", "T")
            made.Base, made.Radius = (slot, ["Edge%d" % next(
                i for i, e in enumerate(slot.Shape.Edges, 1) if e.Length > 99 and abs(e.CenterOfMass.x) < NEAR
                and abs(e.CenterOfMass.z - 100) < NEAR)]), 5
            doc.recompute()
        up = model.faces("Body", lambda c, f: abs(c.z - 100) < NEAR)
        model.must("SEM.SURFACE.CREATE", name="top", role="wall", members=up)
        model.run("CAD.FEATURE.SUPPRESS", object="F", suppressed=False)
        region = next(iter(model.table.regions.values()))
        held = model.facade._regions.membership(region.sem_id, model.facade.head)
        pieces = [doc.Body.Shape.getElement(m.subelement).CenterOfMass for m in held.members]
        check("a face cut in two, %s on it: asks for a review" % top, region.review_state.value == "pending_review", region.review_state)
        check("a face cut in two, %s on it: only its pieces are offered" % top,
              len(pieces) == 2 and all(abs(p.z - 100) < NEAR for p in pieces), pieces)
        model.close()


def split_body():
    """a body cut in two: the names go along to the pieces"""
    for kind in ("named", "imported"):
        halves_of(kind)


def halves_of(kind):
    model = Model("Halves")
    doc = model.doc
    box = doc.addObject("Part::Box", "Block")
    box.Length, box.Width, box.Height = 60, 40, 25
    body = doc.addObject("Part::Feature", "Work")
    doc.recompute()
    body.Shape = box.Shape
    if kind == "imported":  # its faces do not say what they come from
        path = os.path.join(tempfile.mkdtemp(), "b.brep")
        box.Shape.exportBrep(path)
        shape = Part.Shape()
        shape.read(path)
        body.Shape = shape
    doc.removeObject("Block")
    doc.recompute()
    for name, role, where in (("seat", "wall", lambda c, f: abs(c.z) < NEAR), ("end", "inlet", lambda c, f: abs(c.x) < NEAR)):
        model.must("SEM.SURFACE.CREATE", name=name, role=role, members=model.faces("Work", where))
    model.must("SEM.VOLUME.CREATE", name="air", role="fluid_volume", members=["Work"])

    def held(name):
        table = model.facade._regions
        sem = next(k for k, r in table.regions.items() if r.export_name == name)
        return [(m.object_name, doc.getObject(m.object_name).getSubObject(m.subelement).CenterOfMass if m.subelement else None)
                for m in table.membership(sem, model.facade.head).members], table.regions[sem].review_state.value

    model.must("CAD.PRIMITIVE.CREATE", kind="box", name="Knife", length=mm(60), width=mm(60), height=mm(60),
               position=[mm(30), mm(-10), mm(-10)])
    result = model.run("DIRECT.SPLIT.BODY", base="Work", tool="Knife", name="Half")
    halves = sorted(r.identifier for r in result.created)
    seat, state = held("seat")
    check(kind + ": a body cut in two: its cut face asks for a review", state == "pending_review", (seat, state))
    check(kind + ": a body cut in two: both pieces of the face are offered",
          sorted(o for o, _c in seat) == halves and all(abs(c.z) < NEAR for _o, c in seat), seat)
    end, state = held("end")
    check(kind + ": a body cut in two: the name of a whole face stays with it, without work",
          state == "unreviewed" and len(end) == 1 and end[0][0] in halves and abs(end[0][1].x) < NEAR, (end, state))
    air, state = held("air")
    check(kind + ": a body cut in two: the fluid is both pieces, to be reviewed",
          sorted(o for o, _c in air) == halves and state == "pending_review", (air, state))
    made = model.run("DIRECT.COMBINE.MERGE", base=halves[0], tool=halves[1], name="Merged")
    made = [r.identifier for r in made.created]
    end, _state = held("end")
    check(kind + ": the halves merged again: the name of the end is on the end", len(end) == 1 and abs(end[0][1].x) < NEAR, end)
    seat, state = held("seat")
    check(kind + ": the halves merged again: the name is on the one face",
          len(seat) == 1 and seat[0][0] in made and abs(seat[0][1].z) < NEAR and abs(seat[0][1].x - 30) < NEAR, (seat, state))
    model.close()


def by_tools():
    """the tools themselves on a box: Hole, then Fillet"""
    model = Model("Tools")
    doc = model.doc
    box = doc.addObject("Part::Box", "Block")
    box.Length, box.Width, box.Height = 200, 100, 100
    doc.recompute()
    model.must("CAD.HOLE", base="Block", face="Face6", diameter=mm(20), positions=[[mm(60), mm(50), mm(100)]])
    hole = next(o for o in reversed(doc.Objects) if o.Name == "Hole")
    shown = lambda: next(o for o in reversed(top_level_objects(doc)) if getattr(getattr(o, "Shape", None), "Solids", None))  # noqa: E731
    base = shown()
    edge = next(i for i, e in enumerate(base.Shape.Edges, 1) if e.Length > 199 and abs(e.CenterOfMass.y) < NEAR
                and abs(e.CenterOfMass.z - 100) < NEAR)
    model.must("CAD.FILLET", base=base.Name, edges=[edge], radius=mm(15))
    body = shown().Name
    pipe = model.faces(body, lambda _c, f: its_face("Hole")(f))
    model.must("SEM.SURFACE.CREATE", name="named", role="wall", members=pipe)
    for name in ("inlet", "outlet"):
        model.must("SEM.SURFACE.CREATE", name=name, role=name, members=model.faces(body, lambda _c, f, n=name: Case.end(f) == n))
    model.must("SEM.SURFACE.CREATE", name="rest", role="wall", remainder_of=[body])
    model.must("SEM.VOLUME.CREATE", name="air", role="fluid_volume", members=[body])
    air = next(k for k, r in model.facade._regions.regions.items() if r.export_name == "air")

    def fluid():
        table = model.facade._regions
        return [m.object_name for m in table.membership(air, model.facade.head).members], table.regions[air].review_state.value

    case = Case.__new__(Case)
    case.low, case.model, case.doc, case.shape = "Hole", model, doc, lambda: shown().Shape
    rows = case.rows
    case.rows = lambda: {name: row for name, row in rows().items() if name != "air"}  # a volume has no faces
    case.first = case.held()
    kinds = [o.TypeId for o in doc.Objects]
    print("\n     made of", kinds, "shown", body, flush=True)
    result = model.run("CAD.FEATURE.SUPPRESS", object=hole.Name, suppressed=True)
    if check("control: the tools' hole is suppressed", result.succeeded or result.needs_review, result.message):
        case.away("tools, suppressed")
        check("tools, suppressed: the fluid is the body shown", fluid()[0] == [shown().Name], fluid())
        model.run("CAD.FEATURE.SUPPRESS", object=hole.Name, suppressed=False)
        case.back("tools, unsuppressed")
        check("tools, unsuppressed: the fluid is the whole body, without work", fluid() == ([body], "unreviewed"), fluid())
    result = model.run("CAD.DELETE", objects=[body])
    if check("control: the tools' fillet is deleted", doc.getObject(body) is None, result.message):
        now = case.state()
        check("tools, deleted: the names are on the body below",
              all(now[n] == ("current", "unreviewed", 1) for n in ("inlet", "outlet", "named")), now)
        case.undone()
        case.back("tools, deletion undone")
    case.close()


if is_main(__name__):
    watchdog(400)
    raise SystemExit(finish(by_tools, suppressed, others, split, split_body))
