# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-038 F-2-8, F-2-3: Imprint and Split Face add edges only: same solids, same volume, or a refusal.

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


def quad(*points):
    return Part.Face(Part.makePolygon([V(*p) for p in points + points[:1]]))


def block(size, at):
    return Part.makeBox(*size, V(*at))


PLATE = Part.makeBox(60, 40, 10)
DRILLED = PLATE.cut(Part.makeCylinder(4, 10, V(10, 10, 0)))
PAIR = Part.makeCompound([PLATE, block((10, 10, 10), (100, 0, 0))])
ACROSS = quad((30, -5, -5), (30, 45, -5), (30, 45, 15), (30, -5, 15))
BOSS = block((20, 20, 20), (20, 10, 5))
#: label, base, cutter, faces of the result (counted by hand)
MARKED = (
    ("block 5 mm deep in the top", PLATE, BOSS, 7),
    ("pin through top and bottom", PLATE, block((8, 6, 30), (10, 9, -8)), 8),
    ("block standing on the top", PLATE, block((10, 10, 10), (20, 10, 10)), 7),
    ("block over one end", PLATE, block((100, 100, 100), (30, -20, -20)), 10),
    ("cylinder through top and bottom", PLATE, Part.makeCylinder(5, 20, V(30, 20, -5)), 8),
    ("sheet across", PLATE, ACROSS, 10),
    ("plate with a hole, block beside it", DRILLED, BOSS, 8),
    ("two bodies in one object, one is met", PAIR, BOSS, 13),
)
MISSED = (
    ("block far away", PLATE, block((5, 5, 5), (200, 0, 0))),
    ("sheet far away", PLATE, quad((200, 0, 0), (200, 9, 0), (200, 9, 9))),
    ("block wholly inside", PLATE, block((5, 5, 5), (20, 20, 2))),
)
OPS = ("DIRECT.IMPRINT", "DIRECT.SPLIT.FACE")


def tried(op, base, tool, **params):
    doc, run = session()
    for name, shape in (("B", base), ("T", tool)):
        doc.addObject("Part::Feature", name).Shape = shape
    doc.recompute()
    return run(op, base="B", tool="T", **params)


def edges_only():
    for op in OPS:
        _, made = tried(op, PLATE, ACROSS, tool_face="Face1")
        check("control: %s with a picked face: one solid, 10 faces, 24000" % op, made is not None and len(made.Shape.Solids) == 1
              and len(made.Shape.Faces) == 10 and near(made.Shape.Volume, 24000, 1e-9))
        for label, base, tool, faces in MARKED:
            result, made = tried(op, base, tool)
            s = made.Shape if made else None
            check("%s, %s: same solids and volume, %d faces" % (op, label, faces), s is not None and s.isValid()
                  and len(s.Solids) == len(base.Solids) and near(s.Volume, base.Volume, 1e-9) and len(s.Faces) == faces,
                  told(result)[:120] if s is None else "solids %d -> %d, volume %.1f -> %.1f, faces %d" % (
                      len(base.Solids), len(s.Solids), base.Volume, s.Volume, len(s.Faces)))


def a_miss_is_said():
    for op in OPS:
        for label, base, tool in MISSED:
            result, made = tried(op, base, tool)
            check("%s, %s: refused, says that they do not meet" % (op, label), made is None and "does not pass through" in told(result),
                  told(result)[:120] if made is None else "solids %d, volume %.1f" % (len(made.Shape.Solids), made.Shape.Volume))


def names_follow():
    """BUG-5123, BUG-5124: the original is replaced, and its names go to the pieces of their own faces."""
    for op in OPS:
        for turned in (False, True):
            doc = FoamApp.newDocument("P38Names")
            facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                            capabilities=CapabilityRegistry.from_csv())
            register_families(facade)

            def run(operation, **params):
                return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))

            box = doc.addObject("Part::Box", "Block")
            box.Length, box.Width, box.Height = 100, 60, 40
            if turned:
                box.Placement = Placement(V(7, 3, 0), Rotation(Z, 30))
            plane = doc.addObject("Part::Plane", "Cutter")
            plane.Length = plane.Width = 600
            plane.Placement.Base = V(-250, -250, 20)
            doc.recompute()
            run("SEM.SURFACE.CREATE", name="Inlet", role="inlet", members=["Block.Face1"])
            run("SEM.SURFACE.CREATE", name="Top", role="wall", members=["Block.Face6"])
            result = run(op, base="Block", tool="Cutter", name="Marked")
            got = {r.display_name: (r.review_state.value,
                                    sorted(round(doc.getObject(m.object_name).Shape.getElement(m.subelement).Area)
                                           for m in facade._regions.membership(k, facade.head).members),
                                    {m.object_name for m in facade._regions.membership(k, facade.head).members})
                   for k, r in facade._regions.regions.items()}
            check("%s%s: the inlet is on both halves and waits for review, the top stays, the original is replaced"
                  % (op, ", turned body" if turned else ""),
                  got == {"Inlet": ("pending_review", [1200, 1200], {"Marked"}),
                          "Top": ("unreviewed", [6000], {"Marked"})} and not box.Visibility,
                  "%s %s original shown %s" % (told(result)[:120], got, box.Visibility))


CASES = (edges_only, a_miss_is_said, names_follow)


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
