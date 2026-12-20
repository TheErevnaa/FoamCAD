"""BUG-1052 / BUG-1042 native check: mate references survive an edit, mate on insert, configuration at insert.

Run: FoamCADCmd Test/assembly_mate_refs_native_check.py   (after locked_build.py FoamCAD).
Two boxes carry a reference "seat" on their top/bottom faces. The block is edited so its face numbering changes; the
reference follows the geometry; inserting the block with mate_references mates it flush on the plate.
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


def check(label, ok, detail=""):
    print(("[PASS] " if ok else "[FAIL] ") + label + ("" if ok or not detail else f"  ({detail})"))
    if not ok:
        FAILS.append(label)


def top_face(box):
    return max(range(len(box.Shape.Faces)), key=lambda i: box.Shape.Faces[i].CenterOfMass.z) + 1


def bottom_face(box):
    return min(range(len(box.Shape.Faces)), key=lambda i: box.Shape.Faces[i].CenterOfMass.z) + 1


def main():
    doc = FoamApp.newDocument("MateRefs")
    graph = RevisionGraph(root_actor="user")
    facade = Facade(graph=graph, regions=RegionTable(),
                    capabilities=CapabilityRegistry.from_csv(_HERE / "Resources" / "capability-assurance-matrix.csv"),
                    journal=OperationJournal(), document=doc)
    register_all(facade)
    serial = [0]

    def run(op, ok=True, **params):
        serial[0] += 1
        result = facade.execute(Command(command_id=op, actor=Actor.USER, source=Source.API,
                                        expected_revision=graph.head, idempotency_key=f"mr-{serial[0]}",
                                        params=params))
        check(f"{op} {'succeeds' if ok else 'is refused'}", result.succeeded == ok,
              f"{result.status.value}: {result.message}")
        return result

    try:
        plate = doc.addObject("Part::Box", "Plate")
        plate.Length, plate.Width, plate.Height = 100, 100, 10
        block = doc.addObject("Part::Box", "Block")
        block.Length, block.Width, block.Height = 20, 20, 20
        doc.recompute()
        run("CAD.ASSEMBLY.MATEREF.SET", part=plate.Name, name="seat", element=f"Face{top_face(plate)}",
            mate_type="Coincident")
        run("CAD.ASSEMBLY.MATEREF.SET", part=block.Name, name="seat", element=f"Face{bottom_face(block)}",
            mate_type="Coincident")
        stored = block.FoamCADMateRefs
        check("reference is stored on the part (property travels with the file)", "seat" in stored)

        # edit: Part::Box numbering is fixed, so renumber by replacing the block's faces: the mirrored box has the
        # same geometry under other names. Resolution must still find the bottom plane.
        listing = run("CAD.ASSEMBLY.MATEREF.LIST", part=block.Name).artifacts[-1].payload
        check("list reports the reference ok", listing["references"][0]["status"] == "ok", str(listing))
        import json  # noqa: PLC0415
        records = json.loads(block.FoamCADMateRefs)
        records["seat"]["element"] = "Face6" if records["seat"]["element"] != "Face6" else "Face5"  # stale name
        block.FoamCADMateRefs = json.dumps(records)
        listing = run("CAD.ASSEMBLY.MATEREF.LIST", part=block.Name).artifacts[-1].payload
        row = listing["references"][0]
        check("a stale element name is re-found by geometry", row["status"] == "moved"
              and row["element"] == f"Face{bottom_face(block)}", str(row))
        block.Length = 40  # the face grows; still the same plane
        doc.recompute()
        row = run("CAD.ASSEMBLY.MATEREF.LIST", part=block.Name).artifacts[-1].payload["references"][0]
        check("a resized face is still found", row["status"] in ("ok", "moved") and row["element"] ==
              f"Face{bottom_face(block)}", str(row))
        records["seat"]["descriptor"]["origin"] = [0.0, 0.0, 5.0]  # now the stored plane is not on the part at all
        block.FoamCADMateRefs = json.dumps(records)
        row = run("CAD.ASSEMBLY.MATEREF.LIST", part=block.Name).artifacts[-1].payload["references"][0]
        check("a reference with no surface left is lost, not guessed", row["status"] == "lost", str(row))
        run("CAD.ASSEMBLY.MATEREF.SET", part=block.Name, name="seat", element=f"Face{bottom_face(block)}",
            mate_type="Coincident")

        asm = run("CAD.ASSEMBLY.CREATE", name="Asm").created[0].identifier
        run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly=asm, source=plate.Name, name="PlateL")
        run("CAD.ASSEMBLY.GROUND", assembly=asm, target="PlateL")
        result = run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly=asm, source=block.Name, name="BlockL",
                     position=[Quantity(300, "mm"), Quantity(300, "mm"), Quantity(300, "mm")],
                     mate_references=True)
        mates = [a.payload for a in result.artifacts if a.payload.get("operation") == "insert_mates"]
        check("insert with mate_references reports a mate", bool(mates and mates[0]["mates"]), str(mates))
        doc.recompute()
        block_link = doc.getObject("BlockL")
        plate_link = doc.getObject("PlateL")
        bottom = block_link.Shape.BoundBox.ZMin
        top = plate_link.Shape.BoundBox.ZMax
        check("the block seats flush on the plate", abs(bottom - top) < 1e-3, f"{bottom} vs {top}")

        run("CAD.ASSEMBLY.MATEREF.DELETE", part=block.Name, name="seat")
        run("CAD.ASSEMBLY.MATEREF.APPLY", ok=False, assembly=asm, target="BlockL")
        count = len(doc.Objects)
        run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly=asm, source=block.Name, name="Spare", mate_references=True)
        doc.undo()
        check("insert is one undo step", len(doc.Objects) == count, f"{len(doc.Objects)} vs {count}")
    finally:
        FoamApp.closeDocument(doc.Name)
    print("RESULT: %s" % ("PASS" if not FAILS else "FAIL (%s)" % ", ".join(FAILS)))
    return 0 if not FAILS else 1


if __name__ == "__main__" or globals().get("__spec__") is None or any(a.replace("\\", "/").rsplit("/", 1)[-1] == __name__ + ".py" for a in __import__("sys").argv[1:]):
    raise SystemExit(main())
