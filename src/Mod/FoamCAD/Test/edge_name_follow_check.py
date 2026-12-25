# SPDX-License-Identifier: LGPL-2.1-or-later
"""Native FoamCADCmd check of BUG-5054: links keep their edge and face when the shape under them is computed again.

A name in an element map holds numbers of strings. Up to 1.1.6 the first use of a string gave it an index of its
own ("#2:1"), a later use did not ("#2"): the first change of a pad's length renamed its upright edges, and a loose
fillet on one turned Invalid. fixtures/bug5054_names_116.foamcad was saved by such a program (FOAMCAD_5054_MAKE=<file>
makes this script write it instead of checking).

A change that another document computed (the window's worker) brings a table of strings of its own, where the same
number is another string: a link that is not in the change set must be followed by the text of its name.
fixtures/bug5054_right_1f.foamcad and bug5054_broken_1f.foamcad were made with the ribbon of the published 1.1.6; in the
second one an edit had already lost the names of three rounds.

    python Distribution/run_checks.py --filter edge_name_follow_check --no-units
"""

from __future__ import annotations

import os
import re
import shutil
import sys
import tempfile
import traceback
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from uuid import uuid4

import FoamApp
import Part
from FoamApp import Vector

OLD_FILE = Path(__file__).resolve().parent / "fixtures" / "bug5054_names_116.foamcad"
RESULTS, FAILED = [], []


def check(label, ok, detail=""):
    RESULTS.append(bool(ok))
    if ok:
        print(f"[PASS] BUG-5054 {label}", flush=True)
    else:  # at the end, because the evidence keeps the last lines only
        FAILED.append(f"[FAIL] BUG-5054 {label}  ({detail})")


def rectangle(sketch, x0, y0, x1, y1):
    p = [Vector(x0, y0, 0), Vector(x1, y0, 0), Vector(x1, y1, 0), Vector(x0, y1, 0)]
    if sketch.GeometryCount:  # the same lines as before: new ones would be new elements
        lines = sketch.Geometry
        for i, line in enumerate(lines):
            line.StartPoint, line.EndPoint = p[i], p[(i + 1) % 4]
        sketch.Geometry = lines
    else:
        sketch.Geometry = [Part.LineSegment(p[i], p[(i + 1) % 4]) for i in range(4)]


def pad(doc, name, box, height):
    sketch = doc.addObject("Sketcher::SketchObject", name + "Sketch")
    rectangle(sketch, *box)
    made = doc.addObject("Part::Extrusion", name)
    made.Base, made.DirMode, made.LengthFwd, made.Solid = sketch, "Normal", height, True
    return made


def edge_at(shape, x, y):
    """The number of the upright edge at (x, y), 0 without one."""
    for number, edge in enumerate(shape.Edges, 1):
        if all(abs(v.X - x) < 1e-6 and abs(v.Y - y) < 1e-6 for v in edge.Vertexes) and len(edge.Vertexes) == 2:
            return number
    return 0


def top_face(shape):
    return max(range(1, len(shape.Faces) + 1), key=lambda i: shape.Faces[i - 1].CenterOfMass.z)


#: link holder -> (its property, the shape it points into, the place of its edge; None: the top face)
USERS = {
    "Round": ("EdgeLinks", "Pad", (20, 12)), "Bevel": ("EdgeLinks", "Pad", (-20, 12)),
    "OnTop": ("AttachmentSupport", "Pad", None), "Hollow": ("Faces", "Pad", None),
    "MarkEdge": ("Ref", "Pad", (20, -12)), "MarkFace": ("Ref", "Pad", None),
    "RoundFused": ("EdgeLinks", "Fused", (60, 12)),
}


def build(doc):
    pad(doc, "Pad", (-20, -12, 20, 12), 20)
    pad(doc, "Other", (0, -5, 60, 12), 20)
    third = pad(doc, "Third", (-20, -12, 20, 12), 20)
    fused = doc.addObject("Part::MultiFuse", "Fused")
    fused.Shapes = [third, doc.Other]
    doc.recompute()
    for name, kind in (("Round", "Part::Fillet"), ("Bevel", "Part::Chamfer"), ("RoundFused", "Part::Fillet")):
        _prop, base, place = USERS[name]
        obj = doc.addObject(kind, name)
        obj.Base = doc.getObject(base)
        obj.Edges = [(edge_at(obj.Base.Shape, *place), 1.0, 1.0)]
    top = f"Face{top_face(doc.Pad.Shape)}"
    sketch = doc.addObject("Sketcher::SketchObject", "OnTop")
    sketch.AttachmentSupport, sketch.MapMode = [(doc.Pad, (top,))], "FlatFace"
    hollow = doc.addObject("Part::Thickness", "Hollow")
    hollow.Faces, hollow.Value = (doc.Pad, [top]), 1.0
    for name, sub in (("MarkEdge", f"Edge{edge_at(doc.Pad.Shape, 20, -12)}"), ("MarkFace", top)):
        mark = doc.addObject("App::FeaturePython", name)
        mark.addProperty("App::PropertyLinkSub", "Ref")
        mark.Ref = (doc.Pad, [sub])
    # and in a Body, without FoamCAD's Python repair of dress-ups
    body = doc.addObject("PartDesign::Body", "Body")
    sketch = body.newObject("Sketcher::SketchObject", "BodySketch")
    rectangle(sketch, -20, -12, 20, 12)
    solid = body.newObject("PartDesign::Pad", "BodyPad")
    solid.Profile, solid.Length = sketch, 20
    doc.recompute()
    blend = body.newObject("PartDesign::Fillet", "BodyRound")
    blend.Base, blend.Radius = (solid, [f"Edge{edge_at(solid.Shape, 20, 12)}"]), 1.0
    doc.recompute()


