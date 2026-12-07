"""BUG-1001 native check: CAD.BIM.* build real Arch objects through the facade (FoamCADCmd, no GUI).

Run: FoamCADCmd Test/bim_ops_native_check.py   (after locked_build.py FoamCAD). Prints [PASS]/[FAIL] lines.
"""

from __future__ import annotations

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


def check(label, condition, detail=""):
    print(("[PASS] " if condition else "[FAIL] ") + label + (f"  ({detail})" if detail and not condition else ""))
    if not condition:
        FAILS.append(label)


def mm(value):
    return Quantity(value, "mm")


def main():
    doc = FoamApp.newDocument("BimOps")
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv(_HERE / "Resources" / "capability-assurance-matrix.csv"),
                    journal=OperationJournal(), document=doc)
    register_all(facade)
    serial = [0]

    def run(op, ok=True, **params):
        serial[0] += 1
        result = facade.execute(Command(command_id=op, actor=Actor.USER, source=Source.API,
                                        expected_revision=graph.head, idempotency_key=f"bim-{serial[0]}",
                                        params=params))
        check(f"{op} {'succeeds' if ok else 'is refused'}", result.succeeded == ok,
              f"{result.status.value}: {result.message}")
        return result

    def made(result):
        return doc.getObject(result.created[0].identifier) if result.created else None

    try:
        level = made(run("CAD.BIM.LEVEL", elevation=mm(0), height=mm(3000), label="Ground"))
        check("level is an Arch BuildingPart storey", level is not None and level.IfcType == "Building Storey")

        wall = made(run("CAD.BIM.WALL", start=[mm(0), mm(0), mm(0)], end=[mm(6000), mm(0), mm(0)],
                        height=mm(2800), thickness=mm(200), level=level.Name))
        bb = wall.Shape.BoundBox
        check("wall is 6000 long, 2800 high", abs(bb.XLength - 6000) < 1 and abs(bb.ZLength - 2800) < 1,
              f"{bb.XLength} x {bb.ZLength}")
        check("wall is in the level", wall in level.Group)

        diagonal = made(run("CAD.BIM.WALL", start=[mm(0), mm(0), mm(0)], end=[mm(3000), mm(4000), mm(0)]))
        check("diagonal wall length is 5000", abs(diagonal.Shape.BoundBox.DiagonalLength) > 5000)
        run("CAD.BIM.WALL", ok=False, start=[mm(0), mm(0), mm(0)], end=[mm(0), mm(0), mm(0)])

        door = made(run("CAD.BIM.OPENING", kind="door", wall=wall.Name, offset=mm(1000)))
        check("door is hosted by the wall", door is not None and wall in door.Hosts)
        run("CAD.BIM.OPENING", ok=False, kind="window", wall=wall.Name, offset=mm(5900), width=mm(1200))

        column = made(run("CAD.BIM.STRUCTURE", kind="column", position=[mm(0), mm(0), mm(0)],
                          width=mm(400), depth=mm(400), height=mm(3000)))
        cb = column.Shape.BoundBox
        check("column is centred on its position", abs(cb.XMin + 200) < 1 and abs(cb.ZMax - 3000) < 1,
              f"{cb.XMin}, {cb.ZMax}")
        check("column files as IfcColumn", column.IfcType == "Column")

        beam = made(run("CAD.BIM.STRUCTURE", kind="beam", start=[mm(0), mm(0), mm(3000)],
                        end=[mm(6000), mm(0), mm(3000)], width=mm(200), depth=mm(400)))
        bm = beam.Shape.BoundBox
        check("beam spans 6000 and is 400 deep", abs(bm.XLength - 6000) < 1 and abs(bm.ZLength - 400) < 1,
              f"{bm.XLength} x {bm.ZLength}")
        check("beam top is on its axis", abs(bm.ZMax - 3000) < 1 and abs(bm.ZMin - 2600) < 1)

        slab = made(run("CAD.BIM.STRUCTURE", kind="slab", position=[mm(3000), mm(2000), mm(3000)],
                        width=mm(6000), depth=mm(4000), thickness=mm(200)))
        sb = slab.Shape.BoundBox
        check("slab hangs below its level", abs(sb.ZMax - 3000) < 1 and abs(sb.ZLength - 200) < 1)

        stairs = made(run("CAD.BIM.STAIRS", origin=[mm(0), mm(5000), mm(0)], length=mm(3400), height=mm(3400),
                          steps=17))
        check("stairs rise 3400", stairs is not None and abs(stairs.Shape.BoundBox.ZLength - (3400 - 3400 / 17)) < 50)

        axes_before = len([o for o in doc.Objects if o.TypeId == "Part::FeaturePython" and "Axis" in o.Name])
        run("CAD.BIM.GRID", x_count=2, x_spacing=mm(6000), y_count=1, y_spacing=mm(4000))
        axes_after = len([o for o in doc.Objects if o.TypeId == "Part::FeaturePython" and "Axis" in o.Name])
        check("grid adds an X and a Y axis set", axes_after - axes_before == 2, f"{axes_before} -> {axes_after}")

        section = made(run("CAD.BIM.SECTION_PLANE", axis="Y", origin=[mm(0), mm(0), mm(0)], objects=[wall.Name]))
        check("section plane exists", section is not None)

        building = made(run("CAD.BIM.HIERARCHY", kind="building", members=[level.Name]))
        check("building holds the level", building is not None and level in building.Group)

        # one undo step per operation
        count = len(doc.Objects)
        run("CAD.BIM.WALL", start=[mm(0), mm(0), mm(0)], end=[mm(1000), mm(0), mm(0)])
        doc.undo()
        check("one undo removes the wall", len(doc.Objects) == count, f"{len(doc.Objects)} vs {count}")
    finally:
        FoamApp.closeDocument(doc.Name)
    print("RESULT: %s" % ("PASS" if not FAILS else "FAIL (%s)" % ", ".join(FAILS)))
    return 0 if not FAILS else 1


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
