# SPDX-License-Identifier: LGPL-2.1-or-later
"""Native FoamCADCmd check of BUG-5115: what is built on a Combine whose faces were merged keeps its edge and face.

Up to 1.1.6 the refined shape of a Part::MultiFuse kept the element names of the unrefined one. Once an edit made two
faces one, every name after them stood for another element: a round, an opened face, a sketch, a dimension or a joint
went over to another edge or face, "Up-to-date" and without a word.

fixtures/bug5115_merged_116.foamcad (the faces merged when it was saved, so its names are wrong) and
bug5115_plain_116.foamcad (not merged) were saved by such a program: FOAMCAD_5115_MAKE=<folder> makes this script write
them instead of checking.

    python Distribution/run_checks.py --filter bug5115_refined_fuse_names_native_check --no-units
"""

from __future__ import annotations

import os
import re
import shutil
import sys
import tempfile
import time
import traceback
from pathlib import Path
from unittest import mock

import FoamApp
import Part
from FoamApp import Placement, Rotation
from FoamApp import Vector as V

from foamcad.cad import assembly_operations, name_repair  # not through a7_env: the ones that open the files

FIXTURES = Path(__file__).resolve().parent / "fixtures"
RESULTS, FAILED = [], []


def check(label, ok, detail=""):
    RESULTS.append(bool(ok))
    if ok:
        print(f"[PASS] BUG-5115 {label}", flush=True)
    else:  # at the end, because the evidence keeps the last lines only
        FAILED.append(f"[FAIL] BUG-5115 {label}  ({str(detail)[:900]})")


# ---------------------------------------------------------------- the model

def corners(doc):
    a, b = doc.A.Placement.Base, doc.B.Placement.Base
    return a, a + V(doc.A.Length, doc.A.Width, doc.A.Height), b, b + V(doc.B.Length, doc.B.Width, doc.B.Height)


#: element of the combined body -> (its kind, a point on it that no other one has)
PLACES = {
    "top of A": ("Face", lambda a, a1, b, b1: V(a.x + 4, a.y + 2, a1.z)),
    "bottom of A": ("Face", lambda a, a1, b, b1: V(a.x + 4, a.y + 2, a.z)),
    "back of A": ("Face", lambda a, a1, b, b1: V(a.x, a.y + 10, a.z + 10)),
    "end of B": ("Face", lambda a, a1, b, b1: V(b1.x, b.y + 7, b.z + 7)),
    "top of B": ("Face", lambda a, a1, b, b1: V(b1.x - 5, b.y + 7, b1.z)),
    "bottom of B": ("Face", lambda a, a1, b, b1: V(b1.x - 5, b.y + 7, b.z)),
    "upper back edge": ("Edge", lambda a, a1, b, b1: V(a.x, a.y + 10, a1.z)),
    "lower back edge": ("Edge", lambda a, a1, b, b1: V(a.x, a.y + 10, a.z)),
    "upper end edge": ("Edge", lambda a, a1, b, b1: V(b1.x, b.y + 7, b1.z)),
    "lower end edge": ("Edge", lambda a, a1, b, b1: V(b1.x, b.y + 7, b.z)),
}


def number(shape, place, corner):
    kind, at = PLACES[place]
    probe = Part.Vertex(at(*corner))
    hits = [i for i, e in enumerate(getattr(shape, kind + "s"), 1) if e.distToShape(probe)[0] < 1e-6]
    return f"{kind}{hits[0]}" if len(hits) == 1 else f"{len(hits)} of {place}"


#: holder -> (its property, its place on the combined body)
USERS = {"Round": ("EdgeLinks", "upper back edge"), "Bevel": ("EdgeLinks", "lower end edge"),
         "Hollow": ("Faces", "end of B"), "OnTop": ("AttachmentSupport", "top of A"),
         "OnB": ("AttachmentSupport", "top of B"), "Size": ("References3D", "upper end edge"),
         **{"Mark" + "".join(w.title() for w in place.split()): ("Ref", place) for place in PLACES}}


def build(doc, width):
    for name, size, at in (("A", (10, 20, 20), V(0, 0, 0)), ("B", (21, width, 14), V(9, 3, 3))):
        box = doc.addObject("Part::Box", name)
        box.Length, box.Width, box.Height = size
        box.Placement.Base = at
    body = doc.addObject("Part::MultiFuse", "Body")
    body.Shapes, body.Refine = [doc.B, doc.A], True
    doc.recompute()
    on = {place: number(body.Shape, place, corners(doc)) for place in PLACES}
    for name, kind, size in (("Round", "Part::Fillet", 2.0), ("Bevel", "Part::Chamfer", 1.0)):
        made = doc.addObject(kind, name)
        made.Base = body
        made.Edges = [(int(on[USERS[name][1]][4:]), size, size)]
    hollow = doc.addObject("Part::Thickness", "Hollow")
    hollow.Faces, hollow.Value = (body, [on["end of B"]]), -1.0
    for name in ("OnTop", "OnB"):
        sketch = doc.addObject("Sketcher::SketchObject", name)
        sketch.AttachmentSupport, sketch.MapMode = [(body, (on[USERS[name][1]],))], "FlatFace"
    for name, (prop, place) in USERS.items():
        if prop == "Ref":
            mark = doc.addObject("App::FeaturePython", name)
            mark.addProperty("App::PropertyLinkSub", "Ref")
            mark.Ref = (body, [on[place]])
    doc.recompute()
    # one step further: on what was made of the body
    far = doc.addObject("App::FeaturePython", "FarMark")
    far.addProperty("App::PropertyLinkSub", "Ref")
    far.Ref = (doc.Round, [number(doc.Round.Shape, "end of B", corners(doc))])
    drawing(doc, on)
    joint(doc, on)
    doc.recompute()


