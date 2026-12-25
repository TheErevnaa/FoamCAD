# SPDX-License-Identifier: LGPL-2.1-or-later
"""FoamCADCmd check: PLAN-038 F-6-13 and F-6-18.

F-6-13: undo and redo of Flexible leave one copy of the sub-assembly's joints, in its joint group.
F-6-18: Fillet, Chamfer, Shell and Round picked on a component edit its part wherever the component stands, and an edit
that changes nothing is still refused.
"""
import os
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import FoamApp  # noqa: E402
import Part  # noqa: E402

from foamcad.direct import handlers as direct  # noqa: E402
from mate_bench import FAILED, RESULTS, Bench, check, mm  # noqa: E402
from mate_bench import Quantity  # noqa: E402


def _watchdog():
    time.sleep(240)
    print("[FAIL] ended by its own watchdog", flush=True)
    os._exit(9)


def block(length, width, height):
    def make(doc, name):
        made = doc.addObject("Part::Box", name)
        made.Length, made.Width, made.Height = length, width, height
        doc.recompute()
        return made
    return make


def face(source, way, at=None):
    for number, item in enumerate(source.Shape.Faces, 1):
        if type(item.Surface).__name__ != "Plane":
            continue
        normal, centre = item.normalAt(0, 0), item.CenterOfMass
        if normal.isEqual(FoamApp.Vector(*way), 1e-6) and (at is None or abs(centre.dot(normal) - at) < 1e-6):
            return number
    raise RuntimeError("no such face")


def edited_component():
    edges = {"edges": [6]}
    cases = (("CAD.FILLET", dict(edges, radius=mm(2))), ("CAD.CHAMFER", dict(edges, distance=mm(2))),
             ("CAD.CHAMFER", dict(edges, mode="distance_angle", distance=mm(2), angle=Quantity(30.0, "deg"))),
             ("CAD.SHELL", {"thickness": mm(1)}), ("DIRECT.PULL.EDGE_ROUND", dict(edges, radius=mm(2))))
    for operation, params in cases:
        for at, base in (((0, 0, 0), "SrcA"), ((7, 0, 0), "A"), ((0, 0, 0), "A")):
            bench = Bench(block(50, 40, 10), block(8, 8, 8), (20, 16, 40))
            direct.register_all(bench.facade)
            doc = bench.doc
            doc.A.Placement.Base = FoamApp.Vector(*at)
            doc.recompute()
            more = {"faces": [face(doc.SrcA, (0, 0, 1))]} if operation == "CAD.SHELL" else {}
            result = bench.execute(operation, base=base, **params, **more)
            doc.recompute()
            volume = round(Part.getShape(doc.A).Volume, 1)
            kind = "" if base == "A" and at == (0, 0, 0) else "control: "
            name = f"{operation} {params.get('mode', '')}".strip()
            check(f"{kind}F-6-18 {name} on {base}, component at {at}", result.succeeded and volume < 19999, f"volume {volume}, {result.message}")
            if not kind and result.succeeded:
                while doc.UndoCount and abs(Part.getShape(doc.A).Volume - 20000) > 1e-6:
                    doc.undo()
                doc.recompute()
                check(f"F-6-18 {name}: undo", abs(Part.getShape(doc.A).Volume - 20000) < 1e-6 and doc.SrcA.Shape.isValid(), Part.getShape(doc.A).Volume)
    for base in ("SrcA", "A"):
        bench = Bench(block(50, 40, 10), block(8, 8, 8), (20, 16, 40))
        result = bench.execute("CAD.SHELL", base=base, thickness=mm(30), faces=[face(bench.doc.SrcA, (0, 0, 1))])
        check(f"control: a shell thicker than the part is refused on {base}", not result.succeeded, result.message[:160])


def joints(doc):
    return [o for o in doc.Objects if hasattr(o, "JointType")]


def stray(doc):
    return [j.Name for j in joints(doc) if not any(o.TypeId == "Assembly::JointGroup" for o in j.InList)]


def rigid_bench():
    bench = Bench(block(50, 50, 10), block(8, 8, 8), (20, 16, 40))
    doc = bench.doc
    top, bottom = face(doc.SrcA, (0, 0, 1)), face(doc.SrcB, (0, 0, -1))
    bench.run("CAD.ASSEMBLY.MATE.CREATE", assembly="Asm", mate_type="Distance", reference1=f"A.Face{top}",
              reference2=f"B.Face{bottom}", distance=mm(2))
    bench.run("CAD.ASSEMBLY.CREATE", name="Top")
    name = bench.run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly="Top", source="Asm", name="Occ").created[0].identifier
    return bench, name


