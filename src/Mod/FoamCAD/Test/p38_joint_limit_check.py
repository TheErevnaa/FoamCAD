# SPDX-License-Identifier: LGPL-2.1-or-later
"""Native FoamCADCmd check: the limits of a joint hold when a part is moved (PLAN-038 F-6-9, F-6-8, F-6-3).

DRAG stops at the limit and says so, a fixed part is not dragged, PLACE and MOVE.COMPONENT refuse a place outside a
limit, an edited mate does not push another joint out, SOLVE and MOTION.RUN name a joint that stands outside, a file
saved outside opens unmoved, a range given backwards is taken, and a lightweight part does not stop a drag.
Poses are read from the placements, not from the diagnostics the commands use.

    python Distribution/run_checks.py --filter p38_joint_limit_check --no-units
"""

from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import FoamApp  # noqa: E402

from foamcad.direct import handlers as direct  # noqa: E402
from mate_bench import FAILED, RESULTS, Bench, box, check, deg, mm  # noqa: E402

SIDE_A, SIDE_B = "A.Face1", "B.Face1"
STROKE = {"length_min": mm(0), "length_max": mm(20)}
SWING = {"angle_min": deg(-30), "angle_max": deg(30)}


def _watchdog():
    time.sleep(170)
    print("[FAIL] ended by its own watchdog", flush=True)
    os._exit(9)


def rod(doc, name):
    made = doc.addObject("Part::Cylinder", name)
    made.Radius, made.Height = 4, 10
    doc.recompute()
    return made


def pair(kind, **limits):
    """A fixed rod and B on the same axis (Z), joined by ``kind``."""
    bench = Bench(rod, rod, (0, 0, 0))
    direct.register_all(bench.facade)
    bench.run("CAD.ASSEMBLY.JOINT.CREATE", assembly="Asm", name="J", joint_type=kind, reference1=SIDE_A, reference2=SIDE_B, **limits)
    bench.zero = bench.doc.B.Placement.Base.z
    return bench


def z(bench, name="B"):
    return round(bench.doc.getObject(name).Placement.Base.z - bench.zero, 3) + 0.0


def yaw(bench, name="B"):
    return round(bench.doc.getObject(name).Placement.Rotation.getYawPitchRoll()[0], 3) + 0.0


def drag(bench, up=None, turn=None, target="B", commit=True, **more):
    if up is not None:
        more["translation"] = [mm(0), mm(0), mm(up)]
    if turn is not None:
        more.update(rotation=deg(turn), axis="Z")
    return bench.execute("CAD.ASSEMBLY.DRAG", assembly="Asm", target=target, commit=commit, **more)


def said(result):
    notes = [str(n) for a in result.artifacts for n in a.payload.get("notes", ())]
    return " | ".join(([] if result.succeeded else [str(result.message)]) + [str(w) for w in result.warnings] + notes)


def dragging():
    bench = pair("Slider", **STROKE)
    drag(bench, 5)
    check("control: a drag inside the limits", z(bench) == 5, z(bench))
    shown = [a.payload for a in drag(bench, 100, commit=False).artifacts if a.payload.get("operation") == "drag"]
    check("F-6-9 the preview stops at the limit", bool(shown) and abs(shown[0]["position_mm"][2] - bench.zero - 20) < 1e-3
          and z(bench) == 5, shown and shown[0]["position_mm"])
    undo = bench.doc.UndoCount
    result = drag(bench, 100)
    check("F-6-9 a slider stops at its limit", z(bench) == 20, z(bench))
    check("F-6-9 and the drag names it", "limit" in said(result) and "20 mm" in said(result), said(result))
    check("one undo step", bench.doc.UndoCount == undo + 1)
    result = drag(bench, 10)
    check("F-6-9 at the limit the refusal names it", not result.succeeded and "limit" in said(result), said(result))
    drag(bench, -300)
    check("F-6-9 the other end", z(bench) == 0, z(bench))
    bench = pair("Revolute", **SWING)
    drag(bench, turn=20)
    check("control: a turn inside the limits", yaw(bench) == 20, yaw(bench))
    drag(bench, turn=350)
    check("F-6-9 a hinge stops, also when the turn ends inside again", yaw(bench) == 30, yaw(bench))
    drag(bench, turn=-200)
    check("F-6-9 a hinge, the other way", yaw(bench) == -30, yaw(bench))
    bench = pair("Cylindrical", **STROKE, **SWING)
    drag(bench, 100, 90)
    check("F-6-9 a cylindrical joint, both limits", z(bench) == 20 and abs(yaw(bench) - 30) < 0.005, (z(bench), yaw(bench)))
    bench = pair("Slider", **STROKE)
    bench.run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly="Asm", source="SrcB", name="C")
    bench.run("CAD.ASSEMBLY.JOINT.CREATE", assembly="Asm", name="K", joint_type="Slider", reference1=SIDE_B, reference2="C.Face1", **STROKE)
    start = z(bench, "C") - z(bench)
    drag(bench, 200, target="C")
    check("F-6-9 a chain: both joints inside, the next part comes along", (z(bench), z(bench, "C") - z(bench) - start) == (20, 20),
          (z(bench), z(bench, "C") - z(bench) - start))
    bench = pair("Slider")
    drag(bench, 100)
    check("control: a slider without limits is free", z(bench) == 100, z(bench))


