# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-5-4: a trim keeps its side when the source is made longer or shorter.

Headless facade (FoamCADCmd); every expected value is box, tube or plane arithmetic.
"""

from __future__ import annotations

import math
import os
import sys
import tempfile
import traceback
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

V, Placement, Rotation = FoamApp.Vector, FoamApp.Placement, FoamApp.Rotation
X, Z = V(1, 0, 0), V(0, 0, 1)
passed = failed = 0


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, " -- %s" % (detail,) if detail != "" else ""), flush=True)


def mm(v):
    return Quantity(float(v), "mm")


def session():
    doc = FoamApp.newDocument("P38L28")
    doc.UndoMode = 1
    facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
    register_families(facade)

    def run(operation, **params):
        before = {o.Name for o in doc.Objects}
        result = facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))
        made = [o for o in doc.Objects if o.Name not in before and hasattr(o, "Shape")]
        return result, (made[-1] if made else None)

    return doc, run


def box(doc, name, length, width, height, at=(0, 0, 0)):
    o = doc.addObject("Part::Box", name)
    o.Length, o.Width, o.Height, o.Placement.Base = length, width, height, V(*at)
    doc.recompute()
    return o


def face(shape, normal):
    for i, f in enumerate(shape.Faces, 1):
        u0, u1, v0, v1 = f.ParameterRange
        if type(f.Surface).__name__ == "Plane" and f.normalAt((u0 + u1) / 2, (v0 + v1) / 2).dot(normal) > 0.999:
            return i
    raise LookupError(normal)


def told(result):
    return " ".join([str(result.message)] + [str(w) for w in result.warnings])


def near(a, b, tol=1e-3):
    return abs(a - b) <= tol * max(1.0, abs(b))


def trimmed(kind, picks, mode="keep", mutual=False):
    """(document, source, trim): the source is cut at 10 along its length (30)."""
    doc, run = session()
    k = doc.addObject("Part::Plane", "K")
    k.Length = k.Width = 60
    if kind == "plane":
        s = doc.addObject("Part::Plane", "S")
        s.Length, s.Width, target = 30, 12, "S"
        k.Placement = Placement(V(10, -24, -30), Rotation(V(0, 1, 0), -90))
    else:
        s, target = doc.addObject("Part::Cylinder" if kind == "cylinder" else "Part::Cone", "S"), "S.Face1"
        s.Height = 30
        if kind == "cylinder":
            s.Radius = 5
        else:
            s.Radius1, s.Radius2 = 10, 5
        k.Placement.Base = V(-30, -30, 10)
    doc.recompute()
    extra = {"mutual": True} if mutual else {}
    result, t = run("CAD.SURFACE.TRIM", target=[target], tool=["K"], **{mode: [[mm(c) for c in p] for p in picks]}, **extra)
    if t is None:
        raise RuntimeError(told(result))
    return doc, s, t


def span(shape, axis):
    b = shape.BoundBox
    return (round(b.XMin, 4), round(b.XMax, 4)) if axis == "x" else (round(b.ZMin, 4), round(b.ZMax, 4))


def keeps(label, kind, picks, lengths, want, axis, prop, **kw):
    doc, s, t = trimmed(kind, picks, **kw)
    check("control: %s as made" % label, span(t.Shape, axis) == want(30), span(t.Shape, axis))
    for length in lengths:
        setattr(s, prop, length)
        doc.recompute()
        check("%s, source 30 -> %g keeps its side" % (label, length), span(t.Shape, axis) == want(length), span(t.Shape, axis))


def low(_length):
    return (0.0, 10.0)


def high(length):
    return (10.0, float(length))


def sides():
    keeps("plane, keep left", "plane", [(9, 6, 0)], (33, 35, 60, 20), low, "x", "Length")
    keeps("plane, keep right", "plane", [(11, 6, 0)], (60, 20), high, "x", "Length")
    keeps("plane, discard left", "plane", [(9, 6, 0)], (60,), high, "x", "Length", mode="discard")
    keeps("cylinder, keep below", "cylinder", [(5, 0, 9)], (60, 20), low, "z", "Height")
    keeps("cone, keep below", "cone", [(8.5, 0, 9)], (60, 20), low, "z", "Height")
    keeps("plane, mutual, keep left", "plane", [(9, 6, 0), (10, 6, 9)], (60,), low, "x", "Length", mutual=True)


def moved_and_old_anchors():
    import json

    doc, s, t = trimmed("plane", [(9, 6, 0)])
    s.Placement.Base = V(-3, 0, 0)
    doc.recompute()
    check("control: a moved source carries the pick", span(t.Shape, "x") == (-3.0, 10.0), span(t.Shape, "x"))
    doc, s, t = trimmed("plane", [(9, 6, 0)])
    t.Anchors = json.dumps({"version": 2, "points": [{"s": "source", "i": 0, "u": 0.3, "v": 0.5}]})
    path, name = os.path.join(tempfile.mkdtemp(), "v2.FCStd"), t.Name
    doc.saveAs(path)
    FoamApp.closeDocument(doc.Name)
    doc = FoamApp.openDocument(path)
    s, t = doc.getObject("S"), doc.getObject(name)
    t.touch()
    doc.recompute()
    check("control: a file with anchors of version 2 opens on its side", span(t.Shape, "x") == (0.0, 10.0), span(t.Shape, "x"))
    s.Length = 60
    doc.recompute()
    check("a file with anchors of version 2 keeps its side too", span(t.Shape, "x") == (0.0, 10.0), span(t.Shape, "x"))


CASES = (sides, moved_and_old_anchors)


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
