# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check: what happens around a feature whose inputs stand in different parts (F-21-1).

Another input is picked, the result or an input is deleted, the command runs in a batch or before an earlier feature,
the part is an assembly, an input is a linked occurrence, two files are open with the same names. In every case the
shape is the one the model shows, and the hidden stand-ins never show up or stay behind. See _moved_inputs.py.

FoamCADCmd runs this file as a module named after it, so the checks run at import.
Run:  FoamCADCmd Test/moved_inputs_edit_check.py      Judged by [PASS]/[FAIL] lines.
"""

from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _moved_inputs as env  # noqa: E402
from _moved_inputs import (  # noqa: E402
    FRAMES, FoamApp, Placement, Rotation, Session, V, above, add, box, build, check, mm, results, same, seen)

A, B, C = box(), box(60, 20, 10), box(-50, -10, 5)
SMALL = [(10, 10), (30, 10), (30, 30), (10, 30)]
BODY = ("body", 100, 50, 40, 0, 0, 0)


def stand_ins(doc):
    return [o.Name for o in doc.Objects if hasattr(o, "BoundInput")]


def case(function):
    session = Session()
    try:
        function(session)
    except Exception as exc:  # noqa: BLE001 - a crash is a FAIL line, not a silent stop
        env.traceback.print_exc()
        check("%s ran without an exception" % function.__name__, False, exc)
    finally:
        session.close()


def world(shape):
    b = shape.optimalBoundingBox(False)
    return [[round(v, 2) + 0.0 for v in (b.XMin, b.YMin, b.ZMin, b.XMax, b.YMax, b.ZMax,
                                          sum(s.Volume for s in shape.Solids), shape.Area, shape.Length)]]


def fused(session, inputs):
    build(session, "nested", inputs)
    answer = session.run("CAD.BOOLEAN.FUSE", base="A", tool="B")
    fuse = results(session, answer)[0]
    check("the control, a fuse of two parts, is right", same(world(A.fuse(B)), [seen(fuse)]), seen(fuse))
    return fuse


def another_input(session):
    doc = session.doc
    fuse = fused(session, [("A", A), ("B", B), ("C", C)])
    answer = session.run("CAD.FEATURE.EDIT", object=fuse.Name, reattach_property="Shapes", reattach_replace="B",
                         reattach_to="C")
    check("another input of a third part: the shape", answer.succeeded and same(world(A.fuse(C)), [seen(fuse)]),
          answer.message or seen(fuse))
    said = str([a.payload.get("change") for a in answer.artifacts if isinstance(a.payload, dict)])
    check("another input of a third part: the names of the inputs in the answer", "B -> C" in said and "Here" not in said,
          said)
    check("another input of a third part: one stand-in is left", len(stand_ins(doc)) == 1, stand_ins(doc))
    near = add(doc, "D", C, FRAMES[0])
    doc.PartA.addObject(near)
    doc.recompute()
    answer = session.run("CAD.FEATURE.EDIT", object=fuse.Name, reattach_property="Shapes", reattach_replace="C",
                         reattach_to="D")
    check("an input of the same part instead: linked itself, no stand-in left",
          answer.succeeded and same(world(A.fuse(C)), [seen(fuse)]) and not stand_ins(doc) and near in fuse.OutList,
          answer.message or (seen(fuse), stand_ins(doc)))


def another_face(session):
    doc = session.doc
    build(session, "nested", [("A", BODY), ("T", above(90)), ("U", above(70)), ("S", SMALL)])
    answer = session.run("CAD.PAD", profile="S", body="A", end_condition="up_to_face", up_to_face="T.Face1")
    check("a pad up to the face of another part ends there", answer.succeeded and abs(seen(doc.A)[5] - 90) < 0.1,
          answer.message or seen(doc.A))
    pad = next(o for o in doc.A.Group if o.TypeId == "PartDesign::Pad")
    answer = session.run("CAD.FEATURE.EDIT", object=pad.Name, reattach_property="UpToFace", reattach_to="U")
    check("another face for the pad: it ends there", answer.succeeded and abs(seen(doc.A)[5] - 70) < 0.1,
          answer.message or seen(doc.A))
    check("another face for the pad: one stand-in is left", len(stand_ins(doc)) == 1, stand_ins(doc))


def deleted(session):
    doc = session.doc
    fuse = fused(session, [("A", A), ("B", B)])
    shown = (doc.A.Visibility, doc.B.Visibility)
    stood = [(o.getParentGeoFeatureGroup(), seen(o)) for o in (doc.A, doc.B)]
    answer = session.run("CAD.DELETE", objects=["B"])
    text = str(answer.message or "") + str(answer.warnings or "")
    check("deleting an input in use: refused, and the fuse is named as its user",
          not answer.succeeded and fuse.Label in text and "Here" not in text and "in place" not in text, text)
    answer = session.run("CAD.DELETE", objects=[fuse.Name])
    check("deleting the result: carried out, no stand-in left",
          answer.succeeded and doc.getObject("A") and doc.getObject("B") and not stand_ins(doc),
          answer.message or [o.Name for o in doc.Objects])
    check("deleting the result: both inputs stay in their parts, where they were",
          [(o.getParentGeoFeatureGroup(), seen(o)) for o in (doc.A, doc.B)] == stood,
          [(o.getParentGeoFeatureGroup() and o.getParentGeoFeatureGroup().Name, seen(o)) for o in (doc.A, doc.B)])
    check("deleting the result: both inputs are shown again", shown == (False, False)
          and doc.A.Visibility and doc.B.Visibility, (shown, doc.A.Visibility, doc.B.Visibility))


def in_a_batch(session):
    doc = session.doc
    build(session, "nested", [("A", A), ("B", B)])
    answer = session.run("CAD.BATCH", steps=[
        {"id": "one", "operation": "CAD.BOOLEAN.FUSE", "params": {"base": "A", "tool": "B", "name": "Both"}},
        {"id": "two", "operation": "CAD.FILLET", "params": {"base": "Both", "edges": [1], "radius": mm(2)}}])
    both = doc.getObject("Both")
    check("in a batch: the shape", answer.succeeded and both is not None and same(world(A.fuse(B)), [seen(both)]),
          answer.message or (both and seen(both)))
    made = [r.identifier for r in answer.created or []]
    check("in a batch: no stand-in among the results", not set(made) & set(stand_ins(doc)), made)


def before_a_feature(session):
    doc = session.doc
    build(session, "nested", [("A", A), ("B", B)])
    answer = session.run("CAD.FILLET", base="A", edges=[1], radius=mm(2), name="Round")
    check("before a feature: control, the fillet", answer.succeeded, answer.message)
    answer = session.run("CAD.HISTORY.INSERT", after="A", operation="CAD.BOOLEAN.CUT",
                         params={"base": "A", "tool": "B", "name": "Notch"})
    cut = doc.getObject("Notch")
    check("before a feature: the shape", answer.succeeded and cut is not None and same(world(A.cut(B)), [seen(cut)]),
          answer.message or (cut and seen(cut)))


def assembly(session):
    doc = session.doc
    home = doc.addObject("Assembly::AssemblyObject", "Unit")
    home.addObject(add(doc, "A", A, FRAMES[0]))
    home.Placement = FRAMES[0]
    part = doc.addObject("App::Part", "PartB")
    part.addObject(add(doc, "B", B, FRAMES[1]))
    part.Placement = FRAMES[1]
    doc.recompute()
    answer = session.run("CAD.BOOLEAN.FUSE", base="A", tool="B")
    made = results(session, answer)
    check("the part is an assembly: the shape", answer.succeeded and same(world(A.fuse(B)), [seen(o) for o in made]),
          answer.message or [seen(o) for o in made])
    home.Placement = Placement(V(0, 0, 7), Rotation()) * home.Placement
    doc.recompute()
    lifted = A.copy()
    lifted.translate(V(0, 0, 7))
    check("the part is an assembly: follows when it is moved",
          bool(made) and same(world(lifted.fuse(B)), [seen(o) for o in made]), [seen(o) for o in made])


def occurrence(session):
    doc = session.doc
    build(session, "nested", [("A", A)])
    source = doc.addObject("Part::Feature", "Source")
    source.Shape = box(0, 0, 0)
    home = doc.addObject("Assembly::AssemblyObject", "Unit")
    link = home.newObject("App::Link", "Occurrence")
    link.LinkedObject = source
    home.Placement = FRAMES[1]
    link.Placement = FRAMES[1].inverse() * Placement(V(60, 20, 10), Rotation())
    doc.recompute()
    answer = session.run("CAD.BOOLEAN.FUSE", base="A", tool="Occurrence")
    made = [seen(o) for o in results(session, answer)]
    right = answer.succeeded and same(world(A.fuse(B)), made)
    check("a linked occurrence as input: the shape, or a refusal with a reason",
          right or not answer.succeeded and "Occurrence" in str(answer.message), answer.message or made)
    print("     occurrence:", "right" if right else answer.message, flush=True)


def two_files(session):
    fuse = fused(session, [("A", A), ("B", B)])
    path = str(Path(tempfile.mkdtemp()) / "second.foamcad")
    session.doc.saveCopy(path)
    first, name = session.doc, fuse.Name
    second = Session(FoamApp.openDocument(path))
    try:
        doc = second.doc
        check("two files open: the second shows the same shape", same(world(A.fuse(B)), [seen(doc.getObject(name))]))
        doc.PartB.Placement = Placement(V(0, 0, 7), Rotation()) * doc.PartB.Placement
        doc.recompute()
        first.recompute()
        lifted = B.copy()
        lifted.translate(V(0, 0, 7))
        check("two files open: a move in the second changes only the second",
              same(world(A.fuse(lifted)), [seen(doc.getObject(name))])
              and same(world(A.fuse(B)), [seen(first.getObject(name))]))
        doc.addObject("App::Part", "PartC").addObject(add(doc, "C", C, FRAMES[2]))
        doc.PartC.Placement = FRAMES[2]
        doc.recompute()
        answer = second.run("CAD.BOOLEAN.CUT", base=name, tool="C")
        check("two files open: a new cut in the second",
              answer.succeeded and same(world(A.fuse(lifted).cut(C)), [seen(o) for o in results(second, answer)]),
              answer.message)
    finally:
        second.close()


def several_targets(session):
    build(session, "nested", [("A", A), ("B", B)])
    answer = session.run("CAD.SCALE", target=["A", "B"], factor=mm(2, "ratio"), about="A.Vertex1", copy=True)
    made = sorted(seen(o) for o in results(session, answer))
    point = A.Vertex1.Point
    want = []
    for shape in (A, B):
        grown = shape.copy()
        grown.scale(2.0, point)
        want += world(grown)
    check("two targets in two parts, scaled about one corner", answer.succeeded and same(sorted(want), made),
          answer.message or (made, sorted(want)))


started = time.time()
env.watchdog()
for function in (another_input, another_face, deleted, in_a_batch, before_a_feature, assembly, occurrence, two_files,
                 several_targets):
    case(function)
env.finish("moved_inputs_edit_check", started)