def drawing(doc, on):
    page = doc.addObject("TechDraw::DrawPage", "Page")
    page.Template = doc.addObject("TechDraw::DrawSVGTemplate", "Template")
    view = doc.addObject("TechDraw::DrawViewPart", "View")
    page.addView(view)
    view.Source, view.Direction = [doc.Body], V(0, 0, 1)
    size = doc.addObject("TechDraw::DrawViewDimension", "Size")
    size.Type = "Distance"
    size.MeasureType = "True"
    size.References3D = [(doc.Body, on["upper end edge"])]
    size.References2D = [(view, "")]
    page.addView(size)


def joint(doc, on):
    native, _utils = assembly_operations._native_joint_modules()  # noqa: SLF001
    asm = doc.addObject("Assembly::AssemblyObject", "Asm")
    group = asm.newObject("Assembly::JointGroup", "Joints")
    part = asm.newObject("App::Link", "Placed")
    part.LinkedObject = doc.Body
    other = asm.newObject("App::Link", "Other")
    other.LinkedObject = doc.addObject("Part::Box", "Block")
    doc.recompute()
    native.GroundedJoint(group.newObject("App::FeaturePython", "Ground"), part)
    made = group.newObject("App::FeaturePython", "Joint")
    native.Joint(made, native.JointTypes.index("Fixed"))
    made.Proxy.setJointConnectors(made, [(part, [on["end of B"]] * 2), (other, ["Face1", "Face1"])])


# ---------------------------------------------------------------- what is right

def subs(value):
    if isinstance(value, list):
        value = value[0]
    return [str(s).rsplit(".", 1)[-1] for s in ([value[1]] if isinstance(value[1], str) else value[1])]


def named(doc):
    """What every link names."""
    out = {name: subs(getattr(doc.getObject(name), prop)) for name, (prop, _place) in USERS.items()}
    out["FarMark"], out["Joint"] = subs(doc.FarMark.Ref), subs(doc.Joint.Reference1)[:1]
    return out


def wanted(doc):
    at = corners(doc)
    out = {name: [number(doc.Body.Shape, place, at)] for name, (_prop, place) in USERS.items()}
    out["Joint"] = [number(doc.Body.Shape, "end of B", at)]
    out["FarMark"] = [number(doc.Round.Shape, "end of B", at)]
    return out


def step_back(doc, step="undo"):
    """Undo or Redo as the program does it (``facade/history.py``): what failed in the edit is computed again."""
    from foamcad.facade.history import _recompute_touched  # noqa: PLC0415

    if step:
        getattr(doc, step)()
    _recompute_touched(doc)


def no_wall(shape, face):
    """BUG-5116: on some widths of B the kernel gives back the body itself for a wall; the shell says so."""
    shape = shape.copy()
    return shape.makeThickness([shape.getElement(face)], -1.0, 1e-3, False, False, 0, 0).Volume > shape.Volume * 0.999


def wrong(doc, gone_is_fine=False):
    """The links that do not name the element they were made on; `gone_is_fine`: but a missing one is no jump."""
    now, want, out = named(doc), wanted(doc), {}
    for name, got in now.items():
        gone = any("?" in s for s in got)
        if got != want[name] and not (gone_is_fine and gone):
            out[name] = (got, "not", want[name])
        elif not gone and {"Invalid", "Error"} & set(doc.getObject(name).State) and not (
                name == "Hollow" and no_wall(doc.Body.Shape, want[name][0])):
            out[name] = doc.getObject(name).State
    if "Round" not in out and "?" not in str(now["Round"]):
        a, a1 = corners(doc)[:2]
        if doc.Round.Shape.isInside(V(a.x + .1, a.y + 10, a1.z - .1), 1e-6, True):
            out["Round"] = "the upper back edge is sharp"
    if "Size" not in out and "?" not in str(now["Size"]) and abs(doc.Size.getRawValue() - doc.B.Width.Value) > 1e-6 \
            and doc.B.Width < 17:  # flush with A, the edge is longer than B is wide only if they overlap
        out["Size"] = ("reads", doc.Size.getRawValue())
    if "OnTop" not in out and "?" not in str(now["OnTop"]) and abs(doc.OnTop.Placement.Base.z - corners(doc)[1].z) > 1e-6:
        out["OnTop"] = ("lies at", doc.OnTop.Placement.Base.z)
    return out


