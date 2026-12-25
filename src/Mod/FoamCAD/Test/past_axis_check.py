# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-2-13, F-2-15: an offset or a wall that goes past the axis or centre of a face is refused.

Headless facade (FoamCADCmd); the controls are cylinder, cone, ball and box arithmetic.
"""

from __future__ import annotations

import math
import sys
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

V = FoamApp.Vector
passed = failed = 0


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s%s" % ("PASS" if condition else "FAIL", label, " -- %s" % str(detail)[:60 if condition else None]
                              if detail != "" else ""), flush=True)


def tried(body, operation, faces, size, key):
    """(shape or None, message, objects left) of one command on `body`."""
    doc = FoamApp.newDocument("P38L28P")
    doc.UndoMode = 1
    facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
    register_families(facade)
    try:
        base = doc.addObject("Part::Feature", "Base")
        base.Shape = body
        doc.recompute()
        before = {o.Name for o in doc.Objects}
        params = dict(base="Base", faces=faces)
        params[key] = Quantity(float(size), "mm")
        result = facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))
        made = [o for o in doc.Objects if o.Name not in before and hasattr(o, "Shape")]
        shape = made[-1].Shape.copy() if made else None
        kept = {o.Name for o in doc.Objects} == before and abs(base.Shape.Volume - body.Volume) < 1e-6
        return shape, result.message or "", kept
    finally:
        FoamApp.closeDocument(doc.Name)


def refused(label, body, operation, faces, size, key):
    shape, message, kept = tried(body, operation, faces, size, key)
    check("%s is refused" % label, shape is None and kept and bool(message),
          "V %.1f" % shape.Volume if shape else message[:230])


def right(label, body, operation, faces, size, key, volume):
    shape, message, _kept = tried(body, operation, faces, size, key)
    check("%s is right" % label, shape is not None and shape.isValid() and abs(shape.Volume - volume) < 1e-4 * volume,
          "V %.3f (%.3f)" % (shape.Volume, volume) if shape else message[:230])


def curved(shape):
    return [i for i, f in enumerate(shape.Faces, 1) if type(f.Surface).__name__ != "Plane"]


def flat(shape, z):
    return [i for i, f in enumerate(shape.Faces, 1)
            if type(f.Surface).__name__ == "Plane" and abs(f.CenterOfMass.z - z) < 1e-6 and f.BoundBox.ZLength < 1e-6]


def offsets():
    def offset(verdict, label, body, size, *rest):
        verdict("Offset Face, %s by %g" % (label, size), body, "DIRECT.OFFSET.FACE", curved(body), size, "distance", *rest)

    rod = Part.makeCylinder(10, 20)
    for size in (-10, -12, -15, -19, -25):
        offset(refused, "rod r10", rod, size)
    offset(right, "rod r10", rod, -9, math.pi * 20)
    offset(right, "rod r10", rod, 5, math.pi * 225 * 20)
    boss = Part.makeBox(60, 60, 5, V(-30, -30, -5)).fuse(rod)
    for size in (-12, -15):
        offset(refused, "boss r10 on a plate", boss, size)
    hole = Part.makeBox(60, 60, 20, V(-30, -30, 0)).cut(Part.makeCylinder(10, 20))
    for size in (12, 15):
        offset(refused, "hole r10", hole, size)
    offset(right, "hole r10", hole, 4, 60 * 60 * 20 - math.pi * 36 * 20)
    offset(right, "hole r10", hole, -12, 60 * 60 * 20 - math.pi * 22 * 22 * 20)  # wider than its radius: no axis is passed
    cone = Part.makeCone(10, 6, 20)
    for size in (-7, -12, -15):
        offset(refused, "cone r10/r6", cone, size)
    lean = math.sqrt(16 + 400) / 20  # an offset d moves the radius by d * lean
    a, b = 10 - 3 * lean, 6 - 3 * lean
    offset(right, "cone r10/r6", cone, -3, math.pi * 20 / 3 * (a * a + a * b + b * b))
    for size in (-12, -15, -19):
        offset(refused, "ball r10", Part.makeSphere(10), size)
    offset(right, "ball r10", Part.makeSphere(10), -4, 4 / 3 * math.pi * 216)
    for size in (-6, -8):
        offset(refused, "ring r20/r5", Part.makeTorus(20, 5), size)
    offset(right, "ring r20/r5", Part.makeTorus(20, 5), -2, 2 * math.pi ** 2 * 20 * 9)
    box = Part.makeBox(40, 30, 20)
    rounded = box.makeFillet(5, [e for e in box.Edges if abs(e.CenterOfMass.x - 40) < 1e-6 and abs(e.CenterOfMass.z - 20) < 1e-6])
    for size in (-7, -9):
        offset(refused, "round r5", rounded, size)


def pulls():
    def pull(verdict, label, body, face, size, *rest):
        verdict("Pull, %s by %g" % (label, size), body, "DIRECT.PULL.PLANAR", face, size, "distance", *rest)

    box = Part.makeBox(40, 30, 20)
    rounded = box.makeFillet(3, [e for e in box.Edges if abs(e.CenterOfMass.x - 40) < 1e-6 and abs(e.CenterOfMass.z - 20) < 1e-6])
    for size in (-20, -20.1, -25):
        pull(refused, "box beside a round", rounded, flat(rounded, 20), size)
    pull(right, "box beside a round", rounded, flat(rounded, 20), -19.9, 120)
    pull(right, "box beside a round", rounded, flat(rounded, 20), -5, rounded.Volume - 40 * 30 * 5)
    step = Part.makeBox(40, 30, 20).fuse(Part.makeBox(20, 30, 40, V(-20, 0, 0)))
    step = step.removeSplitter()
    shelf = step.makeFillet(3, [e for e in step.Edges if abs(e.CenterOfMass.x - 40) < 1e-6 and abs(e.CenterOfMass.z - 20) < 1e-6])
    for size in (-20, -25):
        pull(refused, "shelf with a round", shelf, flat(shelf, 20), size)
    pull(right, "shelf without a round", step, flat(step, 20), -25, 20 * 30 * 40)
    plate = Part.makeBox(60, 60, 5, V(-30, -30, -5)).fuse(Part.makeCylinder(10, 20))
    pull(right, "boss through its plate", plate, flat(plate, 20), -30, 60 * 60 * 5 - math.pi * 100 * 5)


def edits():
    """A wall made thicker later is judged as a new one."""
    doc = FoamApp.newDocument("P38L28P")
    facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(), capabilities=CapabilityRegistry.from_csv())
    register_families(facade)
    rod = Part.makeCylinder(10, 30)
    for faces in (flat(rod, 30) + flat(rod, 0), []):
        base = doc.addObject("Part::Feature", "Base")
        base.Shape = rod
        doc.recompute()
        before = {o.Name for o in doc.Objects}
        facade.execute(Command("CAD.SHELL", Actor.USER, Source.API, facade.head, uuid4().hex,
                               dict(base=base.Name, faces=faces, thickness=Quantity(2.0, "mm"))))
        shell = [o for o in doc.Objects if o.Name not in before and o.InList == []][-1]
        name, held = shell.Name, shell.Shape.Volume
        key = "Value" if shell.TypeId == "Part::Thickness" else "ShellThickness"
        for size, good in ((4.0, True), (12.0, False)):
            result = facade.execute(Command("CAD.FEATURE.SET", Actor.USER, Source.API, facade.head, uuid4().hex, dict(
                object=name, property=key, value=Quantity(-size if key == "Value" else size, "mm"))))
            volume = doc.getObject(name).Shape.Volume
            check("%s of a shell set to %g is %s" % (key, size, "right" if good else "refused"),
                  volume != held if good else abs(volume - held) < 1e-6 and bool(result.message),
                  "V %.1f %s" % (volume, (result.message or "")[:200]))
            held = volume
    FoamApp.closeDocument(doc.Name)


def shells():
    def shell(verdict, label, body, faces, size, *rest):
        for operation in ("CAD.SHELL", "DIRECT.SHELL"):
            verdict("%s, %s, %g mm" % (operation, label, size), body, operation, faces, size, "thickness", *rest)

    rod = Part.makeCylinder(10, 30)
    top, both = flat(rod, 30), flat(rod, 30) + flat(rod, 0)
    for size in (10, 10.1, 11, 12, 15, 19):
        shell(refused, "rod r10, top open", rod, top, size)
        shell(refused, "rod r10, both ends open", rod, both, size)
    shell(right, "rod r10, top open", rod, top, 9, math.pi * (3000 - 21))
    shell(right, "rod r10, both ends open", rod, both, 9, math.pi * 99 * 30)
    for size in (11, 12):
        refused("CAD.SHELL, rod r10 closed, %g mm" % size, rod, "CAD.SHELL", [], size, "thickness")
    cone = Part.makeCone(10, 6, 20)
    for name, z in (("wide", 0), ("narrow", 20)):
        for size in (11, 15):
            shell(refused, "cone r10/r6, %s end open" % name, cone, flat(cone, z), size)
    box = Part.makeBox(40, 40, 20)
    rounded = box.makeFillet(3, [e for e in box.Edges if abs(e.CenterOfMass.z - 10) < 1e-6])
    shell(right, "box with 3 mm rounds, top open", rounded, flat(rounded, 20), 2, rounded.Volume - (36 * 36 - (4 - math.pi)) * 18)
    pipe = Part.makeBox(60, 60, 20, V(-30, -30, 0)).cut(Part.makeCylinder(3, 20))
    shell(right, "block with a hole r3, top open", pipe, flat(pipe, 20), 5,
          pipe.Volume - (50 * 50 - math.pi * 64) * 15)


def main():
    for part in (offsets, pulls, shells, edits):
        try:
            part()
        except Exception:  # noqa: BLE001
            check("%s ran without an exception" % part.__name__, False, traceback.format_exc()[-500:])
    print("%s: %d pass, %d fail" % (__name__, passed, failed), flush=True)
    return 1 if failed else 0


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
