# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-2-16: a Sweep Pull starts at the picked face wherever its path was drawn.

Headless facade (FoamCADCmd); every expected volume is area times path length, Pappus for bends.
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
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

V, Placement, Rotation = FoamApp.Vector, FoamApp.Placement, FoamApp.Rotation
passed = failed = 0


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, " -- %s" % str(detail)[:60 if condition else None]
                              if detail != "" else ""), flush=True)


def poly(*points):
    return Part.makePolygon([V(*p) for p in points])


def quarter(z, x=5):
    """A quarter circle, radius 20, that starts upwards at (x, 5, z)."""
    c = math.sqrt(0.5) * 20
    return Part.Arc(V(x, 5, z), V(x + 20 - c, 5, z + c), V(x + 20, 5, z + 20)).toShape()


def face_at(shape, point):
    vertex = Part.Vertex(V(*point))
    return min(range(1, len(shape.Faces) + 1), key=lambda i: shape.Faces[i - 1].distToShape(vertex)[0])


class Case:
    def __init__(self, body, path, at, **params):
        self.doc = doc = FoamApp.newDocument("P38L28S")
        doc.UndoMode = 1
        self.facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                             capabilities=CapabilityRegistry.from_csv())
        register_families(self.facade)
        self.base = doc.addObject("Part::Feature", "Base")
        self.base.Shape = body
        self.path = doc.addObject("Part::Feature", "Path")
        self.path.Shape = path
        doc.recompute()
        self.params = dict(base="Base", faces=[face_at(body, at)], path="Path", **params)

    def command(self):
        return Command("DIRECT.PULL.SWEEP", Actor.USER, Source.API, self.facade.head, uuid4().hex, self.params)

    def run(self):
        before = {o.Name for o in self.doc.Objects}
        self.result = self.facade.execute(self.command())
        made = [o for o in self.doc.Objects if o.Name not in before and hasattr(o, "Shape")]
        self.made = made[-1] if made else None
        return self.made

    def close(self):
        FoamApp.closeDocument(self.doc.Name)


BOX = Part.makeBox(10, 10, 10)
BIG = Part.makeBox(60, 60, 60)
UP = (5, 5, 10)


def sweep(label, body, path, volume, box=None, at=UP, **params):
    case = Case(body, path, at, **params)
    try:
        made = case.run()
        if made is None:
            check(label, False, case.result.message[:200])
            return
        shape = made.Shape
        bb = shape.BoundBox
        have = (bb.XMin, bb.XMax, bb.ZMin, bb.ZMax)
        good = abs(shape.Volume - volume) < 1e-4 * volume and shape.isValid()
        if box:
            good = good and all(abs(a - b) < 1e-3 for a, b in zip(have, box))
        check(label, good, "V %.3f (%.3f) x %.2f..%.2f z %.2f..%.2f" % ((shape.Volume, volume) + have))
    finally:
        case.close()


def refused(label, body, path, at=UP, **params):
    case = Case(body, path, at, **params)
    try:
        made = case.run()
        check(label, made is None and len(case.doc.Objects) == 2, case.result.message[:200])
    finally:
        case.close()


def places():
    for z in (10, 20, 0, -20, 60):
        sweep("straight path at z = %d" % z, BOX, poly((5, 5, z), (5, 5, z + 15)), 2500, (0, 10, 0, 25))
    sweep("straight path beside the face", BOX, poly((30, 5, -7), (30, 5, 8)), 2500, (0, 10, 0, 25))
    sweep("drawn towards the face, its end on it", BOX, poly((5, 5, 25), UP), 2500, (0, 10, 0, 25))
    refused("drawn downwards away from the face: nothing to add", BOX, poly((5, 5, 40), (5, 5, 35)))
    sweep("cut, path drawn above and downwards", BIG, poly((5, 5, 95), (5, 5, 85)), 60 * 60 * 50, (0, 60, 0, 50), at=(30, 30, 60),
          cut=True)
    refused("cut along a path upwards", BOX, poly((5, 5, 0), (5, 5, 15)), cut=True)
    sweep("oblique path from below", BOX, poly((-5, 5, -40), (5, 5, -25)), 2500, (0, 20, 0, 25))


def bends():
    bend = 100 * math.pi / 2 * 20
    for z in (10, 30, -20):
        sweep("quarter circle at z = %d" % z, BOX, quarter(z), 1000 + bend, (0, 25, 0, 35))
    sweep("quarter circle that starts beside the middle in the plane of the face", BOX, quarter(10, 1),
          1000 + 100 * math.pi / 2 * 16, (0, 21, 0, 31))
    for z in (0, -40):
        path = Part.Wire([Part.makeLine(V(5, 5, z), V(5, 5, z + 10)), quarter(z + 10)])
        sweep("line and quarter circle at z = %d" % z, BOX, path, 2000 + bend, (0, 25, 0, 45))
    for z in (10, 0):
        sweep("path with a slight corner at z = %d" % z, BOX, poly((5, 5, z), (5, 5, z + 20), (30, 5, z + 45)), 5500,
              (0, 35, 0, 55))
        sweep("path with a square corner at z = %d" % z, BOX, poly((5, 5, z), (5, 5, z + 20), (30, 5, z + 20)), 5500,
              (0, 30, 0, 35))
    sweep("a square corner, drawn from its far end", BOX, poly((30, 5, 30), (5, 5, 30), UP), 5500, (0, 30, 0, 35))
    ring = 100 * 2 * math.pi * 20
    for name, z in (("through the face", 10), ("away from it", 80)):
        case = Case(BOX, Part.Wire([Part.makeCircle(20, V(25, 5, z), V(0, 1, 0))]), UP)
        made = case.run()
        shape = made.Shape if made else None
        check("closed path %s: a ring that passes through the face" % name,
              shape is not None and shape.isValid() and ring < shape.Volume < 1000 + ring
              and shape.isInside(V(5, 5, 11), 1e-6, True) and shape.BoundBox.ZMax < 60,
              "V %.2f z %.2f..%.2f valid %s" % (
                  shape.Volume, shape.BoundBox.ZMin, shape.BoundBox.ZMax, shape.isValid()) if shape else case.result.message[:200])
        case.close()