def fixed():
    bench = pair("Slider", **STROKE)
    result = drag(bench, 3, target="A")
    check("a fixed part is not dragged", bench.doc.A.Placement.Base.Length < 1e-6, tuple(bench.doc.A.Placement.Base))
    check("and the refusal says so", not result.succeeded and "fixed" in said(result), said(result))
    check("nor in the preview", "fixed" in said(drag(bench, 3, target="A", commit=False)))
    bench.run("CAD.ASSEMBLY.PLACE", target="A", position=[mm(30), mm(0), mm(0)])
    check("control: PLACE moves a fixed part and its joined part", (round(bench.doc.A.Placement.Base.x, 3), round(bench.doc.B.Placement.Base.x, 3)) == (30, 30))
    bench.execute("CAD.ASSEMBLY.PLACE", target="A", position=[mm(30), mm(0), mm(-100)])
    gap = round(bench.doc.B.Placement.Base.z - bench.doc.A.Placement.Base.z - bench.zero, 3)
    check("F-6-9 and keeps it inside its limit", 0 <= gap <= 20, gap)


def placing():
    for operation in ("CAD.ASSEMBLY.PLACE", "DIRECT.MOVE.COMPONENT"):
        bench = pair("Slider", **STROKE)
        bench.run(operation, target="B", position=[mm(0), mm(0), mm(bench.zero + 7)])
        check(f"control: {operation} inside the limits", z(bench) == 7, z(bench))
        result = bench.execute(operation, target="B", position=[mm(0), mm(0), mm(bench.zero + 100)])
        check(f"F-6-9 {operation} outside a limit is refused", not result.succeeded and z(bench) == 7 and "limit" in said(result),
              (z(bench), said(result)))


def pushed():
    bench = pair("Slider", **STROKE)
    bench.run("CAD.ASSEMBLY.MATE.CREATE", assembly="Asm", mate_type="Distance", reference1="A.Face2", reference2="B.Face2", distance=mm(10))
    mate = next(o for o in bench.doc.Objects if getattr(o, "JointType", "") == "Distance")
    bench.run("CAD.ASSEMBLY.JOINT.EDIT", assembly="Asm", joint=mate.Name, distance=mm(12))
    check("control: a mate edited inside the limits", abs(z(bench)) <= 20, z(bench))
    was = z(bench)
    result = bench.execute("CAD.ASSEMBLY.JOINT.EDIT", assembly="Asm", joint=mate.Name, distance=mm(90))
    check("F-6-9 an edited mate that pushes another joint out is refused", not result.succeeded and "limit" in said(result) and z(bench) == was,
          (z(bench), said(result)))


def new_mate():
    bench = pair("Slider", **STROKE)
    result = bench.execute("CAD.ASSEMBLY.MATE.CREATE", assembly="Asm", mate_type="Distance", reference1="A.Face2", reference2="B.Face2",
                           distance=mm(90))
    check("F-6-9 a new mate that takes another joint out is made and names it", result.succeeded and abs(z(bench)) > 20
          and "J " in said(result) and "limit" in said(result), (z(bench), said(result)))


