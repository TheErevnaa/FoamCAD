# SPDX-License-Identifier: LGPL-2.1-or-later
"""FoamCADCmd check: PLAN-038 F-6-32, F-6-33 and F-6-34.

F-6-34: a Distance mate made without a value holds the gap the faces have, on the side they stand; nothing moves.
F-6-33: Flip turns the part over and keeps its place along the directions the mate leaves free.
F-6-32: Flip also turns a part another mate holds, about the one direction that mate leaves it; otherwise it is refused.
"""
import os
import sys
import threading
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import FoamApp  # noqa: E402

from mate_bench import BOTTOM, FAILED, RESULTS, TOP, Bench, box, check, joints, mm, moved, refused, rod  # noqa: E402

V = FoamApp.Vector


def _watchdog():
    time.sleep(600)
    print("[SUMMARY] stopped by the watchdog", flush=True)
    os._exit(3)


def put(bench, *at, yaw=0.0):
    bench.doc.B.Placement = FoamApp.Placement(V(*at), FoamApp.Rotation(V(0, 0, 1), yaw))
    bench.doc.recompute()


def face(bench, ref):
    """(centre, outward normal) of a face reference."""
    kind = bench.kinds([ref])[0]
    shape = bench.doc.getObject(ref.split(".")[0]).getSubObject(ref.split(".")[1])
    return tuple(shape.CenterOfMass), tuple(round(v, 6) for v in kind["dir"])


def near(a, b, tol=1e-4):
    return all(abs(x - y) < tol for x, y in zip(a, b))


def untouched_distance():
    for label, refs, at in (("above", (TOP, BOTTOM), (3, 4, 30)), ("inside", (TOP, BOTTOM), (3, 4, 6)),
                            ("below", (TOP, BOTTOM), (3, 4, -45)), ("beside, behind the face", ("A.Face2", "B.Face1"), (-8, 3, 40)),
                            ("beside, in front", ("A.Face2", "B.Face1"), (33, 3, 0)), ("same way, above", (TOP, "B.Face6"), (3, 4, 30)),
                            ("same way, below", (TOP, "B.Face6"), (3, 4, -30)), ("other order", (BOTTOM, TOP), (3, 4, 6))):
        bench = Bench(box, box)
        put(bench, *at)
        pose = bench.pose()
        result = bench.mate(refs)
        check(f"F-6-34 {label}: the part stays", result.succeeded and moved(pose, bench.pose()) < 1e-6,
              (result.message, tuple(bench.doc.B.Placement.Base)))
        if not result.succeeded:
            continue
        solved = bench.execute("CAD.ASSEMBLY.SOLVE", assembly="Asm")
        check(f"F-6-34 {label}: also after Solve", solved.succeeded and moved(pose, bench.pose()) < 1e-6, solved.message)
    bench = Bench(box, box)
    put(bench, 3, 4, 6)
    result = bench.mate((TOP, BOTTOM), distance=mm(4))
    check("control: a given distance is outward", result.succeeded and near(bench.doc.B.Placement.Base, (3, 4, 14)), tuple(bench.doc.B.Placement.Base))
    bench = Bench(box, box)
    put(bench, 3, 4, 6)
    result = bench.mate((TOP, BOTTOM), flip=True)
    centre, normal = face(bench, BOTTOM)
    check("F-6-34 with Flip the face keeps its place and is turned over", result.succeeded and near(centre, (13, 14, 6)) and normal == (0, 0, 1),
          (result.message, centre, normal))