def links(obj, prop):
    value = getattr(obj, prop)
    if isinstance(value, list):
        value = value[0]
    return value


def wrong(doc):
    """What is not as it was made: {holder: (state, what its link names now)}."""
    out = {}
    for name, (prop, base, place) in list(USERS.items()) + [("BodyRound", ("Base", "BodyPad", (20, 12)))]:
        obj, shape = doc.getObject(name), doc.getObject(base).Shape
        want = f"Face{top_face(shape)}" if place is None else f"Edge{edge_at(shape, *place)}"
        got = [str(s) for s in links(obj, prop)[1]]
        if got != [want] or "Invalid" in obj.State or "Error" in obj.State:
            out[name] = (obj.State, got, "not " + want)
    height = doc.Pad.Shape.BoundBox.ZMax
    if "OnTop" not in out and abs(doc.OnTop.Placement.Base.z - height) > 1e-6:
        out["OnTop"] = ("at", doc.OnTop.Placement.Base.z, "not", height)
    if "Round" not in out:  # the rounded corner, not another one
        shape = doc.Round.Shape
        if edge_at(shape, 20, 12) or not edge_at(shape, 20, -12):
            out["Round"] = ("another corner is round",)
    return out


def lengthen(doc, length):
    for name in ("Pad", "Other", "Third"):
        doc.getObject(name).LengthFwd = length
    doc.BodyPad.Length = length
    doc.recompute()


def names(shape):
    return [shape.getElementMappedName(f"{kind}{i}") for kind, count in
            (("Vertex", len(shape.Vertexes)), ("Edge", len(shape.Edges)), ("Face", len(shape.Faces)))
            for i in range(1, count + 1)]


def plain_document():
    doc = FoamApp.newDocument("Plain")
    build(doc)
    check("made: every link is right", not wrong(doc), wrong(doc))
    before = {o: names(doc.getObject(o).Shape) for o in ("Pad", "Fused", "BodyPad")}
    lengthen(doc, 30)
    check("a plain document, the length changed once", not wrong(doc), wrong(doc))
    for name, old in before.items():
        new = names(doc.getObject(name).Shape)
        check(f"{name}: a new length renames no element", new == old,
              [(a, b) for a, b in zip(old, new) if a != b][:4])
    for length in (31, 44, 12):
        lengthen(doc, length)
    check("the length changed three times more", not wrong(doc), wrong(doc))
    for sketch in ("PadSketch", "ThirdSketch", "BodySketch"):
        doc.getObject(sketch).touch()
    doc.recompute()
    check("the sketches computed again", not wrong(doc), wrong(doc))
    FoamApp.closeDocument(doc.Name)


def undo():
    doc = FoamApp.newDocument("Undo")
    doc.UndoMode = 1
    build(doc)
    doc.openTransaction("length")
    lengthen(doc, 30)
    doc.commitTransaction()
    doc.undo()
    doc.recompute()
    check("undo", not wrong(doc) and doc.Pad.Shape.BoundBox.ZMax < 21, wrong(doc))
    doc.redo()
    doc.recompute()
    check("redo", not wrong(doc) and doc.Pad.Shape.BoundBox.ZMax > 29, wrong(doc))
    lengthen(doc, 33)
    check("another length after undo and redo", not wrong(doc), wrong(doc))
    FoamApp.closeDocument(doc.Name)


def file(label, source):
    """Open, change, save, open, change."""
    with tempfile.TemporaryDirectory() as folder:
        target = Path(folder) / "again.foamcad"
        doc = FoamApp.openDocument(str(source), True)
        check(f"{label}: opened", not wrong(doc), wrong(doc))
        lengthen(doc, 30)
        check(f"{label}: length changed", not wrong(doc), wrong(doc))
        lengthen(doc, 35)
        check(f"{label}: changed again", not wrong(doc), wrong(doc))
        doc.saveAs(str(target))
        FoamApp.closeDocument(doc.Name)
        doc = FoamApp.openDocument(str(target), True)
        check(f"{label}: saved and opened again", not wrong(doc), wrong(doc))
        lengthen(doc, 22)
        check(f"{label}: length changed after that", not wrong(doc), wrong(doc))
        FoamApp.closeDocument(doc.Name)


