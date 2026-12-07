"""Headless native check: the multi-object operations behind PLAN-016 section 4.2.1 (wave V, V5).

A viewport selection that spans several bodies is committed as one CAD.BATCH with one
step per object (Offset Face, Fill, Fillet, Chamfer), or as one list operation (Merge of
three or more bodies). For every row this checks that

- every target object changed (not only the first),
- the whole commit is one undo step, and undo restores every target,
- a failing step rolls the whole batch back (model, undo stack unchanged).

Subtract and Intersect of three or more bodies are offered only if a chain of two-body
booleans in one batch gives the same solid as one boolean over all the tools. The measured
comparison (volume, solids, faces, edges, vertices) is printed here; ``CHAIN_*`` below are
the outcome the GUI command relies on.
"""

from __future__ import annotations

import sys
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.agent.codec import OutputRef  # noqa: E402
from foamcad.cad import register_all as register_cad  # noqa: E402
from foamcad.direct import register_all as register_direct  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


def mm(v):
    return Quantity(float(v), "mm")


def session(name):
    doc = FoamApp.newDocument(name)
    doc.UndoMode = 1
    graph = RevisionGraph()
    facade = Facade(document=doc, graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
    register_cad(facade)
    register_direct(facade)

    def run(operation, **params):
        return facade.execute(Command(operation, Actor.USER, Source.GUI, facade.head, uuid4().hex, params))

    return doc, graph, facade, run


def solid(doc, name, shape):
    obj = doc.addObject("Part::Feature", name)
    obj.Shape = shape
    doc.recompute()
    return obj


def box(x, y, z, dx=20, dy=20, dz=20):
    return Part.makeBox(dx, dy, dz, FoamApp.Vector(x, y, z))


def stats(shape):
    return (round(abs(shape.Volume), 4), len(shape.Solids), len(shape.Faces), len(shape.Edges), len(shape.Vertexes))


def fingerprint(doc):
    def shape(o):
        s = getattr(o, "Shape", None)
        return None if s is None or s.isNull() or not s.Faces else stats(s)
    return sorted((o.Name, o.TypeId, shape(o), tuple(o.State), bool(getattr(o, "Visibility", True))) for o in doc.Objects)


def steps(items):
    """What Gui.commands.batch_steps builds: one step per (operation, params)."""
    return [{"id": "s%d" % number, "operation": op, "params": params}
            for number, (op, params) in enumerate(items, 1)]


def vol(obj):
    return abs(obj.Shape.Volume)


def committed_batch(label, doc, graph, run, items, expect):
    """Run *items* as one batch; check one undo step, that `expect(doc)` holds, and that undo restores all."""
    before, undo = fingerprint(doc), doc.UndoCount
    result = run("CAD.BATCH", steps=steps(items))
    check("%s: batch succeeded (%s)" % (label, getattr(result, "message", "")), result.succeeded)
    check("%s: one undo step (%d -> %d)" % (label, undo, doc.UndoCount), doc.UndoCount == undo + 1)
    expect(doc)
    after = fingerprint(doc)
    doc.undo()
    check("%s: undo restores every object" % label, fingerprint(doc) == before)
    doc.redo()
    doc.recompute()
    ok = fingerprint(doc) == after
    check("%s: redo re-applies" % label, ok)
    if not ok:
        print("  redo diff: %s" % (set(map(str, fingerprint(doc))) ^ set(map(str, after))), flush=True)
    doc.undo()
    return result


def failing_batch(label, doc, graph, run, items):
    """The last step is refused: the model, head and undo stack are exactly as before."""
    before, undo, head = fingerprint(doc), doc.UndoCount, graph.head
    result = run("CAD.BATCH", steps=steps(items))
    check("%s: a failing step fails the batch" % label, not result.succeeded)
    check("%s: nothing kept (model, head, undo stack unchanged)" % label,
          fingerprint(doc) == before and graph.head == head and doc.UndoCount == undo)


def face_of_kind(shape, kind, nth=0):
    found = [i + 1 for i, f in enumerate(shape.Faces) if f.Surface.__class__.__name__ == kind]
    return found[nth]


def top_face(shape):
    return max(range(len(shape.Faces)), key=lambda i: shape.Faces[i].CenterOfMass.z) + 1


def results_of(doc, graph, run, label, items, originals, key=vol, minimum=1.0):
    """Commit *items* as one batch: one undo step, one new result per target, each changed against its original.
    Undo removes every result; redo brings them back. Returns the result object names."""
    before, undo = fingerprint(doc), doc.UndoCount
    names_before = {o.Name for o in doc.Objects}
    result = run("CAD.BATCH", steps=steps(items))
    check("%s: batch succeeded (%s)" % (label, getattr(result, "message", "")), result.succeeded)
    check("%s: one undo step (%d -> %d)" % (label, undo, doc.UndoCount), doc.UndoCount == undo + 1)
    made = [e.identifier for e in result.created]
    check("%s: one result per target (%s)" % (label, made), len(made) == len(originals))
    changed = [round(key(doc.getObject(n)), 3) for n in made] if len(made) == len(originals) else []
    was = [round(key(o), 3) for o in originals]
    check("%s: every target changed (%s vs %s)" % (label, changed, was),
          len(changed) == len(was) and all(abs(c - w) >= minimum for c, w in zip(changed, was)))
    after = fingerprint(doc)
    doc.undo()
    check("%s: undo restores every object" % label,
          fingerprint(doc) == before and {o.Name for o in doc.Objects} == names_before)
    doc.redo()
    doc.recompute()
    ok = fingerprint(doc) == after
    check("%s: redo re-applies" % label, ok)
    if not ok:
        print("  redo diff: %s" % (set(map(str, fingerprint(doc))) ^ set(map(str, after))), flush=True)
    doc.undo()
    return made


def holed(x, y, z, fillet=False):
    """A 20 mm cube with a through hole (r 3) and one rounded vertical edge, for Fill's variants."""
    body = box(x, y, z).cut(Part.makeCylinder(3, 20, FoamApp.Vector(x + 10, y + 10, z)))
    if fillet:
        edge = next(i for i, e in enumerate(body.Edges)
                    if abs(e.CenterOfMass.x - (x + 20)) < 1e-6 and abs(e.CenterOfMass.y - (y + 20)) < 1e-6
                    and e.Length > 19)
        body = body.makeFillet(2.5, [body.Edges[edge]])
    return body


def main():
    # ------------------------------------------------------------------ Offset Face across bodies
    doc, graph, facade, run = session("ms_offset")
    a, b = solid(doc, "A", box(0, 0, 0)), solid(doc, "B", box(40, 0, 0, 20, 20, 30))
    ta, tb = top_face(a.Shape), top_face(b.Shape)
    items = [("DIRECT.OFFSET.FACE", dict(base="A", faces=[ta], distance=mm(2))),
             ("DIRECT.OFFSET.FACE", dict(base="B", faces=[tb], distance=mm(2)))]
    results_of(doc, graph, run, "Offset", items, [a, b])
    failing_batch("Offset", doc, graph, run,
                  [items[0], ("DIRECT.OFFSET.FACE", dict(base="B", faces=[99], distance=mm(2)))])
    FoamApp.closeDocument(doc.Name)

    # ------------------------------------------------------------------ Fill across bodies (three variants)
    doc, graph, facade, run = session("ms_fill")
    p = solid(doc, "P", holed(0, 0, 0, fillet=True))
    q = solid(doc, "Q", holed(40, 0, 0, fillet=True))
    hole = {n: face_of_kind(o.Shape, "Cylinder") for n, o in (("P", p), ("Q", q))}
    # the cylinder the hole makes is the first cylinder; the fillet's cylinder is the other one
    cyls = {n: [i + 1 for i, f in enumerate(o.Shape.Faces) if f.Surface.__class__.__name__ == "Cylinder"]
            for n, o in (("P", p), ("Q", q))}
    print("cylinder faces:", cyls, flush=True)
    from math import isclose
    def radius(o, i):
        return o.Shape.Faces[i - 1].Surface.Radius
    holes = {n: next(i for i in cyls[n] if isclose(radius(o, i), 3.0)) for n, o in (("P", p), ("Q", q))}
    rounds = {n: next(i for i in cyls[n] if not isclose(radius(o, i), 3.0)) for n, o in (("P", p), ("Q", q))}
    for label, op, faces in (("Fill face set", "DIRECT.FILL.FACE_SET", holes),
                             ("Fill holes", "DIRECT.FILL.HOLE", holes),
                             ("Fill round", "DIRECT.FILL.ROUND", rounds)):
        items = [(op, dict(base="P", faces=[faces["P"]])), (op, dict(base="Q", faces=[faces["Q"]]))]
        results_of(doc, graph, run, label, items, [p, q])
        failing_batch(label, doc, graph, run, [items[0], (op, dict(base="Q", faces=[99]))])
    FoamApp.closeDocument(doc.Name)


    # ------------------------------------------------------------------ Fillet and Chamfer across bodies
    doc, graph, facade, run = session("ms_edges")
    a, b = solid(doc, "A", box(0, 0, 0)), solid(doc, "B", box(40, 0, 0, 20, 20, 30))

    def vertical_edge(shape):
        return next(i + 1 for i, e in enumerate(shape.Edges)
                    if e.Length > 19 and abs(e.CenterOfMass.x - shape.BoundBox.XMax) < 1e-6
                    and abs(e.CenterOfMass.y - shape.BoundBox.YMax) < 1e-6)

    ea, eb = vertical_edge(a.Shape), vertical_edge(b.Shape)
    items = [("CAD.FILLET", dict(base="A", edges=[ea], radius=mm(2))),
             ("CAD.FILLET", dict(base="B", edges=[eb], radius=mm(2)))]
    results_of(doc, graph, run, "Fillet", items, [a, b], minimum=0.5)
    failing_batch("Fillet", doc, graph, run, [items[0], ("CAD.FILLET", dict(base="B", edges=[99], radius=mm(2)))])
    items = [("CAD.CHAMFER", dict(base="A", mode="equal", edges=[ea], distance=mm(2))),
             ("CAD.CHAMFER", dict(base="B", mode="equal", edges=[eb], distance=mm(2)))]
    results_of(doc, graph, run, "Chamfer", items, [a, b], minimum=0.5)
    failing_batch("Chamfer", doc, graph, run,
                  [items[0], ("CAD.CHAMFER", dict(base="B", mode="equal", edges=[99], distance=mm(2)))])
    FoamApp.closeDocument(doc.Name)

    # ------------------------------------------------------------------ Merge of three or more bodies
    doc, graph, facade, run = session("ms_merge")
    a = solid(doc, "A", box(0, 0, 0, 30, 30, 30))
    b = solid(doc, "B", box(20, 10, 5, 30, 30, 30))
    c = solid(doc, "C", Part.makeCylinder(8, 60, FoamApp.Vector(15, 40, -5)))
    reference = a.Shape.fuse([b.Shape, c.Shape]).removeSplitter()
    undo, before = doc.UndoCount, fingerprint(doc)
    result = run("DIRECT.COMBINE.MERGE", base="A", tool="B", tools=["B", "C"], refine=True)
    check("Merge 3: succeeded (%s)" % getattr(result, "message", ""), result.succeeded)
    check("Merge 3: one undo step (%d -> %d)" % (undo, doc.UndoCount), doc.UndoCount == undo + 1)
    made = [e.identifier for e in result.created]
    merged = doc.getObject(made[0]) if made else None
    check("Merge 3: one result", len(made) == 1)
    print("  merge: single op %s, reference %s" % (stats(merged.Shape) if merged else None, stats(reference)), flush=True)
    check("Merge 3: the result holds all three bodies (volume %.2f vs reference %.2f)"
          % (vol(merged), abs(reference.Volume)), merged is not None and abs(vol(merged) - abs(reference.Volume)) < 1e-4)
    hidden = [n for n in ("A", "B", "C") if not doc.getObject(n).Visibility]
    check("Merge 3: operands kept, nothing deleted (%s)" % [o.Name for o in doc.Objects],
          all(doc.getObject(n) is not None for n in ("A", "B", "C")))
    doc.undo()
    check("Merge 3: undo restores", fingerprint(doc) == before)
    failing = run("DIRECT.COMBINE.MERGE", base="A", tool="B", tools=["B", "Missing"], refine=True)
    check("Merge 3: a missing tool is refused and nothing is kept",
          not failing.succeeded and fingerprint(doc) == before and doc.UndoCount == undo)
    FoamApp.closeDocument(doc.Name)

    # CAD.BODY.MERGE ("Merge as PartDesign Body") takes the whole tool list in one operation
    for kind, reference in (("fuse", lambda a, ts: a.fuse(ts).removeSplitter()), ("cut", lambda a, ts: a.cut(ts))):
        doc, graph, facade, run = session("ms_bodymerge")
        a = solid(doc, "A", box(0, 0, 0, 30, 30, 30))
        solid(doc, "B", box(10, 10, 10, 30, 30, 30))
        solid(doc, "C", Part.makeCylinder(12, 60, FoamApp.Vector(18, 18, -10)))
        solid(doc, "D", Part.makeSphere(12, FoamApp.Vector(25, 5, 25)))
        want = stats(reference(a.Shape, [doc.B.Shape, doc.C.Shape, doc.D.Shape]))
        undo = doc.UndoCount
        result = run("CAD.BODY.MERGE", base="A", tools=["B", "C", "D"], type=kind)
        boolean = next((o for o in doc.Objects if o.TypeId == "PartDesign::Boolean"), None)
        check("Body merge (%s) of 4 bodies: succeeded, one undo step (%s)" % (kind, getattr(result, "message", "")),
              result.succeeded and doc.UndoCount == undo + 1)
        check("Body merge (%s): every tool is in the Boolean and the shape equals one boolean (%s vs %s)"
              % (kind, stats(boolean.Shape) if boolean else None, want),
              boolean is not None and len(boolean.Group) == 3 and stats(boolean.Shape) == want)
        FoamApp.closeDocument(doc.Name)

    # ------------------------------------------------------------------ Subtract / Intersect of three or more: chained vs single
    # A chain of two-body booleans in one CAD.BATCH is offered by the GUI only where it gives the same solid as one
    # boolean over all the tools. Subtract has a true single boolean (OCCT cut with a list of tools). Intersect has
    # none: OCCT's common(list) is the base with the UNION of the tools, so the reference is the nested form
    # A common (B common (C common D)), associated the other way round from the chain.
    V = FoamApp.Vector
    cases = {
        "Subtract": ("DIRECT.COMBINE.SUBTRACT", lambda base, tools: base.cut(tools), [
            ("box, cylinder, sphere", box(0, 0, 0, 30, 30, 30),
             [box(10, 10, 10, 30, 30, 30), Part.makeCylinder(8, 60, V(20, 20, -10)), Part.makeSphere(12, V(25, 5, 25))]),
            ("two slabs split the base in three", box(0, 0, 0, 60, 20, 20),
             [box(15, -5, -5, 6, 30, 30), box(40, -5, -5, 6, 30, 30)]),
            ("overlapping tools, flush faces", box(0, 0, 0, 30, 30, 30),
             [box(0, 0, 20, 30, 30, 10), box(0, 0, 15, 12, 30, 15), Part.makeCylinder(5, 30, V(20, 15, 0))]),
            ("four tools, disjoint pockets", box(0, 0, 0, 40, 40, 20),
             [Part.makeCylinder(4, 30, V(10, 10, -5)), Part.makeCylinder(4, 30, V(30, 10, -5)),
              Part.makeCylinder(4, 30, V(10, 30, -5)), Part.makeSphere(6, V(30, 30, 20))]),
        ]),
        "Intersect": ("DIRECT.COMBINE.INTERSECT", lambda base, tools: base.common(
            __import__("functools").reduce(lambda inner, tool: tool.common(inner), reversed(tools[:-1]), tools[-1])), [
            ("box, box, cylinder", box(0, 0, 0, 30, 30, 30),
             [box(10, 10, 10, 30, 30, 30), Part.makeCylinder(12, 60, V(18, 18, -10))]),
            ("box, big cylinder, sphere", box(0, 0, 0, 30, 30, 30),
             [box(10, 10, 10, 30, 30, 30), Part.makeCylinder(12, 60, V(18, 18, -10)), Part.makeSphere(12, V(25, 5, 25))]),
            ("box, cylinder, sphere (small lens)", box(0, 0, 0, 30, 30, 30),
             [box(10, 10, 10, 30, 30, 30), Part.makeCylinder(8, 60, V(20, 20, -10)), Part.makeSphere(12, V(25, 5, 25))]),
        ]),
    }
    agree = {"Subtract": [], "Intersect": []}
    for label, (op, single, fixtures) in cases.items():
        for title, base_shape, tool_shapes in fixtures:
            doc, graph, facade, run = session("ms_chain")
            solid(doc, "A", base_shape)
            names = []
            for number, shape in enumerate(tool_shapes):
                names.append("T%d" % number)
                solid(doc, names[-1], shape)
            reference = single(doc.A.Shape, [doc.getObject(n).Shape for n in names]).removeSplitter()
            chain = [(op, dict(base="A", tool=names[0], refine=True))]
            for number, name in enumerate(names[1:], 1):
                chain.append((op, dict(base=OutputRef("s%d" % number), tool=name, refine=True)))
            before, undo = fingerprint(doc), doc.UndoCount
            result = run("CAD.BATCH", steps=steps(chain))
            check("%s chain, %s: batch succeeded (%s)" % (label, title, getattr(result, "message", "")), result.succeeded)
            if result.succeeded:
                check("%s chain, %s: one undo step (%d -> %d)" % (label, title, undo, doc.UndoCount),
                      doc.UndoCount == undo + 1)
                made = [e.identifier for e in result.created]
                got, want = stats(doc.getObject(made[-1]).Shape), stats(reference)
                same = got == want
                agree[label].append(same)
                print("  %s MEASURED, %s: chained %s vs single %s  (volume, solids, faces, edges, vertices) -> %s"
                      % (label, title, got, want, "same" if same else "DIFFERENT"), flush=True)
                doc.undo()
                check("%s chain, %s: undo restores every object" % (label, title), fingerprint(doc) == before)
            FoamApp.closeDocument(doc.Name)
    # the outcome the GUI relies on (Gui.commands_direct.CHAINED_COMBINE)
    check("Subtract chain equals one boolean over all tools on every fixture: row is offered (%s)" % agree["Subtract"],
          bool(agree["Subtract"]) and all(agree["Subtract"]))
    check("Intersect chain differs from the nested single boolean on a fixture: row stays absent (%s)" % agree["Intersect"],
          not all(agree["Intersect"]))

    doc, graph, facade, run = session("ms_chain_far")
    solid(doc, "A", box(0, 0, 0, 30, 30, 30))
    solid(doc, "B", box(10, 10, 10, 30, 30, 30))
    solid(doc, "Far", box(500, 500, 500))
    before, undo = fingerprint(doc), doc.UndoCount
    result = run("CAD.BATCH", steps=steps([
        ("DIRECT.COMBINE.SUBTRACT", dict(base="A", tool="B", refine=True)),
        ("DIRECT.COMBINE.SUBTRACT", dict(base=OutputRef("s1"), tool="Far", refine=True))]))
    print("  subtract with a tool that misses the base: succeeded=%s message=%s" % (result.succeeded, result.message), flush=True)
    check("Subtract chain: a failing step rolls back the whole chain" if not result.succeeded else
          "Subtract chain: a tool that misses the base is a no-op step (the chain still commits as one step)",
          (not result.succeeded and fingerprint(doc) == before and doc.UndoCount == undo)
          or (result.succeeded and doc.UndoCount == undo + 1))
    failing_batch("Subtract chain", doc, graph, run, [
        ("DIRECT.COMBINE.SUBTRACT", dict(base="A", tool="B", refine=True)),
        ("DIRECT.COMBINE.SUBTRACT", dict(base=OutputRef("s1"), tool="Missing", refine=True))])
    FoamApp.closeDocument(doc.Name)

    print("passed %d / failed %d" % (passed, failed), flush=True)


main()
