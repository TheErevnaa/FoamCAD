# SPDX-License-Identifier: LGPL-2.1-or-later
"""Native FoamCADCmd check: a Distance between two parallel axes (PLAN-037 d2).

BUG-4970: a Distance mate between two cylinders, two circular edges, or an edge and a circular edge is made; what the
card measures is what it holds, the gap between the surfaces or edges.
BUG-4971: the native Distance joint (JOINT.CREATE / JOINT.EDIT) on axes that coincide holds its value; the native
solver met a caught access violation there.
BUG-4972: a Distance mate of 0 between parallel edges is edited to 5 and back, one undo step each.

    python Distribution/run_checks.py --filter bug4970_axis_distance_check --no-units
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

_HERE = Path(__file__).resolve().parents[1]
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_HERE / "Test"))

import FoamApp  # noqa: E402

from foamcad.cad import assembly_diagnostics as diagnostics  # noqa: E402
from foamcad.cad import assembly_mates as mates  # noqa: E402
from foamcad.cad import joint_data  # noqa: E402
from mate_bench import FAILED, RESULTS, Bench, bore_face, bored, box, check, mm, moved, rod  # noqa: E402


def distance_mates():
    """BUG-4970."""
    faces, ring = ("A.Face1", "B.Face1"), "Edge2"  # Edge1 of a rod is its seam, a line
    two_rods, edge_rod, rod_edge = (rod(5, 20), rod(3)), (box, rod(3)), (rod(5, 20), box)
    for pair, (a, b), refs, radii in (("two cylinders", two_rods, faces, 8), ("two circular edges", two_rods, ("A." + ring, "B." + ring), 8),
                                      ("edge and circle", edge_rod, ("A.Edge1", "B." + ring), 3), ("circle and edge", rod_edge, ("A." + ring, "B.Edge1"), 5)):
        for label, at, turn, value, more in (
                ("measured", (30, 9, 4), 0, "seen", {}), ("no value", (30, 9, 4), 0, None, {}),
                ("12", (30, 9, 4), 0, 12, {}), ("0", (30, 9, 4), 0, 0, {}), ("opposed", (30, 9, 4), 180, 12, {}),
                ("oblique", (30, 9, 4), 50, 12, {}), ("far", (900, -700, 300), 0, 15, {}), ("flip", (30, 9, 4), 0, 12, {"flip": True}),
                ("one axis at the start", (0, 0, 17), 0, 12, {}), ("one axis, no value", (0, 0, 17), 0, None, {}),
                ("axes brought together", (30, 9, 4), 0, -radii, {})):
            bench = Bench(a, b, at, turn)
            seen = bench.run("CAD.ASSEMBLY.MATE.INFER", assembly="Asm", reference1=refs[0],
                             reference2=refs[1]).artifacts[-1].payload
            was, start, before = bench.gap(refs), bench.pose(), bench.kinds(refs)[1]["dir"]
            if label == "measured":
                check(f"BUG-4970 {pair}: the card measures the gap and offers Distance", abs(seen["distance_mm"] - was) < 1e-6
                      and "Distance" in seen["alternatives"], f"{seen['distance_mm']:.6g} of {was:.6g}, {seen['alternatives']}")
            given = round(seen["distance_mm"], 3) if value == "seen" else value
            made = bench.mate(refs, **({} if given is None else {"distance": mm(given)}), **more)
            gap, want = bench.gap(refs), was if value in ("seen", None) else value
            stays = value not in ("seen", None) or moved(start, bench.pose()) < 2e-3
            turned = mates.angle_between(before, bench.kinds(refs)[1]["dir"], directed=True) > 3.14
            check(f"BUG-4970 {pair}, {label}: held", made.succeeded and abs(gap - want) < 2e-3 and stays
                  and turned == bool(more), f"gap {gap:.6f} of {want:.6f}, moved {moved(start, bench.pose()):.4g} "
                  f"{made.message if not made.succeeded else ''}")
            if made.succeeded and label in ("12", "one axis at the start", "axes brought together"):
                report = diagnostics.analyze_assembly(bench.doc.Asm)
                check(f"BUG-4970 {pair}, {label}: counted as held, {2 if value < 0 else 3} free",
                      report["mechanism_dof"] == (2 if value < 0 else 3) and not report["limits"] and report["pose_satisfied"],
                      f"{report['mechanism_dof']} {report['limits']} {report['pose_satisfied']}")
        bench = Bench(a, b)
        start = bench.pose()
        made = bench.mate(refs, distance=mm(-radii - 1))
        check(f"BUG-4970 {pair}: a value past the axes meeting is refused in plain words, nothing moved",
              not made.succeeded and "axes" in made.message and moved(start, bench.pose()) < 1e-9, made.message)
    for label, value in (("measured", None), ("beside the axis", -10)):
        bench = Bench(bored, rod(3, 20), (2, 1, 3))
        refs = (bore_face(bench.doc), "B.Face1")
        start, was = bench.pose(), bench.gap(refs)
        made = bench.mate(refs, **({} if value is None else {"distance": mm(value)}))
        check(f"BUG-4970 pin in a bore, {label}: held", made.succeeded and abs(bench.gap(refs) - (was if value is None else value))
              < 1e-4 and (value is not None or moved(start, bench.pose()) < 1e-6), f"gap {bench.gap(refs):.6f} from {was:.6f} "
              f"{made.message if not made.succeeded else ''}")


def native_joints():
    """BUG-4971."""
    edges, faces = ("A.Edge1", "B.Edge1"), ("A.Face1", "B.Face1")
    for label, (a, b), refs, at, value, more in (
            ("collinear edges, no value", (box, box), edges, (0, 0, 17), None, {}),
            ("collinear edges, 0", (box, box), edges, (0, 0, 17), 0, {}), ("collinear edges, 5", (box, box), edges, (0, 0, 17), 5, {}),
            ("edges apart, 0", (box, box), edges, (3, 5, 37), 0, {}), ("edges apart, 5", (box, box), edges, (3, 5, 37), 5, {}),
            ("edges apart, 5, flip", (box, box), edges, (3, 5, 37), 5, {"flip": True}),
            ("cylinders on one axis, 5", (rod(5), rod(3)), faces, (0, 0, 17), 5, {}),
            ("cylinders on one axis, no value", (rod(5), rod(3)), faces, (0, 0, 17), None, {}),
            ("cylinders brought onto one axis", (rod(5), rod(3)), faces, (30, 9, 4), -8, {})):
        bench = Bench(a, b, at)
        given = {} if value is None else {"distance": mm(value)}
        made = bench.execute("CAD.ASSEMBLY.JOINT.CREATE", assembly="Asm", joint_type="Distance", reference1=refs[0],
                             reference2=refs[1], **given, **more)
        gap, code = bench.gap(refs), int(bench.doc.Asm.solve(False)) if made.succeeded else None
        check(f"BUG-4971 JOINT.CREATE Distance, {label}: held and solves", made.succeeded and abs(gap - (value or 0)) < 1e-4
              and code == 0 and abs(bench.gap(refs) - (value or 0)) < 1e-4,
              f"gap {gap:.6f}, solve {code} {made.message if not made.succeeded else ''}")
        if not made.succeeded:
            continue
        for now in (0, 5, 0, 12, 5):
            start = bench.pose()
            edited = bench.execute("CAD.ASSEMBLY.JOINT.EDIT", assembly="Asm", joint=bench.joint().Name, distance=mm(now))
            code = int(bench.doc.Asm.solve(False))
            check(f"BUG-4971 {label}: JOINT.EDIT to {now} is held and solves", edited.succeeded and code == 0
                  and abs(bench.gap(refs) - now) < 1e-4 and abs(moved(start, bench.pose())) < 40,
                  f"gap {bench.gap(refs):.6f}, solve {code} {edited.message if not edited.succeeded else ''}")
    bench = Bench(box, box, (0, 0, 17))
    bench.run("CAD.ASSEMBLY.JOINT.CREATE", assembly="Asm", joint_type="Cylindrical", reference1=edges[0], reference2=edges[1])
    edited = bench.execute("CAD.ASSEMBLY.JOINT.EDIT", assembly="Asm", joint=bench.joint().Name, joint_type="Distance",
                           distance=mm(5))
    check("BUG-4971 a Cylindrical joint on collinear edges made a Distance of 5", edited.succeeded
          and abs(bench.gap(edges) - 5) < 1e-4 and int(bench.doc.Asm.solve(False)) == 0, f"{bench.gap(edges):.6f} {edited.message}")
    edited = bench.execute("CAD.ASSEMBLY.JOINT.EDIT", assembly="Asm", joint=bench.joint().Name, joint_type="Cylindrical")
    check("BUG-4971 and made Cylindrical again", edited.succeeded and joint_data.mate_of(bench.joint()) == "Cylindrical"
          and abs(bench.gap(edges)) < 1e-4, f"{joint_data.mate_of(bench.joint())} {bench.gap(edges):.6f}")
    edited = bench.execute("CAD.ASSEMBLY.JOINT.EDIT", assembly="Asm", joint=bench.joint().Name, distance=mm(5))
    check("BUG-4971 a Cylindrical joint still has no distance", not edited.succeeded, edited.message)


def edit_zero():
    """BUG-4972."""
    refs = ("A.Edge1", "B.Edge1")
    for way in ("value only", "as the card sends it"):
        bench = Bench(box, box, (3, 5, 37))
        made = bench.mate(refs, distance=mm(0))
        check(f"BUG-4972 {way}: a mate of 0 is made", made.succeeded and abs(bench.gap(refs)) < 1e-6, made.message)
        for now in (5, 0, 5, 12, 0):
            joint, start = bench.joint(), bench.pose()
            state = (str(joint.JointType), float(joint.Distance), joint.Label)
            more = {} if way == "value only" else {
                "joint_type": "Distance", **{f"reference{n}": f"{r[0].Name}.{r[1][0]}" for n, r in
                                             ((1, joint.Reference1), (2, joint.Reference2))}}
            undo = bench.doc.UndoCount
            edited = bench.execute("CAD.ASSEMBLY.JOINT.EDIT", assembly="Asm", joint=joint.Name, distance=mm(now), **more)
            held = edited.succeeded and abs(bench.gap(refs) - now) < 1e-4 and abs(float(joint.Distance) - now) < 1e-9
            report = diagnostics.analyze_assembly(bench.doc.Asm)
            check(f"BUG-4972 {way}: edited to {now}", held and joint.Label == state[2] and joint_data.mate_of(joint) == "Distance"
                  and bench.pose()[11] == start[11] and report["pose_satisfied"],
                  f"gap {bench.gap(refs):.6f}, {joint.Label} {joint_data.mate_of(joint)} native {joint.JointType}, along the edge "
                  f"{start[11]} to {bench.pose()[11]} {edited.message if not edited.succeeded else ''}")
            if not edited.succeeded:
                break
            steps, end = bench.doc.UndoCount - undo, bench.pose()
            bench.doc.undo()
            back = moved(start, bench.pose()) < 1e-6 and state == (str(joint.JointType), float(joint.Distance), joint.Label)
            bench.doc.redo()
            check(f"BUG-4972 {way}: edited to {now}, one Undo and one Redo", steps == 1 and back and moved(end, bench.pose()) < 1e-6,
                  f"{steps} step, back {back}")
    bench = Bench(box, box, (3, 5, 37))
    bench.mate(refs, distance=mm(0))
    path = os.path.join(tempfile.mkdtemp(prefix="bug4972_"), "zero.FCStd")
    bench.doc.saveAs(path)
    FoamApp.closeDocument(bench.doc.Name)
    bench = Bench(None, None, doc=FoamApp.openDocument(path))
    edited = bench.execute("CAD.ASSEMBLY.JOINT.EDIT", assembly="Asm", joint=bench.joint().Name, distance=mm(5))
    check("BUG-4972 a saved and reopened mate of 0 is edited to 5", edited.succeeded and abs(bench.gap(refs) - 5) < 1e-4,
          f"{bench.gap(refs):.6f} {edited.message}")
    bench = Bench(box, box, (3, 5, 10))
    bench.run("CAD.ASSEMBLY.MATE.CREATE", assembly="Asm", reference1="A.Face6", reference2="B.Face5", mate_type="Coincident")
    bench.run("CAD.ASSEMBLY.MATE.CREATE", assembly="Asm", reference1="A.Edge1", reference2="B.Edge1", mate_type="Concentric")
    bench.run("CAD.ASSEMBLY.MATE.CREATE", assembly="Asm", reference1="A.Edge2", reference2="B.Edge2", mate_type="Parallel")
    start = bench.pose()
    made = bench.mate(("A.Edge3", "B.Edge3"), distance=mm(5))
    check("BUG-4970 a part held another way: refused, nothing moved", not made.succeeded and moved(start, bench.pose()) < 1e-6,
          made.message)
    bench = Bench(box, box, (3, 5, 37))
    bench.mate(refs, distance=mm(0))
    name = bench.joint().Name
    bench.run("CAD.ASSEMBLY.GROUND", assembly="Asm", target="B")
    start = bench.pose()
    edited = bench.execute("CAD.ASSEMBLY.JOINT.EDIT", assembly="Asm", joint=name, distance=mm(5))
    joint = bench.joint()
    check("BUG-4972 0 edited to 5 with both parts fixed: refused, the mate and the parts as before", not edited.succeeded
          and moved(start, bench.pose()) < 1e-6 and joint_data.mate_of(joint) == "Distance"
          and str(joint.JointType) == "Cylindrical" and float(joint.Distance) == 0.0, f"{edited.message}, native {joint.JointType}")
    bench = Bench(box, box, (3, 5, 37))
    bench.mate(refs, distance=mm(0))
    name = bench.joint().Name
    bench.run("CAD.ASSEMBLY.JOINT.EDIT", assembly="Asm", joint=name, suppressed=True)
    way = joint_data.flip_of(bench.joint()), bench.joint().Proxy.areJcsSameDir(bench.joint())
    bench.run("CAD.ASSEMBLY.JOINT.EDIT", assembly="Asm", joint=name, flip=True)
    now = joint_data.flip_of(bench.joint()), bench.joint().Proxy.areJcsSameDir(bench.joint())
    check("BUG-4972 Flip while suppressed: what is recorded is what was done", way[0] != now[0] and way[1] != now[1]
          and bench.joint().Suppressed, f"{way} {now}, suppressed {bench.joint().Suppressed}")
    start = bench.pose()
    bench.run("CAD.ASSEMBLY.JOINT.EDIT", assembly="Asm", joint=name, distance=mm(5))
    still = moved(start, bench.pose())
    bench.run("CAD.ASSEMBLY.JOINT.EDIT", assembly="Asm", joint=name, suppressed=False)
    check("BUG-4972 edited to 5 while suppressed: moves when it is taken up again", still < 1e-9 and abs(bench.gap(refs) - 5) < 1e-4,
          f"moved {still:.4g}, then {bench.gap(refs):.6f}")
    bench.run("CAD.ASSEMBLY.JOINT.EDIT", assembly="Asm", joints=[name], distance=mm(0))
    check("BUG-4972 several joints edited at once take it too", abs(bench.gap(refs)) < 1e-4, f"{bench.gap(refs):.6f}")
    repaired = bench.execute("CAD.ASSEMBLY.JOINT.REPAIR", assembly="Asm", joint=name, reference2="B.Edge3")
    check("BUG-4972 a mate of 0 put on another edge by Repair", repaired.succeeded and abs(bench.gap(("A.Edge1", "B.Edge3"))) < 1e-4,
          f"{bench.gap(('A.Edge1', 'B.Edge3')):.6f} {repaired.message}")
    bench.run("CAD.ASSEMBLY.JOINT.EDIT", assembly="Asm", joint=name, reference1="A.Face6", reference2="B.Face5", distance=mm(4))
    joint = bench.joint()
    check("BUG-4972 a mate of 0 put on two faces is a plane distance", str(joint.JointType) == "Distance"
          and abs(bench.doc.B.Placement.Base.z - 14) < 1e-4, f"native {joint.JointType}, z {bench.doc.B.Placement.Base.z:.6f}")


code = 1
try:
    distance_mates()
    native_joints()
    edit_zero()
    code = 0 if all(RESULTS) else 1
except Exception as exc:  # noqa: BLE001
    import traceback
    traceback.print_exc()
    check(f"exception: {exc}", False)
print(f"[SUMMARY] {sum(RESULTS)} pass, {len(RESULTS) - sum(RESULTS)} fail")
for line in FAILED:  # again, below the solver's own output
    print("  failed:", line)
print("AXIS_DISTANCE_DONE", code)