def new_file():
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / "new.foamcad"
        doc = FoamApp.newDocument("ToSave")
        build(doc)
        doc.saveAs(str(source))
        FoamApp.closeDocument(doc.Name)
        file("a file of this program", source)


def two_elements_one_name():
    """Edge1 was "#n:1<x>" and Edge2 "#n<x>": one string, two elements. The shape made now has one "#n<x>" only.

    Nobody can tell which of the two it is, so both links must be reported as lost, none may name the other edge.
    """
    post = ";:G;XTR;:H77:7,E"
    for label, now in (("both again, one with a duplicate mark", {"Edge1": "", "Edge5": ";D1a"}),
                       ("one of the two is gone", {"Edge7": ""})):
        doc = FoamApp.newDocument("Twins")
        source = pad(doc, "Seed", (0, 0, 1, 1), 1)  # its shape brings the document's own table of strings
        doc.recompute()
        table = source.Shape.Hasher
        text = table.getID("g3v1;SKT")
        number = str(text).split(":")[0]  # `text` keeps it in the table

        def shaped(size, elements):
            shape = Part.makeBox(*size)
            shape.Hasher = table
            shape.ElementMap = {name: element for element, name in elements.items()}
            return shape

        holder = doc.addObject("Part::Feature", "Holder")
        holder.Shape = shaped((10, 20, 30), {"Edge1": number + ":1" + post, "Edge2": number + post,
                                             "Edge3": number + ":1;:Gx" + post})
        marks = []
        for i in (1, 2, 3):
            mark = doc.addObject("App::FeaturePython", f"Mark{i}")
            mark.addProperty("App::PropertyLinkSub", "Ref")
            mark.Ref = (holder, [f"Edge{i}"])
            marks.append(mark)
        moved = {element: number + post + more for element, more in now.items()}
        moved["Edge4"] = number + ";:Gx" + post
        holder.Shape = shaped((11, 23, 37), moved)
        got = [str(links(m, "Ref")[1][0]) for m in marks]
        check(f"two elements that share a string, {label}: both links are lost",
              got[0].startswith("?") and got[1].startswith("?"), got)
        check(f"... {label}: the third, which shares it with none, is followed", got[2] == "Edge4", got)
        FoamApp.closeDocument(doc.Name)


#: the rounds of the combined pulls and how to find their edge by its place
ROUNDS = {"First": lambda s: front_edge(s), "Second": lambda s: edge_at(s, 20, 22)}


def front_edge(shape):
    """The number of the highest edge along x, nearest to -y."""
    top = max(v.Z for v in shape.Vertexes)
    found = [(e.CenterOfMass.y, i) for i, e in enumerate(shape.Edges, 1) if len(e.Vertexes) == 2
             and all(abs(v.Z - top) < 1e-6 for v in e.Vertexes) and abs(e.Vertexes[0].Y - e.Vertexes[1].Y) < 1e-6]
    return min(found)[1] if found else 0


def combined(doc, kind):
    """What the ribbon makes of two pulls, Combine and two rounds: loose features, one round on the other."""
    pad(doc, "Low", (-20, -22, 20, 22), 20)
    pad(doc, "High", (-6, -8, 6, 8), 40)
    base = doc.addObject("Part::MultiFuse", "Fusion")
    base.Shapes = [doc.Low, doc.High]
    doc.recompute()
    for (name, pick), size in zip(ROUNDS.items(), (1.5, 3.0)):
        made = doc.addObject(kind, name)
        made.Base = base
        made.Edges = [(pick(base.Shape), size, size)]
        doc.recompute()
        base = made


def wrong_rounds(doc):
    out = {}
    for name, pick in ROUNDS.items():
        obj = doc.getObject(name)
        want, got = [f"Edge{pick(obj.Base.Shape)}"], list(obj.EdgeLinks[1])
        if got != want or "Invalid" in obj.State or "Error" in obj.State:
            out[name] = (obj.State, got, "not", want)
    return out


def unknown_numbers(shape):
    """The names whose numbers mean nothing in the shape's own table of strings."""
    return [n for n in names(shape) for number in re.findall("#([0-9a-f]+)", str(n))
            if shape.Hasher is None or shape.Hasher.getID(int(number, 16)) is None]


