# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check: a result made from inputs in two parts at different places, afterwards (F-21-1, F-5-5).

For each command the second input's part is moved, then the first one's. The result must be what the command makes from
loose inputs at the new places (made fresh each time, that is the truth), undo brings the shape before back, the
command itself is one undo step, and a saved and reopened file shows and rebuilds the same shape. The same steps with
loose inputs are the control.

A file from before the repair holds results that link straight into the other part. Opening it must not change them;
the next command that rebuilds such a result names it in a warning.

FoamCADCmd runs this file as a module named after it, so the checks run at import.
Run:  FoamCADCmd Test/moved_inputs_follow_check.py      Judged by [PASS]/[FAIL] lines.
"""

from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _moved_inputs as env  # noqa: E402
from _moved_inputs import (  # noqa: E402
    FRAMES, REASON, FoamApp, Placement, Rotation, Session, V, above, across, box, build, check, face, line, mm,
    results, same, seen, wire)

UP = Placement(V(0, 0, 7), Rotation())
LOW, NEXT = face((0, 0, 0), (20, 0, 0), (20, 10, 0), (0, 10, 0)), face((0, 10, 0), (20, 10, 0), (20, 20, 0), (0, 20, 0))
LOOPS = [wire((0, 0, z), (40, 0, z), (40, 30, z), (0, 30, z), (0, 0, z)) for z in (0, 60)]
CASES = [
    ("Fuse", "CAD.BOOLEAN.FUSE", [("A", box()), ("B", box(60, 20, 10))], dict(base="A", tool="B")),
    ("Mirror about a face", "CAD.MIRROR", [("A", box()), ("T", across(130))], dict(base="A", plane="T.Face1")),
    ("Linear pattern", "CAD.PATTERN.LINEAR", [("A", box()), ("E", line((0, 0, 0), (0, 0, 10)))],
     dict(base="A", axis="E.Edge1", count=3, spacing=mm(60))),
    ("Loft", "CAD.LOFT", [("S1", LOOPS[0]), ("S2", LOOPS[1])], dict(sections=["S1", "S2"], solid=True)),
    ("Sew", "CAD.SURFACE.SEW", [("A", LOW), ("B", NEXT)], dict(sources=["A", "B"])),
    ("Blend curve", "CAD.CURVE.BLEND", [("E1", line((0, 0, 0), (50, 0, 0))), ("E2", line((80, 30, 0), (120, 30, 10)))],
     dict(start="E1.Edge1", start_end="end", end="E2.Edge1", end_end="start")),
    ("Pull up to a slanted face", "DIRECT.PULL.UP_TO", [("A", box()), ("T", above(80, 20))],
     dict(base="A", faces=[6], target="T", target_face=1)),
    ("Pocket by a sketch", "CAD.POCKET", [("A", box(0, 0, -40)), ("S", [(10, 10), (30, 10), (30, 30), (10, 30)])],
     dict(base="A", profile="S", depth=mm(10), body=False)),
    ("Pattern of a Body along an edge", "CAD.PATTERN.LINEAR",
     [("A", ("body", 20, 20, 20, 0, 0, 0)), ("E", line((0, 0, 0), (10, 5, 0)))],
     dict(base="A", axis="E.Edge1", count=3, spacing=mm(40))),
    ("Mirror of a Body about a face", "CAD.MIRROR", [("A", ("body", 100, 50, 40, 0, 0, 0)), ("T", above(90, 20))],
     dict(base="A", plane="T.Face1")),
    ("Mirror about a datum plane", "CAD.MIRROR", [("A", box()), ("DatumPlane", ("plane", 130))],
     dict(base="A", plane="DatumPlane")),
]


def truth(operation, inputs, params, moved):
    """What the command makes from loose inputs when those in `moved` stand 7 mm higher."""
    session = Session()
    try:
        build(session, "loose", inputs)
        for name in moved:
            session.doc.getObject(name).Placement = UP * session.doc.getObject(name).Placement
        session.doc.recompute()
        answer = session.run(operation, **params)
        return [seen(o) for o in results(session, answer)]
    finally:
        session.close()


def follow(label, operation, inputs, params, way):
    label = "%s, %s" % (label, way)
    session = Session()
    doc = session.doc
    try:
        build(session, way, inputs)
        doc.clearUndos()
        before = {o.Name for o in doc.Objects}
        shown = [doc.getObject(n).Visibility for n, _shape in inputs]
        answer = session.run(operation, **params)
        made = [o.Name for o in results(session, answer)] if answer.succeeded else []
        start = truth(operation, inputs, params, ())
        now = lambda: [seen(doc.getObject(n)) for n in made]  # noqa: E731
        if not check("%s: made at the right place" % label, answer.succeeded and same(start, now()),
                     answer.message if not answer.succeeded else now()):
            return  # nothing to follow
        steps = doc.UndoCount
        doc.undo()
        check("%s: the command is one undo step and leaves nothing behind" % label,
              steps == 1 and {o.Name for o in doc.Objects} == before
              and [doc.getObject(n).Visibility for n, _shape in inputs] == shown,
              (steps, len(doc.Objects), len(before)))
        doc.redo()
        doc.recompute()
        check("%s: redo brings it back" % label, all(doc.getObject(n) for n in made) and same(start, now()))
        for name in (inputs[1][0], inputs[0][0]):
            holder = doc.getObject(name).getParentGeoFeatureGroup() or doc.getObject(name)
            doc.openTransaction("Move")
            holder.Placement = UP * holder.Placement
            doc.recompute()
            doc.commitTransaction()
            want = truth(operation, inputs, params, (name,))
            check("%s: follows when %s is moved" % (label, name), same(want, now()), "got %s, want %s" % (now(), want))
            doc.undo()
            doc.recompute()
            check("%s: undo of that move" % label, same(start, now()), now())
        path = str(Path(tempfile.mkdtemp()) / "moved.foamcad")
        doc.saveAs(path)
        session.close()
        doc = session.doc = FoamApp.openDocument(path)
        check("%s: the same after opening the file" % label, same(start, now()), now())
        for obj in doc.Objects:
            obj.touch()
        doc.recompute()
        check("%s: the same after a full rebuild" % label, same(start, now()), now())
    except Exception as exc:  # noqa: BLE001 - a crash is a FAIL line, not a silent stop
        env.traceback.print_exc()
        check("%s ran without an exception" % label, False, exc)
    finally:
        session.close()


def old_file():
    """A Fuse across two parts as every version up to now stored it: plain links, each read in its own part."""
    session = Session()
    doc = session.doc
    build(session, "nested", CASES[0][2])
    fuse = doc.addObject("Part::MultiFuse", "OldFusion")
    fuse.Shapes = [doc.A, doc.B]
    doc.recompute()
    stored = [seen(fuse)]
    path = str(Path(tempfile.mkdtemp()) / "old.foamcad")
    doc.saveAs(path)
    session.close()
    doc = FoamApp.openDocument(path)
    session = Session(doc)
    try:
        check("old file: opening it keeps the shape and touches nothing",
              same(stored, [seen(doc.OldFusion)]) and "Up-to-date" in doc.OldFusion.State, doc.OldFusion.State)
        answer = session.run("DIRECT.MOVE.BODY", base="B", position=[mm(1), mm(0), mm(0)])
        said = " ".join(str(w) for w in answer.warnings or [])
        check("old file: control, the move of an input is carried out", answer.succeeded, answer.message)
        check("old file: the command that rebuilds the old result names it and the cause",
              "OldFusion" in said and REASON in said, "warnings: %r" % said)
    finally:
        session.close()


def origin_plane(operation, key, far):
    """Mirror (`key` plane) and Split (`tool`) by the YZ plane of another part's origin, before and after moves."""
    session = Session()
    doc = session.doc
    try:
        build(session, "nested", [("A", box())])
        other = doc.addObject("App::Part", "Other")
        other.Placement = Placement(V(far, 5, 6), Rotation(V(1, 0, 0), 25))
        doc.recompute()
        plane = next(f.Name for f in other.Origin.OriginFeatures if f.Role == "YZ_Plane")
        answer = session.run(operation, **{"base": "A", key: plane})
        made = results(session, answer) if answer.succeeded else []

        def right(at, up, step):
            got = sorted([seen(o)[:6] for o in made])
            ends = [(2 * at - 100, 2 * at)] if key == "plane" else [(0, at), (at, 100)]
            want = [[a, 0, up, b, 50, 40 + up] for a, b in ends]
            check("origin plane, %s: %s" % (operation, step), len(got) == len(want) and all(
                abs(p - q) < .01 for x, y in zip(got, want) for p, q in zip(x, y)),
                "got %s, want %s; %s" % (got, want, answer.message))
        right(far, 0, "at its place")
        if key == "plane":  # the pieces of a split are plain shapes
            other.Placement = Placement(V(10, 0, 0), Rotation()) * other.Placement
            doc.recompute()
            right(far + 10, 0, "follows the part of the plane")
            doc.PartA.Placement = UP * doc.PartA.Placement
            doc.recompute()
            right(far + 10, 7, "the plane stays when the part of the body moves")
    finally:
        session.close()


started = time.time()
env.watchdog()
assert not FRAMES[0].isSame(FRAMES[1], 1e-9)
for case in CASES:
    follow(*case, "loose")
    follow(*case, "nested")
origin_plane("CAD.MIRROR", "plane", 130)
origin_plane("DIRECT.SPLIT.BODY", "tool", 40)
old_file()
env.finish("moved_inputs_follow_check", started)
