# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check: an object leaves or joins a part, and nothing else moves (F-21-3).

App::Part.removeObject and addObject take everything that is linked with the object along, without converting their
places: an input, or a body made of the object, jumped by the position of the part. For each command that moves
an object between parts: the place in the model of EVERY object and the part it is in, before, after, after a rebuild
of everything, after Undo and after Redo; in a moved, turned part ("part") and in one inside another ("nested").

FoamCADCmd runs this file as a module named after it, so the checks run at import.
Run:  FoamCADCmd Test/leave_container_check.py      Judged by [PASS]/[FAIL] lines.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _moved_inputs as env  # noqa: E402
from _moved_inputs import FRAMES, Placement, Rotation, Session, V, add, box, check, mm, results, seen  # noqa: E402

A, B, C = box(), box(60, 20, 10), box(-150, -10, 5)
RECTANGLE = [(200, 0), (240, 0), (240, 30), (200, 30)]


def _seen(shape):
    b = shape.optimalBoundingBox(False)
    return [round(v, 2) + 0.0 for v in (b.XMin, b.YMin, b.ZMin, b.XMax, b.YMax, b.ZMax,
                                         sum(s.Volume for s in shape.Solids), shape.Area, shape.Length)]


def state(doc):
    """{name: (the part or Body it is in, where the model shows it)} of every object with a place."""
    found = {}
    for obj in doc.Objects:
        if not hasattr(obj, "Placement") or hasattr(obj, "BoundInput") or "Origin" in obj.TypeId \
                or obj.isDerivedFrom("App::DatumElement"):
            continue
        owner = obj.getParentGeoFeatureGroup()
        shape = getattr(obj, "Shape", None)
        if shape is not None and not shape.isNull() and not obj.isDerivedFrom("App::Part") \
                and hasattr(obj, "getGlobalPlacement"):
            where = seen(obj)
        else:
            place = obj.Placement if owner is None else owner.getGlobalPlacement() * obj.Placement
            where = [round(v, 2) + 0.0
                     for p in (V(), V(100, 0, 0), V(0, 100, 0)) for v in place.multVec(p)]
        found[obj.Name] = (owner.Name if owner else "", where)
    return found


def differ(a, b):
    """What is not at the same place, or not in the same part."""
    return {n: (a.get(n), b.get(n)) for n in {*a, *b}
            if n not in a or n not in b or a[n][0] != b[n][0]
            or any(abs(p - q) > 0.05 + 1e-3 * abs(p) for p, q in zip(a[n][1], b[n][1]))}


def rebuilt(doc):
    for obj in doc.Objects:
        obj.touch()
    doc.recompute()
    return state(doc)


def moves(session, label, operation, now_in, gone=(), **params):
    """Run the command; `now_in` {name: its part afterwards}: all else stays as it is, at every step."""
    doc = session.doc
    before = state(doc)
    answer = session.run(operation, **params)
    if not check("%s: carried out" % label, answer.succeeded, answer.message):
        return answer
    want = {n: (now_in.get(n, owner), where) for n, (owner, where) in before.items() if n not in gone}
    after = state(doc)
    check("%s: every object is where it was" % label, not differ(want, after), differ(want, after))
    doc.undo()
    check("%s: Undo puts all back" % label, not differ(before, state(doc)), differ(before, state(doc)))
    doc.redo()
    check("%s: Redo" % label, not differ(want, state(doc)), differ(want, state(doc)))
    away = differ(want, rebuilt(doc))
    check("%s: also when everything is rebuilt" % label, not away, away)
    wrong = [o.Name for o in doc.Objects if "Invalid" in o.State]
    check("%s: nothing is in error" % label, not wrong, wrong)
    return answer


def container(doc, way, name="P"):
    """A moved, turned part; `nested`: in another one. Returns it and the name of the container above."""
    part = doc.addObject("App::Part", name)
    part.Placement = FRAMES[0]
    if way == "nested":
        outer = doc.getObject("Outer") or doc.addObject("App::Part", "Outer")
        outer.addObject(part)
        outer.Placement = FRAMES[1]
        return part, "Outer"
    return part, ""