class Window:
    """A document whose changes are computed in a second one, as the window does with its worker.

    `strangers`: every change goes to a new worker, which has numbered that many other strings before.
    """

    def __init__(self, doc, wrong=wrong_rounds, strangers=None):
        self.doc, self.wrong, self.strangers = doc, wrong, strangers
        self.worker, self.sent, self.held = FoamApp.newDocument("Worker"), 0, None
        doc.UndoMode = 1

    def reopen(self, folder):
        """Save, close and open; the new worker has read the same file."""
        path, copy = str(Path(folder) / "window.foamcad"), str(Path(folder) / "worker.foamcad")
        self.doc.saveAs(path)
        self.close()
        self.open(path, copy)

    def open(self, path, copy):
        shutil.copy(path, copy)
        self.doc, self.worker = FoamApp.openDocument(path, True), FoamApp.openDocument(copy, True)
        self.doc.UndoMode = 1
        self.sent = self.doc.ChangeSeq
        self.worker.adoptChangeSeq(self.sent)

    def stranger(self):
        FoamApp.closeDocument(self.worker.Name)
        self.worker, self.sent = FoamApp.newDocument("Worker"), 0
        seed = pad(self.worker, "Seed", (0, 0, 1, 1), 1)
        self.worker.recompute()
        table = seed.Shape.Hasher
        self.worker.removeObject("Seed")
        self.worker.removeObject("SeedSketch")
        seed, table.SaveAll = None, True
        table.SaveAll = False  # forgets what nothing uses
        self.held = [table.getID(f"stranger{i}") for i in range(self.strangers)]

    def compute(self):
        if self.strangers is not None:
            self.stranger()
        data = self.doc.exportChangeSet(self.sent)[0]
        self.worker.applyChangeSet(data, strict=False)
        before = self.worker.ChangeSeq
        self.worker.recompute()
        if self.worker.ChangeSeq != before:
            self.doc.applyChangeSet(self.worker.exportChangeSet(before)[0], strict=False, record=True)
        self.sent = self.doc.ChangeSeq

    def edit(self, label, change):
        self.doc.openTransaction("edit")
        change(self.doc)
        self.compute()
        self.doc.commitTransaction()
        self.tell(label)

    def step(self, label, name):
        getattr(self.doc, name)()
        self.compute()
        self.tell(f"{label}: {name}")

    def tell(self, label):
        bad = self.wrong(self.doc)
        check(label, not bad, bad)
        if label.startswith("broken file"):
            return  # what was not computed since still has the names it was saved with
        for doc in (self.doc, self.worker):
            unread = {o.Name: unknown_numbers(o.Shape) for o in doc.Objects if hasattr(o, "Shape")}
            check(f"{label}: the names can be read", not any(unread.values()), {n: u[:4] for n, u in unread.items() if u})

    def close(self):
        FoamApp.closeDocument(self.worker.Name)
        FoamApp.closeDocument(self.doc.Name)


def combined_pulls(kind):
    label = f"two pulls combined, two {kind[6:]}s, computed by a worker"
    window = Window(FoamApp.newDocument("Combined"))
    combined(window.doc, kind)
    window.tell(f"{label}: made")

    def changes(when):
        for length in (22, 19, 22):
            window.edit(f"{label}{when}: length {length}", lambda d: setattr(d.Low, "LengthFwd", length))
        for step in ("undo", "redo"):
            window.step(label + when, step)
        window.edit(f"{label}{when}: the sketch of the upper one wider",
                    lambda d: rectangle(d.HighSketch, -7, -8, 7, 8))
        for step in ("undo", "redo", "undo"):
            window.step(f"{label}{when}, sketch", step)
        window.edit(f"{label}{when}: the sketch of the lower one touched", lambda d: d.LowSketch.touch())

    changes("")
    with tempfile.TemporaryDirectory() as folder:
        window.reopen(folder)
        window.tell(f"{label}: saved and opened")
        changes(", opened")
        window.close()


def all_users(strangers):
    """Every kind of link of build(), each change computed by another worker with `strangers` strings of its own."""
    label = f"a new worker for every change, {strangers} strings before"
    window = Window(FoamApp.newDocument("Users"), wrong, strangers)
    build(window.doc)
    window.tell(f"{label}: made")
    for length in (30, 25):
        window.edit(f"{label}: length {length}", lambda d: [setattr(d.getObject(n), "LengthFwd", length)
                                                            for n in ("Pad", "Other", "Third")]
                    + [setattr(d.BodyPad, "Length", length)])
    for step in ("undo", "redo"):
        window.step(label, step)
    window.close()


def binder():
    """The names in a shape binder must not depend on which worker computed the shape it shows."""
    doc = FoamApp.newDocument("Binder")
    pad(doc, "Pad", (-20, -12, 20, 12), 20)
    body = doc.addObject("PartDesign::Body", "Body")
    shown = body.newObject("PartDesign::SubShapeBinder", "Shown")
    shown.Support = [(doc.Pad, ("",))]
    doc.recompute()
    window = Window(doc, lambda d: {}, 3)
    tail = lambda: [re.sub("#[0-9a-f]+", "#", n) for n in names(window.doc.Shown.Shape)]  # noqa: E731
    before = tail()
    for length in (30, 25):
        window.edit(f"binder: length {length} computed", lambda d: setattr(d.Pad, "LengthFwd", length))
        check(f"binder: length {length} renames nothing", tail() == before and
              abs(window.doc.Shown.Shape.BoundBox.ZMax - length) < 1e-6, list(zip(before, tail()))[:3])
    window.close()


