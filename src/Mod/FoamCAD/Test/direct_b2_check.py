# SPDX-License-Identifier: LGPL-2.1-or-later
"""Direct-edit depth check: resize rounds, replace face, move features, shell.

Covers IA-A-09 (true Replace Face onto a target face; resize a round on a dumb
solid), IA-A-06 (move/copy a recognised hole or boss), IA-A-08 (shell a body
with rounds where OCCT's thickness fails), and the neighbour warning on the
Pull-with-options path. Each assertion compares against geometry built
directly, not against a number this check produced before.

Run:  foamcadcmd Test/direct_b2_check.py
"""

from __future__ import annotations

import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.cad import register_all as register_cad  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.direct import register_all as register_direct  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Quantity, Source  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

V = FoamApp.Vector
FAILURES: list[str] = []


def expect(label, ok, detail=""):
    print(("  [PASS] " if ok else "  [FAIL] ") + label + (f"  ({detail})" if detail else ""))
    if not ok:
        FAILURES.append(label)


def main():
    doc = FoamApp.newDocument("DirectB2")
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(), capabilities=CapabilityRegistry.from_csv(),
                    journal=OperationJournal(), document=doc)
    register_cad(facade)
    register_direct(facade)
    counter = [0]

    def run(cid, **params):
        counter[0] += 1
        return facade.execute(Command(command_id=cid, actor=Actor.USER, source=Source.GUI,
                                      expected_revision=graph.head,
                                      idempotency_key=f"b2-{counter[0]}", params=params))

    def mm(value):
        return Quantity(value, "mm")

    def body(name, shape):
        obj = doc.addObject("Part::Feature", name)
        obj.Shape = shape
        doc.recompute()
        return obj

    def kind_of(result):
        return [a.payload["kind"] for a in result.artifacts if a.kind == "direct_edit"]

    box = Part.makeBox(40, 30, 20)
    top_edges = [e for e in box.Edges
                 if abs(e.BoundBox.ZMin - 20) < 1e-6 and abs(e.BoundBox.ZMax - 20) < 1e-6]
    rounded = box.makeFillet(4, top_edges)
    round_face = next(i for i, f in enumerate(rounded.Faces, 1)
                      if type(f.Surface).__name__ == "Cylinder")
    top = next(i for i, f in enumerate(rounded.Faces, 1)
               if type(f.Surface).__name__ == "Plane" and f.normalAt(0, 0).z > 0.99)

    print("IA-A-09 resize a round on a dumb solid")
    for radius in (6.0, 2.0):
        obj = body(f"Rounded{int(radius)}", rounded)
        res = run("DIRECT.PULL.EDGE_ROUND", base=obj.Name, seed=round_face, radius=mm(radius))
        shape = doc.Objects[-1].Shape
        want = box.makeFillet(radius, top_edges).Volume
        radii = sorted({round(f.Surface.Radius, 6) for f in shape.Faces if hasattr(f.Surface, "Radius")})
        expect(f"radius 4 -> {radius:g} matches a box filleted at {radius:g}",
               str(res.status).endswith("COMMITTED") and kind_of(res) == ["resize_round"]
               and abs(shape.Volume - want) < 1e-3 and radii == [radius] and shape.isValid(),
               f"{shape.Volume:.3f} vs {want:.3f}, radii {radii}")

    print("IA-A-09 replace a face by a target face")
    blk = body("Block", Part.makeBox(40, 30, 20))
    slab = Part.makeBox(60, 50, 1, V(-10, -10, 24))
    slab.rotate(V(0, 0, 25), V(1, 0, 0), 10)
    tgt = body("Target", slab)
    btop = next(i for i, f in enumerate(blk.Shape.Faces, 1) if f.normalAt(0, 0).z > 0.99)
    ttop = next(i for i, f in enumerate(tgt.Shape.Faces, 1)
                if type(f.Surface).__name__ == "Plane" and f.normalAt(0, 0).z > 0.9)
    res = run("DIRECT.REPLACE_FACE.ANALYTIC", base=blk.Name, faces=[btop], target=tgt.Name,
              target_face=ttop)
    shape = doc.Objects[-1].Shape
    plane = tgt.Shape.Faces[ttop - 1].Surface
    tops = [f for f in shape.Faces if f.normalAt(0, 0).z > 0.9]
    gap = max(plane.projectPoint(v.Point, "LowerDistance") for f in tops for v in f.Vertexes)
    expect("replaced top lies on the target plane", kind_of(res) == ["replace_face"]
           and gap < 1e-7 and shape.isValid(), f"gap {gap:.2e}")
    side = next(i for i, f in enumerate(blk.Shape.Faces, 1) if f.normalAt(0, 0).x > 0.99)
    res = run("DIRECT.REPLACE_FACE.ANALYTIC", base=blk.Name, faces=[btop], target=blk.Name,
              target_face=side)
    expect("an edge-on target is refused", str(res.status).endswith("ROLLED_BACK")
           and "edge-on" in res.message, res.message[:80])

    print("IA-A-06 move / copy recognised features")
    plate = Part.makeBox(60, 40, 10)
    holed_shape = plate.cut(Part.makeCylinder(4, 6, V(15, 20, 4)))
    wall = next(i for i, f in enumerate(holed_shape.Faces, 1)
                if type(f.Surface).__name__ == "Cylinder")
    for copy, want_centres in ((False, [(35.0, 25.0)]), (True, [(15.0, 20.0), (35.0, 25.0)])):
        obj = body("Holed", holed_shape)
        res = run("DIRECT.MOVE.FACE", base=obj.Name, faces=[wall], feature=True,
                  translation=[mm(20), mm(5), mm(0)], copy=copy)
        shape = doc.Objects[-1].Shape
        centres = sorted((round(f.Surface.Center.x, 6), round(f.Surface.Center.y, 6))
                         for f in shape.Faces if type(f.Surface).__name__ == "Cylinder")
        want = holed_shape.Volume - (Part.makeCylinder(4, 6).Volume if copy else 0.0)
        expect(("copy" if copy else "move") + " a blind hole by (20, 5)",
               kind_of(res) == ["move_feature" if copy else "move_features"]  # CR-05: a move keeps relations
               and centres == want_centres
               and abs(shape.Volume - want) < 1e-3, f"centres {centres}")
    bossed = body("Bossed", plate.fuse(Part.makeCylinder(5, 8, V(15, 20, 10))).removeSplitter())
    boss_wall = next(i for i, f in enumerate(bossed.Shape.Faces, 1)
                     if type(f.Surface).__name__ == "Cylinder")
    res = run("DIRECT.MOVE.FACE", base=bossed.Name, faces=[boss_wall], feature=True,
              translation=[mm(-5), mm(10), mm(0)])
    shape = doc.Objects[-1].Shape
    centre = [f.Surface.Center for f in shape.Faces if type(f.Surface).__name__ == "Cylinder"]
    expect("move a boss by (-5, 10)", kind_of(res) == ["move_features"] and len(centre) == 1
           and abs(centre[0].x - 10) < 1e-6 and abs(centre[0].y - 30) < 1e-6
           and abs(shape.Volume - bossed.Shape.Volume) < 1e-3)
    obj = body("HoledOff", holed_shape)
    res = run("DIRECT.MOVE.FACE", base=obj.Name, faces=[wall], feature=True,
              translation=[mm(100), mm(0), mm(0)])
    expect("a feature moved off the body is refused", str(res.status).endswith("ROLLED_BACK"),
           res.message[:80])
    res = run("DIRECT.MOVE.FACE", base=obj.Name, faces=[1], feature=True,
              translation=[mm(1), mm(0), mm(0)])
    expect("a planar pick is not a feature", str(res.status).endswith("ROLLED_BACK")
           and "hole or boss" in res.message, res.message[:80])

    print("IA-A-08 shell a body with rounds")
    obj = body("RoundedShell", rounded)
    res = run("DIRECT.SHELL", base=obj.Name, faces=[top], thickness=mm(2))
    shape = doc.Objects[-1].Shape
    expect("inward 2 mm shell of a rounded box is one valid solid",
           kind_of(res) == ["shell"] and shape.isValid() and len(shape.Solids) == 1
           and 0 < shape.Volume < rounded.Volume * 0.5, f"{shape.Volume:.3f}")
    plain = body("PlainBox", box)
    ptop = next(i for i, f in enumerate(plain.Shape.Faces, 1) if f.normalAt(0, 0).z > 0.99)
    run("DIRECT.SHELL", base=plain.Name, faces=[ptop], thickness=mm(2))
    expect("a plain box still shells as Part::Thickness",
           doc.Objects[-1].TypeId == "Part::Thickness", doc.Objects[-1].TypeId)

    print("Pull with options warns about shaped neighbours")
    obj = body("RoundedPull", rounded)
    # A plain pull re-applies the rounds (IA-A-01 stage 2, ISSUE-25) and so
    # does not warn; an option sweeps a straight tool and still does.
    for options, warns in (({}, False), ({"symmetric": True}, True)):
        res = run("DIRECT.PULL.PLANAR", base=obj.Name, faces=[top], distance=mm(3), **options)
        expect(f"neighbour warning with options {options}: {warns}",
               any("drafted or rounded" in w for w in res.warnings) == warns,
               str(list(res.warnings))[:120])

    FoamApp.closeDocument(doc.Name)
    print(f"\n{len(FAILURES)} failure(s)")
    return 1 if FAILURES else 0


# foamcadcmd runs a script as a module named after the file, not "__main__"
# (see fc4_direct_edit_check.py for why the second clause is keyed this way).
if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    sys.exit(main())