def model(session, way, names="AB"):
    """The boxes (and the sketch S) in the part P, each at its place in the model. Returns the container above P."""
    doc = session.doc
    part, home = container(doc, way)
    frame = part.getGlobalPlacement()
    for name in names:
        part.addObject(add(doc, name, {"A": A, "B": B, "C": C, "S": RECTANGLE}[name], frame))
    doc.recompute()
    return home


def made(session, operation, **params):
    answer = session.run(operation, **params)
    found = results(session, answer) if answer.succeeded else []
    if not found:
        raise RuntimeError("%s: %s" % (operation, answer.message or "no result"))
    return found[0].Name


def fuse(session):
    return made(session, "CAD.BOOLEAN.FUSE", base="A", tool="B", name="F")


RESULTS = {
    "a fuse": fuse,
    "a fillet of a fuse": lambda s: made(s, "CAD.FILLET", base=fuse(s), edges=[1], radius=mm(2), name="R"),
    "a mirror image": lambda s: made(s, "CAD.MIRROR", base="A", plane="YZ", name="M"),
    "a pulled face": lambda s: made(s, "DIRECT.PULL.PLANAR", base="A", faces=[6], distance=mm(15), name="L"),
    "a scaled body": lambda s: made(s, "CAD.SCALE", target="A", factor=mm(2, "ratio"), about="A.Vertex1", copy=True),
    "a rounded edge": lambda s: made(s, "DIRECT.PULL.EDGE_ROUND", base="A", edges=[1], radius=mm(3), name="O"),
    "a hollow body": lambda s: made(s, "CAD.SHELL", base="A", faces=[6], thickness=mm(2), name="H"),
    "a twisted face": lambda s: made(s, "CAD.SURFACE.DEFORM", source="S1", mode="twist", angle=mm(20, "deg"),
                                     length=mm(60), axis=[1, 0, 0], center=[mm(0), mm(0), mm(-50)], frame="world"),
    "a longer face": lambda s: made(s, "CAD.SURFACE.EXTEND", face="S1.Face1", edge="S1.Edge1", length=mm(10)),
    "a thick face": lambda s: made(s, "CAD.SURFACE.THICKEN", source="S1", thickness=mm(4)),
    "a curve": lambda s: made(s, "CAD.CURVE.CREATE", kind="polyline", vertices=["A.Vertex1", "B.Vertex2"]),
    "a rod along a curve": lambda s: made(s, "CAD.SWEEP", profile="S", path="Way"),
    "a 3D sketch": lambda s: made(s, "CAD.SKETCH3D.CREATE", name="W", elements=[
        {"kind": "polyline", "points": [{"vertex": "A.Vertex1"}, {"vertex": "B.Vertex2"}, [mm(5), mm(6), mm(7)]]}]),
    "a padded body": lambda s: made(s, "CAD.PAD", profile="S", length=mm(10)),
}


def result_leaves(label):
    def run(session, way):
        home = model(session, way, "ABS")
        flat = session.doc.addObject("Part::Feature", "S1")
        flat.Shape = env.face((0, 0, -50), (60, 0, -50), (60, 40, -50), (0, 40, -50))
        flat.Placement = session.doc.P.getGlobalPlacement().inverse()
        way_up = session.doc.addObject("Part::Feature", "Way")
        way_up.Shape = env.Part.makeLine(V(220, 15, 0), V(220, 15, 60))
        way_up.Placement = flat.Placement
        session.doc.P.Group = session.doc.P.Group + [flat, way_up]
        session.doc.recompute()
        obj = session.doc.getObject(RESULTS[label](session))
        while obj.getParentGeoFeatureGroup() is not session.doc.P:
            obj = obj.getParentGeoFeatureGroup()
        if obj.getParentGroup() is not None and obj.getParentGroup() is not session.doc.P:  # of a mirror image
            before = state(session.doc)
            answer = session.run("CAD.GROUP.ASSIGN", group="/", objects=[obj.Name])
            fixed = [v for n, v in state(session.doc).items() if n not in before]
            check("%s leaves its folder: the fixed copy of its source stands on the source" % label,
                  answer.succeeded and [f[0] for f in fixed] == ["P"] and env.same([fixed[0][1]], [before["A"][1]]),
                  (answer.message, fixed))
        moves(session, "%s leaves the part" % label, "CAD.GROUP.ASSIGN", {obj.Name: home}, group="/",
              objects=[obj.Name])
        moves(session, "%s comes back" % label, "CAD.GROUP.ASSIGN", {obj.Name: "P"}, group="P", objects=[obj.Name])
        other = session.doc.addObject("App::Part", "Q")
        other.Placement = FRAMES[2]
        moves(session, "%s goes to another part" % label, "CAD.GROUP.ASSIGN", {obj.Name: "Q"}, group="Q",
              objects=[obj.Name])

    run.__name__ = label
    return run