def table_size():
    """The tables hold what the shapes use, however many changes there were."""
    window = Window(FoamApp.newDocument("Size"))
    combined(window.doc, "Part::Fillet")
    sizes = []
    for i in range(60):
        window.doc.Low.LengthFwd = 21 + i % 7
        window.compute()
        if i % 10 == 9:
            sizes.append(max(o.Shape.Hasher.Size for d in (window.doc, window.worker) for o in d.Objects
                             if o.Name in ("Low", "High", "Fusion", "First", "Second")))
    window.tell("60 changes: the rounds are right")
    check("60 changes: the table of strings does not grow", sizes[-1] <= sizes[0], sizes)
    window.close()


#: rounds of the two files of 1.1.6 -> their edge
OLD_ROUNDS = {"Fillet": "Edge24", "Fillet001": "Edge25", "Fillet002": "Edge5"}


def wrong_old(doc, rounds=tuple(OLD_ROUNDS)):
    out = {}
    for name in rounds:
        obj = doc.getObject(name)
        if list(obj.EdgeLinks[1]) != [OLD_ROUNDS[name]] or "Invalid" in obj.State:
            out[name] = (obj.State, list(obj.EdgeLinks[1]))
    return out


def longer_side(doc):
    at = next(i for i, c in enumerate(doc.SB.Constraints) if c.Type.startswith("Distance") and c.Driving)
    doc.SB.setDatum(at, doc.SB.Constraints[at].Value + 1)


def ribbon_file_right():
    for how in ("in a worker", "in the document"):
        label = f"ribbon file of 1.1.6, computed {how}"
        with tempfile.TemporaryDirectory() as folder:
            path = shutil.copy(OLD_FILE.with_name("bug5054_right_1f.foamcad"), Path(folder) / "window.foamcad")
            window = Window(FoamApp.newDocument("None"), wrong_old)
            window.close()
            window.open(str(path), str(Path(folder) / "worker.foamcad"))
            if how == "in the document":
                window.compute = window.doc.recompute
            window.tell(f"{label}: opened")
            window.edit(f"{label}: pull 25", lambda d: setattr(d.PullResult, "Distance", 25))
            window.edit(f"{label}: loose pull 33", lambda d: setattr(d.Loose, "LengthFwd", 33))
            for step in ("undo", "redo"):
                window.step(label, step)
            window.edit(f"{label}: pull 21", lambda d: setattr(d.PullResult, "Distance", 21))
            window.edit(f"{label}: a side of the sketch longer", longer_side)
            for step in ("undo", "redo"):
                window.step(f"{label}, sketch", step)
            again = Path(folder) / "again"
            again.mkdir()
            in_document = window.__dict__.get("compute")
            window.reopen(again)
            if in_document:
                window.compute = window.doc.recompute
            window.tell(f"{label}: saved and opened again")
            window.edit(f"{label}: saved, opened, pull 24", lambda d: setattr(d.PullResult, "Distance", 24))
            window.edit(f"{label}: saved, opened, a side longer", longer_side)
            window.close()


def table_with_the_set():
    """The names of a plain pull need no strings; Combine and the rounds after it in the set must still bring theirs."""
    with tempfile.TemporaryDirectory() as folder:
        path = shutil.copy(OLD_FILE.with_name("bug5054_right_1f.foamcad"), Path(folder) / "window.foamcad")
        window = Window(FoamApp.newDocument("None"), wrong_old)
        window.close()
        window.open(str(path), str(Path(folder) / "worker.foamcad"))
        window.doc.PullResult.Distance = 25
        window.compute()

        def strings(doc, name):
            shape = doc.getObject(name).Shape
            return [str(shape.Hasher.getID(int(n, 16))) for name in names(shape)
                    for n in re.findall("#([0-9a-f]+)", str(name))]

        check("a plain pull has names without strings", not strings(window.doc, "PullResult"))
        for name in ("Fusion", "Fillet", "Fillet001"):
            here, there = strings(window.doc, name), strings(window.worker, name)
            check(f"a set that starts with a plain pull brings the strings of {name}",
                  there and here == there and "None" not in there, (here[:4], there[:4]))
        window.close()