def text(name, hasher, seen=None):
    """A mapped name with its numbers written out, so that two documents can be compared."""
    def put(match):
        sid = hasher.getID(int(match[1], 16)) if hasher is not None else None
        return "<?>" if sid is None else "<" + text(sid.Data, hasher) + ">"
    return re.sub("#([0-9a-f]+)", put, str(name))


def full_names(shape):
    return [text(shape.getElementMappedName(f"{kind}{i}"), shape.Hasher)
            for kind in ("Vertex", "Edge", "Face") for i in range(1, shape.countElement(kind) + 1)]


def misnamed(shape):
    """Has the shape names for more elements than it has?"""
    return [n for n in (f"{k}{shape.countElement(k) + 1}" for k in ("Edge", "Face")) if shape.getElementMappedName(n) not in ("", n)]


EDITS = {
    "B flush with A": lambda d: setattr(d.B, "Width", 17),
    "B narrower": lambda d: setattr(d.B, "Width", 12),
    "B flush again and longer": lambda d: (setattr(d.B, "Width", 17), setattr(d.B, "Length", 25), None)[-1],
    "A higher": lambda d: setattr(d.A, "Height", 24),
    "B on A's floor": lambda d: setattr(d.B, "Placement", Placement(V(9, 3, 0), Rotation())),
    "B back": lambda d: setattr(d.B, "Placement", Placement(V(9, 3, 3), Rotation())),
}


def edit(doc, change):
    doc.openTransaction("edit")
    change(doc)
    doc.recompute()
    doc.commitTransaction()


def after_edits(doc, label):
    doc.UndoMode = 1
    doc.clearUndos()
    first = named(doc), full_names(doc.Body.Shape)
    for name, change in EDITS.items():
        edit(doc, change)
        check(f"{label}, {name}: every link is right", not wrong(doc), wrong(doc))
        check(f"{label}, {name}: no name of another element", not misnamed(doc.Body.Shape), misnamed(doc.Body.Shape))
    for step in ("undo", "redo"):
        for _ in EDITS:
            getattr(doc, step)()
            doc.recompute()
            check(f"{label}, {step}: every link is right", not wrong(doc), wrong(doc))
        if step == "undo":
            check(f"{label}, all undone: the links and names of the start",
                  (named(doc), full_names(doc.Body.Shape)) == first, (named(doc), first[0]))


# ---------------------------------------------------------------- the cases

def new_document(width):
    doc = FoamApp.newDocument("New")
    build(doc, width)
    label = f"new document, B {width} wide"
    check(f"{label}: made right", not wrong(doc) and not misnamed(doc.Body.Shape), (wrong(doc), misnamed(doc.Body.Shape)))
    after_edits(doc, label)
    FoamApp.closeDocument(doc.Name)


def as_part_fuse():
    """The names are those Part::Fuse gives: the same elements keep, get or lose theirs."""
    doc = FoamApp.newDocument("Twin")
    for width in (14, 17):
        for name in ("Body", "Twin", "A", "B"):
            if doc.getObject(name):
                doc.removeObject(name)
        for name, size, at in (("A", (10, 20, 20), V(0, 0, 0)), ("B", (21, width, 14), V(9, 3, 3))):
            box = doc.addObject("Part::Box", name)
            box.Length, box.Width, box.Height = size
            box.Placement.Base = at
        body, twin = doc.addObject("Part::MultiFuse", "Body"), doc.addObject("Part::Fuse", "Twin")
        body.Shapes, body.Refine = [doc.B, doc.A], True
        twin.Base, twin.Tool, twin.Refine = doc.B, doc.A, True
        doc.recompute()
        mine, theirs = full_names(body.Shape), full_names(twin.Shape)
        check(f"B {width} wide: as many names, all different, as Part::Fuse", len(mine) == len(theirs) == len(set(mine)),
              (len(mine), len(theirs), len(set(mine))))
        check(f"B {width} wide: no name is longer than twice that of Part::Fuse", max(map(len, mine)) <= 2 * max(map(len, theirs)),
              (max(map(len, mine)), max(map(len, theirs))))
    FoamApp.closeDocument(doc.Name)


def saved_again():
    with tempfile.TemporaryDirectory() as folder:
        for width in (14, 17):
            doc = FoamApp.newDocument("ToSave")
            build(doc, width)
            path, was = str(Path(folder) / f"new{width}.foamcad"), (named(doc), full_names(doc.Body.Shape))
            doc.saveAs(path)
            FoamApp.closeDocument(doc.Name)
            doc = FoamApp.openDocument(path, True)
            check(f"file of this program, B {width} wide: opened with its names and links",
                  (named(doc), full_names(doc.Body.Shape)) == was, (named(doc), was[0]))
            for obj in doc.Objects:
                obj.touch()
            doc.recompute()
            check(f"file of this program, B {width} wide: computed again, the same names and links",
                  (named(doc), full_names(doc.Body.Shape)) == was, (named(doc), was[0]))
            after_edits(doc, f"file of this program, B {width} wide")
            FoamApp.closeDocument(doc.Name)


