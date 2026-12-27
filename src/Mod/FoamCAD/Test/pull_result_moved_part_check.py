# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless native check: a Pull with an option or a Result on a body inside a moved or turned part (F-2-14).

Every such Pull is one `PullResult` feature. It runs on a loose body first (the truth), then on the same body in a
moved part, a turned part, a part inside a part, and a Body in a turned part: each time the result must be the loose
one carried by the part. The controls are a plain Pull and a body with a placement of its own, right before the
repair. Then the part is moved, the result's distance is edited, a component of its own is moved, and the file is
saved, opened and rebuilt. A result saved by an older version (without the mark) keeps its shape.

FoamCADCmd runs this file as a module named after it, so the checks run at import.
Run:  FoamCADCmd Test/pull_result_moved_part_check.py      Judged by [PASS]/[FAIL] lines.
"""

from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _moved_inputs as env  # noqa: E402
from _moved_inputs import FoamApp, Placement, Rotation, Session, V, check, mm, results  # noqa: E402

MOVED = Placement(V(100, 0, 0), Rotation())
TURNED = Placement(V(100, 20, 30), Rotation(V(1, 2, 3), 50))
STEP = Placement(V(0, 0, 7), Rotation(V(0, 1, 0), 10))
#: the way the body is held: (part frames, the outermost first; the body's own placement; PartDesign Body)
WAYS = {"own placement": ([], TURNED, False), "moved part": ([MOVED], None, False),
        "turned part": ([TURNED], None, False), "part in a part": ([MOVED, TURNED], None, False),
        "Body in a turned part": ([TURNED], MOVED, True)}
CASES = {
    "plain": {},
    "both sides": dict(symmetric=True),
    "a direction": dict(direction=(1, 0, 2)),
    "wall thickness": dict(thickness=mm(4)),
    "taper": dict(taper=mm(10, "deg")),
    "through all": dict(through_all=True, result_policy="cut", target_body="B"),
    "new body": dict(result_policy="new_body"),
    "new component": dict(result_policy="new_component"),
    "join": dict(result_policy="join", target_body="B"),
    "cut": dict(result_policy="cut", target_body="B"),
    "copied face": dict(result_policy="copy_face"),
}


def model(way):
    """Box A 40x30x20 and a wider box B over it, held the given way; the frame everything is carried by."""
    frames, own, in_body = WAYS.get(way, ([], None, False))
    session = Session()
    doc, whole = session.doc, own or Placement()
    held = []
    for name, z, more in (("A", 0, 0), ("B", 23, 10)):
        if in_body:
            body = doc.addObject("PartDesign::Body", "Body" + name)
            obj = body.newObject("PartDesign::AdditiveBox", name)
            obj.Placement = Placement(V(-more, -more, z), Rotation())
            body.Placement = whole
            held.append(body)
        else:
            obj = doc.addObject("Part::Box", name)
            obj.Placement = whole * Placement(V(-more, -more, z), Rotation())
            held.append(obj)
        obj.Length, obj.Width, obj.Height = 40 + 2 * more, 30 + 2 * more, 20
    for index, frame in enumerate(reversed(frames)):
        part = doc.addObject("App::Part", "Part%d" % index)
        part.Group = held
        part.Placement = frame
        held = [part]
        whole = frame * whole
    doc.recompute()
    return session, whole


def world(obj):
    shape = obj.Shape.copy()
    shape.transformShape((obj.getGlobalPlacement() * obj.Placement.inverse()).toMatrix(), True)
    return shape


def numbers(shape, frame):
    """Volume, area and corners of `shape` read from inside `frame`: the same numbers as the loose case's."""
    shape = shape.copy()
    shape.transformShape(frame.inverse().toMatrix(), True)
    box = shape.optimalBoundingBox(False)
    return [round(v, 2) + 0.0 for v in (box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax,
                                         shape.Volume, shape.Area)]


def near(a, b):
    return len(a) == len(b) and all(abs(p - q) <= 0.02 + 1e-5 * abs(p) for p, q in zip(a, b))


def pull(session, options, whole, distance=5):
    options = dict(options)
    if "direction" in options:  # a direction is given in world numbers
        options["direction"] = list(whole.Rotation.multVec(V(*options["direction"])))
    answer = session.run("DIRECT.PULL.PLANAR", base="A", faces=[6], distance=mm(distance), **options)
    made = results(session, answer) if answer.succeeded else []
    return answer, made[-1] if made else None