def flip_keeps_the_place():
    for yaw in (0, 25):
        bench = Bench(box, box)
        put(bench, 3, 4, 30, yaw=yaw)
        bench.run("CAD.ASSEMBLY.MATE.CREATE", assembly="Asm", mate_type="Distance", reference1=TOP, reference2=BOTTOM, distance=mm(12))
        pose, (centre, _normal), side = bench.pose(), face(bench, BOTTOM), face(bench, "B.Face1")[1]
        undos = bench.doc.UndoCount
        result = bench.execute("CAD.ASSEMBLY.JOINT.EDIT", assembly="Asm", joint=joints(bench)[0].Name, flip=True)
        now, normal = face(bench, BOTTOM)
        turned = face(bench, "B.Face1")[1]
        square = abs(sum(a * b for a, b in zip(side, turned)))
        check(f"F-6-33 yaw {yaw}, Edit with Flip: turned over, the same place along the face",
              result.succeeded and normal == (0, 0, 1) and near(now[:2], centre[:2]) and abs(abs(now[2] - 10) - 12) < 1e-4, (result.message, centre, now, normal))
        check(f"F-6-33 yaw {yaw}: turned half a turn about one of its own edges", abs(square - 1) < 1e-6, (side, turned))
        check(f"F-6-33 yaw {yaw}: one undo step", bench.doc.UndoCount == undos + 1, bench.doc.UndoCount - undos)
        bench.doc.undo()
        bench.doc.recompute()
        check(f"F-6-33 yaw {yaw}: undo", moved(pose, bench.pose()) < 1e-9, tuple(bench.doc.B.Placement.Base))
    bench = Bench(box, box)
    put(bench, 3, 4, 30)
    result = bench.mate((TOP, BOTTOM), distance=mm(12), flip=True)
    centre, normal = face(bench, BOTTOM)
    check("F-6-33 a new mate with Flip: the same place along the face", result.succeeded and near(centre[:2], (13, 14)) and normal == (0, 0, 1),
          (result.message, centre, normal))
    bench = Bench(rod(5, 40), rod(5, 12))
    put(bench, 0, 0, 9)
    bench.run("CAD.ASSEMBLY.MATE.CREATE", assembly="Asm", mate_type="Concentric", reference1="A.Face1", reference2="B.Face1")
    was = face(bench, "B.Face1")[0]
    result = bench.execute("CAD.ASSEMBLY.JOINT.EDIT", assembly="Asm", joint=joints(bench)[0].Name, flip=True)
    up = bench.doc.B.Placement.Rotation.multVec(V(0, 0, 1))
    now = face(bench, "B.Face1")[0]
    check("F-6-33 a pin in its bore: turned over on the axis", result.succeeded and up.z < -0.999999 and near(now[:2], (0, 0)), (result.message, tuple(up), now))
    check("F-6-33 a pin in its bore: not moved to the other part's connector", abs(now[2] - was[2]) <= 12.0 + 1e-4, (was, now))


def flip_of_a_held_part():
    def held():
        bench = Bench(box, box)
        put(bench, 3, 4, 10)
        bench.run("CAD.ASSEMBLY.MATE.CREATE", assembly="Asm", mate_type="Coincident", reference1=TOP, reference2=BOTTOM)
        return bench
    bench = held()
    pose = bench.pose()
    result = bench.mate(("A.Face2", "B.Face1"), distance=mm(5), flip=True)
    centre, normal = face(bench, "B.Face1")
    low, down = face(bench, BOTTOM)
    check("F-6-32 on the plate, with Flip: turned about the plate's normal, 5 from the side", result.succeeded and normal == (1, 0, 0)
          and abs(abs(centre[0] - 20) - 5) < 1e-4, (result.message, centre, normal))
    check("F-6-32 the first mate holds", abs(low[2] - 10) < 1e-4 and down == (0, 0, -1), (low, down))
    check("F-6-32 the place along the side is kept", abs(centre[1] - 14) < 1e-4, centre)
    if result.succeeded:
        bench.doc.undo()
        bench.doc.recompute()
        check("F-6-32 one undo step", moved(pose, bench.pose()) < 1e-9 and len(joints(bench)) == 1, tuple(bench.doc.B.Placement.Base))
        bench.doc.redo()
        bench.doc.recompute()
    solved = bench.execute("CAD.ASSEMBLY.SOLVE", assembly="Asm")
    check("F-6-32 Solve keeps both", solved.succeeded and near(face(bench, "B.Face1")[0], centre), solved.message)
    bench = held()
    bench.run("CAD.ASSEMBLY.MATE.CREATE", assembly="Asm", mate_type="Distance", reference1="A.Face2", reference2="B.Face1", distance=mm(5))
    joint = joints(bench)[1].Name
    result = bench.execute("CAD.ASSEMBLY.JOINT.EDIT", assembly="Asm", joint=joint, flip=True)
    check("F-6-32 Edit with Flip on the second mate", result.succeeded and face(bench, "B.Face1")[1] == (1, 0, 0) and face(bench, BOTTOM)[1] == (0, 0, -1),
          (result.message, face(bench, "B.Face1")))
    refused("F-6-32 held by two mates", bench, ["Flip cannot turn"], lambda: bench.mate(("A.Face4", "B.Face3"), distance=mm(5), flip=True))
    bench = Bench(box, box)
    put(bench, 3, 4, 10)
    bench.run("CAD.ASSEMBLY.JOINT.CREATE", assembly="Asm", joint_type="Fixed", reference1=TOP, reference2=BOTTOM)
    refused("F-6-32 fixed part", bench, ["Flip cannot turn"], lambda: bench.mate(("A.Face2", "B.Face1"), distance=mm(5), flip=True))


threading.Thread(target=_watchdog, daemon=True).start()
code = 1
try:
    for part in (untouched_distance, flip_keeps_the_place, flip_of_a_held_part):
        try:
            part()
        except Exception as exc:  # noqa: BLE001 - the other parts still run
            traceback.print_exc()
            check(f"{part.__name__} ran to the end", False, exc)
    code = 0 if all(RESULTS) else 1
finally:
    print(f"[SUMMARY] {sum(RESULTS)} pass, {len(RESULTS) - sum(RESULTS)} fail")
    for line in FAILED:
        print("  failed:", line)
    print("MATE_FLIP_DONE", code, flush=True)
    os._exit(code)