def binders(doc):
    return [o.Name for o in doc.Objects if hasattr(o, "BoundInput")]


def input_leaves(session, way):
    doc, home = session.doc, model(session, way)
    name = fuse(session)
    moves(session, "an input of a fuse leaves the part", "CAD.GROUP.ASSIGN", {"A": home}, group="/", objects=["A"])
    before, above = seen(doc.getObject(name)), doc.A.getGlobalPlacement() * doc.A.Placement.inverse()
    doc.A.Placement = above.inverse() * Placement(V(-30, 0, 0), Rotation()) * above * doc.A.Placement
    doc.recompute()
    after = seen(doc.getObject(name))
    check("an input of a fuse left the part: the fuse still follows it", abs(after[0] - before[0] + 30) < 0.1,
          (before, after))
    moves(session, "an input of a fuse comes back", "CAD.GROUP.ASSIGN", {"A": "P"}, group="P", objects=["A"])
    check("an input of a fuse came back: no stand-in is left", not binders(doc), binders(doc))


def input_leaves_and_returns(session, way):
    """An input that another part's fuse shows through a stand-in changes its part."""
    doc, home = session.doc, model(session, way)
    other = doc.addObject("App::Part", "Q")
    other.addObject(add(doc, "C", C, FRAMES[2]))
    other.Placement = FRAMES[2]
    doc.recompute()
    name = made(session, "CAD.BOOLEAN.FUSE", base="C", tool="A", name="F")
    moves(session, "an input of another part's fuse leaves its part", "CAD.GROUP.ASSIGN", {"A": home}, group="/",
          objects=["A"])
    before = seen(doc.getObject(name))
    doc.P.Placement = Placement(V(0, 0, 90), Rotation()) * doc.P.Placement
    doc.recompute()
    after = seen(doc.getObject(name))
    check("an input of another part's fuse left its part: the fuse no longer follows that part", before == after,
          (before, after))


def both_leave(session, way):
    home = model(session, way)
    name = fuse(session)
    moves(session, "a fuse and its input leave together", "CAD.GROUP.ASSIGN", {"A": home, name: home}, group="/",
          objects=["A", name])


def sketch_solid(session, way):
    home, doc = model(session, way, "S"), session.doc
    solid = doc.addObject("Part::Extrusion", "E")
    solid.Base, solid.DirMode, solid.LengthFwd, solid.Solid = doc.S, "Normal", 20, True
    doc.P.Group = doc.P.Group + [solid]
    doc.recompute()
    return home


def sketch_leaves(session, way):
    home = sketch_solid(session, way)
    moves(session, "the sketch of a solid leaves", "CAD.GROUP.ASSIGN", {"S": home}, group="/", objects=["S"])


def next_command(session, way):
    """A body that left its part goes on being used and edited."""
    doc, _home = session.doc, model(session, way, "ABC")
    name = fuse(session)
    session.run("CAD.GROUP.ASSIGN", group="/", objects=[name])
    answer = session.run("CAD.FEATURE.EDIT", object=name, reattach_property="Shapes", reattach_replace="B",
                         reattach_to="C")
    want = A.fuse(C)
    check("the fuse that left takes another input of its old part", answer.succeeded
          and env.same([seen(doc.getObject(name))], [_seen(want)]), answer.message or seen(doc.getObject(name)))
    check("the fuse that left: no warning about parts", not any("earlier version" in w for w in answer.warnings or ()),
          answer.warnings)
    cut = session.run("CAD.BOOLEAN.CUT", base=name, tool="B")
    got = [seen(o) for o in results(session, cut)]
    check("the fuse that left: the next cut", cut.succeeded and env.same(got, [_seen(want.cut(B))]),
          cut.message or got)


