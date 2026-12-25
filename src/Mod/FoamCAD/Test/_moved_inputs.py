# SPDX-License-Identifier: LGPL-2.1-or-later
"""Shared by the moved_inputs_*_check files (F-21-1, F-5-5): one command, its inputs at the same places of the model
each time, but held differently in the tree.

- loose:  every input at the top level. The control: the numbers in WANT were read before the repair.
- shared: every input in one moved, turned App::Part. The second control.
- mixed:  the first input loose, each other one in a moved part of its own.
- home:   the first input in a moved part, the others loose.
- nested: each input in a moved part of its own.

In every way the command must make the same shape at the same place of the model, and the result belongs to the part
of the first input. A way that is not supported may be refused, but in words that name the cause.
"""

from __future__ import annotations

import os
import sys
import threading
import time
import traceback
from pathlib import Path
from uuid import uuid4

_HERE = Path(__file__).resolve().parents[1]
if not os.environ.get("FOAMCAD_FROM_BUILD") and (_HERE / "foamcad").is_dir():
    sys.path.insert(0, str(_HERE))
    for _name in [n for n in sys.modules if n == "foamcad" or n.startswith("foamcad.")]:
        del sys.modules[_name]  # test-hygiene-ok: a development run swaps in this tree's foamcad

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad import cad, direct  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

V, Placement, Rotation = FoamApp.Vector, FoamApp.Placement, FoamApp.Rotation
#: where the moved parts stand; the n-th input goes into the n-th one
FRAMES = [Placement(V(500, 0, 50), Rotation(V(0, 0, 1), 90)), Placement(V(0, 300, 20), Rotation(V(1, 0, 0), 90)),
          Placement(V(30, -70, 0), Rotation(V(0, 1, 0), 30)), Placement(V(9, 9, 9), Rotation(V(1, 1, 0), 20))]
#: the words of an honest refusal (they follow the names of the two objects)
REASON = "in parts with different positions"
passed = failed = 0


def watchdog(seconds=240):
    """End this process, and only this one, if the check hangs."""
    def stop():
        print("[FAIL] the check did not end within %d s" % seconds, flush=True)
        os._exit(3)

    timer = threading.Timer(seconds, stop)
    timer.daemon = True
    timer.start()


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, "" if condition or not detail else ": %s" % (detail,)),
          flush=True)
    return bool(condition)


def mm(value, unit="mm"):
    return Quantity(float(value), unit)


def face(*points):
    return Part.Face(wire(*points, points[0]))


def wire(*points):
    return Part.makePolygon([V(*p) for p in points])


def line(a, b):
    return Part.makeLine(V(*a), V(*b))


def box(x=0, y=0, z=0, length=100, width=50, height=40):
    return Part.makeBox(length, width, height, V(x, y, z))


def across(x, low=-20, high=80):
    """A face square to X; with the default size it cuts right through the standard box."""
    return face((x, low, low), (x, high, low), (x, high, high), (x, low, high))


def above(z, rise=0):
    """A wide face over the standard box, `rise` higher at its far X end."""
    return face((-50, -50, z), (200, -50, z + rise), (200, 200, z + rise), (-50, 200, z))


class Session:
    def __init__(self, doc=None):
        self.doc = doc if doc is not None else FoamApp.newDocument("moved_inputs")
        self.doc.UndoMode = 1
        self.facade = Facade(document=self.doc, graph=RevisionGraph(root_actor="user"), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv(), journal=OperationJournal())
        cad.register_all(self.facade)
        direct.register_all(self.facade)

    def run(self, operation, /, **params):
        return self.facade.execute(Command(operation, Actor.USER, Source.API, self.facade.head, uuid4().hex, params))

    def close(self):
        FoamApp.closeDocument(self.doc.Name)


def add(doc, name, spec, frame):
    """The input `name`, seen at the same place of the model from inside a part standing at `frame`. `spec` is a
    shape, a list of (x, y) = a closed sketch, or ("body", length, width, height, x, y, z) = a PartDesign Body,
    or ("plane", x) = a datum plane square to X."""
    back = frame.inverse()
    if isinstance(spec, list):
        obj = doc.addObject("Sketcher::SketchObject", name)
        points = [V(x, y, 0) for x, y in spec]
        for a, b in zip(points, points[1:] + points[:1]):
            obj.addGeometry(Part.LineSegment(a, b), False)
        obj.Placement = back
    elif isinstance(spec, tuple) and spec[0] == "plane":
        obj = doc.addObject("PartDesign::Plane", name)
        obj.Placement = back * Placement(V(spec[1], 5, 6), Rotation(V(0, 1, 0), 90))
    elif isinstance(spec, tuple):
        obj = doc.addObject("PartDesign::Body", name)
        solid = obj.newObject("PartDesign::AdditiveBox", "In" + name)
        solid.Length, solid.Width, solid.Height = spec[1:4]
        obj.Placement = back * Placement(V(*spec[4:]), Rotation())
    else:
        obj = doc.addObject("Part::Feature", name)
        obj.Shape = spec.copy()
        obj.Placement = back
    return obj


