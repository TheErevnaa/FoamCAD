# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-11-27: a direct edit on a face of a box follows when a size of the box is changed.

The face is the same one by its element name: only its area and its middle change. Every row builds the edit on a box,
changes one size in the property panel's way and compares the volume with the same edit made on a box of that size.
A face that was cut in two stays an error, and a shape without names is followed only by its plane.
"""
import os
import sys
import tempfile
import traceback

_here = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [p for p in (_here, os.path.dirname(_here)) if p not in sys.path]

import FoamApp
import Part

from foamcad.facade.envelope import Quantity
from stale_dependants_check import X, Z, V, box, face, mm, near, session, told

passed = failed = 0
SIZE = {"Length": 200, "Width": 100, "Height": 100}
CHANGES = {"Length": 260, "Width": 160, "Height": 40}


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, " -- %s" % (detail,) if detail != "" else ""), flush=True)


def pull(run, o, normal=X, by=100, **extra):
    return run("DIRECT.PULL.PLANAR", base=o.Name, seed=face(o.Shape, normal), distance=mm(by), **extra)[1]


def drilled(doc, b):
    hole = doc.addObject("Part::Cylinder", "Hole")
    hole.Radius, hole.Height, hole.Placement.Base = 5, 400, V(20, 20, -10)
    cut = doc.addObject("Part::Cut", "Drilled")
    cut.Base, cut.Tool = b, hole
    doc.recompute()
    return cut


def rounded(doc, b):
    f = doc.addObject("Part::Fillet", "Rounded")
    f.Base, f.Edges = b, [(9, 8.0, 8.0)]
    doc.recompute()
    return f


def of_kind(shape, kind):
    return next(i for i, f in enumerate(shape.Faces, 1) if type(f.Surface).__name__ == kind)


def fill(doc, run, b, made, operation):
    o = made(doc, b)
    return run(operation, base=o.Name, faces=[of_kind(o.Shape, "Cylinder")])[1]


EDITS = {
    "Pull +100": lambda doc, run, b: pull(run, b),
    "Pull -30": lambda doc, run, b: pull(run, b, by=-30),
    "Pull, both sides": lambda doc, run, b: pull(run, b, by=20, symmetric=True),
    "Pull, new body": lambda doc, run, b: pull(run, b, by=20, result_policy="new_body"),
    "Pull, draft 5": lambda doc, run, b: run("DIRECT.PULL.CONICAL", base=b.Name, faces=[face(b.Shape, X)],
                                             distance=mm(20), taper=Quantity(5.0, "deg"))[1],
    "Move Face": lambda doc, run, b: run("DIRECT.MOVE.FACE", base=b.Name, faces=[face(b.Shape, X)],
                                         distance=mm(20))[1],
    "Offset Face": lambda doc, run, b: run("DIRECT.OFFSET.FACE", base=b.Name, seed=face(b.Shape, X), distance=mm(-10))[1],
    "Draft": lambda doc, run, b: run("CAD.DRAFT", base=b.Name, faces=[face(b.Shape, X)], neutral_face=face(b.Shape, -Z),
                                     angle=Quantity(5.0, "deg"))[1],
    "Fill Hole": lambda doc, run, b: fill(doc, run, b, drilled, "DIRECT.FILL.HOLE"),
    "Fill Round": lambda doc, run, b: fill(doc, run, b, rounded, "DIRECT.FILL.ROUND"),
    "Pull on a cut box": lambda doc, run, b: pull(run, drilled(doc, b)),
    "Pull, then Pull the top": lambda doc, run, b: pull(run, pull(run, b), Z, 25),
    "Pull, Offset, Move Face": lambda doc, run, b: run("DIRECT.MOVE.FACE", **(lambda o: dict(
        base=o.Name, faces=[face(o.Shape, V(0, 1, 0))], distance=mm(7)))(
            run("DIRECT.OFFSET.FACE", **(lambda p: dict(base=p.Name, seed=face(p.Shape, Z), distance=mm(5)))(pull(run, b)))[1]))[1],
}


def made(kind, **size):
    doc, run = session()
    b = box(doc, "B", *(dict(SIZE, **size)[k] for k in ("Length", "Width", "Height")))
    return doc, run, b, EDITS[kind](doc, run, b)


def volume(o):
    return -1.0 if o is None or o.Shape.isNull() else o.Shape.Volume


def every_edit_follows():
    for kind in EDITS:
        for name, value in CHANGES.items():
            doc, run, b, o = made(kind)
            before, label = volume(o), o.Name if o else ""
            result, _ = run("CAD.FEATURE.EDIT", object="B", property=name, value=mm(value))
            o = doc.getObject(label)
            want = volume(made(kind, **{name: value})[3])
            check("%s, then %s %s -> %s" % (kind, name, SIZE[name], value),
                  before > 0 and want > 0 and near(volume(o), want) and "Invalid" not in o.State,
                  "V=%.1f want %.1f %s" % (volume(o), want, told(result)[:160]))
            for each in list(FoamApp.listDocuments()):
                FoamApp.closeDocument(each)


def undo_redo_reopen():
    for kind in ("Pull +100", "Pull, both sides"):
        doc, run, b, o = made(kind)
        name, old = o.Name, volume(o)
        run("CAD.FEATURE.EDIT", object="B", property="Width", value=mm(160))
        new = volume(o)
        run("DOC.HISTORY.UNDO")
        check("%s: undo brings the old size back" % kind, near(volume(doc.getObject(name)), old), volume(doc.getObject(name)))
        run("DOC.HISTORY.REDO")
        check("%s: redo the new one" % kind, near(volume(doc.getObject(name)), new) and not near(old, new), volume(doc.getObject(name)))
        for old_file in (False, True):
            if old_file:  # as an earlier version saved it
                o = doc.getObject(name)
                for prop in ("TargetNames",) + (("BaseFrame",) if "both" in kind else ()):
                    o.setPropertyStatus(prop, "-LockDynamic")
                    o.removeProperty(prop)
            path = os.path.join(tempfile.mkdtemp(), "resized.FCStd")
            doc.saveAs(path)
            FoamApp.closeDocument(doc.Name)
            doc = FoamApp.openDocument(path)
            what = "%s, %s reopened" % (kind, "file without names" if old_file else "file")
            o = doc.getObject(name)
            check(what + ": the shape is as saved, nothing is touched", near(volume(o), new) and "Up-to-date" in o.State, (volume(o), o.State))
            doc.getObject("B").Height = 40 if old_file else 60
            doc.recompute()
            new = new * (40 / 60 if old_file else 60 / 100)
            check(what + ": the next change is followed", near(volume(o), new), "V=%.1f want %.1f %s" % (volume(o), new, o.State))


def a_split_face_stays_an_error():
    doc, run = session()
    b, slot = box(doc, "B", 200, 100, 100), box(doc, "Slot", 400, 10, 400, (-50, 150, -50))
    cut = doc.addObject("Part::Cut", "Cut")
    cut.Base, cut.Tool = b, slot
    doc.recompute()
    p = pull(run, cut)
    old = volume(p)
    slot.Placement.Base = V(-50, 40, -50)
    doc.recompute()
    check("the pulled face is cut in two: an error, none of the two is guessed", "Invalid" in p.State, (p.State, volume(p)))
    check("and it says why", "relinked" in p.getStatusString() or "ambiguous" in p.getStatusString(), p.getStatusString()[:300])
    slot.Placement.Base = V(-50, 150, -50)
    doc.recompute()
    check("the slot moved away again: the pull is back", near(volume(p), old), (volume(p), p.State))
    doc, run = session()
    b = box(doc, "B", 200, 100, 100)
    result, _ = run("CAD.FEATURE.EDIT", object=pull(run, b).Base.Name, property="Width", value=mm(0.5), on_failure="refuse")
    check("control: a very thin box is followed as well", result.succeeded, told(result)[:200])


def numbers_of_an_import_are_not_names():
    doc, run = session()
    b = doc.addObject("Part::Feature", "Import")
    b.Shape = Part.makeBox(200, 100, 100)
    doc.recompute()
    p = pull(run, b)
    b.Shape = Part.makeBox(200, 160, 100)
    doc.recompute()
    check("an import in the same plane is followed by the plane", near(volume(p), 300 * 160 * 100), (volume(p), p.State))
    b.Shape = Part.makeBox(230, 160, 100)
    doc.recompute()
    check("an import that has nothing in that plane is not followed by a number", "Invalid" in p.State, (volume(p), p.State))


CASES = (every_edit_follows, undo_redo_reopen, a_split_face_stays_an_error, numbers_of_an_import_are_not_names)


def main():
    for case in CASES:
        try:
            case()
        except Exception:  # noqa: BLE001
            check("%s ran without an exception" % case.__name__, False, traceback.format_exc()[-500:])
        for name in list(FoamApp.listDocuments()):
            FoamApp.closeDocument(name)
    print("%s: %d pass, %d fail" % (__name__, passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
