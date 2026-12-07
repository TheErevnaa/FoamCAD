"""BUG-1051 native check: CAD.FILLET keep_features restores what a round would cut from a named feature.

Run: FoamCADCmd Test/fillet_keep_native_check.py   (after locked_build.py FoamCAD). Prints [PASS]/[FAIL] lines.
A 40x40x10 plate carries a 6x6x6 boss flush with its y=0 side. One fillet names two edges: the boss's outer vertical
edge and the plate's top edge at x=40. With keep_features on the boss faces the boss stays square and only the plate
edge is rounded (volume = plate edge round only); without it both are rounded.
"""

from __future__ import annotations

import math
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import FoamApp  # noqa: E402

from foamcad.cad import register_all  # noqa: E402
from foamcad.capability import CapabilityRegistry  # noqa: E402
from foamcad.facade import Actor, Command, Facade, Source  # noqa: E402
from foamcad.facade.envelope import Quantity  # noqa: E402
from foamcad.revision import OperationJournal, RevisionGraph  # noqa: E402
from foamcad.semantic import RegionTable  # noqa: E402

FAILS = []
R = 2.0


def check(label, condition, detail=""):
    print(("[PASS] " if condition else "[FAIL] ") + label + (f"  ({detail})" if detail and not condition else ""))
    if not condition:
        FAILS.append(label)


def find_edge(shape, pred):
    for i, e in enumerate(shape.Edges, 1):
        a, b = e.Vertexes[0].Point, e.Vertexes[-1].Point
        if pred(a, b):
            return i
    raise LookupError("edge")


def main():
    doc = FoamApp.newDocument("FilletKeep")
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv(_HERE / "Resources" / "capability-assurance-matrix.csv"),
                    journal=OperationJournal(), document=doc)
    register_all(facade)
    serial = [0]

    def run(op, ok=True, **params):
        serial[0] += 1
        result = facade.execute(Command(command_id=op, actor=Actor.USER, source=Source.API,
                                        expected_revision=graph.head, idempotency_key=f"fk-{serial[0]}",
                                        params=params))
        check(f"{op} {'succeeds' if ok else 'is refused'}", result.succeeded == ok,
              f"{result.status.value}: {result.message}")
        return result

    try:
        plate = doc.addObject("Part::Box", "Plate")
        plate.Length, plate.Width, plate.Height = 40, 40, 10
        boss = doc.addObject("Part::Box", "Boss")
        boss.Length, boss.Width, boss.Height = 6, 6, 6
        boss.Placement.Base = FoamApp.Vector(17, 0, 10)
        fuse = doc.addObject("Part::MultiFuse", "Body")
        fuse.Shapes = [plate, boss]
        doc.recompute()
        base = fuse.Shape
        base_volume = base.Volume
        boss_edge = find_edge(base, lambda a, b: abs(a.x - 17) < 1e-6 and abs(a.y) < 1e-6 and abs(b.x - 17) < 1e-6
                              and abs(b.y) < 1e-6 and abs(a.z - b.z) > 5)
        plate_edge = find_edge(base, lambda a, b: abs(a.x - 40) < 1e-6 and abs(b.x - 40) < 1e-6 and abs(a.z - 10) < 1e-6
                               and abs(b.z - 10) < 1e-6 and abs(a.y - b.y) > 39)
        boss_faces = [i for i, f in enumerate(base.Faces, 1)
                      if f.BoundBox.ZMin > 9.99 and f.BoundBox.XMin > 16.9 and f.BoundBox.XMax < 23.1
                      and f.BoundBox.YMax < 6.1]
        check("fixture found its edges and boss faces", len(boss_faces) >= 4, str(boss_faces))
        plate_cut = (1 - math.pi / 4) * R * R * 40

        free = run("CAD.FILLET", base=fuse.Name, edges=[boss_edge, plate_edge], radius=Quantity(R, "mm"),
                   name="FreeRound")
        free_volume = doc.getObject(free.created[0].identifier).Shape.Volume
        check("without keep_features the boss corner is rounded too",
              free_volume < base_volume - plate_cut - 1e-3, f"{free_volume}")
        kept = run("CAD.FILLET", base=fuse.Name, edges=[boss_edge, plate_edge], radius=Quantity(R, "mm"),
                   keep_features=boss_faces, name="KeptRound")
        kept_shape = doc.getObject(kept.created[0].identifier).Shape
        check("with keep_features the boss keeps its corner", abs(kept_shape.Volume - (base_volume - plate_cut)) < 0.01 * plate_cut,
              f"{kept_shape.Volume} vs {base_volume - plate_cut}")
        check("the kept result is one valid solid", kept_shape.isValid() and len(kept_shape.Solids) == 1)
        run("CAD.FILLET", ok=False, base=fuse.Name, edges=[plate_edge], radius=Quantity(R, "mm"), keep_features=[999])
        count = len(doc.Objects)
        run("CAD.FILLET", base=fuse.Name, edges=[plate_edge], radius=Quantity(R, "mm"), keep_features=boss_faces)
        doc.undo()
        check("fillet with keep_features is one undo step", len(doc.Objects) == count, f"{len(doc.Objects)} vs {count}")
    finally:
        FoamApp.closeDocument(doc.Name)
    print("RESULT: %s" % ("PASS" if not FAILS else "FAIL (%s)" % ", ".join(FAILS)))
    return 0 if not FAILS else 1


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