def opened(path, told):
    from foamcad.cad import material_names  # noqa: PLC0415

    with mock.patch.object(material_names, "_warn", side_effect=lambda _line, words: told.append(words)):
        return FoamApp.openDocument(str(path), True)


def old_file(name, bad):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(shutil.copy(FIXTURES / name, Path(folder) / "old.foamcad"))
        saved, told = path.read_bytes(), []
        with mock.patch.object(name_repair, "repair", return_value=""):
            doc = opened(path, told)
        shown = named(doc)
        check(f"{name}: as saved, every link shows what it was made on", not wrong(doc), wrong(doc))
        check(f"{name}: as saved, the names are {'wrong' if bad else 'right'}", bool(misnamed(doc.Body.Shape)) == bad)
        FoamApp.closeDocument(doc.Name)

        doc = opened(path, told)
        check(f"{name}, opened: every link on the element it was on", named(doc) == shown and not wrong(doc), wrong(doc))
        check(f"{name}, opened: the names are right", not misnamed(doc.Body.Shape), misnamed(doc.Body.Shape))
        check(f"{name}, opened: {'said once' if bad else 'nothing said'}",
              [("Save the file" in t) for t in told] == ([True] if bad else []), told)
        check(f"{name}, opened: nothing waits, nothing to undo, the file as it was",
              not doc.UndoCount and not [o.Name for o in doc.Objects if "Touched" in o.State] and path.read_bytes() == saved,
              (doc.UndoCount, [o.Name for o in doc.Objects if "Touched" in o.State]))
        after_edits(doc, f"{name}, opened")
        doc.saveAs(str(Path(folder) / "again.foamcad"))
        FoamApp.closeDocument(doc.Name)
        told.clear()
        doc = opened(Path(folder) / "again.foamcad", told)
        check(f"{name}, saved and opened again: right, and nothing left to say", not told and not wrong(doc), (told, wrong(doc)))
        FoamApp.closeDocument(doc.Name)


def over_the_limit():
    """The shapes are too large to be computed while the file opens: the first edit meets the wrong names."""
    name = "bug5115_merged_116.foamcad"
    for what, change in {"touched only": lambda d: d.Body.touch(), **EDITS}.items():
        with tempfile.TemporaryDirectory() as folder:
            path, told = Path(shutil.copy(FIXTURES / name, Path(folder) / "old.foamcad")), []
            with mock.patch.object(name_repair, "BYTES_AT_ONCE", 1000):
                doc = opened(path, told)
            check(f"over the limit: said once, with what to do, {what}", len(told) == 1 and "Mark to Recompute" in told[0], told)
            before = named(doc), full_names(doc.Round.Shape), doc.Round.Shape.Volume
            doc.UndoMode = 1
            edit(doc, change)
            check(f"over the limit, {what}: no link jumped", not wrong(doc, gone_is_fine=True), wrong(doc, True))
            lost = [n for n, got in named(doc).items() if "?" in str(got)]
            print(f"  over the limit, {what}: gone, and marked so: {lost}")
            if what == "touched only":
                check("over the limit, computed again as it is: nothing is lost", not lost, lost)
            doc.undo()
            check(f"over the limit, {what}, undone: links and shapes of before",
                  named(doc) == before[0] and full_names(doc.Round.Shape) == before[1]
                  and abs(doc.Round.Shape.Volume - before[2]) < 1e-9, (named(doc), before[0]))
            step_back(doc, None)
            check(f"over the limit, {what}, undone and rebuilt: nothing is lost or broken",
                  named(doc) == before[0] and not wrong(doc), wrong(doc))
            step_back(doc, "redo")
            check(f"over the limit, {what}, redone: no link jumped", not wrong(doc, gone_is_fine=True), wrong(doc, True))
            FoamApp.closeDocument(doc.Name)


class Window:
    """A document whose changes are computed in a second one, as the window does with its worker."""

    def __init__(self, path, folder):
        copy = str(Path(folder) / "worker.foamcad")
        shutil.copy(path, copy)
        with mock.patch.object(name_repair, "repair", return_value=""):  # a worker repairs nothing by itself
            self.worker, self.doc = FoamApp.openDocument(copy, True), FoamApp.openDocument(str(path), True)
        self.sent = self.doc.ChangeSeq
        self.worker.adoptChangeSeq(self.sent)
        name_repair.repair(self.doc)  # sent with the first edit
        self.doc.UndoMode = 1

    def edit(self, change):
        self.doc.openTransaction("edit")
        change(self.doc)
        self.worker.applyChangeSet(self.doc.exportChangeSet(self.sent)[0], strict=False)
        before = self.worker.ChangeSeq
        self.worker.recompute()
        self.doc.applyChangeSet(self.worker.exportChangeSet(before)[0], strict=False, record=True)
        self.sent = self.doc.ChangeSeq
        self.doc.commitTransaction()