def build(session, way, inputs):
    """The inputs, held in the tree the given way."""
    doc, first = session.doc, None
    for index, (name, spec) in enumerate(inputs):
        moved = {"loose": False, "mixed": index > 0, "home": index == 0}.get(way, True)
        frame = FRAMES[0 if way == "shared" else index % 4] if moved else Placement()
        obj = add(doc, name, spec, frame)
        if not moved:
            continue
        if way == "shared" and first is not None:
            first.addObject(obj)
            continue
        part = doc.addObject("App::Part", "Part" + name)
        part.addObject(obj)
        part.Placement = frame
        first = first or part
    doc.recompute()


def seen(obj):
    """What the model shows of `obj`: world box, volume, area, length."""
    shape = obj.Shape.copy()
    shape.transformShape((obj.getGlobalPlacement() * obj.Placement.inverse()).toMatrix(), True)
    b = shape.optimalBoundingBox(False)  # BoundBox takes in the poles of a surface: larger in a turned part
    return [round(v, 2) + 0.0 for v in (b.XMin, b.YMin, b.ZMin, b.XMax, b.YMax, b.ZMax,
                                         sum(s.Volume for s in shape.Solids), shape.Area, shape.Length)]


def outer_part(obj):
    """The name of the outermost container of `obj` that is no Body; empty at the top level."""
    found = ""
    while obj.getParentGeoFeatureGroup() is not None:
        obj = obj.getParentGeoFeatureGroup()
        if obj.TypeId != "PartDesign::Body":
            found = obj.Name
    return found


def results(session, answer):
    """The shapes the command made (or, when it made none, changed) that the model shows."""
    skip = ("App::Part", "App::DocumentObjectGroup", "App::Link", "PartDesign::SubShapeBinder")
    refs = [session.doc.getObject(r.identifier) for r in (answer.created or answer.modified or [])]
    return [o for o in refs if o is not None and o.TypeId not in skip and getattr(o, "Shape", None) is not None
            and not o.Shape.isNull() and o.Visibility]


def same(a, b):
    return len(a) == len(b) and all(abs(p - q) <= 0.2 + 2e-3 * abs(p) for x, y in zip(a, b) for p, q in zip(x, y))


def honest(answer, names):
    """Refused in words that name two of the inputs and say why."""
    text = str(answer.message or "")
    return not answer.succeeded and REASON in text and sum(n in text for n in names) >= 2


def one(label, operation, inputs, params, want, way):
    session = Session()
    try:
        build(session, way, inputs)
        answer = session.run(operation, **params)
        made = results(session, answer) if answer.succeeded else []
        got = [seen(o) for o in made]
        text = str(answer.message or "")[:200] if not answer.succeeded else "got %s, want %s" % (got, want)
        if want is None:
            check("%s, %s: no numbers to compare with" % (label, way), False, text)
            return
        right = answer.succeeded and same(want, got)
        if way in ("mixed", "home", "nested"):
            check("%s, %s: never a wrong shape (right, or refused with the reason)" % (label, way),
                  right or honest(answer, [n for n, _spec in inputs]), text)
        check("%s, %s: the shape and place of the loose case" % (label, way), right, text)
        if way != "loose" and right:
            home = outer_part(session.doc.getObject(inputs[0][0]))
            check("%s, %s: the result is in the part of the first input" % (label, way),
                  all(outer_part(o) == home for o in made), [(o.Name, outer_part(o)) for o in made])
    except Exception as exc:  # noqa: BLE001 - a crash is a FAIL line, not a silent stop
        traceback.print_exc()
        check("%s, %s ran without an exception" % (label, way), False, exc)
    finally:
        session.close()


def run_cases(name, cases, want):
    started = time.time()
    watchdog()
    for label, operation, inputs, params, *ways in cases:  # ways: where numbers are read in the part
        for way in ways or ("loose", "shared", "mixed", "home", "nested"):
            if len(inputs) == 1 and way not in ("loose", "shared"):
                continue  # one input: the same as loose or shared
            one(label, operation, inputs, params, want.get(label), way)
    finish(name, started)


def finish(name, started):
    print("%s: %d pass / %d fail (%.1f s)" % (name, passed, failed, time.time() - started), flush=True)