def faces():
    slanted = Part.Face(poly((0, 0, 0), (10, 0, 0), (10, 0, 10), (0, 0, 14), (0, 0, 0))).extrude(V(0, 10, 0))
    for z in (12, -30):
        sweep("slanted face, path at z = %d" % z, slanted, poly((5, 5, z), (5, 5, z + 15)), 2700, (0, 10, 0, 29), at=(5, 5, 12))
    rod = Part.makeCylinder(10, 40, V(0, 0, 0), V(0, 1, 0)).cut(Part.makeBox(40, 60, 40, V(-20, -10, -40)))
    for z in (10, 40, -30):
        case = Case(rod, poly((0, 20, z), (0, 20, z + 5)), (0, 20, 10))
        box = rod.Faces[case.params["faces"][0] - 1].BoundBox  # the seam may split the round face; the picked piece is swept
        made = case.run()
        volume = made.Shape.Volume if made else 0.0
        check("curved face, path at z = %d: the half rod grows by its shadow" % z, made is not None
              and abs(volume - (rod.Volume + box.XLength * box.YLength * 5)) < 1.0, "%.3f %s" % (volume, case.result.message[:160]))
        case.close()


def component():
    """The body in a turned and moved App::Part: the path counts where the model shows it."""
    moved = FoamApp.Placement(V(100, 40, 7), FoamApp.Rotation(V(0, 1, 0), 90))
    for inside in (False, True):
        for z in (30, -30):
            line = poly((0, 0, z), (0, 0, z + 15))
            line.Placement = FoamApp.Placement() if inside else moved
            case = Case(BOX, line, UP)
            part = case.doc.addObject("App::Part", "Part")
            part.Placement = moved
            part.addObject(case.base)
            if inside:
                part.addObject(case.path)
            case.doc.recompute()
            made = case.run()
            label = "body in a moved component, path %s it at z = %d" % ("in" if inside else "outside", z)
            if made is None:
                check(label, False, case.result.message[:200])
            else:
                bb = made.Shape.BoundBox
                where = (made.getGlobalPlacement().multiply(made.Placement.inverse())).multVec(V(0, 0, 0))
                check(label, abs(made.Shape.Volume - 2500) < 0.1 and abs(bb.ZMax - 25) < 1e-6
                      and (where - moved.Base).Length < 1e-6, "V %.2f z ..%.3f at %s" % (made.Shape.Volume, bb.ZMax, where))
            case.close()


def preview():
    case = Case(BOX, poly((5, 5, 40), (5, 5, 55)), UP)
    from foamcad.facade.preview import preview_metrics

    shown = preview_metrics(case.facade, case.command())
    made = case.run()
    check("the preview shows what is committed", made is not None and abs(made.Shape.Volume - 2500) < 0.1
          and abs(shown.artifacts[0].payload["objects"][0]["volume"] - 2500) < 0.1, str(shown)[:300])
    case.close()


def life():
    case = Case(BOX, poly((5, 5, 0), (5, 5, 15)), UP)
    made = case.run()
    doc = case.doc
    path = os.path.join(tempfile.mkdtemp(prefix="l28_"), "s.FCStd")
    if made is None:
        check("undo, redo, save, reopen", False, case.result.message[:200])
        return
    name = made.Name
    doc.undo()
    check("undo takes the sweep away", doc.getObject(name) is None)
    doc.redo()
    doc.getObject("Path").Shape = poly((5, 5, 0), (5, 5, 25))
    doc.recompute()
    check("redo, then a longer path: 25 mm are added", abs(doc.getObject(name).Shape.Volume - 3500) < 0.1,
          "%.2f" % doc.getObject(name).Shape.Volume)
    made = doc.getObject(name)
    made.FromFace = False  # an edit saved before FromFace existed keeps its body
    doc.recompute()
    old = made.Shape.Volume
    made.removeProperty("FromFace")
    made.touch()
    doc.recompute()
    check("an edit of an older version keeps its body", abs(made.Shape.Volume - old) < 1e-6, "%.2f" % old)
    doc.saveAs(path)
    case.close()
    doc = FoamApp.openDocument(path)
    doc.getObject(name).touch()
    doc.recompute()
    check("and keeps it after save and reopen", abs(doc.getObject(name).Shape.Volume - old) < 1e-6)
    FoamApp.closeDocument(doc.Name)


def main():
    for part in (places, bends, faces, component, preview, life):
        try:
            part()
        except Exception:
            traceback.print_exc()
            check(part.__name__ + " ran to its end", False)
    print("%s: %d pass, %d fail" % (__name__, passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