def deleted(session, way):
    model(session, way, "ABC")
    name = fuse(session)
    moves(session, "a fuse is deleted", "CAD.DELETE", {}, gone={name}, objects=[name])


def folders(session, way):
    model(session, way)
    name = fuse(session)
    moves(session, "a fuse goes into a folder of its part", "CAD.GROUP.ASSIGN", {}, group="Kept", objects=[name])
    moves(session, "a fuse leaves its folder", "CAD.GROUP.ASSIGN", {}, group="/", objects=[name])
    outside = new(session, "CAD.GROUP.ASSIGN", group="Outside")
    refused(session, "a fuse goes into a folder outside its part, not told to cross", "within one container",
            group=outside, objects=[name])
    moves(session, "a fuse goes into a folder outside its part", "CAD.GROUP.ASSIGN", {name: ""}, group=outside,
          objects=[name], across_parts=True)
    moves(session, "an input leaves every part", "CAD.GROUP.ASSIGN", {"A": ""}, group="/", objects=["A"],
          across_parts=True)


def refused(session, label, said, **params):
    before = state(session.doc)
    answer = session.run("CAD.GROUP.ASSIGN", **params)
    check("%s: refused with the reason" % label, not answer.succeeded and said in str(answer.message), answer.message)
    check("%s: nothing has moved" % label, not differ(before, state(session.doc)))


def refusals(session, way):
    doc, _home = session.doc, model(session, way)
    asm = doc.addObject("Assembly::AssemblyObject", "Asm")
    doc.addObject("Part::Feature", "Z").Shape = A.copy()
    asm.Group = asm.Group + [doc.Z]
    doc.recompute()
    refused(session, "a part of an assembly goes to a component", "CAD.ASSEMBLY.REPARENT", group="P", objects=["Z"])
    refused(session, "a component goes into itself", "is cyclic", group="P", objects=["P"])
    refused(session, "a body goes where it is", "already", group="P", objects=["A"])


def component(session, way):
    """A component of a fuse at the top level; bodies linked with it use one in the moved part."""
    doc = session.doc
    model(session, way, "BC")
    for name, shape in (("A", A), ("D", box(-50, 0, 0))):
        doc.addObject("Part::Feature", name).Shape = shape.copy()
    doc.recompute()
    fuse(session)
    made(session, "CAD.BOOLEAN.CUT", base="D", tool="A", name="G")
    old = doc.addObject("Part::MultiFuse", "Old")  # as in a file of an earlier version: linked straight into the part
    old.Shapes = [doc.D, doc.B]
    doc.recompute()
    before = state(doc)
    answer = session.run("CAD.COMPONENT.CREATE", label="New", objects=["F"])
    after = state(doc)
    if not check("a component is made: carried out", answer.succeeded, answer.message):
        return
    new = next(n for n in after if n not in before)
    away = differ({n: ("", w) for n, (_o, w) in before.items()}, {n: ("", after[n][1]) for n in before})
    check("a component is made: every object is where it was", not away, away)
    check("a component is made: B stays in its part", after["B"][0] == "P", after["B"])
    check("a component is made: the fuse and its own input are in it", after["F"][0] == after["A"][0] == new,
          (after["F"], after["A"]))
    doc.undo()
    check("a component is made: Undo puts all back", not differ(before, state(doc)), differ(before, state(doc)))
    doc.redo()
    check("a component is made: Redo", not differ(after, state(doc)), differ(after, state(doc)))
    away = differ(after, rebuilt(doc))
    check("a component is made: also when everything is rebuilt", not away, away)