def in_a_worker():
    with tempfile.TemporaryDirectory() as folder:
        new = FoamApp.newDocument("ForWorker")
        build(new, 14)
        path = str(Path(folder) / "new.foamcad")
        new.saveAs(path)
        FoamApp.closeDocument(new.Name)
        old = shutil.copy(FIXTURES / "bug5115_merged_116.foamcad", Path(folder) / "old.foamcad")
        for label, source, limit in (("a file of this program", path, None), ("the old file, repaired", old, None),
                                     ("the old file, over the limit", old, 1000)):
            with mock.patch.object(name_repair, "BYTES_AT_ONCE", limit or name_repair.BYTES_AT_ONCE):
                window = Window(source, folder)
            for name, change in EDITS.items():
                window.edit(change)
                for doc, where in ((window.doc, "the document"), (window.worker, "the worker")):
                    bad = wrong(doc, gone_is_fine=bool(limit))
                    check(f"{label}, computed by a worker, {name}: the links of {where}", not bad, bad)
                for obj in ("Body", "Round", "Hollow"):
                    mine, theirs = (full_names(d.getObject(obj).Shape) for d in (window.doc, window.worker))
                    check(f"{label}, {name}: {obj} has the same names in the document and in the worker", mine == theirs,
                          [(a, b) for a, b in zip(mine, theirs) if a != b][:2])
            # an element picked in the window is the same one for the worker
            face = number(window.doc.Body.Shape, "end of B", corners(window.doc))
            window.edit(lambda d: setattr(d.MarkTopOfB, "Ref", (d.Body, [face])))
            check(f"{label}: a face picked in the window is that face in the worker",
                  subs(window.worker.MarkTopOfB.Ref) == [face] == subs(window.doc.MarkTopOfB.Ref),
                  (face, subs(window.worker.MarkTopOfB.Ref)))
            window.edit(lambda d: setattr(d.B, "Width", 13))
            meant = number(window.doc.Body.Shape, "end of B", corners(window.doc))
            check(f"{label}: and it is followed by the next edit", subs(window.doc.MarkTopOfB.Ref) == [meant],
                  (meant, subs(window.doc.MarkTopOfB.Ref)))
            FoamApp.closeDocument(window.worker.Name)
            FoamApp.closeDocument(window.doc.Name)


def flush_model(doc, base="Part::MultiFuse"):
    """Three blocks in a row, the tops of B and C lower than that of A, and one of each kind of link on what an edit
    makes one: the top faces, and the upper front edges."""
    for name, x, height in (("A", 0, 20), ("B", 19, 15), ("C", 38, 12)):
        box = doc.addObject("Part::Box", name)
        box.Length, box.Width, box.Height = 20, 20, height
        box.Placement.Base = V(x, 0, 0)
    body = doc.addObject(base, "Body")
    body.Refine = True
    if base == "Part::MultiFuse":
        body.Shapes = [doc.A, doc.B, doc.C]
    else:
        pair = doc.addObject("Part::Fuse", "Pair")
        pair.Base, pair.Tool, pair.Refine = doc.A, doc.B, True
        body.Base, body.Tool = pair, doc.C
    doc.recompute()
    faces, edges = {n: top(doc, n) for n in "ABC"}, {n: top(doc, n, "Edge") for n in "ABC"}
    for n in "ABC":
        sketch = doc.addObject("Sketcher::SketchObject", "Sketch" + n)
        sketch.AttachmentSupport, sketch.MapMode = [(body, (faces[n],))], "FlatFace"
        hollow = doc.addObject("Part::Thickness", "Hollow" + n)
        hollow.Faces, hollow.Value = (body, [faces[n]]), -1.0
        for kind, name in (("Part::Fillet", "Round"), ("Part::Chamfer", "Bevel")):
            made = doc.addObject(kind, name + n)
            made.Base, made.Edges = body, [(int(edges[n][4:]), 1.0, 1.0)]
        mark = doc.addObject("App::FeaturePython", "Mark" + n)
        mark.addProperty("App::PropertyLinkSub", "Ref")
        mark.Ref = (body, [faces[n]])
    side = doc.addObject("Part::Fillet", "Side")  # touches no top: its faces are those of the body
    side.Base, side.Edges = body, [(int(number_at(body.Shape, "Edge", V(0, 10, 0))[4:]), 1.0, 1.0)]
    doc.recompute()
    for n in "ABC":
        far = doc.addObject("App::FeaturePython", "Far" + n)
        far.addProperty("App::PropertyLinkSub", "Ref")
        far.Ref = (side, [top(doc, n, shape=side.Shape)])
    page = doc.addObject("TechDraw::DrawPage", "Page")
    page.Template = doc.addObject("TechDraw::DrawSVGTemplate", "Template")
    view = doc.addObject("TechDraw::DrawViewPart", "View")
    page.addView(view)
    view.Source, view.Direction = [body], V(0, -1, 0)
    for n in "ABC":
        size = doc.addObject("TechDraw::DrawViewDimension", "Size" + n)
        size.Type, size.MeasureType = "Distance", "True"
        size.References3D, size.References2D = [(body, edges[n])], [(view, "")]
        page.addView(size)
    native, _utils = assembly_operations._native_joint_modules()  # noqa: SLF001
    asm = doc.addObject("Assembly::AssemblyObject", "Asm")
    group = asm.newObject("Assembly::JointGroup", "Joints")
    part = asm.newObject("App::Link", "Placed")
    part.LinkedObject = body
    doc.recompute()
    native.GroundedJoint(group.newObject("App::FeaturePython", "Ground"), part)
    block = doc.addObject("Part::Box", "Block")
    for n in "ABC":
        other = asm.newObject("App::Link", "Other" + n)
        other.LinkedObject = block
        doc.recompute()
        made = group.newObject("App::FeaturePython", "Joint" + n)
        native.Joint(made, native.JointTypes.index("Fixed"))
        made.Proxy.setJointConnectors(made, [(part, [faces[n]] * 2), (other, ["Face1", "Face1"])])
    doc.recompute()


