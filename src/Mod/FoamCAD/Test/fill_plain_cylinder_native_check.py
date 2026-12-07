"""Headless native check: Fill Round / Fill Holes on a plain cylinder side refuse cleanly.

Fix round 4 (ribbon audit): Design > Edit > Fill > Fill Round with Cyl.Face1 of a
Part cylinder crashed FoamCAD (0xC0000374) and Fill Holes left an empty `FillHole`
object ("No shells or compsolids found in shape").  Removing the only side face of
a cylinder leaves two disconnected discs; there is nothing to heal and nothing to
fill -- Face1 is neither a round (blend between faces) nor a hole (it bounds no void).

- DIRECT.FILL.ROUND seed=1 and DIRECT.FILL.HOLE faces=[1] on a Part cylinder both refuse;
- every refusal is typed (INVALID_INPUT) and names the face (BUG-346: the Fill Holes / Fill refusals were the
  stack's generic recompute-failure refusal, no error_code, and printed a traceback to the Report view);
- no object is left behind and the document recomputes clean;
- positive controls: Fill Holes still fills a real bore, Fill Round still removes a fillet.
"""

from __future__ import annotations

import sys
from pathlib import Path
from uuid import uuid4

HERE = Path(__file__).resolve().parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad import register_all as register_cad  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.direct import register_all as register_direct  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

passed = failed = 0


def check(label, condition):
    global passed, failed
    passed += int(bool(condition))
    failed += int(not condition)
    print("[%s] %s" % ("PASS" if condition else "FAIL", label), flush=True)


def session(name):
    doc = FoamApp.newDocument(name)
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    register_cad(facade)
    register_direct(facade)
    return doc, graph, facade


def run(facade, graph, command_id, **params):
    return facade.execute(Command(command_id, Actor.USER, Source.GUI, graph.head, uuid4().hex, params))


def names(doc):
    return sorted(o.Name for o in doc.Objects)


def refused(label, doc, graph, facade, command_id, typed=True, **params):
    before = names(doc)
    print("[run] %s %s" % (command_id, params), flush=True)
    r = run(facade, graph, command_id, **params)
    detail = "%s | %s" % (getattr(r, "error_code", None), (r.message or "")[:200])
    check("%s refuses (%s)" % (label, detail), not r.succeeded)
    check("%s names the face / says why" % label, "Face1" in (r.message or "") or "cylinder" in (r.message or "").lower())
    if typed:
        check("%s is typed (error_code set)" % label, bool(getattr(r, "error_code", None)))
    else:  # the generic recompute-failure refusal of the stack (pre-existing) carries no code
        print("[info] %s error_code=%r" % (label, getattr(r, "error_code", None)), flush=True)
    check("%s leaves no object behind: %s -> %s" % (label, before, names(doc)), names(doc) == before)
    doc.recompute()
    check("%s: no object in error state" % label,
          not [o.Name for o in doc.Objects if "Invalid" in o.State or "Error" in o.State])


def main():
    doc, graph, facade = session("FillPlainCyl")
    cyl = doc.addObject("Part::Cylinder", "Cyl")
    cyl.Radius, cyl.Height = 5, 20
    doc.recompute()
    refused("Fill Round on a plain cylinder side", doc, graph, facade,
            "DIRECT.FILL.ROUND", base="Cyl", seed=1, intent="tangent_chain")
    refused("Fill Holes on a plain cylinder side", doc, graph, facade,
            "DIRECT.FILL.HOLE", base="Cyl", faces=[1])
    refused("Fill (face set) on a plain cylinder side", doc, graph, facade,
            "DIRECT.FILL.FACE_SET", base="Cyl", faces=[1])
    FoamApp.closeDocument(doc.Name)

    # positive control: a real bore is still filled
    doc, graph, facade = session("FillBore")
    box = doc.addObject("Part::Feature", "Block")
    block = Part.makeBox(40, 40, 20)
    block = block.cut(Part.makeCylinder(5, 20, FoamApp.Vector(20, 20, 0)))
    box.Shape = block
    doc.recompute()
    bore = [i for i, f in enumerate(box.Shape.Faces, 1) if type(f.Surface).__name__ == "Cylinder"]
    r = run(facade, graph, "DIRECT.FILL.HOLE", base="Block", faces=bore)
    out = [o for o in doc.Objects if o.Name.startswith("FillHole")]
    check("control: Fill Holes fills a real bore (%s)" % (r.message or "ok")[:120],
          r.succeeded and out and abs(out[0].Shape.Volume - 40 * 40 * 20) < 1e-6 and out[0].Shape.isValid())
    FoamApp.closeDocument(doc.Name)

    # positive control: a fillet is removed
    doc, graph, facade = session("FillFillet")
    box = doc.addObject("Part::Feature", "Block")
    b = Part.makeBox(40, 40, 20)
    edge = [e for e in b.Edges if abs(e.Vertexes[0].Point.x - 40) < 1e-6 and abs(e.Vertexes[1].Point.x - 40) < 1e-6
            and abs(e.Vertexes[0].Point.y) < 1e-6 and abs(e.Vertexes[1].Point.y) < 1e-6][0]
    box.Shape = b.makeFillet(4, [edge])
    doc.recompute()
    seed = [i for i, f in enumerate(box.Shape.Faces, 1) if type(f.Surface).__name__ == "Cylinder"][0]
    r = run(facade, graph, "DIRECT.FILL.ROUND", base="Block", seed=seed, intent="tangent_chain")
    out = [o for o in doc.Objects if o.Name.startswith("FillRound")]
    check("control: Fill Round removes a fillet (%s)" % (r.message or "ok")[:120],
          r.succeeded and out and abs(out[0].Shape.Volume - 40 * 40 * 20) < 1e-6)
    FoamApp.closeDocument(doc.Name)

    print("RESULT %d passed, %d failed" % (passed, failed), flush=True)
    if failed:
        raise SystemExit(1)


main()