def truth(options, distance=5, alone=False):
    session, whole = model("loose")
    try:
        if alone:
            session.doc.removeObject("B")
        answer, made = pull(session, options, whole, distance)
        return numbers(world(made), whole) if made is not None else answer.message
    finally:
        session.close()


def later(label, session, made, way, options, want, whole):
    """The part is moved, the distance edited, an own component moved, the file saved, opened and rebuilt."""
    doc = session.doc
    part = made.getParentGeoFeatureGroup()
    own = part if options.get("result_policy") == "new_component" else None
    if own is not None:
        part = own.getParentGeoFeatureGroup()
    outer = part
    while outer.getParentGeoFeatureGroup() is not None:
        outer = outer.getParentGeoFeatureGroup()
    outer.Placement = STEP * outer.Placement
    whole = STEP * whole
    for how, force in (("moved", False), ("rebuilt", True)):
        if force:
            made.touch()
        doc.recompute()
        got = numbers(world(made), whole)
        check("%s: carried along when the part is %s" % (label, how), near(want, got), [got, want])
    if own is not None:
        own.Placement = STEP
        frame = part.getGlobalPlacement()
        whole = frame * STEP * frame.inverse() * whole
        made.touch()
        doc.recompute()
        got = numbers(world(made), whole)
        check("%s: stays with its component when that is moved" % label, near(want, got), [got, want])
    if hasattr(made, "Distance"):
        made.Distance = 6
        doc.recompute()
        more = truth(options, 6)
        got = numbers(world(made), whole)
        check("%s: right after its distance was edited" % label, near(more, got), [got, more])
        want = more
    name, path = made.Name, str(Path(tempfile.mkdtemp()) / "pull.foamcad")
    doc.saveAs(path)
    session.close()
    doc = session.doc = FoamApp.openDocument(path)
    got = numbers(world(doc.getObject(name)), whole)
    doc.getObject(name).touch()
    doc.recompute()
    again = numbers(world(doc.getObject(name)), whole)
    check("%s: the same after opening and rebuilding the file" % label, near(want, got) and near(want, again),
          [got, again, want])


def one(name, options, way, want):
    label = "%s, %s" % (name, way)
    session, whole = model(way)
    try:
        answer, made = pull(session, options, whole)
        got = numbers(world(made), whole) if made is not None else answer.message
        right = made is not None and near(want, got)
        check("%s: stands where the loose one does, in the part" % label, right, [got, want])
        if right and WAYS[way][0] and hasattr(made, "ResultPolicy") and not WAYS[way][2]:
            later(label, session, made, way, options, want, whole)
    except Exception as exc:  # noqa: BLE001 - a crash is a FAIL line, not a silent stop
        env.traceback.print_exc()
        check("%s ran without an exception" % label, False, exc)
    finally:
        session.close()


def old_result():
    """A result of an older version has no mark: opening the file and rebuilding it change nothing."""
    session, _whole = model("turned part")
    try:
        _answer, made = pull(session, dict(symmetric=True), _whole)
        if "InContainerFrame" in made.PropertiesList:
            made.removeProperty("InContainerFrame")
        doc = session.doc
        made.touch()
        doc.recompute()
        stored, name = numbers(world(made), Placement()), made.Name
        path = str(Path(tempfile.mkdtemp()) / "old.foamcad")
        doc.saveAs(path)
        session.close()
        doc = session.doc = FoamApp.openDocument(path)
        check("old result: opening the file keeps its shape", near(stored, numbers(world(doc.getObject(name)), Placement())))
        doc.getObject(name).touch()
        doc.recompute()
        check("old result: a rebuild keeps its shape", near(stored, numbers(world(doc.getObject(name)), Placement())))
    finally:
        session.close()


started = time.time()
env.watchdog()
for case, given in CASES.items():
    loose = truth(given)
    if check("%s: control, the loose body" % case, isinstance(loose, list), loose):
        apart = truth(given, alone=True) if "result_policy" not in given else loose
        for held in WAYS:  # the pull runs into B and joins it (BUG-5140); a PartDesign Body stays a body of its own
            one(case, given, held, apart if WAYS[held][2] else loose)
old_result()
env.finish("pull_result_moved_part_check", started)