def number_at(shape, kind, point):
    probe = Part.Vertex(point)
    hits = [i for i, e in enumerate(getattr(shape, kind + "s"), 1) if e.distToShape(probe)[0] < 1e-6]
    return f"{kind}{hits[0]}" if len(hits) == 1 else f"{len(hits)} at {point}"


def top(doc, name, kind="Face", shape=None):
    """The top face, or its front edge, that block `name` has or shares."""
    box = doc.getObject(name)
    return number_at(shape or doc.Body.Shape, kind, box.Placement.Base + V(10, 7 if kind == "Face" else 0, box.Height))


FLUSH = {"Sketch": ("AttachmentSupport", "Face"), "Hollow": ("Faces", "Face"), "Round": ("EdgeLinks", "Edge"),
         "Bevel": ("EdgeLinks", "Edge"), "Mark": ("Ref", "Face"), "Far": ("Ref", "Face"), "Size": ("References3D", "Edge"),
         "Joint": ("Reference1", "Face")}


def not_there(doc):
    """The links that are not on the top (or its edge) of the block they were made on, and the failed features."""
    out = {}
    for kind, (prop, element) in FLUSH.items():
        for n in "ABC":
            holder = doc.getObject(kind + n)
            want = top(doc, n, element, doc.Side.Shape if kind == "Far" else None)
            if subs(getattr(holder, prop))[:1] != [want]:
                out[kind + n] = (subs(getattr(holder, prop)), "not", want)
            elif {"Invalid", "Error"} & set(holder.State) and not (kind == "Hollow" and no_wall(doc.Body.Shape, want)):
                out[kind + n] = holder.State
    return out


FLUSH_EDITS = {
    "B flush with A": lambda d: setattr(d.B, "Height", 20),
    "C flush as well": lambda d: setattr(d.C, "Height", 20),
    "all three 5 higher": lambda d: [setattr(d.getObject(n), "Height", 25) for n in "ABC"],
    "B lower than both": lambda d: setattr(d.B, "Height", 15),
    "B back": lambda d: setattr(d.B, "Height", 25),
    "each on its own": lambda d: [setattr(d.getObject(n), "Height", h) for n, h in zip("ABC", (20, 15, 12))],
}


def made_flush(base):
    """A linked face or edge that an edit makes one with its neighbour: the link is on the one, whichever part it came
    from, and on its own again when they part."""
    for save in (False, True):
        with tempfile.TemporaryDirectory() as folder:
            doc = FoamApp.newDocument("Flush")
            flush_model(doc, base)
            label = f"{base}{', saved and opened after each edit' if save else ''}"
            check(f"{label}: made right", not not_there(doc), not_there(doc))
            doc.UndoMode = 1
            for step, (name, change) in enumerate(FLUSH_EDITS.items()):
                edit(doc, change)
                for kind in FLUSH:
                    bad = {n: v for n, v in not_there(doc).items() if n.startswith(kind)}
                    check(f"{label}, {name}: {kind}", not bad, bad)
                if save:
                    path = str(Path(folder) / f"{step}.foamcad")
                    doc.saveAs(path)
                    FoamApp.closeDocument(doc.Name)
                    doc = FoamApp.openDocument(path, True)
                    check(f"{label}, {name}, opened", not not_there(doc), not_there(doc))
            if not save:
                for step in ("undo", "redo"):
                    for _ in FLUSH_EDITS:
                        step_back(doc, step)
                        check(f"{label}, {step}: every link right", not not_there(doc), not_there(doc))
            FoamApp.closeDocument(doc.Name)


def made_flush_in_a_worker():
    with tempfile.TemporaryDirectory() as folder:
        new = FoamApp.newDocument("ForWorker")
        flush_model(new)
        path = str(Path(folder) / "new.foamcad")
        new.saveAs(path)
        FoamApp.closeDocument(new.Name)
        window = Window(path, folder)
        for name, change in FLUSH_EDITS.items():
            window.edit(change)
            for doc, where in ((window.doc, "the document"), (window.worker, "the worker")):
                check(f"computed by a worker, {name}: the links of {where}", not not_there(doc), not_there(doc))
            mine, theirs = (full_names(d.Body.Shape) for d in (window.doc, window.worker))
            check(f"computed by a worker, {name}: the same names in both", mine == theirs)
        FoamApp.closeDocument(window.worker.Name)
        FoamApp.closeDocument(window.doc.Name)