def reparented(session, way):
    doc = session.doc
    source = doc.addObject("Part::Feature", "Source")
    source.Shape = A.copy()
    for name, frame in (("One", FRAMES[0]), ("Two", FRAMES[2])):
        unit = doc.addObject("Assembly::AssemblyObject", name)
        unit.newObject("Assembly::JointGroup", "Joints" + name)
        unit.Placement = frame
        if way == "nested":
            outer = doc.getObject("Outer") or doc.addObject("App::Part", "Outer")
            outer.addObject(unit)
            outer.Placement = FRAMES[1]
    for name, place in (("L1", FRAMES[3]), ("L2", FRAMES[2])):
        link = doc.One.newObject("App::Link", name)
        link.LinkedObject = source
        link.Placement = place
    doc.recompute()
    if not session.run("CAD.GROUP.ASSIGN", group="Shelf", objects=["L1"]).succeeded:
        raise RuntimeError("no folder")
    moves(session, "a component goes to another assembly", "CAD.ASSEMBLY.REPARENT", {"L1": "Two"}, assembly="One",
          target="L1", destination="Two")
    held = [o.Name for o in doc.L1.InList if o.isDerivedFrom("App::DocumentObjectGroup")]
    check("a component goes to another assembly: it is in no folder of the old one", not held, held)


def new(session, operation, **params):
    answer = session.run(operation, **params)
    if not answer.created:
        raise RuntimeError("%s: %s" % (operation, answer.message))
    return answer.created[0].identifier


def levels(session, way):
    """Two walls on one sketch, one goes to another storey; then storeys of a moved part."""
    doc = session.doc
    for name, height in (("Ground", 0), ("First", 3000)):
        answer = session.run("CAD.BIM.LEVEL", label=name, elevation=mm(height), height=mm(3000))
        if not answer.succeeded:
            raise RuntimeError(answer.message)
    ground, first = [o for o in doc.Objects if getattr(o, "IfcType", "") == "Building Storey"]
    base = doc.addObject("Sketcher::SketchObject", "Base")
    base.addGeometry(env.Part.LineSegment(V(0, 0, 0), V(4000, 0, 0)), False)
    doc.recompute()
    walls = [new(session, "CAD.BIM.WALL", base="Base", height=mm(2500), thickness=mm(200), level=ground.Name)
             for _ in range(2)]
    column = new(session, "CAD.BIM.STRUCTURE", kind="column", position=[mm(1000), mm(2000), mm(0)], width=mm(300),
                 depth=mm(300), height=mm(2800))
    moves(session, "a wall goes to another storey", "CAD.BIM.ELEMENT.SET", {}, element=walls[0], level=first.Name)
    session.run("CAD.BIM.ELEMENT.SET", element=walls[0], no_level=True)
    container(doc, way)
    doc.P.Group = doc.P.Group + [first]
    doc.recompute()
    moves(session, "a column goes to a storey of a moved part", "CAD.BIM.ELEMENT.SET", {column: "P"}, element=column,
          level=first.Name)
    moves(session, "a column leaves the storey", "CAD.BIM.ELEMENT.SET", {}, element=column, no_level=True)
    before = state(doc)
    answer = session.run("CAD.BIM.ELEMENT.SET", element=walls[1], level=first.Name)
    now = rebuilt(doc)
    away = differ({n: ("", w) for n, (_o, w) in before.items()}, {n: ("", w) for n, (_o, w) in now.items()})
    check("a wall on a sketch goes to a storey of a moved part: nothing moves", not away, (answer.message, away))
    check("a wall on a sketch goes to a storey of a moved part: done, or refused with the reason",
          answer.succeeded or "Base" in str(answer.message), answer.message)
    before = state(doc)
    answer = session.run("CAD.BIM.WALL", base="Base", height=mm(2500), thickness=mm(200), level=first.Name)
    now = state(doc)
    away = {n: v for n, v in differ(before, now).items() if n in before}
    check("a new wall on a sketch, on a storey of a moved part: the sketch and the rest stay", not away,
          (answer.message, away))
    wall = [now[n] for n in now if n not in before]
    check("a new wall on a sketch, on a storey of a moved part: it stands on the sketch",
          wall and env.same([wall[0][1][:6]], [[0, -100, 0, 4000, 100, 2500]]), (answer.message, wall))


