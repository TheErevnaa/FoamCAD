# SPDX-License-Identifier: LGPL-2.1-or-later
"""BUG-4888: Undo and Redo give a Draft line or wire back exactly (headless).

A wire moved as a whole kept a wrong first or last point after one Undo: the stock Wire writes Points from Start, End
and Length whenever one of them changes, also while Undo puts the properties back one at a time. Typing a Start, an End
or a Length still moves the points, and a saved wire opens as it was.

Run:  foamcadcmd Test/bug4888_draft_wire_undo_check.py
"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import Draft  # noqa: E402
import FoamApp as App  # noqa: E402
from a7_env import V, check, finish  # noqa: E402

LINE = [V(1, 2, 3), V(11, 2, 3)]
WIRE = [V(0, 0, 0), V(10, 0, 0), V(10, 0, 20)]


def state(obj):
    def rounded(vector):
        return tuple(round(c, 6) + 0.0 for c in vector)
    return ([rounded(p) for p in obj.Points], rounded(obj.Placement.Base), tuple(round(q, 6) for q in obj.Placement.Rotation.Q),
            rounded(obj.Start), rounded(obj.End), round(obj.Length.Value, 6),
            sorted(rounded(v.Point) for v in obj.Shape.Vertexes))


def move(obj):
    placement = obj.Placement
    placement.Base = placement.Base + V(3, 4, 5)
    obj.Placement = placement


def turn(obj):
    obj.Placement = App.Placement(V(5, 0, 0), App.Rotation(V(0, 0, 1), 90)).multiply(obj.Placement)


def points(obj):
    obj.Points = [p + V(3, 4, 5) for p in obj.Points]


def start(obj):
    obj.Start = obj.Start + V(-2, 1, 0)


def end(obj):
    obj.End = obj.End + V(0, 7, 0)


def length(obj):
    obj.Length = 25


def world(obj):
    return [obj.Placement.multVec(p) for p in obj.Points]


for shape, pts in (("line", LINE), ("wire", WIRE)):
    for change in (move, turn, points, start, end) + ((length,) if shape == "line" else ()):
        what = "%s, %s" % (shape, change.__name__)
        doc = App.newDocument("Undo")
        doc.UndoMode = 1
        obj = Draft.make_wire(list(pts), face=False)
        doc.recompute()
        before = state(obj)
        doc.openTransaction("change")
        change(obj)
        doc.recompute()
        doc.commitTransaction()
        after = state(obj)
        check(after != before, "%s: changes the object" % what)
        if change is start:
            check(world(obj)[0].isEqual(obj.Start, 1e-6), "%s: a typed Start moves the first point" % what)
        if change is end:
            check(world(obj)[-1].isEqual(obj.End, 1e-6), "%s: a typed End moves the last point" % what)
        if change is length:
            check(abs((world(obj)[1] - world(obj)[0]).Length - 25) < 1e-6, "%s: a typed Length moves the end" % what)
        for turn_no in (1, 2):
            doc.undo()
            doc.recompute()
            check(state(obj) == before, "%s: Undo %d gives it back: %s" % (what, turn_no, state(obj)[0]))
            doc.redo()
            doc.recompute()
            check(state(obj) == after, "%s: Redo %d does it again: %s" % (what, turn_no, state(obj)[0]))
        doc.openTransaction("dropped")
        change(obj)
        doc.recompute()
        doc.abortTransaction()
        doc.recompute()
        check(state(obj) == after, "%s: a dropped change leaves nothing: %s" % (what, state(obj)[0]))
        doc.undo()
        doc.recompute()
        name = obj.Name
        for label, wanted in (("undone", before), ("redone", after)):
            path = str(Path(tempfile.mkdtemp()) / "wire.foamcad")
            doc.saveAs(path) if label == "undone" else (doc.redo(), doc.recompute(), doc.saveAs(path))
            shut = doc.Name
            App.closeDocument(shut)
            doc = App.openDocument(path)
            obj = doc.getObject(name)
            check(state(obj) == wanted, "%s: saved %s, opens the same: %s" % (what, label, state(obj)[0]))
            obj.touch()
            doc.recompute()
            check(state(obj) == wanted, "%s: and stays so when it is calculated again" % what)
            if label == "undone":  # the undo list ends with the file: make the change once more for the second file
                doc.UndoMode = 1
                doc.openTransaction("change")
                change(obj)
                doc.recompute()
                doc.commitTransaction()
                doc.undo()
                doc.recompute()
        App.closeDocument(doc.Name)
finish("bug4888_draft_wire_undo_check")