def not_followed():
    """Only what is made one of several is followed: a name that is gone for another reason stays gone, and is said."""
    doc = FoamApp.newDocument("Not")
    for name, size, at in (("Plate", (60, 20, 10), V(0, 0, 0)), ("Slot", (10, 30, 5), V(25, -5, 6)),
                           ("Pad", (10, 20, 10), V(0, 20, 0))):
        box = doc.addObject("Part::Box", name)
        box.Length, box.Width, box.Height = size
        box.Placement.Base = at
    cut = doc.addObject("Part::Cut", "Cut")
    cut.Base, cut.Tool, cut.Refine = doc.Plate, doc.Slot, True
    doc.recompute()
    marks = {}
    for name, x in (("Left", 10), ("Right", 50)):
        marks[name] = doc.addObject("App::FeaturePython", name)
        marks[name].addProperty("App::PropertyLinkSub", "Ref")
        marks[name].Ref = (cut, [number_at(cut.Shape, "Face", V(x, 10, 10))])
    doc.recompute()
    doc.UndoMode = 1
    was = {n: subs(m.Ref) for n, m in marks.items()}
    edit(doc, lambda d: setattr(d.Slot, "Length", 40))  # the right piece of the top is gone
    left = number_at(cut.Shape, "Face", V(10, 10, 10))
    check("a slot takes away the right piece of a face: its link does not go to the left one",
          subs(doc.Right.Ref) != [left] and "?" in str(subs(doc.Right.Ref)), (subs(doc.Right.Ref), left))
    doc.undo()
    check("... and Undo brings it back", {n: subs(m.Ref) for n, m in marks.items()} == was, was)
    edit(doc, lambda d: setattr(d.Slot, "Placement", Placement(V(25, -5, 9), Rotation())))  # less deep
    edit(doc, lambda d: setattr(d.Slot, "Placement", Placement(V(25, -5, 10), Rotation())))  # above it: one face again
    whole = number_at(cut.Shape, "Face", V(30, 10, 10))
    check("the slot is gone, both pieces are one face: neither link is on another face",
          all(subs(m.Ref) == [whole] or "?" in str(subs(m.Ref)) for m in marks.values()), [subs(m.Ref) for m in marks.values()])
    FoamApp.closeDocument(doc.Name)


def large():
    """400 blocks: every link that is found by its name keeps the answer it had, and nothing is searched for."""
    doc = FoamApp.newDocument("Large")
    parts = []
    for i in range(20):
        for j in range(20):
            box = doc.addObject("Part::Box", f"P{i}_{j}")
            box.Length, box.Width, box.Height = 11, 11, 5 + (i * 20 + j) % 7
            box.Placement.Base = V(10 * i, 10 * j, 0)
            parts.append(box)
    body = doc.addObject("Part::MultiFuse", "Body")
    body.Shapes, body.Refine = parts, True
    doc.recompute()
    mark = doc.addObject("App::FeaturePython", "Marks")
    mark.addProperty("App::PropertyLinkSub", "Ref")
    mark.Ref = (body, [f"Face{i}" for i in range(1, body.Shape.countElement("Face") + 1)])
    names = [body.Shape.getElementMappedName(s) for s in subs(mark.Ref)]
    parts[0].Length = 10.5
    took = time.perf_counter()
    doc.recompute()
    print(f"  large: {len(names)} linked faces, recomputed in {time.perf_counter() - took:.2f} s, {body.Shape.ElementMapSize} names")
    now = {body.Shape.getElementMappedName(f"Face{i}"): f"Face{i}" for i in range(1, body.Shape.countElement("Face") + 1)}
    after = subs(mark.Ref)
    check("large: every link whose name is there is on the element of that name",
          all(after[i] == now[n] for i, n in enumerate(names) if n in now), sum(n in now for n in names))
    parts[0].Height = 6  # flush with the next one
    took = time.perf_counter()
    doc.recompute()
    print(f"  large, two made flush: {time.perf_counter() - took:.2f} s, lost {sum('?' in s for s in subs(mark.Ref))}")
    want = number_at(body.Shape, "Face", V(5, 5, 6))
    check("large, two made flush: their links are on the one face", subs(mark.Ref).count(want) >= 2, subs(mark.Ref).count(want))
    FoamApp.closeDocument(doc.Name)