def flexible_again():
    bench, name = rigid_bench()
    doc = bench.doc
    rigid = (len(joints(doc)), len(doc.Objects))
    bench.run("CAD.ASSEMBLY.FLEXIBLE", assembly="Top", target=name, flexible=True)
    flexible = (len(joints(doc)), len(doc.Objects))
    check("control: F-6-13 Flexible makes one copy of the joint", flexible[0] == 2 and not stray(doc), (flexible, stray(doc)))
    for turn in (1, 2, 3):
        doc.undo()
        doc.recompute()
        check(f"control: F-6-13 undo {turn} takes it away", (len(joints(doc)), len(doc.Objects)) == rigid, (len(joints(doc)), stray(doc)))
        doc.redo()
        doc.recompute()
        check(f"F-6-13 redo {turn} brings one copy back", (len(joints(doc)), len(doc.Objects)) == flexible and not stray(doc),
              (len(joints(doc)), stray(doc)))
    bench.run("CAD.ASSEMBLY.JOINT.EDIT", assembly="Asm", joint=joints(doc)[0].Name, distance=mm(15))
    doc.recompute()
    check("F-6-13 every joint follows the sub-assembly's value", {float(j.Distance) for j in joints(doc)} == {15.0}, [float(j.Distance) for j in joints(doc)])
    bench.run("CAD.ASSEMBLY.FLEXIBLE", assembly="Top", target=name, flexible=False)
    check("F-6-13 Rigid again leaves no joint of the copy", len(joints(doc)) == 1, [j.Name for j in joints(doc)])
    # the other way round: undo of Rigid
    bench.run("CAD.ASSEMBLY.FLEXIBLE", assembly="Top", target=name, flexible=True)
    bench.run("CAD.ASSEMBLY.FLEXIBLE", assembly="Top", target=name, flexible=False)
    doc.undo()
    doc.recompute()
    count = len(joints(doc))
    check("F-6-13 undo of Rigid brings one copy back", count == 2 and not stray(doc), (count, stray(doc)))
    with tempfile.TemporaryDirectory() as folder:
        path = str(Path(folder, "flexible.foamcad"))
        doc.saveCopy(path)
        again = FoamApp.openDocument(path, True)
        check("F-6-13 the saved file holds one copy", len(joints(again)) == 2 and not stray(again), (len(joints(again)), stray(again)))
        FoamApp.closeDocument(again.Name)


def left_over_joints():
    """A file of 1.1.6: copies of the joint beside the joint group of the sub-assembly, and in a group nothing holds."""
    bench, name = rigid_bench()
    doc = bench.doc
    bench.run("CAD.ASSEMBLY.FLEXIBLE", assembly="Top", target=name, flexible=True)
    occurrence = doc.getObject(name)
    own = next(j for j in joints(doc) if j.Reference1[0] in occurrence.Group)
    before = len(joints(doc))
    copies = [doc.copyObject(own, False) for _ in range(2)]
    lost = doc.addObject("Assembly::JointGroup", "Lost")
    occurrence.Group = [*occurrence.Group, copies[0]]
    lost.addObject(copies[1])
    other = doc.copyObject(own, False)  # no joint joins these two by these faces
    other.Reference1 = (own.Reference1[0], ["Face1", "Face1"])
    other.Label = "Mine"
    occurrence.Group = [*occurrence.Group, other]
    doc.recompute()
    check("control: three joints in no assembly's joint group", len(joints(doc)) == before + 3, len(joints(doc)))
    solved = bench.execute("CAD.ASSEMBLY.SOLVE", assembly="Top")
    said = " / ".join(solved.warnings)
    check("F-6-13 Solve names the left-over joints", solved.succeeded and "2 left-over copies" in said and "Mine" in said, (solved.message, said))
    check("F-6-13 Solve removes none", len(joints(doc)) == before + 3, len(joints(doc)))
    undos = doc.UndoCount
    result = bench.execute("CAD.ASSEMBLY.FLEXIBLE", assembly="Top", target=name, flexible=False)
    left = [j.Label for j in joints(doc)]
    check("F-6-13 Rigid removes the copies and keeps the other", result.succeeded and len(left) == 2 and "Mine" in left
          and doc.getObject("Lost") is None and "Mine" in " ".join(result.warnings), (result.message, left, result.warnings))
    check("F-6-13 in one undo step", doc.UndoCount == undos + 1, doc.UndoCount - undos)
    doc.undo()
    doc.recompute()
    check("F-6-13 undo brings them back", len(joints(doc)) == before + 3 and doc.getObject("Lost") is not None, len(joints(doc)))
    solved = bench.execute("CAD.ASSEMBLY.SOLVE", assembly="Top")
    check("F-6-13 and Solve names them again", "2 left-over copies" in " / ".join(solved.warnings), solved.warnings)


threading.Thread(target=_watchdog, daemon=True).start()
code = 1
try:
    for part in (edited_component, flexible_again, left_over_joints):
        try:
            part()
        except Exception as exc:  # noqa: BLE001 - the other parts still run
            traceback.print_exc()
            check(f"exception in {part.__name__}: {exc}", False)
    code = 0 if all(RESULTS) else 1
finally:
    print(f"[SUMMARY] {sum(RESULTS)} pass, {len(RESULTS) - sum(RESULTS)} fail")
    for line in FAILED:  # again, below the solver's own output
        print("  failed:", line)
    print("PART_EDIT_DONE", code, flush=True)
    os._exit(code)