def ribbon_file_repaired():
    """A round that failed when it was saved stays failed, never on another edge; made again it holds."""
    label = "broken file of 1.1.6"
    with tempfile.TemporaryDirectory() as folder:
        path = shutil.copy(OLD_FILE.with_name("bug5054_broken_1f.foamcad"), Path(folder) / "window.foamcad")
        window = Window(FoamApp.newDocument("None"), wrong_old)
        window.close()
        window.open(str(path), str(Path(folder) / "worker.foamcad"))
        doc = window.doc
        doc.openTransaction("edit")
        doc.PullResult.Distance = 25
        window.compute()
        doc.commitTransaction()
        lost = wrong_old(doc)
        check(f"{label}: the length changes, the lost rounds stay lost",
              "Up-to-date" in doc.Fusion.State and {"Fillet001", "Fillet002"} <= set(lost) and
              all("Invalid" in state and edges == ["?" + OLD_ROUNDS[name]] for name, (state, edges) in lost.items()),
              (doc.Fusion.State, lost))

        def pick_again(d):
            for name in lost:
                obj = d.getObject(name)
                obj.Edges = [(int(OLD_ROUNDS[name][4:]), *row[1:]) for row in obj.Edges]

        window.edit(f"{label}: the edges picked again", pick_again)
        window.edit(f"{label}, repaired: pull 28", lambda d: setattr(d.PullResult, "Distance", 28))
        window.edit(f"{label}, repaired: loose pull 33", lambda d: setattr(d.Loose, "LengthFwd", 33))
        for step in ("undo", "redo"):
            window.step(f"{label}, repaired", step)
        window.edit(f"{label}, repaired: a side of the sketch longer", longer_side)
        for step in ("undo", "redo"):
            window.step(f"{label}, repaired, sketch", step)
        again = Path(folder) / "again"
        again.mkdir()
        window.reopen(again)
        window.tell(f"{label}, repaired: saved and opened")
        window.edit(f"{label}, repaired, opened: pull 24", lambda d: setattr(d.PullResult, "Distance", 24))
        window.edit(f"{label}, repaired, opened: a side longer", longer_side)
        window.close()


def ribbon_file_broken():
    """A round whose edge had no readable name when it was saved must not refuse a change of a sketch: it is put on its
    edge again where the shape is connected as before, and fails where it is not. The file is not repaired when opened."""
    from foamcad.cad.feature_repair import lost_links
    from foamcad.cad.handlers import register_all
    from foamcad.cad.units import Quantity
    from foamcad.capability import CapabilityRegistry
    from foamcad.facade import Actor, Command, Facade, Source
    from foamcad.revision import RevisionGraph
    from foamcad.semantic import RegionTable

    from foamcad.param import handlers as param

    doc = FoamApp.openDocument(str(OLD_FILE.with_name("bug5054_right_1f.foamcad")), True)
    check("right file of 1.1.6: every name can be read", not lost_links(doc), lost_links(doc))
    FoamApp.closeDocument(doc.Name)
    for followed in (True, False):
        label = "broken file of 1.1.6" + ("" if followed else ", the shape connected in another way")
        with mock.patch("foamcad.cad.name_repair.repair", return_value=""):
            doc = FoamApp.openDocument(str(OLD_FILE.with_name("bug5054_broken_1f.foamcad")), True)
        doc.UndoMode = 1
        check(f"{label}: the round without a readable name is known", "Fillet" in lost_links(doc), lost_links(doc))
        facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                        capabilities=CapabilityRegistry.from_csv())
        register_all(facade)
        at = next(i for i, c in enumerate(doc.SB.Constraints) if c.Type.startswith("Distance") and c.Driving)
        value = doc.SB.Constraints[at].Value + 1
        command = Command("CAD.SKETCH.CONSTRAINT.SET", Actor.USER, Source.API, facade.head, uuid4().hex,
                          {"sketch": "SB", "constraint": at, "value": Quantity(value, "mm")})
        if followed:
            result = facade.execute(command)
        else:
            with mock.patch.object(param, "_topology_key", side_effect=lambda shape: object()), \
                    mock.patch.object(param, "_refind", return_value=mock.Mock(chosen=None)):
                result = facade.execute(command)
        check(f"{label}: the change of a sketch is not refused",
              result.succeeded and abs(doc.SB.Constraints[at].Value - value) < 1e-9, result.message)
        check(f"{label}: the two that failed before still do",
              set(wrong_old(doc, ("Fillet001", "Fillet002"))) == {"Fillet001", "Fillet002"}, wrong_old(doc))
        first = wrong_old(doc, ("Fillet",))
        if followed:
            check(f"{label}: the round that still stood is on its edge again, with a warning",
                  not first and any("Fillet" in w for w in result.warnings), (first, result.warnings))
        else:
            check(f"{label}: the round that still stood is marked as failed",
                  bool(first) and "Invalid" in first["Fillet"][0] and first["Fillet"][1] == ["?Edge24"], first)
            said = [w for w in result.warnings if "in this rebuild: Fillet (on Fusion)." in w]  # BUG-5115: the body too
            check(f"{label}: a warning names that round, once, and not the two that failed before", len(said) == 1,
                  result.warnings)
        FoamApp.closeDocument(doc.Name)


