# SPDX-License-Identifier: LGPL-2.1-or-later
"""PLAN-024 lane 3-B, BUG-3152: the CAD.CONTEXT.REFERENCE refusal for an ambiguous pick lists only the shapes.

Fault (P24-W4F-002): with no object= on a component (App::Part) holding two shapes, the refusal read
"LT holds 3 shapes; pass object= (one of: PartT, ShapePartT0, ShapePartT1)": the App::Part, which only groups
its children, was counted and offered as a choice. A one-shape component then also counted two shapes.

Checks, through the facade on a fresh document:
  - the two-shape refusal says 2 shapes and lists exactly ShapePartT0 and ShapePartT1, not PartT;
  - a one-shape component needs no object= (the datum is read from its one shape);
  - object= still picks the shape (top faces at z=10 and z=30).

Run (FoamCADCmd does not fire __main__ by itself): python Distribution/run_checks.py --filter bug3152
"""

from __future__ import annotations

import sys
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
for extra in (HERE, Path(__file__).resolve().parent):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.agent.discovery import register_families  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.revision import RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0


def check(label, condition, detail=""):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    line = "[%s] %s%s" % ("PASS" if condition else "FAIL", label, (" -- %s" % detail) if detail else "")
    print(line.encode("ascii", "backslashreplace").decode("ascii"), flush=True)
    return bool(condition)


doc = FoamApp.newDocument("Bug3152" + uuid4().hex[:6])
doc.UndoMode = 1
facade = Facade(document=doc, graph=RevisionGraph(), regions=RegionTable(),
                capabilities=CapabilityRegistry.from_csv())
register_families(facade)


def run(operation, **params):
    return facade.execute(Command(operation, Actor.USER, Source.API, facade.head, uuid4().hex, params))


def must(operation, **params):
    result = run(operation, **params)
    if not result.succeeded:
        raise RuntimeError("%s: %s" % (operation, result.message))
    return result


try:
    for name, heights_z in (("PartA", (0,)), ("PartT", (0, 20)), ("PartH", (0,))):
        part = doc.addObject("App::Part", name)
        for k, z in enumerate(heights_z):
            feature = doc.addObject("Part::Feature", "Shape%s%d" % (name, k))
            shape = Part.makeBox(10, 10, 10)
            shape.translate(FoamApp.Vector(0, 0, z))
            feature.Shape = shape
            part.addObject(feature)
    doc.recompute()
    must("CAD.ASSEMBLY.CREATE", name="Asm")
    must("CAD.ASSEMBLY.INSERT", assembly="Asm", source="PartA", name="LA")
    must("CAD.ASSEMBLY.INSERT", assembly="Asm", source="PartT", name="LT")
    must("CAD.ASSEMBLY.INSERT", assembly="Asm", source="PartH", name="LH")

    bare = run("CAD.CONTEXT.REFERENCE", assembly="Asm", host="LA", sibling="LT", kind="face_plane",
               subelement="Face6", name="Bare")
    message = bare.message or ""
    listed = message.partition("one of:")[2].strip(" )")
    names = [n.strip() for n in listed.split(",") if n.strip()]
    check("a two-shape component without object= is refused", not bare.succeeded, message[:200])
    check("the refusal counts the two shapes, not the component", "holds 2 shapes" in message, message[:200])
    check("the refusal lists exactly ShapePartT0 and ShapePartT1 (not PartT)",
          sorted(names) == ["ShapePartT0", "ShapePartT1"], names)

    one = run("CAD.CONTEXT.REFERENCE", assembly="Asm", host="LH", sibling="LA", kind="face_plane",
              subelement="Face6", name="FromA")
    check("a one-shape component needs no object=", one.succeeded, (one.message or "")[:200])

    heights = {}
    for k in (0, 1):
        r = run("CAD.CONTEXT.REFERENCE", assembly="Asm", host="LA", sibling="LT", kind="face_plane",
                subelement="Face6", object="ShapePartT%d" % k, name="Top%d" % k)
        made = next((a.payload for a in r.artifacts if a.kind == "context_reference"), {})
        datum = doc.getObject(made.get("object", "Top%d" % k))
        heights[k] = None if datum is None else round(datum.Placement.Base.z, 6)
    check("object= picks the shape the datum is read from (z=10 and z=30)", heights == {0: 10.0, 1: 30.0},
          heights)
except Exception as exc:  # noqa: BLE001 - a crash is a failure, reported as one
    import traceback
    traceback.print_exc()
    check("fixture completes", False, repr(exc)[:300])
finally:
    FoamApp.closeDocument(doc.Name)

print("RESULT: %d passed, %d failed" % (passed, failed), flush=True)
if failed:
    raise SystemExit(1)