def chain():
    """Each Combine takes the one before: the names stay short, and a link at the end follows an edit at the start."""
    doc = FoamApp.newDocument("Chain")
    last = doc.addObject("Part::Box", "P0")
    lengths = []
    for i in range(1, 25):
        box = doc.addObject("Part::Box", f"P{i}")
        box.Length, box.Width, box.Height, box.Placement.Base = 10, 10 if i % 2 else 8, 10, V(9 * i, 0, 0)
        body = doc.addObject("Part::MultiFuse", f"Body{i}")
        body.Shapes, body.Refine = [last, box], True
        last = body
        doc.recompute()
        lengths.append(max(len(str(name)) for name in last.Shape.ElementMap))
        if lengths[-1] > 2000:  # doubled at every step: 27 million characters after 18
            break
    check("chain: the names stay short", len(lengths) == 24 and lengths[-1] < 100, lengths)
    if len(lengths) == 24:
        mark = doc.addObject("App::FeaturePython", "Marks")
        mark.addProperty("App::PropertyLinkSub", "Ref")
        ends = V(0, 5, 5), V(226, 5, 5), V(100, 0, 5)
        mark.Ref = (last, [number_at(last.Shape, "Face", at) for at in ends])
        doc.recompute()
        doc.P0.Height = 12
        doc.recompute()
        want = [number_at(last.Shape, "Face", at) for at in ends]
        check("chain: links at the end follow an edit at the start", subs(mark.Ref) == want, (subs(mark.Ref), want))
    FoamApp.closeDocument(doc.Name)


def told_by_a_command():
    """An edit through a command names the feature and the body when a link could not be carried over."""
    from foamcad.cad import register_all  # noqa: PLC0415
    from foamcad.capability import CapabilityRegistry  # noqa: PLC0415
    from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: PLC0415
    from foamcad.revision import OperationJournal, RevisionGraph  # noqa: PLC0415
    from foamcad.semantic import RegionTable  # noqa: PLC0415

    with tempfile.TemporaryDirectory() as folder:
        path = Path(shutil.copy(FIXTURES / "bug5115_merged_116.foamcad", Path(folder) / "old.foamcad"))
        with mock.patch.object(name_repair, "BYTES_AT_ONCE", 1000):
            doc = opened(path, [])
        doc.UndoMode = 1
        before = named(doc), doc.Round.Shape.Volume, doc.B.Length.Value
        graph = RevisionGraph(root_actor="user")
        facade = Facade(graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                        journal=OperationJournal(), document=doc)
        register_all(facade)
        result = facade.execute(Command(command_id="CAD.FEATURE.SET", actor=Actor.USER, source=Source.GUI,
                                        expected_revision=graph.head, idempotency_key="5115",
                                        params={"object": "B", "property": "Length", "value": Quantity(40.0, "mm")}))
        lost = sorted(n for n, got in named(doc).items() if "?" in str(got))
        said = [w for w in result.warnings if "lost their edge or face" in w]
        check("a command that moves faces of a wrongly named body: done, no link jumped",
              result.succeeded and not wrong(doc, gone_is_fine=True), (result.message, wrong(doc, True)))
        check("... and each lost link is told, with its body", lost and len(said) == 1
              and all(f"{n} (on " in said[0] for n in lost), (lost, result.warnings))
        step_back(doc)
        check("... and Undo brings everything back", (named(doc), doc.Round.Shape.Volume, doc.B.Length.Value) == before
              and not wrong(doc), (named(doc), before))
        FoamApp.closeDocument(doc.Name)


def main():
    for label, step in (("new 14", lambda: new_document(14)), ("new 17", lambda: new_document(17)), ("Part::Fuse", as_part_fuse),
                        ("saved", saved_again), ("old, merged", lambda: old_file("bug5115_merged_116.foamcad", True)),
                        ("old, not merged", lambda: old_file("bug5115_plain_116.foamcad", False)),
                        ("over the limit", over_the_limit), ("told", told_by_a_command), ("worker", in_a_worker),
                        ("flush", lambda: made_flush("Part::MultiFuse")), ("flush, Part::Fuse", lambda: made_flush("Part::Fuse")),
                        ("flush, worker", made_flush_in_a_worker), ("not followed", not_followed), ("large", large),
                        ("chain", chain)):
        try:
            step()
        except Exception:  # noqa: BLE001
            check(f"{label} ran to the end", False, traceback.format_exc()[-800:])


if os.environ.get("FOAMCAD_5115_MAKE"):
    for file_name, wide in (("bug5115_merged_116.foamcad", 17), ("bug5115_plain_116.foamcad", 14)):
        made = FoamApp.newDocument("Names5115")
        build(made, wide)
        made.CreatedBy = made.LastModifiedBy = ""
        made.saveAs(str(Path(os.environ["FOAMCAD_5115_MAKE"]) / file_name))
        print("wrote", file_name, "wrong:", wrong(made), "misnamed:", misnamed(made.Body.Shape), named(made), flush=True)
        FoamApp.closeDocument(made.Name)
else:
    for kind in ("Wrn", "Err"):  # the evidence keeps the last lines only
        FoamApp.Console.SetStatus("Console", kind, False)
    main()
    print("\n".join(FAILED))
    print(f"[SUMMARY] {sum(RESULTS)} pass, {len(RESULTS) - sum(RESULTS)} fail")
sys.stdout.flush()