def standing_outside():
    bench = pair("Slider", **STROKE)
    joint = bench.doc.J
    joint.EnableLengthMax = False
    bench.doc.B.Placement.Base = FoamApp.Vector(0, 0, bench.zero + 60)
    joint.EnableLengthMax = True
    bench.doc.recompute()
    path, zero = os.path.join(tempfile.mkdtemp(), "outside.FCStd"), bench.zero
    bench.doc.saveAs(path)
    FoamApp.closeDocument(bench.doc.Name)
    bench = Bench(None, None, doc=FoamApp.openDocument(path))
    bench.zero = zero
    check("control: a file that stands outside opens as it was", z(bench) == 60, z(bench))
    bench.doc.recompute(None, True)
    check("control: a recompute leaves it", z(bench) == 60, z(bench))
    result = bench.execute("CAD.ASSEMBLY.SOLVE", assembly="Asm")
    check("F-6-9 SOLVE names the joint and its limit, and leaves it", z(bench) == 60 and "J stands at 60 mm" in said(result), said(result))
    drag(bench, -5)
    check("control: it can be dragged back", z(bench) == 55, z(bench))
    drag(bench, 30)
    check("F-6-9 but not farther out", z(bench) == 55, z(bench))
    drag(bench, -100)
    check("F-6-9 and not out at the other end", z(bench) == 0, z(bench))


def motion():
    for label, end, outside in (("control: a motion inside the limits is quiet", 1.0, False), ("F-6-9 a motion past a limit says so", 5.0, True)):
        bench = pair("Slider", **STROKE)
        result = bench.execute("CAD.ASSEMBLY.MOTION.CREATE", assembly="Asm", joint="J", motion_type="Linear", formula="10*time", end=end,
                               step=0.5, run=True)
        check(label, result.succeeded and ("limit" in said(result)) == outside, said(result))


    bench = pair("Slider", **STROKE)
    bench.run("CAD.ASSEMBLY.MOTION.CREATE", assembly="Asm", joint="J", motion_type="Linear", formula="3+10*time", start=0.5, end=1.5,
              step=0.25, run=True)

    def rows(frame):
        result = bench.execute("CAD.ASSEMBLY.MOTION.RUN", assembly="Asm", frame=frame)
        found = next((a.payload["samples"] for a in result.artifacts if "samples" in a.payload), [])
        return [row["travel_mm"] for row in found], z(bench), result.message
    first = rows(5)
    check("a linear motion that starts at 0.5 s: 8 to 18 mm", abs(z(bench) - 18) < 0.01, first)
    rows(2)
    again = rows(5)
    check("F-6-25 and again after frame 2 was left shown", len(first[0]) == len(again[0]) > 0
          and max(abs(a - b) for a, b in zip(first[0] + [first[1]], again[0] + [again[1]])) < 0.01, (first, again))


def backwards():
    for label, low, high in (("control: a distance range", 5, 20), ("F-6-8 a distance range given backwards", 20, 5)):
        bench = Bench(box, box, (0, 0, 22))
        result = bench.execute("CAD.ASSEMBLY.MATE.CREATE", assembly="Asm", mate_type="Distance", reference1="A.Face6", reference2="B.Face5",
                               length_min=mm(low), length_max=mm(high))
        joint = next((o for o in bench.doc.Objects if getattr(o, "EnableLengthMax", False)), None)
        check(label, result.succeeded and joint is not None and (float(joint.LengthMin), float(joint.LengthMax)) == (5, 20), said(result))
    for label, low, high in (("control: an angle range", 0, 90), ("F-6-8 an angle range given backwards", 90, 0)):
        bench = Bench(box, box)
        result = bench.execute("CAD.ASSEMBLY.MATE.CREATE", assembly="Asm", mate_type="Angle", reference1="A.Face6", reference2="B.Face5",
                               reference3="A.Edge4", reference4="B.Edge4", angle_min=deg(low), angle_max=deg(high))
        check(label, result.succeeded, said(result))


def lightweight():
    bench = pair("Slider")
    bench.run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly="Asm", source="SrcB", name="Far")
    bench.doc.Far.Placement.Base = FoamApp.Vector(500, 0, 0)
    bench.run("CAD.ASSEMBLY.LIGHTWEIGHT", assembly="Asm", targets=["Far"])
    drag(bench, 1, collision=False)
    check("control: a drag without the collision report", z(bench) == 1, z(bench))
    result = drag(bench, 1)
    check("F-6-3 a lightweight part far away does not stop a drag", z(bench) == 2, said(result))
    bench.doc.Far.Placement.Base = FoamApp.Vector(0, 0, bench.doc.B.Placement.Base.z + 12)
    rows = [row for a in drag(bench, 5).artifacts for row in a.payload.get("collisions", ()) if row["other"] == "Far"]
    check("F-6-3 one in the way is named as not compared", bool(rows) and "lightweight" in str(rows[0]["comparison_failed"]), rows)


threading.Thread(target=_watchdog, daemon=True).start()
code = 1
try:
    for part in (dragging, fixed, placing, pushed, new_mate, standing_outside, motion, backwards, lightweight):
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
    print("JOINT_LIMIT_DONE", code, flush=True)
