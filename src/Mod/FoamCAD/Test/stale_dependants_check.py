# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-2-2: what stands on a feature that failed to rebuild does not pass for up to date.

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


def stale(obj):
    return "Up-to-date" not in obj.State


def fillet_and_cut(doc):
    b, t = box(doc, "B", 50, 30, 10), box(doc, "T", 10, 10, 50, (20, 10, -5))
    f = doc.addObject("Part::Fillet", "Fil")
    f.Base, f.Edges = b, [(1, 4.0, 4.0)]
    c = doc.addObject("Part::Cut", "Cut")
    c.Base, c.Tool = f, t
    doc.recompute()
    return b, f, c


def chain(doc, run, base):
    _, p = run("DIRECT.PULL.PLANAR", base=base.Name, seed=face(base.Shape, Z), distance=mm(6))
    _, q = run("DIRECT.OFFSET.FACE", base=p.Name, seed=face(p.Shape, X), distance=mm(-4))
    return p, q


def two_prongs():
    return Part.makeBox(50, 30, 10).cut(Part.makeBox(50, 10, 5, V(0, 10, 5)))


def dependants_are_marked():
    doc, _ = session()
    b, f, c = fillet_and_cut(doc)
    check("control: all up to date before", not any(map(stale, (b, f, c))))
    b.Length = 3
    doc.recompute()
    check("control: the fillet itself fails", "Invalid" in f.State, f.State)
    check("the cut over the failed fillet is not up to date", stale(c), c.State)
    path = os.path.join(tempfile.mkdtemp(), "stale.FCStd")
    doc.saveAs(path)
    FoamApp.closeDocument(doc.Name)
    doc = FoamApp.openDocument(path)
    b, c = doc.getObject("B"), doc.getObject("Cut")
    check("still marked after save and reopen", stale(c), c.State)
    b.Length = 50
    doc.recompute()
    check("control: all up to date once the cause is gone", not any(map(stale, doc.Objects)))


def old_file_is_noticed():
    from foamcad.cad import name_repair

    name_repair.install()
    doc, _ = session()
    b, f, c = fillet_and_cut(doc)
    b.Length = 3
    doc.recompute()
    c.purgeTouched()  # as a file of an earlier version holds it
    path = os.path.join(tempfile.mkdtemp(), "old.FCStd")
    doc.saveAs(path)
    FoamApp.closeDocument(doc.Name)
    doc = FoamApp.openDocument(path)
    check("a file saved with a stale dependant shows it at opening", stale(doc.getObject("Cut")), doc.getObject("Cut").State)


def direct_edits_follow_a_resized_face():
    doc, run = session()
    b = box(doc, "B", 50, 30, 10)
    p, q = chain(doc, run, b)
    b.Width = 80
    doc.recompute()
    check("width 30 to 80: the chain follows, 46 x 80 x 16", near(q.Shape.Volume, 58880), "V=%.1f %s" % (q.Shape.Volume, q.State))
    doc, run = session()
    b = doc.addObject("Part::Feature", "B")
    drilled = lambda width: Part.makeBox(50, width, 10).cut(Part.makeCylinder(5, 10, V(25, 15, 0)))  # noqa: E731
    b.Shape = drilled(30)
    doc.recompute()
    p, q = chain(doc, run, b)
    b.Shape = drilled(80)
    doc.recompute()
    want = 46 * 80 * 16 - math.pi * 25 * 16
    check("the same with a hole in the pulled face, where its old centre was", near(q.Shape.Volume, want), "V=%.1f want %.1f" % (q.Shape.Volume, want))
    doc, run = session()
    b = doc.addObject("Part::Feature", "B")
    b.Shape = Part.makeBox(50, 30, 10)
    doc.recompute()
    p, q = chain(doc, run, b)
    b.Shape = two_prongs()
    doc.recompute()
    check("control: two faces in the old plane: the pull fails, none is guessed", "Invalid" in p.State, p.State)
    check("two faces in the old plane: the edit above the pull is marked", stale(q), q.State)


def property_panel_brings_it_back():
    from foamcad.cad import history

    doc, run = session()
    b, f, c = fillet_and_cut(doc)
    before = c.Shape.Volume
    run("CAD.FEATURE.EDIT", object="B", property="Length", value=mm(3))
    check("control: after a failed edit the cut is held as blocked", history.state_of(c)["kind"] != "ok" and history.reasons(c), history.state_of(c))
    run("CAD.FEATURE.EDIT", object="B", property="Length", value=mm(50))
    check("putting the value back brings fillet and cut back", not c.Shape.isNull() and near(c.Shape.Volume, before),
          "null=%s %s" % (c.Shape.isNull(), c.State))


CASES = (dependants_are_marked, old_file_is_noticed, direct_edits_follow_a_resized_face, property_panel_brings_it_back)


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