def used_twice(session, way):
    """The sketch of a solid is padded in a Body: the solid stays."""
    doc = session.doc
    sketch_solid(session, way)
    before = state(doc)
    answer = session.run("CAD.PAD", profile="S", length=mm(5))
    now = rebuilt(doc)
    away = {n: v for n, v in differ({n: ("", w) for n, (_o, w) in before.items()},
                                    {n: ("", w) for n, (_o, w) in now.items()}).items() if n in before}
    check("a sketch with a solid on it is padded: all stay where they are", answer.succeeded and not away,
          answer.message or away)
    check("a sketch with a solid on it is padded: the solid stays in its part", now["E"][0] == "P", now["E"])


def attached(session, way):
    """A sketch on a face: the sketch leaves, then the body it is on."""
    doc, home = session.doc, model(session, way)
    sketch = doc.addObject("Sketcher::SketchObject", "T")
    for a, b in ((V(5, 5), V(25, 5)), (V(25, 5), V(5, 25)), (V(5, 25), V(5, 5))):
        sketch.addGeometry(env.Part.LineSegment(a, b), False)
    doc.P.Group = doc.P.Group + [sketch]
    sketch.AttachmentSupport = [(doc.A, "Face6")]
    sketch.MapMode = "FlatFace"
    doc.recompute()
    moves(session, "a sketch on a face leaves", "CAD.GROUP.ASSIGN", {"T": home}, group="/", objects=["T"])
    moves(session, "a sketch on a face comes back", "CAD.GROUP.ASSIGN", {"T": "P"}, group="P", objects=["T"])
    check("a sketch on a face came back: it is on the body itself", doc.T.AttachmentSupport[0][0] is doc.A)
    moves(session, "a sketch on a face leaves again", "CAD.GROUP.ASSIGN", {"T": home}, group="/", objects=["T"])
    moves(session, "the body under a sketch leaves", "CAD.GROUP.ASSIGN", {"A": home}, group="/", objects=["A"])


def moved_after_leaving(session, way):
    """F-21-3 with F-24-7: a pulled body in another part than its original goes where it is put, and stays there."""
    from foamcad.cad.partdesign import world_shape

    doc = session.doc
    model(session, way)
    name = RESULTS["a pulled face"](session)
    session.run("CAD.GROUP.ASSIGN", group="/", objects=[name])
    obj = doc.getObject(name)
    step = Placement(V(30, -12, 7), Rotation(V(1, 2, 3), 25))

    def corners():
        return sorted(tuple(round(c, 2) + 0.0 for c in v.Point) for v in world_shape(obj).Vertexes)

    def written():
        doc.openTransaction("move")
        obj.Placement = step * obj.Placement
        doc.recompute()
        doc.commitTransaction()

    def near(want):
        found = corners()
        return len(found) == len(want) and all(min((V(*p) - V(*q)).Length for q in found) < 0.05 for p in want)

    for label, write in (
            ("a written placement", written),
            ("Move", lambda: session.run("DIRECT.MOVE.BODY", target=name, position=[mm(5), mm(6), mm(7)]))):
        before, place = corners(), obj.getGlobalPlacement()
        write()
        way_gone = obj.getGlobalPlacement() * place.inverse()
        want = [tuple(way_gone.multVec(V(*p))) for p in before]
        check("%s of a body that left the part: it moved" % label, not way_gone.isIdentity(1e-6), way_gone)
        check("%s: it stands there" % label, near(want), (want[:2], corners()[:2]))
        rebuilt(doc)
        check("%s: also when everything is rebuilt" % label, near(want), (want[:2], corners()[:2]))
        doc.undo()
        rebuilt(doc)
        check("%s: Undo puts it back" % label, near(before), (before[:2], corners()[:2]))


CASES = (*map(result_leaves, RESULTS), input_leaves, input_leaves_and_returns, both_leave, sketch_leaves,
         next_command, deleted, folders, component, reparented, levels, used_twice,
         attached, moved_after_leaving, refusals)


def main():
    started = time.time()
    env.watchdog(400)
    for function in CASES:
        for way in ("part", "nested"):
            print("--- %s, %s" % (function.__name__, way), flush=True)
            session = Session()
            try:
                function(session, way)
            except Exception as exc:  # noqa: BLE001 - a crash is a FAIL line, not a silent stop
                env.traceback.print_exc()
                check("%s, %s ran without an exception" % (function.__name__, way), False, exc)
            finally:
                session.close()
    env.finish("leave_container_check", started)


main()
