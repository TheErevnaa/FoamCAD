# SPDX-License-Identifier: LGPL-2.1-or-later
"""Native FoamCADCmd check: an edited joint is held or refused (PLAN-037 d2).

BUG-4976: CAD.ASSEMBLY.JOINT.EDIT / REPAIR and Flip refuse what the solver does not hold, or what breaks another
relation, and leave everything as it was; a relation that was broken before blocks nothing it is not made worse by.
BUG-4978, 4979: Tangent of two curved faces on one axis; of a pin as wide as its bore.
BUG-4980: a suppressed joint stays suppressed when it is flipped or edited.

    python Distribution/run_checks.py --filter bug4976_joint_edit_check --no-units
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import FoamApp  # noqa: E402

from mate_bench import (  # noqa: E402
    BOTTOM, FAILED, RESULTS, TOP, Bench, bore_face, bored, box, check, deg, joints, mates, mm, moved, refused, rod, state)


def add(bench, kind, first=TOP, second=BOTTOM, **params):
    bench.run("CAD.ASSEMBLY.JOINT.CREATE", assembly="Asm", joint_type=kind, reference1=first, reference2=second, **params)
    return joints(bench)[-1].Name


def edit(bench, name, **params):
    which = {"joints": name} if isinstance(name, list) else {"joint": name}
    return bench.execute("CAD.ASSEMBLY.JOINT.EDIT", assembly="Asm", **which, **params)


def height(bench):
    return bench.doc.B.Placement.Base.z


def turn(bench):
    x = bench.doc.B.Placement.Rotation.multVec(FoamApp.Vector(1, 0, 0))
    return abs(mates.math.degrees(mates.math.atan2(x.y, x.x)))


def contradicting():
    """BUG-4976: against another relation."""
    for way in ("value only", "as the card sends it", "several joints"):
        bench = Bench(box, box, (3, 5, 37))
        bench.run("CAD.ASSEMBLY.MATE.CREATE", assembly="Asm", mate_type="Coincident", reference1=TOP, reference2=BOTTOM)
        bench.run("CAD.ASSEMBLY.MATE.CREATE", assembly="Asm", mate_type="Distance", reference1=TOP, reference2=BOTTOM,
                  distance=mm(0))
        first, second = joints(bench)
        more = {"joint_type": "Distance", "reference1": TOP, "reference2": BOTTOM} if way == "as the card sends it" else {}
        name = [second.Name] if way == "several joints" else second.Name
        refused(f"BUG-4976 faces that touch, their Distance edited to 5, {way}", bench, ("cannot hold together", first.Label),
                lambda: edit(bench, name, distance=mm(5), **more))
        check(f"BUG-4976 {way}: the same edit with the other mate suppressed is held", edit(bench, first.Name, suppressed=True).succeeded
              and edit(bench, name, distance=mm(5), **more).succeeded and abs(height(bench) - 15) < 1e-4, f"z {height(bench):.6f}")
        refused(f"BUG-4976 {way}: that mate switched on again", bench, ("cannot hold together", second.Label),
                lambda: edit(bench, first.Name, suppressed=False))
    bench = Bench(box, box, (3, 5, 10))
    for kind, one, two in (("Coincident", TOP, BOTTOM), ("Concentric", "A.Edge1", "B.Edge1"), ("Parallel", "A.Edge2", "B.Edge2")):
        bench.run("CAD.ASSEMBLY.MATE.CREATE", assembly="Asm", mate_type=kind, reference1=one, reference2=two)
    bench.mate(("A.Edge3", "B.Edge3"), distance=mm(0))
    name = joints(bench)[-1].Name
    refused("BUG-4976 edges beside a Parallel mate, edited to 5", bench, ("cannot hold together",), lambda: edit(bench, name, distance=mm(5)))
    for label, kind, made, asked, words in (
            ("Fixed, offset 5", "Fixed", {}, {"offset": mm(5)}, ("cannot hold together",)),
            ("Fixed, turned 30", "Fixed", {}, {"rotation": deg(30)}, ("cannot hold together",)),
            ("Angle, 40", "Angle", {}, {"angle": deg(40)}, ("cannot hold together",)),
            ("Parallel made Perpendicular", "Parallel", {}, {"joint_type": "Perpendicular"}, ("cannot hold together",)),
            ("Distance put on other faces", "Distance", {"distance": mm(0)}, {"reference1": TOP, "reference2": "B.Face1"},
             ("cannot hold together",)),
            ("Slider, at least 5", "Slider", {}, {"length_min": mm(5)}, ("stands at 0 mm", "limit of 5 mm")),
            ("Revolute, at least 20", "Revolute", {}, {"angle_min": deg(20)}, ("stands at 0 deg", "limit of 20 deg")),
            *((f"{kind}, Flip", kind, {}, {"flip": True}, ("Flip cannot turn A or B",))
              for kind in ("Fixed", "Revolute", "Cylindrical", "Slider", "Distance", "Parallel"))):
        bench = Bench(box, box, (3, 5, 37))
        add(bench, "Fixed")
        name = add(bench, kind, **made)
        refused(f"BUG-4976 beside a Fixed joint: {label}", bench, words, lambda: edit(bench, name, **asked))
    bench = Bench(box, box, (3, 5, 37))
    add(bench, "Fixed")
    name = add(bench, "Distance", distance=mm(0))
    refused("BUG-4976 beside a Fixed joint: Repair onto another face", bench, ("cannot hold together",),
            lambda: bench.execute("CAD.ASSEMBLY.JOINT.REPAIR", assembly="Asm", joint=name, reference2="B.Face1"))
    bench = Bench(box, box, (3, 5, 37))
    name = add(bench, "Distance", distance=mm(0))
    bench.run("CAD.ASSEMBLY.GROUND", assembly="Asm", target="B")
    refused("BUG-4976 both parts fixed, edited to 5", bench, ("cannot be held this way",), lambda: edit(bench, name, distance=mm(5)))


def held():
    """BUG-4976: what the part is free to follow is held, one step."""
    for label, kind, asked, measure, want in (
            ("Distance 5", "Distance", {"distance": mm(5)}, height, 15), ("Fixed, turned 30", "Fixed", {"rotation": deg(30)}, turn, 30),
            ("Slider, at least 5", "Slider", {"length_min": mm(5)}, height, 15), ("Slider, at most -5", "Slider", {"length_max": mm(-5)}, height, 5),
            ("Slider, -5 to 5", "Slider", {"length_min": mm(-5), "length_max": mm(5)}, height, 10),
            ("Revolute, at least 20", "Revolute", {"angle_min": deg(20)}, turn, 20),
            ("Cylindrical, at least 20 and 5", "Cylindrical", {"angle_min": deg(20), "length_min": mm(5)}, turn, 20),
            ("Distance, Flip", "Distance", {"flip": True}, lambda b: abs(b.doc.B.Placement.Rotation.multVec(FoamApp.Vector(0, 0, 1)).z), 1)):
        bench = Bench(box, box, (3, 5, 37))
        name = add(bench, kind)
        pose, undo = bench.pose(), bench.doc.UndoCount
        result = edit(bench, name, **asked)
        got, steps, after = measure(bench), bench.doc.UndoCount - undo, bench.pose()
        code = int(bench.doc.Asm.solve(False))
        stays = code == 0 and moved(after, bench.pose()) < 1e-6
        bench.doc.undo()
        check(f"BUG-4976 {label}: held, stays in a solve, one step", result.succeeded and abs(got - want) < 1e-4 and steps == 1 and stays
              and moved(pose, bench.pose()) < 1e-6, f"{got:.6f} of {want}, {steps} step, solve {code} {result.message}")


def broken_before():
    """BUG-4976: a relation an older file holds broken."""
    def bench_with_old_fault():
        bench = Bench(box, box, (3, 5, 37))
        add(bench, "Fixed")
        name = add(bench, "Distance", distance=mm(0))
        bench.doc.getObject(name).Distance = 5  # past the facade, as such a file has it
        bench.doc.recompute()
        return bench, name
    bench, name = bench_with_old_fault()
    check("BUG-4976 fixture: a Distance of 5 on faces that touch", abs(height(bench) - 10) < 1e-6, height(bench))
    refused("BUG-4976 broken before, edited to 3", bench, ("cannot hold together",), lambda: edit(bench, name, distance=mm(3)))
    bench.run("CAD.ASSEMBLY.INSERT", fix_first=False, assembly="Asm", source="SrcB", name="C")
    other = add(bench, "Distance", "A.Face1", "C.Face2", distance=mm(0))
    result = edit(bench, other, distance=mm(6))
    x = bench.doc.C.Placement.Base.x
    check("BUG-4976 broken before: a third part is still edited", result.succeeded and abs(abs(x + 20) - 6) < 1e-4, f"x {x:.6f} {result.message}")
    result = edit(bench, name, distance=mm(0))
    check("BUG-4976 broken before, the edit that repairs it", result.succeeded and abs(height(bench) - 10) < 1e-6, result.message)
    bench, name = bench_with_old_fault()
    result = edit(bench, joints(bench)[0].Name, offset=mm(-5))
    check("BUG-4976 broken before, repaired from the other joint", result.succeeded and abs(height(bench) - 15) < 1e-4,
          f"z {height(bench):.6f} {result.message}")
    bench, name = bench_with_old_fault()
    result = edit(bench, name, suppressed=True)
    check("BUG-4976 broken before, suppressed", result.succeeded and bench.doc.getObject(name).Suppressed, result.message)
    bench = Bench(box, box, (3, 5, 37))
    name = add(bench, "Distance", distance=mm(0))
    bench.doc.removeObject(next(o.Name for o in bench.doc.Objects if hasattr(o, "ObjectToGround")))
    refused("BUG-4976 nothing fixed, edited to 6", bench, ("nothing fixes", "Fix one component first"), lambda: edit(bench, name, distance=mm(6)))


def suppressed():
    """BUG-4980."""
    other = {"reference1": TOP, "reference2": "B.Face6"}
    for kind in ("Fixed", "Revolute", "Cylindrical", "Slider", "Ball", "Distance", "Parallel", "Perpendicular", "Angle"):
        for label, asked in (("Flip", {"flip": True}), ("offset", {"offset": mm(4)}), ("other faces", other),
                             ("made Fixed", {"joint_type": "Fixed", "reference1": TOP, "reference2": BOTTOM})):
            bench = Bench(box, box, (3, 5, 37))
            name = add(bench, kind)
            edit(bench, name, suppressed=True)
            result = edit(bench, name, **asked)
            if not result.succeeded and "has no" in result.message:
                continue  # that type has no such value
            check(f"BUG-4980 a suppressed {kind}, {label}: still suppressed", result.succeeded and bench.joint().Suppressed, result.message)
    bench = Bench(box, box, (3, 5, 37))
    name = add(bench, "Fixed")
    edit(bench, name, suppressed=True)
    edit(bench, name, offset=mm(-4))
    bench.doc.B.Placement.Base = FoamApp.Vector(50, 0, 0)
    result = edit(bench, name, suppressed=False)
    check("BUG-4980 switched on again it holds the edited value", result.succeeded and abs(height(bench) - 14) < 1e-4,
          f"z {height(bench):.6f} {result.message}")


def ball(radius):
    def make(doc, name):
        obj = doc.addObject("Part::Sphere", name)
        obj.Radius = radius
        return obj
    return make


def tangent():
    """BUG-4978, 4979."""
    for label, a, b, at, words in (
            ("rods on one axis", rod(5), rod(3), (0, 0, 17), ()), ("the thin rod first", rod(3), rod(5), (0, 0, 17), ()),
            ("a pin on the bore's axis", bored, rod(3), (0, 0, 3), ()), ("a pin beside it", bored, rod(3), (1, 2, 3), ()),
            ("balls on one centre", ball(5), ball(3), (0, 0, 0), ()), ("a ball on the rod's axis", rod(5), ball(3), (0, 0, 5), ()),
            ("a pin as wide as the bore", bored, rod(8), (2, 1, 3), ()), ("the same on the axis", bored, rod(8), (0, 0, 3), ()),
            ("a ball as wide as the bore", bored, ball(8), (2, 1, 3), ()), ("the same on the axis", bored, ball(8), (0, 0, 3), ()),
            ("rods on one axis, both fixed", rod(5), rod(3), (0, 0, 17), ("both are fixed", "Unfix one of them"))):
        bench = Bench(a, b, at)
        if "both fixed" in label:
            bench.run("CAD.ASSEMBLY.GROUND", assembly="Asm", target="B")
        refs = (bore_face(bench.doc) if a is bored else "A.Face1", "B.Face1")

        def ask():
            return bench.execute("CAD.ASSEMBLY.MATE.CREATE", assembly="Asm", mate_type="Tangent", reference1=refs[0], reference2=refs[1])
        if words:
            refused(f"BUG-4978/4979 Tangent, {label}", bench, words, ask)
            continue
        undo = bench.doc.UndoCount
        result = ask()
        off = mates.tangent_residual(*bench.kinds(refs))
        check(f"BUG-4978 Tangent, {label}: they touch, one step", result.succeeded and off < 1e-4 and bench.doc.UndoCount == undo + 1
              and int(bench.doc.Asm.solve(False)) == 0, f"off {off:.6f} {result.message}")


code = 1
try:
    contradicting()
    held()
    broken_before()
    suppressed()
    tangent()
    code = 0 if all(RESULTS) else 1
except Exception as exc:  # noqa: BLE001
    import traceback
    traceback.print_exc()
    check(f"exception: {exc}", False)
print(f"[SUMMARY] {sum(RESULTS)} pass, {len(RESULTS) - sum(RESULTS)} fail")
for line in FAILED:  # again, below the solver's own output
    print("  failed:", line)
print("JOINT_EDIT_DONE", code)