def repair_on_open():
    """A file with names nobody can read gets readable ones when opened, on the same geometry; nothing else changes."""
    from foamcad.cad import material_names, name_repair

    told = []
    rounds = tuple(OLD_ROUNDS)

    def opened(path):
        told.clear()
        with mock.patch.object(material_names, "REPORTER", [lambda summary, text: told.append(summary)]):
            return FoamApp.openDocument(str(path), True)

    def state(doc):
        return {o.Name: (sorted(o.State), [str(n) for n in names(o.Shape)] if hasattr(o, "Shape") else None)
                for o in doc.Objects}

    def quiet(label, doc, touched=()):
        check(f"{label}: no undo step, nothing waits for a recompute",
              not doc.UndoCount and {o.Name for o in doc.Objects if "Touched" in o.State} == set(touched),
              (doc.UndoCount, [(o.Name, o.State) for o in doc.Objects]))

    # BUG-5115: every name of the last two can be read, but their Fusion has the names of the faces before its refining
    for name, wrong in (("bug5115_plain_116.foamcad", False), ("bug5054_right_1f.foamcad", True),
                        ("bug5054_names_116.foamcad", True)):
        with mock.patch.object(name_repair, "unreadable_shapes", wraps=name_repair.unreadable_shapes) as asked:
            doc = opened(OLD_FILE.with_name(name))
        if wrong:
            check(f"{name}: repaired when opened, and said once", len(told) == 1 and "Save the file" in told[0], told)
        else:
            check(f"{name}: looked at once when opened, nothing computed or said", asked.call_count == 1 and not told,
                  (asked.call_count, told))
        quiet(name, doc)
        FoamApp.closeDocument(doc.Name)

    filled = SimpleNamespace(Name="Copy", Restoring=False, Recomputing=False, Objects=[1], Partial=False, UndoCount=0,
                             FileName="copy.foamcad", ApplyingChangeSet=True)
    filled.getDependentDocuments = lambda: [filled]
    watcher = name_repair._Observer()
    watcher.slotCreatedDocument(filled)
    with mock.patch.object(name_repair, "repair", return_value="") as asked:
        watcher.slotActivateDocument(filled)
    check("a document that is being filled by a change set is left alone", not asked.called)
    with mock.patch.dict(os.environ, {"FOAMCAD_PARENT_PID": "1"}), mock.patch.object(name_repair, "_OBSERVER", []), \
            mock.patch.object(FoamApp, "addDocumentObserver") as added:
        name_repair.install()
    check("a worker that holds a copy of a document repairs nothing by itself", not added.called)

    label = "broken file of 1.1.6, opened"
    with tempfile.TemporaryDirectory() as folder:
        path = Path(shutil.copy(OLD_FILE.with_name("bug5054_broken_1f.foamcad"), Path(folder) / "broken.foamcad"))
        saved = path.read_bytes()
        with mock.patch.object(name_repair, "repair", return_value=""):
            doc = opened(path)
        was, shapes = state(doc), {o.Name: o.Shape for o in doc.Objects if hasattr(o, "Shape")}
        check(f"{label} without the repair: Fusion cannot be read", unknown_numbers(doc.Fusion.Shape))
        FoamApp.closeDocument(doc.Name)

        with mock.patch.object(name_repair, "same_geometry", return_value=False):
            doc = opened(path)
        check(f"{label}, computed again it is another shape: everything stays as it was saved", state(doc) == was,
              [(n, v[0], was[n][0]) for n, v in state(doc).items() if v != was[n]])
        check(f"{label}, computed again it is another shape: that is said",
              len(told) == 1 and "Nothing was changed" in told[0], told)
        quiet(f"{label}, another shape", doc, ("Fillet001", "Fillet002"))
        FoamApp.closeDocument(doc.Name)

        with mock.patch.object(name_repair, "BYTES_AT_ONCE", 1000):
            doc = opened(path)
        check(f"{label}, over the limit: everything stays as it was saved", state(doc) == was,
              [(n, v[0], was[n][0]) for n, v in state(doc).items() if v != was[n]])
        check(f"{label}, over the limit: it is said once, with the command that repairs it",
              len(told) == 1 and "choose Mark to Recompute, then Recompute." in told[0], told)
        quiet(f"{label}, over the limit", doc, ("Fillet001", "Fillet002"))
        for obj in doc.Objects:  # what Mark to Recompute does to a document in the tree
            obj.enforceRecompute()
        doc.recompute()
        check(f"{label}, over the limit: that command makes the names readable, the round that stood stands",
              not any(unknown_numbers(doc.getObject(n).Shape) for n in ("Fusion", "Fillet"))
              and {n: edges for n, (_state, edges) in wrong_old(doc, rounds).items()}
              == {"Fillet001": ["?Edge25"], "Fillet002": ["?Edge5"]}, wrong_old(doc, rounds))
        FoamApp.closeDocument(doc.Name)

        doc = opened(path)
        check(f"{label}: every name can be read",
              not any(unknown_numbers(doc.getObject(n).Shape) for n in ("Fusion", "Fillet")))
        check(f"{label}: the same geometry", all(name_repair.same_geometry(s, doc.getObject(n).Shape)
                                                  for n, s in shapes.items() if not s.isNull()))
        lost = wrong_old(doc, rounds)
        check(f"{label}: the round that stood stands, the failed ones stay failed",
              {n: edges for n, (_state, edges) in lost.items()} == {"Fillet001": ["?Edge25"], "Fillet002": ["?Edge5"]},
              lost)
        check(f"{label}: it is said once", len(told) == 1 and "Save the file" in told[0], told)
        quiet(label, doc, ("Fillet001", "Fillet002"))
        check(f"{label}: the file on disk is as it was", path.read_bytes() == saved)
        doc.UndoMode = 1
        for size in (26, 23):
            doc.openTransaction("edit")
            doc.PullResult.Distance = size
            doc.recompute()
            doc.commitTransaction()
            check(f"{label}, then {size} mm in the property editor: the round holds",
                  not wrong_old(doc, ("Fillet",)), wrong_old(doc, ("Fillet",)))
        doc.undo()
        doc.undo()
        check(f"{label}, all undone: the round holds and can be read",
              not doc.UndoCount and not wrong_old(doc, ("Fillet",)) and not unknown_numbers(doc.Fusion.Shape),
              wrong_old(doc, ("Fillet",)))
        doc.saveAs(str(Path(folder) / "repaired.foamcad"))
        FoamApp.closeDocument(doc.Name)
        doc = opened(Path(folder) / "repaired.foamcad")
        check(f"{label}, saved and opened again: nothing left to repair",
              not told and not unknown_numbers(doc.Fusion.Shape) and not wrong_old(doc, ("Fillet",)), told)
        longer_side(doc)
        doc.recompute()
        check(f"{label}, saved and opened again, a side changed in the sketch: the round holds (it was lost unrepaired)",
              not wrong_old(doc, ("Fillet",)), wrong_old(doc, ("Fillet",)))
        FoamApp.closeDocument(doc.Name)

        label = "file that refers to a broken file"
        with mock.patch.object(name_repair, "repair", return_value=""):
            doc = opened(path)
            user = FoamApp.newDocument("User")
            user.saveAs(str(Path(folder) / "user.foamcad"))
            binder = user.addObject("PartDesign::SubShapeBinder", "Binder")
            binder.Support = [(doc.Fusion, ("",))]
            user.recompute()
            user.save()
            was = state(user)
            for each in (user, doc):
                FoamApp.closeDocument(each.Name)
        user = opened(Path(folder) / "user.foamcad")
        doc = user.Binder.Support[0][0].Document
        check(f"{label}, which is read in part: nothing is computed or said",
              doc.Partial and state(user) == was and unknown_numbers(doc.Fusion.Shape) and not told, (doc.Partial, told))
        quiet(label, user)
        for each in (user, doc):
            FoamApp.closeDocument(each.Name)
        choice = FoamApp.ParamGet("User parameter:BaseApp/Preferences/Document")
        whole = choice.GetBool("NoPartialLoading", False)
        choice.SetBool("NoPartialLoading", True)
        try:
            user = opened(Path(folder) / "user.foamcad")
        finally:
            choice.SetBool("NoPartialLoading", whole)
        doc = user.Binder.Support[0][0].Document
        check(f"{label}, which is read in full: it is repaired and named",
              not doc.Partial and not unknown_numbers(doc.Fusion.Shape) and len(told) == 1
              and told[0].startswith(doc.Label), (doc.Partial, told))
        quiet(label, user)
        for each in (user, doc):
            FoamApp.closeDocument(each.Name)


def main():
    for step in (plain_document, undo, new_file, lambda: file("a file of 1.1.6", OLD_FILE), two_elements_one_name,
                 lambda: combined_pulls("Part::Fillet"), lambda: combined_pulls("Part::Chamfer"),
                 lambda: all_users(0), lambda: all_users(1), lambda: all_users(5), lambda: all_users(40), binder,
                 table_size, table_with_the_set, ribbon_file_right, ribbon_file_repaired, ribbon_file_broken,
                 repair_on_open):
        try:
            step()
        except Exception:  # noqa: BLE001
            check(f"{getattr(step, '__name__', step)} ran to the end", False, traceback.format_exc()[-700:])


if os.environ.get("FOAMCAD_5054_MAKE"):
    made = FoamApp.newDocument("Names116")
    build(made)
    made.CreatedBy = made.LastModifiedBy = ""
    made.saveAs(os.environ["FOAMCAD_5054_MAKE"])
    print("wrote", wrong(made), names(made.Pad.Shape)[:6])
else:
    main()
    print("\n".join(FAILED))
    print(f"[SUMMARY] {sum(RESULTS)} pass, {len(RESULTS) - sum(RESULTS)} fail")
sys.stdout.flush()
